"""UI target resolution and precise clicking helpers.

Lumine2's fine-tuned action protocol only emits relative mouse deltas, which
drift on 2D game menus (Windows pointer acceleration, unknown in-game
sensitivity, screen edges).  This module implements the client-side half of a
precision UI click path:

1. OCR the game client frame (RapidOCR, local to the game PC).
2. Parse the click target out of the model's thought (explicit
   ``<ui_click>text</ui_click>`` directive, or the quoted UI label the model
   already writes in its plans, e.g. ``点击左侧的「委托」页签``).
3. Match that label against OCR boxes and resolve a client-frame centre point.
4. Move the real cursor with ``SetCursorPos`` (pixel exact), verify it landed,
   click with ``SendInput`` and (optionally) verify the frame changed.

Nothing in here touches the network or the model server; callers decide when
to use it and fall back to the relative action when resolution fails.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
import os
import re
import threading
import time


# Explicit thought directives.  Intentionally short, plain tags so they can sit
# inside the model's existing <|thought_start|> ... <|thought_end|> block.
UI_CLICK_TAG = "ui_click"
UI_LOOK_TAG = "ui_look"
_DIRECTIVE_RE = re.compile(r"<(ui_click|ui_look)>(.*?)</\1>", re.DOTALL | re.IGNORECASE)

# Fallback: quoted labels in the model's natural-language plan.
_QUOTE_RE = re.compile(r"[「『“\"《]([^」』”\"》\n]{1,24})[」』”\"》]")
# Fallback: "点击关闭按钮" / "点击左侧的委托页签" style phrases without quotes.
_PHRASE_RE = re.compile(
    r"(?:点击|点开|打开|选择|按下|选中|点到)"
    r"(?:屏幕|画面|界面|页面|左侧|右侧|上方|下方|顶部|底部|中间|右上角|右下角|左上角|左下角|角落|的|中)*"
    r"([\u4e00-\u9fffA-Za-z0-9]{1,12}(?:按钮|页签|标签|图标|选项|入口|选项框|头像))"
)

# Words that describe the kind of UI control rather than its label.  They are
# stripped from the target before OCR matching ("领取奖励按钮" -> "领取奖励").
_TARGET_SUFFIXES = (
    "选项框", "按钮图标", "按钮", "页签", "标签", "选项", "图标", "入口", "头像", "按键", "键",
)
_TARGET_PREFIXES = ("点击", "点开", "打开", "选择", "按下", "选中", "点到", "目标", "按钮", "页签")

# Values that are never useful as OCR targets even if quoted.
_NON_TARGET_WORDS = frozenset({
    "x", "o", "ok", "yes", "no", "ui", "ui_click", "ui_look", "tool", "call",
    "点击", "按钮", "页签", "图标", "目标", "画面", "界面",
})


@dataclass(frozen=True)
class OcrItem:
    """One recognised text box in client-frame pixels (origin top-left)."""

    text: str
    bbox: tuple[int, int, int, int]  # x0, y0, x1, y1
    score: float = 1.0

    @property
    def center(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bbox
        return ((x0 + x1) // 2, (y0 + y1) // 2)

    @property
    def width(self) -> int:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> int:
        return self.bbox[3] - self.bbox[1]

    def as_dict(self) -> dict:
        return {"text": self.text, "bbox": list(self.bbox), "score": round(float(self.score), 3)}


@dataclass(frozen=True)
class UiDirective:
    """A parsed thought directive or fallback target mention."""

    kind: str  # "click" or "look"
    target: str
    explicit: bool = False

    def as_dict(self) -> dict:
        return {"kind": self.kind, "target": self.target, "explicit": self.explicit}


@dataclass(frozen=True)
class TextMatch:
    item: OcrItem
    score: float
    point: tuple[int, int]

    def as_dict(self) -> dict:
        return {"text": self.item.text, "bbox": list(self.item.bbox),
                "point": list(self.point), "score": round(float(self.score), 3)}


def normalize_text(text: str) -> str:
    """Fold width/spacing and drop decorative punctuation for comparisons."""
    if not text:
        return ""
    out = []
    for char in text:
        code = ord(char)
        if code == 0x3000:  # ideographic space
            continue
        if 0xFF01 <= code <= 0xFF5E:  # full-width ASCII
            char = chr(code - 0xFEE0)
        if char.isspace() or char in "，,。.、；;：:！!？?·•-—_/\\|()（）[]【】<>《》「」『』“”\"'":
            continue
        out.append(char.casefold())
    return "".join(out)


def strip_target_suffix(text: str) -> str:
    """Trim control-kind words around a UI label, keeping the label itself."""
    value = (text or "").strip()
    value = re.sub(r"^(?:请|先|再|然后)?", "", value)
    changed = True
    while changed and value:
        changed = False
        for prefix in _TARGET_PREFIXES:
            if value.startswith(prefix) and len(value) > len(prefix):
                value = value[len(prefix):]
                changed = True
                break
        for suffix in _TARGET_SUFFIXES:
            if value.endswith(suffix) and len(value) > len(suffix):
                value = value[:-len(suffix)]
                changed = True
                break
    return value.strip()


def _plausible_target(text: str) -> bool:
    key = normalize_text(text)
    if len(key) < 1 or len(key) > 16:
        return False
    return key not in _NON_TARGET_WORDS


def parse_ui_directives(thought: str) -> list[UiDirective]:
    """Return UI directives found in a model thought, most authoritative first.

    Explicit <ui_click>/<ui_look> tags win.  When the model does not emit them
    (current checkpoint usually ignores the format request) the parser falls
    back to quoted UI labels and "点击...按钮/页签" phrases the model already
    writes on its own.
    """
    if not thought:
        return []
    explicit: list[UiDirective] = []
    for match in _DIRECTIVE_RE.finditer(thought):
        tag = match.group(1).lower()
        kind = "click" if tag == UI_CLICK_TAG else "look"
        target = re.sub(r"\s+", " ", match.group(2)).strip().strip("「」『』“”\"'《》")
        if target and len(target) <= 40:
            explicit.append(UiDirective(kind, target, explicit=True))
    if any(directive.kind == "click" for directive in explicit):
        seen, unique = set(), []
        for directive in explicit:
            key = (directive.kind, directive.target)
            if key not in seen:
                seen.add(key)
                unique.append(directive)
        return unique

    fallback: list[UiDirective] = list(explicit)
    seen = {(directive.kind, directive.target) for directive in fallback}

    def add(target: str):
        target = target.strip()
        if not _plausible_target(target):
            return
        key = ("click", target)
        if key not in seen:
            seen.add(key)
            fallback.append(UiDirective("click", target, explicit=False))

    # Quoted labels preserve plan order.
    for match in _QUOTE_RE.finditer(thought):
        add(match.group(1))
    for match in _PHRASE_RE.finditer(thought):
        add(match.group(1))
    return fallback


_UI_CALL_RE = re.compile(r"<ui_call\b([^>]*?)(?:/>|>(.*?)</ui_call\s*>)", re.DOTALL | re.IGNORECASE)
_UI_CALL_NAME_RE = re.compile(r"""name\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", re.IGNORECASE)


