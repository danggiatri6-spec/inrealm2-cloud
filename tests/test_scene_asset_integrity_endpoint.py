from __future__ import annotations

import hashlib
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.database import Base
from backend.app.models import Asset, RevisionAsset, Scene, SceneRevision
from backend.app.routers import scenes as scene_router
from backend.app.schemas import AssetIntegrityAuditIn


class SceneAssetIntegrityEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.db.add_all([
            Scene(id="scene-owner-a", owner_id="owner-a", title="A"),
            Scene(id="scene-owner-b", owner_id="owner-b", title="B"),
        ])
        self.db.flush()
        revision = SceneRevision(
            scene_id="scene-owner-a", revision_number=1,
            manifest_json='{"format":"inrealm-scene-pack","formatVersion":1}',
        )
        self.db.add(revision)
        self.db.flush()
        self.valid = b"valid referenced bytes"
        self.valid_digest = hashlib.sha256(self.valid).hexdigest()
        self.missing_digest = hashlib.sha256(b"missing object").hexdigest()
        self.db.add_all([
            Asset(scene_id="scene-owner-a", asset_path="assets/a.glb",
                  sha256=self.valid_digest, size_bytes=len(self.valid), media_type="model/gltf-binary"),
            RevisionAsset(revision_id=revision.id, asset_path="assets/a.glb",
                          sha256=self.valid_digest, size_bytes=len(self.valid), media_type="model/gltf-binary"),
            RevisionAsset(revision_id=revision.id, asset_path="assets/missing.glb",
                          sha256=self.missing_digest, size_bytes=14, media_type="model/gltf-binary"),
        ])
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def test_owner_scoped_audit_verifies_real_bytes_and_pages_digests(self) -> None:
        def reader(digest):
            return self.valid if digest == self.valid_digest else None

        with patch.object(scene_router, "check_rate_scopes") as rate, patch.object(
            scene_router.storage, "get_bytes", side_effect=reader
        ):
            result = scene_router.audit_scene_asset_integrity(
                "scene-owner-a", AssetIntegrityAuditIn(offset=0, limit=1), "owner-a", self.db
            )
        self.assertEqual(result.checked_count, 1)
        self.assertEqual(result.verified_count, 1)
        self.assertTrue(result.has_more)
        self.assertTrue(result.read_only)
        self.assertFalse(result.deletion_performed)
        self.assertEqual(result.assets[0].status, "verified")
        self.assertEqual(result.assets[0].paths, ["assets/a.glb"])
        rate.assert_called_once()

    def test_missing_object_is_reported_without_mutation(self) -> None:
        with patch.object(scene_router, "check_rate_scopes"), patch.object(
            scene_router.storage, "get_bytes", return_value=None
        ):
            result = scene_router.audit_scene_asset_integrity(
                "scene-owner-a", AssetIntegrityAuditIn(), "owner-a", self.db
            )
        self.assertEqual(result.missing_count, 2)
        self.assertTrue(all(item.status == "missing" for item in result.assets))
        self.assertFalse(result.deletion_performed)

    def test_other_owner_cannot_audit_scene_or_learn_its_digests(self) -> None:
        with patch.object(scene_router.storage, "get_bytes") as reader:
            with self.assertRaises(HTTPException) as ctx:
                scene_router.audit_scene_asset_integrity(
                    "scene-owner-a", AssetIntegrityAuditIn(), "owner-b", self.db
                )
        self.assertEqual(ctx.exception.status_code, 404)
        reader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
