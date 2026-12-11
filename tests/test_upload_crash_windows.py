from __future__ import annotations

import hashlib
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Asset, BlobUploadIntent, OwnerAssetBlob, OwnerCredential, OwnerStorageUsage, Scene
from backend.app.security import hash_token


class SimulatedProcessExit(BaseException):
    """Bypass request exception handlers to model abrupt process termination."""


@contextmanager
def no_digest_lock(*args, **kwargs):
    yield


class UploadCrashWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self.owner_id = "crash-window-owner"
        self.token = "crash-window-token"
        with self.Session() as db:
            db.add(OwnerCredential(
                id="credential-crash-window",
                owner_id=self.owner_id,
                token_hash=hash_token(self.token),
                label="test",
            ))
            db.add(Scene(id="scene-crash-window", owner_id=self.owner_id, title="Crash window"))
            db.commit()

        def override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)
        self.client.__enter__()
        self.payload = b"crash-window-glb-bytes"
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.url = "/api/v1/scenes/scene-crash-window/assets/assets/models/crash.glb"
        self.headers = {"X-API-Key": self.token}

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        self.engine.dispose()

    def read_state(self):
        with self.Session() as db:
            intent = db.query(BlobUploadIntent).one()
            return {
                "intent_state": intent.state,
                "assets": db.query(Asset).count(),
                "owner_blobs": db.query(OwnerAssetBlob).count(),
                "usage": db.query(OwnerStorageUsage).one_or_none(),
            }

    def request_upload(self):
        return self.client.put(
            self.url,
            headers=self.headers,
            files={"file": ("crash.glb", self.payload, "model/gltf-binary")},
        )

    def test_exit_after_pending_commit_before_object_write(self) -> None:
        with patch("backend.app.routers.scenes.digest_lock", no_digest_lock), patch(
            "backend.app.routers.scenes.storage.put_bytes",
            side_effect=SimulatedProcessExit(),
        ):
            with self.assertRaises(SimulatedProcessExit):
                self.request_upload()

        state = self.read_state()
        self.assertEqual(state["intent_state"], "pending")
        self.assertEqual(state["assets"], 0)
        self.assertEqual(state["owner_blobs"], 0)
        self.assertIsNone(state["usage"])

    def test_exit_after_object_write_before_asset_quota_stored_commit(self) -> None:
        objects: dict[str, bytes] = {}

        def write_object(data: bytes) -> str:
            objects[hashlib.sha256(data).hexdigest()] = data
            return hashlib.sha256(data).hexdigest()

        original_commit = Session.commit
        commits = 0

        def crash_on_asset_commit(db):
            nonlocal commits
            commits += 1
            if commits == 2:
                raise SimulatedProcessExit()
            return original_commit(db)

        with patch("backend.app.routers.scenes.digest_lock", no_digest_lock), patch(
            "backend.app.routers.scenes.storage.put_bytes", side_effect=write_object
        ), patch.object(Session, "commit", crash_on_asset_commit):
            with self.assertRaises(SimulatedProcessExit):
                self.request_upload()

        state = self.read_state()
        self.assertIn(self.digest, objects)
        self.assertEqual(state["intent_state"], "pending")
        self.assertEqual(state["assets"], 0)
        self.assertEqual(state["owner_blobs"], 0)
        self.assertIsNone(state["usage"])

    def test_exit_after_asset_quota_and_stored_commit_before_finalization(self) -> None:
        objects: dict[str, bytes] = {}

        def write_object(data: bytes) -> str:
            objects[hashlib.sha256(data).hexdigest()] = data
            return hashlib.sha256(data).hexdigest()

        original_commit = Session.commit
        commits = 0

        def crash_before_finalization(db):
            nonlocal commits
            commits += 1
            if commits == 3:
                raise SimulatedProcessExit()
            return original_commit(db)

        with patch("backend.app.routers.scenes.digest_lock", no_digest_lock), patch(
            "backend.app.routers.scenes.storage.put_bytes", side_effect=write_object
        ), patch.object(Session, "commit", crash_before_finalization):
            with self.assertRaises(SimulatedProcessExit):
                self.request_upload()

        state = self.read_state()
        self.assertIn(self.digest, objects)
        self.assertEqual(state["intent_state"], "stored")
        self.assertEqual(state["assets"], 1)
        self.assertEqual(state["owner_blobs"], 1)
        self.assertEqual(state["usage"].used_bytes, len(self.payload))


if __name__ == "__main__":
    unittest.main()
