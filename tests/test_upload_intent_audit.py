from __future__ import annotations

import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.database import Base
from backend.app.models import Asset, BlobUploadIntent, RevisionAsset, Scene, SceneRevision
from backend.app.services.upload_intent_audit import report_stale_upload_intents


class StaleUploadIntentAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        self.old = self.now - timedelta(days=3)
        self.db.add(Scene(id="scene-a", owner_id="owner-a", title="A"))
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def add_intent(self, state: str, payload: bytes) -> str:
        digest = hashlib.sha256(payload).hexdigest()
        self.db.add(BlobUploadIntent(
            id=f"intent-{state}",
            sha256=digest,
            owner_id="owner-a",
            scene_id="scene-a",
            asset_path="assets/models/a.glb",
            size_bytes=len(payload),
            media_type="model/gltf-binary",
            state=state,
            created_at=self.old,
            updated_at=self.old,
            expires_at=self.old + timedelta(hours=24),
        ))
        self.db.commit()
        return digest

    def test_reports_stale_states_and_object_integrity_without_mutation(self) -> None:
        pending_digest = self.add_intent("pending", b"pending-bytes")
        stored_digest = self.add_intent("stored", b"stored-bytes")
        failed_digest = self.add_intent("failed", b"failed-bytes")
        committed_digest = self.add_intent("committed", b"committed-bytes")
        self.db.add(Asset(
            scene_id="scene-a", asset_path="referenced.glb",
            sha256=stored_digest, size_bytes=len(b"stored-bytes"),
            media_type="model/gltf-binary",
        ))
        self.db.commit()

        payloads = {
            pending_digest: b"pending-bytes",
            stored_digest: b"stored-bytes",
            failed_digest: b"failed-bytes",
            committed_digest: b"committed-bytes",
        }
        with patch("backend.app.services.upload_intent_audit.digest_lock") as lock, patch(
            "backend.app.services.upload_intent_audit.storage.get_bytes",
            side_effect=lambda digest: payloads[digest],
        ):
            lock.return_value.__enter__.return_value = None
            lock.return_value.__exit__.return_value = False
            result = report_stale_upload_intents(self.db, now=self.now, stale_after=timedelta(days=1))

        by_state = {item["state"]: item for item in result}
        self.assertEqual(by_state["pending"]["assessment"], "stale_inflight_requires_reconciliation")
        self.assertEqual(by_state["pending"]["object_status"], "verified")
        self.assertEqual(by_state["stored"]["assessment"], "referenced_do_not_collect")
        self.assertEqual(by_state["failed"]["assessment"], "unreferenced_object_review_only")
        self.assertEqual(by_state["committed"]["assessment"], "committed_without_reference_review")
        self.assertEqual(self.db.query(BlobUploadIntent).count(), 4)
        self.assertEqual(self.db.query(BlobUploadIntent).filter_by(state="pending").count(), 1)

    def test_rejects_unbounded_or_nonpositive_scan_parameters(self) -> None:
        with self.assertRaises(ValueError):
            report_stale_upload_intents(self.db, now=self.now, limit=1001)
        with self.assertRaises(ValueError):
            report_stale_upload_intents(self.db, now=self.now, stale_after=timedelta(0))


if __name__ == "__main__":
    unittest.main()