def _parse_ui_call_args(body: str) -> dict:
    raw = (body or "").strip()
    if not raw:
        return {}
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        parsed = True
    except Exception:
        value, parsed = None, False
    if parsed:
        if isinstance(value, dict):
            return {str(key): val for key, val in value.items()}
        return {}
    try:
        value = ast.literal_eval(raw)
    except Exception:
        value = None
    if isinstance(value, dict):
        return {str(key): val for key, val in value.items()}
    # Malformed JSON fallback: pull out the handful of keys skills understand.
    args: dict = {}
    match = (re.search(r"""["']?target["']?\s*[:=]\s*["']([^"']+)["']""", raw, re.IGNORECASE)
             or re.search(r"""target\s*[:=]\s*([^\s,}\]]+)""", raw, re.IGNORECASE))
    if match:
        args["target"] = match.group(1).strip().strip("「」『』“”\"'")
    match = re.search(r"""["']?region["']?\s*[:=]\s*["']([^"']+)["']""", raw, re.IGNORECASE)
    if match:
        args["region"] = match.group(1).strip().strip("「」『』“”\"'")
    match = re.search(r"""["']?max_candidates["']?\s*[:=]\s*(\d+)""", raw, re.IGNORECASE)
    if match:
        args["max_candidates"] = int(match.group(1))
    return args


