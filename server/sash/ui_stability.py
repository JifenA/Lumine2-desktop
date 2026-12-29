# -*- coding: utf-8 -*-
"""Frame-stability helpers for stage-3 M2 (client-side skills offline support).

Pure numpy/cv2-free functions:
* ``frame_diff`` - ROI mean-abs / changed-pixel-fraction between two frames.
* ``is_loading_frame`` - near-black / blown-out blank frame (loading screen).
* ``wait_stable`` - poll a frame provider until two consecutive frames match.
* ``verify_click`` - expect (or forbid) a visible change after a click.

The client runtime implements the same diff locally (``ui_targeting.frame_change``
/ ``ui_policy.verify_frames``) so it can verify clicks without a network round
trip; these implementations are used by the sidecar, tests and replay evals.
"""
from __future__ import annotations

import time

import numpy as np

DEFAULT_DIFF_EPS = 0.01      # max changed-pixel fraction for "stable"
DEFAULT_MEAN_EPS = 2.0       # max mean absolute grey diff (0-255) for "stable"
DEFAULT_PIXEL_THRESHOLD = 20
LOADING_DARK_MEAN = 12.0     # mean grey at or below -> black loading screen
LOADING_BRIGHT_MEAN = 243.0  # mean grey at or above -> white flash / cutscene
LOADING_MAX_STD = 2.5        # flat frame (solid colour) regardless of brightness


def _as_bgr(frame):
    if frame is None:
        return None
    array = np.asarray(frame)
    if array.ndim == 2:
        return array[:, :, None]
    if array.ndim == 3:
        return array[..., :3]
    return None


def _crop(frame, roi):
    if roi is None:
        return frame
    try:
        x0, y0, x1, y1 = (int(v) for v in roi)
    except (TypeError, ValueError):
        return None
    height, width = frame.shape[:2]
    x0, x1 = max(0, min(width, x0)), max(0, min(width, x1))
    y0, y1 = max(0, min(height, y0)), max(0, min(height, y1))
    if x1 <= x0 or y1 <= y0:
        return None
    return frame[y0:y1, x0:x1]


def frame_diff(before, after, *, roi=None, pixel_threshold: int = DEFAULT_PIXEL_THRESHOLD) -> dict | None:
    """Compare two same-size frames (optionally inside ``roi``=(x0,y0,x1,y1)).

    Returns ``{mean_abs, max_abs, changed_fraction, roi}`` or ``None`` when the
    frames cannot be compared (missing / different shape / empty ROI).
    """
    a, b = _as_bgr(before), _as_bgr(after)
    if a is None or b is None or a.shape != b.shape:
        return None
    a, b = _crop(a, roi), _crop(b, roi)
    if a is None or b is None:
        return None
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    if diff.ndim == 3:
        diff = diff.max(axis=2)
    total = int(diff.size)
    if total == 0:
        return None
    return {
        "mean_abs": round(float(diff.mean()), 3),
        "max_abs": int(diff.max()),
        "changed_fraction": round(float((diff > int(pixel_threshold)).sum()) / total, 4),
        "roi": list(roi) if roi is not None else None,
    }


def is_loading_frame(frame) -> bool:
    """True for blank/dark/bright frames typical of loading screens/cutscenes."""
    bgr = _as_bgr(frame)
    if bgr is None or bgr.size == 0:
        return False
    gray = bgr[..., :3].mean(axis=2) if bgr.shape[2] >= 3 else bgr[..., 0]
    mean = float(gray.mean())
    std = float(gray.std())
    if std <= LOADING_MAX_STD:
        return True
    return mean <= LOADING_DARK_MEAN or mean >= LOADING_BRIGHT_MEAN


def wait_stable(frame_provider, *, roi=None, timeout: float = 2.0, interval: float = 0.12,
                diff_eps: float = DEFAULT_DIFF_EPS, mean_eps: float = DEFAULT_MEAN_EPS,
                sleep=time.sleep, clock=time.monotonic) -> dict:
    """Poll ``frame_provider`` until two consecutive frames are nearly identical.

    Returns ``{stable, frame, diff, attempts, elapsed_ms}``. Never raises on a
    provider error; the last successfully captured frame is returned.
    """
    started = float(clock())
    frame = None
    attempts = 0
    diff = None
    try:
        frame = frame_provider()
    except Exception:  # noqa: BLE001 - best-effort polling
        frame = None
    attempts += 1
    if frame is None:
        return {"stable": False, "frame": None, "diff": None, "attempts": attempts,
                "elapsed_ms": 0.0}
    while (float(clock()) - started) < max(0.0, float(timeout)):
        sleep(max(0.0, float(interval)))
        try:
            current = frame_provider()
        except Exception:  # noqa: BLE001 - best-effort polling
            current = None
        attempts += 1
        if current is None:
            continue
        diff = frame_diff(frame, current, roi=roi)
        if diff is not None and diff["changed_fraction"] <= diff_eps and diff["mean_abs"] <= mean_eps:
            return {"stable": True, "frame": current, "diff": diff, "attempts": attempts,
                    "elapsed_ms": round((float(clock()) - started) * 1000.0, 1)}
        frame = current
    return {"stable": False, "frame": frame, "diff": diff, "attempts": attempts,
            "elapsed_ms": round((float(clock()) - started) * 1000.0, 1)}


def verify_click(before, after, *, roi=None, expect_change: bool = True,
                 diff_eps: float = DEFAULT_DIFF_EPS, mean_eps: float = DEFAULT_MEAN_EPS,
                 pixel_threshold: int = DEFAULT_PIXEL_THRESHOLD) -> dict:
    """Judge whether a click produced the expected visible change."""
    diff = frame_diff(before, after, roi=roi, pixel_threshold=pixel_threshold)
    if diff is None:
        return {"ok": False, "changed": None, "diff": None, "reason": "frame_mismatch"}
    changed = bool(diff["changed_fraction"] > diff_eps or diff["mean_abs"] > mean_eps)
    ok = changed if expect_change else not changed
    reason = "ok" if ok else ("ui_not_responding" if expect_change else "unexpected_change")
    return {"ok": ok, "changed": changed, "diff": diff, "reason": reason}


__all__ = [
    "DEFAULT_DIFF_EPS", "DEFAULT_MEAN_EPS", "frame_diff", "is_loading_frame",
    "wait_stable", "verify_click",
]
