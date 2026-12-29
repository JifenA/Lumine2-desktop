# -*- coding: utf-8 -*-
"""Live reasoning-chain monitor for Lumine2 client runs.

Watches a client ``execution.jsonl`` (local or on a remote host via scp) and,
for every new inference step, saves the input screenshot, the full reasoning
chain (``thought`` / ``raw_output``), the executed action and any UI-skill
calls.  It also runs lightweight *supervision heuristics* that flag the
failure modes seen on long Genshin runs (dead-air loops, repeated actions on a
frozen screen, long thought-less stretches).

Outputs (under ``--out``):
    frames/step_XXX.jpg     per-step screenshots (1280x720 model input frame)
    reasoning_chain.md      appended human-readable chain with alerts
    steps.json              structured list of all processed steps
    report.html             self-contained dashboard (relative image links)
    .monitor_state.json     incremental polling state

Usage:
    python tools/monitor_run.py --jsonl path/to/execution.jsonl --out .run_mon
    python tools/monitor_run.py --remote klvf-16:D:/Lumine2/ui_click_out/run_x/execution.jsonl \
        --out .run_mon --follow --interval 5
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import subprocess
import sys
import time
from pathlib import Path

ALERT_EMPTY_STREAK = 8
ALERT_SAME_ACTION_STREAK = 10
ALERT_STATIC_SCREEN_STREAK = 12
ALERT_NO_THOUGHT_STEPS = 40
STATIC_SCREEN_DIFF = 0.35   # mean abs diff (0-255, 64x36 gray) below this = static
DANGER_WORDS = ("供奉", "全部供奉", "购买", "兑换", "分解", "祈愿", "充值", "消耗原石", "相遇之缘")


def _now():
    return time.strftime("%H:%M:%S")


def compress_action(action) -> str:
    """Compact one step's 6-slice action into ``dx,dy+keys xN ...`` groups."""
    if not action:
        return "(无)"
    groups = []
    for slice_action in action:
        try:
            mouse, keys = slice_action
        except Exception:
            continue
        dx, dy = int(mouse[0]), int(mouse[1])
        wheel = int(mouse[2]) if len(mouse) > 2 else 0
        key_text = "+".join(str(k) for k in keys) if keys else ""
        move = ""
        if dx or dy:
            move = f"mouse({dx:+d},{dy:+d})"
        if wheel:
            move += f"wheel({wheel:+d})"
        label = "&".join(part for part in (move, key_text) if part) or "idle"
        if groups and groups[-1][0] == label:
            groups[-1][1] += 1
        else:
            groups.append([label, 1])
    return " ".join(f"{label}x{n}" for label, n in groups)


def _frame_gray(frame):
    """Return a tiny grayscale list usable for static-screen detection."""
    from PIL import Image

    image = Image.open(io.BytesIO(frame)).convert("L").resize((64, 36))
    data = list(image.getdata())
    return data


def _frame_diff(a, b):
    if not a or not b or len(a) != len(b):
        return None
    return sum(abs(x - y) for x, y in zip(a, b)) / float(len(a))


