# -*- coding: utf-8 -*-
"""Tests for scene/UI-state detection and map panel parsing."""
import json
import unittest
from pathlib import Path

from sash import ui_assets as ua
from sash import ui_state as us
from sash import ui_map as um

ROOT = Path(__file__).resolve().parents[2]
MAP_DIR = ROOT / ".workbuddy" / "wiki_icons" / "map"
BAG_FRAME = ROOT / ".workbuddy" / "wiki_icons" / "bag" / "bag_frame.png"
FIXTURE_OCR = Path(__file__).resolve().parent / "data" / "ui" / "map_panel_ocr.json"

_PACK = ua.load_assets()
FIXTURES_OK = bool(_PACK is not None and (MAP_DIR / "live_frame.png").is_file()
                   and (MAP_DIR / "map_after_click.png").is_file() and BAG_FRAME.is_file())


def _read(path: Path):
    import cv2

    return cv2.imread(str(path))


class RuleTests(unittest.TestCase):
    def test_rule_matching(self):
        found = {"a", "b"}
        self.assertTrue(us._rule_matches({"all": ["a"], "none": ["c"]}, found))
        self.assertFalse(us._rule_matches({"all": ["a", "c"]}, found))
        self.assertTrue(us._rule_matches({"any": ["b", "c"]}, found))
        self.assertFalse(us._rule_matches({"any": ["c"]}, found))
        self.assertFalse(us._rule_matches({"all": ["a"], "none": ["b"]}, found))
        self.assertFalse(us._rule_matches({}, found))


class PanelFieldsTests(unittest.TestCase):
    def test_anchor_panel_fields_from_ocr_fixture(self):
        items = json.loads(FIXTURE_OCR.read_text(encoding="utf-8"))
        panel = um.panel_fields(items)
        self.assertEqual(panel["title"]["text"], "传送锚点")
        self.assertEqual(panel["breadcrumb"]["text"], "璃月地中之盐")
        self.assertEqual(panel["confirm"]["text"], "传送")
        self.assertEqual(panel["close"]["text"], "X")
        self.assertEqual(panel["confirm"]["point"], [1691, 1008])

    def test_panel_fields_empty_and_scaled(self):
        self.assertEqual(um.panel_fields([])["title"], None)
        # A 1280x720 panel scales the bands by 2/3; translate a 1080p OCR item.
        items = [{"text": "传送锚点", "bbox": [1493, 19, 1607, 53], "score": 0.98},
                 {"text": "璃月地中之盐", "bbox": [1475, 103, 1624, 132], "score": 0.99},
                 {"text": "传送", "bbox": [1660, 990, 1723, 1026], "score": 1.0}]
        scaled = []
        for it in items:
            it2 = dict(it)
            it2["bbox"] = [int(v * 2 / 3) for v in it["bbox"]]
            scaled.append(it2)
        panel = um.panel_fields(scaled, frame_size=(1280, 720))
        self.assertEqual(panel["title"]["text"], "传送锚点")
        self.assertEqual(panel["breadcrumb"]["text"], "璃月地中之盐")
        self.assertEqual(panel["confirm"]["text"], "传送")

    def test_panel_fields_english_confirm_and_title(self):
        items = [{"text": "Teleport Waypoint", "bbox": [1493, 19, 1700, 53], "score": 0.98},
                 {"text": "Teleport", "bbox": [1660, 990, 1723, 1026], "score": 1.0}]
        panel = um.panel_fields(items)
        self.assertEqual(panel["title"]["text"], "Teleport Waypoint")
        self.assertEqual(panel["confirm"]["text"], "Teleport")


@unittest.skipUnless(FIXTURES_OK, "UI assets or captured map/bag frames are not available locally")
class FixtureStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = _read(MAP_DIR / "live_frame.png")
        cls.panel = _read(MAP_DIR / "map_after_click.png")
        cls.bag = _read(BAG_FRAME)

    def test_map_frame_is_big_map(self):
        res = us.observe(self.live, _PACK, want=["state", "templates", "map"])
        self.assertEqual(res["ui"]["category"], "big_map")
        self.assertTrue(res["ui"]["flags"]["in_big_map"])
        keys = {t["key"] for t in res["templates"]}
        self.assertIn("map_scale_button", keys)
        self.assertIn("map_settings_button", keys)
        self.assertTrue(res["map"]["is_big_map"])
        self.assertFalse(res["map"]["underground"])
        self.assertEqual(res["map"]["zoom_ratio"], 0.5)
        self.assertEqual(res["map"]["scale_button"]["point"], [47, 540])
        self.assertIsNone(res["bag_page"])

    def test_panel_frame_still_big_map(self):
        res = us.observe(self.panel, _PACK, want=["state", "templates", "map"])
        self.assertEqual(res["ui"]["category"], "big_map")
        self.assertTrue(res["ui"]["flags"]["in_big_map"])
        self.assertTrue(res["map"]["is_big_map"])
        keys = {t["key"] for t in res["templates"]}
        self.assertIn("map_scale_button", keys)

    def test_bag_frame_is_material_page(self):
        res = us.observe(self.bag, _PACK, want=["state", "templates"])
        self.assertEqual(res["ui"]["category"], "bag")
        self.assertEqual(res["bag_page"], "material")
        self.assertEqual(res["bag_page_label"], "材料")
        self.assertTrue(res["ui"]["flags"]["closable"])
        keys = {t["key"] for t in res["templates"]}
        self.assertIn("bag_material_checked", keys)
        self.assertNotIn("bag_weapon_checked", keys)

    def test_blank_frame_is_unknown(self):
        import numpy as np

        blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
        res = us.observe(blank, _PACK, want=["state"])
        self.assertEqual(res["ui"]["category"], "unknown")
        self.assertEqual(res["templates"], [])


class PanelRoiOcrTests(unittest.TestCase):
    def test_panel_only_request_ocrs_right_panel_roi_and_offsets_boxes(self):
        import numpy as np
        from sash.ui_perception import OcrItem

        class _FakeEngine:
            def __init__(self):
                self.shapes = []

            def ocr(self, frame):
                self.shapes.append(frame.shape)
                return [OcrItem("传送锚点", (200, 20, 290, 50), 0.99)]

        engine = _FakeEngine()
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        res = us.observe(frame, _PACK, engine=engine, want=["panel"])
        self.assertEqual(engine.shapes, [(1080, 620, 3)])
        self.assertEqual(res["panel"]["title"]["text"], "传送锚点")
        self.assertEqual(res["panel"]["title"]["bbox"], [1500, 20, 1590, 50])

    def test_texts_request_keeps_full_frame_ocr(self):
        import numpy as np
        from sash.ui_perception import OcrItem

        class _FakeEngine:
            def __init__(self):
                self.shapes = []

            def ocr(self, frame):
                self.shapes.append(frame.shape)
                return [OcrItem("璃月", (300, 200, 360, 230), 0.95)]

        engine = _FakeEngine()
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        res = us.observe(frame, _PACK, engine=engine, want=["panel", "texts"])
        self.assertEqual(engine.shapes, [(1080, 1920, 3)])
        self.assertEqual(res["texts"][0]["text"], "璃月")
        self.assertEqual(res["panel"]["title"], None)


if __name__ == "__main__":
    unittest.main()
