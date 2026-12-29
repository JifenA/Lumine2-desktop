"""Deterministic client-side UI skills for Lumine2 tool calls.

The LLM only names a goal (``map.teleport(target="地中之盐")``); this module
drives the whole multi-step loop locally: screenshot -> sidecar perception RPC
-> click/key -> wait -> verify, then returns a compact ``SkillResult`` whose
``summary`` the model can repeat.  ``LUMINE_UI_DRY_RUN=1`` turns every input
into a logged no-op so a new environment can be exercised without touching the
game.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import time

from lumine2_client.env.ui_names import name_matches
from lumine2_client.env.ui_policy import ActionBudget, UiPolicy, verify_frames
from lumine2_client.env.ui_targeting import frame_change

CATEGORY_LABELS = {
    "main": "主界面",
    "big_map": "大地图",
    "bag": "背包",
    "menu": "菜单/弹窗",
    "talk": "对话中",
    "domain": "秘境中",
    "unknown": "未知界面",
}
CLOSE_TEMPLATE_PREFERENCE = ("page_close_white", "map_close_button", "close_x")
CANCEL_TEMPLATE_PREFERENCE = ("btn_black_cancel", "btn_white_cancel", "page_close_white")
GENERIC_TARGET_WORDS = {"传送锚点", "锚点", "七天神像", "神像", "秘境", "征讨领域", "传送点", "传送"}
TOOL_CATALOG = ("ui.observe", "ui.return_main", "map.teleport", "map.travel", "map.position",
                "bag.scan", "bag.count", "bag.find",
                "quest.marker", "nav.walk", "dialog.auto", "daily.assist")
# Long-running deterministic helpers get a larger wall-clock deadline than the
# default 120 s skill timeout (teleport + walking 100 m + dialogue).
SKILL_TIMEOUT_OVERRIDES = {
    "quest.marker": 90.0,
    "nav.walk": 240.0,
    "dialog.auto": 120.0,
    "daily.assist": 420.0,
}
# Orchestrator skills drive several sub-skills (track -> teleport -> retry
# anchors -> walk -> talk); the default per-skill action caps are sized for a
# single atomic flow, so give daily.assist a larger (still bounded) budget.
SKILL_BUDGET_OVERRIDES = {
    "daily.assist": {"click": 48, "key": 72, "drag": 160, "scroll": 320, "move": 200, "turn": 600},
}
MAP_VERIFY_RADIUS_DEFAULT = 200.0


@dataclass
class SkillCall:
    name: str
    args: dict = field(default_factory=dict)
    source: str = "intent"  # "intent" | "ui_call" | "cli"

    def as_dict(self) -> dict:
        return {"name": self.name, "args": dict(self.args or {}), "source": self.source}


@dataclass
class SkillResult:
    ok: bool
    tool: str
    summary: str
    data: dict | None = None
    error: str | None = None
    next_hints: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        out = {"ok": bool(self.ok), "tool": self.tool, "summary": self.summary}
        if self.data is not None:
            out["data"] = self.data
        if self.error:
            out["error"] = self.error
        if self.next_hints:
            out["next_hints"] = list(self.next_hints)
        return out


class SkillError(RuntimeError):
    """Structured failure that maps directly onto a ``SkillResult``."""

    def __init__(self, code: str, message: str | None = None, hints=None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.hints = list(hints or [])


def format_tool_result(result: SkillResult, *, max_json_chars: int = 3600) -> str:
    """Serialize a skill result as the XML-ish ``<tool_result>`` tag."""
    payload = {"summary": result.summary}
    if result.data is not None:
        payload["data"] = result.data
    if result.error:
        payload["error"] = result.error
    if result.next_hints:
        payload["next_hints"] = list(result.next_hints)
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) > max_json_chars and result.data is not None:
        payload["data"] = {"truncated": True, "keys": sorted(str(key) for key in result.data)}
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) > max_json_chars:
        payload.pop("data", None)
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)[:max_json_chars]
    return f'<tool_result name="{result.tool}" ok="{"true" if result.ok else "false"}">{text}</tool_result>'


AUTHORITATIVE_PREFIX = "以下为客户端工具实测结果，以此为准，忽略此前对界面的猜测。"


def format_tool_message(result: SkillResult, *, max_json_chars: int = 3600) -> str:
    """Tool result text injected as the single user text part on the next turn."""
    return AUTHORITATIVE_PREFIX + "\n" + format_tool_result(result, max_json_chars=max_json_chars)


def _text_field(field_value) -> str:
    if isinstance(field_value, dict):
        return str(field_value.get("text") or "")
    return str(field_value or "")


def _field_point(field_value):
    if not isinstance(field_value, dict):
        return None
    point = field_value.get("point")
    if isinstance(point, (list, tuple)) and len(point) == 2:
        return [int(point[0]), int(point[1])]
    bbox = field_value.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        return [int((bbox[0] + bbox[2]) // 2), int((bbox[1] + bbox[3]) // 2)]
    return None


def breadcrumb_matches(target: str, region: str | None, breadcrumb: str) -> tuple[bool, float]:
    """Match the target (or the region for a generic target) against the OCR breadcrumb."""
    ok, score = name_matches(target, breadcrumb)
    if ok:
        return True, score
    if region:
        region_ok, region_score = name_matches(region, breadcrumb)
        if region_ok and (target.strip() in GENERIC_TARGET_WORDS):
            return True, region_score
    return False, score


class UiSkillRuntime:
    """Local executor for the deterministic UI skills."""

    def __init__(self, game, remote, *, dry_run: bool = False, logger=print, regions=None,
                 skill_timeout: float = 120.0, sleep=None, clock=None, remote_timeout: float = 45.0,
                 policy: UiPolicy | None = None):
        self.game = game
        self.remote = remote
        self.dry_run = bool(dry_run)
        self.logger = logger if logger is not None else (lambda *args, **kwargs: None)
        self.regions = dict(regions or {})
        self.skill_timeout = float(skill_timeout)
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self.remote_timeout = float(remote_timeout)
        self.policy = policy or UiPolicy.from_env()
        self._budget = ActionBudget(self.policy)
        self._call_source = "cli"
        self.last_frame_id = None
        self.last_frame_size = (1920, 1080)
        self.actions: list[dict] = []
        self._deadline = None
        self._held_keys: set[str] = set()
        self._held_mouse: set[str] = set()

    # ── base actions ──────────────────────────────────────────────────────

    def _check_stop(self):
        event = getattr(self.game, "stop_event", None)
        if event is not None and event.is_set():
            raise KeyboardInterrupt
        check = getattr(self.game, "_check_stop", None)
        if callable(check):
            check()

    def _now(self) -> float:
        return float(self._clock())

    def _check_deadline(self):
        if self._deadline is not None and self._now() > self._deadline:
            raise SkillError("skill_timeout", f"工具执行超过 {self.skill_timeout:g}s 超时，已安全中止",
                             hints=["检查游戏画面/网络后重试，或缩小操作范围"])

    def _require_focus(self):
        focus_state = getattr(self.game, "focus_state", None)
        if not callable(focus_state):
            return True
        try:
            focused = focus_state()[0]
        except Exception as exc:
            raise SkillError("focus_lost", f"无法确认游戏窗口焦点: {exc}",
                             hints=["确认游戏窗口存在且未被关闭"]) from exc
        if not focused:
            raise SkillError("focus_lost", "游戏窗口不在前台，已停止 UI 操作",
                             hints=["切回游戏窗口后重试"])
        return True

    def capture(self, *, after_frame_id=None):
        self._check_stop()
        observe = getattr(self.game, "observe")
        try:
            out = observe(after_frame_id=after_frame_id)
        except TypeError:
            out = observe()
        if isinstance(out, tuple):
            frame = out[0]
            metadata = out[1] if len(out) > 1 and isinstance(out[1], dict) else {}
        else:
            frame, metadata = out, {}
        if frame is None:
            raise SkillError("no_frame", "未获取到游戏画面", hints=["确认游戏窗口正在渲染"])
        frame_id = metadata.get("observation_frame_id")
        if isinstance(frame_id, int):
            self.last_frame_id = frame_id if self.last_frame_id is None else max(self.last_frame_id, frame_id)
        shape = getattr(frame, "shape", None)
        if shape is not None and len(shape) >= 2:
            self.last_frame_size = (int(shape[1]), int(shape[0]))
        return frame

    def wait(self, seconds: float):
        self._check_stop()
        deadline = self._now() + max(0.0, float(seconds))
        while True:
            self._check_stop()
            self._check_deadline()
            remaining = deadline - self._now()
            if remaining <= 0:
                break
            self._sleep(min(remaining, 0.15))

    def press(self, key: str, hold_ms: int = 45):
        key_name = str(key).lower()
        self._require_focus()
        self._check_stop()
        self._budget.spend("key")
        if self.dry_run:
            record = {"dry_run": True, "key": key_name, "hold_ms": int(hold_ms)}
            self.actions.append({"type": "press", **record})
            return record
        active = set(getattr(self.game, "active_keys", ()) or ())
        if active:
            try:
                self.game._release_keys(active)
            except Exception:
                pass
        setter = getattr(self.game, "_set_key", None)

        def send(pressed: bool):
            if callable(setter):
                result = setter(key_name, pressed)
            else:
                from lumine2_client.env import windows_input as inputs

                result = inputs.set_key(key_name, pressed)
            if result is False:
                raise SkillError("input_failed", f"按键 {key_name} 注入失败")

        send(True)
        try:
            if hold_ms > 0:
                self.wait(hold_ms / 1000.0)
        finally:
            send(False)
        record = {"key": key_name, "hold_ms": int(hold_ms)}
        self.actions.append({"type": "press", **record})
        return record

    def _send_key_state(self, key_name: str, pressed: bool):
        setter = getattr(self.game, "_set_key", None)
        if callable(setter):
            result = setter(key_name, pressed)
        else:
            from lumine2_client.env import windows_input as inputs

            result = inputs.set_key(key_name, pressed)
        if result is False:
            raise SkillError("input_failed", f"按键 {key_name} 注入失败")

    def key_down(self, key: str):
        """Hold a key (used by navigation); released by ``key_up`` or run() cleanup."""
        key_name = str(key).lower()
        self._require_focus()
        self._check_stop()
        self._budget.spend("key")
        if self.dry_run:
            record = {"dry_run": True, "key": key_name, "state": "down"}
            self.actions.append({"type": "key_down", **record})
            return record
        self._send_key_state(key_name, True)
        self._held_keys.add(key_name)
        record = {"key": key_name, "state": "down"}
        self.actions.append({"type": "key_down", **record})
        return record

    def key_up(self, key: str):
        key_name = str(key).lower()
        if self.dry_run:
            self._held_keys.discard(key_name)
            return {"dry_run": True, "key": key_name, "state": "up"}
        try:
            self._send_key_state(key_name, False)
        finally:
            self._held_keys.discard(key_name)
        record = {"key": key_name, "state": "up"}
        self.actions.append({"type": "key_up", **record})
        return record

    def turn_mouse(self, dx: int, dy: int = 0):
        """Relative mouse movement (camera turn); uses the dedicated turn budget."""
        self._require_focus()
        self._check_stop()
        value_x, value_y = int(round(float(dx))), int(round(float(dy)))
        if value_x == 0 and value_y == 0:
            return {"dx": 0, "dy": 0}
        self._budget.spend("turn")
        if self.dry_run:
            record = {"dry_run": True, "dx": value_x, "dy": value_y}
            self.actions.append({"type": "turn_mouse", **record})
            return record
        turner = getattr(self.game, "ui_turn", None)
        if callable(turner):
            result = turner(value_x, value_y)
        else:
            from lumine2_client.env import windows_input as inputs

            result = inputs.move_mouse(value_x, value_y)
        if result is False or result is None:
            raise SkillError("input_failed", "鼠标转动注入失败")
        record = {"dx": value_x, "dy": value_y}
        self.actions.append({"type": "turn_mouse", **record})
        return record

    def _action_trace(self, limit: int = 40) -> dict:
        """Compact action log attached to failures for post-mortem debugging."""
        counts: dict[str, int] = {}
        for item in self.actions:
            kind = str(item.get("type") or "?")
            counts[kind] = counts.get(kind, 0) + 1
        keep = ("type", "key", "frame_point", "notches", "dx", "dy", "state", "reason", "skipped")
        tail = [{k: v for k, v in item.items() if k in keep} for item in self.actions[-limit:]]
        return {"counts": counts, "tail": tail}

    def release_held_keys(self):
        """Best-effort release of every key still held by skills on exit."""
        for key in list(self._held_keys):
            try:
                if not self.dry_run:
                    self._send_key_state(key, False)
            except Exception:  # noqa: BLE001
                pass
            self._held_keys.discard(key)

    def click_point(self, point, frame_size=None, *, bbox=None, reference=None) -> dict:
        self._require_focus()
        self._check_stop()
        if frame_size is None:
            frame_size = self.last_frame_size
        size = (int(frame_size[0]), int(frame_size[1]))
        target = list(self.policy.validate_click(point, size, bbox=bbox))
        self._budget.spend("click")
        if self.dry_run:
            record = {"dry_run": True, "frame_point": target, "frame_size": list(size)}
            self.actions.append({"type": "click", **record})
            return record
        active = set(getattr(self.game, "active_keys", ()) or ())
        if active:
            try:
                self.game._release_keys(active)
            except Exception:
                pass
        try:
            try:
                result = self.game.ui_click(target, frame_size=size, bbox=bbox, reference=reference)
            except TypeError:
                result = self.game.ui_click(target, frame_size=size)
        except Exception as exc:
            name = type(exc).__name__.lower()
            code = "focus_lost" if "focus" in name or "焦点" in str(exc) or "focus" in str(exc).lower() else "click_failed"
            raise SkillError(code, f"点击失败: {exc}",
                             hints=["确认游戏窗口在前台且输入未被拦截"]) from exc
        if result is None:
            result = {}
        self.actions.append({"type": "click", "frame_point": target,
                             "frame_size": list(size),
                             "skipped": bool(isinstance(result, dict) and result.get("skipped"))})
        return result

    def _client_rect(self):
        rect = getattr(self.game, "client_rect", None)
        if callable(rect):
            try:
                rect = rect()
            except Exception:
                rect = None
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            return tuple(int(v) for v in rect)
        hwnd = getattr(self.game, "game_hwnd", None)
        if hwnd:
            try:
                from lumine2_client.env import windows_input as inputs

                return inputs.get_client_rect_on_screen(hwnd)
            except Exception:
                return None
        return None

    def move_cursor(self, point, frame_size=None):
        """Move the mouse cursor to a frame point without clicking (hover)."""
        self._require_focus()
        self._check_stop()
        if frame_size is None:
            frame_size = self.last_frame_size
        size = (int(frame_size[0]), int(frame_size[1]))
        target = [int(point[0]), int(point[1])]
        self._budget.spend("move")
        if self.dry_run:
            record = {"dry_run": True, "frame_point": target, "frame_size": list(size)}
            self.actions.append({"type": "move_cursor", **record})
            return record
        hook = getattr(self.game, "ui_move_cursor", None)
        if callable(hook):
            try:
                result = hook((target[0], target[1]), size)
            except Exception as exc:
                raise SkillError("input_failed", f"移动光标失败: {exc}") from exc
        else:
            rect = self._client_rect()
            if rect is None:
                raise SkillError("input_failed", "无法确定游戏窗口客户区，无法移动光标")
            from lumine2_client.env.ui_targeting import frame_point_to_screen
            from lumine2_client.env import windows_input as inputs

            screen_x, screen_y = frame_point_to_screen(target, rect, size)
            if not inputs.set_cursor_pos(screen_x, screen_y):
                raise SkillError("input_failed", "移动光标失败")
            result = {"screen_point": [int(screen_x), int(screen_y)]}
        self.actions.append({
            "type": "move_cursor", "frame_point": target, "frame_size": list(size),
            "screen_point": result.get("screen_point") if isinstance(result, dict) else None,
        })
        return result

    def scroll(self, notches: int):
        """Send mouse wheel notches at the current cursor position (negative = down)."""
        self._require_focus()
        self._check_stop()
        value = int(notches)
        self._budget.spend("scroll")
        if self.dry_run:
            record = {"dry_run": True, "notches": value}
            self.actions.append({"type": "scroll", **record})
            return record
        hook = getattr(self.game, "ui_scroll", None)
        if callable(hook):
            try:
                result = hook(value)
            except Exception as exc:
                raise SkillError("input_failed", f"滚轮注入失败: {exc}") from exc
        else:
            from lumine2_client.env import windows_input as inputs

            # Genshin counts one wheel event as one notch regardless of delta,
            # so send one event per notch (see windows_input.wheel_notches).
            sender = getattr(inputs, "wheel_notches", None)
            if callable(sender):
                sent = sender(value)
            else:
                sent = inputs.scroll(value)
            if sent is False:
                raise SkillError("input_failed", f"滚轮注入失败 ({value})")
            result = {"notches": value}
        self.actions.append({"type": "scroll", "notches": value})
        return result

    def drag(self, start, end, frame_size=None, *, steps: int = 18, duration: float = 0.32,
             hold_before: float = 0.06, hold_after: float = 0.14, button: str = "left"):
        """Press, move smoothly to ``end`` and release (used for map panning)."""
        self._require_focus()
        self._check_stop()
        if frame_size is None:
            frame_size = self.last_frame_size
        size = (int(frame_size[0]), int(frame_size[1]))
        start_point = [int(round(start[0])), int(round(start[1]))]
        end_point = [int(round(end[0])), int(round(end[1]))]
        self._budget.spend("drag")
        if self.dry_run:
            record = {"dry_run": True, "from": start_point, "to": end_point, "frame_size": list(size)}
            self.actions.append({"type": "drag", **record})
            return record
        hook = getattr(self.game, "ui_drag", None)
        if callable(hook):
            try:
                result = hook((start_point[0], start_point[1]), (end_point[0], end_point[1]), size)
            except Exception as exc:
                raise SkillError("input_failed", f"拖拽失败: {exc}") from exc
            if result is None:
                result = {}
        else:
            rect = self._client_rect()
            if rect is None:
                raise SkillError("input_failed", "无法确定游戏窗口客户区，无法拖拽地图")
            from lumine2_client.env import windows_input as inputs
            from lumine2_client.env.ui_targeting import frame_point_to_screen

            x0, y0 = frame_point_to_screen(start_point, rect, size)
            x1, y1 = frame_point_to_screen(end_point, rect, size)
            if not inputs.set_cursor_pos(x0, y0):
                raise SkillError("input_failed", "无法移动光标到拖拽起点")
            self.wait(hold_before)
            if not inputs.set_mouse_button(button, True):
                raise SkillError("input_failed", "鼠标左键按下失败")
            try:
                count = max(2, int(steps))
                for index in range(1, count + 1):
                    ratio = index / count
                    # ease-out: fast start, gentle end (avoids map inertia on release)
                    eased = 1.0 - (1.0 - ratio) ** 2
                    px = int(round(x0 + (x1 - x0) * eased))
                    py = int(round(y0 + (y1 - y0) * eased))
                    inputs.set_cursor_pos(px, py)
                    self.wait(max(0.004, float(duration) / count))
                self.wait(hold_after)
            finally:
                inputs.set_mouse_button(button, False)
            result = {"screen_from": [int(x0), int(y0)], "screen_to": [int(x1), int(y1)]}
        self.actions.append({"type": "drag", "from": start_point, "to": end_point,
                             "frame_size": list(size),
                             "skipped": bool(isinstance(result, dict) and result.get("skipped"))})
        return result

    def wait_stable(self, *, timeout: float = 1.5, diff_threshold: float = 0.02,
                    interval: float = 0.15, first_delay: float = 0.0, after_frame_id=None):
        """Capture frames until two consecutive ones are nearly identical."""
        if first_delay > 0:
            self.wait(first_delay)
        deadline = self._now() + max(0.0, float(timeout))
        previous = self.capture(after_frame_id=after_frame_id)
        while self._now() < deadline:
            self.wait(interval)
            current = self.capture()
            change = frame_change(previous, current)
            if change is None:
                return current
            if change["changed_fraction"] <= diff_threshold and change["mean_abs"] <= 2.0:
                return current
            previous = current
        return previous

    def click_and_verify(self, point, frame_size=None, *, reference=None, bbox=None,
                         expect_change: bool = True, timeout: float = 0.8,
                         interval: float = 0.15, roi=None) -> dict:
        """Click and confirm the frame visibly changed (or stayed unchanged).

        Returns ``verify_frames`` result plus ``click``/``attempts``.  A
        missing change yields ``ok=False, reason="ui_not_responding"`` so
        callers can report a structured failure instead of clicking again
        blindly.
        """
        before = reference if reference is not None else self.capture()
        click_result = self.click_point(point, frame_size=frame_size, bbox=bbox, reference=before)
        if self.dry_run:
            return {"ok": True, "changed": None, "reason": "dry_run", "diff": None,
                    "click": click_result, "attempts": 0}
        deadline = min(self._deadline if self._deadline is not None else float("inf"),
                       self._now() + max(0.0, float(timeout)))
        attempts = 0
        check = {"ok": False, "changed": None, "reason": "ui_not_responding", "diff": None}
        while True:
            attempts += 1
            check = verify_frames(before, self.capture(), roi=roi, expect_change=expect_change)
            if not expect_change or check.get("ok") or self._now() >= deadline:
                break
            self.wait(interval)
        check["click"] = click_result
        check["attempts"] = attempts
        return check

    # ── sidecar RPC wrappers ──────────────────────────────────────────────

    def _call_remote(self, method: str, *args, **kwargs):
        if self.remote is None or not hasattr(self.remote, method):
            raise SkillError("unsupported_capability", f"sidecar 不支持 /{method.replace('_', ' ')}",
                             hints=["升级并重启 8010 sidecar，或关闭 LUMINE_UI_TOOLS 回退旧模式"])
        kwargs.setdefault("timeout", self.remote_timeout)
        try:
            return getattr(self.remote, method)(*args, **kwargs)
        except TypeError:
            kwargs.pop("timeout", None)
            try:
                return getattr(self.remote, method)(*args, **kwargs)
            except Exception as exc:
                raise SkillError("remote_error", f"感知服务请求失败: {exc}",
                                 hints=["检查 8010 sidecar 是否在线"]) from exc
        except Exception as exc:
            raise SkillError("remote_error", f"感知服务请求失败: {exc}",
                             hints=["检查 8010 sidecar 是否在线"]) from exc

    def observe(self, frame, *, want=("state", "templates"), include_map: bool = False) -> dict:
        data = self._call_remote("observe", frame, want=tuple(want), include_map=bool(include_map))
        if not isinstance(data, dict) or not isinstance(data.get("ui"), dict):
            raise SkillError("remote_error", "感知服务返回格式异常")
        return data

    def map_markers(self, frame, *, classes=None, panel_open: bool = False) -> dict:
        kwargs = {}
        if classes:
            kwargs["classes"] = list(classes)
        if panel_open:
            kwargs["panel_open"] = True
        data = self._call_remote("map_markers", frame, **kwargs)
        if not isinstance(data, dict) or not isinstance(data.get("markers"), list):
            raise SkillError("remote_error", "感知服务返回的地图标记格式异常")
        return data

    def find_template_plan(self, frame, target: str):
        plan = self._call_remote("click_template", frame, target)
        if plan is None:
            return None
        if not isinstance(plan, dict) or not isinstance(plan.get("point"), (list, tuple)):
            raise SkillError("remote_error", "感知服务返回的模板点击计划异常")
        return plan

    def _observe_state(self, frame) -> dict:
        return self.observe(frame, want=("state",), include_map=True)

    @staticmethod
    def _category(obs: dict) -> str:
        return str(((obs or {}).get("ui") or {}).get("category") or "unknown")

    @staticmethod
    def _flags(obs: dict) -> dict:
        return dict(((obs or {}).get("ui") or {}).get("flags") or {})

    @staticmethod
    def _panel_open(category: str, flags: dict) -> bool:
        """Whether the big-map right-hand detail panel is covering the map.

        ``closable`` is True on the plain big-map view (``map_close_button``
        visible) and turns False once the detail panel covers that corner, so
        on the big map ``not closable`` means the panel is showing.
        """
        return bool(category == "big_map" and not (flags or {}).get("closable"))

    def _frame_size(self, frame, obs=None):
        size = (obs or {}).get("frame_size") if isinstance(obs, dict) else None
        if isinstance(size, (list, tuple)) and len(size) == 2:
            return (int(size[0]), int(size[1]))
        shape = getattr(frame, "shape", None)
        if shape is not None and len(shape) >= 2:
            return (int(shape[1]), int(shape[0]))
        return self.last_frame_size

    @staticmethod
    def _find_hit(obs: dict, keys):
        templates = [hit for hit in ((obs or {}).get("templates") or []) if isinstance(hit, dict)]
        for key in keys:
            for hit in templates:
                if hit.get("key") == key and isinstance(hit.get("point"), (list, tuple)):
                    return hit
        return None

    # ── skill registry ────────────────────────────────────────────────────

    def run(self, call: SkillCall) -> SkillResult:
        if isinstance(call, dict):
            call = SkillCall(str(call.get("name") or ""), dict(call.get("args") or {}),
                             str(call.get("source") or "cli"))
        name = str(call.name or "").strip()
        args = dict(call.args or {})
        handler = getattr(self, "_skill_" + name.replace(".", "_"), None) if name else None
        if handler is None:
            return SkillResult(False, name or "unknown", f"未知工具：{name or '(空)'}",
                               error="unknown_skill", next_hints=list(TOOL_CATALOG))
        self.actions = []
        self._held_keys.clear()
        self._budget.reset(SKILL_BUDGET_OVERRIDES.get(name))
        self._call_source = str(call.source or "cli")
        override = SKILL_TIMEOUT_OVERRIDES.get(name)
        self._deadline = self._now() + max(self.skill_timeout, override or 0.0)
        started = self._now()
        try:
            self._check_deadline()
            self.policy.check_high_impact(name, args, self._call_source, dry_run=self.dry_run)
            result = handler(args)
        except SkillError as exc:
            result = SkillResult(False, name, exc.message, error=exc.code,
                                 next_hints=list(exc.hints),
                                 data={"aborted": True, "action_trace": self._action_trace()})
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # noqa: BLE001 - tool failures must not crash the loop
            result = SkillResult(False, name, f"工具执行异常：{type(exc).__name__}: {exc}",
                                 error="skill_error", next_hints=["ui.observe 查看当前界面后重试"],
                                 data={"aborted": True, "action_trace": self._action_trace()})
        finally:
            self.release_held_keys()
        if not isinstance(result, SkillResult):
            result = SkillResult(False, name, "工具返回值异常", error="skill_error")
        result.tool = name
        elapsed = round((self._now() - started) * 1000.0, 1)
        self.logger(f"[ui_skill] {name} ok={result.ok} error={result.error} "
                    f"elapsed={elapsed}ms summary={result.summary}")
        return result

    # ── ui.observe ────────────────────────────────────────────────────────

    def _skill_ui_observe(self, args: dict) -> SkillResult:
        tool = "ui.observe"
        raw_want = args.get("want") or ("state", "templates")
        if isinstance(raw_want, str):
            raw_want = (raw_want,)
        want = [str(item) for item in raw_want]
        if "state" not in want:
            want.insert(0, "state")
        include_map = bool(args.get("include_map", True)) or "map" in want
        frame = self.capture()
        obs = self.observe(frame, want=tuple(want), include_map=include_map)
        category = self._category(obs)
        flags = {key: bool(value) for key, value in self._flags(obs).items() if value}
        bag_page = obs.get("bag_page")
        bag_label = obs.get("bag_page_label")
        frame_size = self._frame_size(frame, obs)
        loading = bool(obs.get("loading") or flags.get("loading"))
        data = {
            "category": category,
            "flags": flags,
            "loading": loading,
            "bag_page": bag_page,
            "bag_page_label": bag_label,
            "templates": [
                {"key": hit.get("key"), "role": hit.get("role"),
                 "score": hit.get("score"), "point": hit.get("point")}
                for hit in (obs.get("templates") or []) if isinstance(hit, dict)
            ][:10],
            "frame_size": list(frame_size),
        }
        summary = f"当前在{CATEGORY_LABELS.get(category, category)}"
        if loading:
            summary += "（加载中）"
        map_info = obs.get("map") if isinstance(obs.get("map"), dict) else None
        if map_info:
            data["map"] = {key: map_info.get(key) for key in
                           ("is_big_map", "underground", "zoom_ratio", "zoom_slider_y", "scale_level")}
            if map_info.get("is_big_map") and category == "big_map":
                zoom = ""
                if map_info.get("scale_level") is not None:
                    zoom = f"（缩放 {map_info['scale_level']}）"
                elif map_info.get("zoom_ratio") is not None:
                    zoom = f"（缩放比 {float(map_info['zoom_ratio']):.2f}）"
                summary = f"当前在大地图{zoom}"
                if args.get("markers", True) and hasattr(self.remote, "map_markers"):
                    try:
                        marker_data = self.map_markers(
                            frame, classes=args.get("classes") or ("teleport_waypoint",),
                            panel_open=self._panel_open(category, flags))
                    except SkillError:
                        marker_data = None
                    if marker_data is not None:
                        markers = [item for item in marker_data.get("markers", []) if isinstance(item, dict)]
                        data["markers_count"] = len(markers)
                        data["markers"] = [
                            {"class": item.get("class") or item.get("key"),
                             "point": item.get("point"), "score": item.get("score")}
                            for item in markers[:8]
                        ]
                        summary += f"，可见 {len(markers)} 个传送锚点"
        if category == "bag":
            page_text = bag_label or bag_page
            if page_text:
                summary = f"当前在背包（{page_text}）"
            else:
                summary = "当前在背包"
        if "texts" in obs and isinstance(obs.get("texts"), list):
            data["texts_count"] = len(obs["texts"])
            summary += f"，屏幕文字 {len(obs['texts'])} 条"
            if args.get("include_texts"):
                data["texts"] = [str(item.get("text", "")) for item in obs["texts"][:20]
                                 if isinstance(item, dict)]
        return SkillResult(True, tool, summary, data=data)

    # ── ui.return_main ────────────────────────────────────────────────────

    def _skill_ui_return_main(self, args: dict) -> SkillResult:
        tool = "ui.return_main"
        steps: list[dict] = []
        last_category = "unknown"
        for attempt in range(6):
            self._check_deadline()
            frame = self.capture()
            obs = self.observe(frame, want=("state", "templates", "buttons"), include_map=True)
            category = self._category(obs)
            flags = self._flags(obs)
            last_category = category
            if category == "main" and flags.get("in_main_ui", True):
                summary = "已回到主界面" if steps else "当前已在主界面"
                return SkillResult(True, tool, summary,
                                   data={"attempts": attempt + 1, "category": "main", "steps": steps})
            frame_size = self._frame_size(frame, obs)
            if category == "talk":
                if self.dry_run:
                    steps.append({"attempt": attempt + 1, "category": "talk", "action": "key:space", "dry_run": True})
                    return SkillResult(True, tool, "演练：当前在对话中，将按空格推进对话",
                                       data={"dry_run": True, "category": category, "steps": steps})
                steps.append({"attempt": attempt + 1, "category": "talk", "action": "key:space"})
                self.press("space")
                self.wait(0.4)
                continue
            if category == "unknown":
                # Hard safety rule: never blind-press ESC / click on a screen we
                # cannot classify (could be a loading screen, a dialog or a
                # purchase confirmation).  Fail fast with a structured error.
                loading = bool(obs.get("loading") or flags.get("loading"))
                steps.append({"attempt": attempt + 1, "category": category, "action": "stop",
                              "reason": "unknown_ui", "loading": loading})
                return SkillResult(False, tool,
                                   "当前界面无法识别（可能在加载中），已停止操作，未执行任何按键或点击",
                                   error="ui_state_unknown",
                                   data={"attempts": attempt + 1, "category": category,
                                         "loading": loading, "steps": steps},
                                   next_hints=["等待加载完成或人工确认游戏画面后重试；可先调用 ui.observe 查看界面"])
            if category in ("bag", "menu", "big_map", "domain"):
                if category == "menu" or flags.get("prompt_dialog"):
                    preference = CANCEL_TEMPLATE_PREFERENCE
                elif category == "big_map":
                    preference = ("map_close_button",) + CLOSE_TEMPLATE_PREFERENCE
                else:
                    preference = CLOSE_TEMPLATE_PREFERENCE
                hit = self._find_hit(obs, preference)
                if self.dry_run:
                    action = ({"action": "click_template", "template": hit.get("key"),
                               "point": hit.get("point")} if hit else {"action": "key:esc"})
                    steps.append({"attempt": attempt + 1, "category": category, "dry_run": True, **action})
                    label = CATEGORY_LABELS.get(category, category)
                    return SkillResult(True, tool, f"演练：当前在{label}，将{('点击 ' + str(hit.get('key'))) if hit else '按 ESC'} 返回主界面",
                                       data={"dry_run": True, "category": category, "steps": steps})
                if hit:
                    steps.append({"attempt": attempt + 1, "category": category,
                                  "action": "click_template", "template": hit.get("key"),
                                  "point": hit.get("point")})
                    result = self.click_point(hit["point"], frame_size=frame_size, bbox=hit.get("bbox"))
                    if isinstance(result, dict) and result.get("skipped"):
                        steps.append({"attempt": attempt + 1, "action": "key:esc", "reason": "click_skipped"})
                        self.press("esc")
                else:
                    steps.append({"attempt": attempt + 1, "category": category,
                                  "action": "key:esc", "reason": "no_close_template"})
                    self.press("esc")
                self.wait(0.45)
                continue
            # Known categories without a close template (talk/unknown are handled above).
            if self.dry_run:
                steps.append({"attempt": attempt + 1, "category": category, "action": "key:esc", "dry_run": True})
                return SkillResult(True, tool, "演练：当前界面未知，将按 ESC 尝试返回主界面",
                                   data={"dry_run": True, "category": category, "steps": steps})
            steps.append({"attempt": attempt + 1, "category": category, "action": "key:esc"})
            self.press("esc")
            self.wait(0.45)
        return SkillResult(False, tool,
                           f"尝试 6 次后仍未回到主界面（当前：{CATEGORY_LABELS.get(last_category, last_category)}）",
                           data={"attempts": 6, "category": last_category, "steps": steps},
                           error="return_main_failed",
                           next_hints=["当前界面无法识别或关闭，请人工查看游戏画面"])

    # ── bag.scan / bag.count / bag.find (stage 2 M3/M4) ───────────────────

    def _skill_bag_scan(self, args: dict) -> SkillResult:
        from lumine2_client.env.bag_skills import run_bag_skill

        return run_bag_skill(self, "bag.scan", args)

    def _skill_bag_count(self, args: dict) -> SkillResult:
        from lumine2_client.env.bag_skills import run_bag_skill

        return run_bag_skill(self, "bag.count", args)

    def _skill_bag_find(self, args: dict) -> SkillResult:
        from lumine2_client.env.bag_skills import run_bag_skill

        return run_bag_skill(self, "bag.find", args)

    # ── quest.marker / nav.walk / dialog.auto / daily.assist ─────────────

    def _skill_quest_marker(self, args: dict) -> SkillResult:
        from lumine2_client.env.daily_skills import run_daily_skill

        return run_daily_skill(self, "quest.marker", args)

    def _skill_nav_walk(self, args: dict) -> SkillResult:
        from lumine2_client.env.daily_skills import run_daily_skill

        return run_daily_skill(self, "nav.walk", args)

    def _skill_dialog_auto(self, args: dict) -> SkillResult:
        from lumine2_client.env.daily_skills import run_daily_skill

        return run_daily_skill(self, "dialog.auto", args)

    def _skill_daily_assist(self, args: dict) -> SkillResult:
        from lumine2_client.env.daily_skills import run_daily_skill

        return run_daily_skill(self, "daily.assist", args)

    # ── map.position / map.travel (stage 3 M0/M1) ────────────────────────

    def _skill_map_position(self, args: dict) -> SkillResult:
        from lumine2_client.env.map_skills import run_map_skill

        return run_map_skill(self, "map.position", args)

    def _skill_map_travel(self, args: dict) -> SkillResult:
        from lumine2_client.env.map_skills import run_map_skill

        return run_map_skill(self, "map.travel", args)

    def _maps_positioning_ready(self) -> bool:
        remote = self.remote
        if remote is None or not hasattr(remote, "map_position"):
            return False
        health_fn = getattr(remote, "health", None)
        if callable(health_fn):
            try:
                health = health_fn()
            except Exception:  # noqa: BLE001 - capability probe is best effort
                health = None
            if isinstance(health, dict) and health.get("capabilities") is not None:
                have = {str(cap) for cap in (health.get("capabilities") or [])}
                if "map.position" not in have or "map.points" not in have:
                    return False
        return True

    def _travel_fallback_ready(self) -> bool:
        from lumine2_client.env.map_skills import map_travel_supported

        return map_travel_supported(self)

    def _try_map_travel_fallback(self, args, target, region, tool, steps):
        if self.dry_run or not self._travel_fallback_ready():
            return None
        from lumine2_client.env.map_skills import run_map_skill

        fallback_args = dict(args or {})
        fallback_args["target"] = target
        if region:
            fallback_args["region"] = region
        return run_map_skill(self, "map.travel", fallback_args, steps=steps,
                             fallback_from="target_not_found_in_view")

    def _verify_teleport_landing(self, target, region, crumb, steps):
        """M0 teleport verification: minimap fix + nearest teleport point sanity check."""
        if self.dry_run or not self._maps_positioning_ready():
            return None
        from lumine2_client.env.map_skills import _verify_landing

        info = _verify_landing(self, anchor=None, radius=MAP_VERIFY_RADIUS_DEFAULT,
                               steps=steps, timeout=5.0)
        if info.get("verified") and info.get("nearest") and crumb:
            top = info["nearest"][0]
            fields = [str(top.get("country") or "")] + [str(area) for area in (top.get("areas") or [])]
            if fields and not any(breadcrumb_matches(field, None, crumb)[0] for field in fields if field):
                info["verified"] = False
                info["reason"] = "nearest_landmark_mismatch"
        return info

    # ── map.teleport (v1: pins visible in the current map view) ───────────

    def _wait_for_markers(self, frame, classes, *, panel_open=False, timeout: float = 3.5,
                          poll: float = 0.4):
        """Scan map pins, briefly retrying while the map is still drawing them.

        Right after pressing M the map frame (scale button etc.) shows up
        before the teleport pins render (observed on the remote PC in M5: 0
        pins shortly after opening, 24 a moment later), so wait up to
        ``timeout`` seconds before treating the view as empty.
        """
        marker_data = self.map_markers(frame, classes=classes, panel_open=panel_open)
        deadline = self._now() + max(0.0, float(timeout))
        while not marker_data.get("markers") and self._now() < deadline:
            self.wait(poll)
            frame = self.capture()
            marker_data = self.map_markers(frame, classes=classes, panel_open=panel_open)
        return frame, marker_data

    def _marker_classes(self, args: dict, target: str) -> list[str]:
        explicit = args.get("classes")
        if isinstance(explicit, (list, tuple)) and explicit:
            return [str(item) for item in explicit]
        kind = str(args.get("kind") or "").strip().lower()
        text = target + " " + kind
        if "七天神像" in target or "神像" in target:
            return ["statue_of_the_seven"]
        if "秘境" in target or "征讨" in target:
            return ["domain", "domain2"]
        if kind == "statue":
            return ["statue_of_the_seven"]
        if kind == "domain":
            return ["domain", "domain2"]
        return ["teleport_waypoint"]

    @staticmethod
    def _sort_markers(markers: list[dict], frame_size) -> list[dict]:
        cx, cy = frame_size[0] / 2.0, frame_size[1] / 2.0

        def key(item):
            point = item.get("point") or [0, 0]
            distance = (float(point[0]) - cx) ** 2 + (float(point[1]) - cy) ** 2
            return (distance, float(point[1]), float(point[0]))

        return sorted([item for item in markers if isinstance(item, dict)
                       and isinstance(item.get("point"), (list, tuple)) and len(item["point"]) == 2],
                      key=key)

    def _close_panel(self, frame, frame_size, panel: dict) -> dict:
        close = panel.get("close") if isinstance(panel, dict) else None
        point = _field_point(close)
        if point is not None:
            result = self.click_point(point, frame_size=frame_size, bbox=close.get("bbox"), reference=frame)
            return {"action": "click_panel_close", "point": point,
                    "skipped": bool(isinstance(result, dict) and result.get("skipped"))}
        self.press("esc")
        return {"action": "key:esc", "reason": "panel_close_missing"}

    def _wait_for_category(self, wanted, *, timeout: float, poll: float = 0.3):
        deadline = min(self._deadline if self._deadline is not None else float("inf"),
                       self._now() + max(0.0, float(timeout)))
        last_frame = None
        last_obs = None
        while True:
            self._check_stop()
            frame = self.capture()
            obs = self._observe_state(frame)
            last_frame, last_obs = frame, obs
            if self._category(obs) in wanted:
                return frame, obs
            if self._now() >= deadline:
                return last_frame, last_obs
            self.wait(poll)

    def _close_overlays_for_map(self, frame, obs, steps: list[dict]):
        category = self._category(obs)
        for _ in range(3):
            if category in ("main", "big_map"):
                break
            self._check_deadline()
            hit = self._find_hit(obs, CLOSE_TEMPLATE_PREFERENCE)
            if self.dry_run:
                steps.append({"action": "click_template" if hit else "key:esc", "reason": "close_overlay",
                              "template": hit.get("key") if hit else None, "dry_run": True})
                return frame, obs
            if hit:
                steps.append({"action": "click_template", "reason": "close_overlay",
                              "template": hit.get("key"), "point": hit.get("point")})
                self.click_point(hit["point"], frame_size=self._frame_size(frame, obs), bbox=hit.get("bbox"))
            else:
                steps.append({"action": "key:esc", "reason": "close_overlay"})
                self.press("esc")
            self.wait(0.45)
            frame = self.capture()
            obs = self._observe_state(frame)
            category = self._category(obs)
            if category == "talk":
                break
        return frame, obs

    def _skill_map_teleport(self, args: dict) -> SkillResult:
        tool = "map.teleport"
        target = str(args.get("target") or "").strip()
        if not target:
            return SkillResult(False, tool, "缺少目标名称 target",
                               error="missing_target",
                               next_hints=['调用示例：<ui_call name="map.teleport">{"target":"地中之盐"}</ui_call>'])
        region = str(args.get("region") or "").strip() or None
        try:
            max_candidates = int(args.get("max_candidates", 8))
        except (TypeError, ValueError):
            max_candidates = 8
        max_candidates = max(1, min(max_candidates, 24))
        classes = self._marker_classes(args, target)
        steps: list[dict] = []

        frame = self.wait_stable(timeout=0.6, interval=0.15, first_delay=0.0)
        obs = self._observe_state(frame)
        category = self._category(obs)
        flags = self._flags(obs)
        if category == "talk":
            return SkillResult(False, tool, "当前在对话中，无法打开地图", error="in_talk",
                               data={"steps": steps},
                               next_hints=["先结束对话（按空格/点击跳过），再调用 map.teleport"])
        if category in ("bag", "menu"):
            before = category
            frame, obs = self._close_overlays_for_map(frame, obs, steps)
            category = self._category(obs)
            flags = self._flags(obs)
            if self.dry_run and before in ("bag", "menu") and category == before:
                return SkillResult(True, tool,
                                   f"演练：当前在{CATEGORY_LABELS.get(before, before)}，将先关闭界面再打开地图寻找「{target}」",
                                   data={"dry_run": True, "target": target, "steps": steps})
            if category == "talk":
                return SkillResult(False, tool, "关闭覆盖界面后进入了对话，已停止", error="in_talk",
                                   data={"steps": steps})

        if category == "main":
            if self.dry_run:
                steps.append({"action": "key:m", "reason": "open_map", "dry_run": True})
                return SkillResult(True, tool, f"演练：当前在主界面，将按 M 打开地图并寻找「{target}」",
                                   data={"dry_run": True, "target": target, "steps": steps})
            opened = False
            for attempt in range(2):
                self._check_deadline()
                steps.append({"action": "key:m", "reason": "open_map", "attempt": attempt + 1})
                self.press("m")
                self.wait(0.7)
                frame, obs = self._wait_for_category(("big_map",), timeout=2.5)
                category = self._category(obs)
                if category == "big_map":
                    opened = True
                    break
            if not opened:
                return SkillResult(False, tool, "按下 M 后未检测到大地图界面", error="map_not_open",
                                   data={"target": target, "category": category, "steps": steps},
                                   next_hints=["确认游戏窗口在前台且当前没有阻塞对话；可先调用 ui.observe"])
        elif category != "big_map":
            return SkillResult(False, tool,
                               f"当前界面为{CATEGORY_LABELS.get(category, category)}，无法开始地图传送",
                               error="ui_state_unknown",
                               data={"target": target, "category": category, "steps": steps},
                               next_hints=["可先调用 ui.return_main，或手动打开地图后重试"])

        flags = self._flags(obs)
        frame_size = self._frame_size(frame, obs)
        if self.dry_run:
            marker_data = None
            try:
                frame, marker_data = self._wait_for_markers(
                    frame, classes, panel_open=self._panel_open(category, flags))
            except SkillError:
                marker_data = None
            count = len(marker_data.get("markers", [])) if isinstance(marker_data, dict) else 0
            steps.append({"action": "click_anchor", "dry_run": True, "would_candidates": count})
            return SkillResult(True, tool,
                               f"演练：已在大地图，找到 {count} 个候选标记，将依次点选核对面板后传送至「{target}」",
                               data={"dry_run": True, "target": target, "region": region,
                                     "markers_count": count,
                                     "candidates": self._sort_markers(
                                         marker_data.get("markers", []) if marker_data else [], frame_size)[:5],
                                     "steps": steps})

        attempts = 0
        tried: list[tuple[int, int]] = []
        while attempts < max_candidates:
            self._check_deadline()
            frame = self.wait_stable(timeout=0.5, interval=0.15) if attempts else frame
            obs = self._observe_state(frame)
            category = self._category(obs)
            if category != "big_map":
                if category == "main":
                    steps.append({"action": "key:m", "reason": "reopen_map"})
                    self.press("m")
                    frame, obs = self._wait_for_category(("big_map",), timeout=2.5)
                    category = self._category(obs)
                if category != "big_map":
                    break
            frame = self.wait_stable(timeout=0.4, interval=0.12) if attempts else frame
            frame_size = self._frame_size(frame, obs)
            marker_data = self.map_markers(frame, classes=classes,
                                           panel_open=self._panel_open(category, self._flags(obs)))
            if attempts == 0 and not marker_data.get("markers"):
                frame, marker_data = self._wait_for_markers(
                    frame, classes, panel_open=self._panel_open(category, self._flags(obs)))
            markers = self._sort_markers(marker_data.get("markers", []), frame_size)
            remaining = [item for item in markers
                         if not any(abs(int(item["point"][0]) - tx) <= 8 and abs(int(item["point"][1]) - ty) <= 8
                                    for tx, ty in tried)]
            if not remaining:
                if attempts == 0:
                    fallback = self._try_map_travel_fallback(args, target, region, tool, steps)
                    if fallback is not None:
                        return fallback
                    return SkillResult(False, tool,
                                       f"当前地图视野内没有找到「{target}」对应的候选传送点",
                                       error="target_not_found_in_view",
                                       data={"target": target, "region": region, "markers_seen": 0,
                                             "classes": classes, "steps": steps},
                                       next_hints=["目标可能在当前视野外，需要移动或缩放地图（阶段三 map.travel）"])
                break
            candidate = remaining[0]
            tried.append((int(candidate["point"][0]), int(candidate["point"][1])))
            attempts += 1
            step = {"candidate": attempts,
                    "marker": {"class": candidate.get("class") or candidate.get("key"),
                               "point": [int(candidate["point"][0]), int(candidate["point"][1])],
                               "score": candidate.get("score")}}
            steps.append(step)
            self.logger(f"[ui_skill] map.teleport candidate {attempts}: {step['marker']}")
            anchor_click = self.click_point(candidate["point"], frame_size=frame_size,
                                            bbox=candidate.get("bbox"))
            if isinstance(anchor_click, dict) and anchor_click.get("skipped"):
                step["anchor_click_skipped"] = anchor_click.get("reason")
            self.wait(0.55)
            frame2 = self.capture()
            obs2 = self.observe(frame2, want=("state", "panel"), include_map=True)
            panel = obs2.get("panel") if isinstance(obs2.get("panel"), dict) else {}
            title = _text_field(panel.get("title"))
            crumb = _text_field(panel.get("breadcrumb"))
            if not title and not crumb:
                change = frame_change(frame, frame2)
                if change is None or change.get("changed_fraction", 1.0) < 0.02:
                    # Click may have been swallowed by an animation: retry once.
                    steps.append({"candidate": attempts, "action": "retry_click_anchor",
                                  "reason": "panel_not_open"})
                    self.click_point(candidate["point"], frame_size=frame_size, bbox=candidate.get("bbox"))
                    self.wait(0.6)
                    frame2 = self.capture()
                    obs2 = self.observe(frame2, want=("state", "panel"), include_map=True)
                    panel = obs2.get("panel") if isinstance(obs2.get("panel"), dict) else {}
                    title = _text_field(panel.get("title"))
                    crumb = _text_field(panel.get("breadcrumb"))
            step["panel"] = {"title": title or None, "breadcrumb": crumb or None}
            frame2_size = self._frame_size(frame2, obs2)
            if not title and not crumb:
                step["matched"] = False
                step["reason"] = "panel_missing"
                continue
            matched, score = breadcrumb_matches(target, region, crumb)
            step["panel_match"] = {"ok": bool(matched), "score": round(float(score), 3)}
            if matched:
                confirm = panel.get("confirm")
                confirm_plan = None
                if isinstance(confirm, dict) and _field_point(confirm) is not None:
                    confirm_plan = {"point": _field_point(confirm), "bbox": confirm.get("bbox"),
                                    "source": "ocr"}
                else:
                    plan = None
                    try:
                        plan = self.find_template_plan(frame2, "go_teleport")
                    except SkillError:
                        plan = None
                    if isinstance(plan, dict):
                        confirm_plan = {"point": [int(plan["point"][0]), int(plan["point"][1])],
                                        "bbox": plan.get("bbox"), "source": "template:go_teleport"}
                if confirm_plan is None:
                    step["reason"] = "confirm_button_missing"
                    close_step = self._close_panel(frame2, frame2_size, panel)
                    steps.append({"candidate": attempts, **close_step})
                    self.wait(0.45)
                    continue
                step["confirm"] = {"point": confirm_plan["point"], "source": confirm_plan["source"]}
                click_result = self.click_point(confirm_plan["point"], frame_size=frame2_size,
                                                bbox=confirm_plan.get("bbox"), reference=frame2)
                if isinstance(click_result, dict) and click_result.get("skipped"):
                    step["confirm"]["click_skipped"] = click_result.get("reason")
                    click_result = self.click_point(confirm_plan["point"], frame_size=frame2_size)
                step["confirm"]["click"] = {
                    key: (click_result or {}).get(key) for key in ("frame_point", "skipped", "reason")
                    if isinstance(click_result, dict) and key in click_result
                }
                # Poll until the map closes (loading/unknown counts as leaving the map).
                leave_deadline = min(self._deadline if self._deadline is not None else float("inf"),
                                     self._now() + 12.0)
                left_obs = None
                last_category = "big_map"
                while True:
                    self._check_stop()
                    probe = self.capture()
                    probe_obs = self._observe_state(probe)
                    last_category = self._category(probe_obs)
                    probe_flags = self._flags(probe_obs)
                    still_map = last_category == "big_map" or bool(probe_flags.get("in_big_map"))
                    if (last_category == "main"
                            or (not still_map and not probe_flags.get("closable"))):
                        left_obs = probe_obs
                        break
                    if self._now() >= leave_deadline:
                        break
                    self.wait(0.4)
                if left_obs is None:
                    return SkillResult(False, tool,
                                       f"已点击传送，但 12s 内仍停留在地图界面（{CATEGORY_LABELS.get(last_category, last_category)}）",
                                       error="teleport_timeout",
                                       data={"target": target, "region": region, "attempts": attempts,
                                             "breadcrumb": crumb, "steps": steps},
                                       next_hints=["检查是否出现确认弹窗、网络延迟或点击未生效；可先 ui.observe"])
                remaining_budget = (self._deadline - self._now()) if self._deadline is not None else 1.0
                if remaining_budget > 0.05:
                    self.wait(min(1.0, remaining_budget))
                final_category = last_category
                try:
                    final_frame = self.capture()
                    final_category = self._category(self._observe_state(final_frame))
                except SkillError:
                    pass
                label = crumb or title or target
                verify = None
                try:
                    verify = self._verify_teleport_landing(target, region, crumb, steps)
                except SkillError:
                    verify = None
                summary_text = f"已传送到 {label}"
                verify_data = {}
                if verify is not None:
                    verify_data = {
                        "verified": verify.get("verified"),
                        "position": verify.get("position"),
                        "distance": verify.get("distance"),
                        "verify_reason": verify.get("reason"),
                    }
                    if verify.get("verified"):
                        summary_text += "；位置校验通过"
                    else:
                        summary_text += f"；位置校验未通过（{verify.get('reason')}）"
                return SkillResult(True, tool, summary_text,
                                   data={"target": target, "region": region,
                                         "title": title or None, "breadcrumb": crumb or None,
                                         "marker": step["marker"], "attempts": attempts,
                                         "final_category": final_category,
                                         **verify_data, "steps": steps})
            step["matched"] = False
            close_step = self._close_panel(frame2, frame2_size, panel)
            steps.append({"candidate": attempts, **close_step})
            if close_step.get("action") == "key:esc":
                # ESC might close the whole map; the loop reopens it from main.
                self.wait(0.45)
            else:
                self.wait(0.4)

        fallback = self._try_map_travel_fallback(args, target, region, tool, steps)
        if fallback is not None:
            return fallback
        return SkillResult(False, tool,
                           f"在当前地图视野的 {attempts} 个候选中未找到与「{target}」匹配的传送点",
                           error="target_not_found_in_view",
                           data={"target": target, "region": region, "attempts": attempts,
                                 "classes": classes, "steps": steps},
                           next_hints=["目标可能在当前视野外；阶段一仅支持当前视野内的锚点，可移动/缩放地图后重试"])


__all__ = [
    "AUTHORITATIVE_PREFIX", "SKILL_TIMEOUT_DEFAULT", "SkillCall", "SkillError", "SkillResult",
    "UiSkillRuntime", "breadcrumb_matches", "format_tool_message", "format_tool_result",
]
SKILL_TIMEOUT_DEFAULT = 120.0
