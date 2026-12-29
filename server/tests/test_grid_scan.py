# -*- coding: utf-8 -*-
"""Unit + replay tests for bag grid geometry and count OCR (M2)."""
import json
import unittest
from pathlib import Path

import cv2
import numpy as np

from sash import grid_scan as gs

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "server" / "sash" / "ui_assets" / "models" / "bettergi"
BAG_DIR = ROOT / ".workbuddy" / "wiki_icons" / "bag"
BAG_FRAME = BAG_DIR / "bag_frame.png"
SCROLL_FRAME = BAG_DIR / "scroll_down2.png"
BAG_TRUTH = BAG_DIR / "bag_identified.json"
HAVE_MODELS = (MODELS_DIR / "manifest.json").is_file()
HAVE_FIXTURE = BAG_FRAME.is_file() and BAG_TRUTH.is_file()


class CountLogicTests(unittest.TestCase):
    def test_normalize_full_width_digits(self):
        self.assertEqual(gs.normalize_number_text(" ４２ "), "42")
        self.assertEqual(gs.parse_number_strict("０７"), 7)
        self.assertIsNone(gs.parse_number_strict("4n"))
        self.assertIsNone(gs.parse_number_strict(""))

    def test_finalize_normal(self):
        self.assertEqual(gs.finalize_count("1047", components=3, width=144, height=50), (1047, None))
        self.assertEqual(gs.finalize_count(" 13 ", components=2, width=61, height=49), (13, None))

    def test_finalize_narrow_one(self):
        # Single narrow foreground is 1 even if OCR returned nothing or a padded number.
        self.assertEqual(gs.finalize_count("", components=1, width=12, height=51), (1, "NARROW_ONE"))
        self.assertEqual(gs.finalize_count("7", components=1, width=12, height=51), (1, "NARROW_ONE"))
        # Already 1 with a wide-ish box stays a plain parse.
        self.assertEqual(gs.finalize_count("1", components=1, width=25, height=50), (1, None))

    def test_finalize_wide_seven(self):
        self.assertEqual(gs.finalize_count("1", components=1, width=33, height=48), (7, "WIDE_SEVEN"))
        self.assertEqual(gs.finalize_count("2", components=1, width=33, height=48), (2, None))

    def test_finalize_parse_failure(self):
        self.assertEqual(gs.finalize_count("4n", components=2, width=80, height=48), (-2, "PARSE"))
        self.assertEqual(gs.finalize_count("", components=2, width=80, height=48), (-2, "PARSE"))


class GridGeometryTests(unittest.TestCase):
    def test_page_aliases(self):
        self.assertEqual(gs.normalize_page("材料"), "material")
        self.assertEqual(gs.normalize_page("Materials"), "material")
        self.assertEqual(gs.normalize_page("贵重道具"), "preciousitem")
        self.assertEqual(gs.normalize_page("weapon"), "weapon")
        self.assertIsNone(gs.normalize_page("不存在"))
        self.assertEqual(gs.page_label("material"), "材料")

    def test_calibrated_grid_1080(self):
        grid, cells = gs.enumerate_cells((1920, 1080), "material")
        self.assertEqual(grid["columns"], 8)
        self.assertEqual(grid["rows_visible"], 5)
        self.assertEqual(grid["geometry"], "calibrated")
        self.assertEqual(len(cells), 40)
        first = cells[0]
        self.assertEqual((first["row"], first["col"]), (0, 0))
        self.assertEqual((first["x"], first["y"], first["w"], first["h"]), (117, 120, 124, 153))
        last = cells[-1]
        self.assertEqual((last["row"], last["col"]), (4, 7))
        self.assertEqual((last["x"], last["y"]), (round(117 + 146.3 * 7), round(120 + 175.25 * 4)))

    def test_scaled_and_offset(self):
        grid, cells = gs.enumerate_cells((960, 540), "material")
        self.assertEqual(len(cells), 40)
        self.assertEqual(cells[0]["w"], 62)
        self.assertEqual(cells[0]["h"], 76)
        grid2, cells2 = gs.enumerate_cells((1920, 1080), "material", offset_y=-37)
        self.assertEqual(cells2[0]["y"], 83)
        self.assertAlmostEqual(grid2["y0"], 83.0)

    def test_artifact_page_y_shift(self):
        grid, cells = gs.enumerate_cells((1920, 1080), "artifact")
        self.assertEqual(grid["rows_visible"], 5)
        self.assertEqual(cells[0]["y"], 172)

    def test_cell_crop_geometry(self):
        card = np.zeros((153, 124, 3), dtype=np.uint8)
        card[128:150, 5:119] = 255
        area = gs.crop_count_area(card, scale=3)
        self.assertEqual(area.shape, (66, 345, 3))

    def test_recognize_count_narrow_one_synthetic(self):
        # Light card, one dark vertical bar in the count strip -> narrow-one fix.
        card = np.full((153, 124, 3), 235, dtype=np.uint8)
        cv2.rectangle(card, (100, 130), (104, 147), (60, 60, 60), -1)
        seen = {}

        def fake_ocr(canvas):
            seen["shape"] = canvas.shape
            return "7"  # OCR confuses narrow 1 with 7; structure fix must return 1

        result = gs.recognize_count(card, fake_ocr)
        self.assertTrue(result.ok)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.reason, "NARROW_ONE")
        self.assertEqual(result.components, 1)
        self.assertEqual(seen["shape"][0], 60)
        self.assertTrue(55 <= seen["shape"][1] <= 70, seen["shape"])

    def test_recognize_count_empty_when_no_digits(self):
        card = np.full((153, 124, 3), 235, dtype=np.uint8)
        result = gs.recognize_count(card, lambda canvas: "should-not-run")
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "EMPTY")
        self.assertEqual(result.count, -2)


