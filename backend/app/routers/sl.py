"""Second Life region presence handoff."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import PREVIEW_TICKET_TTL, PUBLIC_BASE_URL
from ..database import get_db
from ..models import GatewayCredential, PreviewTicket, RegionBinding, Scene, SceneRevision
from ..schemas import RegionPresenceRequest, RegionPresenceResponse
from ..security import hash_token, new_opaque_id, resolve_gateway
from ..services.rate_limit import check_rate

router = APIRouter(prefix="/api/v1/sl", tags=["secondlife"])


@router.post("/region-presence", response_model=RegionPresenceResponse)
def region_presence(
    body: RegionPresenceRequest,
    gateway: GatewayCredential = Depends(resolve_gateway),
    db: Session = Depends(get_db),
) -> RegionPresenceResponse:
    # Rate limit per gateway + avatar
    check_rate(f"presence:{gateway.id}:{body.avatar_id}")

    binding = (
        db.query(RegionBinding)
        .filter(
            RegionBinding.gateway_id == gateway.id,
            RegionBinding.enabled.is_(True),
        )
        .order_by(RegionBinding.id.desc())
        .first()
    )
    if not binding:
        raise HTTPException(status_code=404, detail="No published Scene mapping for this gateway")

    scene = db.query(Scene).filter(Scene.id == binding.scene_id).one_or_none()
    if not scene or scene.status != "published":
        raise HTTPException(status_code=404, detail="Bound Scene is not published")
    if scene.current_revision < 1:
        raise HTTPException(status_code=404, detail="Bound Scene has no revision")

    # Visibility: public/unlisted ok for visitor handoff; private still allowed when bound by owner gateway
    rev = (
        db.query(SceneRevision)
        .filter(
            SceneRevision.scene_id == scene.id,
            SceneRevision.revision_number == scene.current_revision,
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
        revision_number=scene.current_revision,
        avatar_id=body.avatar_id,
        gateway_id=gateway.id,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=PREVIEW_TICKET_TTL),
    )
    db.add(ticket)
    db.commit()

    url = f"{PUBLIC_BASE_URL}/preview/{raw_ticket}"
    return RegionPresenceResponse(avatar_id=body.avatar_id, url=url)