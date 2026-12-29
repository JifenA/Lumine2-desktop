# -*- coding: utf-8 -*-
"""Unit + service tests for stage-3 M1 route planning (``/map/plan_route``)."""
import base64
from pathlib import Path
import unittest

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MAP_DIR = ROOT / "server" / "sash" / "ui_assets" / "map"
HAVE_MAP = (MAP_DIR / "manifest.json").is_file()
NLZ_FRAME = ROOT / ".workbuddy" / "wiki_icons" / "map" / "m5" / "prompt_nlz" / "live_frame.png"
HAVE_FIXTURE = HAVE_MAP and NLZ_FRAME.is_file()

NLZ_STATUE = {"x": 7842.39, "y": 7607.96, "name": "七天神像-冰"}
MONDASTATUE = {"x": -575.6, "y": 1859.34, "name": "七天神像-风"}


@unittest.skipUnless(HAVE_FIXTURE, "need map assets + big-map fixture")
class PlanRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sash import map_locator as ml

        cls.assets = ml.load_map()
        cls.frame = cv2.imread(str(NLZ_FRAME))
        cls.view = cls.assets.locate_big_map(cls.frame)

    def test_in_view_target_plans_click(self):
        from sash import map_route as mr

        plan = mr.plan_route(self.frame, MONDASTATUE)
        self.assertTrue(plan["located"])
        self.assertTrue(plan["in_view"])
        self.assertEqual(plan["action"], "click")
        sx, sy = plan["screen"]
        self.assertAlmostEqual(sx, 671.4, delta=8.0)
        self.assertAlmostEqual(sy, 941.9, delta=8.0)
        self.assertGreaterEqual(plan["view"]["inliers"], 50)
        self.assertAlmostEqual(plan["view"]["scale"], self.view.scale, delta=0.01)

    def test_far_target_plans_drag_toward_target(self):
        from sash import map_route as mr

        plan = mr.plan_route(self.frame, NLZ_STATUE)
        self.assertTrue(plan["located"])
        self.assertFalse(plan["in_view"])
        self.assertEqual(plan["action"], "drag")
        drag = plan["drag"]
        self.assertTrue(drag["clamped"])
        # target is far upper-left of the view -> content must move right/down
        self.assertGreater(drag["dx"], 0)
        self.assertGreater(drag["dy"], 0)
        # drag endpoints stay inside the drag-safe rectangle (1920x1080 reference)
        for key in ("from", "to"):
            x, y = drag[key]
            self.assertGreaterEqual(x, 150 - 1e-6)
            self.assertLessEqual(x, 1750 + 1e-6)
            self.assertGreaterEqual(y, 110 - 1e-6)
            self.assertLessEqual(y, 985 + 1e-6)
        # dragging moves content by (dx, dy); the target's image x is smaller
        # than the view centre's (world X grows leftwards in image space), so
        # the content has to move right/down to pull it toward the centre.
        self.assertAlmostEqual(drag["to"][0] - drag["from"][0], drag["dx"], delta=0.2)
        from sash import map_locator as ml

        target_ix, target_iy = ml.world_to_image256(NLZ_STATUE["x"], NLZ_STATUE["y"])
        self.assertLess(target_ix, self.view.center_image[0])
        self.assertLess(target_iy, self.view.center_image[1])

    def test_center_tolerance_marks_centered(self):
        from sash import map_route as mr

        cx, cy = self.view.center_world
        plan = mr.plan_route(self.frame, {"x": cx + 20, "y": cy + 10})
        self.assertTrue(plan["located"])
        self.assertTrue(plan["centered"])

    def test_unlocatable_frame_reports_failure(self):
        from sash import map_route as mr

        blank = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        plan = mr.plan_route(blank, NLZ_STATUE)
        self.assertFalse(plan["located"])
        self.assertEqual(plan["reason"], "big_map_locate_failed")

    def test_hint_used_when_sift_cannot_locate(self):
        from sash import map_locator as ml
        from sash import map_route as mr

        blank = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        # pretend the view is centred on the 凝露镇 statue at the default zoom
        ix, iy = ml.world_to_image256(NLZ_STATUE["x"], NLZ_STATUE["y"])
        hint = {"center_image": [ix + 30.0, iy - 20.0], "scale": 0.26}
        plan = mr.plan_route(blank, NLZ_STATUE, hint=hint)
        self.assertTrue(plan["located"])
        self.assertEqual(plan["located_via"], "hint")
        self.assertEqual(plan["view"]["source"], "sift")  # view dict keeps its provenance key
        # target is 30 image px left & 20 px down of centre -> screen offset -115, +77
        self.assertAlmostEqual(plan["screen"][0], 960.0 - 30.0 / 0.26, delta=2.0)
        self.assertAlmostEqual(plan["screen"][1], 540.0 + 20.0 / 0.26, delta=2.0)
        self.assertTrue(plan["in_view"])
        self.assertEqual(plan["action"], "click")

    def test_invalid_hint_is_ignored(self):
        from sash import map_route as mr

        blank = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        for bad in ({"center_image": [10.0, 10.0], "scale": 0.0}, {}, "x", {"scale": 99.0}):
            plan = mr.plan_route(blank, NLZ_STATUE, hint=bad)
            self.assertFalse(plan["located"], bad)


