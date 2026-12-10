from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app import storage


class LocalContentAddressedStorageTests(unittest.TestCase):
    def test_round_trip_and_digest_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(storage, "STORAGE_BACKEND", "local"), patch.object(storage, "STORAGE_DIR", Path(tmp)):
                data = b"inrealm2 asset test"
                digest = storage.put_bytes(data)
                self.assertEqual(storage.get_bytes(digest), data)
                self.assertTrue(storage.exists(digest))
                self.assertIsNone(storage.get_bytes("0" * 64))
                with self.assertRaises(ValueError):
                    storage.get_bytes("../not-a-digest")


if __name__ == "__main__":
    unittest.main()
