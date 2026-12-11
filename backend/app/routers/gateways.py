"""Gateway credentials and region bindings."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import GatewayCredential, RegionBinding, Scene
from ..schemas import BindingCreate, BindingOut, BindingUpdate, GatewayCreate, GatewayOut
from ..security import hash_token, new_opaque_id, require_owner

router = APIRouter(prefix="/api/v1", tags=["gateways"])


@router.post("/gateways", response_model=GatewayOut, status_code=201)
def create_gateway(
    body: GatewayCreate,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> GatewayOut:
    gateway_id = new_opaque_id("gw_")
    raw_token = new_opaque_id("gtk_", 24)
    row = GatewayCredential(
        id=gateway_id,
        owner_id=owner_id,
        token_hash=hash_token(raw_token),
        label=body.label or "",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return GatewayOut(
        id=row.id,
        label=row.label,
        token=raw_token,  # one-time reveal
        revoked=row.revoked,
        created_at=row.created_at,
    )


@router.get("/gateways", response_model=list[GatewayOut])
def list_gateways(
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> list[GatewayOut]:
    rows = db.query(GatewayCredential).filter(GatewayCredential.owner_id == owner_id).all()
    return [
        GatewayOut(id=r.id, label=r.label, token=None, revoked=r.revoked, created_at=r.created_at)
        for r in rows
    ]


@router.post("/gateways/{gateway_id}/revoke", response_model=GatewayOut)
def revoke_gateway(
    gateway_id: str,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> GatewayOut:
    row = (
        db.query(GatewayCredential)
        .filter(GatewayCredential.id == gateway_id, GatewayCredential.owner_id == owner_id)
        .one_or_none()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Gateway not found")
    row.revoked = True
    row.rotated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return GatewayOut(id=row.id, label=row.label, token=None, revoked=row.revoked, created_at=row.created_at)


@router.post("/bindings", response_model=BindingOut, status_code=201)
def create_binding(
    body: BindingCreate,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> BindingOut:
    gw = (
        db.query(GatewayCredential)
        .filter(GatewayCredential.id == body.gateway_id, GatewayCredential.owner_id == owner_id)
        .one_or_none()
    )
    if not gw or gw.revoked:
        raise HTTPException(status_code=404, detail="Gateway not found or revoked")
    scene = db.query(Scene).filter(Scene.id == body.scene_id, Scene.owner_id == owner_id).one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    binding = RegionBinding(
        gateway_id=body.gateway_id,
        scene_id=body.scene_id,
        region_name=body.region_name,
        region_corner=body.region_corner,
        enabled=body.enabled,
    )
    db.add(binding)
    db.commit()
    db.refresh(binding)
    return BindingOut(
        id=binding.id,
        gateway_id=binding.gateway_id,
        scene_id=binding.scene_id,
        region_name=binding.region_name,
        region_corner=binding.region_corner,
        enabled=binding.enabled,
    )


@router.get("/bindings", response_model=list[BindingOut])
def list_bindings(
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> list[BindingOut]:
    rows = (
        db.query(RegionBinding)
        .join(GatewayCredential)
        .filter(GatewayCredential.owner_id == owner_id)
        .all()
    )
    return [
        BindingOut(
            id=b.id,
            gateway_id=b.gateway_id,
            scene_id=b.scene_id,
            region_name=b.region_name,
            region_corner=b.region_corner,
            enabled=b.enabled,
        )
        for b in rows
    ]

@router.patch("/bindings/{binding_id}", response_model=BindingOut)
def update_binding(
    binding_id: int,
    body: BindingUpdate,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> BindingOut:
    row = (
        db.query(RegionBinding)
        .join(GatewayCredential)
        .filter(
            RegionBinding.id == binding_id,
            GatewayCredential.owner_id == owner_id,
        )
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Binding not found")
    row.enabled = body.enabled
    db.commit()
    db.refresh(row)
    return BindingOut(
        id=row.id,
        gateway_id=row.gateway_id,
        scene_id=row.scene_id,
        region_name=row.region_name,
        region_corner=row.region_corner,
        enabled=row.enabled,
    )


@router.delete("/bindings/{binding_id}", status_code=204, response_class=Response)
def delete_binding(
    binding_id: int,
    owner_id: Annotated[str, Depends(require_owner)],
    db: Session = Depends(get_db),
) -> Response:
    row = (
        db.query(RegionBinding)
        .join(GatewayCredential)
        .filter(
            RegionBinding.id == binding_id,
            GatewayCredential.owner_id == owner_id,
        )
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Binding not found")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
