# -*- coding: utf-8 -*-
"""Map skills: ``map.position`` and ``map.travel`` (stage 3 M0/M1).

``map.position``
    Take a main-UI frame, ask the sidecar ``/map/position`` for a SIFT minimap
    fix and report the world coordinate plus the nearest teleport point.

``map.travel``
    Teleport to a target by world coordinates resolved from the sidecar's
    teleport point table (``/map/points``), so anchors that are outside the
    current screen view can be reached:

    1. open the big map (reuse the stage-1 overlay handling),
    2. zoom out to a wide travel ratio (pins are hidden when far zoomed out,
       which is fine while panning),
    3. loop: ``/map/plan_route`` locates the visible map rectangle with SIFT
       and projects the target to screen pixels; drag toward the centre until
       the target sits near the middle of the screen,
    4. zoom back in to the pin-display range (slider ratio ~0.335) and
       fine-adjust until the target is in the click-safe rectangle,
    5. click the pin, verify the right-hand panel breadcrumb/title against the
       target, click 传送 (OCR or ``go_teleport`` template), wait for the map
       to close,
    6. verify the landing with ``/map/position`` (distance to the anchor's
       teleport landing coordinate <= ``verify_radius``, default 200).

``map.teleport`` (stage 1) keeps its visible-pin flow and falls back to this
module when no visible pin matches and the sidecar advertises the map
capabilities.  Tests without those capabilities keep the old behaviour.
"""
from __future__ import annotations

import math

from lumine2_client.env.ui_skills import (
    CATEGORY_LABELS, SkillError, SkillResult, _field_point, _text_field,
    breadcrumb_matches,
)

MAP_CAPABILITIES = ("map.position", "map.points", "map.plan_route")
# The big-map slider readout is ``zoom_ratio`` = (slider_y - top) / (bottom - top):
# small ratio = zoomed in, large ratio = zoomed out (measured live on klvf-16:
# ratio 0.14 -> ~820 world units across the screen, ratio 0.345 -> ~2000).
# Teleport pins stayed visible at 0.14 and 0.345; the widest travel view is
# reached near the bottom of the track, and clicking is done back around 0.33.
TRAVEL_ZOOM_RATIO_DEFAULT = 0.90   # wide view while panning
CLICK_ZOOM_RATIO_DEFAULT = 0.33    # pin-display zoom for the final click
ZOOM_TOLERANCE = 0.025
ZOOM_SETTLE_WAIT = 0.45
ZOOM_MAX_ROUNDS = 8
DRAG_SETTLE_WAIT = 0.62
CENTER_TOLERANCE = (170.0, 130.0)
FINE_TOLERANCE = (36.0, 32.0)  # click-stage centring tolerance at 1920x1080 (pin hit box is ~30-40px)
MAX_DRAGS_DEFAULT = 18
MAX_DRAGS_CAP = 40
MAX_FINE_ADJUST = 4
PAN_EFFICIENCY = 0.81  # measured: a D px drag pans the live map by ~0.81*D px
VERIFY_RADIUS_DEFAULT = 200.0
VERIFY_TIMEOUT = 9.0
LEAVE_MAP_TIMEOUT = 12.0


# ── capability helpers ─────────────────────────────────────────────────────

def map_travel_supported(runtime) -> bool:
    """Soft check: does the sidecar expose the stage-3 map endpoints?"""
    remote = getattr(runtime, "remote", None)
    if remote is None:
        return False
    for method in ("map_position", "map_points", "map_plan_route"):
        if not hasattr(remote, method):
            return False
    health_fn = getattr(remote, "health", None)
    if callable(health_fn):
        try:
            health = health_fn()
        except Exception:  # noqa: BLE001 - probe is best effort
            health = None
        if isinstance(health, dict) and health.get("capabilities") is not None:
            have = {str(cap) for cap in (health.get("capabilities") or [])}
            if any(cap not in have for cap in MAP_CAPABILITIES):
                return False
    return True


_METHOD_FOR_CAP = {
    "map.position": "map_position",
    "map.points": "map_points",
    "map.plan_route": "map_plan_route",
}


def _missing_caps(runtime, needed) -> list[str]:
    remote = getattr(runtime, "remote", None)
    missing = []
    for cap in needed:
        if remote is None or not hasattr(remote, _METHOD_FOR_CAP.get(cap, cap)):
            missing.append(cap)
    health_fn = getattr(remote, "health", None) if remote is not None else None
    if not missing and callable(health_fn):
        try:
            health = health_fn()
        except Exception:  # noqa: BLE001 - capability probe is best effort
            health = None
        if isinstance(health, dict) and health.get("capabilities") is not None:
            have = {str(cap) for cap in (health.get("capabilities") or [])}
            missing = [cap for cap in needed if cap not in have]
    return missing


def _require_map_caps(runtime, needed=MAP_CAPABILITIES):
    missing = _missing_caps(runtime, needed)
    if missing:
        raise SkillError(
            "unsupported_capability",
            f"sidecar 不支持地图定位/寻路能力：{'、'.join(missing)}（/map/position、/map/points、/map/plan_route）",
            hints=["升级并重启 8010 sidecar，或关闭 LUMINE_UI_TOOLS 回退旧模式"],
        )


def _float_arg(args: dict, key: str, default: float, low: float | None = None,
               high: float | None = None) -> float:
    try:
        value = float(args.get(key, default))
    except (TypeError, ValueError):
        value = float(default)
    if low is not None:
        value = max(float(low), value)
    if high is not None:
        value = min(float(high), value)
    return value


