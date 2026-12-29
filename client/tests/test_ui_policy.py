# -*- coding: utf-8 -*-
"""Offline tests for the stage-3 M2 client safety policy and click verification."""
import unittest

import numpy as np

from lumine2_client.env.ui_intent import UI_TOOL_PROMPT_SECTION
from lumine2_client.env.ui_policy import (
    REQUIRE_CONFIRM_ENV, UiPolicy, verify_frames,
)
from lumine2_client.env.ui_skills import SkillCall, SkillError, UiSkillRuntime
from tests.test_ui_skills import Clock, FakeGame, FakeRemote, hit, make_runtime


def _runtime(testcase, state="main", *, policy=None, **kwargs):
    clock = Clock()
    game = FakeGame(state, clock=clock)
    remote = FakeRemote(game, **kwargs)
    runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                             sleep=clock.sleep, clock=clock.monotonic, policy=policy)
    return game, remote, runtime


class ConfirmationPolicyTests(unittest.TestCase):
    def test_ui_call_teleport_requires_confirmation(self):
        for tool in ("map.teleport", "map.travel"):
            with self.subTest(tool=tool):
                game, remote, runtime = _runtime(self, "main")
                result = runtime.run(SkillCall(tool, {"target": "地中之盐"}, "ui_call"))
                self.assertFalse(result.ok)
                self.assertEqual(result.error, "confirmation_required")
                self.assertEqual(game.keys, [])
                self.assertEqual(game.clicks, [])

    def test_explicit_intent_and_confirm_arg_are_allowed(self):
        game, remote, runtime = _runtime(self, "main")
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "intent"))
        self.assertNotEqual(result.error, "confirmation_required")
        self.assertIn(("m", True), game.keys)

        game2, remote2, runtime2 = _runtime(self, "main")
        result2 = runtime2.run(SkillCall("map.teleport",
                                         {"target": "地中之盐", "confirm": True}, "ui_call"))
        self.assertNotEqual(result2.error, "confirmation_required")
        self.assertIn(("m", True), game2.keys)

    def test_operator_cli_source_is_allowed(self):
        game, remote, runtime = _runtime(self, "main")
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "cli"))
        self.assertNotEqual(result.error, "confirmation_required")

    def test_dry_run_preview_needs_no_confirmation(self):
        game, remote, runtime = _runtime(self, "main")
        runtime.dry_run = True
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "ui_call"))
        self.assertTrue(result.ok)
        self.assertTrue(result.data["dry_run"])
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])

    def test_policy_env_switch(self):
        self.assertTrue(UiPolicy.from_env({}).require_confirm)
        self.assertFalse(UiPolicy.from_env({REQUIRE_CONFIRM_ENV: "0"}).require_confirm)
        game, remote, runtime = _runtime(self, "main")
        runtime.policy = UiPolicy(require_confirm=False)
        result = runtime.run(SkillCall("map.teleport", {"target": "地中之盐"}, "ui_call"))
        self.assertNotEqual(result.error, "confirmation_required")
        self.assertIn(("m", True), game.keys)

    def test_prompt_documents_high_impact_rule(self):
        self.assertIn("高影响操作", UI_TOOL_PROMPT_SECTION)
        self.assertIn("confirm", UI_TOOL_PROMPT_SECTION)


class ClickWhitelistTests(unittest.TestCase):
    def test_out_of_frame_click_is_rejected(self):
        game, remote, runtime = _runtime(self, "main")
        with self.assertRaises(SkillError) as ctx:
            runtime.click_point([700, 100], frame_size=(640, 360))
        self.assertEqual(ctx.exception.code, "click_out_of_frame")
        self.assertEqual(game.clicks, [])

    def test_click_outside_target_bbox_is_rejected(self):
        game, remote, runtime = _runtime(self, "main")
        with self.assertRaises(SkillError) as ctx:
            runtime.click_point([100, 100], frame_size=(640, 360), bbox=[200, 200, 220, 220])
        self.assertEqual(ctx.exception.code, "click_not_in_target")
        self.assertEqual(game.clicks, [])
        result = runtime.click_point([210, 210], frame_size=(640, 360), bbox=[200, 200, 220, 220])
        self.assertEqual(result["frame_point"], [210, 210])
        self.assertEqual(game.clicks, [(210, 210)])

    def test_focus_lost_aborts_before_click(self):
        game, remote, runtime = _runtime(self, "main")
        game.focused = False
        with self.assertRaises(SkillError) as ctx:
            runtime.click_point([200, 200], frame_size=(640, 360))
        self.assertEqual(ctx.exception.code, "focus_lost")
        self.assertEqual(game.clicks, [])


