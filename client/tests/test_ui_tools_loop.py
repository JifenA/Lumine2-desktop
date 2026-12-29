"""Offline end-to-end test of run_loop UI tool gating and <tool_result> feedback."""

import contextlib
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_ui_skills import Clock, FakeGame, FakeRemote, markers_around_center, panel

ACTION_BLOCK = ("<|action_start|>0 0 0<|action_sep|><|action_sep|><|action_sep|>"
                "<|action_sep|><|action_sep|><|action_sep|><|action_end|>")


class LoopGame(FakeGame):
    """FakeGame with the extra surface run_loop touches."""

    def __init__(self, state="main"):
        super().__init__(state)
        self.max_frame_age_seconds = 2.0
        self.action_duration = 0.0
        self.steps = []

    def _check_stop(self):
        if self.stop_event.is_set():
            raise KeyboardInterrupt

    def step(self, action, *, keep_inputs=None, focus_generation=None):
        self.steps.append(action)

    def _execute_no_op_action(self):
        self._release_keys(set(self.active_keys))
        self.active_keys.clear()


class FakeModelClient:
    supports_action_refresh = True
    mode = "reasoning"
    last_reasoning_context = None
    last_request_timing = None
    frame_input = None

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def complete(self, messages, **options):
        self.requests.append({"messages": messages, "options": options})
        index = len(self.requests) - 1
        thought = self.replies[index] if index < len(self.replies) else "继续。"
        return thought + ACTION_BLOCK


def build_remote(game, panels=None, markers=True):
    pins = markers_around_center() if markers else []
    if markers:
        points = sorted([tuple(item["point"]) for item in pins],
                        key=lambda p: ((p[0] - 320) ** 2 + (p[1] - 180) ** 2, p[1], p[0]))
        panels = panels if panels is not None else {
            points[0]: panel("传送锚点", "璃月明蕴镇"),
            points[1]: panel("传送锚点", "璃月归离原"),
            points[2]: panel("传送锚点", "璃月地中之盐"),
        }
    return FakeRemote(game, markers=pins, panels=panels or {})


def user_parts(request):
    user = request["messages"][-1]
    return user["content"]


