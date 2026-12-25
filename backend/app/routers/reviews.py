"""InRealm-only Scene revision moderation. Owner credentials cannot approve publication."""
from __future__ import annotations

import hmac
import json
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from ..config import REVIEW_API_KEY
from ..database import get_db
from ..models import Scene, SceneRevision, SceneRevisionReview
from ..schemas import RevisionReviewIn, RevisionReviewOut

router = APIRouter(prefix="/api/v1/admin/scenes", tags=["scene moderation"])


def require_reviewer(
    x_review_key: Annotated[str | None, Header(alias="X-InRealm-Review-Key")] = None,
) -> None:
    if not REVIEW_API_KEY:
        raise HTTPException(status_code=503, detail="InRealm scene review is not configured")
    if not x_review_key or not hmac.compare_digest(x_review_key, REVIEW_API_KEY):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid InRealm review credential")


@router.get("/pending-revisions")
def list_pending_revisions(
    _: None = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Return each scene's latest unreviewed revision for the InRealm admin queue."""
    scenes = (
        db.query(Scene)
        .filter(Scene.current_revision > Scene.approved_revision)
        .order_by(Scene.updated_at.asc())
        .all()
    )
    pending: list[dict] = []
    for scene in scenes:
        revision_number = scene.current_revision
        last_review = (
            db.query(SceneRevisionReview)
            .filter(
                SceneRevisionReview.scene_id == scene.id,
                SceneRevisionReview.revision_number == revision_number,
            )
            .order_by(SceneRevisionReview.id.desc())
            .first()
        )
        if last_review is not None:
            continue
        revision = (
            db.query(SceneRevision)
            .filter(
                SceneRevision.scene_id == scene.id,
                SceneRevision.revision_number == revision_number,
            )
            .one_or_none()
        )
        if revision is None:
            continue
        pending.append({
            "scene_id": scene.id,
            "owner_id": scene.owner_id,
            "title": scene.title,
            "revision_number": revision_number,
            "current_approved_revision": scene.approved_revision,
            "created_at": revision.created_at,
            "manifest": json.loads(revision.manifest_json),
        })
    return pending


@router.get("/{scene_id}/revisions/{revision_number}/reviews", response_model=list[RevisionReviewOut])
def get_revision_reviews(
    scene_id: str,
    revision_number: int,
    _: None = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> list[RevisionReviewOut]:
    scene = db.query(Scene).filter(Scene.id == scene_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    revision = (
        db.query(SceneRevision)
        .filter(SceneRevision.scene_id == scene_id, SceneRevision.revision_number == revision_number)
        .one_or_none()
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Scene revision not found")
    rows = (
        db.query(SceneRevisionReview)
        .filter(
            SceneRevisionReview.scene_id == scene_id,
            SceneRevisionReview.revision_number == revision_number,
        )
        .order_by(SceneRevisionReview.id.asc())
        .all()
    )
    return [
        RevisionReviewOut(
            scene_id=row.scene_id,
            revision_number=row.revision_number,
            decision=row.decision,
            reason=row.reason,
            approved_revision=scene.approved_revision,
            scene_status=scene.status,
            reviewed_at=row.reviewed_at,
        )
        for row in rows
    ]


@router.post("/{scene_id}/revisions/{revision_number}/approve", response_model=RevisionReviewOut)
def approve_revision(
    scene_id: str,
    revision_number: int,
    body: RevisionReviewIn,
    _: None = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> RevisionReviewOut:
    scene = db.query(Scene).filter(Scene.id == scene_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    if revision_number != scene.current_revision:
        raise HTTPException(status_code=409, detail="Only the latest pending revision can be approved")
    if revision_number <= scene.approved_revision:
        raise HTTPException(status_code=409, detail="Revision is already approved or is not pending")
    prior_review = (
        db.query(SceneRevisionReview)
        .filter(SceneRevisionReview.scene_id == scene_id, SceneRevisionReview.revision_number == revision_number)
        .order_by(SceneRevisionReview.id.desc())
        .first()
    )
    if prior_review is not None:
        raise HTTPException(status_code=409, detail="This revision has already been reviewed; upload a new revision")
    revision = (
        db.query(SceneRevision)
        .filter(SceneRevision.scene_id == scene_id, SceneRevision.revision_number == revision_number)
        .one_or_none()
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Scene revision not found")

    now = datetime.now(timezone.utc)
    review = SceneRevisionReview(
        scene_id=scene_id,
        revision_number=revision_number,
        decision="approved",
        reason=body.reason.strip(),
        reviewer="inrealm-admin",
        reviewed_at=now,
    )
    db.add(review)
    scene.approved_revision = revision_number
    scene.status = "published"
    scene.updated_at = now
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This revision has already been reviewed") from exc
    return RevisionReviewOut(
        scene_id=scene_id,
        revision_number=revision_number,
        decision="approved",
        reason=review.reason,
        approved_revision=scene.approved_revision,
        scene_status=scene.status,
        reviewed_at=now,
    )


@router.post("/{scene_id}/revisions/{revision_number}/reject", response_model=RevisionReviewOut)
def reject_revision(
    scene_id: str,
    revision_number: int,
    body: RevisionReviewIn,
    _: None = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> RevisionReviewOut:
    scene = db.query(Scene).filter(Scene.id == scene_id).one_or_none()
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    if revision_number != scene.current_revision:
        raise HTTPException(status_code=409, detail="Only the latest pending revision can be rejected")
    if revision_number <= scene.approved_revision:
        raise HTTPException(status_code=409, detail="An approved revision cannot be rejected")
    prior_review = (
        db.query(SceneRevisionReview)
        .filter(SceneRevisionReview.scene_id == scene_id, SceneRevisionReview.revision_number == revision_number)
        .order_by(SceneRevisionReview.id.desc())
        .first()
    )
    if prior_review is not None:
        raise HTTPException(status_code=409, detail="This revision has already been reviewed; upload a new revision")
    revision = (
        db.query(SceneRevision)
        .filter(SceneRevision.scene_id == scene_id, SceneRevision.revision_number == revision_number)
        .one_or_none()
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Scene revision not found")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="A rejection reason is required")

    now = datetime.now(timezone.utc)
    review = SceneRevisionReview(
        scene_id=scene_id,
        revision_number=revision_number,
        decision="rejected",
        reason=reason,
        reviewer="inrealm-admin",
        reviewed_at=now,
    )
    db.add(review)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This revision has already been reviewed") from exc
    return RevisionReviewOut(
        scene_id=scene_id,
        revision_number=revision_number,
        decision="rejected",
        reason=reason,
        approved_revision=scene.approved_revision,
        scene_status=scene.status,
        reviewed_at=now,
    )