def parse_ui_calls(text: str, *, source: str = "ui_call") -> list:
    """Parse ``<ui_call name="map.teleport">{...}</ui_call>`` from a thought.

    Tolerant by design: single-quoted / Python-literal / malformed JSON bodies
    still yield a call (with ``target`` recovered by regex) so the runtime can
    report a useful failure instead of silently doing nothing.
    """
    if not text:
        return []
    from lumine2_client.env.ui_skills import SkillCall

    calls = []
    seen = set()
    for match in _UI_CALL_RE.finditer(str(text)):
        attrs = match.group(1) or ""
        name_match = _UI_CALL_NAME_RE.search(attrs)
        if not name_match:
            continue
        name = next((group for group in name_match.groups() if group), "").strip()
        if not name:
            continue
        args = _parse_ui_call_args(match.group(2) or "")
        key = (name, json.dumps(args, ensure_ascii=False, sort_keys=True, default=str))
        if key in seen:
            continue
        seen.add(key)
        calls.append(SkillCall(name, args, source))
    return calls


def _text_score(target_key: str, candidate_key: str) -> float:
    if not target_key or not candidate_key:
        return 0.0
    if candidate_key == target_key:
        return 1.0
    if len(target_key) >= 2 and target_key in candidate_key:
        # "查看" matching "查看详情" is weaker than the reverse containment.
        return 0.86 + 0.08 * len(target_key) / len(candidate_key)
    if len(candidate_key) >= 2 and candidate_key in target_key:
        return 0.80 * len(candidate_key) / len(target_key)
    ratio = SequenceMatcher(None, target_key, candidate_key).ratio()
    return 0.85 * ratio if ratio >= 0.5 else 0.0


def match_text_target(target: str, items, *, min_score: float = 0.55) -> TextMatch | None:
    """Pick the OCR box whose text best matches a UI label."""
    target_key = normalize_text(strip_target_suffix(target))
    if len(target_key) < 2 or not items:
        return None
    best: tuple[float, OcrItem] | None = None
    for item in items:
        candidate_key = normalize_text(item.text)
        score = _text_score(target_key, candidate_key)
        if score <= 0.0:
            continue
        # Prefer tighter boxes and higher OCR confidence when scores tie.
        score = score + 0.01 * float(item.score)
        # A much wider box than the matched text is usually a full sentence.
        if len(candidate_key) > 2.5 * len(target_key) and candidate_key != target_key:
            score -= 0.10
        if best is None or score > best[0]:
            best = (score, item)
    if best is None or best[0] < min_score:
        return None
    return TextMatch(best[1], min(best[0], 1.0), best[1].center)


def frame_point_to_screen(point, client_rect, frame_size):
    """Map a client-frame pixel to physical screen coordinates."""
    frame_w, frame_h = frame_size
    left, top, right, bottom = client_rect
    if frame_w <= 0 or frame_h <= 0:
        raise ValueError("frame_size must be positive")
    sx = left + point[0] * (right - left) / frame_w
    sy = top + point[1] * (bottom - top) / frame_h
    sx = min(max(sx, left), right - 1)
    sy = min(max(sy, top), bottom - 1)
    return (int(round(sx)), int(round(sy)))


