from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.database import Base
from backend.app.models import GatewayCredential, RegionBinding, Scene
from backend.app.routers.sl import _normalize_region_corner, _select_region_binding


class RegionBindingResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.session.add_all([
            Scene(id="scene-wildcard", owner_id="owner-a", title="Wildcard"),
            Scene(id="scene-exact", owner_id="owner-a", title="Exact"),
            GatewayCredential(id="gw-test", owner_id="owner-a", token_hash="a" * 64),
        ])
        self.session.flush()
        self.session.add_all([
            RegionBinding(
                gateway_id="gw-test",
                scene_id="scene-wildcard",
                region_name="",
                region_corner="",
                enabled=True,
            ),
            RegionBinding(
                gateway_id="gw-test",
                scene_id="scene-exact",
                region_name="Home Region",
                region_corner="<256.000000, 512.000000, 0.000000>",
                enabled=True,
            ),
        ])
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_corner_normalization_handles_lsl_float_format(self) -> None:
        self.assertEqual(
            _normalize_region_corner("<256.0, 512, 0>"),
            _normalize_region_corner("<256.000000, 512.000000, 0.000000>"),
        )

    def test_exact_region_binding_wins_over_wildcard(self) -> None:
        binding = _select_region_binding(
            self.session, "gw-test", "Home Region", "<256, 512, 0>"
        )
        self.assertEqual(binding.scene_id, "scene-exact")

    def test_unmatched_region_does_not_fall_back_to_other_named_region(self) -> None:
        # Only the deliberately blank wildcard is allowed to match arbitrary regions.
        binding = _select_region_binding(
            self.session, "gw-test", "Other Region", "<0, 0, 0>"
        )
        self.assertEqual(binding.scene_id, "scene-wildcard")


if __name__ == "__main__":
    unittest.main()
