"""Icon target resolution for model ``<ui_look>`` tool calls.

Stage 2 of the UI-click path.  When the model's thought names an icon instead
of text (e.g. ``<ui_look>右上角的关闭按钮</ui_look>`` or
``<ui_look>讨伐列表第二个怪物头像</ui_look>``) the client resolves it locally:

1. Icon template bank (``icon_templates/``): a small PNG crop per known icon
   (close X, confirm O, ...) with a list of textual aliases.  Multi-scale
   ``cv2.matchTemplate`` finds it in the frame.
2. Monster/list portraits: OCR reads the level labels under the portraits
   (``Lv.104``, ``Lv.94`` ...); each label estimates the portrait centre above
   it, and an ordinal phrase (``第二个``, ``第二行第一个``) picks one.
3. When neither resolves deterministically, the client returns numbered
   candidate crops (annotated image) to the model as a tool result; the model
   answers with ``<ui_click>N</ui_click>`` and the client clicks candidate N.

Everything returns the same plan dict shape as the OCR text path so the click
executor (absolute cursor move + verification) is shared.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

from lumine2_client.env.ui_targeting import OcrItem, normalize_text, parse_ui_directives, strip_target_suffix

ICON_DIR = Path(__file__).resolve().parent / "icon_templates"
MANIFEST_NAME = "manifest.json"

_BANK_CACHE: dict[str, tuple[float, list["IconTemplate"]]] = {}


@dataclass(frozen=True)
class IconTemplate:
    key: str
    aliases: tuple[str, ...]
    image: object  # numpy BGR array (loaded lazily by load_icon_bank)
    description: str = ""

    def as_dict(self) -> dict:
        return {"key": self.key, "aliases": list(self.aliases), "description": self.description}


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


def load_icon_bank(icon_dir=None) -> list[IconTemplate]:
    """Templates from ``icon_templates/manifest.json`` (cached per directory)."""
    directory = Path(icon_dir) if icon_dir is not None else ICON_DIR
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        return []
    mtime = manifest_path.stat().st_mtime
    cached = _BANK_CACHE.get(str(directory))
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
    _BANK_CACHE[str(directory)] = (mtime, templates)
    return templates


def _alias_score(description_key: str, alias_key: str) -> float:
    if not description_key or not alias_key:
        return 0.0
    if description_key == alias_key:
        return 1.0
    # Single-character aliases ("x", "o") must match exactly; substring
    # matching on them would fire on unrelated words.
    if len(alias_key) < 2:
        return 0.0
    if alias_key in description_key:
        return 0.80 + 0.15 * len(alias_key) / len(description_key)
    if description_key in alias_key:
        return 0.75 * len(description_key) / len(alias_key)
    return 0.0


def find_template_by_description(description: str, bank=None):
    """Best template whose aliases mention this icon description, or None."""
    key = normalize_text(strip_target_suffix(description))
    if not key:
        return None
    best: tuple[float, IconTemplate] | None = None
    for template in (load_icon_bank() if bank is None else bank):
        score = max((_alias_score(key, alias) for alias in template.aliases), default=0.0)
        if score > 0 and (best is None or score > best[0]):
            best = (score, template)
    return best[1] if best is not None and best[0] >= 0.6 else None


def locate_template(frame, template, *, min_score: float = 0.7, scales=None):
    """Multi-scale template match; returns (score, (x0, y0, x1, y1)) or None."""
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


# --- monster / list portraits -------------------------------------------------

_LV_RE = re.compile(r"^(?:lv|等级)\.?\s*\d{1,3}$", re.IGNORECASE)
# Measured on Genshin's adventure handbook (1080p): the level label sits below
# the portrait; its top edge is ~0.0565 * frame_h under the portrait centre and
# the portrait circle radius is ~0.052 * frame_h.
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


def row_major(candidates, frame_h: int) -> list[IconCandidate]:
    """Sort candidates into reading order (rows top-down, columns left-right)."""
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
    result: list[IconCandidate] = []
    for row in rows:
        row.sort(key=lambda c: c.center[0])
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
    """Parse ``第二行第一个`` → {row: 2, col: 1} or ``第三个`` → {index: 3}."""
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


def _group_rows(candidates, frame_h: int) -> list[list[IconCandidate]]:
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


def plan_from_candidate(target: str, candidate: IconCandidate, frame_size, *, source: str) -> dict:
    return {
        "target": target,
        "text": candidate.label,
        "kind": "icon",
        "source": source,
        "bbox": [int(v) for v in candidate.bbox],
        "point": list(candidate.center),
        "score": round(float(candidate.score), 3),
        "explicit": True,
        "frame_size": [int(frame_size[0]), int(frame_size[1])],
    }


def resolve_icon_click(thought, frame, ocr_items=None, *, min_score: float = 0.68, bank=None):
    """Resolve a ``<ui_look>`` directive to an icon plan, or list candidates.

    Returns ``(plan | None, info)``.  ``info["candidates"]`` holds annotated
    candidate boxes (client-frame pixels) for the model-choice tool round trip
    when no deterministic match was found.
    """
    directives = [d for d in parse_ui_directives(thought) if d.kind == "look"]
    info: dict = {"directives": [d.as_dict() for d in directives], "tried": []}
    if not directives:
        info["reason"] = "no_look_directive"
        return None, info
    if frame is None:
        info["reason"] = "no_frame"
        return None, info
    frame_size = (frame.shape[1], frame.shape[0])
    frame_h = frame_size[1]
    templates = load_icon_bank() if bank is None else bank

    # 1) known icon template matched by description alias
    for directive in directives:
        template = find_template_by_description(directive.target, templates)
        if template is None:
            info["tried"].append({"target": directive.target, "template": None, "matched": False})
            continue
        hit = locate_template(frame, template.image, min_score=min_score)
        info["tried"].append({"target": directive.target, "template": template.key, "matched": bool(hit)})
        if hit is not None:
            score, bbox = hit
            candidate = IconCandidate(1, "template", template.key, bbox, score)
            plan = plan_from_candidate(directive.target, candidate, frame_size,
                                       source=f"template:{template.key}")
            info.update(reason="ok", source=f"template:{template.key}")
            return plan, info

    # 2) list portraits located by OCR level labels + ordinal phrase
    avatars = avatar_candidates_from_ocr(ocr_items or [], frame_size)
    if avatars:
        for directive in directives:
            chosen = select_by_ordinal(avatars, directive.target, frame_h)
            if chosen is not None:
                plan = plan_from_candidate(directive.target, chosen, frame_size,
                                           source=f"avatar:{chosen.label}")
                info.update(reason="ok", source=f"avatar:{chosen.label}",
                            candidates=[c.as_dict() for c in avatars])
                return plan, info

    # 3) no deterministic match: offer all detected icon candidates to the model
    candidates: list[IconCandidate] = []
    for template in templates:
        hit = locate_template(frame, template.image, min_score=min_score)
        if hit is not None:
            candidates.append(IconCandidate(0, "template", template.key, hit[1], hit[0]))
    # keep avatars from earlier, drop template hits that overlap an avatar box
    for avatar in avatars:
        if not any(_iou(avatar.bbox, c.bbox) > 0.4 for c in candidates):
            candidates.append(avatar)
    candidates = row_major(candidates, frame_h)
    info["candidates"] = [c.as_dict() for c in candidates]
    if candidates:
        info["reason"] = "needs_choice"
    else:
        info["reason"] = "no_icon_match"
    return None, info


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


def annotate_candidates(frame, candidates, *, max_side: int = 1280, jpeg_quality: int = 88) -> bytes:
    """Draw numbered green boxes over candidate icons and return JPEG bytes."""
    import cv2

    canvas = frame[..., :3].copy()
    frame_h, frame_w = canvas.shape[:2]
    thickness = max(2, frame_h // 360)
    font_scale = max(0.6, frame_h / 1500.0)
    for candidate in candidates:
        if isinstance(candidate, dict):
            bbox = candidate["bbox"]
            index = candidate["index"]
        else:
            bbox = candidate.bbox
            index = candidate.index
        x0, y0, x1, y1 = (int(v) for v in bbox)
        cv2.rectangle(canvas, (x0, y0), (x1, y1), (0, 220, 0), thickness)
        label = str(index)
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thickness)
        ty = max(0, y0 - th - 8)
        cv2.rectangle(canvas, (x0, ty), (x0 + tw + 10, ty + th + 10), (0, 220, 0), -1)
        cv2.putText(canvas, label, (x0 + 5, ty + th + 3), cv2.FONT_HERSHEY_SIMPLEX,
                    font_scale, (0, 0, 0), thickness, cv2.LINE_AA)
    scale = min(1.0, max_side / float(max(frame_h, frame_w)))
    if scale < 1.0:
        canvas = cv2.resize(canvas, (int(frame_w * scale), int(frame_h * scale)),
                            interpolation=cv2.INTER_AREA)
    ok, buffer = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
    if not ok:
        raise RuntimeError("Failed to encode annotated candidates")
    return buffer.tobytes()


UI_LOOK_SYSTEM_PROMPT = (
    "你是游戏界面操作助手。客户端会把当前画面上检测到的候选图标用绿色方框和数字编号标注出来。"
    "根据目标选择最合适的一个编号，只回复 <ui_click>编号</ui_click>；都不符合时回复 <ui_click>0</ui_click>。"
)

UI_LOOK_CHOICE_PROMPT = (
    "图片中用绿色方框标注了 {count} 个候选图标（编号 1 到 {count}）。"
    "目标图标：{target}。请只回复 <ui_click>编号</ui_click> 选择最符合的图标；没有符合的回复 <ui_click>0</ui_click>。"
)


def parse_icon_choice(reply: str, candidate_count: int):
    """Extract the chosen candidate index from a model reply, or None."""
    if not reply:
        return None
    match = re.search(r"<ui_click>\s*(\d+)\s*</ui_click>", reply, re.IGNORECASE)
    if match is None:
        match = (re.search(r"(?:选择|编号)\s*(\d+)", reply)
                 or re.search(rf"第\s*({_NUM})\s*[个只张枚]", reply))
        if match is not None:
            index = _to_int(match.group(1))
            return index if index and 1 <= index <= candidate_count else None
        return None
    index = int(match.group(1))
    if 1 <= index <= candidate_count:
        return index
    return None
