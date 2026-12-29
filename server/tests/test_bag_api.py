# -*- coding: utf-8 -*-
"""Sidecar HTTP API tests for the stage-2 bag endpoints (M2/M3)."""
import base64
import json
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "server" / "sash" / "ui_assets" / "models" / "bettergi"
BAG_DIR = ROOT / ".workbuddy" / "wiki_icons" / "bag"
BAG_FRAME = BAG_DIR / "bag_frame.png"
BAG_TRUTH = BAG_DIR / "bag_identified.json"
HAVE_MODELS = (MODELS_DIR / "manifest.json").is_file()
HAVE_FIXTURE = HAVE_MODELS and BAG_FRAME.is_file() and BAG_TRUTH.is_file()


def _b64_png(image: np.ndarray) -> str:
    ok, buffer = cv2.imencode(".png", image)
    assert ok
    return base64.b64encode(buffer.tobytes()).decode("ascii")


@unittest.skipUnless(HAVE_MODELS, "real BetterGI models not imported locally")
class BagMetaEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from sash.ui_service import app

        cls.client = TestClient(app)

    def test_health_reports_bag_capabilities(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        for cap in ("bag.scan_frame", "bag.meta", "bag.recognize_icon"):
            self.assertIn(cap, data["capabilities"])
        self.assertEqual(data["bag"]["recognizer_mode"], "item")
        self.assertTrue(data["bag"]["models_loaded"])

    def test_bag_meta_endpoint(self):
        r = self.client.post("/bag/meta", json={"names": ["铁块", "北陆弓原胚", "不存在物品XYZ"]})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 3)
        first, second, third = data["items"]
        self.assertTrue(first["found"])
        self.assertEqual(first["page"], "material")
        self.assertEqual(first["page_label"], "材料")
        self.assertEqual(first["sort_order"], 21)
        self.assertEqual(second["matched_name"], "北陆弓原胚")
        self.assertFalse(third["found"])
        self.assertIsNone(third["page"])

    def test_bag_meta_validation(self):
        r = self.client.post("/bag/meta", json={"names": "铁块"})
        self.assertEqual(r.status_code, 200)  # a single string is accepted
        r = self.client.post("/bag/meta", json={"names": [1, 2]})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/bag/meta", json={"names": ["x"] * 65})
        self.assertEqual(r.status_code, 400)


@unittest.skipUnless(HAVE_FIXTURE, "bag_frame.png fixture or models missing")
class BagScanEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from sash.ui_service import app

        cls.client = TestClient(app)
        cls.frame = cv2.imread(str(BAG_FRAME))
        cls.bag_b64 = _b64_png(cls.frame)
        cls.truth = {(item["row"], item["col"]): (item["name"], item["count"])
                     for item in json.loads(BAG_TRUTH.read_text(encoding="utf-8"))["items"]}

    def test_scan_frame_endpoint(self):
        r = self.client.post("/bag/scan_frame", json={"image": self.bag_b64, "page": "材料"})
        self.assertEqual(r.status_code, 200, r.text[:300])
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["page"], "material")
        self.assertEqual(data["page_label"], "材料")
        self.assertEqual(data["grid"]["columns"], 8)
        self.assertEqual(data["grid"]["rows_visible"], 5)
        cells = data["cells"]
        self.assertEqual(len(cells), 40)
        self.assertEqual(sum(1 for c in cells if c["name"] == self.truth[(c["row"], c["col"])][0]), 40)
        self.assertEqual(data["summary"]["count_ok_cells"], 32)
        self.assertEqual(data["summary"]["unreadable_counts"], 8)
        for cell in cells:
            if cell["row"] < 4:
                self.assertEqual(cell["count"], self.truth[(cell["row"], cell["col"])][1])
            else:
                self.assertIsNone(cell["count"])
                self.assertFalse(cell["count_ok"])

    def test_scan_frame_validation(self):
        r = self.client.post("/bag/scan_frame", json={"image": self.bag_b64, "page": "nope"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/bag/scan_frame", json={"image": self.bag_b64, "mode": "wiki"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/bag/scan_frame", json={"image": self.bag_b64, "offset_y": "x"})
        self.assertEqual(r.status_code, 400)

    def test_recognize_icon_endpoint(self):
        x, y = round(117 + 146.3 * 2), 120  # row 0 col 2: 北陆弓原胚
        icon = self.frame[y:y + 124, x:x + 124]
        r = self.client.post("/bag/recognize_icon", json={"image": _b64_png(icon)})
        self.assertEqual(r.status_code, 200, r.text[:300])
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["prediction"]["name"], "北陆弓原胚")
        self.assertEqual(data["prediction"]["recognizer"], "item_onnx")
        self.assertEqual(data["recognizer"]["mode"], "item")
        r = self.client.post("/bag/recognize_icon", json={"image": _b64_png(icon), "mode": "bad"})
        self.assertEqual(r.status_code, 400)

    def test_scan_frame_without_models_returns_503(self):
        # Simulated through the recognizer factory with an empty models dir.
        from unittest import mock

        from sash import ui_service

        with mock.patch.object(ui_service.irec, "get_item_recognizer",
                               side_effect=RuntimeError("models_unavailable: test")):
            r = self.client.post("/bag/scan_frame", json={"image": self.bag_b64})
        self.assertEqual(r.status_code, 503)
        self.assertIn("models_unavailable", r.json().get("detail", ""))


if __name__ == "__main__":
    unittest.main()
