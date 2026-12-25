"""Scene authoring, revisions, and asset upload."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..config import MAX_ASSET_BYTES
from ..database import get_db
from ..models import Asset, RevisionAsset, Scene, SceneRevision
from ..schemas import AssetIntegrityAuditIn, AssetIntegrityAuditOut, AssetIntegrityAuditItem, AssetRepairOut, RevisionCompareOut, RevisionCreate, RevisionOut, SceneAssetInventoryOut, SceneAssetOut, SceneCreate, SceneOut, SceneUpdate
from ..security import new_opaque_id, require_owner
from .. import storage
from ..services.asset_quota import register_asset
from ..services.digest_lock import digest_lock, digest_locks
from ..services.upload_intents import build_upload_intent, transition_upload_intent
from ..services.blob_audit import verify_referenced_blobs
from ..services.rate_limit import check_rate_scopes

router = APIRouter(prefix="/api/v1/scenes", tags=["scenes"])

_MEDIA_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,62}$")


def _normalize_media_type(content_type: str | None) -> str:
    media = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if len(media) > 128 or not _MEDIA_TYPE_RE.fullmatch(media):
        raise HTTPException(status_code=400, detail="Invalid asset media type")
    return media


def _validate_asset_path(asset_path: str) -> None:
    parts = asset_path.split("/")
    if (
        not asset_path
        or len(asset_path) > 512
        or asset_path.startswith("/")
        or "\\" in asset_path
        or "\x00" in asset_path
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise HTTPException(status_code=400, detail="Invalid asset path")


def _scene_out(s: Scene) -> SceneOut:
    return SceneOut(
        id=s.id,
        owner_id=s.owner_id,
        title=s.title,
        description=s.description,
        visibility=s.visibility,
        status=s.status,
        current_revision=s.current_revision,
        approved_revision=s.approved_revision,
        source_scene_id=s.source_scene_id,
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


@router.post("", response_model=SceneOut, status_code=201)
def create_scene(
    body: SceneCreate,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> SceneOut:
    scene_id = new_opaque_id("scene_")
    scene = Scene(
        id=scene_id,
        owner_id=owner_id,
        title=body.title.strip(),
        description=body.description or "",
        visibility=body.visibility,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)
    return _scene_out(scene)


@router.get("", response_model=list[SceneOut])
def list_scenes(
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> list[SceneOut]:
    rows = db.query(Scene).filter(Scene.owner_id == owner_id).order_by(Scene.updated_at.desc()).all()
    return [_scene_out(s) for s in rows]


@router.get("/{scene_id}", response_model=SceneOut)
def get_scene(
    scene_id: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> SceneOut:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    return _scene_out(scene)


@router.patch("/{scene_id}", response_model=SceneOut)
def update_scene(
    scene_id: str,
    body: SceneUpdate,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> SceneOut:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    if body.title is not None:
        scene.title = body.title.strip()
    if body.description is not None:
        scene.description = body.description
    if body.visibility is not None:
        scene.visibility = body.visibility
    if body.status is not None:
        raise HTTPException(status_code=403, detail="Only InRealm administrators can approve or unpublish a Scene")
    scene.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(scene)
    return _scene_out(scene)


@router.post("/{scene_id}/duplicate", response_model=SceneOut, status_code=201)
def duplicate_scene(
    scene_id: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> SceneOut:
    source = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="Scene not found")

    source_revision = None
    if source.current_revision > 0:
        source_revision = (
            db.query(SceneRevision)
            .filter(
                SceneRevision.scene_id == source.id,
                SceneRevision.revision_number == source.current_revision,
            )
            .one_or_none()
        )
    protected_digests = {asset.sha256 for asset in source.assets}
    if source_revision is not None:
        protected_digests.update(link.sha256 for link in source_revision.asset_links)

    # Every new Asset and RevisionAsset reference is created while holding
    # the same digest locks used by uploads and the future collector.
    with digest_locks(protected_digests):
        new_id = new_opaque_id("scene_")
        copy = Scene(
            id=new_id,
            owner_id=owner_id,
            title=f"{source.title} (copy)",
            description=source.description,
            visibility=source.visibility,
            status="draft",
            source_scene_id=source.id,
        )
        db.add(copy)
        for asset in source.assets:
            db.add(
                Asset(
                    scene_id=new_id,
                    asset_path=asset.asset_path,
                    sha256=asset.sha256,
                    size_bytes=asset.size_bytes,
                    media_type=asset.media_type,
                )
            )
        if source_revision is not None:
            manifest = json.loads(source_revision.manifest_json)
            if "scene" in manifest and isinstance(manifest["scene"], dict):
                manifest["scene"]["id"] = new_id
                manifest["scene"]["sourceSceneId"] = source.id
                manifest["scene"]["title"] = copy.title
            new_rev = SceneRevision(
                scene_id=new_id,
                revision_number=1,
                manifest_json=json.dumps(manifest, ensure_ascii=False),
            )
            db.add(new_rev)
            db.flush()
            for link in source_revision.asset_links:
                db.add(
                    RevisionAsset(
                        revision_id=new_rev.id,
                        asset_path=link.asset_path,
                        sha256=link.sha256,
                        size_bytes=link.size_bytes,
                        media_type=link.media_type,
                    )
                )
            copy.current_revision = 1
        db.commit()
        db.refresh(copy)
        return _scene_out(copy)


@router.get(
    "/{scene_id}/assets",
    response_model=SceneAssetInventoryOut,
    responses={401: {"description": "Owner authentication required"}, 404: {"description": "Scene not found"}},
)
def list_scene_assets(
    scene_id: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> SceneAssetInventoryOut:
    """List uploaded assets and immutable revision references for one owned Scene."""
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")

    # Asset rows include uploads not yet used by a revision. RevisionAsset rows
    # are the authoritative immutable history and are included independently
    # so the inventory does not hide a historical reference if metadata drifted.
    inventory: dict[tuple[str, str], dict] = {}
    uploaded = (
        db.query(Asset)
        .filter(Asset.scene_id == scene_id)
        .order_by(Asset.asset_path.asc(), Asset.created_at.desc(), Asset.id.desc())
        .all()
    )
    for row in uploaded:
        key = (row.asset_path, row.sha256)
        entry = inventory.setdefault(key, {
            "path": row.asset_path,
            "sha256": row.sha256,
            "size_bytes": row.size_bytes,
            "media_type": row.media_type,
            "uploaded_at": row.created_at,
            "revision_numbers": set(),
        })
        if entry["uploaded_at"] is None or row.created_at > entry["uploaded_at"]:
            entry["uploaded_at"] = row.created_at

    referenced = (
        db.query(RevisionAsset, SceneRevision.revision_number)
        .join(SceneRevision, RevisionAsset.revision_id == SceneRevision.id)
        .filter(SceneRevision.scene_id == scene_id)
        .order_by(RevisionAsset.asset_path.asc(), SceneRevision.revision_number.asc())
        .all()
    )
    for link, revision_number in referenced:
        key = (link.asset_path, link.sha256)
        entry = inventory.setdefault(key, {
            "path": link.asset_path,
            "sha256": link.sha256,
            "size_bytes": link.size_bytes,
            "media_type": link.media_type,
            "uploaded_at": None,
            "revision_numbers": set(),
        })
        entry["revision_numbers"].add(revision_number)

    current_revision = (
        db.query(SceneRevision)
        .filter(
            SceneRevision.scene_id == scene_id,
            SceneRevision.revision_number == scene.current_revision,
        )
        .one_or_none()
        if scene.current_revision > 0 else None
    )
    current_links: dict[str, RevisionAsset] = {}
    manifest_references: list[dict] = []
    missing_revision_links: list[str] = []
    missing_metadata_assets: list[str] = []
    manifest_validation_error: str | None = None

    if scene.current_revision > 0 and current_revision is None:
        manifest_validation_error = "Current revision record is missing"

    if current_revision is not None:
        try:
            from packages.scene_pack.inrealm_scene_pack import validate_manifest

            manifest = json.loads(current_revision.manifest_json)
            manifest_paths = sorted(validate_manifest(manifest))
            current_rows = (
                db.query(RevisionAsset)
                .filter(RevisionAsset.revision_id == current_revision.id)
                .all()
            )
            current_links = {row.asset_path: row for row in current_rows}
            uploaded_pairs = {(row.asset_path, row.sha256) for row in uploaded}
            for path in manifest_paths:
                link = current_links.get(path)
                if link is None:
                    missing_revision_links.append(path)
                metadata_present = bool(
                    link and (path, link.sha256) in uploaded_pairs
                )
                if link and not metadata_present:
                    missing_metadata_assets.append(path)
                manifest_references.append({
                    "path": path,
                    "sha256": link.sha256 if link else None,
                    "revision_linked": link is not None,
                    "upload_metadata_present": metadata_present,
                })
        except Exception as exc:
            # Preserve the inventory even if persisted manifest metadata is
            # unexpectedly invalid; surface the issue instead of hiding it.
            manifest_validation_error = str(exc)

    current_pairs = {
        (path, row.sha256) for path, row in current_links.items()
    }

    assets = [
        SceneAssetOut(
            path=entry["path"],
            sha256=entry["sha256"],
            size_bytes=entry["size_bytes"],
            media_type=entry["media_type"],
            uploaded_at=entry["uploaded_at"],
            referenced_by_revisions=sorted(entry["revision_numbers"]),
            referenced=bool(entry["revision_numbers"]),
            current_revision_referenced=(entry["path"], entry["sha256"]) in current_pairs,
        )
        for _, entry in sorted(inventory.items(), key=lambda item: (item[0][0], item[0][1]))
    ]
    referenced_count = sum(asset.referenced for asset in assets)
    return SceneAssetInventoryOut(
        scene_id=scene_id,
        current_revision=scene.current_revision,
        total_assets=len(assets),
        referenced_assets=referenced_count,
        unreferenced_assets=len(assets) - referenced_count,
        manifest_references=manifest_references,
        manifest_missing_revision_links=missing_revision_links,
        manifest_missing_metadata_assets=missing_metadata_assets,
        manifest_validation_error=manifest_validation_error,
        assets=assets,
    )



@router.post("/{scene_id}/assets/integrity-audit", response_model=AssetIntegrityAuditOut)
def audit_scene_asset_integrity(
    scene_id: str,
    body: AssetIntegrityAuditIn,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> AssetIntegrityAuditOut:
    """Read-only, bounded verification of this owner's Scene-referenced blobs."""
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")

    # Separate owner+scene buckets prevent one tenant from consuming another's audit budget.
    check_rate_scopes([(f"asset-integrity:{owner_id}:{scene_id}", 6)], window_s=60)

    entries: dict[str, dict] = {}
    uploaded = db.query(Asset).filter(Asset.scene_id == scene_id).all()
    for row in uploaded:
        item = entries.setdefault(row.sha256, {
            "sha256": row.sha256, "size_bytes": row.size_bytes, "paths": set(), "revisions": set()
        })
        item["paths"].add(row.asset_path)
    linked = (
        db.query(RevisionAsset, SceneRevision.revision_number)
        .join(SceneRevision, RevisionAsset.revision_id == SceneRevision.id)
        .filter(SceneRevision.scene_id == scene_id)
        .all()
    )
    for link, revision_number in linked:
        item = entries.setdefault(link.sha256, {
            "sha256": link.sha256, "size_bytes": link.size_bytes, "paths": set(), "revisions": set()
        })
        item["paths"].add(link.asset_path)
        item["revisions"].add(revision_number)

    digests = sorted(entries)
    selected = digests[body.offset:body.offset + body.limit]
    report = verify_referenced_blobs(selected, storage.get_bytes)
    status_by_digest = {}
    for status_name in ("verified", "missing", "corrupt", "unavailable"):
        for digest in report[status_name]:
            status_by_digest[digest] = status_name

    items = [
        AssetIntegrityAuditItem(
            sha256=digest,
            size_bytes=entries[digest]["size_bytes"],
            paths=sorted(entries[digest]["paths"]),
            referenced_by_revisions=sorted(entries[digest]["revisions"]),
            status=status_by_digest[digest],
        )
        for digest in selected
    ]
    return AssetIntegrityAuditOut(
        scene_id=scene_id,
        offset=body.offset,
        limit=body.limit,
        total_digests=len(digests),
        checked_count=report["checked_count"],
        verified_count=report["verified_count"],
        missing_count=report["missing_count"],
        corrupt_count=report["corrupt_count"],
        unavailable_count=report["unavailable_count"],
        has_more=body.offset + len(selected) < len(digests),
        read_only=True,
        deletion_performed=False,
        assets=items,
    )


