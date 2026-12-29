# -*- coding: utf-8 -*-
"""Deterministic helpers for daily commissions (no model-weight changes).

Why this exists
---------------
On the live 23:54 run the VLM opened the commission book, tracked 龙与山 and
even teleported through the map by raw mouse clicks, but then (1) never
emitted a single ``<ui_call>`` in 527 steps, (2) fell off a tower, and after
respawn spent ~330 steps "looking for food" inside the character screen while
its HP was already full.  The pieces that failed are exactly the pieces
BetterGI-style deterministic automation does well: map projection, minimap
SIFT position feedback, closed-loop steering and dialogue advancing.

This module implements those pieces as client skills:

``quest.marker``   open the big map, find the purple daily-commission marker
                   (HSV blob), project it to world coordinates through the
                   sidecar's SIFT view and list the nearest teleport anchors.
``nav.walk``       walk to a world coordinate using only ``/map/position``
                   (minimap SIFT) feedback: hold W, probe the movement vector,
                   calibrate mouse-dx -> heading gain, steer, jump/sidestep
                   when blocked.
``dialog.auto``    interact (F) and advance dialogue (Space) until the game
                   returns to the main UI; collapses option bubbles via OCR
                   when possible.
``daily.assist``   one-call orchestration: return to main UI -> track marker ->
                   teleport to the nearest anchor (reuses ``map.travel``) ->
                   walk to the quest position -> advance dialogue.

None of these read game memory or files; they only use screenshots, the
sidecar perception service and simulated input, the same constraints as the
rest of the client.
"""
from __future__ import annotations

import json
import math
import os
import time

from lumine2_client.env.ui_skills import SkillError, SkillResult


# ── purple daily-commission marker detection ───────────────────────────────

def detect_quest_markers(frame) -> list[dict]:
    """Detect purple commission marker blobs on a big-map frame.

    Returns ``[{"screen": [x, y], "area": px, "bbox": [x0, y0, x1, y1]}]``
    sorted by blob area (largest first).  Tuned on the live 1280x720 frame:
    the marker is a ~22x22 px violet diamond around HSV (120..165, 60..255,
    110..255).
    """
    import cv2
    import numpy as np

    if frame is None or getattr(frame, "ndim", 0) != 3:
        return []
    height, width = frame.shape[:2]
    k = width / 1280.0
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (120, 60, 110), (165, 255, 255))
    # merge the diamond's anti-aliased pixels into one component without
    # growing it much
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    num, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    min_area = 25.0 * k * k
    max_area = 4000.0 * k * k
    max_side = 80.0 * k
    found: list[dict] = []
    for index in range(1, num):
        x, y, bw, bh, area = (int(v) for v in stats[index])
        if area < min_area or area > max_area:
            continue
        if bw > max_side or bh > max_side:
            continue
        fill = area / float(max(1, bw * bh))
        if fill < 0.18:  # slivers / long outlines are not the diamond marker
            continue
        pixels = hsv[_labels == index]
        if pixels.size == 0:
            continue
        # The real commission diamond is a bright saturated violet
        # (live 1280x720: H~130, S~96, V~207); the blue fog around the arena,
        # world-quest diamonds and dark map props are dimmer/greyer
        # (V 166-169, S 71-75 in the 00:51 runs) and must not be picked up.
        v_med = float(np.median(pixels[:, 2]))
        s_med = float(np.median(pixels[:, 1]))
        if v_med < 176.0 or s_med < 80.0:
            continue
        cx, cy = float(centroids[index][0]), float(centroids[index][1])
        found.append({
            "screen": [round(cx, 1), round(cy, 1)],
            "area": int(area),
            "bbox": [x, y, x + bw, y + bh],
            "fill": round(fill, 2),
            "value": round(v_med, 1),
            "sat": round(s_med, 1),
        })
    # The tracked daily-commission diamond is the brightest, most saturated
    # violet blob; world-quest diamonds and other purple icons are dimmer/greyer.
    found.sort(key=lambda item: -(item["value"] + item["sat"]))
    deduped: list[dict] = []
    for item in found:
        if all((item["screen"][0] - other["screen"][0]) ** 2
               + (item["screen"][1] - other["screen"][1]) ** 2 > (28.0 * k) ** 2
               for other in deduped):
            deduped.append(item)
    return deduped


def screen_to_world(screen_x: float, screen_y: float, view: dict, frame_size) -> tuple[float, float]:
    """Project a big-map screen pixel to world coordinates using a map view.

    ``view`` is ``map_plan_route``'s ``view`` dict: ``center_world`` in world
    units and ``scale`` in image256 px per screen px; the 256-px map uses
    4 world units per pixel (``map_locator.world_per_px``).
    """
    center_x, center_y = float(view["center_world"][0]), float(view["center_world"][1])
    scale = float(view["scale"])
    w, h = float(frame_size[0]), float(frame_size[1])
    world_x = center_x - (float(screen_x) - w / 2.0) * scale * 4.0
    world_y = center_y - (float(screen_y) - h / 2.0) * scale * 4.0
    return world_x, world_y


def _locate_position(runtime, frame=None):
    frame = runtime.capture() if frame is None else frame
    data = runtime._call_remote("map_position", frame)
    position = data.get("position") if isinstance(data, dict) else None
    return position if isinstance(position, dict) else None


def _call_points(runtime, **kwargs) -> list[dict]:
    data = runtime._call_remote("map_points", **kwargs)
    points = data.get("points") if isinstance(data, dict) else None
    return [item for item in (points or []) if isinstance(item, dict)]


def _require_caps(runtime, caps):
    remote = getattr(runtime, "remote", None)
    health = None
    if remote is not None and hasattr(remote, "health"):
        try:
            health = remote.health()
        except Exception:  # noqa: BLE001
            health = None
    have = None
    if isinstance(health, dict) and health.get("capabilities") is not None:
        have = {str(cap) for cap in (health.get("capabilities") or [])}
    missing = []
    for cap in caps:
        method = cap.replace(".", "_")
        if remote is None or not hasattr(remote, method):
            missing.append(cap)
        elif have is not None and cap not in have:
            missing.append(cap)
    if missing:
        raise SkillError("unsupported_capability",
                         f"sidecar 缺少能力：{'、'.join(missing)}",
                         hints=["升级并重启 8010 sidecar"])