@unittest.skipUnless(HAVE_FIXTURE, "need map assets + fixtures")
class MapApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from sash import ui_service

        cls.client = TestClient(ui_service.app)
        cls.frame = cv2.imread(str(NLZ_FRAME))

    @staticmethod
    def _b64_png(image: np.ndarray) -> str:
        ok, buffer = cv2.imencode(".png", image)
        assert ok
        return base64.b64encode(buffer.tobytes()).decode("ascii")

    def test_health_advertises_map_capabilities(self):
        r = self.client.get("/health")
        data = r.json()
        for cap in ("map.position", "map.points", "map.plan_route"):
            self.assertIn(cap, data["capabilities"])
        self.assertTrue(data["map"]["loaded"])
        self.assertGreaterEqual(data["map"]["points"]["count"], 800)

    def test_points_endpoint(self):
        r = self.client.post("/map/points", json={"query": "凝露镇", "kind": "statue"})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["count"], 1)
        top = data["points"][0]
        self.assertEqual(top["name"], "七天神像-冰")
        self.assertEqual(top["country"], "至冬")

    def test_points_near_endpoint(self):
        r = self.client.post("/map/points", json={"near": [7840.7, 7592.5], "radius": 200})
        self.assertEqual(r.status_code, 200, r.text)
        top = r.json()["points"][0]
        self.assertEqual(top["id"], 1757)
        self.assertLessEqual(top["distance"], 25.0)

    def test_points_validation(self):
        r = self.client.post("/map/points", json={"near": [1]})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/map/points", json={"query": 5})
        self.assertEqual(r.status_code, 400)

    def test_plan_route_endpoint(self):
        payload = {"image": self._b64_png(self.frame), "target": {"x": -575.6, "y": 1859.34}}
        r = self.client.post("/map/plan_route", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["located"])
        self.assertEqual(data["action"], "click")
        self.assertIn("big_map", data)
        self.assertIsNotNone(data["big_map"].get("zoom_ratio"))

    def test_plan_route_hint_endpoint(self):
        from sash import map_locator as ml

        blank = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        ix, iy = ml.world_to_image256(7842.39, 7607.96)
        payload = {"image": self._b64_png(blank), "target": {"x": 7842.39, "y": 7607.96},
                   "hint": {"center_image": [ix + 10.0, iy], "scale": 0.3}}
        r = self.client.post("/map/plan_route", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["located"])
        self.assertEqual(data["located_via"], "hint")
        r = self.client.post("/map/plan_route", json={**payload, "hint": "nope"})
        self.assertEqual(r.status_code, 400)

    def test_plan_route_validation(self):
        r = self.client.post("/map/plan_route", json={"image": self._b64_png(self.frame),
                                                      "target": {"x": "a", "y": 1}})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/map/plan_route", json={"image": self._b64_png(self.frame)})
        self.assertEqual(r.status_code, 400)

    def test_position_endpoint_returns_null_on_blank_frame(self):
        blank = np.full((1080, 1920, 3), 25, dtype=np.uint8)
        r = self.client.post("/map/position", json={"image": self._b64_png(blank)})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertIsNone(data["position"])


if __name__ == "__main__":
    unittest.main()