class Monitor:
    def __init__(self, out_dir: Path, *, jsonl: Path | None = None, remote: str | None = None,
                 title: str = "Run"):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "frames").mkdir(exist_ok=True)
        self.local_jsonl = Path(jsonl) if jsonl else self.out / "pulled_execution.jsonl"
        self.remote = remote
        self.title = title
        self.state_path = self.out / ".monitor_state.json"
        state = {}
        if self.state_path.is_file():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:
                state = {}
        self.processed = int(state.get("processed", 0))
        self.steps: list[dict] = list(state.get("steps", [])) if state.get("out") == str(self.out) else []
        self.prev_gray = None
        self.last_gray = None
        self.empty_streak = 0
        self.static_streak = 0
        self.same_action_streak = 0
        self.last_action_label = None
        self.thought_gap = 0
        self.skill_failed = False
        self.bare_takeover_alerted = False
        self.alerts: list[str] = []
        self._md_header()

    # ── IO ────────────────────────────────────────────────────────────────
    def _md_header(self):
        md = self.out / "reasoning_chain.md"
        if not md.exists() or md.stat().st_size == 0:
            md.write_text(
                f"# {self.title} — 推理链监控记录\n\n"
                "每步包含：截图（frames/）、时间、模型思考链（reasoning）、动作、状态与监控告警。\n\n",
                encoding="utf-8",
            )

    def pull(self):
        if not self.remote:
            return True
        host, _, path = self.remote.partition(":")
        try:
            subprocess.run(["scp", "-q", f"{host}:{path}", str(self.local_jsonl)],
                           check=True, timeout=25)
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[{_now()}] pull failed: {exc}", flush=True)
            return False

    def read_new(self) -> list[dict]:
        if not self.local_jsonl.is_file():
            return []
        rows = []
        with self.local_jsonl.open("r", encoding="utf-8", errors="replace") as fh:
            for index, line in enumerate(fh):
                if index < self.processed:
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    break  # incomplete trailing line; retry next poll
        return rows

    # ── per-step processing ───────────────────────────────────────────────
    def process(self, row: dict):
        step = int(row.get("step") or (self.processed + 1))
        entry: dict = {
            "step": step,
            "wall_time": row.get("wall_time"),
            "action_status": row.get("action_status"),
            "discard_reason": row.get("discard_reason"),
            "inference_latency_ms": row.get("inference_latency_ms"),
            "thought": (row.get("thought") or "").strip(),
            "raw_output": row.get("raw_output"),
            "action": row.get("action_string") or row.get("action") or [],
            "ui_skill_calls": row.get("ui_skill_calls"),
            "ui_skill": row.get("ui_skill"),
            "error": row.get("error"),
            "ui_click": row.get("ui_click"),
            "alerts": [],
        }
        entry["action_text"] = compress_action(entry["action"])

        frame = row.get("processed_frame")
        gray = None
        frame_name = None
        if frame:
            frame_name = f"frames/step_{step:03d}.jpg"
            try:
                raw = base64.b64decode(frame)
                (self.out / frame_name).write_bytes(raw)
                gray = _frame_gray(raw)
            except Exception:
                gray = None
        entry["frame"] = frame_name

        alerts = entry["alerts"]
        if entry["action_text"] == "idle" or entry["action_text"] == "(无)":
            self.empty_streak += 1
        else:
            self.empty_streak = 0
        if entry["thought"]:
            self.thought_gap = 0
        else:
            self.thought_gap += 1
        if gray is not None and self.prev_gray is not None:
            diff = _frame_diff(self.prev_gray, gray)
            if diff is not None and diff < STATIC_SCREEN_DIFF:
                self.static_streak += 1
            else:
                self.static_streak = 0
        elif gray is not None:
            self.static_streak = 0
        if entry["action_text"] == self.last_action_label and entry["action_text"] not in ("idle", "(无)"):
            self.same_action_streak += 1
        else:
            self.same_action_streak = 0
        self.last_action_label = entry["action_text"]
        if self.empty_streak >= ALERT_EMPTY_STREAK:
            alerts.append(f"连续 {self.empty_streak} 步零动作（模型在等待/卡住，画面可能已可操作）")
        if self.static_streak >= ALERT_STATIC_SCREEN_STREAK:
            alerts.append(f"连续 {self.static_streak} 步画面几乎静止（可能陷入无效操作循环）")
        if self.same_action_streak >= ALERT_SAME_ACTION_STREAK:
            alerts.append(f"连续 {self.same_action_streak} 步重复同一动作：{entry['action_text']}")
        if self.thought_gap >= ALERT_NO_THOUGHT_STEPS:
            alerts.append(f"已连续 {self.thought_gap} 步没有思考输出（推理链缺失，可能沿用旧判断）")
        if entry["error"]:
            alerts.append(f"模型/推理错误：{entry['error']}")
        skill_meta = entry.get("ui_skill")
        skill_ok = None
        if isinstance(skill_meta, dict):
            result = skill_meta.get("result")
            if isinstance(result, dict):
                skill_ok = bool(result.get("ok"))
                if not skill_ok:
                    self.skill_failed = True
                    alerts.append(f"技能 {skill_meta.get('name')} 执行失败："
                                  f"{result.get('error')} {str(result.get('summary') or '')[:80]}")
        elif entry.get("ui_skill_calls"):
            entry["skill_call_only"] = True
        if self.skill_failed and skill_ok is None and not entry.get("ui_skill_calls"):
            if entry["action_text"] not in ("idle", "(无)") and not self.bare_takeover_alerted:
                self.bare_takeover_alerted = True
                alerts.append("技能失败后模型改用裸鼠标/键盘接管，存在误操作风险（供奉/购买/分解等）")
        haystack = entry["thought"] + " " + entry["action_text"]
        hit_words = [word for word in DANGER_WORDS if word in haystack]
        if hit_words:
            alerts.append("思考/动作出现高风险操作词：" + "、".join(hit_words))
        if self.prev_gray is not None and gray is not None:
            entry["frame_diff"] = round(_frame_diff(self.prev_gray, gray) or 0.0, 2)
        self.prev_gray = gray

        self.steps.append(entry)
        self.processed += 1
        self.log_entry(entry)
        if alerts:
            self.alerts.append(f"step {step}: {alerts[-1]}")

    def log_entry(self, entry: dict):
        stamp = (entry.get("wall_time") or "")[11:19]
        lat = entry.get("inference_latency_ms")
        lat_text = f" {lat / 1000:.2f}s" if isinstance(lat, (int, float)) else ""
        print(f"[{stamp or _now()}] step {entry['step']:>4} {entry['action_status'] or '-'}{lat_text}", flush=True)
        if entry["thought"]:
            print(f"    推理: {entry['thought']}", flush=True)
        print(f"    动作: {entry['action_text']}", flush=True)
        calls = entry.get("ui_skill_calls")
        if calls:
            print(f"    技能调用: {json.dumps(calls, ensure_ascii=False)}", flush=True)
        skill = entry.get("ui_skill")
        if isinstance(skill, dict):
            print(f"    技能结果: {json.dumps(skill, ensure_ascii=False)[:400]}", flush=True)
        for alert in entry["alerts"]:
            print(f"    ⚠ 告警: {alert}", flush=True)
        md = self.out / "reasoning_chain.md"
        with md.open("a", encoding="utf-8") as fh:
            fh.write(f"## Step {entry['step']} · {stamp or entry.get('wall_time') or '-'} · "
                     f"`{entry['action_status']}`{lat_text}\n\n")
            if entry["frame"]:
                fh.write(f"![step {entry['step']}]({entry['frame']})\n\n")
            if entry["thought"]:
                fh.write(f"**推理链**：{entry['thought']}\n\n")
            fh.write(f"- 动作：`{entry['action_text']}`\n")
            if calls:
                fh.write(f"- 技能调用：`{json.dumps(calls, ensure_ascii=False)}`\n")
            if isinstance(skill, dict):
                fh.write(f"- 技能结果：`{json.dumps(skill, ensure_ascii=False)[:600]}`\n")
            if entry.get("discard_reason"):
                fh.write(f"- 丢弃原因：{entry['discard_reason']}\n")
            if entry.get("error"):
                fh.write(f"- 错误：{entry['error']}\n")
            for alert in entry["alerts"]:
                fh.write(f"- ⚠ **监控告警**：{alert}\n")
            fh.write("\n")

    def save(self, write_report: bool = False):
        state = {"processed": self.processed, "out": str(self.out), "steps": self.steps}
        self.state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        (self.out / "steps.json").write_text(json.dumps(self.steps, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
        if write_report:
            self.write_html()

    def write_html(self):
        rows = []
        for entry in self.steps:
            thought = (entry.get("thought") or "").replace("<", "&lt;").replace(">", "&gt;")
            action = entry.get("action_text") or ""
            alerts = "".join(f"<div class='alert'>⚠ {a}</div>" for a in entry.get("alerts") or [])
            calls = entry.get("ui_skill_calls")
            calls_html = (f"<div class='calls'>技能：{json.dumps(calls, ensure_ascii=False)}</div>"
                          if calls else "")
            frame = entry.get("frame")
            img = f"<img loading='lazy' src='{frame}'>" if frame else ""
            stamp = (entry.get("wall_time") or "")[11:19]
            rows.append(
                f"<div class='step {'alert' if entry.get('alerts') else ''}'>"
                f"<div class='meta'>#{entry['step']} · {stamp} · {entry.get('action_status') or '-'}"
                f"{' · ' + str(entry['discard_reason']) if entry.get('discard_reason') else ''}</div>"
                f"{img}<div class='body'><div class='thought'>{thought or '<i>（本步无思考输出）</i>'}</div>"
                f"<div class='action'>动作：<code>{action}</code></div>{calls_html}{alerts}</div></div>"
            )
        html = (
            "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            f"<title>{self.title} 推理链监控</title><style>"
            "body{font-family:system-ui,'Segoe UI','Microsoft YaHei',sans-serif;background:#0f1216;color:#e6e9ef;margin:0;padding:24px}"
            "h1{font-size:20px;margin:0 0 4px}.sub{color:#8b95a5;margin-bottom:18px;font-size:13px}"
            ".step{display:grid;grid-template-columns:340px 1fr;gap:16px;background:#171c23;border:1px solid #232b36;"
            "border-radius:10px;padding:12px;margin-bottom:12px}.step.alert{border-color:#b45309;background:#1f1a12}"
            ".step img{width:340px;border-radius:6px;display:block;background:#000}"
            ".meta{grid-column:1/-1;color:#8fb7ff;font-size:12px;font-family:ui-monospace,Consolas,monospace}"
            ".thought{white-space:pre-wrap;line-height:1.65;font-size:15px;margin-bottom:8px}"
            ".action{color:#a7f3d0;font-size:13px}.calls{color:#fde68a;font-size:13px;margin-top:6px}"
            ".alert{color:#fbbf24;font-size:13px;margin-top:6px;font-weight:600}"
            "code{background:#0b0e12;padding:2px 6px;border-radius:4px}"
            "@media(max-width:900px){.step{grid-template-columns:1fr}.step img{width:100%}}"
            "</style></head><body>"
            f"<h1>{self.title} — 推理链监控</h1>"
            f"<div class='sub'>共 {len(self.steps)} 步 · 告警 {len(self.alerts)} 条 · 每步截图为模型推理输入帧（1280×720）</div>"
            + "".join(rows) + "</body></html>"
        )
        (self.out / "report.html").write_text(html, encoding="utf-8")

    def summary(self):
        statuses: dict[str, int] = {}
        for entry in self.steps:
            key = entry.get("action_status") or "-"
            statuses[key] = statuses.get(key, 0) + 1
        thoughts = sum(1 for entry in self.steps if entry.get("thought"))
        return {
            "steps": len(self.steps),
            "thoughts": thoughts,
            "statuses": statuses,
            "alerts": len(self.alerts),
            "alert_examples": self.alerts[:10],
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Monitor a Lumine2 client run's reasoning chain.")
    parser.add_argument("--jsonl", type=Path, help="local execution.jsonl path")
    parser.add_argument("--remote", help="host:path of remote execution.jsonl (uses scp)")
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument("--title", default="Run")
    parser.add_argument("--follow", action="store_true", help="keep polling for new steps")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--max-wait", type=float, default=0.0, help="stop following after N seconds (0=unlimited)")
    parser.add_argument("--idle-stop", type=float, default=0.0,
                        help="stop following after N seconds without new steps (0=off)")
    parser.add_argument("--html", action="store_true", help="write report.html at the end")
    args = parser.parse_args(argv)

    monitor = Monitor(args.out, jsonl=args.jsonl, remote=args.remote, title=args.title)
    started = time.time()
    last_change = time.time()
    while True:
        if args.remote:
            monitor.pull()
        new_rows = monitor.read_new()
        for row in new_rows:
            monitor.process(row)
        if new_rows:
            last_change = time.time()
            monitor.save(write_report=args.html and not args.follow)
        if not args.follow:
            # drain any partial remaining rows after the final pull
            monitor.save(write_report=True)
            print(json.dumps(monitor.summary(), ensure_ascii=False), flush=True)
            return 0
        if args.max_wait and time.time() - started >= args.max_wait:
            break
        if args.idle_stop and time.time() - last_change >= args.idle_stop:
            break
        time.sleep(args.interval)
    monitor.save(write_report=True)
    print(json.dumps(monitor.summary(), ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