# ── quest.marker ────────────────────────────────────────────────────────────

def _skill_quest_marker(runtime, args: dict) -> SkillResult:
    tool = "quest.marker"
    _require_caps(runtime, ("map.position", "map.points", "map.plan_route"))
    from lumine2_client.env.map_skills import _ensure_big_map

    steps: list[dict] = []
    frame, obs, error = _ensure_big_map(runtime, steps, tool)
    if error is not None:
        return SkillResult(False, tool, error.summary, error=error.error,
                           data={**(error.data or {}), "steps": steps},
                           next_hints=error.next_hints)
    frame_size = runtime._frame_size(frame, obs)
    markers = detect_quest_markers(frame)
    zoom_attempts = 0
    while not markers and zoom_attempts < 3:
        # The map opens centred on the player; the tracked commission may sit
        # just outside the view.  Fall back to a wider zoom (discover the wheel
        # sign on the fly) before giving up.
        zoom_attempts += 1
        try:
            w, h = runtime.last_frame_size
            runtime.move_cursor((int(w * 0.5), int(h * 0.5)))
        except Exception:  # noqa: BLE001
            pass
        before = (obs.get("map") or {}).get("zoom_ratio") if isinstance(obs.get("map"), dict) else None
        runtime.scroll(-3)
        runtime.wait(0.7)
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
        after = (obs.get("map") or {}).get("zoom_ratio") if isinstance(obs.get("map"), dict) else None
        if isinstance(before, (int, float)) and isinstance(after, (int, float)) and after > before + 0.002:
            runtime.scroll(6)
            runtime.wait(0.7)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            after = (obs.get("map") or {}).get("zoom_ratio") if isinstance(obs.get("map"), dict) else None
        steps.append({"action": "zoom_out_probe", "attempt": zoom_attempts,
                      "before": before, "after": after})
        if runtime._category(obs) != "big_map":
            break
        frame_size = runtime._frame_size(frame, obs)
        markers = detect_quest_markers(frame)
    if not markers:
        return SkillResult(False, tool, "大地图上没有检测到紫色每日委托标记",
                           error="quest_marker_not_found",
                           data={"steps": steps, "category": runtime._category(obs)},
                           next_hints=["确认已追踪一个每日委托（紫色标记）并处于大地图界面"])
    # Largest blob = tracked commission icon; if the user asked for a specific
    # screen position pick the nearest marker to it.
    marker = markers[0]
    want = args.get("near_screen")
    if isinstance(want, (list, tuple)) and len(want) == 2:
        marker = min(markers, key=lambda m: (m["screen"][0] - float(want[0])) ** 2
                     + (m["screen"][1] - float(want[1])) ** 2)
    plan = runtime._call_remote("map_plan_route", frame,
                                {"x": 0.0, "y": 0.0})
    view = plan.get("view") if isinstance(plan, dict) else None
    if not plan.get("located") or not isinstance(view, dict):
        return SkillResult(False, tool, "无法用 SIFT 定位当前大地图视图，不能换算委托坐标",
                           error="map_locate_failed", data={"steps": steps, "markers": markers})
    target_x, target_y = screen_to_world(marker["screen"][0], marker["screen"][1], view, frame_size)
    radius = float(args.get("radius") or 450.0)
    near = _call_points(runtime, near=[target_x, target_y], radius=radius, limit=8)
    anchors = [p for p in near if str(p.get("type")) in ("TeleportWaypoint", "Goddess")]
    anchors.sort(key=lambda p: float(p.get("distance") or 1e9))
    steps.append({"action": "quest_marker", "marker": marker, "world": [round(target_x, 1), round(target_y, 1)],
                  "anchors": [{"id": p.get("id"), "name": p.get("name"), "areas": p.get("areas"),
                               "x": p.get("x"), "y": p.get("y"), "distance": p.get("distance")}
                              for p in anchors[:4]]})
    summary = (f"每日委托标记位于世界坐标 ({target_x:.0f}, {target_y:.0f})"
               + (f"，最近传送点：{anchors[0].get('name')}（{anchors[0].get('areas')}，"
                  f"距标记 {float(anchors[0].get('distance') or 0):.0f}）" if anchors else "，附近没有可用传送点"))
    return SkillResult(True, tool, summary, data={
        "target": {"x": round(target_x, 2), "y": round(target_y, 2)},
        "screen": marker["screen"],
        "markers": markers,
        "anchors": anchors[:4],
        "frame_size": list(frame_size),
        "steps": steps,
    })


# ── nav.walk ────────────────────────────────────────────────────────────────

def _unit(dx, dy):
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return (0.0, 0.0)
    return (dx / length, dy / length)


def _wrap_deg(angle: float) -> float:
    while angle > 180.0:
        angle -= 360.0
    while angle < -180.0:
        angle += 360.0
    return angle


