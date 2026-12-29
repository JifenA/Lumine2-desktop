"""Offline state-machine tests for client UI skills (fake game + fake sidecar)."""

import sys
import threading
import unittest

import numpy as np

from lumine2_client.env.ui_skills import (
    SkillCall, UiSkillRuntime, breadcrumb_matches, format_tool_message, format_tool_result,
)


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, float(seconds))


class FakeGame:
    """Small GameEnv stand-ins: frames change whenever ``touch`` bumps revision."""

    def __init__(self, state="main", frame_size=(640, 360), clock=None):
        self.state = state
        self.frame_size = frame_size
        self.clock = clock or Clock()
        self.focused = True
        self.generation = 1
        self.stop_event = threading.Event()
        self.active_keys = set()
        self.frame_num = 0
        self.revision = 0
        self.panel_open = False
        self.keys = []
        self.clicks = []
        self.on_press = None
        self.on_click = None
        self.ignore_esc = False
        self.ignore_m = False
        self.templates = {}

    def touch(self):
        self.revision += 1

    def frame(self):
        w, h = self.frame_size
        value = 10 + (self.revision * 17) % 200
        return np.full((h, w, 3), value, dtype=np.uint8)

    def templates_for(self, state):
        return list(self.templates.get(state, []))

    def observe(self, *, after_frame_id=None):
        self.frame_num += 1
        return self.frame(), {
            "observation_frame_id": self.frame_num,
            "observation_captured_monotonic": self.clock.monotonic(),
            "observation_focus_generation": self.generation,
        }

    def focus_state(self):
        return self.focused, self.generation, 0.0

    def _set_key(self, key, pressed):
        self.keys.append((key, pressed))
        if pressed:
            if self.on_press is not None:
                self.on_press(key, self)
        return True

    def _release_keys(self, keys):
        for key in list(keys):
            self._set_key(key, False)
        self.active_keys.clear()

    def ui_click(self, point, *, frame_size=(1920, 1080), hold_ms=45, settle_ms=60,
                 bbox=None, reference=None):
        if not self.focused:
            raise RuntimeError("Game focus changed during the action")
        point = (int(point[0]), int(point[1]))
        self.clicks.append(point)
        if self.on_click is not None:
            self.on_click(point, self)
        return {"frame_point": list(point), "frame_size": list(frame_size)}


def hit(key, point, role="button", score=0.99):
    return {"key": key, "role": role, "score": score, "point": list(point),
            "bbox": [point[0] - 10, point[1] - 5, point[0] + 10, point[1] + 5]}


def panel(title, breadcrumb, confirm_point=(520, 300), close_point=(600, 30)):
    return {
        "title": {"text": title, "bbox": [420, 10, 600, 60], "point": [500, 35]} if title else None,
        "breadcrumb": ({"text": breadcrumb, "items": [], "bbox": [420, 70, 600, 100],
                        "point": [500, 85]} if breadcrumb else None),
        "confirm": {"text": "传送", "bbox": [490, 285, 550, 315], "point": list(confirm_point)},
        "close": {"text": "X", "bbox": [590, 18, 610, 42], "point": list(close_point)},
    }


