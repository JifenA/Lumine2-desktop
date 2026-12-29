# -*- coding: utf-8 -*-
"""Bag grid scanning + item count OCR for stage 2 (M2).

Ports the geometry and count-number pipeline from BetterGI:

* ``GridParams`` / ``CalibratedGrid``: 8 columns x 5 visible rows on bag pages
  at 1920x1080 (x0=117, sx=146.3, w=124; y0=120, sy=175.25, card h=153), with
  per-page ROI/column fallbacks for special grids.
* ``GridItemCountRecognizer``: crop the bottom count strip, scale x3, extract
  low-saturation dark digits via HSV inRange, filter/merge connected
  components, invert + normalise to height 48 and run RapidOCR recognition
  only (no detector), with BetterGI's narrow-1 / wide-7 structure fixes.
* ``ItemIconRecognizer`` (M1) for icon names and ``cell_looks_empty`` to skip
  trailing empty slots.

Everything here is pure OpenCV/NumPy; the OCR recognition callback is
injected so tests and the sidecar can share the warmed RapidOCR instance.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from sash.item_recognizer import ItemIconRecognizer, cell_to_icon, get_item_recognizer

REFERENCE_WIDTH = 1920.0
REFERENCE_HEIGHT = 1080.0

# Calibrated bag grid (1920x1080 reference pixels; icon square bbox is w x w,
# the full card incl. count strip is w x h).
CALIBRATED_GRID = {
    "x0": 117.0,
    "sx": 146.3,
    "w": 124.0,
    "y0": 120.0,
    "sy": 175.25,
    "h": 153.0,
    "columns": 8,
    "rows": 5,
}

EMPTY_ICON_STD = 8.0
EMPTY_SCORE_FLOOR = 0.5

PAGE_DEFS = {
    "weapon": {"label": "武器", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
               "aliases": ("weapon", "weapons", "武器")},
    "artifact": {"label": "圣遗物", "columns": 8, "roi": [106, 162, 1171, 783], "y_offset": 52.0,
                 "aliases": ("artifact", "artifacts", "圣遗物")},
    "characterdevelopmentitem": {
        "label": "养成道具", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
        "aliases": ("characterdevelopmentitem", "characterdevelopmentitems", "养成道具"),
    },
    "food": {"label": "食物", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
             "aliases": ("food", "食物")},
    "material": {"label": "材料", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
                 "aliases": ("material", "materials", "材料")},
    "gadget": {"label": "小道具", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
               "aliases": ("gadget", "gadgets", "小道具")},
    "quest": {"label": "任务", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
              "aliases": ("quest", "quests", "任务")},
    "preciousitem": {"label": "贵重物品", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
                     "aliases": ("preciousitem", "preciousitems", "贵重物品", "贵重道具")},
    "furnishing": {"label": "摆设", "columns": 8, "roi": [106, 110, 1171, 845], "y_offset": 0.0,
                   "aliases": ("furnishing", "furnishings", "摆设")},
    "artifact_salvage": {"label": "圣遗物分解", "columns": 9, "roi": [48, 106, 1267, 768],
                         "y_offset": 0.0, "roi_grid": True,
                         "aliases": ("artifact_salvage", "artifactsalvage", "圣遗物分解")},
    "crafting": {"label": "合成", "columns": 5, "roi": [45, 175, 705, 780], "y_offset": 0.0,
                 "roi_grid": True, "aliases": ("crafting", "合成", "合成台")},
    "party_setup_characters": {"label": "队伍配置", "columns": 5, "roi": [24, 86, 766, 743],
                               "y_offset": 0.0, "roi_grid": True,
                               "aliases": ("partysetupcharacters", "party_setup_characters", "队伍配置")},
}

PAGE_ALIASES: dict[str, str] = {}
for _key, _def in PAGE_DEFS.items():
    PAGE_ALIASES[_key.lower()] = _key
    for _alias in _def["aliases"]:
        PAGE_ALIASES[_alias.strip().lower()] = _key

COUNT_OPTIONS = {
    "scale": 3,
    "max_saturation": 140,
    "max_value": 210,
    "min_component_area": 20,
    "min_component_height": 12,
    "min_component_bottom_ratio": 0.55,
    "narrow_one_max_aspect_ratio": 0.45,
    "seven_min_aspect_ratio": 0.65,
    "normalized_height": 48,
    "vertical_padding": 6,
}


def normalize_page(value) -> str | None:
    """Canonical page key (``material`` ...) from key, English alias or Chinese label."""
    if value is None:
        return None
    key = str(value).strip().lower()
    if not key:
        return None
    return PAGE_ALIASES.get(key)


def page_label(page: str | None) -> str | None:
    if not page:
        return None
    info = PAGE_DEFS.get(page)
    return info["label"] if info else None


def grid_for_page(page: str = "material", frame_size=(1920, 1080), *, offset_y: float = 0.0,
                  grid_override: dict | None = None) -> dict:
    """Resolved grid geometry for ``page`` at ``frame_size`` (1080p reference scaled)."""
    canonical = normalize_page(page) or "material"
    info = PAGE_DEFS.get(canonical, PAGE_DEFS["material"])
    frame_w = max(1, int(frame_size[0]))
    frame_h = max(1, int(frame_size[1]))
    scale = frame_w / REFERENCE_WIDTH
    roi = info["roi"]
    ox, oy, ow, oh = (float(v) for v in roi)

    if grid_override:
        columns = int(grid_override.get("columns", info["columns"]))
        x0 = float(grid_override.get("x0", CALIBRATED_GRID["x0"]))
        sx = float(grid_override.get("sx", CALIBRATED_GRID["sx"]))
        w = float(grid_override.get("w", CALIBRATED_GRID["w"]))
        y0 = float(grid_override.get("y0", CALIBRATED_GRID["y0"] + info.get("y_offset", 0.0)))
        sy = float(grid_override.get("sy", CALIBRATED_GRID["sy"]))
        h = float(grid_override.get("h", CALIBRATED_GRID["h"]))
        rows = int(grid_override.get("rows", CALIBRATED_GRID["rows"]))
        geometry = str(grid_override.get("geometry") or "calibrated")
        return {
            "page": canonical, "page_label": info["label"], "columns": columns,
            "rows_visible": rows, "scale": round(scale, 4),
            "x0": x0 * scale, "y0": (y0 + float(offset_y)) * scale,
            "sx": sx * scale, "sy": sy * scale, "w": w * scale, "h": h * scale,
            "offset_y": float(offset_y), "geometry": geometry,
            "roi": [int(round(ox * scale)), int(round(oy * scale)),
                    int(round((ox + ow) * scale)), int(round((oy + oh) * scale))],
        }

    if not info.get("roi_grid"):
        columns = int(info["columns"])
        x0, sx, w = CALIBRATED_GRID["x0"], CALIBRATED_GRID["sx"], CALIBRATED_GRID["w"]
        y0 = CALIBRATED_GRID["y0"] + float(info.get("y_offset", 0.0))
        sy, h = CALIBRATED_GRID["sy"], CALIBRATED_GRID["h"]
        rows = int(CALIBRATED_GRID["rows"])
        geometry = "calibrated"
    else:
        columns = int(info["columns"])
        roi_w, roi_h = ow, oh
        sx = roi_w / columns
        gap = sx * 0.152
        w = sx - gap
        h = w * 153.0 / 124.0
        sy = sx
        x0 = ox
        y0 = oy
        rows = max(1, int(round(roi_h / sy)))
        geometry = "roi"
    y0 = y0 + float(offset_y)
    return {
        "page": canonical,
        "page_label": info["label"],
        "columns": columns,
        "rows_visible": rows,
        "scale": round(scale, 4),
        "x0": x0 * scale,
        "y0": y0 * scale,
        "sx": sx * scale,
        "sy": sy * scale,
        "w": w * scale,
        "h": h * scale,
        "offset_y": float(offset_y),
        "geometry": geometry,
        "roi": [int(round(ox * scale)), int(round(oy * scale)),
                int(round((ox + ow) * scale)), int(round((oy + oh) * scale))],
    }


def grid_public_info(grid: dict) -> dict:
    """JSON-friendly geometry fields (rounded pixel values)."""
    return {
        "page": grid.get("page"),
        "page_label": grid.get("page_label"),
        "columns": int(grid.get("columns", 0)),
        "rows_visible": int(grid.get("rows_visible", 0)),
        "geometry": grid.get("geometry"),
        "roi": [int(v) for v in (grid.get("roi") or [])],
        "offset_y": round(float(grid.get("offset_y", 0.0)), 2),
        "scale": round(float(grid.get("scale", 1.0)), 4),
        "x0": round(float(grid.get("x0", 0.0)), 2),
        "y0": round(float(grid.get("y0", 0.0)), 2),
        "sx": round(float(grid.get("sx", 0.0)), 2),
        "sy": round(float(grid.get("sy", 0.0)), 2),
        "w": round(float(grid.get("w", 0.0)), 2),
        "h": round(float(grid.get("h", 0.0)), 2),
    }


def enumerate_cells(frame_size, page: str = "material", *, offset_y: float = 0.0,
                    grid_override: dict | None = None) -> tuple[dict, list[dict]]:
    """List of cell dicts (row, col, x, y, w, h) fully inside the frame."""
    frame_w, frame_h = int(frame_size[0]), int(frame_size[1])
    grid = grid_for_page(page, (frame_w, frame_h), offset_y=offset_y, grid_override=grid_override)
    cells: list[dict] = []
    cols = int(grid["columns"])
    rows = int(grid["rows_visible"])
    for row in range(rows):
        for col in range(cols):
            x = int(round(grid["x0"] + grid["sx"] * col))
            y = int(round(grid["y0"] + grid["sy"] * row))
            w = int(round(grid["w"]))
            h = int(round(grid["h"]))
            if x < 0 or y < 0 or x + w > frame_w or y + h > frame_h:
                continue
            cells.append({"row": row, "col": col, "x": x, "y": y, "w": w, "h": h})
    return grid, cells


@dataclass
class CountResult:
    count: int = -2
    raw: str = ""
    ok: bool = False
    reason: str | None = None
    components: int = 0
    bounds: tuple[int, int] = (0, 0)

    def as_dict(self) -> dict:
        return {"count": self.count if self.ok else None, "raw": self.raw,
                "ok": self.ok, "reason": self.reason, "components": self.components}


def normalize_number_text(text: str) -> str:
    """Full-width digits -> half-width, trimmed (BetterGI ``ConvertFullWidthNumToHalfWidth``)."""
    chars = []
    for ch in str(text or ""):
        code = ord(ch)
        if 0xFF10 <= code <= 0xFF19:
            chars.append(chr(code - 0xFEE0))
        else:
            chars.append(ch)
    return "".join(chars).strip()


def parse_number_strict(text: str) -> int | None:
    normalized = normalize_number_text(text)
    if not normalized or any(ch < "0" or ch > "9" for ch in normalized):
        return None
    try:
        return int(normalized)
    except ValueError:
        return None


def finalize_count(raw_text: str, *, components: int, width: int, height: int,
                   options: dict | None = None) -> tuple[int, str | None]:
    """BetterGI ``GridItemCountRecognizer`` parse + narrow-1 / wide-7 fixes."""
    opts = dict(COUNT_OPTIONS)
    if options:
        opts.update(options)
    normalized = normalize_number_text(raw_text)
    parsed = parse_number_strict(normalized)
    aspect = (float(width) / float(height)) if height > 0 else 0.0
    if (components == 1 and aspect <= opts["narrow_one_max_aspect_ratio"]
            and (parsed is None or parsed != 1)):
        return 1, "NARROW_ONE"
    if parsed is None:
        return -2, "PARSE"
    if (components == 1 and normalized == "1"
            and aspect >= opts["seven_min_aspect_ratio"]):
        return 7, "WIDE_SEVEN"
    return parsed, None


def crop_count_area(cell_bgr: np.ndarray, scale: int = 3) -> np.ndarray:
    """Crop the bottom count strip of a full cell and upscale it (BetterGI ``CropCountArea``)."""
    h, w = cell_bgr.shape[:2]
    area = cell_bgr[h * 128 // 153: h * 150 // 153, w * 5 // 125: w * 120 // 125]
    if area.size == 0:
        return area
    return cv2.resize(area, (max(1, area.shape[1] * scale), max(1, area.shape[0] * scale)),
                      interpolation=cv2.INTER_LINEAR)


def build_count_mask(cell_bgr: np.ndarray, options: dict | None = None):
    """Return (mask, components, bounds) for the count strip (BetterGI pipeline)."""
    opts = dict(COUNT_OPTIONS)
    if options:
        opts.update(options)
    resized = crop_count_area(cell_bgr, int(opts["scale"]))
    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(
        hsv,
        np.array((0, 0, 0), dtype=np.uint8),
        np.array((180, int(opts["max_saturation"]), int(opts["max_value"])), dtype=np.uint8),
    )
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = [cv2.boundingRect(contour) for contour in contours]
    components = []
    for x, y, w, h in boxes:
        if w <= 1 or h < int(opts["min_component_height"]):
            continue
        if w * h < int(opts["min_component_area"]):
            continue
        if y + h < mask.shape[0] * float(opts["min_component_bottom_ratio"]):
            continue
        components.append((x, y, w, h))
    components.sort(key=lambda box: box[0])
    if not components:
        return mask, [], None
    left = min(box[0] for box in components)
    top = min(box[1] for box in components)
    right = max(box[0] + box[2] for box in components)
    bottom = max(box[1] + box[3] for box in components)
    return mask, components, (left, top, right, bottom)


def normalize_count_digits(mask: np.ndarray, bounds, options: dict | None = None) -> np.ndarray:
    """Crop the merged foreground, invert, scale to height 48 and pad (white bg, black digits)."""
    opts = dict(COUNT_OPTIONS)
    if options:
        opts.update(options)
    left, top, right, bottom = bounds
    foreground = mask[top:bottom, left:right]
    inverted = cv2.bitwise_not(foreground)
    norm_h = int(opts["normalized_height"])
    vpad = int(opts["vertical_padding"])
    scaled_w = max(1, int(round(inverted.shape[1] * norm_h / float(inverted.shape[0]))))
    scaled = cv2.resize(inverted, (scaled_w, norm_h), interpolation=cv2.INTER_NEAREST)
    hpad = norm_h // 2
    canvas = np.full((norm_h + vpad * 2, scaled_w + hpad * 2), 255, dtype=np.uint8)
    canvas[vpad: vpad + norm_h, hpad: hpad + scaled_w] = scaled
    return canvas


def recognize_count(cell_bgr: np.ndarray, ocr_rec: Callable[[np.ndarray], str],
                    options: dict | None = None) -> CountResult:
    """Recognize the stack count of one bag cell (``cell_bgr`` is the full 124x153 card)."""
    opts = dict(COUNT_OPTIONS)
    if options:
        opts.update(options)
    mask, components, bounds = build_count_mask(cell_bgr, opts)
    if not components or bounds is None:
        return CountResult(-2, "", False, "EMPTY", 0, (0, 0))
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    canvas = normalize_count_digits(mask, bounds, opts)
    try:
        raw = ocr_rec(canvas)
    except Exception as exc:  # OCR failure must not crash the scan
        return CountResult(-2, "", False, f"OCR_ERROR:{type(exc).__name__}", len(components),
                           (width, height))
    raw_text = str(raw or "")
    count, reason = finalize_count(raw_text, components=len(components), width=width,
                                   height=height, options=opts)
    return CountResult(count, raw_text, count >= 0, reason, len(components), (width, height))


def cell_looks_empty(cell_bgr: np.ndarray) -> bool:
    """Empty slots (last page tail) are almost flat; real item icons have rich detail."""
    icon = cell_to_icon(cell_bgr)
    gray = cv2.cvtColor(icon, cv2.COLOR_BGR2GRAY)
    patch = gray[16:109, 16:109]
    if patch.size == 0:
        return True
    return float(patch.std()) < EMPTY_ICON_STD


def _alignment_quality(pred, recognizer: ItemIconRecognizer) -> float:
    if pred is None:
        return -1.0
    if recognizer.mode == "item":
        return max(-1.0, min(1.0, (float(pred.score) - 0.5) / 0.4))
    distance = pred.distance if pred.distance is not None else 99.0
    return max(-1.0, min(1.0, 1.0 - float(distance) / max(recognizer.grid_distance, 1e-6)))


def _count_strip_score(cell_bgr: np.ndarray) -> float:
    """Cheap structural check that the count strip crop is aligned with the digits."""
    mask, components, _bounds = build_count_mask(cell_bgr)
    if mask.size == 0:
        return -1.0
    fraction = float((mask > 0).mean())
    if not components:
        return -0.3
    if fraction > 0.35:
        return -1.0
    heights = [box[3] for box in components]
    if min(heights) < 20 or max(heights) > 75:
        return 0.2
    return 1.0


def _score_offset(frame, recognizer: ItemIconRecognizer, page: str, dy: float,
                  grid_override: dict | None) -> float:
    grid = grid_for_page(page, (frame.shape[1], frame.shape[0]), offset_y=dy,
                         grid_override=grid_override)
    cols = grid["columns"]
    rows = grid["rows_visible"]
    sample_cols = sorted({0, cols // 2, cols - 1})
    sample_rows = sorted({0, rows // 2, rows - 1})
    total = 0.0
    seen = 0
    for row in sample_rows:
        for col in sample_cols:
            x = int(round(grid["x0"] + grid["sx"] * col))
            y = int(round(grid["y0"] + grid["sy"] * row))
            w, h = int(round(grid["w"])), int(round(grid["h"]))
            if x < 0 or y < 0 or x + w > frame.shape[1] or y + h > frame.shape[0]:
                continue
            cell = frame[y:y + h, x:x + w]
            if cell_looks_empty(cell):
                total -= 0.5
            else:
                pred = recognizer.recognize(cell)
                # Names alone are tolerant to ~20px misalignment; the count strip
                # structure is what pins the exact row offset.
                total += _alignment_quality(pred, recognizer) + 2.0 * _count_strip_score(cell)
            seen += 1
    if seen == 0:
        return -1e9
    return total / seen


def align_offset_y(frame, recognizer: ItemIconRecognizer, page: str = "material", *,
                   grid_override: dict | None = None) -> float:
    """Estimate the vertical grid shift (reference px) after a bag scroll.

    Coarse scan over [-124, +60] step 8 then refine around the best candidate
    with step 2, scoring icon recognizer confidence on sampled cells.  The
    range is wider than one row pitch (175.25px) so accumulated scroll drift on
    long bag pages always has a valid alignment candidate inside it (M5 live
    scan of a 26-row materials page drifted to offset -99.5 and keeps going on
    longer pages).
    """
    coarse_best = (None, -1e9)
    for dy in range(-124, 61, 8):
        score = _score_offset(frame, recognizer, page, float(dy), grid_override)
        if score > coarse_best[1]:
            coarse_best = (float(dy), score)
    best_dy = coarse_best[0] if coarse_best[0] is not None else 0.0
    refine = []
    for dy in range(int(best_dy) - 8, int(best_dy) + 9, 2):
        refine.append((float(dy), _score_offset(frame, recognizer, page, float(dy), grid_override)))
    top_score = max(score for _, score in refine)
    # The structural score has a plateau of a few pixels; the centre of the
    # plateau keeps the count strip best aligned for OCR.
    plateau = [dy for dy, score in refine if score >= top_score - 0.02]
    return round(sum(plateau) / len(plateau), 1) if plateau else best_dy


_DEFAULT_OCR_LOCK = threading.Lock()
_DEFAULT_OCR_REC = None


def _default_ocr_rec():
    global _DEFAULT_OCR_REC
    with _DEFAULT_OCR_LOCK:
        if _DEFAULT_OCR_REC is None:
            from sash.ui_perception import PerceptionEngine
            engine = PerceptionEngine()
            engine.warmup()
            _DEFAULT_OCR_REC = engine.ocr_rec_only
        return _DEFAULT_OCR_REC


def scan_frame(
    frame,
    *,
    page: str = "material",
    mode: str = "auto",
    recognizer: ItemIconRecognizer | None = None,
    ocr_rec: Callable[[np.ndarray], str] | None = None,
    offset_y: float | None = None,
    auto_align: bool = False,
    include_debug: bool = False,
    grid_override: dict | None = None,
) -> dict:
    """Scan one 1920x1080 (or scaled) bag frame: names + counts per visible cell."""
    started = time.perf_counter()
    canonical = normalize_page(page)
    if canonical is None:
        raise ValueError(f"unknown_bag_page: {page!r}")
    if frame is None or getattr(frame, "size", 0) == 0:
        raise ValueError("empty frame")
    if recognizer is None:
        selected_mode = None if str(mode).lower() in ("", "auto") else str(mode).lower()
        if selected_mode not in (None, "item", "grid"):
            raise ValueError(f"unknown recognizer mode: {mode!r}")
        recognizer = get_item_recognizer(selected_mode)
    if ocr_rec is None:
        ocr_rec = _default_ocr_rec()

    frame_h, frame_w = frame.shape[:2]
    geometry_started = time.perf_counter()
    resolved_offset = None if offset_y is None else float(offset_y)
    aligned = None
    if resolved_offset is None and auto_align:
        aligned = align_offset_y(frame, recognizer, canonical, grid_override=grid_override)
        resolved_offset = aligned
    if resolved_offset is None:
        resolved_offset = 0.0
    grid, cells = enumerate_cells((frame_w, frame_h), canonical, offset_y=resolved_offset,
                                  grid_override=grid_override)
    geometry_ms = (time.perf_counter() - geometry_started) * 1000.0

    out_cells: list[dict] = []
    skipped_empty = 0
    icons_ms = 0.0
    counts_ms = 0.0
    for cell in cells:
        cell_bgr = frame[cell["y"]:cell["y"] + cell["h"], cell["x"]:cell["x"] + cell["w"]]
        if cell_looks_empty(cell_bgr):
            skipped_empty += 1
            continue
        t0 = time.perf_counter()
        pred = recognizer.recognize(cell_bgr)
        icons_ms += (time.perf_counter() - t0) * 1000.0
        best_score = float(pred.score) if pred is not None else -1.0
        if pred is not None and pred.name is None and recognizer.mode == "item" and best_score < EMPTY_SCORE_FLOOR:
            skipped_empty += 1
            continue
        t1 = time.perf_counter()
        count = recognize_count(cell_bgr, ocr_rec)
        counts_ms += (time.perf_counter() - t1) * 1000.0
        entry = {
            "row": int(cell["row"]),
            "col": int(cell["col"]),
            "bbox": [int(cell["x"]), int(cell["y"]),
                     int(cell["x"] + int(round(grid["w"]))),
                     int(cell["y"] + int(round(grid["w"])))],
            "name": pred.name if pred is not None else None,
            "score": round(float(pred.score), 4) if pred is not None else None,
            "recognizer": pred.recognizer if pred is not None else getattr(recognizer, "mode", mode),
            "candidates": ([{"name": n, "score": round(float(s), 4)} for n, s in pred.candidates]
                           if pred is not None else []),
            "quality_level": int(pred.quality_level) if pred is not None else -1,
            "is_relic": bool(pred.is_relic) if pred is not None else False,
            "count": count.count if count.ok else None,
            "count_raw": count.raw,
            "count_ok": bool(count.ok),
            "flags": [],
        }
        if pred is not None and pred.star is not None:
            entry["star"] = int(pred.star)
        if not count.ok:
            entry["count_reason"] = count.reason
            entry["flags"].append("count_unreadable")
        if pred is None or pred.name is None:
            entry["flags"].append("low_confidence")
        if include_debug:
            entry["debug"] = {"count": count.as_dict(),
                              "count_bounds": [int(v) for v in count.bounds]}
        out_cells.append(entry)

    total_ms = (time.perf_counter() - started) * 1000.0
    named = sum(1 for cell in out_cells if cell["name"])
    count_ok = sum(1 for cell in out_cells if cell["count_ok"])
    low_conf = sum(1 for cell in out_cells if "low_confidence" in cell["flags"])
    grid_info = grid_public_info(grid)
    grid_info["offset_auto"] = aligned is not None
    result = {
        "frame_size": [int(frame_w), int(frame_h)],
        "page": canonical,
        "page_label": page_label(canonical),
        "grid": grid_info,
        "cells": out_cells,
        "summary": {
            "cells": len(out_cells),
            "named_cells": named,
            "count_ok_cells": count_ok,
            "low_confidence": low_conf,
            "unreadable_counts": len(out_cells) - count_ok,
            "skipped_empty": skipped_empty,
        },
        "ms": {
            "geometry": round(geometry_ms, 2),
            "icons": round(icons_ms, 2),
            "counts": round(counts_ms, 2),
            "total": round(total_ms, 2),
        },
    }
    if recognizer is not None:
        result["recognizer"] = recognizer.describe()
    return result


__all__ = [
    "CALIBRATED_GRID", "COUNT_OPTIONS", "CountResult", "EMPTY_ICON_STD", "PAGE_DEFS",
    "align_offset_y", "build_count_mask", "cell_looks_empty", "crop_count_area",
    "enumerate_cells", "finalize_count", "grid_for_page", "grid_public_info",
    "normalize_count_digits", "normalize_number_text", "normalize_page", "page_label",
    "parse_number_strict", "recognize_count", "scan_frame",
]
