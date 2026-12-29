# -*- coding: utf-8 -*-
"""Unit tests for the stage-3 M0 map locator (SIFT minimap / big map / points)."""
import json
from pathlib import Path
import unittest

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MAP_DIR = ROOT / "server" / "sash" / "ui_assets" / "map"
HAVE_MAP = (MAP_DIR / "manifest.json").is_file()
MAP_ICONS = ROOT / ".workbuddy" / "wiki_icons"
NLZ_FRAME = MAP_ICONS / "map" / "m5" / "prompt_nlz" / "live_frame.png"
MINIMAP_FRAME = MAP_ICONS / "map" / "m5" / "teleport_from_main_ok2" / "skill_before.png"
BAG_FRAME = MAP_ICONS / "bag" / "bag_frame.png"


class MapCoordinateTests(unittest.TestCase):
    def test_world_image_roundtrip(self):
        from sash import map_locator as ml

        ix, iy = ml.world_to_image256(7842.39, 7607.96)
        self.assertAlmostEqual(ix, 2135.4, places=1)   # 凝露镇 statue, image256 px
        self.assertAlmostEqual(iy, 1170.0, places=1)
        x, y = ml.image256_to_world(ix, iy)
        self.assertAlmostEqual(x, 7842.39, places=1)
        self.assertAlmostEqual(y, 7607.96, places=1)

    def test_origin_maps_to_zero_world(self):
        from sash import map_locator as ml

        self.assertEqual(ml.image256_to_world(4096.0, 3072.0), (0.0, 0.0))


@unittest.skipUnless(HAVE_MAP, "map assets not imported (tools/import_bettergi_map_assets.py)")
class MapPointsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sash import map_locator as ml

        cls.assets = ml.load_map()

    def test_find_target_by_area_and_kind(self):
        cands = self.assets.find_points("凝露镇", kind="statue")
        self.assertGreaterEqual(len(cands), 1)
        top = cands[0]
        self.assertEqual(top["id"], 1757)
        self.assertEqual(top["type"], "Goddess")
        self.assertEqual(top["name"], "七天神像-冰")
        self.assertEqual(top["country"], "至冬")
        self.assertIn("凝露镇", top["areas"])
        self.assertAlmostEqual(top["x"], 7842.39, places=2)
        self.assertAlmostEqual(top["y"], 7607.96, places=2)

    def test_find_without_kind_also_returns_waypoint(self):
        types = {p["type"] for p in self.assets.find_points("凝露镇", limit=6)}
        self.assertIn("Goddess", types)
        self.assertIn("TeleportWaypoint", types)

    def test_find_by_waypoint_area(self):
        cands = self.assets.find_points("地中之盐", kind="teleport_waypoint")
        self.assertTrue(cands)
        self.assertTrue(all(p["country"] == "璃月" for p in cands))

    def test_find_unknown_returns_empty(self):
        self.assertEqual(self.assets.find_points("不存在的城镇XYZ"), [])

    def test_region_filter_excludes_other_countries(self):
        self.assertTrue(self.assets.find_points("七天神像", kind="statue", region="至冬", limit=20))
        # 蒙德 statue must not show up when the region filter asks for 至冬
        for point in self.assets.find_points("七天神像", kind="statue", region="至冬", limit=20):
            fields = " ".join([point["country"], *point["areas"], point["name"]])
            self.assertIn("至冬", fields)

    def test_near_points(self):
        near = self.assets.near_points(7840.7, 7592.5, radius=200, limit=3)
        self.assertTrue(near)
        self.assertEqual(near[0]["id"], 1757)
        self.assertLessEqual(near[0]["distance"], 25.0)

    def test_kind_aliases(self):
        self.assertEqual(self.assets.resolve_kind("statue_of_the_seven"), "statue")
        self.assertEqual(self.assets.resolve_kind(["teleport_waypoint"]), "waypoint")
        self.assertEqual(self.assets.resolve_kind("七天神像"), "statue")
        self.assertIsNone(self.assets.resolve_kind("anything"))
        self.assertEqual(self.assets.resolve_kind("Goddess"), "statue")


