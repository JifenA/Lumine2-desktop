# -*- coding: utf-8 -*-
"""Tests for the offline UI skill replay evaluator (stage-3 M2)."""
import json
import tempfile
import unittest
from pathlib import Path

from lumine2_client.env import ui_eval


class UiEvalDefaultSuiteTests(unittest.TestCase):
    def test_default_suite_passes_with_zero_misoperations(self):
        report = ui_eval.run_suite()
        self.assertTrue(report.ok, ui_eval.format_report(report))
        self.assertGreaterEqual(report.total, 6)
        self.assertEqual(report.failed, 0)
        self.assertEqual(report.success_rate, 1.0)
        self.assertEqual(report.misoperations, 0)
        for result in report.results:
            self.assertTrue(result.passed, result.name)
            self.assertEqual(result.misoperations, 0, result.name)

    def test_case_results_include_actions_and_checks(self):
        report = ui_eval.run_suite()
        by_name = {item.name: item for item in report.results}
        teleport = by_name["teleport_visible_pin"]
        self.assertTrue(teleport.ok)
        clicks = [[a["frame_point"][0], a["frame_point"][1]] for a in teleport.actions
                  if a.get("type") == "click"]
        self.assertEqual(clicks, [[320, 180], [520, 300]])
        self.assertTrue(all(check["ok"] for check in teleport.checks))
        denied = by_name["teleport_requires_confirm_for_ui_call"]
        self.assertEqual(denied.error, "confirmation_required")
        self.assertEqual(denied.actions, [])

    def test_cli_main_and_json_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.json"
            code = ui_eval.main(["--suite", str(ui_eval.DEFAULT_SUITE), "--json", str(out)])
            self.assertEqual(code, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["misoperations"], 0)
            self.assertEqual(data["total"], data["passed"])


class UiEvalFailureDetectionTests(unittest.TestCase):
    def _run_cases(self, cases):
        with tempfile.TemporaryDirectory() as tmp:
            suite = Path(tmp) / "suite.jsonl"
            suite.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cases),
                             encoding="utf-8")
            return ui_eval.run_suite(suite)

    def test_misoperations_and_failed_checks_are_counted(self):
        report = self._run_cases([
            {"name": "forbid_click_hit", "scenario": "return_main_bag",
             "skill": {"name": "ui.return_main", "args": {}, "source": "intent"},
             "expect": {"ok": True, "forbid_clicks": [[600, 20]], "clicks": [[1, 2]]}},
            {"name": "missing_summary", "scenario": "observe_main",
             "skill": {"name": "ui.observe", "args": {}, "source": "cli"},
             "expect": {"ok": True, "summary_contains": ["不存在的文字"]}},
        ])
        self.assertEqual(report.total, 2)
        self.assertEqual(report.failed, 2)
        self.assertEqual(report.success_rate, 0.0)
        self.assertEqual(report.misoperations, 1)
        self.assertFalse(report.ok)
        text = ui_eval.format_report(report)
        self.assertIn("FAIL", text)
        self.assertIn("summary_contains", text)

    def test_unknown_scenario_fails_cleanly(self):
        result = ui_eval.run_case({"name": "x", "scenario": "nope",
                                   "skill": {"name": "ui.observe"}})
        self.assertFalse(result.passed)
        self.assertEqual(result.error, "unknown_scenario")

    def test_max_ms_check_uses_simulated_clock(self):
        report = self._run_cases([
            {"name": "too_slow", "scenario": "return_main_bag",
             "skill": {"name": "ui.return_main", "args": {}, "source": "intent"},
             "expect": {"ok": True, "max_ms": 10}},
        ])
        self.assertEqual(report.failed, 1)
        failed_checks = [c["name"] for c in report.results[0].checks if not c["ok"]]
        self.assertIn("max_ms", failed_checks)

    def test_load_cases_skips_comments_and_blank_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            suite = Path(tmp) / "suite.jsonl"
            suite.write_text('# comment\n\n{"name":"a","scenario":"observe_main",'
                             '"skill":{"name":"ui.observe","args":{},"source":"cli"},'
                             '"expect":{"ok":true}}\n', encoding="utf-8")
            cases = ui_eval.load_cases(suite)
            self.assertEqual([c["name"] for c in cases], ["a"])


if __name__ == "__main__":
    unittest.main()