class Walker:
    """Closed-loop minimap-SIFT walker (world coordinates, no game memory)."""

    def __init__(self, runtime, target_x, target_y, *, tolerance=6.0, timeout=150.0,
                 max_turn_px=180, log=None):
        self.rt = runtime
        self.tx, self.ty = float(target_x), float(target_y)
        self.tolerance = float(tolerance)
        self.timeout = float(timeout)
        self.max_turn_px = float(max_turn_px)
        self.steps: list[dict] = []
        self.log = log
        # Heading degrees per mouse dx pixel.  Live runs 10 & 16 showed a wrong
        # sign made the closed loop diverge (error 3° -> 180° while turning at
        # the clamp); the controller now learns the gain from the actual
        # displacement after every turn and flips the sign when it contradicts
        # what was applied.
        self.k_deg_per_px = 0.105
        self._pending_turn = None   # (dx applied, forward unit vector before the turn)
        self._gain_updates = 0
        self.last_forward = None
        self.detour = None          # {"dir": (ux, uy), "until": monotonic}
        self._detour_sign = 1
        self._detour_round = 0
        self.max_detours = 8
        self.stuck = 0
        self.jumps = 0

    def _note(self, entry):
        self.steps.append(entry)
        if self.log:
            self.log(f"[nav] {entry}")

    def _locate(self):
        for attempt in range(3):
            self.rt._check_deadline()
            try:
                pos = _locate_position(self.rt)
            except SkillError:
                pos = None
            if pos is not None:
                return pos
            self.rt.wait(0.25)
        return None

    def _dist(self, pos):
        return math.hypot(self.tx - float(pos["x"]), self.ty - float(pos["y"]))

    def _target_dir(self, pos):
        return _unit(self.tx - float(pos["x"]), self.ty - float(pos["y"]))

    def run(self) -> dict:
        rt = self.rt
        started = rt._now()
        pos = self._locate()
        if pos is None:
            return {"ok": False, "error": "walk_position_lost", "steps": self.steps,
                    "position": None, "distance": None}
        held_w = False
        try:
            rt.key_down("w")
            held_w = True
            prev_pos = pos
            while rt._now() - started < self.timeout:
                rt._check_deadline()
                dist = self._dist(pos)
                if dist <= self.tolerance:
                    self._note({"arrived": True, "position": [round(pos["x"], 1), round(pos["y"], 1)],
                                "distance": round(dist, 1), "elapsed_s": round(rt._now() - started, 1)})
                    return {"ok": True, "position": [round(pos["x"], 1), round(pos["y"], 1)],
                            "distance": round(dist, 1), "elapsed_s": round(rt._now() - started, 1),
                            "steps": self.steps}
                wait = 0.5 if dist > 18 else 0.32
                rt.wait(wait)
                new_pos = self._locate()
                if new_pos is None:
                    self._note({"position_lost": True, "distance": round(dist, 1)})
                    continue
                delta = (float(new_pos["x"]) - float(prev_pos["x"]),
                         float(new_pos["y"]) - float(prev_pos["y"]))
                moved = math.hypot(*delta)
                now = rt._now()
                if moved >= 1.0:
                    forward = _unit(*delta)
                    self.last_forward = forward
                    # learn the real turn gain/sign from what the last turn did
                    if self._pending_turn is not None:
                        last_dx, f_before = self._pending_turn
                        self._pending_turn = None
                        if abs(last_dx) >= 40 and moved >= 1.5:
                            obs_rot = math.degrees(math.atan2(
                                f_before[0] * forward[1] - f_before[1] * forward[0],
                                f_before[0] * forward[0] + f_before[1] * forward[1]))
                            k_obs = obs_rot / last_dx
                            if 0.02 <= abs(k_obs) <= 0.45:
                                if k_obs * self.k_deg_per_px < 0:
                                    self.k_deg_per_px = k_obs
                                    self._note({"gain_flip": round(k_obs, 4)})
                                elif self._gain_updates < 4:
                                    self.k_deg_per_px = 0.6 * self.k_deg_per_px + 0.4 * k_obs
                                    self._gain_updates += 1
                    if self.stuck:
                        self._note({"freed_after": self.stuck})
                    self.stuck = 0
                    if self.detour is not None and rt._now() >= self.detour["until"]:
                        self._note({"detour_done": True,
                                    "position": [round(new_pos["x"], 1), round(new_pos["y"], 1)],
                                    "distance": round(self._dist(new_pos), 1)})
                        self.detour = None
                    tx_dir = _unit(*self.detour["dir"]) if self.detour is not None else self._target_dir(new_pos)
                    err = math.degrees(math.atan2(forward[0] * tx_dir[1] - forward[1] * tx_dir[0],
                                                  forward[0] * tx_dir[0] + forward[1] * tx_dir[1]))
                    dx = 0
                    if abs(err) > 2.5:
                        dx = err / self.k_deg_per_px
                        dx = max(-self.max_turn_px, min(self.max_turn_px, dx))
                        rt.turn_mouse(int(round(dx)), 0)
                        self._pending_turn = (dx, forward)
                        # Let the camera finish easing before the next movement
                        # probe; otherwise the measured direction lags one cycle.
                        rt.wait(0.25)
                    self._note({"position": [round(new_pos["x"], 1), round(new_pos["y"], 1)],
                                "distance": round(self._dist(new_pos), 1), "moved": round(moved, 1),
                                "error_deg": round(err, 1), "turn_dx": int(round(dx)),
                                "elapsed_s": round(now - started, 1)})
                    prev_pos = new_pos
                    pos = new_pos
                    continue
                # blocked: no meaningful movement since the last probe
                self.stuck += 1
                if self.stuck == 1:
                    rt.key_down("space")
                    rt.wait(0.09)
                    rt.key_up("space")
                    self.jumps += 1
                    self._note({"blocked": 1, "action": "jump"})
                elif self.stuck == 2 and self._detour_round < self.max_detours:
                    # Wall / cliff in the way: walk around it instead of jumping
                    # in place.  Aim ~65 deg off the direct line (alternating
                    # sides), turn towards that direction and keep W held; the
                    # normal steering loop takes over once we are moving again.
                    base = self._target_dir(pos)
                    sign = self._detour_sign
                    self._detour_sign = -self._detour_sign
                    ang = math.radians(65.0 * sign)
                    dirx = base[0] * math.cos(ang) - base[1] * math.sin(ang)
                    diry = base[0] * math.sin(ang) + base[1] * math.cos(ang)
                    seconds = 2.8 + 0.9 * self._detour_round
                    self._detour_round += 1
                    self.detour = {"dir": _unit(dirx, diry), "until": rt._now() + seconds}
                    if self.last_forward is not None:
                        ddir = self.detour["dir"]
                        terr = math.degrees(math.atan2(
                            self.last_forward[0] * ddir[1] - self.last_forward[1] * ddir[0],
                            self.last_forward[0] * ddir[0] + self.last_forward[1] * ddir[1]))
                        tdx = max(-self.max_turn_px, min(self.max_turn_px, terr / self.k_deg_per_px))
                        rt.turn_mouse(int(round(tdx)), 0)
                        self._pending_turn = (tdx, self.last_forward)
                        rt.wait(0.25)
                    self._note({"blocked": 2, "action": "detour", "sign": sign,
                                "seconds": round(seconds, 1),
                                "dir": [round(self.detour["dir"][0], 2), round(self.detour["dir"][1], 2)],
                                "distance": round(self._dist(pos), 1)})
                elif self.stuck >= 10 or (self._detour_round >= self.max_detours and self.stuck >= 4):
                    return {"ok": False, "error": "walk_blocked", "steps": self.steps,
                            "position": [round(pos["x"], 1), round(pos["y"], 1)],
                            "distance": round(self._dist(pos), 1),
                            "elapsed_s": round(rt._now() - started, 1)}
                prev_pos = new_pos
                pos = new_pos
            return {"ok": False, "error": "walk_timeout", "steps": self.steps,
                    "position": [round(pos["x"], 1), round(pos["y"], 1)],
                    "distance": round(self._dist(pos), 1),
                    "elapsed_s": round(rt._now() - started, 1)}
        finally:
            if held_w:
                try:
                    rt.key_up("w")
                except Exception:  # noqa: BLE001
                    pass


