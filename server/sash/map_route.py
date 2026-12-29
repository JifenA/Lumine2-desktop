# -*- coding: utf-8 -*-
"""Stateless route planning on the big map for ``map.travel`` (stage 3 M1).

The sidecar has no side effects: given a big-map frame and a world coordinate
it locates the current view (``map_locator.locate_big_map``), projects the
target to screen pixels and answers one of:

* ``action="click"`` - the target is inside the click-safe rectangle; the
  client clicks ``screen`` to open the pin panel.
* ``action="drag"``  - the target is outside (or too close to the UI edges);
  the client drags the map by ``drag.from -> drag.to`` to bring the target
  toward the centre, waits for the map to settle and asks again.

All coordinates in the response are screen pixels of the submitted frame
(1920x1080 reference scaled to the frame).  The client owns zooming: pins are
only rendered while the map is zoomed in enough (BetterGI's display zoom
level <= 4.4, i.e. slider ratio >= ~0.32), so the client zooms out to travel
and back in before clicking.
"""
from __future__ import annotations

import time

from sash import map_locator as ml

# click-safe rectangle at 1920x1080: avoids the left notification list, top
# bar, right-hand panel area and the bottom corners with map controls.
CLICK_SAFE_1080 = (360.0, 120.0, 1560.0, 960.0)
# drag-safe rectangle: the visible map area between map UI overlays
DRAG_SAFE_1080 = (150.0, 110.0, 1750.0, 985.0)
DEFAULT_MAX_DRAG_PX = 450.0
CENTER_TOLERANCE_1080 = (160.0, 120.0)


def _scale_rect(rect, frame_size):
    sx = frame_size[0] / 1920.0
    sy = frame_size[1] / 1080.0
    return (rect[0] * sx, rect[1] * sy, rect[2] * sx, rect[3] * sy)


def _clamp(value: float, low: float, high: float) -> float:
    if high < low:
        return low
    return max(low, min(high, value))


def _view_from_hint(assets, frame, hint) -> ml.BigMapView | None:
    """Build a view from the client's dead-reckoning hint (used over dark/unexplored map)."""
    if not isinstance(hint, dict):
        return None
    try:
        cx, cy = float(hint["center_image"][0]), float(hint["center_image"][1])
        scale = float(hint["scale"])
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if not (0.02 <= scale <= 3.0):
        return None
    width, height = int(frame.shape[1]), int(frame.shape[0])
    iw, ih = assets.image_size
    if not (-200 <= cx <= iw + 200 and -200 <= cy <= ih + 200):
        return None
    wx, wy = assets.image_to_world(cx, cy)
    half_w, half_h = width / 2.0 * scale, height / 2.0 * scale
    return ml.BigMapView(
        image_size=assets.image_size,
        center_image=(cx, cy),
        center_world=(wx, wy),
        scale=scale,
        rect_image=(cx - half_w, cy - half_h, half_w * 2.0, half_h * 2.0),
        inliers=0,
        good=0,
        ms=0.0,
        frame_size=(width, height),
    )


def plan_route(frame, target: dict, *, max_drag: float | None = None,
               click_safe: tuple | None = None, drag_safe: tuple | None = None,
               hint: dict | None = None) -> dict:
    """Plan the next click/drag for a target world coordinate.

    ``hint`` (``{"center_image":[x,y], "scale": img256_px_per_screen_px}``) is
    the client's dead-reckoning estimate used when SIFT cannot locate the view
    (e.g. panning across unexplored starry-fog regions).
    """
    started = time.perf_counter()
    try:
        assets = ml.load_map()
    except ml.MapAssetsMissing as exc:
        raise RuntimeError(str(exc)) from exc
    result: dict = {
        "ok": True,
        "located": False,
        "target": {
            "x": float(target.get("x")),
            "y": float(target.get("y")),
            **({"name": target.get("name")} if target.get("name") else {}),
        },
    }
    located_via = "sift"
    view = assets.locate_big_map(frame)
    if view is None and hint is not None:
        view = _view_from_hint(assets, frame, hint)
        if view is not None:
            located_via = "hint"
    if view is None:
        result["reason"] = "big_map_locate_failed"
        result["ms"] = round((time.perf_counter() - started) * 1000.0, 1)
        return result

    width, height = view.frame_size
    cx, cy = width / 2.0, height / 2.0
    sx, sy = view.world_to_screen(result["target"]["x"], result["target"]["y"])
    mx0, my0, mx1, my1 = _scale_rect(click_safe or CLICK_SAFE_1080, view.frame_size)
    dx0, dy0, dx1, dy1 = _scale_rect(drag_safe or DRAG_SAFE_1080, view.frame_size)
    in_view = bool(mx0 <= sx <= mx1 and my0 <= sy <= my1)
    tol_x, tol_y = CENTER_TOLERANCE_1080[0] * width / 1920.0, CENTER_TOLERANCE_1080[1] * height / 1080.0
    centered = abs(sx - cx) <= tol_x and abs(sy - cy) <= tol_y

    result.update({
        "located": True,
        "located_via": located_via,
        "view": view.as_dict(),
        "screen": [round(sx, 1), round(sy, 1)],
        "in_view": in_view,
        "centered": centered,
        "screen_offset": [round(sx - cx, 1), round(sy - cy, 1)],
    })

    limit = float(max_drag) if max_drag else min(width, height) * (DEFAULT_MAX_DRAG_PX / 1080.0)
    # drag vector: content should move so that the target travels toward centre
    vx, vy = cx - sx, cy - sy
    dist = (vx * vx + vy * vy) ** 0.5
    if dist > limit and dist > 1e-6:
        vx *= limit / dist
        vy *= limit / dist
    # centre the drag around the screen centre and keep both ends in the drag-safe rect
    from_x = cx - vx / 2.0
    from_y = cy - vy / 2.0
    to_x = cx + vx / 2.0
    to_y = cy + vy / 2.0
    half_x, half_y = abs(vx) / 2.0, abs(vy) / 2.0
    from_x = _clamp(from_x, dx0 + half_x, dx1 - half_x)
    to_x = from_x + vx
    from_y = _clamp(from_y, dy0 + half_y, dy1 - half_y)
    to_y = from_y + vy
    result["action"] = "click" if in_view else "drag"
    result["drag"] = {
        "from": [round(from_x, 1), round(from_y, 1)],
        "to": [round(to_x, 1), round(to_y, 1)],
        "dx": round(vx, 1),
        "dy": round(vy, 1),
        "distance": round(dist, 1),
        "clamped": bool(dist > limit),
    }
    result["ms"] = round((time.perf_counter() - started) * 1000.0, 1)
    return result
