from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.database import Base
from backend.app.models import PreviewTicket, Scene, SceneRevision
from backend.app.routers.preview import preview_bootstrap
from backend.app.security import hash_token


class PreviewTicketTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.raw_ticket = "tkt_one_time_test_token"
        scene = Scene(id="scene-preview", owner_id="owner-preview", title="Preview Scene")
        self.session.add(scene)
        self.session.flush()
        self.session.add(
            SceneRevision(
                scene_id=scene.id,
                revision_number=1,
                manifest_json=json.dumps({"format": "inrealm-scene-pack", "formatVersion": 1}),
            )
        )
        self.session.add(
            PreviewTicket(
                id="pt-preview",
                ticket_hash=hash_token(self.raw_ticket),
                scene_id=scene.id,
                revision_number=1,
                avatar_id="sl-avatar",
                gateway_id="gateway-preview",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                redeemed=False,
            )
        )
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_expired_ticket_cannot_be_redeemed(self) -> None:
        row = self.session.query(PreviewTicket).filter_by(id="pt-preview").one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.session.commit()

        with self.assertRaises(HTTPException) as ctx:
            preview_bootstrap(self.raw_ticket, db=self.session)
        self.assertEqual(ctx.exception.status_code, 404)
        self.session.refresh(row)
        self.assertFalse(row.redeemed)

    def test_ticket_can_be_redeemed_only_once(self) -> None:
        result = preview_bootstrap(self.raw_ticket, db=self.session)
        self.assertEqual(result.scene_id, "scene-preview")
        self.assertEqual(result.revision_number, 1)

        with self.assertRaises(HTTPException) as ctx:
            preview_bootstrap(self.raw_ticket, db=self.session)
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