@router.post(
    "/{scene_id}/assets/repair/{asset_path:path}",
    response_model=AssetRepairOut,
    responses={
        400: {"description": "Invalid asset path"},
        401: {"description": "Owner authentication required"},
        404: {"description": "Scene or immutable revision asset reference not found"},
        413: {"description": "Uploaded asset exceeds the configured size limit"},
        422: {"description": "Invalid digest or uploaded bytes do not match immutable revision metadata"},
        429: {"description": "Owner/Scene repair rate limit exceeded"},
        503: {"description": "Storage could not write or verify the restored object"},
    },
)
async def repair_referenced_asset(
    scene_id: str,
    asset_path: str,
    revision_number: int,
    sha256: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
) -> AssetRepairOut:
    """Restore a missing/corrupt content-addressed object from an exact immutable revision reference."""
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    _validate_asset_path(asset_path)
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise HTTPException(status_code=422, detail="Invalid SHA-256 digest")
    check_rate_scopes([(f"asset-repair:{owner_id}:{scene_id}", 2)], window_s=60)

    reference = (
        db.query(RevisionAsset)
        .join(SceneRevision, RevisionAsset.revision_id == SceneRevision.id)
        .filter(
            SceneRevision.scene_id == scene_id,
            SceneRevision.revision_number == revision_number,
            RevisionAsset.asset_path == asset_path,
            RevisionAsset.sha256 == sha256,
        )
        .one_or_none()
    )
    if reference is None:
        raise HTTPException(status_code=404, detail="Immutable revision asset reference not found")

    data = await file.read(MAX_ASSET_BYTES + 1)
    if len(data) > MAX_ASSET_BYTES:
        raise HTTPException(status_code=413, detail=f"Asset exceeds {MAX_ASSET_BYTES} byte limit")
    if len(data) != reference.size_bytes:
        raise HTTPException(status_code=422, detail="Uploaded size does not match immutable revision metadata")
    if storage.sha256_bytes(data) != sha256:
        raise HTTPException(status_code=422, detail="Uploaded bytes do not match the immutable SHA-256 digest")

    # Only the exact bytes already named by immutable history can be restored.
    # This path deliberately does not create/update Asset, RevisionAsset or quota rows.
    with digest_lock(sha256):
        try:
            stored_digest = storage.put_bytes(data)
            if stored_digest != sha256:
                raise HTTPException(status_code=503, detail="Storage did not confirm the expected content digest")
            verified = storage.get_bytes(sha256)
        except HTTPException:
            raise
        except Exception:
            # Keep provider details out of the public response.
            raise HTTPException(status_code=503, detail="Storage could not write or verify the restored object") from None
        if verified is None or storage.sha256_bytes(verified) != sha256 or verified != data:
            raise HTTPException(status_code=503, detail="Stored object could not be verified after repair")

    return AssetRepairOut(
        scene_id=scene_id,
        asset_path=asset_path,
        revision_number=revision_number,
        sha256=sha256,
        size_bytes=len(data),
        restored=True,
        history_modified=False,
        quota_modified=False,
    )