class UiToolLoopTests(unittest.TestCase):
    def _run(self, game, remote, model, instruction, max_steps):
        from lumine2_client import run
        args = SimpleNamespace(instruction=instruction, max_steps=max_steps,
                               handoff_release_keys=frozenset(), handoff_hold_keys=frozenset())
        output = io.StringIO()
        env = {"LUMINE_UI_TOOLS": "1", "LUMINE_UI_DRY_RUN": "0",
               "LUMINE_UI_CLICK": "1", "LUMINE_UI_URL": "http://fake:8010"}
        stdout = io.StringIO()
        with patch.dict(os.environ, env), \
                patch("lumine2_client.env.ui_remote.RemoteUiClient", return_value=remote):
            with contextlib.redirect_stdout(stdout):
                run.run_loop(game, model, args, output, system_prompt="SYSTEM")
        rows = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
        return stdout.getvalue(), rows

    def test_instruction_routes_skill_then_model_tool_call_feedback(self):
        game = LoopGame("main")
        remote = build_remote(game)
        model = FakeModelClient([
            '已经到达地中之盐，现在确认一下当前界面。<ui_call name="ui.observe">{}</ui_call>',
            "当前在主界面，准备继续探索。",
        ])
        output, rows = self._run(game, remote, model, "传送到地中之盐的传送锚点", 2)

        # Skill ran before the first inference request and fed <tool_result>.
        self.assertEqual(len(model.requests), 2)
        first = model.requests[0]
        self.assertIn("界面技能工具", first["messages"][0]["content"])
        self.assertIn("<ui_call", first["messages"][0]["content"])
        parts = user_parts(first)
        self.assertEqual([part["type"] for part in parts], ["image_url", "text"])
        self.assertIn('<tool_result name="map.teleport" ok="true">', parts[1]["text"])
        self.assertIn("璃月地中之盐", parts[1]["text"])
        self.assertIn("以此为准", parts[1]["text"])
        self.assertEqual(first["options"], {"observation_index": 0})

        # The model's <ui_call> executed ui.observe and fed a second result.
        second = model.requests[1]
        parts2 = user_parts(second)
        self.assertEqual([part["type"] for part in parts2], ["image_url", "text"])
        self.assertIn('<tool_result name="ui.observe" ok="true">', parts2[1]["text"])
        self.assertIn("主界面", parts2[1]["text"])
        # A skill round must not request action-only refresh on the next call.
        self.assertEqual(second["options"], {"observation_index": 1})

        # The tool-call round's action was discarded, not executed.
        self.assertEqual(rows[0]["action_status"], "discarded")
        self.assertEqual(rows[0]["discard_reason"], "ui_skill_call")
        self.assertEqual(rows[0]["ui_skill_calls"][0]["name"], "ui.observe")
        self.assertEqual(rows[0]["ui_skill"]["name"], "map.teleport")
        self.assertTrue(rows[0]["ui_skill"]["result"]["ok"])
        self.assertEqual(rows[1]["ui_skill"]["name"], "ui.observe")
        self.assertTrue(rows[1]["ui_skill"]["result"]["ok"])
        self.assertEqual(game.state, "main")
        self.assertIn("[ui_tools] enabled", output)

    def test_model_initiated_tool_call_without_startup_route(self):
        game = LoopGame("big_map")
        remote = build_remote(game, markers=False)
        model = FakeModelClient([
            '先看看当前界面。<ui_call name="ui.observe">{}</ui_call>',
            "确认在大地图。",
        ])
        output, rows = self._run(game, remote, model, "随便做点什么", 2)
        self.assertEqual(len(model.requests), 2)
        # First request has no tool feedback (only the screenshot).
        self.assertEqual([part["type"] for part in user_parts(model.requests[0])], ["image_url"])
        # Second carries the ui.observe tool result in a single text part.
        parts = user_parts(model.requests[1])
        self.assertEqual([part["type"] for part in parts], ["image_url", "text"])
        self.assertIn('<tool_result name="ui.observe" ok="true">', parts[1]["text"])
        self.assertIn("大地图", parts[1]["text"])
        self.assertEqual(rows[0]["discard_reason"], "ui_skill_call")
        self.assertEqual(rows[1]["ui_skill"]["name"], "ui.observe")
        self.assertEqual(model.requests[1]["options"], {"observation_index": 1})

    def test_old_sidecar_disables_skills_and_keeps_legacy_mode(self):
        game = LoopGame("main")
        remote = build_remote(game)
        remote.CAPS = ["ui.locate"]
        model = FakeModelClient(["你好。"])
        output, rows = self._run(game, remote, model, "传送到地中之盐的传送锚点", 1)
        self.assertIn("[ui_tools] disabled: sidecar lacks", output)
        self.assertNotIn("界面技能工具", model.requests[0]["messages"][0]["content"])
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.keys, [])

    def test_tool_disabled_by_default(self):
        from lumine2_client import run
        game = LoopGame("main")
        remote = build_remote(game)
        model = FakeModelClient(["普通回复。"])
        args = SimpleNamespace(instruction="传送到地中之盐", max_steps=1,
                               handoff_release_keys=frozenset(), handoff_hold_keys=frozenset())
        output = io.StringIO()
        env = {"LUMINE_UI_TOOLS": "0", "LUMINE_UI_CLICK": "1", "LUMINE_UI_URL": "http://fake:8010"}
        with patch.dict(os.environ, env), \
                patch("lumine2_client.env.ui_remote.RemoteUiClient", return_value=remote):
            run.run_loop(game, model, args, output, system_prompt="SYSTEM")
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.keys, [])
        self.assertNotIn("<ui_call", model.requests[0]["messages"][0]["content"])

    def test_ui_tool_switches_read_env_and_degrade_without_url(self):
        from lumine2_client import cli
        self.assertEqual(cli.ui_tool_switches({"LUMINE_UI_TOOLS": "0"}),
                         {"enabled": False, "dry_run": False, "url": None, "degraded": False})
        enabled = cli.ui_tool_switches({"LUMINE_UI_TOOLS": "1", "LUMINE_UI_URL": "http://h:8010",
                                        "LUMINE_UI_DRY_RUN": "1"})
        self.assertEqual(enabled, {"enabled": True, "dry_run": True,
                                   "url": "http://h:8010", "degraded": False})
        degraded = cli.ui_tool_switches({"LUMINE_UI_TOOLS": "1"})
        self.assertTrue(degraded["enabled"])
        self.assertTrue(degraded["degraded"])
        self.assertIsNone(degraded["url"])


if __name__ == "__main__":
    unittest.main()
