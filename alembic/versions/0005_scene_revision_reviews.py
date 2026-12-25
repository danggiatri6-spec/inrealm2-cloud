"""Separate uploaded revisions from the approved live revision and record moderation.

Revision ID: 0005_scene_revision_reviews
Revises: 0004_blob_upload_intents
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005_scene_revision_reviews"
down_revision = "0004_blob_upload_intents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scenes",
        sa.Column("approved_revision", sa.Integer(), nullable=False, server_default="0"),
    )
    # Preserve the exact currently served revision for already-published scenes.
    op.execute(
        "UPDATE scenes SET approved_revision = current_revision "
        "WHERE status = 'published' AND current_revision > 0"
    )
    op.create_table(
        "scene_revision_reviews",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scene_id", sa.String(length=128), sa.ForeignKey("scenes.id"), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("reviewer", sa.String(length=128), nullable=False, server_default="inrealm-admin"),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("scene_id", "revision_number", name="uq_scene_revision_review"),
        sa.CheckConstraint(
            "decision IN ('approved', 'rejected')",
            name="ck_scene_revision_review_decision",
        ),
        sa.CheckConstraint(
            "revision_number >= 1",
            name="ck_scene_revision_review_revision_positive",
        ),
    )
    op.create_index("ix_scene_revision_reviews_scene_id", "scene_revision_reviews", ["scene_id"])


def downgrade() -> None:
    op.drop_index("ix_scene_revision_reviews_scene_id", table_name="scene_revision_reviews")
    op.drop_table("scene_revision_reviews")
    op.drop_column("scenes", "approved_revision")
