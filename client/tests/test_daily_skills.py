# -*- coding: utf-8 -*-
"""Offline tests for the deterministic daily-commission helpers (stage 3 M4+M5).

Simulated world: the player's position advances while W is held along the
camera heading, mouse dx rotates the camera by a fixed signed gain, F starts a
dialogue and Space advances it.  This exercises the real ``UiSkillRuntime``
dispatch, budgets, key-hold cleanup and the Walker feedback loop end to end.
"""
import math
import unittest
from unittest import mock

import numpy as np

from lumine2_client.env import daily_skills
from lumine2_client.env.ui_intent import route_instruction
from lumine2_client.env.ui_skills import SkillCall, SkillResult, UiSkillRuntime
from tests.test_ui_skills import Clock, FakeGame, FakeRemote


class SimClock(Clock):
    def __init__(self, world=None):
        super().__init__()
        self.world = world

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.world is not None:
            self.world.advance(max(0.0, float(seconds)))


class WorldGame(FakeGame):
    """Fake main-UI / map / talk game with a simple kinematic world."""

    def __init__(self, clock, *, player=(0.0, 0.0), heading=0.0, speed=4.0,
                 blocked=False, k_deg_per_px=-0.1, talk_spaces=3, talk_enabled=True):
        super().__init__("main", clock=clock, frame_size=(1280, 720))
        self.player = list(player)
        self.heading = float(heading)  # camera forward in degrees (world coords)
        self.speed = float(speed)
        self.blocked = bool(blocked)
        self.k_deg_per_px = float(k_deg_per_px)
        self.talk_spaces = int(talk_spaces)
        self.talk_enabled = bool(talk_enabled)
        self.talk_count = 0
        self.held = set()
        self.turns = []
        self.max_log = []

    # -- physics -----------------------------------------------------------
    def advance(self, dt):
        if "w" in self.held and not self.blocked and dt > 0:
            rad = math.radians(self.heading)
            self.player[0] += self.speed * dt * math.cos(rad)
            self.player[1] += self.speed * dt * math.sin(rad)

    def ui_turn(self, dx, dy=0):
        self.turns.append(int(dx))
        self.heading += self.k_deg_per_px * float(dx)
        self.touch()
        return True

    # -- input -------------------------------------------------------------
    def _set_key(self, key, pressed):
        self.keys.append((key, pressed))
        if pressed:
            self.held.add(key)
            if key == "m" and self.state == "main":
                self.state = "big_map"
                self.touch()
            elif key == "esc" and self.state in ("big_map", "bag", "menu"):
                self.state = "main"
                self.touch()
            elif key == "f" and self.state == "main" and self.talk_enabled:
                self.state = "talk"
                self.talk_count = 0
                self.touch()
            elif key == "space" and self.state == "talk":
                self.talk_count += 1
                if self.talk_count >= self.talk_spaces:
                    self.state = "main"
                    self.touch()
            elif key == "b" and self.state == "main":
                self.state = "bag"
                self.touch()
        else:
            self.held.discard(key)
        return True


class DailyRemote(FakeRemote):
    CAPS = ["ui.locate", "ui.observe", "map.markers", "ui.click_template",
            "map.position", "map.points", "map.plan_route"]

    def __init__(self, game, *, points=None, view=None):
        super().__init__(game)
        self.points = list(points or [])
        self.view = view or {"center_world": [0.0, 0.0], "scale": 0.36}
        self.position_calls = 0
        self.plan_calls = []

    def health(self):
        return {"ok": True, "capabilities": list(self.CAPS)}

    def map_position(self, frame, *, previous=None, timeout=None):
        self.position_calls += 1
        return {"position": {"x": self.game.player[0], "y": self.game.player[1],
                             "inliers": 35, "confidence": 0.9}}

    def map_points(self, *, query=None, kind=None, region=None, country=None,
                   near=None, radius=None, limit=None, timeout=None):
        items = list(self.points)
        if near is not None:
            nx, ny = float(near[0]), float(near[1])
            for item in items:
                item["distance"] = round(math.hypot(item["x"] - nx, item["y"] - ny), 1)
            items.sort(key=lambda item: item["distance"])
        return {"points": items[:limit or 8]}

    def map_plan_route(self, frame, target, *, max_drag=None, hint=None, timeout=None):
        self.plan_calls.append(dict(target))
        return {"ok": True, "located": True, "located_via": "sift", "view": dict(self.view),
                "screen": [320.0, 180.0], "in_view": True, "centered": True,
                "screen_offset": [0.0, 0.0]}