class ActionBudgetTests(unittest.TestCase):
    def test_click_budget_stops_skill(self):
        game, remote, runtime = _runtime(self, "main", policy=UiPolicy(max_clicks=2))
        for x in (100, 110):
            runtime.click_point([x, 100], frame_size=(640, 360))
        with self.assertRaises(SkillError) as ctx:
            runtime.click_point([120, 100], frame_size=(640, 360))
        self.assertEqual(ctx.exception.code, "action_budget_exceeded")
        self.assertEqual(len(game.clicks), 2)

    def test_budget_is_reset_per_skill_run(self):
        clock = Clock()
        game = FakeGame("bag", clock=clock)
        remote = FakeRemote(game, templates={"bag": [hit("page_close_white", (600, 20))]})
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic,
                                 policy=UiPolicy(max_clicks=1))
        first = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(first.ok, first.summary)
        game.state = "bag"
        second = runtime.run(SkillCall("ui.return_main", {}, "intent"))
        self.assertTrue(second.ok, second.summary)
        self.assertEqual(len(game.clicks), 2)

    def test_scroll_budget_across_actions(self):
        game, remote, runtime = _runtime(self, "main", policy=UiPolicy(max_scrolls=1))
        runtime.scroll(1)
        with self.assertRaises(SkillError) as ctx:
            runtime.scroll(-1)
        self.assertEqual(ctx.exception.code, "action_budget_exceeded")


class ClickVerificationTests(unittest.TestCase):
    def test_frame_diff_helpers(self):
        a = np.full((90, 160, 3), 50, dtype=np.uint8)
        b = a.copy()
        b[20:40, 20:40] = 255
        unchanged = verify_frames(a, a)
        self.assertFalse(unchanged["ok"])
        self.assertEqual(unchanged["reason"], "ui_not_responding")
        self.assertTrue(verify_frames(a, a, expect_change=False)["ok"])
        changed = verify_frames(a, b)
        self.assertTrue(changed["ok"])
        self.assertTrue(changed["changed"])
        self.assertEqual(changed["reason"], "ok")
        self.assertEqual(verify_frames(a, b, expect_change=False)["reason"], "unexpected_change")
        self.assertEqual(verify_frames(a, a[:40])["reason"], "frame_mismatch")

    def test_click_and_verify_reports_ui_not_responding(self):
        game, remote, runtime = _runtime(self, "main")
        game.on_click = lambda point, g: None  # click has no visible effect
        result = runtime.click_and_verify((200, 200), frame_size=(640, 360),
                                          timeout=0.3, interval=0.1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "ui_not_responding")
        self.assertGreaterEqual(result["attempts"], 1)
        self.assertEqual(len(game.clicks), 1)

    def test_click_and_verify_detects_change(self):
        game, remote, runtime = _runtime(self, "main")
        game.on_click = lambda point, g: g.touch()
        result = runtime.click_and_verify((200, 200), frame_size=(640, 360), timeout=0.3)
        self.assertTrue(result["ok"])
        self.assertTrue(result["changed"])
        self.assertEqual(result["reason"], "ok")

    def test_click_and_verify_dry_run(self):
        game, remote, runtime = _runtime(self, "main")
        runtime.dry_run = True
        result = runtime.click_and_verify((200, 200), frame_size=(640, 360))
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"], "dry_run")
        self.assertEqual(game.clicks, [])


if __name__ == "__main__":
    unittest.main()