def _int_arg(args: dict, key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(args.get(key, default))
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def _zoom_ratio(obs: dict):
    info = (obs or {}).get("map") if isinstance((obs or {}).get("map"), dict) else {}
    value = info.get("zoom_ratio")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _anchor_label(point: dict) -> str:
    country = str(point.get("country") or "")
    areas = [str(a) for a in (point.get("areas") or []) if a]
    place = "·".join([part for part in [country, *areas] if part])
    name = str(point.get("name") or "")
    if place and name:
        return f"{name}（{place}）"
    return name or place or "(未知点位)"


def _describe_landmark(point: dict) -> str:
    country = str(point.get("country") or "")
    areas = [str(a) for a in (point.get("areas") or []) if a]
    place = "·".join([part for part in [country, *areas] if part])
    name = str(point.get("name") or "")
    return f"{name}（{place}）" if place else name


def _call_points(runtime, *, query=None, kind=None, region=None, near=None,
                 radius=None, limit=None) -> list[dict]:
    kwargs = {}
    if query is not None:
        kwargs["query"] = query
    if kind is not None:
        kwargs["kind"] = kind
    if region is not None:
        kwargs["region"] = region
    if near is not None:
        kwargs["near"] = [float(near[0]), float(near[1])]
    if radius is not None:
        kwargs["radius"] = float(radius)
    if limit is not None:
        kwargs["limit"] = int(limit)
    data = runtime._call_remote("map_points", **kwargs)
    points = data.get("points") if isinstance(data, dict) else None
    return [item for item in (points or []) if isinstance(item, dict)]


def _locate_position(runtime, frame=None):
    frame = runtime.capture() if frame is None else frame
    data = runtime._call_remote("map_position", frame)
    position = data.get("position") if isinstance(data, dict) else None
    return position if isinstance(position, dict) else None


# ── map.position ───────────────────────────────────────────────────────────

def _skill_position(runtime, args: dict) -> SkillResult:
    tool = "map.position"
    _require_map_caps(runtime, needed=("map.position",))
    frame = runtime.capture()
    position = _locate_position(runtime, frame)
    if position is None:
        runtime.wait(0.5)
        position = _locate_position(runtime, runtime.capture())
    if position is None:
        return SkillResult(
            False, tool, "未能在小地图中定位当前位置（SIFT 匹配失败或当前不在主界面）",
            error="position_not_found",
            data={"position": None},
            next_hints=["确认当前在主界面（非黑屏/加载/菜单/大地图）；大地图界面不支持小地图定位"],
        )
    nearest: list[dict] = []
    try:
        nearest = _call_points(runtime, near=[position["x"], position["y"]],
                               radius=_float_arg(args, "near_radius", 300.0, 10.0, 2000.0), limit=3)
    except SkillError:
        nearest = []
    summary = f"当前位置：({position['x']:.0f}, {position['y']:.0f})"
    if nearest:
        summary += f"，最近传送点：{_describe_landmark(nearest[0])}（距离 {float(nearest[0].get('distance', 0)):.0f}）"
    data = {
        "position": position,
        "nearest": nearest[:3],
        "inliers": position.get("inliers"),
        "confidence": position.get("confidence"),
    }
    return SkillResult(True, tool, summary, data=data)


# ── map.travel ─────────────────────────────────────────────────────────────

def _travel_kind(runtime, args: dict, target: str):
    explicit = args.get("kind")
    if explicit:
        return explicit
    classes = args.get("classes")
    if isinstance(classes, (list, tuple)) and classes:
        return [str(item) for item in classes]
    if not target:
        return None
    return runtime._marker_classes(args, target)


def _resolve_target(runtime, args: dict, target: str, region: str | None):
    """Resolve the target to a teleport point (or explicit x/y)."""
    if args.get("x") is not None and args.get("y") is not None:
        try:
            x, y = float(args["x"]), float(args["y"])
        except (TypeError, ValueError):
            x = y = None
        if x is not None:
            candidate = {
                "x": x, "y": y, "name": target or "(坐标)",
                "country": "", "areas": [], "type": "Coordinate",
                "id": None, "tran_x": x, "tran_y": y,
            }
            # enrich with the nearest known point so the panel check can match its breadcrumb
            try:
                near = _call_points(runtime, near=[x, y], radius=120.0, limit=1)
            except SkillError:
                near = []
            if near:
                top = near[0]
                candidate.update({
                    "id": top.get("id"), "type": top.get("type"),
                    "name": top.get("name") or candidate["name"],
                    "country": top.get("country") or "",
                    "areas": list(top.get("areas") or []),
                    "point_x": top.get("x"), "point_y": top.get("y"),
                })
                if top.get("tran_x") is not None and top.get("tran_y") is not None:
                    candidate["tran_x"] = top["tran_x"]
                    candidate["tran_y"] = top["tran_y"]
            return candidate, []
    if not target:
        return None, []
    kind = _travel_kind(runtime, args, target)
    candidates = _call_points(runtime, query=target, kind=kind, region=region or None, limit=6)
    if not candidates and kind:
        candidates = _call_points(runtime, query=target, region=region or None, limit=6)
    return (candidates[0] if candidates else None), candidates


def _panel_matches(candidate: dict, target: str, region: str | None, title: str, crumb: str):
    """Check whether the right-hand pin panel belongs to the requested target."""
    ok, score = breadcrumb_matches(target or str(candidate.get("name") or ""), region, crumb or "")
    if ok:
        return True, score
    # target may be an area/country from the point table
    probe_fields = [candidate.get("country", "")] + list(candidate.get("areas") or [])
    for field in probe_fields:
        if not field:
            continue
        field_ok, field_score = breadcrumb_matches(str(field), None, crumb or "")
        if field_ok:
            return True, field_score
    if title and candidate.get("name"):
        from lumine2_client.env.ui_names import name_matches

        title_ok, title_score = name_matches(str(candidate["name"]), title)
        if title_ok:
            if not crumb:
                return True, title_score
            for field in probe_fields:
                if field and breadcrumb_matches(str(field), None, crumb)[0]:
                    return True, min(1.0, title_score)
            # a specific named target matched by title alone is enough for statues
            if target and breadcrumb_matches(target, None, title)[0]:
                return True, title_score
    return False, score


def _adjust_zoom(runtime, frame, obs, target_ratio: float, steps: list[dict], *,
                 tolerance: float = ZOOM_TOLERANCE, max_rounds: int = ZOOM_MAX_ROUNDS):
    """Closed-loop wheel zoom until the slider ratio is within tolerance of target."""
    ratio = _zoom_ratio(obs)
    if ratio is None:
        steps.append({"action": "zoom", "skipped": "zoom_ratio_unavailable"})
        return frame, obs
    if abs(ratio - target_ratio) <= tolerance:
        steps.append({"action": "zoom", "noop": True, "ratio": round(ratio, 3),
                      "target": round(target_ratio, 3)})
        return frame, obs
    width, height = runtime.last_frame_size
    try:
        runtime.move_cursor((int(width * 0.5), int(height * 0.5)))
    except SkillError:
        pass
    sign = 0            # wheel sign that increases the slider ratio
    per_notch = None    # ratio delta per single wheel notch
    for _round in range(max_rounds):
        runtime._check_deadline()
        diff = target_ratio - ratio
        if abs(diff) <= tolerance:
            break
        if sign == 0:
            probe = 3
            direction = 1 if diff > 0 else -1
            runtime.scroll(direction * probe)
            runtime.wait(ZOOM_SETTLE_WAIT)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            new_ratio = _zoom_ratio(obs)
            if new_ratio is None:
                steps.append({"action": "zoom", "error": "zoom_ratio_unavailable_after_scroll"})
                break
            delta = new_ratio - ratio
            steps.append({"action": "zoom_probe", "notches": direction * probe,
                          "before": round(ratio, 4), "after": round(new_ratio, 4),
                          "delta": round(delta, 4)})
            ratio = new_ratio
            if abs(delta) < 0.004:
                direction = -direction
                runtime.scroll(direction * probe)
                runtime.wait(ZOOM_SETTLE_WAIT)
                frame = runtime.capture()
                obs = runtime._observe_state(frame)
                new_ratio = _zoom_ratio(obs)
                if new_ratio is None:
                    break
                delta = new_ratio - ratio
                steps.append({"action": "zoom_probe", "notches": direction * probe,
                              "before": round(ratio, 4), "after": round(new_ratio, 4),
                              "delta": round(delta, 4)})
                ratio = new_ratio
                if abs(delta) < 0.004:
                    steps.append({"action": "zoom", "error": "wheel_no_effect"})
                    break
            per_notch = abs(delta) / probe
            sign = direction if delta > 0 else -direction
            continue
        diff = target_ratio - ratio
        need = int(round(abs(diff) / max(per_notch or 0.017, 1e-4)))
        need = max(1, min(need, 24))
        notches = sign * need if diff > 0 else -sign * need
        runtime.scroll(notches)
        runtime.wait(ZOOM_SETTLE_WAIT)
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
        new_ratio = _zoom_ratio(obs)
        steps.append({"action": "zoom", "notches": notches, "before": round(ratio, 4),
                      "after": round(new_ratio, 4) if new_ratio is not None else None,
                      "target": round(target_ratio, 3)})
        if new_ratio is None:
            break
        if abs(new_ratio - ratio) < 0.004:
            # slider limit reached (or wheel ignored): stop instead of re-sending
            steps.append({"action": "zoom", "stop": "ratio_unchanged", "ratio": round(new_ratio, 4)})
            ratio = new_ratio
            break
        ratio = new_ratio
    ratio_after = _zoom_ratio(obs)
    steps.append({"action": "zoom_done", "ratio": round(ratio_after, 4) if ratio_after is not None else None,
                  "target": round(target_ratio, 3)})
    return frame, obs


def _verify_landing(runtime, *, anchor=None, radius: float = VERIFY_RADIUS_DEFAULT,
                    steps: list[dict] | None = None, timeout: float = VERIFY_TIMEOUT) -> dict:
    """Poll ``/map/position`` after a teleport and compare with the landing coordinate."""
    steps = steps if steps is not None else []
    started = runtime._now()
    position = None
    attempts = 0
    while runtime._now() - started < timeout:
        runtime._check_deadline()
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
        attempts += 1
        if runtime._category(obs) == "main":
            try:
                position = _locate_position(runtime, frame)
            except SkillError as exc:
                steps.append({"action": "verify_position", "error": exc.code,
                              "message": exc.message, "verified": False})
                return {"verified": False, "position": None, "nearest": [], "distance": None,
                        "reason": exc.code}
            if position is not None:
                break
        runtime.wait(0.45)
    if position is None:
        steps.append({"action": "verify_position", "attempts": attempts, "position": None,
                      "verified": False, "reason": "position_not_found"})
        return {"verified": False, "position": None, "nearest": [], "distance": None,
                "reason": "position_not_found"}
    nearest: list[dict] = []
    try:
        nearest = _call_points(runtime, near=[position["x"], position["y"]],
                               radius=radius, limit=3)
    except SkillError:
        nearest = []
    distance = None
    if isinstance(anchor, dict):
        ax = anchor.get("tran_x", anchor.get("x"))
        ay = anchor.get("tran_y", anchor.get("y"))
        if ax is not None and ay is not None:
            distance = math.hypot(float(position["x"]) - float(ax), float(position["y"]) - float(ay))
    if distance is not None:
        verified = bool(distance <= float(radius))
        reason = "ok" if verified else "too_far"
    elif nearest:
        verified = True
        distance = float(nearest[0].get("distance", 0.0))
        reason = "ok"
    else:
        verified = False
        reason = "no_landmark_within_radius"
    step = {
        "action": "verify_position",
        "attempts": attempts,
        "position": [round(float(position["x"]), 1), round(float(position["y"]), 1)],
        "inliers": position.get("inliers"),
        "confidence": position.get("confidence"),
        "distance": round(float(distance), 1) if distance is not None else None,
        "radius": float(radius),
        "verified": verified,
        "reason": reason,
    }
    if nearest:
        top = nearest[0]
        step["nearest"] = {"id": top.get("id"), "type": top.get("type"), "name": top.get("name"),
                           "country": top.get("country"), "areas": top.get("areas"),
                           "distance": top.get("distance")}
    steps.append(step)
    return {"verified": verified, "position": position, "nearest": nearest,
            "distance": distance, "reason": reason, "attempts": attempts}


def _confirm_and_leave(runtime, frame, obs, panel: dict, steps: list[dict]):
    """Click the teleport confirm button and wait until the map closes.

    Returns ``(left_obs, last_category, last_frame, confirm_plan)``; ``left_obs``
    is None when the map never closed within the timeout.
    """
    frame_size = runtime._frame_size(frame, obs)
    confirm_plan = None
    confirm = panel.get("confirm") if isinstance(panel, dict) else None
    if isinstance(confirm, dict) and _field_point(confirm) is not None:
        confirm_plan = {"point": _field_point(confirm), "bbox": confirm.get("bbox"), "source": "ocr"}
    else:
        try:
            plan = runtime.find_template_plan(frame, "go_teleport")
        except SkillError:
            plan = None
        if isinstance(plan, dict):
            confirm_plan = {"point": [int(plan["point"][0]), int(plan["point"][1])],
                            "bbox": plan.get("bbox"), "source": "template:go_teleport"}
    if confirm_plan is None:
        return None, "big_map", frame, None
    click_result = runtime.click_point(confirm_plan["point"], frame_size=frame_size,
                                       bbox=confirm_plan.get("bbox"), reference=frame)
    if isinstance(click_result, dict) and click_result.get("skipped"):
        click_result = runtime.click_point(confirm_plan["point"], frame_size=frame_size)
    steps.append({"action": "confirm_teleport", "point": confirm_plan["point"],
                  "source": confirm_plan["source"]})
    leave_deadline = min(runtime._deadline if runtime._deadline is not None else float("inf"),
                         runtime._now() + LEAVE_MAP_TIMEOUT)
    left_obs = None
    last_category = "big_map"
    last_frame = frame
    while True:
        runtime._check_stop()
        probe = runtime.capture()
        probe_obs = runtime._observe_state(probe)
        last_category = runtime._category(probe_obs)
        probe_flags = runtime._flags(probe_obs)
        last_frame = probe
        still_map = last_category == "big_map" or bool(probe_flags.get("in_big_map"))
        if last_category == "main" or (not still_map and not probe_flags.get("closable")):
            left_obs = probe_obs
            break
        if runtime._now() >= leave_deadline:
            break
        runtime.wait(0.4)
    return left_obs, last_category, last_frame, confirm_plan


def _ensure_big_map(runtime, steps: list[dict], tool: str):
    """Bring the game to the plain big map.  Returns (frame, obs, error_result)."""
    frame = runtime.wait_stable(timeout=0.6, interval=0.15, first_delay=0.0)
    obs = runtime._observe_state(frame)
    category = runtime._category(obs)
    flags = runtime._flags(obs)
    if category == "talk":
        return frame, obs, SkillResult(False, tool, "当前在对话中，无法打开地图", error="in_talk",
                                       data={"steps": steps},
                                       next_hints=["先结束对话（按空格/点击跳过），再调用 map.travel"])
    if category in ("bag", "menu"):
        frame, obs = runtime._close_overlays_for_map(frame, obs, steps)
        category = runtime._category(obs)
        if category == "talk":
            return frame, obs, SkillResult(False, tool, "关闭覆盖界面后进入了对话，已停止",
                                           error="in_talk", data={"steps": steps})
    if category == "main":
        opened = False
        for attempt in range(2):
            runtime._check_deadline()
            steps.append({"action": "key:m", "reason": "open_map", "attempt": attempt + 1})
            runtime.press("m")
            runtime.wait(0.7)
            frame, obs = runtime._wait_for_category(("big_map",), timeout=2.5)
            if runtime._category(obs) == "big_map":
                opened = True
                break
        if not opened:
            return frame, obs, SkillResult(False, tool, "按下 M 后未检测到大地图界面",
                                           error="map_not_open", data={"steps": steps},
                                           next_hints=["确认游戏窗口在前台且当前没有阻塞对话"])
    elif category != "big_map":
        return frame, obs, SkillResult(
            False, tool, f"当前界面为{CATEGORY_LABELS.get(category, category)}，无法开始地图寻址",
            error="ui_state_unknown", data={"category": category, "steps": steps},
            next_hints=["可先调用 ui.return_main，或手动打开地图后重试"])
    # make sure the pin detail panel is closed (it blocks dragging / zoom reads)
    if runtime._panel_open(category, runtime._flags(obs)):
        obs_full = runtime.observe(frame, want=("state", "panel"), include_map=True)
        close_step = runtime._close_panel(frame, runtime._frame_size(frame, obs_full),
                                          obs_full.get("panel") or {})
        steps.append({"action": "close_panel", **close_step})
        runtime.wait(0.45)
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
    return frame, obs, None


def _open_travel(runtime, args: dict, target: str, region: str | None, *,
                 tool: str, steps: list[dict]):
    """Open the big map and resolve the target point.  Returns (frame, obs, candidate, error)."""
    candidate, candidates = _resolve_target(runtime, args, target, region)
    if candidate is None:
        return None, None, None, SkillResult(
            False, tool,
            f"传送点表中没有与「{target}」匹配的点位（无法确定目标坐标）",
            error="target_not_in_map_points",
            data={"target": target, "region": region, "candidates": candidates[:3], "steps": steps},
            next_hints=["换用更完整的地区名（如 凝露镇 / 望舒客栈 / 地中之盐），或直接给出 x/y 坐标"],
        )
    if runtime.dry_run:
        return None, None, candidate, None
    frame, obs, error = _ensure_big_map(runtime, steps, tool)
    if error is not None:
        error.data = {**(error.data or {}), "target": target, "anchor": candidate}
        return None, None, candidate, error
    return frame, obs, candidate, None


# ── panel / overlay helpers for the pin click ──────────────────────────────

MARKER_PANEL_HINTS = ("总标记", "更改标记名称")
MAP_FEATURE_WORDS = ("传送锚点", "七天神像", "冒险家协会", "炼金", "合成台", "铁匠",
                     "声望", "纪念品", "凯瑟琳", "传送门", "秘境", "深境螺旋", "征讨")
KIND_WORDS = {"TeleportWaypoint": ("传送锚点",), "Goddess": ("七天神像",)}


def _norm_text(value) -> str:
    return "".join(ch for ch in str(value or "") if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _obs_texts(obs) -> list[dict]:
    out = []
    for item in ((obs or {}).get("texts") or []):
        if isinstance(item, dict) and item.get("bbox") and item.get("text"):
            out.append(item)
    return out


def _marker_panel_open(obs) -> bool:
    """Custom-pin palette: clicking a player pin opens 「标记」 with 确认."""
    joined = "".join(_norm_text(t.get("text")) for t in _obs_texts(obs))
    if not joined:
        return False
    if any(_norm_text(hint) in joined for hint in MARKER_PANEL_HINTS):
        return True
    return "标记" in joined and "确认" in joined and "追踪" not in joined


def _chooser_option_rows(obs, frame_size):
    """Rows of the vertical list shown when several map icons overlap."""
    fw, fh = frame_size
    rows = []
    for item in _obs_texts(obs):
        label = _norm_text(item.get("text"))
        if not any(word in label for word in MAP_FEATURE_WORDS) or len(label) > 14:
            continue
        b = item["bbox"]
        cx, cy = (float(b[0]) + float(b[2])) / 2.0, (float(b[1]) + float(b[3])) / 2.0
        if cy < fh * 0.05 or cy > fh * 0.95:
            continue
        rows.append({"text": str(item.get("text")), "label": label,
                     "point": [cx, cy], "bbox": b})
    return rows


def _skill_travel(runtime, args: dict, *, steps: list[dict] | None = None,
                  tool: str = "map.travel", fallback_from: str | None = None) -> SkillResult:
    _require_map_caps(runtime)
    target = str(args.get("target") or "").strip()
    region = str(args.get("region") or "").strip() or None
    steps = list(steps) if steps else []
    if not target and not (args.get("x") is not None and args.get("y") is not None):
        return SkillResult(False, tool, "缺少目标名称 target",
                           error="missing_target",
                           next_hints=['调用示例：<ui_call name="map.travel">{"target":"凝露镇","kind":"statue"}</ui_call>'])

    max_drags = _int_arg(args, "max_drags", MAX_DRAGS_DEFAULT, 1, MAX_DRAGS_CAP)
    travel_ratio = _float_arg(args, "travel_ratio", TRAVEL_ZOOM_RATIO_DEFAULT, 0.40, 1.0)
    click_ratio = _float_arg(args, "click_ratio", CLICK_ZOOM_RATIO_DEFAULT, 0.08, 0.45)
    verify_radius = _float_arg(args, "verify_radius", VERIFY_RADIUS_DEFAULT, 20.0, 2000.0)
    adjust_zoom = bool(args.get("adjust_zoom", True))
    verify_enabled = bool(args.get("verify", True))

    frame, obs, candidate, error = _open_travel(runtime, args, target, region, tool=tool, steps=steps)
    if error is not None:
        return error
    label = _anchor_label(candidate)
    if runtime.dry_run:
        steps.append({"action": "travel_preview", "anchor": {"id": candidate.get("id"),
                                                             "type": candidate.get("type"),
                                                             "name": candidate.get("name"),
                                                             "country": candidate.get("country"),
                                                             "areas": candidate.get("areas"),
                                                             "x": candidate.get("x"), "y": candidate.get("y")}})
        return SkillResult(True, tool,
                           f"演练：将前往 {label}（坐标 {float(candidate['x']):.0f}, {float(candidate['y']):.0f}），"
                           "自动缩放/拖动地图、点选锚点并传送",
                           data={"dry_run": True, "target": target, "anchor": candidate, "steps": steps})

    # ── 1) zoom out to the travel ratio ────────────────────────────────
    if adjust_zoom:
        frame, obs = _adjust_zoom(runtime, frame, obs, travel_ratio, steps)
        frame = runtime.wait_stable(timeout=0.6, interval=0.15)
        obs = runtime._observe_state(frame)
        if runtime._category(obs) != "big_map":
            return SkillResult(False, tool,
                               f"缩放后界面不再是大地图（{CATEGORY_LABELS.get(runtime._category(obs), runtime._category(obs))}）",
                               error="map_lost", data={"target": target, "anchor": candidate, "steps": steps})

    # ── 2) pan loop until the target sits near the screen centre ───────
    # ``hint`` is dead-reckoning state: the sidecar's SIFT cannot locate frames
    # that are mostly unexplored starry fog, so we carry the last SIFT fix
    # forward with the known drag vectors / zoom ratio change.
    hint_state = {"center_image": None, "scale_per_ratio": None, "last_scale": None}

    def _ratio_now():
        return _zoom_ratio(obs)

    def note_view(plan):
        view = plan.get("view") if isinstance(plan.get("view"), dict) else {}
        if plan.get("located") and plan.get("located_via") != "hint":
            center = view.get("center_image")
            scale = view.get("scale")
            if isinstance(center, (list, tuple)) and len(center) == 2 and scale:
                hint_state["center_image"] = [float(center[0]), float(center[1])]
                hint_state["last_scale"] = float(scale)
                ratio = _ratio_now()
                hint_state["scale_per_ratio"] = (float(scale) / ratio) if (ratio and ratio > 0.03) else None

    def apply_drag_hint(drag):
        center = hint_state["center_image"]
        if center is None:
            return
        from_pt, to_pt = drag.get("from"), drag.get("to")
        if isinstance(from_pt, (list, tuple)) and isinstance(to_pt, (list, tuple)):
            # runtime.drag() sends integer frame pixels; use the same delta the game sees
            dx = int(round(float(to_pt[0]))) - int(round(float(from_pt[0])))
            dy = int(round(float(to_pt[1]))) - int(round(float(from_pt[1])))
        else:
            dx = float(drag.get("dx") or 0.0)
            dy = float(drag.get("dy") or 0.0)
        scale = hint_state["last_scale"]
        if not scale:
            return
        center[0] -= dx * PAN_EFFICIENCY * scale
        center[1] -= dy * PAN_EFFICIENCY * scale

    def hint_payload():
        center = hint_state["center_image"]
        if center is None:
            return None
        ratio = _ratio_now()
        if hint_state.get("scale_per_ratio") and ratio:
            hint_state["last_scale"] = hint_state["scale_per_ratio"] * ratio
        scale = hint_state["last_scale"]
        if not scale:
            return None
        return {"center_image": [round(center[0], 2), round(center[1], 2)],
                "scale": round(float(scale), 5)}

    def plan_at_target():
        return runtime._call_remote("map_plan_route", frame,
                                    {"x": float(candidate["x"]), "y": float(candidate["y"]),
                                     "name": str(candidate.get("name") or "")},
                                    hint=hint_payload())

    frame_size = runtime._frame_size(frame, obs)
    tol_x = CENTER_TOLERANCE[0] * frame_size[0] / 1920.0
    tol_y = CENTER_TOLERANCE[1] * frame_size[1] / 1080.0
    drags = 0
    locate_failures = 0
    centered = False
    while drags < max_drags:
        runtime._check_deadline()
        plan = plan_at_target()
        if not plan.get("located"):
            locate_failures += 1
            steps.append({"action": "plan_route", "located": False, "attempt": locate_failures})
            if locate_failures <= 2:
                runtime.wait(0.5)
                frame = runtime.capture()
                obs = runtime._observe_state(frame)
                frame_size = runtime._frame_size(frame, obs)
                continue
            return SkillResult(False, tool, "无法在当前大地图上定位视野（SIFT 匹配失败且无推算参照）",
                               error="map_locate_failed",
                               data={"target": target, "anchor": candidate, "drags": drags, "steps": steps},
                               next_hints=["确认游戏大地图未被弹窗/面板遮挡；可先 ui.observe 查看界面"])
        locate_failures = 0
        note_view(plan)
        screen = plan.get("screen") or [0.0, 0.0]
        offset = plan.get("screen_offset") or [screen[0] - frame_size[0] / 2.0,
                                               screen[1] - frame_size[1] / 2.0]
        steps.append({"action": "plan_route", "located": True, "via": plan.get("located_via"),
                      "screen": screen, "offset": offset, "plan_action": plan.get("action"),
                      "in_view": plan.get("in_view"), "zoom_ratio": _zoom_ratio(obs)})
        if abs(float(offset[0])) <= tol_x and abs(float(offset[1])) <= tol_y:
            centered = True
            break
        drag = plan.get("drag") or {}
        drag_from, drag_to = drag.get("from"), drag.get("to")
        if not (isinstance(drag_from, (list, tuple)) and isinstance(drag_to, (list, tuple))):
            return SkillResult(False, tool, "寻路计划缺少拖拽信息", error="plan_invalid",
                               data={"target": target, "anchor": candidate, "drags": drags, "steps": steps})
        runtime.drag(drag_from, drag_to, frame_size=frame_size)
        apply_drag_hint(drag)
        drags += 1
        steps.append({"action": "drag", "from": [round(float(drag_from[0]), 1), round(float(drag_from[1]), 1)],
                      "to": [round(float(drag_to[0]), 1), round(float(drag_to[1]), 1)],
                      "dx": drag.get("dx"), "dy": drag.get("dy")})
        runtime.wait(DRAG_SETTLE_WAIT)
        frame = runtime.capture()
        obs = runtime._observe_state(frame)
        category = runtime._category(obs)
        if category != "big_map":
            return SkillResult(False, tool,
                               f"拖动地图后界面变为{CATEGORY_LABELS.get(category, category)}，已停止",
                               error="map_lost", data={"target": target, "anchor": candidate,
                                                       "drags": drags, "steps": steps})
        frame_size = runtime._frame_size(frame, obs)
        if drags >= max_drags:
            break
    if not centered:
        # not fatal yet: at click zoom the target may still be inside the click area
        steps.append({"action": "pan_incomplete", "drags": drags})

    # ── 3) zoom in to the pin-display ratio ────────────────────────────
    if adjust_zoom:
        frame, obs = _adjust_zoom(runtime, frame, obs, click_ratio, steps)
        runtime.wait(0.25)
        frame = runtime.wait_stable(timeout=0.7, interval=0.15)
        obs = runtime._observe_state(frame)
        if runtime._category(obs) != "big_map":
            return SkillResult(False, tool,
                               f"缩放后界面不再是大地图（{CATEGORY_LABELS.get(runtime._category(obs), runtime._category(obs))}）",
                               error="map_lost", data={"target": target, "anchor": candidate,
                                                       "drags": drags, "steps": steps})
    frame_size = runtime._frame_size(frame, obs)

    # ── 4) fine adjust + click the pin ─────────────────────────────────
    # At the click zoom we want the target within the pin hit box (~±36px),
    # tighter than the tour-zoom centring tolerance, so keep dragging until
    # the projected offset is inside the fine tolerance before clicking.
    click_point = None
    click_via = None
    fine_adjusts = 0
    for _attempt in range(MAX_FINE_ADJUST + 2):
        runtime._check_deadline()
        plan = plan_at_target()
        if not plan.get("located"):
            runtime.wait(0.4)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            frame_size = runtime._frame_size(frame, obs)
            continue
        note_view(plan)
        offset = plan.get("screen_offset")
        if not isinstance(offset, (list, tuple)) or len(offset) != 2:
            screen = plan.get("screen") or [frame_size[0] / 2.0, frame_size[1] / 2.0]
            offset = [float(screen[0]) - frame_size[0] / 2.0, float(screen[1]) - frame_size[1] / 2.0]
        tight_x = FINE_TOLERANCE[0] * frame_size[0] / 1920.0
        tight_y = FINE_TOLERANCE[1] * frame_size[1] / 1080.0
        if plan.get("action") == "click" and abs(float(offset[0])) <= tight_x and abs(float(offset[1])) <= tight_y:
            click_point = plan.get("screen")
            click_via = plan.get("located_via")
            steps.append({"action": "click_pin", "point": click_point, "via": click_via,
                          "offset": [round(float(offset[0]), 1), round(float(offset[1]), 1)],
                          "in_view": plan.get("in_view"), "centered": plan.get("centered")})
            break
        drag = plan.get("drag") or {}
        drag_from, drag_to = drag.get("from"), drag.get("to")
        if isinstance(drag_from, (list, tuple)) and isinstance(drag_to, (list, tuple)):
            if fine_adjusts >= MAX_FINE_ADJUST and plan.get("action") == "click":
                # out of fine adjustments but the pin is clickable: click where it is
                click_point = plan.get("screen")
                click_via = plan.get("located_via")
                steps.append({"action": "click_pin", "point": click_point, "via": click_via,
                              "offset": [round(float(offset[0]), 1), round(float(offset[1]), 1)],
                              "in_view": plan.get("in_view"), "centered": plan.get("centered"),
                              "note": "fine_adjust_limit"})
                break
            runtime.drag(drag_from, drag_to, frame_size=frame_size)
            apply_drag_hint(drag)
            fine_adjusts += 1
            steps.append({"action": "fine_drag", "from": [round(float(drag_from[0]), 1), round(float(drag_from[1]), 1)],
                          "to": [round(float(drag_to[0]), 1), round(float(drag_to[1]), 1)]})
            runtime.wait(DRAG_SETTLE_WAIT)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            frame_size = runtime._frame_size(frame, obs)
            if runtime._category(obs) != "big_map":
                return SkillResult(False, tool, "微调拖动后离开了大地图界面", error="map_lost",
                                   data={"target": target, "anchor": candidate, "steps": steps})
        elif plan.get("action") == "click":
            click_point = plan.get("screen")
            click_via = plan.get("located_via")
            steps.append({"action": "click_pin", "point": click_point, "via": click_via,
                          "in_view": plan.get("in_view"), "centered": plan.get("centered")})
            break
        else:
            break
    if click_point is None:
        return SkillResult(False, tool,
                           f"已移动到目标附近，但未能把「{label}」移入可点击区域",
                           error="target_not_clickable",
                           data={"target": target, "anchor": candidate, "drags": drags,
                                 "fine_adjusts": fine_adjusts, "steps": steps},
                           next_hints=["可调大 travel_ratio/click_ratio 或重试"])
    from lumine2_client.env.ui_targeting import frame_change

    base_click = [int(round(float(click_point[0]))), int(round(float(click_point[1])))]
    click_point = list(base_click)
    # One offset retry only: live 00:51 runs showed ±20 px offsets still hit
    # the overlapping custom pin, so spend at most 2 clicks before falling back
    # to the next anchor (daily.assist) instead of burning the action budget.
    offsets = ((0, 0), (0, 18))
    attempts = 0
    marker_panel_hits = 0
    chooser_hits = 0
    frame2 = frame
    obs2 = obs
    panel: dict = {}
    title = ""
    crumb = ""
    while attempts < len(offsets):
        offset = offsets[attempts]
        attempts += 1
        click_point = [int(round(base_click[0] + offset[0])), int(round(base_click[1] + offset[1]))]
        if attempts > 1:
            steps.append({"action": "retry_click_pin", "attempt": attempts,
                          "reason": "marker_panel" if marker_panel_hits else "panel_not_open",
                          "point": click_point})
        click_result = runtime.click_point(click_point, frame_size=frame_size)
        if isinstance(click_result, dict) and click_result.get("skipped"):
            steps.append({"action": "click_pin_skipped", "reason": click_result.get("reason")})
            runtime.click_point(click_point, frame_size=frame_size)
        runtime.wait(0.6)
        frame2 = runtime.capture()
        obs2 = runtime.observe(frame2, want=("state", "panel", "texts"), include_map=True)
        panel = obs2.get("panel") if isinstance(obs2.get("panel"), dict) else {}
        title = _text_field(panel.get("title"))
        crumb = _text_field(panel.get("breadcrumb"))
        if title or crumb:
            break
        if _marker_panel_open(obs2):
            # the click landed on a player-placed custom pin: the 「标记」 palette
            # opened instead of a teleport panel.  ESC cancels the palette.  On
            # the first hit zoom in a step so the overlapping pin and anchor
            # icons separate and the projected point is more precise, then retry
            # with a wider offset ring.
            marker_panel_hits += 1
            steps.append({"action": "close_marker_panel", "attempt": attempts})
            runtime.press("esc")
            runtime.wait(0.5)
            frame = runtime.capture()
            obs = runtime._observe_state(frame)
            if runtime._category(obs) != "big_map":
                break
            frame_size = runtime._frame_size(frame, obs)
            if marker_panel_hits == 1:
                runtime.scroll(4)
                runtime.wait(0.7)
                frame = runtime.wait_stable(timeout=0.7, interval=0.15)
                obs = runtime._observe_state(frame)
                if runtime._category(obs) == "big_map":
                    frame_size = runtime._frame_size(frame, obs)
                    plan2 = plan_at_target()
                    if plan2.get("located") and isinstance(plan2.get("screen"), (list, tuple)):
                        base_click = [int(round(float(plan2["screen"][0]))),
                                      int(round(float(plan2["screen"][1])))]
                        offsets = ((0, 0), (34, 0), (-34, 0), (0, 32), (0, -32))
                        attempts = 0
                        steps.append({"action": "zoom_in_for_pin", "ratio": _zoom_ratio(obs),
                                      "point": list(base_click)})
            continue
        rows = _chooser_option_rows(obs2, frame_size)
        if rows:
            # several map icons overlap: the game shows a vertical option list
            # (e.g. 传送锚点 / 冒险家协会 / 炼金); pick the row that belongs to
            # the target anchor, then the pin panel should appear.
            chooser_hits += 1
            kind_words = KIND_WORDS.get(str(candidate.get("type") or ""), ())
            pick = None
            for words in (kind_words, (str(candidate.get("name") or ""),)):
                pick = next((r for r in rows if any(w and w in r["label"] for w in words)), None)
                if pick:
                    break
            pick = pick or rows[0]
            pick_pt = [int(round(pick["point"][0])), int(round(pick["point"][1]))]
            steps.append({"action": "chooser_click", "text": pick["text"], "point": pick_pt,
                          "options": [r["text"] for r in rows[:6]]})
            runtime.click_point(pick_pt, frame_size=frame_size, bbox=pick.get("bbox"))
            runtime.wait(0.6)
            frame2 = runtime.capture()
            obs2 = runtime.observe(frame2, want=("state", "panel", "texts"), include_map=True)
            panel = obs2.get("panel") if isinstance(obs2.get("panel"), dict) else {}
            title = _text_field(panel.get("title"))
            crumb = _text_field(panel.get("breadcrumb"))
            if title or crumb:
                break
            continue
        # nothing opened: give the click one more chance only when the frame
        # did not change at all (the click may have been swallowed); if the
        # screen changed but no panel came up, do not hammer random points.
        if attempts == 1:
            change = frame_change(frame, frame2)
            if change is None or change.get("changed_fraction", 1.0) < 0.02:
                continue
            break
        break
    matched, score = _panel_matches(candidate, target, region, title, crumb)
    steps.append({"action": "panel", "title": title or None, "breadcrumb": crumb or None,
                  "matched": bool(matched), "score": round(float(score), 3),
                  "attempts": attempts, "marker_panel": marker_panel_hits,
                  "chooser": chooser_hits})
    if not title and not crumb:
        # never leave a stray overlay (marker palette / unknown panel) open: the
        # next skill or run would start on a polluted screen (live 00:58 runs
        # stalled for 60 s exactly like that).  Always re-observe before acting
        # - the palette may already have been closed by the loop above, and an
        # extra ESC on the clean map closes the map / opens the Paimon menu.
        frame2 = runtime.capture()
        obs2 = runtime._observe_state(frame2)
        cleanup: list[str] = []
        for _ in range(2):
            cat_now = runtime._category(obs2)
            if cat_now == "main":
                break
            if cat_now == "big_map" and runtime._flags(obs2).get("closable"):
                break
            if cat_now == "unknown":
                break  # caller has its own bounded unknown-screen recovery
            runtime.press("esc")
            runtime.wait(0.45)
            cleanup.append("esc")
            frame2 = runtime.capture()
            obs2 = runtime._observe_state(frame2)
        if cleanup:
            steps.append({"action": "cleanup_overlay", "keys": cleanup,
                          "category": runtime._category(obs2)})
        if marker_panel_hits:
            return SkillResult(False, tool,
                               f"已点击「{label}」位置，但点中的是自定义地图标记（弹出「标记」面板），已按 ESC 清理并离开",
                               error="pin_panel_blocked",
                               data={"target": target, "anchor": candidate, "drags": drags,
                                     "click_point": click_point, "click_via": click_via,
                                     "marker_panel_hits": marker_panel_hits, "steps": steps},
                               next_hints=["该锚点图标被自定义标记遮挡：换一个附近锚点再试"])
        if click_via == "hint":
            return SkillResult(False, tool,
                               f"已按推算坐标到达「{label}」，但该区域在大地图上仍是未解锁的星图迷雾，点击未弹出传送面板（七天神像可能尚未激活/地区未解锁）",
                               error="target_region_unexplored",
                               data={"target": target, "anchor": candidate, "drags": drags,
                                     "click_point": click_point, "click_via": click_via, "steps": steps},
                               next_hints=["该地区地图尚未解锁：需先在游戏内到达并激活该地区七天神像后再传送"])
        return SkillResult(False, tool,
                           f"已点击「{label}」位置，但未弹出传送点面板",
                           error="panel_missing",
                           data={"target": target, "anchor": candidate, "drags": drags,
                                 "click_point": click_point, "click_via": click_via,
                                 "attempts": attempts, "steps": steps},
                           next_hints=["可能点击坐标有偏差：确认地图缩放后重新定位，或改用 map.teleport 当前视野模式"])
    if not matched:
        frame2_size = runtime._frame_size(frame2, obs2)
        close_step = runtime._close_panel(frame2, frame2_size, panel)
        steps.append({"action": "close_wrong_panel", **close_step})
        return SkillResult(False, tool,
                           f"点开的面板（{crumb or title}）与「{target}」不符，已关闭面板未传送",
                           error="panel_mismatch",
                           data={"target": target, "anchor": candidate, "panel_title": title or None,
                                 "breadcrumb": crumb or None, "drags": drags, "steps": steps},
                           next_hints=["目标点位可能坐标有偏差；可放大后重试或改用名称更精确的 target"])

    left_obs, last_category, last_frame, confirm_plan = _confirm_and_leave(runtime, frame2, obs2, panel, steps)
    if confirm_plan is None:
        frame2_size = runtime._frame_size(frame2, obs2)
        close_step = runtime._close_panel(frame2, frame2_size, panel)
        steps.append({"action": "close_panel", **close_step})
        return SkillResult(False, tool, "已核对面板，但找不到「传送」确认按钮",
                           error="confirm_button_missing",
                           data={"target": target, "anchor": candidate, "breadcrumb": crumb or None,
                                 "steps": steps},
                           next_hints=["检查右侧面板是否完整显示；可 ui.observe 查看界面"])
    if left_obs is None:
        return SkillResult(False, tool,
                           f"已点击传送，但 {int(LEAVE_MAP_TIMEOUT)}s 内仍停留在地图界面（{CATEGORY_LABELS.get(last_category, last_category)}）",
                           error="teleport_timeout",
                           data={"target": target, "anchor": candidate, "breadcrumb": crumb or None,
                                 "steps": steps},
                           next_hints=["检查是否出现确认弹窗、网络延迟或点击未生效"])
    runtime.wait(0.9)

    # ── 6) landing verification with the minimap fix ──────────────────
    verify = {"verified": None, "position": None, "nearest": [], "distance": None}
    if verify_enabled:
        verify = _verify_landing(runtime, anchor=candidate, radius=verify_radius, steps=steps)
    try:
        final_frame = runtime.capture()
        final_category = runtime._category(runtime._observe_state(final_frame))
    except SkillError:
        final_category = last_category

    summary = f"已传送到 {label}"
    if verify_enabled:
        if verify.get("verified"):
            summary += f"；位置校验通过（距落点 {float(verify['distance']):.0f}）"
        else:
            reason = verify.get("reason") or "unknown"
            summary += f"；位置校验未通过（{reason}）"
    data = {
        "target": target,
        "region": region,
        "anchor": {key: candidate.get(key) for key in
                   ("id", "type", "name", "country", "areas", "x", "y", "tran_x", "tran_y")},
        "coordinates": [float(candidate["x"]), float(candidate["y"])],
        "title": title or None,
        "breadcrumb": crumb or None,
        "panel_match": {"ok": bool(matched), "score": round(float(score), 3)},
        "drags": drags,
        "fine_adjusts": fine_adjusts,
        "verified": verify.get("verified"),
        "position": verify.get("position"),
        "distance": verify.get("distance"),
        "verify_reason": verify.get("reason"),
        "final_category": final_category,
        "steps": steps,
    }
    if fallback_from:
        data["fallback_from"] = fallback_from
    return SkillResult(True, tool, summary, data=data)


def run_map_skill(runtime, tool: str, args: dict, *, steps=None, fallback_from=None) -> SkillResult:
    if tool == "map.position":
        return _skill_position(runtime, args)
    if tool == "map.travel":
        return _skill_travel(runtime, args, steps=steps, tool=tool, fallback_from=fallback_from)
    return SkillResult(False, tool, f"未知地图技能：{tool}", error="unknown_skill")
