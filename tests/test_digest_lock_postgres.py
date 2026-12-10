from __future__ import annotations

import os
import threading
import unittest
import uuid

from sqlalchemy import create_engine

from backend.app.services.digest_lock import digest_lock


DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")


@unittest.skipUnless(
    DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://")),
    "requires TEST_DATABASE_URL pointing to PostgreSQL",
)
class PostgreSQLDigestLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = create_engine(DATABASE_URL, pool_size=4, max_overflow=0)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.engine.dispose()

    def test_same_digest_lock_serializes_independent_workers(self) -> None:
        digest = uuid.uuid4().hex + uuid.uuid4().hex
        first_acquired = threading.Event()
        release_first = threading.Event()
        second_attempting = threading.Event()
        second_acquired = threading.Event()
        errors: list[str] = []

        def first_worker() -> None:
            try:
                with digest_lock(digest, db_engine=self.engine):
                    first_acquired.set()
                    if not release_first.wait(timeout=10):
                        raise TimeoutError("first lock holder was not released")
            except Exception as exc:
                errors.append(f"first: {type(exc).__name__}: {exc}")

        def second_worker() -> None:
            try:
                second_attempting.set()
                with digest_lock(digest, db_engine=self.engine):
                    second_acquired.set()
            except Exception as exc:
                errors.append(f"second: {type(exc).__name__}: {exc}")

        first = threading.Thread(target=first_worker)
        second = threading.Thread(target=second_worker)
        first.start()
        try:
            self.assertTrue(first_acquired.wait(timeout=5))
            second.start()
            self.assertTrue(second_attempting.wait(timeout=5))
            self.assertFalse(
                second_acquired.wait(timeout=0.5),
                "second worker entered while first worker held the same digest lock",
            )
            release_first.set()
            first.join(timeout=10)
            second.join(timeout=10)
            self.assertFalse(first.is_alive())
            self.assertFalse(second.is_alive())
            self.assertTrue(second_acquired.is_set())
            self.assertEqual(errors, [])
        finally:
            release_first.set()
            first.join(timeout=10)
            if second.ident is not None:
                second.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