def format_ocr_hint(items, *, limit: int = 32) -> str:
    """Compact list of on-screen labels for the user message."""
    labels = []
    seen = set()
    for item in sorted(items, key=lambda entry: -entry.score):
        text = item.text.strip()
        key = normalize_text(text)
        if not key or key in seen or len(text) > 16:
            continue
        seen.add(key)
        labels.append(text)
        if len(labels) >= limit:
            break
    return " | ".join(labels)


def frame_change(before, after, *, roi=None, pixel_threshold: int = 20) -> dict | None:
    """Measure how strongly two same-sized frames differ (for click feedback)."""
    import numpy as np

    if before is None or after is None or before.shape != after.shape:
        return None
    a = before[..., :3] if before.ndim == 3 else before
    b = after[..., :3] if after.ndim == 3 else after
    if roi is not None:
        x0, y0, x1, y1 = (int(v) for v in roi)
        h, w = a.shape[:2]
        x0, x1 = max(0, min(w, x0)), max(0, min(w, x1))
        y0, y1 = max(0, min(h, y0)), max(0, min(h, y1))
        if x1 <= x0 or y1 <= y0:
            return None
        a, b = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    if diff.ndim == 3:
        diff = diff.max(axis=2)
    total = int(diff.size)
    if total == 0:
        return None
    return {
        "mean_abs": round(float(diff.mean()), 3),
        "max_abs": int(diff.max()),
        "changed_fraction": round(float((diff > pixel_threshold).sum()) / total, 4),
    }


_OCR_ENGINE = None
_OCR_ENGINE_LOCK = threading.Lock()
_OCR_INFER_LOCK = threading.Lock()
_OCR_WARMED = False


