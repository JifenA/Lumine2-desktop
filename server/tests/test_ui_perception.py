"""Unit tests for the server-side UI perception engine (no RapidOCR needed)."""

import json
import tempfile
import unittest
from pathlib import Path

from sash import ui_perception as up


def item(text, bbox, score=0.95):
    return up.OcrItem(text, tuple(bbox), score)


class TextMatchTests(unittest.TestCase):
    def test_exact_and_suffix_strip(self):
        items = [item("委托", (264, 327, 322, 359)), item("秘境", (263, 428, 323, 461))]
        match = up.match_text_target("点击左侧的「秘境」页签", items)
        # Quotes/prefix are stripped by the client directive parser; here we
        # only check suffix handling.
        self.assertIsNone(match)
        match = up.match_text_target("秘境页签", items)
        self.assertIsNotNone(match)
        self.assertEqual(match[0].text, "秘境")
        self.assertEqual(match[2], (293, 444))
        self.assertAlmostEqual(match[1], 1.0, delta=0.02)

    def test_containment_and_miss(self):
        items = [item("查看详情", (900, 500, 1010, 540))]
        match = up.match_text_target("查看", items)
        self.assertIsNotNone(match)
        self.assertEqual(match[0].text, "查看详情")
        self.assertIsNone(up.match_text_target("退出游戏", items))
        self.assertIsNone(up.match_text_target("关闭游戏", items))


class AvatarTests(unittest.TestCase):
    def _grid_items(self):
        # 3x2 grid of Lv labels at 1080p; label top edge = portrait centre + 61px.
        items = []
        for row, y_top in enumerate((399, 561)):
            for col, x in enumerate((499, 680, 861)):
                items.append(item(f"Lv.{100 + row * 3 + col}",
                                  (x - 24, y_top, x + 24, y_top + 34)))
        return items

    def test_avatar_candidates_are_row_major_indexed(self):
        candidates = up.avatar_candidates_from_ocr(self._grid_items(), (1920, 1080))
        self.assertEqual(len(candidates), 6)
        self.assertEqual([c.index for c in candidates], [1, 2, 3, 4, 5, 6])
        self.assertEqual(candidates[0].label, "Lv.100")
        self.assertEqual(candidates[0].center, (498, 337))
        self.assertEqual(candidates[3].label, "Lv.103")

    def test_ordinal_selection(self):
        candidates = up.avatar_candidates_from_ocr(self._grid_items(), (1920, 1080))
        chosen = up.select_by_ordinal(candidates, "第二行第一个怪物头像", 1080)
        self.assertEqual(chosen.label, "Lv.103")
        self.assertEqual(chosen.center, (498, 499))
        chosen = up.select_by_ordinal(candidates, "第2行第3列", 1080)
        self.assertEqual(chosen.label, "Lv.105")
        chosen = up.select_by_ordinal(candidates, "第5个", 1080)
        self.assertEqual(chosen.label, "Lv.104")
        self.assertIsNone(up.select_by_ordinal(candidates, "最后那个", 1080))
        self.assertIsNone(up.select_by_ordinal(candidates, "第9个", 1080))

    def test_non_level_labels_are_ignored(self):
        items = [item("Lv.100", (475, 399, 523, 433)), item("需求角色", (100, 100, 200, 140))]
        candidates = up.avatar_candidates_from_ocr(items, (1920, 1080))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].label, "Lv.100")


