"""Pydantic request/response models."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    requestId: str | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class OwnerCredentialCreate(BaseModel):
    owner_id: str = Field(min_length=3, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:@-]*$")
    label: str = Field(default="", max_length=160)


class OwnerCredentialOut(BaseModel):
    credential_id: str
    owner_id: str
    api_key: str
    created_at: datetime


class OwnerCredentialRevokeOut(BaseModel):
    credential_id: str
    revoked: bool
    revoked_at: datetime


class SceneCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    visibility: str = Field(default="private", pattern="^(private|unlisted|public)$")


class SceneUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    visibility: str | None = Field(default=None, pattern="^(private|unlisted|public)$")
    status: str | None = Field(default=None, pattern="^(draft|published)$")


class SceneOut(BaseModel):
    id: str
    owner_id: str
    title: str
    description: str
    visibility: str
    status: str
    current_revision: int
    approved_revision: int
    source_scene_id: str | None
    created_at: datetime
    updated_at: datetime


class RevisionReviewIn(BaseModel):
    reason: str = Field(default="", max_length=4000)


class RevisionReviewOut(BaseModel):
    scene_id: str
    revision_number: int
    decision: str
    reason: str
    approved_revision: int
    scene_status: str
    reviewed_at: datetime


class RevisionCreate(BaseModel):
    manifest: dict[str, Any]


class RevisionOut(BaseModel):
    scene_id: str
    revision_number: int
    manifest: dict[str, Any]
    created_at: datetime


class RevisionAssetChange(BaseModel):
    path: str
    from_sha256: str | None = None
    to_sha256: str | None = None


class RevisionCompareOut(BaseModel):
    scene_id: str
    from_revision: int
    to_revision: int
    manifest_changed_paths: list[str]
    assets_added: list[RevisionAssetChange]
    assets_removed: list[RevisionAssetChange]
    assets_changed: list[RevisionAssetChange]


class SceneAssetOut(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int
    media_type: str
    uploaded_at: datetime | None = None
    referenced_by_revisions: list[int]
    referenced: bool
    current_revision_referenced: bool


class SceneManifestAssetReference(BaseModel):
    path: str
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    revision_linked: bool
    upload_metadata_present: bool


class SceneAssetInventoryOut(BaseModel):
    scene_id: str
    current_revision: int
    total_assets: int
    referenced_assets: int
    unreferenced_assets: int
    manifest_references: list[SceneManifestAssetReference]
    manifest_missing_revision_links: list[str]
    manifest_missing_metadata_assets: list[str]
    manifest_validation_error: str | None = None
    assets: list[SceneAssetOut]


class GatewayCreate(BaseModel):
    label: str = Field(default="", max_length=160)


class GatewayOut(BaseModel):
    id: str
    label: str
    token: str | None = None  # only on create
    revoked: bool
    created_at: datetime


class BindingCreate(BaseModel):
    gateway_id: str
    scene_id: str
    region_name: str = ""
    region_corner: str = ""
    enabled: bool = True


class BindingUpdate(BaseModel):
    enabled: bool


class BindingOut(BaseModel):
    id: int
    gateway_id: str
    scene_id: str
    region_name: str
    region_corner: str
    enabled: bool


class RegionPresenceRequest(BaseModel):
    region_name: str
    region_corner: str
    gateway_owner_id: str | None = None
    avatar_id: str


class RegionPresenceResponse(BaseModel):
    avatar_id: str
    url: str


class AssetGrantOut(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    url: str
    media_type: str


class PreviewBootstrap(BaseModel):
    scene_id: str
    revision_number: int
    title: str
    manifest: dict[str, Any]
    assets: list[AssetGrantOut]


class AssetIntegrityAuditIn(BaseModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=50)


class AssetIntegrityAuditItem(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int
    paths: list[str]
    referenced_by_revisions: list[int]
    status: str = Field(pattern=r"^(verified|missing|corrupt|unavailable)$")


class AssetIntegrityAuditOut(BaseModel):
    scene_id: str
    offset: int
    limit: int
    total_digests: int
    checked_count: int
    verified_count: int
    missing_count: int
    corrupt_count: int
    unavailable_count: int
    has_more: bool
    read_only: bool
    deletion_performed: bool
    assets: list[AssetIntegrityAuditItem]


class AssetRepairOut(BaseModel):
    scene_id: str
    asset_path: str
    revision_number: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    restored: bool
    history_modified: bool
    quota_modified: bool
