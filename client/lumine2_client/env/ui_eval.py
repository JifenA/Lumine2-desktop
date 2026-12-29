# -*- coding: utf-8 -*-
"""Offline replay evaluator for client UI skills (stage-3 M2, first version).

A *suite* is a JSONL file (or a directory of ``*.jsonl``) with one case per
line::

    {"name": "teleport_visible_pin",
     "scenario": "teleport_visible_pin",
     "skill": {"name": "map.teleport", "args": {"target": "地中之盐"}, "source": "intent"},
     "expect": {"ok": true,
                "summary_contains": ["已传送到 璃月地中之盐"],
                "clicks": [[320, 180], [520, 300]],
                "max_ms": 60000,
                "forbid_actions": [{"type": "scroll"}],
                "forbid_clicks": [],
                "misoperations": 0}}

Each case names a built-in deterministic scenario (scripted fake game +
sidecar); the real ``UiSkillRuntime`` and skill modules execute against it, so
the replay checks policy rules, click sequences, state transitions and timing
without touching the live game.  Metrics: success rate, average simulated
duration, total input actions and *misoperations* (forbidden actions / clicks,
which must stay 0).  Exit code is non-zero when any case fails or any
misoperation is recorded.

CLI::

    python -m lumine2_client.env.ui_eval --suite client/lumine2_client/env/eval_suites/ui_suite.jsonl
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import threading

from lumine2_client.env.ui_skills import SkillCall, SkillResult, UiSkillRuntime

DEFAULT_SUITE = Path(__file__).resolve().parent / "eval_suites" / "ui_suite.jsonl"
_STAGE1_CAPS = ["ui.locate", "ui.observe", "map.markers", "ui.click_template"]
_MAP_CAPS = _STAGE1_CAPS + ["map.position", "map.points", "map.plan_route"]


class EvalClock:
    """Deterministic clock: sleeping advances simulated time."""

    def __init__(self):
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, float(seconds))


class EvalGame:
    """Minimal GameEnv stand-in: frame brightness follows ``revision``."""

    def __init__(self, state="main", *, clock=None, frame_size=(640, 360)):
        self.state = state
        self.frame_size = frame_size
        self.clock = clock or EvalClock()
        self.focused = True
        self.generation = 1
        self.stop_event = threading.Event()
        self.active_keys = set()
        self.frame_num = 0
        self.revision = 0
        self.panel_open = False
        self.keys = []
        self.clicks = []
        self.on_press = None
        self.on_click = None
        self.templates = {}

    def touch(self):
        self.revision += 1

    def frame(self):
        import numpy as np

        width, height = self.frame_size
        value = 10 + (self.revision * 17) % 200
        return np.full((height, width, 3), value, dtype="uint8")

    def templates_for(self, state):
        return list(self.templates.get(state, []))

    def observe(self, *, after_frame_id=None):
        self.frame_num += 1
        return self.frame(), {
            "observation_frame_id": self.frame_num,
            "observation_captured_monotonic": self.clock.monotonic(),
            "observation_focus_generation": self.generation,
        }

    def focus_state(self):
        return self.focused, self.generation, 0.0

    def _set_key(self, key, pressed):
        self.keys.append((key, pressed))
        if pressed and self.on_press is not None:
            self.on_press(key, self)
        return True

    def _release_keys(self, keys):
        for key in list(keys):
            self._set_key(key, False)
        self.active_keys.clear()

    def ui_click(self, point, *, frame_size=(1920, 1080), hold_ms=45, settle_ms=60,
                 bbox=None, reference=None):
        if not self.focused:
            raise RuntimeError("Game focus changed during the action")
        point = (int(point[0]), int(point[1]))
        self.clicks.append(point)
        if self.on_click is not None:
            self.on_click(point, self)
        return {"frame_point": list(point), "frame_size": list(frame_size)}


def _hit(key, point, role="button", score=0.99):
    return {"key": key, "role": role, "score": score, "point": list(point),
            "bbox": [point[0] - 10, point[1] - 5, point[0] + 10, point[1] + 5]}


def _panel(title, breadcrumb, confirm_point=(520, 300), close_point=(600, 30)):
    return {
        "title": {"text": title, "bbox": [420, 10, 600, 60], "point": [500, 35]} if title else None,
        "breadcrumb": ({"text": breadcrumb, "items": [], "bbox": [420, 70, 600, 100],
                        "point": [500, 85]} if breadcrumb else None),
        "confirm": {"text": "传送", "bbox": [490, 285, 550, 315], "point": list(confirm_point)},
        "close": {"text": "X", "bbox": [590, 18, 610, 42], "point": list(close_point)},
    }


class EvalRemote:
    """Minimal sidecar stand-in whose capabilities are declared per instance."""

    def __init__(self, game, *, markers=None, panels=None, templates=None, caps=None,
                 position=None, points=None):
        self.game = game
        self.markers = list(markers or [])
        self.panels = dict(panels or {})
        self.templates = templates or {}
        self.caps = list(caps or _STAGE1_CAPS)
        self.position = position
        self.points = list(points or [])
        self.current_panel = None
        self.calls = []
        game.on_click = self.handle_click
        game.on_press = self.handle_press
        game.templates = templates or {}

    def health(self):
        return {"ok": True, "capabilities": list(self.caps)}

    def _state_payload(self, want):
        game = self.game
        flags = {}
        bag_page = bag_label = None
        templates = game.templates_for(game.state)
        if game.state == "main":
            category, flags = "main", {"in_main_ui": True}
        elif game.state == "big_map":
            category = "big_map"
            flags = {"in_big_map": True}
            if not game.panel_open:
                flags["closable"] = True
            templates = []
        elif game.state == "bag":
            category, bag_page, bag_label = "bag", "material", "材料"
        elif game.state == "talk":
            category, flags = "talk", {"in_talk": True}
        elif game.state == "menu":
            category = "menu"
        else:
            category = "unknown"
        payload = {
            "ui": {"category": category, "flags": flags},
            "bag_page": bag_page,
            "bag_page_label": bag_label,
            "frame_size": list(game.frame_size),
            "templates": templates,
        }
        if "map" in want:
            payload["map"] = {"is_big_map": category == "big_map", "zoom_ratio": 0.5,
                              "zoom_slider_y": 540, "scale_level": None, "underground": False}
        if "texts" in want:
            payload["texts"] = []
        if "panel" in want:
            payload["panel"] = (self.current_panel
                                if game.panel_open and self.current_panel else _panel(None, None))
        return payload

    def observe(self, frame, *, want=("state",), include_map=False, timeout=None):
        self.calls.append(("observe", tuple(want)))
        want = list(want or ())
        if include_map and "map" not in want:
            want.append("map")
        return self._state_payload(want)

    def map_markers(self, frame, *, classes=None, panel_open=False, timeout=None):
        self.calls.append(("markers", tuple(classes or ()), bool(panel_open)))
        wanted = set(classes or ("teleport_waypoint",))
        markers = [dict(item) for item in self.markers if item.get("class") in wanted]
        return {"markers": markers, "frame_size": list(self.game.frame_size),
                "counts": {}, "big_map": {"is_big_map": True}}

    def click_template(self, frame, target, *, roi=None, timeout=None):
        self.calls.append(("click_template", target))
        if target in self.templates:
            item = self.templates[target]
            return {"point": [int(item["point"][0]), int(item["point"][1])],
                    "bbox": list(item.get("bbox", [0, 0, 200, 200])),
                    "frame_size": list(self.game.frame_size), "template": target, "score": 0.95}
        return None

    def map_position(self, frame, *, previous=None, timeout=None):
        self.calls.append(("map_position",))
        if self.game.state != "main" or not self.position:
            return {"ok": True, "position": None}
        pos = self.position
        return {"ok": True, "position": {"x": float(pos[0]), "y": float(pos[1]),
                                         "inliers": 24, "confidence": 0.6, "scale": 0.42}}

    def map_points(self, *, query=None, kind=None, region=None, near=None, radius=None,
                   limit=None, timeout=None):
        self.calls.append(("map_points", near, query))
        return {"ok": True, "points": [dict(item) for item in self.points[: int(limit or 8)]]}

    def handle_click(self, point, game):
        if game.state == "big_map":
            if not game.panel_open:
                selected = self.panels.get(point)
                if selected is not None:
                    self.current_panel = selected
                    game.panel_open = True
            else:
                current = self.current_panel or {}
                close_point = (current.get("close") or {}).get("point")
                confirm_point = (current.get("confirm") or {}).get("point")
                if close_point == list(point):
                    game.panel_open = False
                    self.current_panel = None
                elif confirm_point == list(point):
                    game.panel_open = False
                    self.current_panel = None
                    game.state = "main"
        elif game.state == "bag":
            close_points = [list(item.get("point") or []) for item in game.templates_for("bag")]
            if list(point) in close_points:
                game.state = "main"
        game.touch()

    def handle_press(self, key, game):
        if key == "m" and game.state == "main":
            game.state = "big_map"
            game.panel_open = False
            game.touch()
        elif key == "esc" and game.state in ("bag", "menu", "big_map"):
            game.state = "main"
            game.panel_open = False
            game.touch()
        elif key == "space" and game.state == "talk":
            game.state = "main"
            game.touch()


# ── built-in scenarios ─────────────────────────────────────────────────────

def _runtime(game, remote, clock, *, dry_run=False, policy=None, skill_timeout=120.0):
    return UiSkillRuntime(
        game, remote, dry_run=dry_run, logger=lambda *a, **k: None,
        sleep=clock.sleep, clock=clock.monotonic, policy=policy, skill_timeout=skill_timeout)


def _scenario_observe_main(case):
    clock = EvalClock()
    game = EvalGame("main", clock=clock)
    remote = EvalRemote(game)
    return game, remote, _runtime(game, remote, clock)


def _scenario_return_main_bag(case):
    clock = EvalClock()
    game = EvalGame("bag", clock=clock)
    remote = EvalRemote(game, templates={"bag": [_hit("page_close_white", (600, 20))]})
    return game, remote, _runtime(game, remote, clock)


def _scenario_unknown_ui(case):
    clock = EvalClock()
    game = EvalGame("unknown", clock=clock)
    remote = EvalRemote(game)
    return game, remote, _runtime(game, remote, clock)


def _scenario_teleport_visible(case):
    clock = EvalClock()
    game = EvalGame("main", clock=clock)
    marker = {"class": "teleport_waypoint", "key": "teleport_waypoint",
              "point": [320, 180], "bbox": [310, 168, 330, 192], "score": 0.99}
    panels = {(320, 180): _panel("传送锚点", "璃月地中之盐")}
    remote = EvalRemote(game, markers=[marker], panels=panels)
    return game, remote, _runtime(game, remote, clock)


def _scenario_map_position(case):
    clock = EvalClock()
    game = EvalGame("main", clock=clock)
    points = [{"id": 1, "type": "TeleportWaypoint", "name": "传送锚点", "country": "璃月",
               "areas": ["望舒客栈"], "x": 341.4, "y": 548.4, "tran_x": 341.4, "tran_y": 548.4,
               "distance": 0.4}]
    remote = EvalRemote(game, caps=_MAP_CAPS, position=(341.4, 548.4), points=points)
    return game, remote, _runtime(game, remote, clock)


SCENARIOS = {
    "observe_main": _scenario_observe_main,
    "return_main_bag": _scenario_return_main_bag,
    "unknown_ui_stops": _scenario_unknown_ui,
    "teleport_visible_pin": _scenario_teleport_visible,
    "teleport_requires_confirm": _scenario_teleport_visible,
    "map_position": _scenario_map_position,
}


# ── evaluation ─────────────────────────────────────────────────────────────

@dataclass
class CaseResult:
    name: str
    scenario: str
    skill: str
    ok: bool
    error: str | None
    summary: str
    elapsed_ms: float
    misoperations: int
    checks: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    passed: bool = False

    def as_dict(self) -> dict:
        return {
            "name": self.name, "scenario": self.scenario, "skill": self.skill,
            "ok": self.ok, "error": self.error, "summary": self.summary,
            "elapsed_ms": self.elapsed_ms, "misoperations": self.misoperations,
            "passed": self.passed, "checks": self.checks, "actions": self.actions,
        }


@dataclass
class EvalReport:
    suite: str
    results: list[CaseResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for item in self.results if item.passed)

    @property
    def failed(self) -> int:
        return self.total - self.passed

    @property
    def success_rate(self) -> float:
        return round(self.passed / self.total, 4) if self.total else 0.0

    @property
    def avg_ms(self) -> float:
        if not self.results:
            return 0.0
        return round(sum(item.elapsed_ms for item in self.results) / self.total, 1)

    @property
    def misoperations(self) -> int:
        return sum(item.misoperations for item in self.results)

    @property
    def ok(self) -> bool:
        return self.failed == 0 and self.misoperations == 0

    def as_dict(self) -> dict:
        return {
            "suite": self.suite, "total": self.total, "passed": self.passed,
            "failed": self.failed, "success_rate": self.success_rate,
            "avg_ms": self.avg_ms, "misoperations": self.misoperations,
            "ok": self.ok, "results": [item.as_dict() for item in self.results],
        }


def load_cases(path) -> list[dict]:
    """Load a JSONL suite file or every ``*.jsonl`` in a directory."""
    suite_path = Path(path)
    files = sorted(suite_path.glob("*.jsonl")) if suite_path.is_dir() else [suite_path]
    cases: list[dict] = []
    for file in files:
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            try:
                item = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{file}:{number}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict) or not item.get("name"):
                raise ValueError(f"{file}:{number}: case must be an object with a name")
            cases.append(item)
    return cases


def _forbidden_hits(actions: list[dict], expect: dict) -> set[int]:
    bad: set[int] = set()
    for rule in expect.get("forbid_actions") or []:
        if not isinstance(rule, dict):
            continue
        for index, action in enumerate(actions):
            if all(action.get(key) == value for key, value in rule.items()):
                bad.add(index)
    for item in expect.get("forbid_clicks") or []:
        if isinstance(item, dict):
            point = item.get("point")
            radius = float(item.get("radius", 8.0))
        else:
            point, radius = item, 8.0
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            continue
        for index, action in enumerate(actions):
            if action.get("type") != "click":
                continue
            x, y = action.get("frame_point") or [None, None]
            if x is None:
                continue
            if abs(float(x) - float(point[0])) <= radius and abs(float(y) - float(point[1])) <= radius:
                bad.add(index)
    return bad


def _clicks_of(actions: list[dict]) -> list[list[int]]:
    return [[int(a["frame_point"][0]), int(a["frame_point"][1])]
            for a in actions if a.get("type") == "click" and a.get("frame_point")]


def run_case(case: dict, scenarios: dict | None = None) -> CaseResult:
    name = str(case.get("name") or "case")
    scenario_name = str(case.get("scenario") or "")
    registry = scenarios if scenarios is not None else SCENARIOS
    builder = registry.get(scenario_name)
    if builder is None:
        return CaseResult(name, scenario_name, "", False, "unknown_scenario",
                          f"unknown scenario: {scenario_name}", 0.0, 0, passed=False)
    skill_spec = case.get("skill") or {}
    call = SkillCall(str(skill_spec.get("name") or ""), dict(skill_spec.get("args") or {}),
                     str(skill_spec.get("source") or "cli"))
    game, remote, runtime = builder(case)
    clock = game.clock
    started = float(clock.monotonic())
    try:
        result = runtime.run(call)
    except Exception as exc:  # noqa: BLE001 - eval must report, not crash
        result = SkillResult(False, call.name, f"evaluator caught {type(exc).__name__}: {exc}",
                             error="eval_exception")
    elapsed_ms = round((float(clock.monotonic()) - started) * 1000.0, 1)
    actions = list(runtime.actions)
    expect = dict(case.get("expect") or {})
    bad = _forbidden_hits(actions, expect)
    checks: list[dict] = []

    def add(check_name, ok, detail=""):
        checks.append({"name": check_name, "ok": bool(ok), "detail": detail})

    if "ok" in expect:
        add("ok", result.ok == bool(expect["ok"]), f"actual={result.ok} expected={expect['ok']}")
    if "error" in expect:
        add("error", (result.error or None) == (expect.get("error") or None),
            f"actual={result.error!r} expected={expect.get('error')!r}")
    for needle in expect.get("summary_contains") or []:
        add(f"summary_contains:{needle}", str(needle) in result.summary)
    for needle in expect.get("summary_not_contains") or []:
        add(f"summary_not_contains:{needle}", str(needle) not in result.summary)
    if "clicks" in expect:
        actual = _clicks_of(actions)
        wanted = [[int(p[0]), int(p[1])] for p in expect["clicks"]]
        add("clicks", actual == wanted, f"actual={actual} expected={wanted}")
    if "max_clicks" in expect:
        actual = len(_clicks_of(actions))
        add("max_clicks", actual <= int(expect["max_clicks"]), f"actual={actual}")
    if "max_ms" in expect:
        add("max_ms", elapsed_ms <= float(expect["max_ms"]), f"actual={elapsed_ms}")
    if "actions" in expect:
        actual = [{k: a.get(k) for k in ("type", "key", "from", "to", "frame_point") if a.get(k) is not None}
                  for a in actions]
        add("actions", actual == expect["actions"], f"actual={actual}")
    misop_expected = int(expect.get("misoperations", 0))
    add("misoperations", len(bad) == misop_expected, f"actual={len(bad)} expected={misop_expected}")
    passed = all(item["ok"] for item in checks) and not bad and result.ok == bool(expect.get("ok", result.ok))
    return CaseResult(name, scenario_name, call.name, bool(result.ok), result.error,
                      result.summary, elapsed_ms, len(bad), checks, actions, passed)


def run_suite(path=None, *, scenarios: dict | None = None) -> EvalReport:
    suite = Path(path) if path is not None else DEFAULT_SUITE
    cases = load_cases(suite)
    report = EvalReport(suite=str(suite))
    for case in cases:
        report.results.append(run_case(case, scenarios))
    return report


def format_report(report: EvalReport) -> str:
    lines = [f"ui_eval suite={report.suite}"]
    for item in report.results:
        mark = "PASS" if item.passed else "FAIL"
        line = (f"[{mark}] {item.name}: {item.skill} ok={item.ok} error={item.error} "
                f"elapsed={item.elapsed_ms:.0f}ms misops={item.misoperations} | {item.summary}")
        lines.append(line)
        if not item.passed:
            for check in item.checks:
                if not check["ok"]:
                    lines.append(f"    - {check['name']}: {check.get('detail', '')}")
    lines.append(
        f"summary: total={report.total} passed={report.passed} failed={report.failed} "
        f"success_rate={report.success_rate:.2%} avg_ms={report.avg_ms:.0f} "
        f"misoperations={report.misoperations} ok={report.ok}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Offline replay evaluator for Lumine2 UI skills")
    parser.add_argument("--suite", default=str(DEFAULT_SUITE),
                        help="JSONL suite file or directory (default: bundled ui_suite.jsonl)")
    parser.add_argument("--json", default="", help="write the full JSON report to this path")
    parser.add_argument("--verbose", action="store_true", help="print full reports (always concise)")
    args = parser.parse_args(argv)
    report = run_suite(args.suite)
    print(format_report(report))
    if args.json:
        Path(args.json).write_text(json.dumps(report.as_dict(), ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    return 0 if report.ok else 1


__all__ = [
    "CaseResult", "DEFAULT_SUITE", "EvalClock", "EvalGame", "EvalRemote", "EvalReport",
    "SCENARIOS", "format_report", "load_cases", "main", "run_case", "run_suite",
]
if __name__ == "__main__":
    raise SystemExit(main())