class TemplateTests(unittest.TestCase):
    def test_locate_template_on_synthetic_frame(self):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            self.skipTest(f"image dependency missing: {exc}")
        templates = {t.key: t for t in up.load_templates()}
        self.assertIn("close_x", templates)
        template = templates["close_x"]
        frame = np.full((1080, 1920, 3), 160, dtype=np.uint8)
        h, w = template.image.shape[:2]
        frame[200:200 + h, 1600:1600 + w] = template.image
        hit = up.locate_template(frame, template.image, min_score=0.68)
        self.assertIsNotNone(hit)
        score, bbox = hit
        self.assertGreater(score, 0.99)
        self.assertEqual(bbox, (1600, 200, 1600 + w, 200 + h))

    def test_alias_matching(self):
        templates = up.load_templates()
        self.assertEqual(up.find_template_by_description("右上角的关闭按钮", templates).key, "close_x")
        self.assertEqual(up.find_template_by_description("关闭图标", templates).key, "close_x")
        self.assertIsNone(up.find_template_by_description("确认按钮", templates))
        self.assertIsNone(up.find_template_by_description("某张地图", templates))


class LocateTests(unittest.TestCase):
    def _engine_without_ocr(self, items, template_dir=None):
        try:
            import numpy as np
        except ImportError as exc:
            self.skipTest(f"numpy missing: {exc}")
        engine = up.PerceptionEngine(template_dir=template_dir)
        engine.ocr = lambda frame, min_score=None: list(items)
        return engine

    def test_click_matches_text_and_look_matches_avatar(self):
        import numpy as np

        items = [item("秘境", (263, 428, 323, 461)), item("委托", (264, 327, 322, 359))]
        items.append(item("Lv.100", (475, 399, 523, 433)))
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine_without_ocr(items, template_dir=tmp)
            frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
            result = engine.locate(frame, [
                {"kind": "click", "target": "委托", "explicit": True},
                {"kind": "look", "target": "第一个怪物头像"},
                {"kind": "click", "target": "不存在"},
            ], include_texts=True)
        self.assertEqual(result["frame_size"], [1920, 1080])
        self.assertEqual(result["ocr_items"], 3)
        self.assertEqual(len(result["texts"]), 3)
        plans = [r["plan"] for r in result["results"]]
        self.assertEqual(plans[0]["kind"], "text")
        self.assertEqual(plans[0]["point"], [293, 343])
        self.assertEqual(plans[0]["source"], "server:ocr")
        self.assertEqual(plans[1]["kind"], "icon")
        self.assertEqual(plans[1]["source"], "avatar:Lv.100")
        self.assertEqual(plans[1]["point"], [498, 337])
        self.assertIsNone(plans[2])
        self.assertEqual(result["results"][2]["reason"], "no_match")
        self.assertIn("ocr", result["ms"])
        self.assertIn("icons", result["ms"])

    def test_click_tries_icon_when_text_misses(self):
        import cv2
        import numpy as np

        templates = {t.key: t for t in up.load_templates()}
        if "close_x" not in templates:
            self.skipTest("close_x template missing")
        frame = np.full((1080, 1920, 3), 160, dtype=np.uint8)
        h, w = templates["close_x"].image.shape[:2]
        frame[200:200 + h, 1600:1600 + w] = templates["close_x"].image
        engine = self._engine_without_ocr([], template_dir=None)
        engine.ocr = lambda frame, min_score=None: []
        result = engine.locate(frame, [{"kind": "click", "target": "关闭按钮"}])
        plan = result["results"][0]["plan"]
        self.assertIsNotNone(plan)
        self.assertEqual(plan["kind"], "icon")
        self.assertEqual(plan["source"], "template:close_x")
        self.assertEqual(plan["point"], [1600 + w // 2, 200 + h // 2])
        self.assertEqual(result["results"][0]["tried"][0]["mode"], "text")

    def test_look_falls_back_to_text(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine_without_ocr([item("确认", (900, 600, 960, 640))], template_dir=tmp)
            result = engine.locate(np.zeros((1080, 1920, 3), dtype=np.uint8),
                                   [{"kind": "look", "target": "确认"}])
        plan = result["results"][0]["plan"]
        self.assertIsNotNone(plan)
        self.assertEqual(plan["kind"], "text")
        self.assertEqual(plan["point"], [930, 620])


if __name__ == "__main__":
    unittest.main()
