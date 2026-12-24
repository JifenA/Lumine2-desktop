"""Step timing propagation from the server setting to client scheduling and prompts."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lumine2_client import cli
from lumine2_client.model import action_protocol
from lumine2_client.model import client


class StepTimingTests(unittest.TestCase):
    def test_step_timing_scales_observation_and_action_rates(self):
        self.assertEqual(action_protocol.step_timing(200), (5.0, 30.0, 200 / 6))
        self.assertEqual(action_protocol.step_timing(300), (1000 / 300, 20.0, 50.0))
        for invalid in (99, 1001, 0, -200, True, 200.0, "200"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                action_protocol.step_timing(invalid)

    def test_prompt_timing_is_unchanged_at_default_and_rewritten_otherwise(self):
        for name in ("genshin_impact_cn", "genshin_impact_en", "other"):
            text = cli.load_prompt(name, "instant")
            self.assertEqual(cli.apply_step_timing(text, 200), text)
        zh = cli.load_prompt("genshin_impact_cn", "instant")
        custom = cli.apply_step_timing(zh, 300)
        self.assertIn("300ms", custom)
        self.assertIn("50ms", custom)
        self.assertNotIn("200ms", custom)
        self.assertNotIn("33ms", custom)
        en = cli.apply_step_timing(cli.load_prompt("genshin_impact_en", "reasoning"), 300)
        self.assertIn("300 ms", en)
        self.assertIn("50ms", en)
        self.assertNotIn("200 ms", en)
        self.assertNotIn("200ms", en)
        self.assertNotIn("33ms", en)

    def test_client_step_ms_env_overrides_server_value(self):
        self.assertEqual(cli.resolve_step_ms({"step_ms": 300}, {}), 300)
        self.assertEqual(cli.resolve_step_ms({}, {}), 200)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.resolve_step_ms({"step_ms": 200}, {"LUMINE_STEP_MS": "500"}), 500)
        self.assertIn("500", out.getvalue())
        self.assertIn("200", out.getvalue())
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.resolve_step_ms({"step_ms": 500}, {"LUMINE_STEP_MS": " 500 "}), 500)
        self.assertEqual(out.getvalue(), "")
        for invalid in ("50", "1001", "abc", "250.5", "0"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(RuntimeError, "LUMINE_STEP_MS"):
                cli.resolve_step_ms({"step_ms": 200}, {"LUMINE_STEP_MS": invalid})
        self.assertEqual(action_protocol.step_timing(500), (2.0, 12.0, 500 / 6))
        prompt = cli.apply_step_timing(cli.load_prompt("genshin_impact_cn", "instant"), 500)
        self.assertIn("500ms", prompt)
        self.assertIn("83.3ms", prompt)
        self.assertNotIn("200ms", prompt)
        self.assertNotIn("33ms", prompt)

    def test_health_step_ms_is_optional_and_validated(self):
        def config_for(health):
            mc = client.ModelClient("http://127.0.0.1:8000/v1/chat/completions", "Lumine2")
            response = type("Resp", (), {
                "raise_for_status": lambda self: None,
                "json": lambda self: health,
            })()
            with tempfile.TemporaryDirectory() as directory:
                log_path = Path(directory) / "run.jsonl"
                with patch.object(mc, "_request", return_value=response), \
                        redirect_stdout(io.StringIO()):
                    return mc.check_server_config(log_path=log_path)

        base = {"reasoning": False, "force_thinking_steps": -1,
                "action_window_frames": 135, "max_len": 131072}
        self.assertNotIn("step_ms", config_for(base))
        self.assertEqual(config_for({**base, "step_ms": 300})["step_ms"], 300)
        for invalid in (99, 1001, "300", 300.0):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(RuntimeError, "step_ms"):
                config_for({**base, "step_ms": invalid})


if __name__ == "__main__":
    unittest.main()
