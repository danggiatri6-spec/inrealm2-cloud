from __future__ import annotations

import unittest

from fastapi import HTTPException

from backend.app.routers.scenes import _validate_asset_path


class AssetPathValidationTests(unittest.TestCase):
    def test_accepts_nested_relative_asset_path(self) -> None:
        _validate_asset_path("assets/models/tree.glb")

    def test_rejects_traversal_and_ambiguous_paths(self) -> None:
        for path in ("../secret", "assets/../secret", "/absolute/file", "a\\b", "a//b", "a/./b", ""):
            with self.subTest(path=path):
                with self.assertRaises(HTTPException) as ctx:
                    _validate_asset_path(path)
                self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
