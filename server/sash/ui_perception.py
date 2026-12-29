"""Server-side UI perception: OCR text detection + icon grounding.

Part of the UI-click tool-use path.  The game client sends a frame screenshot
and the tool directives parsed from Lumine2's thought (``ui_click`` for text
targets, ``ui_look`` for icons).  This module runs on the GPU/CPU server so the
game PC stays a thin capture/input client:

1. RapidOCR reads every text box in the frame (labels, tabs, buttons).
2. Icon grounding:
   - icon template bank (``sash/ui_templates/``): known glyphs (close X, ...)
     matched multi-scale with ``cv2.matchTemplate``;
   - list portraits: ``Lv.xx`` OCR labels estimate the portrait centre above
     them, and ordinal phrases (``第二行第一个``) select one.
3. Directive resolution: each directive is matched against text boxes and
   icons (click tries text first, look tries icons first) and the first hit
   returns an executable plan with a frame-pixel point.

Pure module (no HTTP); ``sash.ui_service`` wraps it in FastAPI.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import threading
import time

UI_DIR = Path(__file__).resolve().parent / "ui_templates"
MANIFEST_NAME = "manifest.json"

DEFAULT_MIN_OCR_SCORE = 0.45
DEFAULT_MIN_TEMPLATE_SCORE = 0.68

_TARGET_SUFFIXES = (
    "选项框", "按钮图标", "按钮", "页签", "标签", "选项", "图标", "入口", "头像", "按键", "键",
)
_TARGET_PREFIXES = ("点击", "点开", "打开", "选择", "按下", "选中", "点到", "目标", "按钮", "页签")


@dataclass(frozen=True)
class OcrItem:
    """One recognised text box in frame pixels (origin top-left)."""

    text: str
    bbox: tuple[int, int, int, int]
    score: float = 1.0

    @property
    def center(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bbox
        return ((x0 + x1) // 2, (y0 + y1) // 2)

    def as_dict(self) -> dict:
        return {"text": self.text, "bbox": [int(v) for v in self.bbox],
                "score": round(float(self.score), 3)}


@dataclass(frozen=True)
class IconCandidate:
    index: int
    kind: str  # "template" | "avatar"
    label: str
    bbox: tuple[int, int, int, int]
    score: float

    @property
    def center(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bbox
        return ((x0 + x1) // 2, (y0 + y1) // 2)

    def with_index(self, index: int) -> "IconCandidate":
        return IconCandidate(index, self.kind, self.label, self.bbox, self.score)

    def as_dict(self) -> dict:
        return {"index": self.index, "kind": self.kind, "label": self.label,
                "bbox": [int(v) for v in self.bbox], "center": list(self.center),
                "score": round(float(self.score), 3)}


@dataclass(frozen=True)
class IconTemplate:
    key: str
    aliases: tuple[str, ...]
    image: object
    description: str = ""


def normalize_text(text: str) -> str:
    """Fold width/spacing and drop decorative punctuation for comparisons."""
    if not text:
        return ""
    out = []
    for char in text:
        code = ord(char)
        if code == 0x3000:
            continue
        if 0xFF01 <= code <= 0xFF5E:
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


def _text_score(target_key: str, candidate_key: str) -> float:
    if not target_key or not candidate_key:
        return 0.0
    if candidate_key == target_key:
        return 1.0
    if len(target_key) >= 2 and target_key in candidate_key:
        return 0.86 + 0.08 * len(target_key) / len(candidate_key)
    if len(candidate_key) >= 2 and candidate_key in target_key:
        return 0.80 * len(candidate_key) / len(target_key)
    ratio = SequenceMatcher(None, target_key, candidate_key).ratio()
    return 0.85 * ratio if ratio >= 0.5 else 0.0


def match_text_target(target: str, items, *, min_score: float = 0.55):
    """Best ``(item, score, point)`` for a UI label, or None."""
    target_key = normalize_text(strip_target_suffix(target))
    if len(target_key) < 2 or not items:
        return None
    best = None
    for item in items:
        candidate_key = normalize_text(item.text)
        score = _text_score(target_key, candidate_key)
        if score <= 0.0:
            continue
        score = score + 0.01 * float(item.score)
        if len(candidate_key) > 2.5 * len(target_key) and candidate_key != target_key:
            score -= 0.10
        if best is None or score > best[0]:
            best = (score, item)
    if best is None or best[0] < min_score:
        return None
    score, item = best
    return item, min(score, 1.0), item.center


# --- icon template bank ---------------------------------------------------------

_TEMPLATE_CACHE: dict[str, tuple[float, list[IconTemplate]]] = {}


def load_templates(template_dir=None) -> list[IconTemplate]:
    """Templates from ``ui_templates/manifest.json`` (cached per directory)."""
    directory = Path(template_dir) if template_dir is not None else UI_DIR
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        return []
    mtime = manifest_path.stat().st_mtime
    cached = _TEMPLATE_CACHE.get(str(directory))
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        import cv2
    except Exception:
        return []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    templates: list[IconTemplate] = []
    for key, meta in (manifest.get("templates") or {}).items():
        image_path = directory / str(meta.get("file", f"{key}.png"))
        if not image_path.is_file():
            continue
        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            continue
        aliases = tuple(normalize_text(str(a)) for a in meta.get("aliases", []) if str(a).strip())
        templates.append(IconTemplate(str(key), aliases, image, str(meta.get("description", ""))))
    _TEMPLATE_CACHE[str(directory)] = (mtime, templates)
    return templates


def _alias_score(description_key: str, alias_key: str) -> float:
    if not description_key or not alias_key:
        return 0.0
    if description_key == alias_key:
        return 1.0
    # Single-character aliases ("x", "o") must match exactly.
    if len(alias_key) < 2:
        return 0.0
    if alias_key in description_key:
        return 0.80 + 0.15 * len(alias_key) / len(description_key)
    if description_key in alias_key:
        return 0.75 * len(description_key) / len(alias_key)
    return 0.0


def find_template_by_description(description: str, templates):
    key = normalize_text(strip_target_suffix(description))
    if not key:
        return None
    best = None
    for template in templates or []:
        score = max((_alias_score(key, alias) for alias in template.aliases), default=0.0)
        if score > 0 and (best is None or score > best[0]):
            best = (score, template)
    return best[1] if best is not None and best[0] >= 0.6 else None


def locate_template(frame, template, *, min_score: float = DEFAULT_MIN_TEMPLATE_SCORE, scales=None):
    """Multi-scale template match; returns ``(score, (x0, y0, x1, y1))`` or None."""
    import cv2

    if frame is None or frame.size == 0 or template is None:
        return None
    frame_h, frame_w = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    tpl = template if template.ndim == 2 else cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
    base = frame_h / 1080.0
    candidates = scales or [base * factor for factor in (0.94, 1.0, 1.06)]
    best = None
    for scale in candidates:
        tw = max(8, int(round(tpl.shape[1] * scale)))
        th = max(8, int(round(tpl.shape[0] * scale)))
        if tw >= frame_w or th >= frame_h:
            continue
        if (tw, th) == (tpl.shape[1], tpl.shape[0]):
            scaled = tpl
        else:
            interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
            scaled = cv2.resize(tpl, (tw, th), interpolation=interpolation)
        result = cv2.matchTemplate(gray, scaled, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if best is None or max_val > best[0]:
            best = (float(max_val), max_loc[0], max_loc[1], tw, th)
    if best is None or best[0] < min_score:
        return None
    score, x, y, tw, th = best
    return score, (x, y, x + tw, y + th)


# --- monster / list portraits ---------------------------------------------------

_LV_RE = re.compile(r"^(?:lv|等级)\.?\s*\d{1,3}$", re.IGNORECASE)
# Measured on Genshin's adventure handbook (1080p): the level label sits below
# the portrait; its top edge is ~0.0565 * frame_h under the portrait centre and
# the portrait circle radius is ~0.052 * frame_h.  The avatar centre is
# therefore an estimate (good to ~10px on a ~56px radius) from the OCR label.
AVATAR_LABEL_OFFSET_RATIO = 0.0565
AVATAR_RADIUS_RATIO = 0.052


def avatar_candidates_from_ocr(items, frame_size) -> list[IconCandidate]:
    """Portrait candidates estimated from ``Lv.xx`` OCR labels, row-major indexed."""
    frame_w, frame_h = int(frame_size[0]), int(frame_size[1])
    offset = AVATAR_LABEL_OFFSET_RATIO * frame_h
    radius = AVATAR_RADIUS_RATIO * frame_h
    candidates: list[IconCandidate] = []
    for item in items or []:
        if not isinstance(item, OcrItem):
            continue
        text = (item.text or "").strip()
        if not _LV_RE.match(text):
            continue
        center_x = item.center[0]
        center_y = int(round(item.bbox[1] - offset))
        if center_y - radius < 0 or center_x - radius < 0 or center_x + radius > frame_w:
            continue
        bbox = (int(center_x - radius), int(center_y - radius),
                int(center_x + radius), int(center_y + radius))
        candidates.append(IconCandidate(0, "avatar", text, bbox, float(item.score)))
    return row_major(candidates, frame_h)


def _group_rows(candidates, frame_h: int) -> list[list[IconCandidate]]:
    if not candidates:
        return []
    tolerance = max(8, int(0.04 * frame_h))
    ordered = sorted(candidates, key=lambda c: (c.center[1], c.center[0]))
    rows: list[list[IconCandidate]] = []
    for candidate in ordered:
        if rows and abs(candidate.center[1] - rows[-1][0].center[1]) <= tolerance:
            rows[-1].append(candidate)
        else:
            rows.append([candidate])
    for row in rows:
        row.sort(key=lambda c: c.center[0])
    return rows


def row_major(candidates, frame_h: int) -> list[IconCandidate]:
    """Sort candidates into reading order (rows top-down, columns left-right)."""
    result: list[IconCandidate] = []
    for row in _group_rows(candidates, frame_h):
        result.extend(row)
    return [candidate.with_index(index) for index, candidate in enumerate(result, 1)]


_CN_DIGITS = {ch: i + 1 for i, ch in enumerate("一二三四五六七八九")}
_CN_DIGITS["两"] = 2
_CN_DIGITS["十"] = 10
_NUM = r"(?:[0-9]+|[一二两三四五六七八九十]+)"


def _to_int(token: str):
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if token.startswith("十"):
        return 10 + (_CN_DIGITS.get(token[1:], 0) if len(token) > 1 else 0)
    if "十" in token:
        head, _, tail = token.partition("十")
        return _CN_DIGITS.get(head, 1) * 10 + (_CN_DIGITS.get(tail, 0) if tail else 0)
    return _CN_DIGITS.get(token)


_ROW_COL_RE = re.compile(rf"第\s*({_NUM})\s*行\s*第?\s*({_NUM})\s*[个列只张枚]?")
_INDEX_RE = re.compile(rf"第\s*({_NUM})\s*[个只张枚名]")
_NUMBER_SIGN_RE = re.compile(r"(?<![0-9])([0-9]{1,2})\s*号")


def parse_ordinal(description: str):
    """Parse ``第二行第一个`` -> {row: 2, col: 1} or ``第三个`` -> {index: 3}."""
    text = description or ""
    match = _ROW_COL_RE.search(text)
    if match:
        row, col = _to_int(match.group(1)), _to_int(match.group(2))
        if row and col:
            return {"row": row, "col": col}
    match = _INDEX_RE.search(text)
    if match:
        index = _to_int(match.group(1))
        if index:
            return {"index": index}
    match = _NUMBER_SIGN_RE.search(text)
    if match:
        return {"index": int(match.group(1))}
    return None


def select_by_ordinal(candidates, description: str, frame_h: int):
    ordinal = parse_ordinal(description)
    if not ordinal or not candidates:
        return None
    if "row" in ordinal:
        rows = _group_rows(candidates, frame_h)
        row, col = ordinal["row"], ordinal["col"]
        if 1 <= row <= len(rows) and 1 <= col <= len(rows[row - 1]):
            return rows[row - 1][col - 1]
        return None
    index = ordinal["index"]
    ordered = row_major(candidates, frame_h)
    if 1 <= index <= len(ordered):
        return ordered[index - 1]
    return None


def _iou(a, b) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1, (ax1 - ax0) * (ay1 - ay0))
    area_b = max(1, (bx1 - bx0) * (by1 - by0))
    return inter / float(area_a + area_b - inter)


# --- perception engine ----------------------------------------------------------

class PerceptionEngine:
    """RapidOCR + icon grounding, thread-safe for a single-process service."""

    def __init__(self, *, min_ocr_score: float = DEFAULT_MIN_OCR_SCORE,
                 min_template_score: float = DEFAULT_MIN_TEMPLATE_SCORE,
                 template_dir=None):
        self.min_ocr_score = min_ocr_score
        self.min_template_score = min_template_score
        self.template_dir = Path(template_dir) if template_dir is not None else UI_DIR
        self._ocr = None
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self.warmed = False
        self.warmup_error = None

    @property
    def templates(self) -> list[IconTemplate]:
        return load_templates(self.template_dir)

    def _load_ocr(self):
        if self._ocr is None:
            with self._load_lock:
                if self._ocr is None:
                    from rapidocr_onnxruntime import RapidOCR

                    self._ocr = RapidOCR()
        return self._ocr

    def warmup(self) -> bool:
        """Load OCR models and run one tiny inference so first request is warm."""
        try:
            import numpy as np

            engine = self._load_ocr()
            with self._infer_lock:
                engine(np.zeros((64, 192, 3), dtype=np.uint8))
            load_templates(self.template_dir)
            self.warmed = True
            return True
        except Exception as exc:  # missing dependency or broken runtime
            self.warmup_error = f"{type(exc).__name__}: {exc}"
            return False

    def ocr(self, frame, *, min_score: float | None = None) -> list[OcrItem]:
        import numpy as np

        threshold = self.min_ocr_score if min_score is None else min_score
        image = np.ascontiguousarray(frame[..., :3]) if frame.ndim == 3 else frame
        engine = self._load_ocr()
        with self._infer_lock:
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

    def ocr_rec_only(self, image) -> str:
        """Recognition-only OCR (no detector) for pre-cropped digit strips.

        Mirrors BetterGI's ``OcrWithoutDetector``: RapidOCR with
        ``use_det=False, use_cls=False, use_rec=True`` returns
        ``([["text", score]], [elapsed])``; concatenate the recognised texts.
        """
        import numpy as np

        arr = np.asarray(image)
        if arr.ndim == 3 and arr.shape[2] == 4:
            arr = arr[..., :3]
        arr = np.ascontiguousarray(arr, dtype=np.uint8)
        engine = self._load_ocr()
        with self._infer_lock:
            result = engine(arr, use_det=False, use_cls=False, use_rec=True)
        if isinstance(result, tuple):
            result = result[0] if result else []
        texts: list[str] = []
        entries = result if isinstance(result, (list, tuple)) else []
        for entry in entries:
            if isinstance(entry, str):
                texts.append(entry)
            elif isinstance(entry, (list, tuple)) and entry:
                first = entry[0]
                if isinstance(first, (list, tuple)) and first:
                    texts.append(str(first[0]))
                elif isinstance(first, str):
                    texts.append(first)
        return "".join(texts)

    def detect_icons(self, frame, ocr_items) -> list[IconCandidate]:
        """All detectable icon candidates: template hits + Lv-label portraits."""
        frame_size = (frame.shape[1], frame.shape[0])
        frame_h = frame_size[1]
        candidates: list[IconCandidate] = []
        for template in self.templates:
            hit = locate_template(frame, template.image, min_score=self.min_template_score)
            if hit is not None:
                score, bbox = hit
                candidates.append(IconCandidate(0, "template", template.key, bbox, score))
        for avatar in avatar_candidates_from_ocr(ocr_items, frame_size):
            if not any(_iou(avatar.bbox, c.bbox) > 0.4 for c in candidates):
                candidates.append(avatar)
        return row_major(candidates, frame_h)

    def locate(self, frame, directives, *, include_texts: bool = True,
               include_icons: bool = True) -> dict:
        """Perceive a frame and resolve tool directives to click plans.

        ``directives``: list of ``{"kind": "click"|"look", "target": str[, "explicit": bool]}``.
        Each result carries ``plan`` (first hit) with a frame-pixel click point
        in the same shape the client's local resolver returns.
        """
        started = time.perf_counter()
        frame_size = (int(frame.shape[1]), int(frame.shape[0]))
        frame_h = frame_size[1]
        items = self.ocr(frame)
        ocr_ms = (time.perf_counter() - started) * 1000.0
        icon_started = time.perf_counter()
        avatars = avatar_candidates_from_ocr(items, frame_size)
        templates = self.templates
        all_icons = self.detect_icons(frame, items) if include_icons else []
        icon_ms = (time.perf_counter() - icon_started) * 1000.0

        results = []
        for directive in directives or []:
            kind = str(directive.get("kind", "click")).lower()
            target = str(directive.get("target", "")).strip()
            explicit = bool(directive.get("explicit", False))
            tried = []
            plan = None
            if kind == "template":
                # Explicit template key/alias from the local BetterGI asset pack.
                from sash import ui_assets as ua

                pack = ua.load_assets()
                hit, spec = (None, None)
                if pack is not None:
                    hit, spec = ua.resolve_template(frame, pack, target)
                tried.append({"mode": "template", "target": target,
                              "template": spec.key if spec is not None else None,
                              "matched": bool(hit)})
                if hit is not None and spec is not None:
                    plan = {
                        "target": target,
                        "text": spec.key,
                        "kind": "icon",
                        "source": f"template:{spec.key}",
                        "bbox": [int(v) for v in hit.bbox],
                        "point": list(hit.point),
                        "score": round(float(hit.score), 3),
                        "explicit": explicit,
                        "frame_size": [frame_size[0], frame_size[1]],
                    }
                results.append({
                    "kind": kind,
                    "target": target,
                    "plan": plan,
                    "tried": tried,
                    "reason": "ok" if plan is not None else "no_match",
                })
                continue
            order = ("text", "icon") if kind == "click" else ("icon", "text")
            for mode in order:
                if mode == "text":
                    match = match_text_target(target, items)
                    tried.append({"mode": "text", "target": target, "matched": bool(match)})
                    if match is not None:
                        item, score, point = match
                        plan = {
                            "target": target,
                            "text": item.text,
                            "kind": "text",
                            "source": "server:ocr",
                            "bbox": [int(v) for v in item.bbox],
                            "point": [int(point[0]), int(point[1])],
                            "score": round(float(score), 3),
                            "explicit": explicit,
                            "frame_size": [frame_size[0], frame_size[1]],
                        }
                        break
                    continue
                template = find_template_by_description(target, templates)
                hit = None
                if template is not None:
                    located = locate_template(frame, template.image, min_score=self.min_template_score)
                    if located is not None:
                        hit = (template, located[0], located[1])
                tried.append({"mode": "icon", "target": target,
                              "template": template.key if template is not None else None,
                              "matched": bool(hit)})
                if hit is not None:
                    template, score, bbox = hit
                    candidate = IconCandidate(1, "template", template.key, bbox, score)
                    plan = {
                        "target": target,
                        "text": template.key,
                        "kind": "icon",
                        "source": f"template:{template.key}",
                        "bbox": [int(v) for v in bbox],
                        "point": list(candidate.center),
                        "score": round(float(score), 3),
                        "explicit": explicit,
                        "frame_size": [frame_size[0], frame_size[1]],
                    }
                    break
                chosen = select_by_ordinal(avatars, target, frame_h)
                tried.append({"mode": "icon", "target": target, "avatars": len(avatars),
                              "matched": bool(chosen)})
                if chosen is not None:
                    plan = {
                        "target": target,
                        "text": chosen.label,
                        "kind": "icon",
                        "source": f"avatar:{chosen.label}",
                        "bbox": [int(v) for v in chosen.bbox],
                        "point": list(chosen.center),
                        "score": round(float(chosen.score), 3),
                        "explicit": explicit,
                        "frame_size": [frame_size[0], frame_size[1]],
                    }
                    break
            results.append({
                "kind": kind,
                "target": target,
                "plan": plan,
                "tried": tried,
                "reason": "ok" if plan is not None else "no_match",
            })

        response = {
            "frame_size": [frame_size[0], frame_size[1]],
            "ocr_items": len(items),
            "results": results,
            "ms": {
                "ocr": round(ocr_ms, 1),
                "icons": round(icon_ms, 1),
                "total": round((time.perf_counter() - started) * 1000.0, 1),
            },
        }
        if include_texts:
            response["texts"] = [item.as_dict() for item in items]
        if include_icons:
            response["icons"] = [candidate.as_dict() for candidate in all_icons]
        return response


def decode_image(data: bytes):
    """Decode JPEG/PNG bytes to a BGR numpy frame (raises ValueError)."""
    import cv2
    import numpy as np

    if not data:
        raise ValueError("empty image payload")
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        raise ValueError("could not decode image payload")
    return frame