class FakeRemote:
    CAPS = ["ui.locate", "ui.observe", "map.markers", "ui.click_template"]

    def __init__(self, game, *, markers=None, panels=None, templates=None, texts=None):
        self.game = game
        self.empty_markers = 0
        self.markers = list(markers or [])
        self.panels = dict(panels or {})
        self.templates = templates or {}
        self.texts = list(texts or [])
        self.current_panel = None
        self.fail_observe = False
        self.calls = []
        game.on_click = self.handle_click
        game.on_press = self.handle_press
        game.templates = templates or {}

    def health(self):
        return {"ok": True, "capabilities": list(self.CAPS)}

    def _state_payload(self, want):
        game = self.game
        state = game.state
        flags = {}
        bag_page = bag_label = None
        templates = game.templates_for(state)
        if state == "main":
            category, flags = "main", {"in_main_ui": True}
        elif state == "big_map":
            # Real sidecar: map_close_button is visible on the plain map and
            # covered by the detail panel once it opens.
            category = "big_map"
            flags = {"in_big_map": True}
            if not game.panel_open:
                flags["closable"] = True
            templates = []
        elif state == "bag":
            category, bag_page, bag_label = "bag", "material", "材料"
        elif state == "prompt":
            category, flags = "menu", {"prompt_dialog": True}
        elif state == "menu":
            category = "menu"
        elif state == "talk":
            category, flags = "talk", {"in_talk": True}
        else:
            category = "unknown"
        payload = {
            "ui": {"category": category, "flags": flags},
            "bag_page": bag_page,
            "bag_page_label": bag_label,
            "frame_size": list(game.frame_size),
            "templates": templates,
        }
        if "map" in want:
            payload["map"] = {"is_big_map": category == "big_map", "zoom_ratio": 0.5,
                              "zoom_slider_y": 540, "scale_level": None, "underground": False}
        if "texts" in want:
            payload["texts"] = self.texts
        if "panel" in want:
            payload["panel"] = self.current_panel if game.panel_open and self.current_panel else panel(None, None)
        return payload

    def observe(self, frame, *, want=("state",), include_map=False, timeout=None):
        self.calls.append(("observe", tuple(want)))
        if self.fail_observe:
            raise RuntimeError("sidecar unavailable")
        want = list(want or ())
        if include_map and "map" not in want:
            want.append("map")
        return self._state_payload(want)

    def map_markers(self, frame, *, classes=None, panel_open=False, timeout=None):
        self.calls.append(("markers", tuple(classes or ()), bool(panel_open)))
        wanted = set(classes or ("teleport_waypoint",))
        markers = [dict(item) for item in self.markers if item.get("class") in wanted]
        if self.empty_markers > 0:
            self.empty_markers -= 1
            markers = []
        return {"markers": markers, "frame_size": list(self.game.frame_size),
                "counts": {}, "big_map": {"is_big_map": True}}

    def click_template(self, frame, target, *, roi=None, timeout=None):
        self.calls.append(("click_template", target))
        if target in self.templates:
            return {"point": [int(self.templates[target]["point"][0]),
                              int(self.templates[target]["point"][1])],
                    "bbox": list(self.templates[target].get("bbox", [0, 0, 200, 200])),
                    "frame_size": list(self.game.frame_size), "template": target, "score": 0.95}
        return None

    def handle_click(self, point, game):
        if game.state == "big_map":
            if not game.panel_open:
                selected = self.panels.get(point)
                if selected is not None:
                    self.current_panel = selected
                    game.panel_open = True
            else:
                current = self.current_panel or {}
                close_point = (current.get("close") or {}).get("point")
                confirm_point = (current.get("confirm") or {}).get("point")
                fallback = self.templates.get("go_teleport")
                fallback_point = fallback.get("point") if isinstance(fallback, dict) else None
                if close_point == list(point):
                    game.panel_open = False
                    self.current_panel = None
                elif confirm_point == list(point) or fallback_point == list(point):
                    game.panel_open = False
                    self.current_panel = None
                    game.state = "main"
        elif game.state == "bag":
            close_points = [list(item.get("point") or []) for item in game.templates_for("bag")]
            if list(point) in close_points:
                game.state = "main"
        elif game.state in ("prompt", "menu"):
            hit_points = [list(item.get("point") or []) for item in game.templates_for(game.state)]
            if list(point) in hit_points:
                game.state = "main"
        game.touch()

    def handle_press(self, key, game):
        if key == "m" and game.state == "main" and not game.ignore_m:
            game.state = "big_map"
            game.panel_open = False
            game.touch()
        elif key == "esc" and not game.ignore_esc and game.state in ("bag", "menu", "big_map", "prompt", "unknown"):
            game.state = "main"
            game.panel_open = False
            game.touch()
        elif key == "space" and game.state == "talk":
            game.state = "main"
            game.touch()


