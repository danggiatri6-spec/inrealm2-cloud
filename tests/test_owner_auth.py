from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.database import Base
from backend.app.models import OwnerCredential
from backend.app.security import hash_token, require_owner


class OwnerCredentialAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_credential_resolves_to_its_owner(self) -> None:
        raw = "irk_test_owner_token"
        self.session.add(
            OwnerCredential(
                id="oc_test_1",
                owner_id="owner-alpha",
                token_hash=hash_token(raw),
                label="test",
            )
        )
        self.session.commit()
        self.assertEqual(require_owner(x_api_key=raw, db=self.session), "owner-alpha")

    def test_revoked_credential_is_rejected(self) -> None:
        raw = "irk_revoked_token"
        self.session.add(
            OwnerCredential(
                id="oc_test_2",
                owner_id="owner-beta",
                token_hash=hash_token(raw),
                revoked=True,
                revoked_at=datetime.now(timezone.utc),
            )
        )
        self.session.commit()
        with self.assertRaises(HTTPException) as ctx:
            require_owner(x_api_key=raw, db=self.session)
        self.assertEqual(ctx.exception.status_code, 401)

    def test_unknown_credential_is_rejected(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            require_owner(x_api_key="not-a-real-key", db=self.session)
        self.assertEqual(ctx.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