def _skill_nav_walk(runtime, args: dict) -> SkillResult:
    tool = "nav.walk"
    _require_caps(runtime, ("map.position",))
    try:
        tx = float(args.get("x"))
        ty = float(args.get("y"))
    except (TypeError, ValueError):
        return SkillResult(False, tool, "缺少目标世界坐标 x/y", error="missing_target",
                           next_hints=['调用示例：<ui_call name="nav.walk">{"x":8028,"y":-1792}</ui_call>'])
    # must be on the main UI for minimap localisation
    frame = runtime.capture()
    obs = runtime._observe_state(frame)
    category = runtime._category(obs)
    if category != "main":
        return SkillResult(False, tool, f"当前在{CATEGORY_LABEL(category)}，无法小地图定位行走",
                           error="not_in_main", data={"category": category},
                           next_hints=["先调用 ui.return_main 回到主界面"])
    walker = Walker(runtime, tx, ty,
                    tolerance=float(args.get("tolerance", 6.0)),
                    timeout=float(args.get("timeout", 150.0)),
                    max_turn_px=float(args.get("max_turn_px", 180.0)))
    result = walker.run()
    if result.get("ok"):
        return SkillResult(True, tool,
                           f"已走到 ({tx:.0f}, {ty:.0f}) 附近（实际 {result['position']}，"
                           f"距离 {result['distance']}，用时 {result['elapsed_s']}s）",
                           data={"target": [tx, ty], **result})
    message = {"walk_position_lost": "小地图定位失败，无法继续自动行走",
               "walk_blocked": "前进受阻（多次跳跃/侧移后仍无法移动）",
               "walk_timeout": "自动行走超时未到达目标"}.get(result.get("error"), "自动行走失败")
    return SkillResult(False, tool, f"{message}：当前 {result.get('position')}，距目标 {result.get('distance')}",
                       error=result.get("error"), data={"target": [tx, ty], **result},
                       next_hints=["检查地形/障碍，可让模型接管或换一个更近的传送点重试"])


def CATEGORY_LABEL(category: str) -> str:
    from lumine2_client.env.ui_skills import CATEGORY_LABELS
    return CATEGORY_LABELS.get(category, category)


_MENU_WORDS = ("角色", "背包", "任务", "地图", "活动", "设置", "商城", "祈愿", "纪行", "好友",
               "拍照", "邮件", "时间", "图鉴", "成就", "队伍", "冒险之证", "多人游戏", "退出")


def _screen_kind_unknown(runtime, frame, obs) -> str:
    """Classify an unclassified (unknown) screen by OCR text.

    ``"menu"``   - lots of UI words (the Paimon menu/profile page has no
                   template; ESC closes it).
    ``"hidden"`` - only the UID line (HUD hidden: climbing a cliff, cinematic
                   camera...).  ESC would only open the menu on top, so the
                   recovery drops off the wall with X instead.
    ``"unknown"`` - OCR failed or unexpected content.
    """
    try:
        probe = runtime.observe(frame, want=("state", "texts"))
    except Exception:  # noqa: BLE001
        return "unknown"
    texts = [str(t.get("text") or "") for t in (probe.get("texts") or []) if isinstance(t, dict)]
    joined = "".join(_norm_text(t) for t in texts)
    if any(w in joined for w in _MENU_WORDS):
        return "menu"
    rest = [t for t in texts if "uid" not in _norm_text(t)]
    # A climbing / HUD-hidden frame can OCR a stray single glyph (live run_18:
    # "S" + the UID); treat anything without a real word as hidden HUD.
    meaningful = [t for t in rest if len(_norm_text(t)) >= 2]
    if not meaningful:
        return "hidden"
    return "unknown"


def _recover_to_main(runtime, frame, obs, steps: list[dict], *, max_steps: int = 5):
    """Bounded ladder back to the main HUD.  Never clicks, never confirms.

    * stable unknown screen: OCR decides - menu words (Paimon profile page)
      -> ESC; no readable UI text -> HUD hidden (climbing a cliff) -> X
      (let go of the wall and drop to the ground).
    * known overlay (menu / bag / map / domain) -> ESC (cancel/close).
    * talk -> Space (advance).
    * loading frame -> wait a moment.

    Returns ``(frame, obs, category)``.
    """
    category = runtime._category(obs)
    for _ in range(max_steps):
        if category == "main":
            break
        loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
        if loading:
            runtime.wait(0.6)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            category = runtime._category(obs)
            continue
        if category == "unknown":
            kind = _screen_kind_unknown(runtime, frame, obs)
            key = "x" if kind == "hidden" else "esc"
            reason = f"unknown_{kind}"
        elif category == "talk":
            key, reason = "space", "talk"
        else:
            key, reason = "esc", category
        steps.append({"action": f"key:{key}", "reason": reason})
        _dbg(runtime, "recover", obs, frame, snap=(key == "x" or category == "unknown"),
             key=key, reason=reason)
        runtime.press(key)
        runtime.wait(1.3 if key == "x" else 0.6)
        frame = runtime.wait_stable(timeout=0.6, interval=0.15)
        obs = runtime._observe_state(frame)
        category = runtime._category(obs)
    return frame, obs, category


