from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from backend.app.services.blob_audit import digest_from_storage_key, find_orphan_candidates


class BlobAuditTests(unittest.TestCase):
    def test_digest_parser_requires_exact_sharded_key_and_prefix(self) -> None:
        digest = "ab" + "cd" + "1" * 60
        self.assertEqual(
            digest_from_storage_key(f"inrealm2/assets/ab/cd/{digest}", prefix="inrealm2/assets"),
            digest,
        )
        self.assertIsNone(digest_from_storage_key(f"other/ab/cd/{digest}", prefix="inrealm2/assets"))
        self.assertIsNone(digest_from_storage_key(f"inrealm2/assets/aa/cd/{digest}", prefix="inrealm2/assets"))
        self.assertIsNone(digest_from_storage_key(f"inrealm2/assets/ab/cd/{digest}.tmp", prefix="inrealm2/assets"))
        self.assertIsNone(digest_from_storage_key(f"ab/cd/{digest}/extra"))

    def test_only_old_unreferenced_objects_are_reported(self) -> None:
        now = datetime.now(timezone.utc)
        orphan = "ab" + "cd" + "2" * 60
        referenced = "ef" + "01" + "3" * 60
        young = "12" + "34" + "4" * 60
        objects = [
            {"key": f"ab/cd/{orphan}", "size": 17, "last_modified": now - timedelta(days=2)},
            {"key": f"ef/01/{referenced}", "size": 19, "last_modified": now - timedelta(days=2)},
            {"key": f"12/34/{young}", "size": 23, "last_modified": now},
            {"key": "stray/object.tmp", "size": 1, "last_modified": now - timedelta(days=3)},
        ]
        candidates, unrecognized = find_orphan_candidates(
            objects,
            {referenced},
            older_than=now - timedelta(hours=24),
        )
        self.assertEqual([row["sha256"] for row in candidates], [orphan])
        self.assertEqual(candidates[0]["size_bytes"], 17)
        self.assertEqual(unrecognized, 1)

    def test_audit_normalizes_naive_timestamps_as_utc(self) -> None:
        digest = "ab" + "cd" + "5" * 60
        candidates, _ = find_orphan_candidates(
            [{"key": f"ab/cd/{digest}", "size": 4, "last_modified": "2020-01-01T00:00:00"}],
            set(),
            older_than=datetime(2021, 1, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(candidates[0]["last_modified"], "2020-01-01T00:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