def make_runtime(testcase, state="main", **remote_kwargs):
    clock = Clock()
    game = FakeGame(state, clock=clock)
    remote = FakeRemote(game, **remote_kwargs)
    runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                             sleep=clock.sleep, clock=clock.monotonic)
    testcase.addCleanup(lambda: None)
    return game, remote, runtime


def markers_around_center():
    # 24 pins; sorted by distance from (320, 180) the three closest are chosen first.
    points = [(320, 180), (360, 180), (300, 180)]
    idx = 0
    for y in (100, 260, 40, 320):
        for x in (80, 160, 240, 320, 400, 480, 560):
            if len(points) >= 24:
                break
            if (x, y) not in points:
                points.append((x, y))
    return [{"class": "teleport_waypoint", "point": [x, y], "key": "teleport_waypoint",
             "bbox": [x - 10, y - 12, x + 10, y + 12], "score": 0.95} for x, y in points[:24]]


class SkillFormattingTests(unittest.TestCase):
    def test_tool_result_tag_and_authoritative_prefix(self):
        from lumine2_client.env.ui_skills import SkillResult
        ok = SkillResult(True, "map.teleport", "已传送到 璃月地中之盐",
                         data={"breadcrumb": "璃月地中之盐", "attempts": 3})
        xml = format_tool_result(ok)
        self.assertTrue(xml.startswith('<tool_result name="map.teleport" ok="true">'))
        self.assertIn("璃月地中之盐", xml)
        self.assertTrue(xml.endswith("</tool_result>"))
        message = format_tool_message(ok)
        self.assertIn("以此为准", message)
        self.assertIn("<tool_result", message)
        failed = SkillResult(False, "ui.return_main", "失败", error="return_main_failed",
                             next_hints=["人工查看"])
        self.assertIn('ok="false"', format_tool_result(failed))

    def test_breadcrumb_matching_handles_region_and_aliases(self):
        self.assertEqual(breadcrumb_matches("地中之盐", None, "璃月地中之盐")[0], True)
        self.assertEqual(breadcrumb_matches("翠玦坡", None, "璃月器块坡")[0], True)
        self.assertFalse(breadcrumb_matches("地中之盐", None, "璃月明蕴镇")[0])
        ok, score = breadcrumb_matches("传送锚点", "璃月", "璃月明蕴镇")
        self.assertTrue(ok)
        self.assertGreater(score, 0.99)


class UiObserveSkillTests(unittest.TestCase):
    def test_observe_reports_big_map_markers(self):
        game, remote, runtime = make_runtime(self, "big_map", markers=markers_around_center())
        result = runtime.run(SkillCall("ui.observe", {}, "cli"))
        self.assertTrue(result.ok)
        self.assertIn("大地图", result.summary)
        self.assertIn("24", result.summary)
        self.assertEqual(result.data["category"], "big_map")
        self.assertEqual(result.data["markers_count"], 24)

    def test_observe_reports_bag_page_and_main(self):
        game, remote, runtime = make_runtime(self, "bag")
        result = runtime.run(SkillCall("ui.observe", {}, "cli"))
        self.assertTrue(result.ok)
        self.assertIn("背包（材料）", result.summary)
        game.state = "main"
        result = runtime.run(SkillCall("ui.observe", {}, "cli"))
        self.assertTrue(result.ok)
        self.assertIn("主界面", result.summary)


