# -*- coding: utf-8 -*-
"""Client-side hard safety policy for UI skills (stage-3 M2).

These checks are enforced inside :class:`UiSkillRuntime` right before any
input is injected; skills cannot bypass them with arguments:

* **High-impact confirmation** - tools that really teleport the player
  (``map.teleport`` / ``map.travel``) only run when the user explicitly asked
  for them (instruction routing sources ``intent`` / operator ``cli``) or the
  call carries ``confirm=true``.  A model-emitted ``<ui_call>`` alone is not
  enough.  ``dry_run`` calls never inject input and are always allowed.
* **Click whitelist** - a click must be inside the frame and, when the
  perception plan supplied a target bbox, inside that bbox.  Skills never
  accept raw pixel coordinates from the model; coordinates come from template /
  OCR / marker / route plans.
* **Action budget** - per-skill caps on clicks, key presses, drags, wheel
  events and cursor moves; exceeding a cap aborts the skill with
  ``action_budget_exceeded`` (the overall wall-clock cap remains
  ``skill_timeout``).
* **Unknown-screen rule** - ``ui.return_main`` refuses to blind-press ESC on an
  unclassified screen (see ``ui_skills``); loading frames carry a ``loading``
  flag from ``/ui/observe``.

Switch off only the confirmation rule (for probes/eval harnesses) with
``LUMINE_UI_REQUIRE_CONFIRM=0``.
"""
from __future__ import annotations

from dataclasses import dataclass
import os

REQUIRE_CONFIRM_ENV = "LUMINE_UI_REQUIRE_CONFIRM"
_TRUTHY = {"1", "true", "on", "yes"}
HIGH_IMPACT_TOOLS = ("map.teleport", "map.travel", "daily.assist")
EXPLICIT_USER_SOURCES = ("intent", "cli")
CLICK_BBOX_MARGIN = 2.0


def _skill_error(code: str, message: str, hints=None):
    from lumine2_client.env.ui_skills import SkillError

    return SkillError(code, message, hints=hints)


@dataclass(frozen=True)
class UiPolicy:
    require_confirm: bool = True
    high_impact_tools: tuple = HIGH_IMPACT_TOOLS
    explicit_sources: tuple = EXPLICIT_USER_SOURCES
    max_clicks: int = 24
    max_keys: int = 24
    max_drags: int = 48
    max_scrolls: int = 96
    max_moves: int = 80
    max_turns: int = 240

    @classmethod
    def from_env(cls, environ=None) -> "UiPolicy":
        env = os.environ if environ is None else environ
        raw = str(env.get(REQUIRE_CONFIRM_ENV, "1")).strip().casefold()
        return cls(require_confirm=raw in _TRUTHY)

    def check_high_impact(self, tool: str, args: dict | None, source: str, *, dry_run: bool = False):
        """Raise ``confirmation_required`` when a high-impact tool is not confirmed."""
        if not self.require_confirm or dry_run or tool not in self.high_impact_tools:
            return None
        args = dict(args or {})
        if args.get("confirm") is True or str(args.get("confirm", "")).strip().casefold() in _TRUTHY:
            return None
        if str(source or "").strip().lower() in self.explicit_sources:
            return None
        raise _skill_error(
            "confirmation_required",
            f"高影响操作「{tool}」需要用户明确指令或参数 confirm=true 才会执行（未发送任何输入）",
            hints=[f'若用户已明确要求，请在调用中加 "confirm":true',
                   "先向用户确认目标，或改用 ui.observe 查看当前界面"],
        )

    def validate_click(self, point, frame_size, bbox=None):
        """Validate one click target against the frame and the recognition bbox."""
        try:
            x, y = float(point[0]), float(point[1])
            width, height = float(frame_size[0]), float(frame_size[1])
        except (TypeError, ValueError, IndexError):
            raise _skill_error("click_out_of_frame", "点击目标坐标格式异常，已取消点击")
        if not (0.0 <= x < width and 0.0 <= y < height):
            raise _skill_error(
                "click_out_of_frame",
                f"点击目标 ({x:.0f}, {y:.0f}) 超出画面范围 {width:.0f}×{height:.0f}，已取消点击",
            )
        if bbox is not None:
            try:
                x0, y0, x1, y1 = (float(v) for v in bbox[:4])
            except (TypeError, ValueError):
                raise _skill_error("click_not_in_target", "识别目标 bbox 格式异常，已取消点击")
            if not (x0 - CLICK_BBOX_MARGIN <= x <= x1 + CLICK_BBOX_MARGIN
                    and y0 - CLICK_BBOX_MARGIN <= y <= y1 + CLICK_BBOX_MARGIN):
                raise _skill_error(
                    "click_not_in_target",
                    f"点击目标 ({x:.0f}, {y:.0f}) 不在识别目标区域 bbox={[int(x0), int(y0), int(x1), int(y1)]} 内，已取消点击",
                )
        return int(round(x)), int(round(y))


class ActionBudget:
    """Per-skill input budget; reset by ``UiSkillRuntime.run``."""

    LIMITS = {
        "click": "max_clicks",
        "key": "max_keys",
        "drag": "max_drags",
        "scroll": "max_scrolls",
        "move": "max_moves",
        "turn": "max_turns",
    }

    def __init__(self, policy: UiPolicy):
        self.policy = policy
        self.counts: dict[str, int] = {}
        self.overrides: dict[str, int] = {}

    def reset(self, overrides=None):
        self.counts = {}
        self.overrides = dict(overrides or {})

    def spend(self, kind: str, amount: int = 1) -> int:
        limit = self.overrides.get(kind)
        if limit is None:
            limit = getattr(self.policy, self.LIMITS.get(kind, ""), None)
        used = self.counts.get(kind, 0) + int(amount)
        if limit is not None and used > int(limit):
            raise _skill_error(
                "action_budget_exceeded",
                f"单次技能动作次数超过上限（{kind} {used}/{int(limit)}），已安全中止",
                hints=["把任务拆成更小的步骤后重试"],
            )
        self.counts[kind] = used
        return used

    def snapshot(self) -> dict:
        return dict(self.counts)


def verify_frames(before, after, *, roi=None, expect_change: bool = True,
                  diff_eps: float = 0.01, mean_eps: float = 2.0) -> dict:
    """Frame-diff click verification shared by skills / evals.

    Returns ``{ok, changed, reason, diff}``; ``reason="ui_not_responding"``
    when a change was expected but the two frames match (or the frame is
    missing), ``"unexpected_change"`` for the opposite expectation.
    """
    from lumine2_client.env.ui_targeting import frame_change

    change = frame_change(before, after, roi=roi)
    if change is None:
        return {"ok": False, "changed": None, "reason": "frame_mismatch", "diff": None}
    changed = bool(change.get("changed_fraction", 0.0) > diff_eps
                   or change.get("mean_abs", 0.0) > mean_eps)
    ok = changed if expect_change else not changed
    if ok:
        reason = "ok"
    else:
        reason = "ui_not_responding" if expect_change else "unexpected_change"
    return {"ok": ok, "changed": changed, "reason": reason, "diff": change}


__all__ = [
    "ActionBudget", "CLICK_BBOX_MARGIN", "EXPLICIT_USER_SOURCES", "HIGH_IMPACT_TOOLS",
    "REQUIRE_CONFIRM_ENV", "UiPolicy", "verify_frames",
]
