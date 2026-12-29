"""Offline tests for the icon (<ui_look>) resolution helpers."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lumine2_client.env import ui_icons as icons
from lumine2_client.env import ui_targeting as ui


def ocr(text, bbox, score=0.9):
    return ui.OcrItem(text, tuple(bbox), score)


# Avatar labels observed on the adventure handbook 讨伐 page (1080p):
# label top y~400/561/725, columns x~500/681/863 -> portraits ~61px higher.
AVATAR_ITEMS = [
    ocr("Lv.104", (473, 400, 527, 417), 0.85),
    ocr("Lv.103", (653, 400, 709, 417), 0.78),
    ocr("Lv.100", (828, 397, 896, 419), 0.71),
    ocr("Lv.100", (468, 561, 531, 584), 0.83),
    ocr("Lv.94", (651, 567, 710, 591), 0.75),
    ocr("Lv.101", (837, 563, 891, 581), 0.84),
    ocr("Lv.100", (469, 725, 531, 748), 0.79),
    ocr("Lv.93", (651, 725, 708, 749), 0.80),
    ocr("Lv.100", (835, 725, 896, 748), 0.82),
    ocr("讨伐", (273, 527, 333, 561), 0.67),
]


class IconBankTests(unittest.TestCase):
    def test_bank_loads_close_template(self):
        bank = icons.load_icon_bank()
        keys = [t.key for t in bank]
        self.assertIn("close_x", keys)
        template = next(t for t in bank if t.key == "close_x")
        self.assertIsNotNone(template.image)
        self.assertGreater(template.image.shape[0], 20)

    def test_description_alias_resolution(self):
        for description in ("关闭按钮", "右上角的关闭按钮", "x", "X", "关闭", "叉号"):
            template = icons.find_template_by_description(description)
            self.assertIsNotNone(template, description)
            self.assertEqual(template.key, "close_x", description)
        for description in ("确认按钮", "怪物头像", "追踪", "领取奖励"):
            self.assertIsNone(icons.find_template_by_description(description), description)


class TemplateLocateTests(unittest.TestCase):
    def setUp(self):
        import cv2
        import numpy as np

        self.cv2 = cv2
        self.np = np
        template = next(t for t in icons.load_icon_bank() if t.key == "close_x")
        self.template = template
        rng = np.random.default_rng(7)
        self.noise = rng.integers(0, 255, (1080, 1920, 3), dtype=np.uint8)

    def _frame_with_template(self, scale=1.0):
        if scale != 1.0:
            base = self.cv2.resize(self.noise, (int(1920 * scale), int(1080 * scale)),
                                   interpolation=self.cv2.INTER_AREA)
        else:
            base = self.noise
        frame = base.copy()
        h, w = self.template.image.shape[:2]
        tw, th = int(round(w * scale)), int(round(h * scale))
        scaled = self.cv2.resize(self.template.image, (tw, th),
                                 interpolation=self.cv2.INTER_AREA if scale < 1 else self.cv2.INTER_LINEAR)
        x, y = int(round(1652 * scale)), int(round(214 * scale))
        frame[y:y + th, x:x + tw] = scaled
        return frame, (x, y, x + tw, y + th)

    def test_finds_template_at_1080p(self):
        frame, expected = self._frame_with_template(1.0)
        hit = icons.locate_template(frame, self.template.image)
        self.assertIsNotNone(hit)
        score, bbox = hit
        self.assertGreater(score, 0.95)
        for got, want in zip(bbox, expected):
            self.assertLessEqual(abs(got - want), 2)

    def test_finds_template_at_scaled_resolution(self):
        frame, expected = self._frame_with_template(900 / 1080.0)
        hit = icons.locate_template(frame, self.template.image)
        self.assertIsNotNone(hit)
        score, bbox = hit
        self.assertGreater(score, 0.9)
        for got, want in zip(bbox, expected):
            self.assertLessEqual(abs(got - want), 4)

    def test_no_false_positive_on_noise(self):
        self.assertIsNone(icons.locate_template(self.noise, self.template.image))


class AvatarCandidateTests(unittest.TestCase):
    def test_avatars_from_lv_labels_are_row_major(self):
        candidates = icons.avatar_candidates_from_ocr(AVATAR_ITEMS, (1920, 1080))
        self.assertEqual(len(candidates), 9)
        self.assertEqual([c.index for c in candidates], list(range(1, 10)))
        self.assertEqual([c.label for c in candidates],
                         ["Lv.104", "Lv.103", "Lv.100", "Lv.100", "Lv.94", "Lv.101",
                          "Lv.100", "Lv.93", "Lv.100"])
        # first avatar: label centre x=500, top y=400 -> portrait centre ~(500, 339)
        first = candidates[0]
        self.assertLessEqual(abs(first.center[0] - 500), 2)
        self.assertLessEqual(abs(first.center[1] - (400 - int(round(0.0565 * 1080)))), 2)
        # second row, second column is the selected Lv.94 portrait
        self.assertEqual(candidates[4].label, "Lv.94")
        self.assertLessEqual(abs(candidates[4].center[0] - 680), 2)
        self.assertLessEqual(abs(candidates[4].center[1] - 506), 2)

    def test_non_lv_items_ignored(self):
        self.assertEqual(icons.avatar_candidates_from_ocr([ocr("讨伐", (0, 0, 50, 30))], (1920, 1080)), [])

    def test_row_major_groups_rows_with_tolerance(self):
        a = icons.IconCandidate(0, "avatar", "a", (0, 100, 20, 120), 1.0)
        b = icons.IconCandidate(0, "avatar", "b", (100, 104, 120, 124), 1.0)
        c = icons.IconCandidate(0, "avatar", "c", (0, 210, 20, 230), 1.0)
        ordered = icons.row_major([c, b, a], 1080)
        self.assertEqual([x.label for x in ordered], ["a", "b", "c"])
        self.assertEqual([x.index for x in ordered], [1, 2, 3])


class OrdinalTests(unittest.TestCase):
    def test_parse_index_ordinals(self):
        self.assertEqual(icons.parse_ordinal("第二个怪物头像"), {"index": 2})
        self.assertEqual(icons.parse_ordinal("第3个怪物"), {"index": 3})
        self.assertEqual(icons.parse_ordinal("选择 4 号"), {"index": 4})
        self.assertEqual(icons.parse_ordinal("第十二个"), {"index": 12})
        self.assertIsNone(icons.parse_ordinal("左上角的怪物头像"))
        self.assertIsNone(icons.parse_ordinal(""))

    def test_parse_row_col_ordinals(self):
        self.assertEqual(icons.parse_ordinal("第二行第一个怪物头像"), {"row": 2, "col": 1})
        self.assertEqual(icons.parse_ordinal("第2行第3列"), {"row": 2, "col": 3})
        self.assertEqual(icons.parse_ordinal("第1行 第2个"), {"row": 1, "col": 2})

    def test_select_by_ordinal(self):
        candidates = icons.avatar_candidates_from_ocr(AVATAR_ITEMS, (1920, 1080))
        self.assertEqual(icons.select_by_ordinal(candidates, "第二个怪物头像", 1080).label, "Lv.103")
        chosen = icons.select_by_ordinal(candidates, "第二行第二个怪物头像", 1080)
        self.assertEqual(chosen.label, "Lv.94")
        self.assertIsNone(icons.select_by_ordinal(candidates, "第九行第一个", 1080))
        self.assertIsNone(icons.select_by_ordinal(candidates, "第十五个", 1080))
        self.assertIsNone(icons.select_by_ordinal(candidates, "怪物头像", 1080))


class ResolveIconClickTests(unittest.TestCase):
    def setUp(self):
        import cv2
        import numpy as np

        self.cv2 = cv2
        self.np = np
        template = next(t for t in icons.load_icon_bank() if t.key == "close_x")
        rng = np.random.default_rng(3)
        self.frame = rng.integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
        h, w = template.image.shape[:2]
        self.x_origin = (1652, 214)
        self.frame[214:214 + h, 1652:1652 + w] = template.image

    def test_look_close_button_uses_template(self):
        plan, info = icons.resolve_icon_click("<ui_look>右上角的关闭按钮</ui_look>", self.frame, [])
        self.assertIsNotNone(plan)
        self.assertEqual(plan["kind"], "icon")
        self.assertEqual(plan["source"], "template:close_x")
        self.assertEqual(plan["frame_size"], [1920, 1080])
        self.assertLessEqual(abs(plan["point"][0] - (self.x_origin[0] + 24)), 4)
        self.assertLessEqual(abs(plan["point"][1] - (self.x_origin[1] + 24)), 4)
        self.assertEqual(info["reason"], "ok")

    def test_look_avatar_ordinal_uses_ocr_labels(self):
        plan, info = icons.resolve_icon_click("<ui_look>第二行第二个怪物头像</ui_look>", self.frame, AVATAR_ITEMS)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["source"], "avatar:Lv.94")
        self.assertEqual(len(info["candidates"]), 9)
        self.assertLessEqual(abs(plan["point"][0] - 680), 2)

    def test_unresolved_look_offers_candidates_for_model(self):
        plan, info = icons.resolve_icon_click("<ui_look>确认按钮</ui_look>", self.frame, AVATAR_ITEMS)
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "needs_choice")
        kinds = {c["kind"] for c in info["candidates"]}
        self.assertIn("avatar", kinds)
        self.assertIn("template", kinds)  # the X template is also offered

    def test_no_look_directive(self):
        plan, info = icons.resolve_icon_click("点击「委托」页签", self.frame, AVATAR_ITEMS)
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "no_look_directive")

    def test_no_icon_on_empty_frame(self):
        empty = self.np.zeros((1080, 1920, 3), dtype=self.np.uint8)
        plan, info = icons.resolve_icon_click("<ui_look>关闭按钮</ui_look>", empty, [])
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "no_icon_match")
        self.assertEqual(info["candidates"], [])


class AnnotateAndChoiceTests(unittest.TestCase):
    def test_annotate_returns_small_jpeg(self):
        import cv2
        import numpy as np

        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        candidates = [c.as_dict() for c in icons.avatar_candidates_from_ocr(AVATAR_ITEMS, (1920, 1080))]
        data = icons.annotate_candidates(frame, candidates)
        self.assertTrue(data[:2] == b"\xff\xd8")
        decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        self.assertLessEqual(max(decoded.shape[:2]), 1280)

    def test_parse_icon_choice(self):
        self.assertEqual(icons.parse_icon_choice("<ui_click>2</ui_click>", 5), 2)
        self.assertEqual(icons.parse_icon_choice("思考... 选择编号 3 吧", 5), 3)
        self.assertEqual(icons.parse_icon_choice("我选第三个", 5), 3)
        self.assertIsNone(icons.parse_icon_choice("<ui_click>0</ui_click>", 5))
        self.assertIsNone(icons.parse_icon_choice("<ui_click>9</ui_click>", 5))
        self.assertIsNone(icons.parse_icon_choice("完全不相关", 5))
        self.assertIsNone(icons.parse_icon_choice("", 5))
        self.assertIsNone(icons.parse_icon_choice(None, 5))


class ResolveThoughtIntegrationTests(unittest.TestCase):
    def setUp(self):
        from lumine2_client import run

        self.run = run
        template = next(t for t in icons.load_icon_bank() if t.key == "close_x")
        rng = self.np_random = __import__("numpy").random.default_rng(5)
        self.frame = rng.integers(0, 255, (1080, 1920, 3), dtype=__import__("numpy").uint8)
        h, w = template.image.shape[:2]
        self.frame[214:214 + h, 1652:1652 + w] = template.image
        self.avatar_items = AVATAR_ITEMS

    def test_text_and_look_in_same_thought(self):
        # Text target does not exist in OCR boxes -> falls through to look.
        thought = "先点「不存在的按钮」，<ui_look>右上角的关闭按钮</ui_look>"
        plan, info = self.run._resolve_ui_thought(thought, self.frame, self.avatar_items, None, True)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["kind"], "icon")
        self.assertEqual(info["reason"], "no_ocr_match")
        self.assertEqual(info["look"]["reason"], "ok")

    def test_model_choice_round_trip(self):
        class FakeModel:
            def __init__(self, reply):
                self.reply = reply
                self.calls = []

            def complete(self, messages, **kwargs):
                self.calls.append((messages, kwargs))
                return self.reply

        model = FakeModel("我想想……<ui_click>1</ui_click>")
        plan, info = self.run._resolve_ui_thought(
            "<ui_look>确认按钮</ui_look>", self.frame, self.avatar_items, model, True)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["source"], "model_choice:1")
        self.assertTrue(model.calls[0][1].get("plain_chat"))
        self.assertIn("look_choice", info)
        chosen = info["candidates"][0]
        self.assertEqual(plan["point"], chosen["center"])

    def test_model_failure_is_logged_and_falls_back(self):
        class FailingModel:
            def complete(self, messages, **kwargs):
                raise RuntimeError("model offline")

        plan, info = self.run._resolve_ui_thought(
            "<ui_look>确认按钮</ui_look>", self.frame, self.avatar_items, FailingModel(), True)
        self.assertIsNone(plan)
        self.assertIn("model offline", info["look_error"])
        self.assertEqual(info["reason"], "needs_choice")

    def test_look_model_disabled_skips_round_trip(self):
        class ForbiddenModel:
            def complete(self, *args, **kwargs):
                raise AssertionError("model must not be called")

        plan, info = self.run._resolve_ui_thought(
            "<ui_look>确认按钮</ui_look>", self.frame, self.avatar_items, ForbiddenModel(), False)
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "needs_choice")


class ModelClientPlainChatTests(unittest.TestCase):
    def _client(self):
        try:
            import requests  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"client runtime dependency missing: {exc}")
        from lumine2_client.model.client import ModelClient

        client = ModelClient("http://127.0.0.1:9/v1/chat/completions", "Lumine2")
        client.server_reasoning = False
        return client

    def _fake_response(self, message):
        import json

        body = json.dumps({"choices": [{"message": {"content": message}}]}, ensure_ascii=False).encode("utf-8")

        class Response:
            ok = True
            status_code = 200
            headers = {}
            content = body

            def raise_for_status(self):
                pass

            def json(self):
                return json.loads(body.decode("utf-8"))

        return Response()

    def test_plain_chat_omits_action_only(self):
        import orjson

        client = self._client()
        captured = {}
        response = self._fake_response("<ui_click>2</ui_click>")

        def fake_request(method, url, *, peer_body=None, **kwargs):
            captured["peer_body"] = peer_body
            captured["kwargs"] = kwargs
            return response

        with patch.object(client, "_request", side_effect=fake_request):
            reply = client.complete([{"role": "user", "content": "hi"}], plain_chat=True)
        self.assertEqual(reply, "<ui_click>2</ui_click>")
        payload = captured["peer_body"] or orjson.loads(captured["kwargs"]["data"])
        self.assertNotIn("action_only", payload)
        self.assertNotIn("include_reasoning_context", payload)

    def test_default_instant_request_still_forces_action_only(self):
        import orjson

        client = self._client()
        captured = {}
        response = self._fake_response("ok")

        def fake_request(method, url, *, peer_body=None, **kwargs):
            captured["peer_body"] = peer_body
            captured["kwargs"] = kwargs
            return response

        with patch.object(client, "_request", side_effect=fake_request):
            reply = client.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(reply, "ok")
        payload = captured["peer_body"] or orjson.loads(captured["kwargs"]["data"])
        self.assertTrue(payload.get("action_only"))


if __name__ == "__main__":
    unittest.main()