class UiReturnMainSkillTests(unittest.TestCase):
    def test_bag_closes_with_template_click(self):
        game, remote, runtime = make_runtime(self, "bag")
        game.templates = {"bag": [hit("page_close_white", (600, 20))]}
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(result.ok)
        self.assertIn("已回到主界面", result.summary)
        self.assertEqual(game.state, "main")
        self.assertIn((600, 20), game.clicks)
        self.assertNotIn(("esc", True), game.keys)

    def test_big_map_falls_back_to_escape(self):
        game, remote, runtime = make_runtime(self, "big_map")
        game.state = "big_map"
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(result.ok)
        self.assertEqual(game.state, "main")
        self.assertIn(("esc", True), game.keys)
        self.assertEqual(game.clicks, [])

    def test_prompt_dialog_clicks_cancel_not_escape(self):
        game, remote, runtime = make_runtime(self, "prompt")
        game.templates = {"prompt": [hit("btn_black_cancel", (500, 300))]}
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(result.ok)
        self.assertEqual(game.state, "main")
        self.assertIn((500, 300), game.clicks)

    def test_talk_advances_with_space(self):
        game, remote, runtime = make_runtime(self, "talk")
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(result.ok)
        self.assertEqual(game.state, "main")
        self.assertIn(("space", True), game.keys)

    def test_unknown_ui_fails_without_blind_input(self):
        # M2 safety rule: an unclassified screen (could be loading or a
        # purchase dialog) must not receive blind ESC presses or clicks.
        game, remote, runtime = make_runtime(self, "unknown")
        game.ignore_esc = True
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "ui_state_unknown")
        self.assertEqual(len(result.data["steps"]), 1)
        self.assertEqual(result.data["steps"][0]["action"], "stop")
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])

    def test_known_stubborn_ui_fails_after_six_attempts(self):
        clock = Clock()
        game = FakeGame("menu", clock=clock)
        game.ignore_esc = True
        remote = FakeRemote(game)
        remote._state_payload_orig = remote._state_payload

        def stubborn(want):
            payload = remote._state_payload_orig(want)
            payload["ui"] = {"category": "menu", "flags": {}}
            return payload

        remote._state_payload = stubborn
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic)
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "return_main_failed")
        self.assertEqual(len(result.data["steps"]), 6)
        self.assertEqual(sum(1 for key, down in game.keys if key == "esc" and down), 6)

    def test_loading_unknown_is_reported_and_not_pressed(self):
        clock = Clock()
        game = FakeGame("unknown", clock=clock)
        remote = FakeRemote(game)
        orig = remote._state_payload

        def loading(want):
            payload = orig(want)
            payload["loading"] = True
            payload["ui"]["loading"] = True
            return payload

        remote._state_payload = loading
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic)
        observe = runtime.run(SkillCall("ui.observe", {}, "cli"))
        self.assertTrue(observe.ok)
        self.assertTrue(observe.data["loading"])
        self.assertIn("加载中", observe.summary)
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "ui_state_unknown")
        self.assertTrue(result.data["loading"])
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])

    def test_dry_run_records_without_input(self):
        game, remote, runtime = make_runtime(self, "bag")
        runtime.dry_run = True
        result = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(result.ok)
        self.assertTrue(result.data["dry_run"])
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.keys, [])
        self.assertEqual(game.state, "bag")


