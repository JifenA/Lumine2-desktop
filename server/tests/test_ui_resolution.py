# -*- coding: utf-8 -*-
"""Multi-resolution regression tests (1280x720 ... 3840x2160) and asset versioning."""
from pathlib import Path
import unittest

import cv2

from sash import ui_assets as ua
from sash import ui_map as um
from sash import ui_state as us

ROOT = Path(__file__).resolve().parents[2]
MAP_FRAME = ROOT / ".workbuddy" / "wiki_icons" / "map" / "live_frame.png"
_PACK = ua.load_assets()
HAVE_FIXTURE = bool(_PACK is not None and MAP_FRAME.is_file())

RESOLUTIONS = ((1280, 720), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160))


@unittest.skipUnless(_PACK is not None, "ui_assets not imported")
class HealthVersioningTests(unittest.TestCase):
    def test_health_reports_assets_version_and_reference_size(self):
        from fastapi.testclient import TestClient

        from sash.ui_service import app

        client = TestClient(app)
        data = client.get("/health").json()
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(int(data["version"]), 6)
        self.assertTrue(str(data["assets_version"]).startswith("v1"))
        self.assertEqual(data["reference_size"], [1920, 1080])
        self.assertEqual(data["assets"]["assets_version"], data["assets_version"])
        self.assertEqual(data["assets"]["version"], _PACK.version)


@unittest.skipUnless(HAVE_FIXTURE, "ui_assets or live map frame missing locally")
class ResolutionRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frame = cv2.imread(str(MAP_FRAME))
        cls.ref_markers = um.markers(cls.frame, _PACK, classes=["teleport_waypoint"])["markers"]
        cls.ref_points = [(m["point"][0], m["point"][1]) for m in cls.ref_markers]

    def test_state_and_markers_scale_across_resolutions(self):
        self.assertEqual(len(self.ref_points), 24)
        for width, height in RESOLUTIONS:
            with self.subTest(size=f"{width}x{height}"):
                interpolation = cv2.INTER_AREA if width < 1920 else cv2.INTER_CUBIC
                frame = cv2.resize(self.frame, (width, height), interpolation=interpolation)
                obs = us.observe(frame, _PACK, want=["state", "templates", "map"])
                self.assertEqual(obs["ui"]["category"], "big_map")
                self.assertEqual(obs["frame_size"], [width, height])
                self.assertTrue(obs["map"]["is_big_map"])
                found = um.markers(frame, _PACK, classes=["teleport_waypoint"])["markers"]
                self.assertEqual(len(found), 24, f"{width}x{height} got {len(found)} markers")
                sx, sy = width / 1920.0, height / 1080.0
                for mx, my in self.ref_points:
                    expected = (mx * sx, my * sy)
                    nearest = min(((m["point"][0] - expected[0]) ** 2
                                   + (m["point"][1] - expected[1]) ** 2) ** 0.5 for m in found)
                    self.assertLessEqual(nearest, 8.0)

    def test_marker_template_center_scales(self):
        frame = cv2.resize(self.frame, (1280, 720), interpolation=cv2.INTER_AREA)
        found = um.markers(frame, _PACK, classes=["teleport_waypoint"])["markers"]
        self.assertTrue(all(0 <= m["point"][0] < 1280 and 0 <= m["point"][1] < 720 for m in found))


if __name__ == "__main__":
    unittest.main()