@unittest.skipUnless(HAVE_MODELS, "real BetterGI models not imported locally")
class GridScanReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sash.item_recognizer import ItemIconRecognizer
        from sash.ui_perception import PerceptionEngine
        cls.recognizer = ItemIconRecognizer()
        cls.engine = PerceptionEngine()
        cls.engine.warmup()
        if HAVE_FIXTURE:
            cls.truth = {(item["row"], item["col"]): (item["name"], item["count"])
                         for item in json.loads(BAG_TRUTH.read_text(encoding="utf-8"))["items"]}

    @unittest.skipUnless(HAVE_FIXTURE, "bag_frame.png fixture missing")
    def test_scan_bag_frame_names_and_counts(self):
        frame = cv2.imread(str(BAG_FRAME))
        result = gs.scan_frame(frame, page="材料", recognizer=self.recognizer,
                               ocr_rec=self.engine.ocr_rec_only)
        self.assertEqual(result["page"], "material")
        self.assertEqual(result["page_label"], "材料")
        cells = result["cells"]
        self.assertEqual(len(cells), 40)
        names_ok = sum(1 for cell in cells
                       if cell["name"] == self.truth[(cell["row"], cell["col"])][0])
        self.assertEqual(names_ok, 40, [(c["row"], c["col"], c["name"]) for c in cells
                                        if c["name"] != self.truth[(c["row"], c["col"])][0]])
        self.assertEqual(result["summary"]["named_cells"], 40)
        self.assertEqual(result["summary"]["low_confidence"], 0)
        # Rows 0-3 are readable (32 cells); row 4 is covered by the bottom gradient.
        for cell in cells:
            truth_count = self.truth[(cell["row"], cell["col"])][1]
            if cell["row"] < 4:
                self.assertTrue(cell["count_ok"], cell)
                self.assertEqual(cell["count"], truth_count, cell)
            else:
                self.assertFalse(cell["count_ok"], cell)
                self.assertIsNone(cell["count"])
                self.assertIn("count_unreadable", cell["flags"])
                self.assertEqual(cell["count_reason"], "PARSE")
        self.assertEqual(result["summary"]["count_ok_cells"], 32)
        self.assertEqual(result["summary"]["unreadable_counts"], 8)
        self.assertEqual(result["grid"]["offset_y"], 0.0)
        # Performance target from the stage-2 plan: < 1.5s on CPU (generous CI bound).
        self.assertLess(result["ms"]["total"], 4000)

    @unittest.skipUnless(HAVE_FIXTURE and SCROLL_FRAME.is_file(), "scroll_down2.png fixture missing")
    def test_scan_scrolled_frame_auto_align(self):
        frame = cv2.imread(str(SCROLL_FRAME))
        result = gs.scan_frame(frame, page="material", recognizer=self.recognizer,
                               ocr_rec=self.engine.ocr_rec_only, auto_align=True)
        offset = result["grid"]["offset_y"]
        self.assertTrue(-48 <= offset <= -26, offset)
        self.assertTrue(result["grid"]["offset_auto"])
        cells = result["cells"]
        self.assertEqual(len(cells), 40)
        names_ok = sum(1 for cell in cells
                       if cell["name"] == self.truth[(cell["row"], cell["col"])][0])
        counts_ok = sum(1 for cell in cells
                        if cell["count_ok"] and cell["count"] == self.truth[(cell["row"], cell["col"])][1])
        self.assertEqual(names_ok, 40)
        self.assertEqual(counts_ok, 40, [(c["row"], c["col"], c["count"], c["count_raw"])
                                         for c in cells if c["count"] != self.truth[(c["row"], c["col"])][1]])

    def test_unknown_page_rejected(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            gs.scan_frame(frame, page="nope", recognizer=self.recognizer,
                          ocr_rec=self.engine.ocr_rec_only)


if __name__ == "__main__":
    unittest.main()