@unittest.skipUnless(HAVE_MAP and NLZ_FRAME.is_file(), "need map assets + live big-map fixture")
class BigMapLocateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sash import map_locator as ml

        cls.assets = ml.load_map()
        cls.frame = cv2.imread(str(NLZ_FRAME))

    def test_locates_nlz_frame(self):
        view = self.assets.locate_big_map(self.frame)
        self.assertIsNotNone(view)
        self.assertGreaterEqual(view.inliers, 50)
        # centre world of the saved 蒙德 view (derived from the 3 statue markers)
        self.assertAlmostEqual(view.center_world[0], -876.0, delta=15.0)
        self.assertAlmostEqual(view.center_world[1], 2277.6, delta=15.0)
        self.assertAlmostEqual(view.scale, 0.26, delta=0.02)
        self.assertEqual(view.frame_size, (1920, 1080))

    def test_projects_statues_to_observed_marker_pixels(self):
        view = self.assets.locate_big_map(self.frame)
        observed = {
            "苍风高地": ((-575.6, 1859.34), (669, 940)),
            "风起地": ((-1265.917, 1928.381), (1331, 873)),
            "星落湖": ((-1323.474, 2566.115), (1386, 262)),
        }
        for name, ((x, y), (ex, ey)) in observed.items():
            sx, sy = view.world_to_screen(x, y)
            self.assertAlmostEqual(sx, ex, delta=6.0, msg=name)
            self.assertAlmostEqual(sy, ey, delta=6.0, msg=name)

    def test_non_map_frame_returns_none(self):
        blank = np.full((1080, 1920, 3), 40, dtype=np.uint8)
        self.assertIsNone(self.assets.locate_big_map(blank))


@unittest.skipUnless(HAVE_MAP and MINIMAP_FRAME.is_file(), "need map assets + minimap fixture")
class MiniMapLocateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sash import map_locator as ml

        cls.assets = ml.load_map()
        cls.frame = cv2.imread(str(MINIMAP_FRAME))

    def test_global_locate_near_wangshu(self):
        pos = self.assets.locate_minimap(self.frame)
        self.assertIsNotNone(pos)
        self.assertEqual(pos["mode"], "global")
        self.assertGreaterEqual(pos["inliers"], 12)
        # saved frame was taken in the 望舒客栈 area
        self.assertAlmostEqual(pos["x"], 341.4, delta=30.0)
        self.assertAlmostEqual(pos["y"], 548.4, delta=30.0)

    def test_nearby_locate_uses_previous(self):
        pos = self.assets.locate_minimap(self.frame, previous={"x": 341.0, "y": 548.0})
        self.assertIsNotNone(pos)
        self.assertEqual(pos["mode"], "nearby")
        self.assertAlmostEqual(pos["x"], 341.4, delta=30.0)
        self.assertAlmostEqual(pos["y"], 548.4, delta=30.0)

    @unittest.skipUnless(BAG_FRAME.is_file(), "bag fixture missing")
    def test_bag_frame_returns_none(self):
        bag = cv2.imread(str(BAG_FRAME))
        self.assertIsNone(self.assets.locate_minimap(bag))


class MissingAssetsTests(unittest.TestCase):
    def test_missing_dir_degrades_softly(self):
        import os
        from unittest import mock

        from sash import map_locator as ml

        with mock.patch.dict(os.environ, {ml.MAP_DIR_ENV: str(ROOT / ".workbuddy" / "no_such_map_dir")}):
            summary = ml.map_summary()
            self.assertFalse(summary["available"])
            self.assertFalse(summary["loaded"])
            self.assertTrue(summary["errors"])
            with self.assertRaises(ml.MapAssetsMissing):
                ml.load_map(force=True)

    def test_missing_dir_service_endpoints_report_503(self):
        import os
        from unittest import mock

        from fastapi.testclient import TestClient

        from sash import map_locator as ml
        from sash import ui_service

        client = TestClient(ui_service.app)
        with mock.patch.dict(os.environ, {ml.MAP_DIR_ENV: str(ROOT / ".workbuddy" / "no_such_map_dir")}):
            ml._CACHE.clear()
            r = client.post("/map/points", json={"query": "凝露镇"})
            self.assertEqual(r.status_code, 503)
            self.assertIn("map_assets_missing", r.json()["detail"])
            img = np.zeros((360, 640, 3), dtype=np.uint8)
            ok, buf = cv2.imencode(".png", img)
            import base64

            payload = {"image": base64.b64encode(buf.tobytes()).decode("ascii")}
            r = client.post("/map/position", json=payload)
            self.assertEqual(r.status_code, 503)
        ml._CACHE.clear()
        if (MAP_DIR / "manifest.json").is_file():
            ml.load_map(force=True)


if __name__ == "__main__":
    unittest.main()
