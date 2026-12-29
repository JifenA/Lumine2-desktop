# -*- coding: utf-8 -*-
"""Unit tests for frame-stability helpers and the /ui/observe loading flag."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from sash import ui_assets as ua
from sash import ui_stability as st
from sash import ui_state as us


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, float(seconds))


def _frame(value=80, shape=(90, 160, 3)):
    return np.full(shape, value, dtype=np.uint8)


class FrameDiffTests(unittest.TestCase):
    def test_identical_frames_have_zero_diff(self):
        diff = st.frame_diff(_frame(80), _frame(80))
        self.assertIsNotNone(diff)
        self.assertEqual(diff["mean_abs"], 0.0)
        self.assertEqual(diff["changed_fraction"], 0.0)
        self.assertEqual(diff["max_abs"], 0)

    def test_changed_region_is_measured(self):
        before = _frame(40)
        after = _frame(40)
        after[10:30, 20:60] = 240
        diff = st.frame_diff(before, after)
        self.assertGreater(diff["changed_fraction"], 0.05)
        self.assertGreater(diff["mean_abs"], 10.0)
        self.assertEqual(diff["max_abs"], 200)

    def test_roi_limits_comparison(self):
        before = _frame(40)
        after = _frame(40)
        after[:5, :5] = 250  # outside the ROI below
        diff = st.frame_diff(before, after, roi=(40, 40, 120, 80))
        self.assertEqual(diff["changed_fraction"], 0.0)
        self.assertEqual(diff["roi"], [40, 40, 120, 80])
        self.assertIsNone(st.frame_diff(before, after[:, :80]))

    def test_roi_outside_frame_returns_none(self):
        self.assertIsNone(st.frame_diff(_frame(), _frame(), roi=(500, 500, 600, 600)))


class LoadingFrameTests(unittest.TestCase):
    def test_dark_bright_and_flat_frames_are_loading(self):
        self.assertTrue(st.is_loading_frame(_frame(0)))
        self.assertTrue(st.is_loading_frame(_frame(255)))
        self.assertTrue(st.is_loading_frame(_frame(128)))

    def test_detailed_frame_is_not_loading(self):
        rng = np.random.RandomState(7)
        noise = rng.randint(0, 255, size=(180, 320, 3), dtype=np.uint8)
        noise[:90] = 30  # structured dark+light content
        self.assertFalse(st.is_loading_frame(noise))
        self.assertFalse(st.is_loading_frame(None))


class WaitStableTests(unittest.TestCase):
    def test_returns_when_two_frames_match(self):
        clock = FakeClock()
        changing = _frame(20)
        still = _frame(150)
        frames = [changing, _frame(80), still, still, still]
        calls = {"n": 0}

        def provider():
            index = min(calls["n"], len(frames) - 1)
            calls["n"] += 1
            return frames[index]

        result = st.wait_stable(provider, timeout=1.0, interval=0.1,
                                sleep=clock.sleep, clock=clock.monotonic)
        self.assertTrue(result["stable"])
        self.assertEqual(result["attempts"], 4)
        self.assertEqual(float(result["frame"][0, 0, 0]), 150.0)
        self.assertLessEqual(result["diff"]["changed_fraction"], st.DEFAULT_DIFF_EPS)

    def test_times_out_when_frames_keep_changing(self):
        clock = FakeClock()
        state = {"value": 0}

        def provider():
            state["value"] = (state["value"] + 40) % 240
            return _frame(state["value"])

        result = st.wait_stable(provider, timeout=0.3, interval=0.1,
                                sleep=clock.sleep, clock=clock.monotonic)
        self.assertFalse(result["stable"])
        self.assertGreaterEqual(result["attempts"], 2)


class VerifyClickTests(unittest.TestCase):
    def test_change_detected(self):
        before = _frame(40)
        after = _frame(40)
        after[20:60, 30:90] = 200
        result = st.verify_click(before, after)
        self.assertTrue(result["ok"])
        self.assertTrue(result["changed"])
        self.assertEqual(result["reason"], "ok")

    def test_no_change_reports_ui_not_responding(self):
        result = st.verify_click(_frame(40), _frame(40))
        self.assertFalse(result["ok"])
        self.assertFalse(result["changed"])
        self.assertEqual(result["reason"], "ui_not_responding")

    def test_expect_no_change(self):
        unchanged = st.verify_click(_frame(40), _frame(40), expect_change=False)
        self.assertTrue(unchanged["ok"])
        before = _frame(40)
        after = _frame(40)
        after[10:50, 10:50] = 250
        changed = st.verify_click(before, after, expect_change=False)
        self.assertFalse(changed["ok"])
        self.assertEqual(changed["reason"], "unexpected_change")

    def test_mismatched_frames(self):
        result = st.verify_click(_frame(40), _frame(40, shape=(45, 80, 3)))
        self.assertFalse(result["ok"])
        self.assertIsNone(result["changed"])
        self.assertEqual(result["reason"], "frame_mismatch")


class ObserveLoadingFlagTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        manifest = {"version": 1, "reference_size": [1920, 1080], "templates": {}, "states": {}}
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.pack = ua.load_assets(root, force=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_blank_frame_gets_loading_flag(self):
        blank = np.zeros((360, 640, 3), dtype=np.uint8)
        res = us.observe(blank, self.pack, want=["state"])
        self.assertEqual(res["ui"]["category"], "unknown")
        self.assertTrue(res["loading"])
        self.assertTrue(res["ui"]["loading"])

    def test_content_frame_is_unknown_but_not_loading(self):
        rng = np.random.RandomState(3)
        content = rng.randint(0, 255, size=(360, 640, 3), dtype=np.uint8)
        content[:180] = 25
        res = us.observe(content, self.pack, want=["state"])
        self.assertEqual(res["ui"]["category"], "unknown")
        self.assertFalse(res["loading"])
        self.assertFalse(res["ui"]["loading"])


if __name__ == "__main__":
    unittest.main()