class MapTeleportSkillTests(unittest.TestCase):
    def _setup(self, state="main"):
        clock = Clock()
        game = FakeGame(state, clock=clock)
        markers = markers_around_center()
        points = sorted([tuple(m["point"]) for m in markers],
                        key=lambda p: ((p[0] - 320) ** 2 + (p[1] - 180) ** 2, p[1], p[0]))
        panels = {
            points[0]: panel("传送锚点", "璃月明蕴镇"),
            points[1]: panel("传送锚点", "璃月归离原"),
            points[2]: panel("传送锚点", "璃月地中之盐"),
        }
        remote = FakeRemote(game, markers=markers, panels=panels)
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic)
        return game, remote, runtime, points

    def test_teleports_after_skipping_mismatched_panels(self):
        game, remote, runtime, points = self._setup("main")
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertIn("已传送到 璃月地中之盐", result.summary)
        self.assertEqual(game.state, "main")
        self.assertEqual(result.data["attempts"], 3)
        self.assertEqual(result.data["breadcrumb"], "璃月地中之盐")
        # First candidate is the map pin sorted nearest to screen centre.
        self.assertEqual(game.clicks[0], points[0])
        self.assertEqual(game.clicks[1], (600, 30))     # close mismatched panel
        self.assertEqual(game.clicks[2], points[1])
        self.assertEqual(game.clicks[3], (600, 30))
        self.assertEqual(game.clicks[4], points[2])
        self.assertEqual(game.clicks[5], (520, 300))    # OCR 传送 button
        self.assertIn(("m", True), game.keys)
        self.assertNotIn("map_close_button", [c[1] for c in remote.calls if c[0] == "click_template"])

    def test_target_not_found_after_max_candidates(self):
        game, remote, runtime, points = self._setup("big_map")
        result = runtime.run(SkillCall("map.teleport",
                                       {"target": "不存在的地方", "max_candidates": 2}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "target_not_found_in_view")
        self.assertEqual(result.data["attempts"], 2)
        self.assertEqual(game.state, "big_map")
        self.assertEqual(len(game.clicks), 4)  # anchor + close, twice
        self.assertFalse(game.panel_open)

    def test_dry_run_does_not_send_input(self):
        game, remote, runtime, points = self._setup("main")
        runtime.dry_run = True
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertTrue(result.ok)
        self.assertTrue(result.data["dry_run"])
        self.assertIn("演练", result.summary)
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.state, "main")

    def test_waits_for_map_pins_to_render_after_opening(self):
        # M5 remote observation: pins can appear a moment after the map frame.
        game, remote, runtime, points = self._setup("main")
        remote.empty_markers = 2
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertIn("已传送到 璃月地中之盐", result.summary)
        self.assertEqual(game.state, "main")

    def test_dry_run_on_open_map_counts_candidates(self):
        game, remote, runtime, points = self._setup("big_map")
        runtime.dry_run = True
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertTrue(result.ok)
        self.assertEqual(result.data["markers_count"], 24)
        self.assertEqual(game.clicks, [])
        marker_calls = [call for call in remote.calls if call[0] == "markers"]
        self.assertTrue(marker_calls)
        # Plain map: map_close_button visible -> panel is NOT open.
        self.assertFalse(marker_calls[-1][2])

    def test_confirm_falls_back_to_go_teleport_template(self):
        game, remote, runtime, points = self._setup("big_map")
        target_point = points[0]
        bad = panel("传送锚点", "璃月地中之盐")
        bad["confirm"] = None
        remote.panels[target_point] = bad
        remote.templates["go_teleport"] = {"point": [520, 300], "bbox": [490, 285, 550, 315]}
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["attempts"], 1)
        self.assertIn(("click_template", "go_teleport"), remote.calls)
        self.assertIn((520, 300), game.clicks)
        self.assertEqual(game.state, "main")

    def test_focus_lost_stops_before_input(self):
        game, remote, runtime, points = self._setup("main")
        game.focused = False
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "focus_lost")
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])

    def test_remote_failure_is_reported_not_raised(self):
        game, remote, runtime, points = self._setup("big_map")
        remote.fail_observe = True
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "remote_error")
        self.assertEqual(game.clicks, [])

    def test_map_not_open_returns_failure(self):
        game, remote, runtime, points = self._setup("main")
        game.ignore_m = True
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "map_not_open")
        self.assertEqual(sum(1 for key, down in game.keys if key == "m" and down), 2)

    def test_talk_state_is_refused(self):
        game, remote, runtime, points = self._setup("talk")
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "in_talk")
        self.assertEqual(game.keys, [])

    def test_unknown_skill_returns_hints(self):
        game, remote, runtime, points = self._setup("main")
        result = runtime.run(SkillCall("bag.explode", {}, "ui_call"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "unknown_skill")
        self.assertIn("map.teleport", result.next_hints)
        self.assertIn("bag.scan", result.next_hints)


if __name__ == "__main__":
    unittest.main()