# backward-compatible alias used by older tests
_recover_unknown = _recover_to_main


def _snap(runtime, tag: str, frame, *, max_keep: int = 6):
    """Save a diagnostic frame under LUMINE_UI_DUMP_DIR (no-op when unset)."""
    root = os.environ.get("LUMINE_UI_DUMP_DIR")
    if not root or frame is None:
        return None
    try:
        import cv2
        os.makedirs(root, exist_ok=True)
        existing = [f for f in os.listdir(root) if f.startswith(f"diag_{tag}_")]
        path = os.path.join(root, f"diag_{tag}_{len(existing) + 1}.jpg")
        if len(existing) >= max_keep:
            return None
        cv2.imwrite(path, frame)
        return path
    except Exception:  # noqa: BLE001 - diagnostics must never break a skill
        return None


def _dbg(runtime, tag: str, obs=None, frame=None, *, snap: bool = False, **extra) -> dict:
    """Emit one diagnostic line to the client log (and optionally dump a frame)."""
    info: dict = {"tag": tag}
    if isinstance(obs, dict):
        ui = obs.get("ui") or {}
        flags = sorted(k for k, v in (ui.get("flags") or {}).items() if v)
        hits = [f"{h.get('key')}:{round(float(h.get('score') or 0), 2)}"
                for h in (obs.get("templates") or []) if isinstance(h, dict)][:4]
        info.update(category=ui.get("category") or "unknown",
                    loading=bool(obs.get("loading") or (ui.get("flags") or {}).get("loading")),
                    flags=flags, hits=hits)
    info.update(extra)
    if snap and frame is not None:
        saved = _snap(runtime, tag, frame)
        if saved:
            info["snap"] = os.path.basename(saved)
    try:
        runtime.logger("[daily] " + json.dumps(info, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        pass
    return info


# ── dialog.auto ─────────────────────────────────────────────────────────────

def _skill_dialog_auto(runtime, args: dict) -> SkillResult:
    tool = "dialog.auto"
    max_seconds = float(args.get("max_seconds", 45.0))
    max_interactions = int(args.get("max_interactions", 3))
    started = runtime._now()
    steps: list[dict] = []
    talked = False
    interactions = 0
    idle_after_talk = 0
    while runtime._now() - started < max_seconds:
        runtime._check_deadline()
        frame = runtime.capture()
        obs = runtime.observe(frame, want=("state", "templates"), include_map=False)
        category = runtime._category(obs)
        flags = runtime._flags(obs)
        if category == "talk":
            talked = True
            idle_after_talk = 0
            runtime.press("space")
            runtime.wait(0.38)
            steps.append({"action": "key:space", "category": "talk"})
            continue
        if category == "main":
            if talked:
                idle_after_talk += 1
                if idle_after_talk >= 2:
                    steps.append({"action": "done", "talked": True})
                    return SkillResult(True, tool, "对话结束，已回到主界面", data={
                        "talked": True, "interactions": interactions,
                        "elapsed_s": round(runtime._now() - started, 1), "steps": steps})
                runtime.wait(0.45)
                continue
            if interactions >= max_interactions:
                break
            interactions += 1
            runtime.press("f")
            runtime.wait(0.65)
            steps.append({"action": "key:f", "interaction": interactions})
            continue
        if category in ("menu", "unknown"):
            # an unexpected overlay (e.g. a prompt dialog): try Space then Esc
            hit = runtime._find_hit(obs, ("page_close_white", "btn_white_confirm", "close_x"))
            if hit and hit.get("point"):
                runtime.click_point(hit["point"], frame_size=runtime._frame_size(frame, obs),
                                    bbox=hit.get("bbox"), reference=frame)
                steps.append({"action": "click_overlay", "template": hit.get("key")})
            else:
                runtime.press("space")
                steps.append({"action": "key:space", "category": category})
            runtime.wait(0.45)
            continue
        runtime.wait(0.3)
    if talked:
        return SkillResult(True, tool, "对话已推进（仍停留在对话界面）", data={
            "talked": True, "interactions": interactions, "finished": False,
            "elapsed_s": round(runtime._now() - started, 1), "steps": steps})
    return SkillResult(False, tool, "未进入对话（按 F 后界面没有切换到对话）",
                       error="talk_not_started",
                       data={"interactions": interactions, "elapsed_s": round(runtime._now() - started, 1),
                             "steps": steps},
                       next_hints=["靠近 NPC 并面向后重试，或让模型接管走到可交互位置"])


# ── daily.assist ────────────────────────────────────────────────────────────

def _norm_text(text) -> str:
    return "".join(ch for ch in str(text or "").lower()
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _track_commission(runtime, commission: str, steps: list[dict]) -> tuple[bool, str]:
    """Open the quest journal (J), pick the commission row and click 追踪目标.

    The live 00:30 run showed why this is needed: a world quest
    (冒险试炼·全域镇卫) can take over the tracker when the player is near the
    Stadium, so the purple map marker no longer points at the commission.
    """
    name = _norm_text(commission)
    if not name:
        return True, "没有指定委托名，跳过追踪"
    def _journal_texts(payload):
        return [t for t in (payload.get("texts") or [])
                if isinstance(t, dict) and t.get("bbox")]

    opened = False
    frame = obs = None
    for attempt in range(2):
        runtime.press("j")
        deadline = runtime._now() + 5.0
        while runtime._now() < deadline:
            runtime.wait(0.45)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            if runtime._category(obs) == "menu":
                opened = True
                break
        _dbg(runtime, "track_journal", obs, frame, attempt=attempt + 1, opened=opened)
        if opened:
            break
        # The journal never came up: e.g. the character is hanging on a cliff
        # with the HUD hidden and J is ignored (live runs 17-21).  Walk the
        # ladder back to the main HUD (X lets go of the wall) and press J once
        # more instead of giving up or blind-pressing ESC.
        frame, state_obs, cat_after = _recover_to_main(runtime, frame, obs, steps, max_steps=5)
        _dbg(runtime, "track_after_recover", state_obs, frame, category_after=cat_after)
        if cat_after != "main":
            break
    if not opened:
        return False, (f"任务界面（J）没有打开（当前：{CATEGORY_LABEL(runtime._category(obs))}，"
                       f"已尝试恢复到主界面）")
    frame = runtime.wait_stable(timeout=0.6, interval=0.15)
    obs = runtime.observe(frame, want=("state", "texts"))
    texts = _journal_texts(obs)
    fw, fh = runtime._frame_size(frame, obs)
    _dbg(runtime, "track_journal_texts", obs, frame, n=len(texts),
         texts=[str(t.get("text")) for t in texts[:10]])
    if not texts:
        runtime.wait(0.6)
        frame = runtime.wait_stable(timeout=0.8, interval=0.15)
        obs = runtime.observe(frame, want=("state", "texts"))
        texts = _journal_texts(obs)
        fw, fh = runtime._frame_size(frame, obs)
        _dbg(runtime, "track_journal_reocr", obs, frame, n=len(texts))

    def find(pred):
        for t in texts:
            b = t["bbox"]
            cx = (float(b[0]) + float(b[2])) / 2.0
            cy = (float(b[1]) + float(b[3])) / 2.0
            if pred(t, cx, cy):
                return t, [cx, cy]
        return None, None

    # left column of the journal = quest list (the right pane repeats the title)
    row, row_pt = find(lambda t, cx, cy: name in _norm_text(t.get("text")) and cx < fw * 0.4)
    if row is None:
        _dbg(runtime, "track_row_missing", obs, frame, snap=True,
             texts=[str(t.get("text")) for t in texts[:16]], wanted=commission)
        runtime.press("esc")
        runtime.wait(0.5)
        labels = "、".join(str(t.get("text")) for t in texts[:8])
        return False, f"任务界面里没有找到委托「{commission}」（OCR：{labels or '无'}）"
    steps.append({"action": "quest_row", "text": row.get("text"),
                  "point": [round(row_pt[0]), round(row_pt[1])]})
    runtime.click_point(row_pt, frame_size=(fw, fh), bbox=row.get("bbox"), reference=frame)
    runtime.wait(0.6)

    frame = runtime.wait_stable(timeout=0.6, interval=0.15)
    obs = runtime.observe(frame, want=("state", "texts"))
    texts = [t for t in (obs.get("texts") or []) if isinstance(t, dict) and t.get("bbox")]
    fw, fh = runtime._frame_size(frame, obs)
    btn, btn_pt = find(lambda t, cx, cy: "追踪" in _norm_text(t.get("text"))
                       and cy > fh * 0.65 and cx > fw * 0.55)
    if btn is None:
        _dbg(runtime, "track_button_missing", obs, frame, snap=True,
             texts=[str(t.get("text")) for t in texts[:16]])
        runtime.press("esc")
        runtime.wait(0.5)
        return False, "任务界面里没有找到「追踪目标」按钮"
    label = _norm_text(btn.get("text"))
    if "取消" in label or "停止" in label or "追踪中" in label:
        # Already the tracked quest: the button offers to cancel tracking.
        steps.append({"action": "track_already", "text": btn.get("text"),
                      "point": [round(btn_pt[0]), round(btn_pt[1])]})
    else:
        steps.append({"action": "track_click", "text": btn.get("text"),
                      "point": [round(btn_pt[0]), round(btn_pt[1])]})
        runtime.click_point(btn_pt, frame_size=(fw, fh), bbox=btn.get("bbox"), reference=frame)
        runtime.wait(0.8)

    # Clicking 追踪目标 usually closes the journal; otherwise back out through
    # the recovery ladder (journal -> world -> maybe drop off a cliff -> main).
    frame = runtime.wait_stable(timeout=0.7, interval=0.15)
    obs = runtime._observe_state(frame)
    frame, obs, category_after = _recover_to_main(runtime, frame, obs, steps, max_steps=5)
    _dbg(runtime, "track_back_to_main", obs, frame, category_after=category_after)
    if category_after != "main":
        return False, f"点击追踪后未能回到主界面（当前：{CATEGORY_LABEL(category_after)}）"
    return True, f"已在任务界面选中「{commission}」并点击「追踪目标」"


def _skill_daily_assist(runtime, args: dict) -> SkillResult:
    tool = "daily.assist"
    _require_caps(runtime, ("map.position", "map.points", "map.plan_route"))
    steps: list[dict] = []
    # 0) the client may call this immediately after focusing the game, while a
    # region-loading screen (black frame / white flash / element icons) is
    # still up.  A transition frame can also briefly carry a stale menu
    # template, so wait until the UI is stable AND not a loading frame, then
    # keep waiting until a known category shows up.  Never give up on the
    # first frame: a region load legitimately takes 10-40 s.
    wait_seconds = float(args.get("start_wait_seconds", 60.0))
    wait_deadline = runtime._now() + max(0.0, wait_seconds)
    frame = runtime.wait_stable(timeout=0.6, interval=0.15)
    obs = runtime._observe_state(frame)
    category = runtime._category(obs)
    loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
    _dbg(runtime, "start", obs, frame)
    waited = 0.0
    polls = 0
    snaps = 0
    while (category == "unknown" or loading) and runtime._now() < wait_deadline:
        if category == "unknown" and not loading and waited >= 2.0:
            # a stable, non-loading but unrecognised overlay: stop waiting and
            # try to back out of it below instead of spinning until deadline
            break
        runtime.wait(0.6)
        waited += 0.6
        polls += 1
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
        category = runtime._category(obs)
        loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
        if (category == "unknown" or loading) and polls in (1, 3, 7, 15, 30) and snaps < 5:
            snaps += 1
            _dbg(runtime, f"wait{polls}", obs, frame, snap=True, waited=round(waited, 1))
    if waited:
        steps.append({"action": "wait_ui", "seconds": round(waited, 1), "category": category})
        _dbg(runtime, "wait_done", obs, frame, snap=(category == "unknown" or loading),
             waited=round(waited, 1))
    # 0b) A stable unknown overlay that is NOT a loading frame is usually an
    # unrecognised menu (the Paimon profile page has no template) or a screen
    # with the HUD hidden (climbing a cliff).  OCR decides: menu words -> ESC;
    # only the UID -> X (drop from the wall).  Bounded ladder, never a click.
    esc_budget = 3
    if category == "unknown" and not loading:
        frame, obs, category = _recover_to_main(runtime, frame, obs, steps, max_steps=5)
        _dbg(runtime, "after_escape", obs)
        loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
        if category == "unknown":
            while loading and runtime._now() < wait_deadline:
                runtime.wait(0.6)
                frame = runtime.capture()
                obs = runtime._observe_state(frame)
                category = runtime._category(obs)
                loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
    if category == "talk":
        finished = _skill_dialog_auto(runtime, {"max_seconds": 25.0})
        steps.append({"action": "dialog.auto", "phase": "start", "ok": finished.ok,
                      "summary": finished.summary})
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
        category = runtime._category(obs)
    # 1) make sure we start from the main UI.  Closing a menu can itself start
    # a loading transition; if that happens, wait it out and retry instead of
    # failing with ui_state_unknown.
    attempts = 0
    while category != "main" and runtime._now() < wait_deadline:
        attempts += 1
        steps.append({"action": "return_main", "attempt": attempts, "from": category})
        _dbg(runtime, "return_main", obs, note=f"attempt={attempts}")
        back = runtime._skill_ui_return_main({})
        steps.extend(back.data.get("steps", []) if isinstance(back.data, dict) else [])
        frame = runtime.wait_stable(timeout=0.6, interval=0.15)
        obs = runtime._observe_state(frame)
        category = runtime._category(obs)
        loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
        _dbg(runtime, "after_return", obs, frame, snap=(category == "unknown"),
             back_error=back.error, back_ok=bool(back.ok))
        if category == "main":
            break
        if back.error == "ui_state_unknown" or category == "unknown" or loading or back.ok:
            # loading / transient overlay / unrecognised screen: let it settle.
            # If a stable unknown screen stays up, back out with ESC (never
            # confirms anything) instead of spinning until the deadline.
            settle_from = runtime._now()
            while (category == "unknown" or loading) and runtime._now() < wait_deadline:
                runtime.wait(0.6)
                frame = runtime.capture()
                obs = runtime._observe_state(frame)
                category = runtime._category(obs)
                loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
                if category == "main" or (category != "unknown" and not loading):
                    _dbg(runtime, "settled", obs)
                    break
                if (category == "unknown" and not loading
                        and runtime._now() - settle_from >= 2.0 and esc_budget > 0):
                    esc_budget -= 1
                    frame, obs, category = _recover_to_main(runtime, frame, obs, steps, max_steps=2)
                    loading = bool(obs.get("loading") or runtime._flags(obs).get("loading"))
                    settle_from = runtime._now()
            if category == "main":
                break
            if category == "unknown" and esc_budget <= 0:
                break
            continue
        return SkillResult(False, tool, f"无法回到主界面：{back.summary}", error=back.error,
                           data={"steps": steps}, next_hints=back.next_hints)
    if category != "main":
        _dbg(runtime, "give_up", obs, frame, snap=True, attempts=attempts, esc_left=esc_budget)
        return SkillResult(False, tool,
                           f"无法回到主界面：等待/关闭界面超时（当前：{CATEGORY_LABEL(category)}）",
                           error="ui_state_unknown" if category == "unknown" else "not_in_main",
                           data={"steps": steps, "category": category},
                           next_hints=["确认客户端已连接游戏且画面不是加载/过场状态后重试"])

    # 1b) make the requested daily commission the tracked quest; otherwise a
    # nearby world quest steals the tracker and the purple map marker.
    if bool(args.get("track", True)) and args.get("commission") and category == "main":
        tracked_ok, track_note = _track_commission(runtime, str(args.get("commission")), steps)
        steps.append({"action": "track_commission", "ok": tracked_ok, "summary": track_note})
        if not tracked_ok:
            return SkillResult(False, tool, f"追踪每日委托失败：{track_note}", error="track_failed",
                               data={"steps": steps},
                               next_hints=["确认任务界面（J）中该委托仍在列表中，或手动追踪后重试"])
        frame = runtime.wait_stable(timeout=0.6, interval=0.15)
        obs = runtime._observe_state(frame)
        if runtime._category(obs) != "main":
            back = runtime._skill_ui_return_main({})
            steps.extend(back.data.get("steps", []) if isinstance(back.data, dict) else [])
            if not back.ok:
                return SkillResult(False, tool, f"追踪后无法回到主界面：{back.summary}",
                                   error=back.error, data={"steps": steps})

    # 2) open the map, detect the tracked commission marker
    marker_result = _skill_quest_marker(runtime, args)
    steps.append({"action": "quest.marker", "ok": marker_result.ok, "summary": marker_result.summary})
    _dbg(runtime, "quest_marker", ok=bool(marker_result.ok), error=marker_result.error,
         summary=str(marker_result.summary)[:140])
    if not marker_result.ok:
        return SkillResult(False, tool, marker_result.summary, error=marker_result.error,
                           data={"steps": steps, **(marker_result.data or {})},
                           next_hints=marker_result.next_hints)
    mdata = marker_result.data or {}
    target = mdata.get("target") or {}
    anchors = mdata.get("anchors") or []
    steps.extend(mdata.get("steps") or [])
    if not target:
        return SkillResult(False, tool, "未得到委托目标坐标", error="quest_marker_not_found",
                           data={"steps": steps})
    want_id = args.get("anchor_id")
    candidates: list[dict] = []
    if want_id is not None:
        hit = next((a for a in anchors if str(a.get("id")) == str(want_id)), None)
        if hit is None:
            more = _call_points(runtime, near=[target["x"], target["y"]], radius=600, limit=12)
            hit = next((a for a in more if str(a.get("id")) == str(want_id)), None)
        if hit is not None:
            candidates.append(hit)
    else:
        candidates = list(anchors)
    if not candidates:
        return SkillResult(False, tool, "委托标记附近没有可用传送锚点", error="no_anchor_near_quest",
                           data={"steps": steps, "target": target})

    # 3) teleport via the existing map.travel skill.  If clicking the nearest
    # anchor does not open the waypoint panel (e.g. a custom pin / another icon
    # overlaps it), fall back to the next-nearest anchor.
    from lumine2_client.env.map_skills import run_map_skill

    anchor = None
    travel = None
    tried: list[dict] = []
    max_tries = max(1, int(args.get("max_anchor_tries", 3)))
    for cand in candidates[:max_tries]:
        travel_args = {
            "target": str(cand.get("name") or "传送锚点"),
            "x": float(cand["x"]),
            "y": float(cand["y"]),
            "confirm": True,
        }
        if args.get("travel_max_drags"):
            travel_args["max_drags"] = int(args["travel_max_drags"])
        travel = run_map_skill(runtime, "map.travel", travel_args)
        tried.append({"anchor": cand, "ok": travel.ok, "error": travel.error,
                      "summary": travel.summary})
        steps.append({"action": "map.travel", "ok": travel.ok, "summary": travel.summary,
                      "error": travel.error, "anchor": cand})
        _dbg(runtime, "travel", anchor_id=cand.get("id"), areas=cand.get("areas"),
             ok=bool(travel.ok), error=travel.error)
        if travel.ok:
            anchor = cand
            break
        if travel.error not in ("panel_missing", "panel_mismatch", "target_not_clickable",
                                "confirm_button_missing", "pin_panel_blocked", "map_lost"):
            break
        # a failed attempt may leave an overlay open (marker palette, unknown
        # panel) - put the UI back to a clean map/main screen before the next
        # anchor; map.travel only knows how to open the map from main/big_map.
        state_obs = runtime._observe_state(runtime.capture())
        state_cat = runtime._category(state_obs)
        if state_cat not in ("main", "big_map"):
            back = runtime._skill_ui_return_main({})
            steps.append({"action": "recover_before_retry", "from": state_cat,
                          "ok": back.ok, "summary": back.summary})
            if not back.ok:
                runtime.wait(1.0)
                retry_obs = runtime._observe_state(runtime.capture())
                if runtime._category(retry_obs) not in ("main", "big_map"):
                    break
    if anchor is None:
        msg = f"传送到最近锚点失败：{travel.summary if travel else '无可用锚点'}"
        if len(tried) > 1:
            msg += f"（已尝试 {len(tried)} 个锚点）"
        return SkillResult(False, tool, msg,
                           error=(travel.error if travel else "no_anchor_near_quest"),
                           data={"steps": steps, "target": target, "anchors_tried": tried,
                                 "travel": travel.as_dict() if travel else None},
                           next_hints=(travel.next_hints if travel else None))

    # 4) walk to the quest world coordinate with minimap-SIFT feedback
    walk_result = None
    if bool(args.get("walk", True)):
        walker = Walker(runtime, float(target["x"]), float(target["y"]),
                        tolerance=float(args.get("tolerance", 6.0)),
                        timeout=float(args.get("walk_seconds", 120.0)),
                        max_turn_px=float(args.get("max_turn_px", 180.0)))
        walk_result = walker.run()
        steps.append({"action": "nav.walk", "ok": walk_result.get("ok"),
                      "error": walk_result.get("error"),
                      "position": walk_result.get("position"),
                      "distance": walk_result.get("distance"),
                      "elapsed_s": walk_result.get("elapsed_s"),
                      "steps": walk_result.get("steps")})
        if not walk_result.get("ok"):
            return SkillResult(False, tool,
                               f"已传送到锚点 {anchor.get('name')}，但走到委托点失败：{walk_result.get('error')} "
                               f"（距目标 {walk_result.get('distance')}）",
                               error=walk_result.get("error") or "walk_failed",
                               data={"steps": steps, "target": target, "anchor": anchor,
                                     "walk": walk_result, "travel": travel.as_dict()},
                               next_hints=["让模型接管从当前位置继续，或换一个更近的锚点"])

    # 5) talk to whatever is at the quest coordinate
    talk_result = None
    if bool(args.get("talk", True)):
        talk_result = _skill_dialog_auto(runtime, args)
        steps.append({"action": "dialog.auto", "ok": talk_result.ok, "summary": talk_result.summary,
                      "error": talk_result.error, "steps": (talk_result.data or {}).get("steps")})
        if not talk_result.ok:
            return SkillResult(False, tool,
                               f"已到达委托点附近（{walk_result.get('distance') if walk_result else '-'}），"
                               f"但未能进入对话：{talk_result.summary}",
                               error=talk_result.error or "talk_failed",
                               data={"steps": steps, "target": target, "anchor": anchor,
                                     "walk": walk_result, "talk": talk_result.as_dict()},
                               next_hints=talk_result.next_hints)

    summary = (f"已传送到 {anchor.get('name')}（{anchor.get('areas')}）并走到委托点 "
               f"({float(target['x']):.0f}, {float(target['y']):.0f})"
               + (f"，距离 {walk_result.get('distance')}m" if walk_result else "")
               + ("，并完成了一次对话推进" if talk_result and talk_result.ok else ""))
    return SkillResult(True, tool, summary, data={
        "target": target, "anchor": anchor, "walk": walk_result,
        "talk": talk_result.as_dict() if talk_result else None, "steps": steps,
    })


def run_daily_skill(runtime, tool: str, args: dict) -> SkillResult:
    if tool == "quest.marker":
        return _skill_quest_marker(runtime, args)
    if tool == "nav.walk":
        return _skill_nav_walk(runtime, args)
    if tool == "dialog.auto":
        return _skill_dialog_auto(runtime, args)
    if tool == "daily.assist":
        return _skill_daily_assist(runtime, args)
    return SkillResult(False, tool, f"未知辅助技能：{tool}", error="unknown_skill")
