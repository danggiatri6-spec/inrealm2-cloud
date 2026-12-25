"""Second Life region presence handoff."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import (
    PREVIEW_TICKET_TTL,
    PUBLIC_VIEWER_BASE_URL,
    REGION_PRESENCE_AVATAR_RATE_PER_MINUTE,
    REGION_PRESENCE_RATE_PER_MINUTE,
)
from ..database import get_db
from ..models import GatewayCredential, PreviewTicket, RegionBinding, Scene, SceneRevision
from ..schemas import RegionPresenceRequest, RegionPresenceResponse
from ..security import hash_token, new_opaque_id, resolve_gateway
from ..services.rate_limit import check_rate_scopes

router = APIRouter(prefix="/api/v1/sl", tags=["secondlife"])


def _normalize_region_corner(value: str) -> tuple[float, float, float] | str:
    raw = value.strip()
    if not raw:
        return ""
    try:
        parts = raw.strip("<>").split(",")
        if len(parts) != 3:
            return raw.casefold()
        return tuple(round(float(part.strip()), 3) for part in parts)
    except ValueError:
        return raw.casefold()


def _select_region_binding(
    db: Session,
    gateway_id: str,
    region_name: str,
    region_corner: str,
) -> RegionBinding | None:
    candidates = (
        db.query(RegionBinding)
        .filter(
            RegionBinding.gateway_id == gateway_id,
            RegionBinding.enabled.is_(True),
        )
        .order_by(RegionBinding.id.desc())
        .all()
    )
    requested_corner = _normalize_region_corner(region_corner)
    matches: list[tuple[int, int, RegionBinding]] = []
    for candidate in candidates:
        candidate_name = candidate.region_name.strip()
        candidate_corner = candidate.region_corner.strip()
        if candidate_name and candidate_name.casefold() != region_name.strip().casefold():
            continue
        if candidate_corner and _normalize_region_corner(candidate_corner) != requested_corner:
            continue
        specificity = int(bool(candidate_name)) + int(bool(candidate_corner))
        matches.append((specificity, candidate.id, candidate))
    if not matches:
        return None
    return max(matches, key=lambda item: (item[0], item[1]))[2]


@router.post("/region-presence", response_model=RegionPresenceResponse)
def region_presence(
    body: RegionPresenceRequest,
    gateway: GatewayCredential = Depends(resolve_gateway),
    db: Session = Depends(get_db),
) -> RegionPresenceResponse:
    # The gateway cap protects the service; the per-avatar cap prevents one
    # client from exhausting the aggregate allowance. Hash untrusted avatar IDs.
    import hashlib

    avatar_scope = hashlib.sha256(body.avatar_id.encode("utf-8")).hexdigest()
    check_rate_scopes(
        [
            (f"presence:{{{gateway.id}}}:gateway", REGION_PRESENCE_RATE_PER_MINUTE),
            (
                f"presence:{{{gateway.id}}}:avatar:{avatar_scope}",
                REGION_PRESENCE_AVATAR_RATE_PER_MINUTE,
            ),
        ]
    )

    binding = _select_region_binding(
        db,
        gateway.id,
        body.region_name,
        body.region_corner,
    )
    if not binding:
        raise HTTPException(status_code=404, detail="No published Scene mapping for this gateway")

    scene = db.query(Scene).filter(Scene.id == binding.scene_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Bound Scene is not published")
    # Older clients may send this informational field. If present, it must
    # match the owner derived from the authenticated gateway; it is never trusted
    # as an authorization source.
    if body.gateway_owner_id is not None and body.gateway_owner_id != gateway.owner_id:
        raise HTTPException(status_code=404, detail="No published Scene mapping for this gateway")

    # Enforce tenant ownership again at the trust boundary; do not rely only on
    # the owner-scoped binding creation endpoint or imported database state.
    if scene.owner_id != gateway.owner_id:
        raise HTTPException(status_code=404, detail="No published Scene mapping for this gateway")
    if scene.status != "published":
        raise HTTPException(status_code=404, detail="Bound Scene is not published")
    # A published Scene is not automatically shareable: private visibility
    # must remain private even when a region binding exists.
    if scene.visibility not in {"unlisted", "public"}:
        raise HTTPException(status_code=404, detail="No published Scene mapping for this gateway")
    if scene.approved_revision < 1:
        raise HTTPException(status_code=404, detail="Bound Scene has no approved revision")

    rev = (
        db.query(SceneRevision)
        .filter(
            SceneRevision.scene_id == scene.id,
            SceneRevision.revision_number == scene.approved_revision,
        )
        .one_or_none()
    )
    if not rev:
        raise HTTPException(status_code=404, detail="Scene revision missing")

    raw_ticket = new_opaque_id("tkt_", 24)
    ticket = PreviewTicket(
        id=new_opaque_id("pt_"),
        ticket_hash=hash_token(raw_ticket),
        scene_id=scene.id,
        revision_number=scene.approved_revision,
        avatar_id=avatar_scope,  # retain only a one-way hash of the external SL identifier
        gateway_id=gateway.id,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=PREVIEW_TICKET_TTL),
    )
    db.add(ticket)
    db.commit()

    url = f"{PUBLIC_VIEWER_BASE_URL}/preview/{raw_ticket}"
    return RegionPresenceResponse(avatar_id=body.avatar_id, url=url)