def _shared_ocr_engine():
    """Process-wide RapidOCR instance (model files load once, ~seconds)."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_ENGINE_LOCK:
            if _OCR_ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR

                _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def warmup_ocr_engine() -> bool:
    """Load OCR models and run one tiny inference; safe from any thread."""
    global _OCR_WARMED
    if _OCR_WARMED:
        return True
    try:
        import numpy as np

        engine = _shared_ocr_engine()
        with _OCR_INFER_LOCK:
            engine(np.zeros((64, 192, 3), dtype=np.uint8))
        _OCR_WARMED = True
        return True
    except Exception:
        return False


class RapidOcrEngine:
    """Lazy RapidOCR wrapper returning OcrItem boxes in frame pixels."""

    def __init__(self, *, min_score: float = 0.45):
        self.min_score = min_score
        self._engine = None  # tests may inject a fake engine here
        self.warmed = False
        self.warmup_error = None

    def _load(self):
        return self._engine if self._engine is not None else _shared_ocr_engine()

    def warmup(self):
        """Preload the shared engine so the first click directive is not delayed."""
        try:
            result = warmup_ocr_engine()
            self.warmed = result
            if not result:
                self.warmup_error = "warmup failed"
            return result
        except Exception as exc:  # optional dependency or model files missing
            self.warmup_error = f"{type(exc).__name__}: {exc}"
            return False

    def recognize(self, frame, *, min_score: float | None = None) -> list[OcrItem]:
        import numpy as np

        threshold = self.min_score if min_score is None else min_score
        image = np.ascontiguousarray(frame[..., :3]) if frame.ndim == 3 else frame
        engine = self._load()
        with _OCR_INFER_LOCK:
            result, _ = engine(image)
        items: list[OcrItem] = []
        for entry in result or []:
            box, text, score = entry[0], str(entry[1]), float(entry[2])
            if score < threshold or not text.strip():
                continue
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            bbox = (int(round(min(xs))), int(round(min(ys))),
                    int(round(max(xs))), int(round(max(ys))))
            if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                continue
            items.append(OcrItem(text.strip(), bbox, score))
        items.sort(key=lambda item: (item.bbox[1], item.bbox[0]))
        return items


def _wait(seconds: float, stop_event=None):
    if seconds <= 0:
        return
    if stop_event is not None:
        stop_event.wait(seconds)
    else:
        time.sleep(seconds)


def ui_click_enabled(environ=None) -> bool:
    """Whether the client enables the OCR/absolute-click path (LUMINE_UI_CLICK)."""
    env = os.environ if environ is None else environ
    return env.get("LUMINE_UI_CLICK", "1").strip().casefold() not in {"0", "false", "off", "no"}


def ui_look_model_enabled(environ=None) -> bool:
    """Whether unresolved <ui_look> directives ask the model to pick a candidate.

    Off by default: the current checkpoint cannot follow the numbered-candidate
    choice prompt under the default action grammar (tested 2026-12-24), so the
    deterministic template / OCR-label / ordinal resolver is used instead.
    """
    env = os.environ if environ is None else environ
    return env.get("LUMINE_UI_LOOK_MODEL", "0").strip().casefold() in {"1", "true", "on", "yes"}


UI_CLICK_PROMPT_SECTION = (
    "\n\n**界面精确点击（思考链工具调用）**\n"
    "需要点击界面上的文字按钮、页签、选项时，在 <|thought_start|> 的思考中像调用工具一样用 "
    "<ui_click>按钮上的文字</ui_click> 标出目标（例如 <ui_click>领取奖励</ui_click>），"
    "或直接用「」写出目标文字，例如「委托」页签；"
    "客户端会按文字精确定位并点击，不需要在动作块里计算鼠标移动。"
    "图标类目标（例如右上角关闭按钮、确认按钮、怪物头像）用 <ui_look>图标的描述</ui_look> 标出，"
    "例如 <ui_look>右上角的关闭按钮</ui_look> 或 <ui_look>讨伐列表第二个怪物头像</ui_look>；"
    "客户端会识别图标并精确点击。"
    "工具执行后会返回点击之后的新界面截图，你会在下一轮思考中看到它，请根据新界面决定下一步。"
)


def resolve_text_click(thought, items, frame_size, *, min_score: float = 0.55):
    """Resolve a click directive in ``thought`` to an OCR text target.

    Returns ``(plan, info)``: ``plan`` is None when nothing matched; otherwise
    it carries the target label, OCR box, client-frame click point and frame
    size for the executor.  ``info`` is always JSON-friendly for step logs.
    """
    directives = parse_ui_directives(thought)
    info = {"directives": [directive.as_dict() for directive in directives]}
    click_directives = [directive for directive in directives if directive.kind == "click"]
    if not click_directives:
        info["reason"] = "no_click_directive"
        return None, info
    tried = []
    for directive in click_directives:
        match = match_text_target(directive.target, items, min_score=min_score)
        tried.append({"target": directive.target, "explicit": directive.explicit,
                      "matched": bool(match)})
        if match is not None:
            plan = {
                "target": directive.target,
                "text": match.item.text,
                "bbox": list(match.item.bbox),
                "point": list(match.point),
                "score": round(float(match.score), 3),
                "explicit": directive.explicit,
                "frame_size": [int(frame_size[0]), int(frame_size[1])],
            }
            info.update(reason="ok", tried=tried)
            return plan, info
    info.update(reason="no_ocr_match", tried=tried)
    return None, info


def suppress_pointer_action(action):
    """Neutralise relative mouse movement and mouse clicks in an action batch.

    Used when the UI click executor already performs the precise click, so the
    model's open-loop dx/dy and pressed mouse buttons are not replayed.  Other
    keys (movement, interact, etc.) are preserved.
    """
    cleaned = []
    for mouse, keys in action:
        dx, dy, wheel = mouse
        cleaned.append(((0, 0, wheel), [key for key in keys if key not in ("LMB", "MMB", "RMB")]))
    return cleaned


def verify_region_unchanged(reference, live, bbox, *, pad: int = 24,
                            pixel_threshold: int = 24, max_changed: float = 0.25) -> dict:
    """Check that the label's region still looks the same in the newest live frame.

    ``bbox`` is in ``reference`` frame pixels.  ``live`` may have a different
    resolution; the region is scaled proportionally.  Used right before the
    click to avoid clicking a stale target after OCR/model latency.
    """
    import numpy as np

    if live is None or reference is None:
        return {"ok": False, "reason": "no_live_frame"}
    if reference.ndim != 3 or live.ndim != 3:
        return {"ok": False, "reason": "bad_frame"}
    ref_h, ref_w = reference.shape[:2]
    live_h, live_w = live.shape[:2]
    if ref_w <= 0 or ref_h <= 0 or live_w <= 0 or live_h <= 0:
        return {"ok": False, "reason": "bad_frame"}
    if (ref_w, ref_h) == (live_w, live_h):
        x0, y0, x1, y1 = bbox
    else:
        sx, sy = live_w / ref_w, live_h / ref_h
        x0, y0, x1, y1 = (bbox[0] * sx, bbox[1] * sy, bbox[2] * sx, bbox[3] * sy)
    x0 = max(0, int(x0) - pad)
    y0 = max(0, int(y0) - pad)
    x1 = min(live_w, int(x1) + pad)
    y1 = min(live_h, int(y1) + pad)
    if x1 <= x0 or y1 <= y0:
        return {"ok": False, "reason": "empty_region"}
    a = reference[..., :3].astype(np.int16)
    b = live[..., :3].astype(np.int16)
    if (ref_w, ref_h) != (live_w, live_h):
        # Compare in reference coordinates: sample the live region by resizing.
        import cv2

        b = cv2.resize(live[..., :3], (ref_w, ref_h), interpolation=cv2.INTER_AREA).astype(np.int16)
        a_region = a[max(0, bbox[1] - pad):min(ref_h, bbox[3] + pad),
                     max(0, bbox[0] - pad):min(ref_w, bbox[2] + pad)]
        b_region = b[max(0, bbox[1] - pad):min(ref_h, bbox[3] + pad),
                     max(0, bbox[0] - pad):min(ref_w, bbox[2] + pad)]
    else:
        a_region, b_region = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
    diff = np.abs(a_region - b_region).max(axis=2)
    total = int(diff.size)
    if total == 0:
        return {"ok": False, "reason": "empty_region"}
    changed = float((diff > pixel_threshold).sum()) / total
    mean_abs = float(diff.mean())
    return {
        "ok": changed <= max_changed,
        "changed_fraction": round(changed, 4),
        "mean_abs": round(mean_abs, 3),
        "roi": [x0, y0, x1, y1],
        "reason": "unchanged" if changed <= max_changed else "region_changed",
    }


def click_client_point(hwnd, point, *, frame_size=(1920, 1080), hold_ms=45,
                       settle_ms=60, check_cursor=True):
    """Move the real cursor to a client-frame point and left click it.

    Returns a JSON-friendly record.  Raises RuntimeError only when Windows
    rejects an input injection.
    """
    from lumine2_client.env import windows_input as inputs

    client_rect = inputs.get_client_rect_on_screen(hwnd)
    target = frame_point_to_screen(point, client_rect, frame_size)
    moved = bool(inputs.set_cursor_pos(*target))
    if not moved:
        raise RuntimeError(f"SetCursorPos({target}) failed")
    actual = inputs.get_cursor_pos()
    error = (actual[0] - target[0], actual[1] - target[1])
    if check_cursor and max(abs(error[0]), abs(error[1])) > 1:
        inputs.set_cursor_pos(*target)
        time.sleep(0.02)
        actual = inputs.get_cursor_pos()
        error = (actual[0] - target[0], actual[1] - target[1])
    time.sleep(settle_ms / 1000.0)
    if not inputs.set_mouse_button("left", True):
        raise RuntimeError("SendInput left button down failed")
    try:
        time.sleep(hold_ms / 1000.0)
    finally:
        if not inputs.set_mouse_button("left", False):
            raise RuntimeError("SendInput left button up failed")
    return {
        "frame_point": [int(point[0]), int(point[1])],
        "client_rect": list(client_rect),
        "screen_point": list(target),
        "cursor_after": list(actual),
        "cursor_error_px": [int(error[0]), int(error[1])],
        "hold_ms": hold_ms,
    }