@router.put("/{scene_id}/assets/{asset_path:path}")
async def upload_asset(
    scene_id: str,
    asset_path: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
) -> dict:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    _validate_asset_path(asset_path)
    # Read at most one byte over the configured limit; never buffer an unbounded upload.
    data = await file.read(MAX_ASSET_BYTES + 1)
    if len(data) > MAX_ASSET_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Asset exceeds {MAX_ASSET_BYTES} byte limit",
        )
    # Validate metadata before writing bytes to object storage; rejected requests
    # must not create unreferenced content-addressed objects.
    media = _normalize_media_type(file.content_type)
    # Compute the content address first, then reserve/register quota inside
    # the database transaction before writing the object. This prevents a
    # quota-rejected upload from creating an unbilled storage object.
    digest = storage.sha256_bytes(data)
    intent_id = new_opaque_id("upload_")
    intent = build_upload_intent(
        intent_id=intent_id, sha256=digest, owner_id=owner_id,
        scene_id=scene_id, asset_path=asset_path, size_bytes=len(data),
        media_type=media,
    )

    # Persist the intent before object-store I/O. The dedicated digest lock
    # remains held across ORM commits and storage writes.
    with digest_lock(digest):
        db.add(intent)
        db.commit()
        try:
            register_asset(
                db, owner_id=owner_id, scene_id=scene_id,
                asset_path=asset_path, sha256=digest,
                size_bytes=len(data), media_type=media,
            )
            stored_digest = storage.put_bytes(data)
            if stored_digest != digest:
                raise RuntimeError("Storage returned a digest that does not match the upload")
            if not transition_upload_intent(
                db, intent_id=intent_id, expected_state="pending", next_state="stored",
            ):
                raise RuntimeError("Upload intent changed before storage commit")
            # Asset/quota rows and the stored intent become durable together.
            db.commit()
            if not transition_upload_intent(
                db, intent_id=intent_id, expected_state="stored", next_state="committed",
            ):
                raise RuntimeError("Upload intent changed before finalization")
            db.commit()
        except ValueError as exc:
            db.rollback()
            try:
                if transition_upload_intent(
                    db, intent_id=intent_id, expected_state="pending", next_state="failed",
                ):
                    db.commit()
            except Exception:
                db.rollback()
            if "exceeds" in str(exc).lower():
                raise HTTPException(status_code=413, detail=str(exc)) from exc
            raise
        except Exception:
            db.rollback()
            # Leave a crash-window intent for reconciliation if the blob may
            # have been stored; never delete content-addressed bytes here.
            try:
                if transition_upload_intent(
                    db, intent_id=intent_id, expected_state="pending", next_state="failed",
                ):
                    db.commit()
            except Exception:
                db.rollback()
            raise
    return {
        "scene_id": scene_id,
        "asset_path": asset_path,
        "sha256": digest,
        "size_bytes": len(data),
        "media_type": media,
    }


