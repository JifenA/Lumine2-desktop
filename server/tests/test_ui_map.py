# -*- coding: utf-8 -*-
"""Tests for map marker matching, panel parsing and the new sidecar endpoints."""
import base64
import json
import unittest
from pathlib import Path

import cv2

from sash import ui_assets as ua
from sash import ui_map as um

ROOT = Path(__file__).resolve().parents[2]
MAP_DIR = ROOT / ".workbuddy" / "wiki_icons" / "map"
BAG_FRAME = ROOT / ".workbuddy" / "wiki_icons" / "bag" / "bag_frame.png"

_PACK = ua.load_assets()
FIXTURES_OK = bool(_PACK is not None and (MAP_DIR / "live_frame.png").is_file()
                   and (MAP_DIR / "map_after_click.png").is_file() and BAG_FRAME.is_file())


def _read(path: Path):
    return cv2.imread(str(path))


def _b64_png(path: Path) -> str:
    ok, buf = cv2.imencode(".png", _read(path))
    assert ok
    return base64.b64encode(buf.tobytes()).decode("ascii")


@unittest.skipUnless(FIXTURES_OK, "UI assets or captured map/bag frames are not available locally")
class MarkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = _read(MAP_DIR / "live_frame.png")
        cls.panel = _read(MAP_DIR / "map_after_click.png")
        cls.bag = _read(BAG_FRAME)

    def test_waypoints_on_live_frame(self):
        res = um.markers(self.live, _PACK, classes=["teleport_waypoint"])
        markers = res["markers"]
        self.assertEqual(len(markers), 24)
        self.assertEqual(res["counts"], {"teleport_waypoint": 24})
        points = [tuple(m["point"]) for m in markers]
        self.assertTrue(all(m["class"] == "teleport_waypoint" for m in markers))
        self.assertTrue(all(m["score"] >= 0.92 for m in markers))
        # Known pins verified by manual inspection of the step-1 report.
        self.assertTrue(any(abs(x - 1723) <= 2 and abs(y - 644) <= 2 for x, y in points))
        self.assertTrue(any(abs(x - 937) <= 2 and abs(y - 407) <= 2 for x, y in points))

    def test_panel_open_region_filters_right_side(self):
        clean = um.markers(self.live, _PACK, classes=["teleport_waypoint"])
        filtered = um.markers(self.live, _PACK, classes=["teleport_waypoint"], panel_open=True)
        self.assertLess(len(filtered["markers"]), len(clean["markers"]))
        self.assertTrue(all(m["point"][0] <= 1428 for m in filtered["markers"]))

    def test_waypoints_inside_panel_frame(self):
        res = um.markers(self.panel, _PACK, classes=["teleport_waypoint"], panel_open=True)
        self.assertGreaterEqual(len(res["markers"]), 18)
        self.assertTrue(all(m["point"][0] <= 1428 for m in res["markers"]))

    def test_bag_frame_has_no_waypoints(self):
        res = um.markers(self.bag, _PACK, classes=["teleport_waypoint"])
        self.assertEqual(res["markers"], [])

    def test_default_marker_classes_counts(self):
        res = um.markers(self.live, _PACK)
        self.assertEqual(res["counts"].get("teleport_waypoint"), 24)
        self.assertEqual(res["counts"].get("statue_of_the_seven"), 3)
        self.assertGreaterEqual(res["counts"].get("domain", 0), 6)


@unittest.skipUnless(FIXTURES_OK, "UI assets or captured map/bag frames are not available locally")
class ServiceEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from sash.ui_service import app

        cls.client = TestClient(app)
        cls.live_b64 = _b64_png(MAP_DIR / "live_frame.png")
        cls.panel_b64 = _b64_png(MAP_DIR / "map_after_click.png")
        cls.bag_b64 = _b64_png(BAG_FRAME)

    def test_health_reports_capabilities_and_assets(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        for cap in ("ui.locate", "ui.observe", "map.markers", "ui.click_template"):
            self.assertIn(cap, data["capabilities"])
        self.assertTrue(data["assets"]["loaded"])
        self.assertGreaterEqual(data["assets"]["groups"].get("state", 0), 10)

    def test_ui_observe_map_and_bag(self):
        r = self.client.post("/ui/observe", json={"image": self.live_b64, "want": ["state", "templates", "map"]})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["ui"]["category"], "big_map")
        self.assertTrue(data["map"]["is_big_map"])
        self.assertTrue(any(t["key"] == "map_scale_button" for t in data["templates"]))

        r = self.client.post("/ui/observe", json={"image": self.bag_b64, "want": ["state"]})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["ui"]["category"], "bag")
        self.assertEqual(data["bag_page"], "material")

    def test_ui_observe_rejects_bad_payload(self):
        r = self.client.post("/ui/observe", json={"want": ["state"]})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/ui/observe", json={"image": self.live_b64, "want": "state"})
        self.assertEqual(r.status_code, 400)

    def test_map_markers_endpoint(self):
        r = self.client.post("/map/markers", json={
            "image": self.live_b64,
            "classes": ["teleport_waypoint"],
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["markers"]), 24)
        self.assertTrue(data["big_map"]["is_big_map"])
        self.assertEqual(data["big_map"]["zoom_ratio"], 0.5)

    def test_click_template_endpoint(self):
        r = self.client.post("/ui/click_template", json={
            "image": self.live_b64, "target": "page_close_white",
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["template"], "page_close_white")
        self.assertEqual(data["plan"]["source"], "template:page_close_white")
        x, y = data["plan"]["point"]
        self.assertTrue(1780 <= x <= 1880 and 20 <= y <= 90)

        r = self.client.post("/ui/click_template", json={
            "image": self.panel_b64, "target": "传送按钮",
        })
        data = r.json()
        self.assertTrue(data["ok"], r.text)
        self.assertEqual(data["template"], "go_teleport")

        r = self.client.post("/ui/click_template", json={
            "image": self.live_b64, "target": "不存在的按钮",
        })
        data = r.json()
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "no_template")

    def test_locate_template_directive(self):
        r = self.client.post("/ui/locate", json={
            "image": self.live_b64,
            "directives": [{"kind": "template", "target": "地图缩放条", "explicit": True}],
            "include_texts": False,
            "include_icons": False,
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        result = data["results"][0]
        self.assertEqual(result["kind"], "template")
        self.assertIsNotNone(result["plan"])
        self.assertEqual(result["plan"]["source"], "template:map_scale_button")
        self.assertEqual(result["plan"]["text"], "map_scale_button")


if __name__ == "__main__":
    unittest.main()
