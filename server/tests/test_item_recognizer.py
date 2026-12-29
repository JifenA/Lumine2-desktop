# -*- coding: utf-8 -*-
"""Unit + replay tests for the stage-2 item icon recognizer (M1)."""
import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from sash import item_recognizer as ir

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "server" / "sash" / "ui_assets" / "models" / "bettergi"
BAG_DIR = ROOT / ".workbuddy" / "wiki_icons" / "bag"
BAG_FRAME = BAG_DIR / "bag_frame.png"
BAG_TRUTH = BAG_DIR / "bag_identified.json"
HAVE_MODELS = (MODELS_DIR / "manifest.json").is_file()


def _cells(frame, rows=5, cols=8):
    for r in range(rows):
        for c in range(cols):
            x = round(117 + 146.3 * c)
            y = round(120 + 175.25 * r)
            yield r, c, frame[y:y + 153, x:x + 124]


class ItemRecognizerSyntheticTests(unittest.TestCase):
    def test_missing_models_raises_models_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RuntimeError) as ctx:
                ir.ItemIconRecognizer(td)
            self.assertIn("models_unavailable", str(ctx.exception))

    def test_cell_to_icon_shapes(self):
        card = np.zeros((153, 124, 3), dtype=np.uint8)
        icon = ir.cell_to_icon(card)
        self.assertEqual(icon.shape, (125, 125, 3))
        square = np.zeros((124, 124, 3), dtype=np.uint8)
        self.assertEqual(ir.cell_to_icon(square).shape, (125, 125, 3))

    def test_load_prototypes_csv(self):
        import base64

        def b64(vals):
            return base64.b64encode(np.asarray(vals, dtype="<f4").tobytes()).decode("ascii")

        csv_text = (
            "variant_id,item_class_id,item_name,quality_level,embedding\n"
            f"a,material:1,测试材料,0,{b64([0.1, 0.2, 0.3])}\n"
            f"b,relic:2,测试圣遗物,5,{b64([0.0, 1.0, 0.0])}\n"
            "c,material:3,坏行,0,not-base64!!\n"
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "item.csv"
            path.write_text(csv_text, encoding="utf-8")
            protos = ir.load_item_prototypes(path)
        self.assertEqual(protos.names, ("测试材料", "测试圣遗物"))
        self.assertEqual(protos.matrix.shape, (2, 3))
        self.assertEqual(protos.quality_levels, (-1, 5))
        self.assertEqual(protos.is_relic, (False, True))
        np.testing.assert_allclose(np.linalg.norm(protos.matrix, axis=1), [1.0, 1.0], atol=1e-6)

    @unittest.skipUnless(HAVE_MODELS, "real BetterGI models not imported locally")
    def test_real_item_csv_relic_flags(self):
        protos = ir.load_item_prototypes(MODELS_DIR / "item.csv")
        self.assertGreater(len(protos.names), 1000)
        self.assertEqual(protos.matrix.shape, (len(protos.names), 256))
        relics = [q for q, flag in zip(protos.quality_levels, protos.is_relic) if flag]
        self.assertGreater(len(relics), 0)
        self.assertTrue(all(1 <= q <= 5 for q in relics))
        non_relics = [q for q, flag in zip(protos.quality_levels, protos.is_relic) if not flag]
        self.assertTrue(all(q == -1 for q in non_relics))


@unittest.skipUnless(HAVE_MODELS, "real BetterGI models not imported locally")
class ItemRecognizerRealTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recognizer = ir.ItemIconRecognizer()

    def test_describe(self):
        info = self.recognizer.describe()
        self.assertEqual(info["mode"], "item")
        self.assertEqual(info["recognizer"], "item_onnx")
        self.assertGreater(info["prototypes"], 1000)
        self.assertEqual(info["dim"], 256)
        self.assertAlmostEqual(info["threshold"], 0.75)

    def test_threshold_rejects_when_raised(self):
        strict = ir.ItemIconRecognizer(threshold=1.01)
        cell = np.full((153, 124, 3), 120, dtype=np.uint8)
        pred = strict.recognize(cell)
        self.assertIsNotNone(pred)
        self.assertIsNone(pred.name)
        self.assertTrue(pred.candidates)

    @unittest.skipUnless(BAG_FRAME.is_file() and BAG_TRUTH.is_file(), "bag_frame.png fixture missing")
    def test_replay_bag_frame_40_icons(self):
        frame = cv2.imread(str(BAG_FRAME))
        truth = {(item["row"], item["col"]): item["name"]
                 for item in json.loads(BAG_TRUTH.read_text(encoding="utf-8"))["items"]}
        ok = 0
        misses = []
        for row, col, cell in _cells(frame):
            pred = self.recognizer.recognize(cell)
            self.assertIsNotNone(pred)
            if pred.name == truth[(row, col)]:
                ok += 1
            else:
                misses.append((row, col, truth[(row, col)], pred.as_dict()))
            # 原胚 family: the candidates list should contain sibling prototypes.
            if "原胚" in truth[(row, col)]:
                self.assertTrue(any("原胚" in name for name, _ in pred.candidates))
        self.assertEqual(ok, 40, misses)

    def test_grid_mode_loads(self):
        grid = ir.ItemIconRecognizer(mode="grid")
        info = grid.describe()
        self.assertEqual(info["mode"], "grid")
        self.assertEqual(info["recognizer"], "grid_onnx")
        self.assertEqual(info["dim"], 64)
        self.assertGreater(info["prototypes"], 100)
        cell = np.full((153, 124, 3), 128, dtype=np.uint8)
        pred = grid.recognize(cell)
        self.assertIsNotNone(pred)
        self.assertEqual(pred.recognizer, "grid_onnx")
        self.assertIsNotNone(pred.distance)
        self.assertTrue(pred.candidates)


if __name__ == "__main__":
    unittest.main()