@router.post("/{scene_id}/terrain-water", response_model=RevisionOut, status_code=201)
async def upload_terrain_water_revision(
    scene_id: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
    scene_json: UploadFile = File(...),
    water_json: UploadFile = File(...),
    heightmap: UploadFile = File(...),
    splatmap: UploadFile = File(...),
) -> RevisionOut:
    """Upload Scene Pack v2 terrain/water files and atomically register a revision."""
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")

    try:
        scene_bytes = await scene_json.read(1 * 1024 * 1024 + 1)
        water_bytes = await water_json.read(1 * 1024 * 1024 + 1)
        height_bytes = await heightmap.read(MAX_ASSET_BYTES + 1)
        splat_bytes = await splatmap.read(MAX_ASSET_BYTES + 1)
        if len(scene_bytes) > 1 * 1024 * 1024 or len(water_bytes) > 1 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Scene or water JSON exceeds 1 MiB")
        if len(height_bytes) > MAX_ASSET_BYTES or len(splat_bytes) > MAX_ASSET_BYTES:
            raise HTTPException(status_code=413, detail=f"Terrain PNG exceeds {MAX_ASSET_BYTES} byte limit")
        scene_document = json.loads(scene_bytes.decode("utf-8"))
        water_document = json.loads(water_bytes.decode("utf-8"))
    except HTTPException:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Scene and water files must be valid UTF-8 JSON") from exc

    manifest = {
        "format": "inrealm-scene-pack",
        "formatVersion": 2,
        "scene": {"id": scene_id, "title": scene.title},
        "sceneDocument": scene_document,
        "waterDocument": water_document,
    }
    try:
        from packages.scene_pack.inrealm_scene_pack import (
            validate_asset_bytes,
            validate_manifest,
        )
        validate_manifest(manifest)
        expected_resolution = scene_document["terrain"]["resolution"]
        validate_asset_bytes("terrain/heightmap.png", height_bytes, expected_resolution=expected_resolution)
        validate_asset_bytes("terrain/splatmap.png", splat_bytes, expected_resolution=expected_resolution)
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="Scene Pack validator is unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid Scene Pack v2 terrain/water data: {exc}") from exc

    uploads = (
        ("scene.json", scene_json, scene_bytes),
        ("water/water.json", water_json, water_bytes),
        ("terrain/heightmap.png", heightmap, height_bytes),
        ("terrain/splatmap.png", splatmap, splat_bytes),
    )
    for path, upload, _payload in uploads:
        await upload.seek(0)
        await upload_asset(scene_id, path, owner_id, db, upload)

    # Additional sceneDocument.assets are uploaded separately through the regular
    # asset endpoint; create_revision verifies their ownership and storage presence.
    return create_revision(scene_id, RevisionCreate(manifest=manifest), owner_id, db)