def make_world(*, player=(0.0, 0.0), heading=0.0, blocked=False, reward_position=None,
               points=None, view=None, talk_spaces=3, talk_enabled=True):
    clock = SimClock()
    game = WorldGame(clock, player=player, heading=heading, blocked=blocked,
                     talk_spaces=talk_spaces, talk_enabled=talk_enabled)
    clock.world = game
    remote = DailyRemote(game, points=points, view=view)
    runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                             sleep=clock.sleep, clock=clock.monotonic)
    return clock, game, remote, runtime


class QuestMarkerTests(unittest.TestCase):
    def test_detect_purple_marker_on_synthetic_frame(self):
        frame = np.full((360, 640, 3), (60, 110, 70), dtype=np.uint8)  # BGR green-ish map
        frame[150:172, 300:322] = (255, 90, 170)  # BGR violet blob
        markers = daily_skills.detect_quest_markers(frame)
        self.assertEqual(len(markers), 1)
        self.assertAlmostEqual(markers[0]["screen"][0], 310.5, delta=2)
        self.assertAlmostEqual(markers[0]["screen"][1], 160.5, delta=2)

    def test_no_marker_on_plain_frame(self):
        frame = np.full((360, 640, 3), (60, 110, 70), dtype=np.uint8)
        self.assertEqual(daily_skills.detect_quest_markers(frame), [])

    def test_screen_to_world_matches_live_frame(self):
        # values measured on run_2 step 41 (1280x720): marker (515.6,506) -> (8028,-1792)
        view = {"center_world": [7846.9, -1580.37], "scale": 0.36314}
        x, y = daily_skills.screen_to_world(515.6, 506.0, view, (1280, 720))
        self.assertAlmostEqual(x, 8027.6, delta=1.0)
        self.assertAlmostEqual(y, -1792.4, delta=1.0)

    def test_quest_marker_skill_returns_world_and_anchor(self):
        points = [{"id": 1304, "name": "传送锚点", "type": "TeleportWaypoint",
                   "areas": ["坚岩隘谷"], "x": 8113, "y": -1802}]
        _, game, remote, runtime = make_world(points=points,
                                              view={"center_world": [7846.9, -1580.37],
                                                    "scale": 0.36314})
        with mock.patch.object(daily_skills, "detect_quest_markers",
                               return_value=[{"screen": [515.6, 506.0], "area": 250,
                                              "bbox": [505, 496, 527, 518]}]):
            result = runtime.run(SkillCall("quest.marker", {}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["target"]["x"], 8027.6)
        self.assertEqual(result.data["target"]["y"], -1792.44)
        self.assertEqual(result.data["anchors"][0]["id"], 1304)
        self.assertEqual(game.state, "big_map")  # map left open for follow-up travel


class NavWalkTests(unittest.TestCase):
    def test_walk_reaches_target_with_minimap_feedback(self):
        clock, game, remote, runtime = make_world(player=(0.0, 0.0), heading=35.0)
        result = runtime.run(SkillCall("nav.walk", {"x": 30.0, "y": 18.0, "tolerance": 3.0}, "intent"))
        self.assertTrue(result.ok, result.summary)
        dist = math.hypot(30.0 - game.player[0], 18.0 - game.player[1])
        self.assertLessEqual(dist, 4.0)
        self.assertGreater(remote.position_calls, 5)
        self.assertNotIn("w", game.held)  # key released on exit
        self.assertEqual(game.held, set())

    def test_walk_corrects_wrong_initial_heading(self):
        # facing 180 degrees away from the target; calibration + steering must turn around
        _, game, _, runtime = make_world(player=(0.0, 0.0), heading=180.0)
        result = runtime.run(SkillCall("nav.walk", {"x": 25.0, "y": 0.0, "tolerance": 3.0}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertLess(math.hypot(25.0 - game.player[0], game.player[1]), 4.0)

    def test_walk_blocked_reports_walk_blocked_and_releases_keys(self):
        _, game, _, runtime = make_world(blocked=True)
        result = runtime.run(SkillCall("nav.walk", {"x": 20.0, "y": 0.0, "timeout": 30.0}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "walk_blocked")
        self.assertTrue(any(key == "space" and down for key, down in game.keys))
        self.assertEqual(game.held, set())

    def test_walk_requires_coordinates(self):
        _, _, _, runtime = make_world()
        result = runtime.run(SkillCall("nav.walk", {}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "missing_target")


class DialogTests(unittest.TestCase):
    def test_dialog_advances_and_returns_when_talk_ends(self):
        _, game, _, runtime = make_world(talk_spaces=3)
        result = runtime.run(SkillCall("dialog.auto", {"max_seconds": 30.0}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertTrue(result.data["talked"])
        f_presses = [key for key, down in game.keys if key == "f" and down]
        spaces = [key for key, down in game.keys if key == "space" and down]
        self.assertEqual(len(f_presses), 1)
        self.assertEqual(len(spaces), 3)
        self.assertEqual(game.state, "main")

    def test_dialog_reports_when_interaction_never_starts(self):
        _, game, _, runtime = make_world(talk_enabled=False)
        result = runtime.run(SkillCall("dialog.auto", {"max_seconds": 5.0, "max_interactions": 2}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "talk_not_started")


class DailyAssistTests(unittest.TestCase):
    def _run(self, *, with_anchor=True):
        points = ([{"id": 1304, "name": "传送锚点", "type": "TeleportWaypoint",
                    "areas": ["坚岩隘谷"], "x": 8113, "y": -1802}] if with_anchor else [])
        _, game, remote, runtime = make_world(points=points, player=(8000.0, -1790.0),
                                              heading=0.0, talk_spaces=2,
                                              view={"center_world": [7846.9, -1580.37],
                                                    "scale": 0.36314})
        calls = []

        def fake_travel(runtime_, tool, args):
            calls.append((tool, dict(args)))
            # simulate teleport landing 4 m from the quest point and closing the map
            game.player = [8024.0, -1792.0]
            game.state = "main"
            game.touch()
            return SkillResult(True, tool, "已传送到锚点", data={"steps": []})

        with mock.patch.object(daily_skills, "detect_quest_markers",
                               return_value=[{"screen": [515.6, 506.0], "area": 250,
                                              "bbox": [505, 496, 527, 518]}]), \
                mock.patch("lumine2_client.env.map_skills.run_map_skill", side_effect=fake_travel):
            result = runtime.run(SkillCall("daily.assist", {"commission": "龙与山", "track": False}, "intent"))
        return result, game, remote, calls

    def test_assist_teleports_walks_and_talks(self):
        result, game, remote, calls = self._run()
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(calls[0][0], "map.travel")
        self.assertEqual(calls[0][1]["x"], 8113)
        self.assertEqual(calls[0][1]["y"], -1802)
        self.assertLess(math.hypot(8027.6 - game.player[0], -1792.4 - game.player[1]), 6.0)
        self.assertTrue(any(key == "f" and down for key, down in game.keys))
        self.assertTrue(result.data["talk"]["ok"])
        actions = [step.get("action") for step in result.data["steps"] if isinstance(step, dict)]
        self.assertIn("quest.marker", actions)
        self.assertIn("map.travel", actions)
        self.assertIn("nav.walk", actions)
        self.assertIn("dialog.auto", actions)

    def test_assist_requires_anchor(self):
        result, _, _, calls = self._run(with_anchor=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_anchor_near_quest")
        self.assertEqual(calls, [])

    def test_assist_ui_call_requires_confirmation(self):
        _, game, _, runtime = make_world()
        result = runtime.run(SkillCall("daily.assist", {}, "ui_call"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "confirmation_required")
        self.assertEqual(game.keys, [])


class _JournalRuntime:
    """Minimal runtime double for the quest-journal tracking helper."""

    FRAME_SIZE = (1280, 720)

    def __init__(self, page_texts, *, auto_close=True):
        self.texts = list(page_texts)
        self.auto_close = auto_close
        self.state = "main"
        self.pressed = []
        self.clicks = []
        self._frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self._t = 0.0

    def _now(self):
        return self._t

    def press(self, key, hold_ms=45):
        self.pressed.append(key)
        if key == "j" and self.state == "main":
            self.state = "journal"
        elif key == "esc" and self.state != "main":
            self.state = "main"
        return {"key": key}

    def wait(self, seconds):
        self._t += max(0.0, float(seconds))

    def wait_stable(self, **kwargs):
        return self._frame

    def capture(self):
        return self._frame

    def observe(self, frame, *, want=("state",), include_map=False):
        return {"ui": {"category": "main" if self.state == "main" else "menu"},
                "texts": list(self.texts), "frame_size": list(self.FRAME_SIZE)}

    def _observe_state(self, frame):
        return self.observe(frame)

    @staticmethod
    def _category(obs):
        return obs["ui"]["category"]

    @staticmethod
    def _flags(obs):
        return dict((obs or {}).get("ui", {}).get("flags") or {})

    def _frame_size(self, frame, obs=None):
        return self.FRAME_SIZE

    def click_point(self, point, frame_size=None, *, bbox=None, reference=None):
        self.clicks.append([int(round(point[0])), int(round(point[1]))])
        if 1074 <= point[0] <= 1156 and 666 <= point[1] <= 693 and self.auto_close:
            self.state = "main"
        return {"frame_point": list(point)}


class TrackCommissionTests(unittest.TestCase):
    TEXTS = [
        {"text": "委托任务", "bbox": [105, 217, 195, 238]},
        {"text": "龙与山", "bbox": [582, 80, 655, 109]},
        {"text": "龙与山", "bbox": [114, 249, 167, 271]},
        {"text": "追踪目标", "bbox": [1074, 666, 1156, 693]},
    ]

    def test_track_selects_left_row_and_clicks_track_button(self):
        rt = _JournalRuntime(self.TEXTS)
        steps = []
        ok, note = daily_skills._track_commission(rt, "龙与山", steps)
        self.assertTrue(ok, note)
        self.assertIn("j", rt.pressed)
        # left list row centre (140.5, 260) and the 追踪目标 button centre (1115, 679.5)
        self.assertEqual(rt.clicks[0], [140, 260])
        self.assertEqual(rt.clicks[1], [1115, 680])
        self.assertEqual(rt.state, "main")

    def test_track_accepts_already_tracked_button(self):
        texts = [
            {"text": "委托任务", "bbox": [105, 217, 195, 238]},
            {"text": "龙与山", "bbox": [114, 249, 167, 271]},
            {"text": "取消追踪", "bbox": [1074, 666, 1170, 693]},
        ]
        rt = _JournalRuntime(texts)
        steps = []
        ok, note = daily_skills._track_commission(rt, "龙与山", steps)
        self.assertTrue(ok, note)
        self.assertEqual(len(rt.clicks), 1)          # row only, never clicks 取消追踪
        self.assertEqual(rt.state, "main")
        self.assertIn("track_already", [s.get("action") for s in steps])
        self.assertEqual([s for s in steps if s.get("action") == "track_click"], [])

    def test_track_reports_missing_commission(self):
        texts = [{"text": "临危受命", "bbox": [114, 283, 200, 305]},
                 {"text": "追踪目标", "bbox": [1074, 666, 1156, 693]}]
        rt = _JournalRuntime(texts)
        ok, note = daily_skills._track_commission(rt, "龙与山", [])
        self.assertFalse(ok)
        self.assertIn("没有找到委托", note)
        self.assertEqual(rt.state, "main")  # closed the journal with ESC


class _UnknownRuntime:
    """Stub runtime for the unknown-screen recovery ladder.

    ``state`` is one of ``climb`` (HUD hidden: only the UID is readable),
    ``menu`` (Paimon menu: UI words) or ``main``.
    """

    def __init__(self, state="climb", *, climb_fixed_by="x", menu_fixed_by="esc",
                 stuck_state=None):
        self.state = state
        self.climb_fixed_by = climb_fixed_by
        self.menu_fixed_by = menu_fixed_by
        self.stuck_state = stuck_state
        self.pressed = []
        self.clicks = []
        self._frame = np.zeros((720, 1280, 3), dtype=np.uint8)

    def logger(self, message):
        pass

    def press(self, key, hold_ms=45):
        self.pressed.append(key)
        if self.state == "climb" and key == self.climb_fixed_by:
            self.state = self.stuck_state or "main"
        elif self.state == "menu" and key == self.menu_fixed_by:
            self.state = self.stuck_state or "main"

    def wait(self, seconds):
        pass

    def wait_stable(self, **kwargs):
        return self._frame

    def capture(self):
        return self._frame

    def observe(self, frame, *, want=("state",), include_map=False):
        if self.state == "main":
            return {"ui": {"category": "main", "flags": {"in_main_ui": True}},
                    "texts": [], "frame_size": [1280, 720]}
        if self.state == "climb":
            return {"ui": {"category": "unknown", "flags": {}},
                    "texts": [{"text": "S", "bbox": [40, 90, 70, 120]},
                              {"text": "UID: 309112085", "bbox": [1180, 690, 1275, 712]}],
                    "frame_size": [1280, 720]}
        if self.state == "menu":
            return {"ui": {"category": "unknown", "flags": {}},
                    "texts": [{"text": "角色", "bbox": [10, 200, 60, 230]},
                              {"text": "背包", "bbox": [10, 300, 60, 330]},
                              {"text": "任务", "bbox": [10, 400, 60, 430]}],
                    "frame_size": [1280, 720]}
        return {"ui": {"category": "unknown", "flags": {}}, "texts": [],
                "frame_size": [1280, 720]}

    def _observe_state(self, frame):
        return self.observe(frame)

    @staticmethod
    def _category(obs):
        return obs["ui"]["category"]

    @staticmethod
    def _flags(obs):
        return dict(obs["ui"].get("flags") or {})


class UnknownRecoveryTests(unittest.TestCase):
    def _run(self, rt, **kwargs):
        frame = rt.capture()
        obs = rt._observe_state(frame)
        steps = []
        frame, obs, category = daily_skills._recover_unknown(rt, frame, obs, steps, **kwargs)
        return steps, category, obs

    def test_climbing_hidden_hud_drops_with_x(self):
        rt = _UnknownRuntime("climb")
        steps, category, _ = self._run(rt)
        self.assertEqual(category, "main")
        self.assertEqual(rt.pressed, ["x"])          # X = let go of the wall
        self.assertEqual(steps[0]["reason"], "unknown_hidden")
        self.assertEqual(rt.clicks, [])

    def test_paimon_menu_closes_with_esc(self):
        rt = _UnknownRuntime("menu")
        steps, category, _ = self._run(rt)
        self.assertEqual(category, "main")
        self.assertEqual(rt.pressed, ["esc"])
        self.assertEqual(steps[0]["reason"], "unknown_menu")

    def test_stuck_screen_is_bounded(self):
        rt = _UnknownRuntime("climb", climb_fixed_by="none")
        steps, category, _ = self._run(rt, max_steps=3)
        self.assertEqual(category, "unknown")
        self.assertEqual(len(steps), 3)
        self.assertEqual(rt.clicks, [])


class RoutingTests(unittest.TestCase):
    def test_daily_commission_instruction_routes_to_assist(self):
        call = route_instruction("完成每日委托龙与山")
        self.assertIsNotNone(call)
        self.assertEqual(call.name, "daily.assist")
        self.assertEqual(call.args.get("commission"), "龙与山")
        self.assertEqual(call.source, "intent")

    def test_teleport_instruction_still_routes_to_teleport(self):
        call = route_instruction("传送到凝露镇的七天神像")
        self.assertEqual(call.name, "map.teleport")


if __name__ == "__main__":
    unittest.main()
