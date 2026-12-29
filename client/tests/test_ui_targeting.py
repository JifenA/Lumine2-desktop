"""Offline tests for the UI target resolution and precise-click helpers."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lumine2_client.env import ui_targeting as ui


def item(text, bbox, score=0.95):
    return ui.OcrItem(text, tuple(bbox), score)


SPA_TABS = [
    item("见闻", (32, 44, 86, 76)),
    item("委托", (264, 327, 322, 359)),
    item("秘境", (264, 427, 322, 461)),
    item("讨伐", (264, 527, 322, 561)),
    item("声望", (32, 627, 86, 661)),
    item("全部", (250, 740, 310, 774)),
    item("深渊法师", (620, 800, 760, 840)),
    item("查看详情", (1500, 980, 1640, 1014)),
]


class TextNormalizationTests(unittest.TestCase):
    def test_normalize_folds_width_space_and_punctuation(self):
        self.assertEqual(ui.normalize_text(" 领 取 奖 励 "), "领取奖励")
        self.assertEqual(ui.normalize_text("Lv．95"), "lv95")
        self.assertEqual(ui.normalize_text("「秘境」：\n（一）"), "秘境一")
        self.assertEqual(ui.normalize_text(None), "")

    def test_strip_target_suffix_and_prefix(self):
        self.assertEqual(ui.strip_target_suffix("领取奖励按钮"), "领取奖励")
        self.assertEqual(ui.strip_target_suffix("点击委托页签"), "委托")
        self.assertEqual(ui.strip_target_suffix("请点击右上角的关闭按钮"), "右上角的关闭")
        self.assertEqual(ui.strip_target_suffix("按钮"), "按钮")
        self.assertEqual(ui.strip_target_suffix(""), "")


class DirectiveParsingTests(unittest.TestCase):
    def test_explicit_click_tag(self):
        thought = "先回到大世界。<ui_click>领取奖励</ui_click> 然后再移动。"
        directives = ui.parse_ui_directives(thought)
        self.assertEqual([(d.kind, d.target, d.explicit) for d in directives],
                         [("click", "领取奖励", True)])

    def test_explicit_tag_wins_over_quoted_fallback(self):
        thought = "界面上写着「讨伐」，但我要点的是 <ui_click>委托</ui_click>。"
        directives = ui.parse_ui_directives(thought)
        self.assertEqual(len(directives), 1)
        self.assertEqual(directives[0].target, "委托")
        self.assertTrue(directives[0].explicit)

    def test_explicit_tag_strips_quotes_and_dedupes(self):
        thought = "<ui_click>「委托」</ui_click><ui_click>委托</ui_click><ui_look>关闭按钮</ui_look>"
        directives = ui.parse_ui_directives(thought)
        self.assertEqual([(d.kind, d.target) for d in directives],
                         [("click", "委托"), ("look", "关闭按钮")])

    def test_quoted_fallback_from_natural_plan(self):
        thought = "当前在冒险之证界面，先点击左侧的「秘境」页签查看提升指南。"
        directives = ui.parse_ui_directives(thought)
        self.assertEqual(directives, [ui.UiDirective("click", "秘境", False)])

    def test_phrase_fallback_without_quotes(self):
        thought = "需要点击右上角的关闭按钮返回主界面。"
        directives = ui.parse_ui_directives(thought)
        self.assertTrue(any(d.target == "关闭按钮" for d in directives))

    def test_non_target_words_are_ignored(self):
        thought = '屏幕右上角的 "X" 是关闭按钮，不要乱点。'
        targets = [d.target for d in ui.parse_ui_directives(thought)]
        self.assertNotIn("X", targets)
        self.assertNotIn("x", targets)

    def test_no_directive_returns_empty(self):
        self.assertEqual(ui.parse_ui_directives("向左前方走，然后跳跃。"), [])
        self.assertEqual(ui.parse_ui_directives(""), [])
        self.assertEqual(ui.parse_ui_directives(None), [])

    def test_look_directive_without_click(self):
        directives = ui.parse_ui_directives("<ui_look>讨伐列表里的第一个怪物头像</ui_look>")
        self.assertEqual(len(directives), 1)
        self.assertEqual(directives[0].kind, "look")


class TextMatchingTests(unittest.TestCase):
    def test_exact_match(self):
        match = ui.match_text_target("秘境", SPA_TABS)
        self.assertIsNotNone(match)
        self.assertEqual(match.item.text, "秘境")
        self.assertEqual(match.point, (293, 444))
        self.assertGreaterEqual(match.score, 0.99)

    def test_suffix_is_stripped_before_matching(self):
        match = ui.match_text_target("委托页签", SPA_TABS)
        self.assertEqual(match.item.text, "委托")
        self.assertEqual(match.point, (293, 343))

    def test_containment_prefers_best_box(self):
        match = ui.match_text_target("查看", SPA_TABS)
        self.assertEqual(match.item.text, "查看详情")
        self.assertGreaterEqual(match.score, 0.82)

    def test_fuzzy_match_accepts_minor_ocr_noise(self):
        # OCR misread one character of a four-character label.
        match = ui.match_text_target("深洲法师", SPA_TABS, min_score=0.5)
        self.assertIsNotNone(match)
        self.assertEqual(match.item.text, "深渊法师")

    def test_unrelated_labels_do_not_match(self):
        self.assertIsNone(ui.match_text_target("关闭游戏", SPA_TABS))
        self.assertIsNone(ui.match_text_target("委托", [item("讨伐", (0, 0, 60, 30))]))

    def test_short_or_empty_targets_do_not_match(self):
        self.assertIsNone(ui.match_text_target("X", SPA_TABS))
        self.assertIsNone(ui.match_text_target("", SPA_TABS))
        self.assertIsNone(ui.match_text_target("秘境", []))


class ResolveTextClickTests(unittest.TestCase):
    def test_resolves_quoted_target_to_frame_plan(self):
        thought = "先点击左侧的「秘境」页签查看副本。"
        plan, info = ui.resolve_text_click(thought, SPA_TABS, (1920, 1080))
        self.assertEqual(info["reason"], "ok")
        self.assertEqual(plan["target"], "秘境")
        self.assertEqual(plan["text"], "秘境")
        self.assertEqual(plan["point"], [293, 444])
        self.assertEqual(plan["bbox"], [264, 427, 322, 461])
        self.assertEqual(plan["frame_size"], [1920, 1080])
        self.assertFalse(plan["explicit"])

    def test_explicit_tag_is_preferred(self):
        thought = "<ui_click>委托</ui_click>"
        plan, info = ui.resolve_text_click(thought, SPA_TABS, (1920, 1080))
        self.assertTrue(plan["explicit"])
        self.assertEqual(plan["text"], "委托")

    def test_falls_through_to_next_candidate(self):
        thought = "先看「不存在的页签」，再点「讨伐」。"
        plan, info = ui.resolve_text_click(thought, SPA_TABS, (1920, 1080))
        self.assertEqual(plan["text"], "讨伐")
        self.assertEqual([entry["matched"] for entry in info["tried"]], [False, True])

    def test_no_directive(self):
        plan, info = ui.resolve_text_click("向前走。", SPA_TABS, (1920, 1080))
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "no_click_directive")

    def test_no_ocr_match(self):
        plan, info = ui.resolve_text_click("<ui_click>关闭游戏</ui_click>", SPA_TABS, (1920, 1080))
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "no_ocr_match")
        self.assertEqual(len(info["tried"]), 1)
        self.assertFalse(info["tried"][0]["matched"])


class GeometryTests(unittest.TestCase):
    def test_frame_point_maps_to_screen(self):
        rect = (106, 76, 2026, 1156)  # 1920x1080 client at (106, 76)
        self.assertEqual(ui.frame_point_to_screen((293, 444), rect, (1920, 1080)), (399, 520))
        self.assertEqual(ui.frame_point_to_screen((0, 0), rect, (1920, 1080)), (106, 76))
        self.assertEqual(ui.frame_point_to_screen((1919, 1079), rect, (1920, 1080)), (2025, 1155))

    def test_scaled_frame_and_clamping(self):
        rect = (0, 0, 1920, 1080)
        self.assertEqual(ui.frame_point_to_screen((640, 360), rect, (1280, 720)), (960, 540))
        self.assertEqual(ui.frame_point_to_screen((-10, 99999), rect, (1920, 1080)), (0, 1079))

    def test_invalid_frame_size(self):
        with self.assertRaises(ValueError):
            ui.frame_point_to_screen((1, 1), (0, 0, 10, 10), (0, 10))


class OcrFormattingTests(unittest.TestCase):
    def test_format_ocr_hint_dedupes_and_limits(self):
        items = [item("秘境", (0, 0, 10, 10), 0.9), item("秘境", (0, 0, 10, 10), 0.8),
                 item("委托", (0, 0, 10, 10), 0.95), item("很长的描述性句子超过十六个字符限制", (0, 0, 10, 10))]
        hint = ui.format_ocr_hint(items)
        self.assertEqual(hint, "委托 | 秘境")

    def test_rapidocr_engine_parses_boxes(self):
        class FakeOcr:
            def __call__(self, image):
                return [
                    ([[10, 20], [50, 20], [50, 40], [10, 40]], "秘境", 0.9),
                    ([[100, 5], [180, 5], [180, 25], [100, 25]], "委托", 0.92),
                    ([[0, 0], [10, 0], [10, 10], [0, 10]], "noise", 0.1),
                    ([[5, 5], [5, 5], [5, 5], [5, 5]], "empty", 0.99),
                ], None

        engine = ui.RapidOcrEngine(min_score=0.45)
        engine._engine = FakeOcr()
        import numpy as np

        items = engine.recognize(np.zeros((64, 128, 3), dtype=np.uint8))
        self.assertEqual([entry.text for entry in items], ["委托", "秘境"])
        self.assertEqual(items[0].bbox, (100, 5, 180, 25))
        self.assertEqual(items[1].center, (30, 30))

    def test_warmup_runs_one_tiny_inference_on_shared_engine(self):
        calls = []

        class FakeOcr:
            def __call__(self, image):
                calls.append(image.shape)
                return [], None

        with patch.object(ui, "_OCR_WARMED", False), \
                patch.object(ui, "_shared_ocr_engine", return_value=FakeOcr()):
            self.assertTrue(ui.warmup_ocr_engine())
            # A second warmup is a no-op once models are loaded.
            self.assertTrue(ui.warmup_ocr_engine())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2], 3)
        self.assertLess(calls[0][0], 200)

    def test_warmup_returns_false_when_engine_fails(self):
        with patch.object(ui, "_OCR_WARMED", False), \
                patch.object(ui, "_shared_ocr_engine", side_effect=ImportError("no rapidocr")):
            self.assertFalse(ui.warmup_ocr_engine())
        engine = ui.RapidOcrEngine()
        with patch.object(ui, "_OCR_WARMED", False), \
                patch.object(ui, "_shared_ocr_engine", side_effect=ImportError("no rapidocr")):
            self.assertFalse(engine.warmup())
        self.assertFalse(engine.warmed)

    def test_ui_click_enabled_env_flag(self):
        self.assertTrue(ui.ui_click_enabled({}))
        self.assertTrue(ui.ui_click_enabled({"LUMINE_UI_CLICK": "yes"}))
        for value in ("0", "false", "OFF", " no "):
            self.assertFalse(ui.ui_click_enabled({"LUMINE_UI_CLICK": value}))

    def test_ui_look_model_flag_defaults_off(self):
        self.assertFalse(ui.ui_look_model_enabled({}))
        self.assertFalse(ui.ui_look_model_enabled({"LUMINE_UI_LOOK_MODEL": "0"}))
        for value in ("1", "true", "ON", " yes "):
            self.assertTrue(ui.ui_look_model_enabled({"LUMINE_UI_LOOK_MODEL": value}))

    def test_cli_prewarm_respects_disable_flag(self):
        from lumine2_client import cli
        import os

        with patch.dict(os.environ, {"LUMINE_UI_CLICK": "0"}):
            self.assertIsNone(cli.prewarm_ui_ocr())
        thread = None
        try:
            with patch.dict(os.environ, {"LUMINE_UI_CLICK": "1"}), \
                    patch.object(ui, "_OCR_WARMED", False), \
                    patch.object(ui, "_shared_ocr_engine", side_effect=ImportError("no rapidocr")):
                thread = cli.prewarm_ui_ocr()
                self.assertIsNotNone(thread)
                thread.join(timeout=5)
        finally:
            if thread is not None and thread.is_alive():
                thread.join(timeout=5)


class FrameChangeTests(unittest.TestCase):
    def test_identical_and_changed_frames(self):
        import numpy as np

        before = np.full((40, 60, 3), 100, dtype=np.uint8)
        after = before.copy()
        self.assertEqual(ui.frame_change(before, after)["changed_fraction"], 0.0)
        after[10:20, 10:20] = 200
        whole = ui.frame_change(before, after)
        self.assertAlmostEqual(whole["changed_fraction"], 100 / (40 * 60), places=3)
        roi = ui.frame_change(before, after, roi=(10, 10, 20, 20))
        self.assertAlmostEqual(roi["changed_fraction"], 1.0)
        self.assertIsNone(ui.frame_change(before, before[:10]))
        self.assertIsNone(ui.frame_change(before, after, roi=(30, 30, 30, 40)))


class ActionSuppressionTests(unittest.TestCase):
    def test_suppress_pointer_keeps_keys_and_wheel(self):
        action = [((12, -4, 3), ["W", "LMB"]), ((0, 5, 0), ["shift", "RMB"]), ((1, 1, -2), [])]
        cleaned = ui.suppress_pointer_action(action)
        self.assertEqual(cleaned, [((0, 0, 3), ["W"]), ((0, 0, 0), ["shift"]), ((0, 0, -2), [])])
        # Original action is untouched.
        self.assertEqual(action[0][0], (12, -4, 3))
        self.assertEqual(action[0][1], ["W", "LMB"])


class ClickExecutionTests(unittest.TestCase):
    def test_click_client_point_moves_clicks_and_reports(self):
        calls = []

        def fake_set_cursor(x, y):
            calls.append(("set", x, y))
            state["pos"] = (x, y)
            return True

        state = {"pos": (0, 0)}

        with patch("lumine2_client.env.windows_input.get_client_rect_on_screen",
                   return_value=(106, 76, 2026, 1156)), \
                patch("lumine2_client.env.windows_input.set_cursor_pos", side_effect=fake_set_cursor), \
                patch("lumine2_client.env.windows_input.get_cursor_pos", side_effect=lambda: state["pos"]), \
                patch("lumine2_client.env.windows_input.set_mouse_button",
                      side_effect=lambda button, pressed: calls.append(
                          ("mouse", button, pressed)) or True), \
                patch("lumine2_client.env.ui_targeting.time.sleep"):
            record = ui.click_client_point(1234, (293, 444))

        self.assertEqual(record["screen_point"], [399, 520])
        self.assertEqual(record["cursor_error_px"], [0, 0])
        self.assertEqual(record["client_rect"], [106, 76, 2026, 1156])
        self.assertEqual(calls, [("set", 399, 520), ("mouse", "left", True), ("mouse", "left", False)])

    def test_click_client_point_raises_when_cursor_rejected(self):
        with patch("lumine2_client.env.windows_input.get_client_rect_on_screen",
                   return_value=(0, 0, 1920, 1080)), \
                patch("lumine2_client.env.windows_input.set_cursor_pos", return_value=False), \
                patch("lumine2_client.env.ui_targeting.time.sleep"):
            with self.assertRaises(RuntimeError):
                ui.click_client_point(1234, (10, 10))


class ExecuteBatchUiClickTests(unittest.TestCase):
    def setUp(self):
        try:
            import gymnasium  # noqa: F401
            from lumine2_client import run  # noqa: F401
            from lumine2_client.env import game_env  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"client runtime dependency missing: {exc}")

    def _game(self, click_error=None):
        from lumine2_client import run

        class FakeGame:
            action_duration = 0.05
            active_keys = set()

            def __init__(self):
                self.calls = []

            def focus_state(self):
                return True, 1, 0.0

            def _execute_no_op_action(self):
                self.calls.append(("noop",))

            def ui_click(self, point, *, frame_size=(1920, 1080), bbox=None, reference=None):
                self.calls.append(("click", tuple(point), tuple(frame_size)))
                self.ui_click_args = {"bbox": bbox, "reference": reference}
                if click_error is not None:
                    raise click_error
                return {"screen_point": [399, 520], "cursor_error_px": [0, 0]}

            def step(self, action, *, keep_inputs=None, focus_generation=None):
                self.calls.append(("step", action))

        return run, FakeGame()

    def test_ui_click_runs_before_step_and_is_logged(self):
        run, game = self._game()
        import time as _time

        window = run.ObservationWindow(_time.monotonic(), _time.monotonic() + 5, 1)
        action = ui.suppress_pointer_action([((5, 5, 0), ["W", "LMB"])] * 6)
        reference = object()
        info = {}
        plan = {"point": [293, 444], "frame_size": [1920, 1080],
                "bbox": [264, 427, 322, 461], "reference": reference, "record": info}
        timing = {}
        ok = run._execute_batch(game, action, timing, window, set(), set(), ui_click=plan)
        self.assertTrue(ok)
        self.assertEqual(game.calls[0], ("click", (293, 444), (1920, 1080)))
        self.assertEqual(game.ui_click_args["bbox"], [264, 427, 322, 461])
        self.assertIs(game.ui_click_args["reference"], reference)
        self.assertEqual(game.calls[1][0], "step")
        self.assertEqual(game.calls[1][1][0], ((0, 0, 0), ["W"]))
        self.assertEqual(plan["click"]["screen_point"], [399, 520])
        self.assertIs(info["click"], plan["click"])
        self.assertIn("click_ms", plan)
        self.assertIn("click_ms", info)
        self.assertNotIn("click_error", plan)

    def test_ui_click_failure_is_logged_and_step_still_runs(self):
        run, game = self._game(click_error=RuntimeError("SendInput failed"))
        import time as _time

        window = run.ObservationWindow(_time.monotonic(), _time.monotonic() + 5, 1)
        action = [((0, 0, 0), [])] * 6
        plan = {"point": [10, 10], "frame_size": [1920, 1080]}
        timing = {}
        ok = run._execute_batch(game, action, timing, window, set(), set(), ui_click=plan)
        self.assertTrue(ok)
        self.assertEqual(plan["click_error"], "RuntimeError: SendInput failed")
        self.assertEqual(game.calls[-1][0], "step")

    def test_expired_window_discards_instead_of_clicking(self):
        run, game = self._game()
        import time as _time

        window = run.ObservationWindow(_time.monotonic() - 5, _time.monotonic() - 1, 1)
        plan = {"point": [10, 10], "frame_size": [1920, 1080]}
        timing = {}
        ok = run._execute_batch(game, [((0, 0, 0), [])] * 6, timing, window, set(), set(), ui_click=plan)
        self.assertFalse(ok)
        self.assertEqual(game.calls, [("noop",)])
        self.assertEqual(timing["discard_reason"], "observation_expired")
        self.assertNotIn("click", plan)


class RegionVerificationTests(unittest.TestCase):
    def test_unchanged_region_passes(self):
        import numpy as np

        frame = np.full((300, 400, 3), 90, dtype=np.uint8)
        result = ui.verify_region_unchanged(frame, frame.copy(), (100, 100, 160, 130))
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"], "unchanged")
        self.assertEqual(result["changed_fraction"], 0.0)

    def test_changed_region_fails(self):
        import numpy as np

        before = np.full((300, 400, 3), 90, dtype=np.uint8)
        after = before.copy()
        after[90:140, 90:170] = 220
        result = ui.verify_region_unchanged(before, after, (100, 100, 160, 130))
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "region_changed")
        self.assertGreater(result["changed_fraction"], 0.25)

    def test_change_outside_region_is_ignored(self):
        import numpy as np

        before = np.full((300, 400, 3), 90, dtype=np.uint8)
        after = before.copy()
        after[250:290, 300:390] = 220
        result = ui.verify_region_unchanged(before, after, (100, 100, 160, 130), pad=8)
        self.assertTrue(result["ok"])

    def test_scaled_live_frame_is_compared_in_reference_space(self):
        import numpy as np

        before = np.full((1080, 1920, 3), 80, dtype=np.uint8)
        before[420:470, 260:330] = 150
        live = np.full((720, 1280, 3), 80, dtype=np.uint8)
        live[280:313, 173:220] = 150
        result = ui.verify_region_unchanged(before, live, (263, 428, 323, 461), pad=8)
        self.assertTrue(result["ok"], result)
        live[280:313, 173:220] = 20
        result = ui.verify_region_unchanged(before, live, (263, 428, 323, 461), pad=8)
        self.assertFalse(result["ok"])

    def test_missing_or_invalid_frames(self):
        import numpy as np

        frame = np.zeros((30, 40, 3), dtype=np.uint8)
        self.assertFalse(ui.verify_region_unchanged(frame, None, (0, 0, 10, 10))["ok"])
        self.assertFalse(ui.verify_region_unchanged(None, frame, (0, 0, 10, 10))["ok"])
        outside = ui.verify_region_unchanged(frame, frame, (500, 500, 600, 600))
        self.assertFalse(outside["ok"])
        self.assertEqual(outside["reason"], "empty_region")


class GameEnvUiClickTests(unittest.TestCase):
    def setUp(self):
        try:
            import gymnasium  # noqa: F401
            from lumine2_client.env import game_env  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"client runtime dependency missing: {exc}")

    def _env(self, live_frame):
        import threading
        import time as _time
        from lumine2_client.env import game_env

        class FakeEnv(game_env.GeneralGameEnv):
            def __init__(self):
                self.game_hwnd = 4242
                self._action_focus_generation = None
                self.max_frame_age_seconds = 2.0
                self.frame_lock = threading.Lock()
                self.frame_buffer = live_frame
                self.frame_captured_monotonic = _time.monotonic()
                self.confined = 0
                self.released = 0

            def _check_realtime_input(self):
                pass

            def focus_state(self):
                return True, 1, 0.0

            def _confine_cursor_to_game(self):
                self.confined += 1

            def _release_cursor_clip(self):
                self.released += 1

        return FakeEnv()

    def test_unchanged_region_clicks(self):
        import numpy as np

        reference = np.full((200, 300, 3), 70, dtype=np.uint8)
        env = self._env(reference.copy())
        with patch("lumine2_client.env.ui_targeting.click_client_point",
                   return_value={"screen_point": [10, 20]}) as click:
            result = env.ui_click((15, 20), frame_size=(300, 200), bbox=(5, 10, 25, 30),
                                  reference=reference)
        self.assertNotIn("skipped", result)
        self.assertTrue(result["verification"]["ok"])
        click.assert_called_once()
        self.assertEqual(env.confined, 1)
        self.assertEqual(env.released, 1)

    def test_changed_region_skips_click(self):
        import numpy as np

        reference = np.full((200, 300, 3), 70, dtype=np.uint8)
        live = reference.copy()
        live[0:60, 0:60] = 250
        env = self._env(live)
        with patch("lumine2_client.env.ui_targeting.click_client_point") as click:
            result = env.ui_click((15, 20), frame_size=(300, 200), bbox=(5, 10, 25, 30),
                                  reference=reference)
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "region_changed")
        click.assert_not_called()
        self.assertEqual(env.confined, 0)
        self.assertEqual(env.released, 0)

    def test_stale_live_frame_skips_click(self):
        import numpy as np

        reference = np.full((200, 300, 3), 70, dtype=np.uint8)
        env = self._env(reference.copy())
        env.frame_captured_monotonic -= 10.0
        with patch("lumine2_client.env.ui_targeting.click_client_point") as click:
            result = env.ui_click((15, 20), frame_size=(300, 200), bbox=(5, 10, 25, 30),
                                  reference=reference)
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "live_frame_stale")
        click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