@router.post("/{scene_id}/revisions", response_model=RevisionOut, status_code=201)
def create_revision(
    scene_id: str,
    body: RevisionCreate,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> RevisionOut:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")

    # Validate manifest with the shared Scene Pack library when available
    try:
        from packages.scene_pack.inrealm_scene_pack import (
            ScenePackError,
            validate_asset_bytes,
            validate_manifest,
        )

        refs = validate_manifest(body.manifest)
    except ImportError as exc:
        # Publishing must fail closed: the fallback path list would skip the
        # shared schema's full validation and could publish malformed manifests.
        raise HTTPException(
            status_code=503,
            detail="Scene Pack validator is unavailable",
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid manifest: {exc}") from exc

    # Ensure every referenced asset exists for this scene
    expected_terrain_resolution = (
        body.manifest["sceneDocument"]["terrain"]["resolution"]
        if body.manifest.get("formatVersion") == 2 else None
    )
    asset_map: dict[str, Asset] = {}
    for path in refs:
        # Prefer the newest matching path (highest id)
        row = (
            db.query(Asset)
            .filter(Asset.scene_id == scene_id, Asset.asset_path == path)
            .order_by(Asset.id.desc())
            .first()
        )
        if not row or not storage.exists(row.sha256):
            raise HTTPException(status_code=422, detail=f"Missing asset for path: {path}")
        # Scene Pack rules also apply to direct Cloud API uploads. Validate
        # glTF/GLB payloads at publish time so external buffer/image URIs
        # cannot bypass the self-contained asset policy.
        if (
            (path.startswith("assets/models/") and path.lower().endswith((".gltf", ".glb")))
            or path in ("terrain/heightmap.png", "terrain/splatmap.png")
        ):
            asset_data = storage.get_bytes(row.sha256)
            if asset_data is None:
                raise HTTPException(status_code=422, detail=f"Missing model bytes for path: {path}")
            try:
                validate_asset_bytes(path, asset_data, expected_resolution=expected_terrain_resolution)
            except ScenePackError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"Invalid model asset {path}: {exc}",
                ) from exc
        asset_map[path] = row

    if body.manifest.get("formatVersion") == 2:
        for path, expected_document in (
            ("scene.json", body.manifest.get("sceneDocument")),
            ("water/water.json", body.manifest.get("waterDocument")),
        ):
            row = asset_map[path]
            payload = storage.get_bytes(row.sha256)
            if payload is None:
                raise HTTPException(status_code=422, detail=f"Missing JSON asset bytes for path: {path}")
            try:
                actual_document = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=422, detail=f"Invalid JSON asset: {path}") from exc
            if actual_document != expected_document:
                raise HTTPException(status_code=422, detail=f"JSON asset does not match revision manifest: {path}")

    with digest_locks({asset.sha256 for asset in asset_map.values()}):
        # Claim the next revision number with compare-and-swap. Without this
        # conditional write, two concurrent publishes can both select the same
        # revision number and race into the unique constraint.
        previous_rev = scene.current_revision
        next_rev = previous_rev + 1
        now = datetime.now(timezone.utc)
        claimed = db.execute(
            update(Scene)
            .where(
                Scene.id == scene_id,
                Scene.owner_id == owner_id,
                Scene.current_revision == previous_rev,
            )
            .values(current_revision=next_rev, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Scene revision changed; reload and retry",
            )
    
        # Stamp scene identity into manifest
        manifest = dict(body.manifest)
        scene_block = dict(manifest.get("scene") or {})
        scene_block["id"] = scene_id
        scene_block.setdefault("title", scene.title)
        scene_block["updatedAt"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        if "createdAt" not in scene_block:
            scene_block["createdAt"] = scene.created_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest["scene"] = scene_block
    
        rev = SceneRevision(
            scene_id=scene_id,
            revision_number=next_rev,
            manifest_json=json.dumps(manifest, ensure_ascii=False),
        )
        db.add(rev)
        db.flush()
        for path, asset in asset_map.items():
            db.add(
                RevisionAsset(
                    revision_id=rev.id,
                    asset_path=path,
                    sha256=asset.sha256,
                    size_bytes=asset.size_bytes,
                    media_type=asset.media_type,
                )
            )
        db.commit()
        db.refresh(rev)
        return RevisionOut(
            scene_id=scene_id,
            revision_number=next_rev,
            manifest=manifest,
            created_at=rev.created_at,
        )
    

@router.get("/{scene_id}/revisions", response_model=list[RevisionOut])
def list_revisions(
    scene_id: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> list[RevisionOut]:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    rows = (
        db.query(SceneRevision)
        .filter(SceneRevision.scene_id == scene_id)
        .order_by(SceneRevision.revision_number.desc())
        .all()
    )
    return [
        RevisionOut(
            scene_id=scene_id,
            revision_number=row.revision_number,
            manifest=json.loads(row.manifest_json),
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post(
    "/{scene_id}/revisions/{revision_number}/restore",
    response_model=RevisionOut,
    status_code=201,
)
def restore_revision(
    scene_id: str,
    revision_number: int,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> RevisionOut:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    source = (
        db.query(SceneRevision)
        .filter(
            SceneRevision.scene_id == scene_id,
            SceneRevision.revision_number == revision_number,
        )
        .one_or_none()
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Revision not found")

    source_links = (
        db.query(RevisionAsset)
        .filter(RevisionAsset.revision_id == source.id)
        .order_by(RevisionAsset.asset_path.asc())
        .all()
    )
    source_assets = {link.asset_path: link for link in source_links}
    manifest = json.loads(source.manifest_json)
    try:
        from packages.scene_pack.inrealm_scene_pack import (
            ScenePackError,
            validate_asset_bytes,
            validate_manifest,
        )

        refs = validate_manifest(manifest)
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail="Scene Pack validator is unavailable",
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid historical manifest: {exc}") from exc

    if set(refs) != set(source_assets):
        raise HTTPException(
            status_code=422,
            detail="Historical revision asset snapshot does not match its manifest",
        )

    for asset_path, link in source_assets.items():
        if not storage.exists(link.sha256):
            raise HTTPException(status_code=422, detail=f"Historical asset is unavailable: {asset_path}")
        if asset_path.startswith("assets/models/") and asset_path.lower().endswith((".gltf", ".glb")):
            asset_data = storage.get_bytes(link.sha256)
            if asset_data is None:
                raise HTTPException(status_code=422, detail=f"Historical model bytes are unavailable: {asset_path}")
            try:
                validate_asset_bytes(asset_path, asset_data)
            except ScenePackError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"Invalid historical model asset {asset_path}: {exc}",
                ) from exc

    with digest_locks({link.sha256 for link in source_links}):
        previous_rev = scene.current_revision
        next_rev = previous_rev + 1
        now = datetime.now(timezone.utc)
        claimed = db.execute(
            update(Scene)
            .where(
                Scene.id == scene_id,
                Scene.owner_id == owner_id,
                Scene.current_revision == previous_rev,
            )
            .values(current_revision=next_rev, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Scene revision changed; reload and retry",
            )

        restored_manifest = dict(manifest)
        scene_block = dict(restored_manifest.get("scene") or {})
        scene_block["id"] = scene_id
        scene_block.setdefault("title", scene.title)
        scene_block["updatedAt"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        restored_manifest["scene"] = scene_block
        restored = SceneRevision(
            scene_id=scene_id,
            revision_number=next_rev,
            manifest_json=json.dumps(restored_manifest, ensure_ascii=False),
        )
        db.add(restored)
        db.flush()
        for link in source_links:
            db.add(
                RevisionAsset(
                    revision_id=restored.id,
                    asset_path=link.asset_path,
                    sha256=link.sha256,
                    size_bytes=link.size_bytes,
                    media_type=link.media_type,
                )
            )
        db.commit()
        db.refresh(restored)
        return RevisionOut(
            scene_id=scene_id,
            revision_number=next_rev,
            manifest=restored_manifest,
            created_at=restored.created_at,
        )


def _manifest_changed_paths(left: object, right: object, path: str = "") -> list[str]:
    if type(left) is not type(right):
        return [path or "/"]
    if isinstance(left, dict):
        changed: list[str] = []
        keys = sorted(set(left) | set(right))
        for key in keys:
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            child = f"{path}/{escaped}"
            if key not in left or key not in right:
                changed.append(child)
            else:
                changed.extend(_manifest_changed_paths(left[key], right[key], child))
        return changed
    if isinstance(left, list):
        if left == right:
            return []
        return [path or "/"]
    return [] if left == right else [path or "/"]


@router.get(
    "/{scene_id}/revisions/{from_revision}/compare/{to_revision}",
    response_model=RevisionCompareOut,
)
def compare_revisions(
    scene_id: str,
    from_revision: int,
    to_revision: int,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> RevisionCompareOut:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    if from_revision < 1 or to_revision < 1 or from_revision == to_revision:
        raise HTTPException(status_code=422, detail="Two distinct positive revision numbers are required")

    revisions = (
        db.query(SceneRevision)
        .filter(
            SceneRevision.scene_id == scene_id,
            SceneRevision.revision_number.in_([from_revision, to_revision]),
        )
        .all()
    )
    by_number = {row.revision_number: row for row in revisions}
    if from_revision not in by_number or to_revision not in by_number:
        raise HTTPException(status_code=404, detail="Revision not found")

    left = by_number[from_revision]
    right = by_number[to_revision]
    left_manifest = json.loads(left.manifest_json)
    right_manifest = json.loads(right.manifest_json)
    left_assets = {
        row.asset_path: row.sha256
        for row in db.query(RevisionAsset).filter(RevisionAsset.revision_id == left.id).all()
    }
    right_assets = {
        row.asset_path: row.sha256
        for row in db.query(RevisionAsset).filter(RevisionAsset.revision_id == right.id).all()
    }

    added = [
        {"path": path, "to_sha256": right_assets[path]}
        for path in sorted(set(right_assets) - set(left_assets))
    ]
    removed = [
        {"path": path, "from_sha256": left_assets[path]}
        for path in sorted(set(left_assets) - set(right_assets))
    ]
    changed = [
        {
            "path": path,
            "from_sha256": left_assets[path],
            "to_sha256": right_assets[path],
        }
        for path in sorted(set(left_assets) & set(right_assets))
        if left_assets[path] != right_assets[path]
    ]
    return RevisionCompareOut(
        scene_id=scene_id,
        from_revision=from_revision,
        to_revision=to_revision,
        manifest_changed_paths=_manifest_changed_paths(left_manifest, right_manifest),
        assets_added=added,
        assets_removed=removed,
        assets_changed=changed,
    )


@router.get("/{scene_id}/revisions/{revision_number}", response_model=RevisionOut)
def get_revision(
    scene_id: str,
    revision_number: int,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> RevisionOut:
    scene = db.query(Scene).filter(Scene.id == scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    rev = (
        db.query(SceneRevision)
        .filter(SceneRevision.scene_id == scene_id, SceneRevision.revision_number == revision_number)
        .one_or_none()
    )
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")
    return RevisionOut(
        scene_id=scene_id,
        revision_number=rev.revision_number,
        manifest=json.loads(rev.manifest_json),
        created_at=rev.created_at,
    )