# -*- coding: utf-8 -*-
"""Big-map markers and teleport-panel parsing.

- ``markers``: multi-scale template matching for map pins (validated on the
  klvf-16 map frame: 24/24 teleport waypoints, 0 false positives).
- ``panel_fields``: parses OCR items from the right-hand anchor panel that
  opens after clicking a pin: title, breadcrumb (e.g. 璃月地中之盐), 传送 button
  and close X.
"""
from __future__ import annotations

import time

from sash import ui_assets as ua

DEFAULT_CLASSES = ("teleport_waypoint", "statue_of_the_seven", "domain", "domain2")
TITLE_KEYWORDS = (
    "传送锚点", "七天神像", "秘境", "征讨领域", "深境螺旋", "尘歌壶", "传送点",
    "Teleport Waypoint", "Statue of The Seven", "Domain",
)
CLOSE_TEXTS = {"x", "×", "✕", "✖", "╳", "close", "关闭", "关掉"}
CONFIRM_TEXTS = {"确定", "确认", "teleport", "confirm", "ok"}
# Downscaled frames (1280x720 / 1600x900) shrink the pin template to ~21x30px;
# matching scores spread wider and one borderline false positive appeared at the
# 0.92 waypoint threshold (score 0.9209 at 720p, 0 false positives at 1080p).
# Add a tiny margin only when the frame is smaller than the 1920x1080 reference.
DOWNSCALE_THRESHOLD_MARGIN = 0.004


def _matches_class(spec: ua.TemplateSpec, class_name: str) -> bool:
    return spec.key == class_name or spec.meta.get("class") == class_name


def _active_forbidden_regions(pack: ua.AssetPack, panel_open: bool, frame_size):
    regions = (pack.map_config or {}).get("forbidden_regions") or []
    frame_w, frame_h = frame_size
    base = frame_w / float(pack.reference_size[0])
    active = []
    for region in regions:
        when = region.get("when", "always")
        if when == "panel_open" and not panel_open:
            continue
        rect = region.get("rect")
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            continue
        x0, y0, x1, y1 = ua.scale_box(tuple(rect), base, frame_w, frame_h)
        active.append((str(region.get("name", "")), (x0, y0, x1, y1)))
    return active


def markers(frame, pack: ua.AssetPack | None = None, *, classes=None, threshold=None,
            scales=None, panel_open: bool = False) -> dict:
    """Detect map markers. ``classes`` accepts class names (teleport_waypoint,
    domain, statue_of_the_seven, ...) or template keys."""
    started = time.perf_counter()
    if pack is None:
        pack = ua.load_assets()
    if pack is None:
        raise RuntimeError("ui_assets_missing: run tools/import_bettergi_assets.py or set LUMINE_UI_ASSETS_DIR")
    wanted = list(classes) if classes else list(DEFAULT_CLASSES)
    specs = [spec for spec in pack.templates.values()
             if spec.role == "map_marker" and any(_matches_class(spec, c) for c in wanted)]
    frame_h, frame_w = frame.shape[:2]
    forbidden = _active_forbidden_regions(pack, panel_open, (frame_w, frame_h))
    base_scale = frame_w / float(pack.reference_size[0])
    found: list[dict] = []
    for spec in specs:
        if threshold is not None:
            threshold_use = threshold
        else:
            threshold_use = spec.threshold
            if base_scale < 0.95:
                threshold_use += DOWNSCALE_THRESHOLD_MARGIN
        hits = ua.candidate_hits(
            frame, spec,
            threshold=threshold_use,
            scales=scales,
            reference_size=pack.reference_size,
            max_candidates=80,
        )
        for hit in hits:
            x, y = hit.point
            if any(rx0 <= x <= rx1 and ry0 <= y <= ry1 for _, (rx0, ry0, rx1, ry1) in forbidden):
                continue
            entry = hit.as_dict()
            entry["class"] = spec.meta.get("class", spec.key)
            found.append(entry)
    # Deterministic top-to-bottom / left-to-right ordering.
    found.sort(key=lambda m: (m["point"][1] // 32, m["point"][0]))
    return {
        "frame_size": [int(frame_w), int(frame_h)],
        "markers": found,
        "classes": wanted,
        "counts": {c: sum(1 for m in found if m["class"] == c) for c in sorted({m["class"] for m in found})},
        "ms": round((time.perf_counter() - started) * 1000.0, 1),
    }


def _item_text(item) -> str:
    if isinstance(item, dict):
        return str(item.get("text", ""))
    return str(getattr(item, "text", ""))


def _item_bbox(item):
    if isinstance(item, dict):
        b = item.get("bbox")
    else:
        b = getattr(item, "bbox", None)
    if not b or len(b) != 4:
        return (0, 0, 0, 0)
    return tuple(int(v) for v in b)


def _item_score(item) -> float:
    if isinstance(item, dict):
        return float(item.get("score", 0.0))
    return float(getattr(item, "score", 0.0))


def _item_dict(item) -> dict:
    x0, y0, x1, y1 = _item_bbox(item)
    return {
        "text": _item_text(item),
        "bbox": [x0, y0, x1, y1],
        "point": [(x0 + x1) // 2, (y0 + y1) // 2],
        "score": round(_item_score(item), 3),
    }


def panel_fields(ocr_items, *, frame_size=(1920, 1080)) -> dict:
    """Extract the anchor detail panel fields from OCR items (frame coordinates)."""
    frame_w, frame_h = int(frame_size[0]), int(frame_size[1])
    scale = frame_w / 1920.0
    panel_x = 1420.0 * scale
    items = [it for it in (ocr_items or []) if _item_text(it).strip()]

    def center(it):
        x0, y0, x1, y1 = _item_bbox(it)
        return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)

    in_panel = [it for it in items if center(it)[0] >= panel_x]
    panel: dict = {"title": None, "breadcrumb": None, "confirm": None, "close": None}

    # Title: top band of the panel, known header keywords first.
    top_band = [it for it in in_panel if center(it)[1] <= 90 * scale]
    for keyword in TITLE_KEYWORDS:
        key_text = keyword.casefold()
        for it in sorted(top_band, key=lambda i: -_item_score(i)):
            if key_text in _item_text(it).casefold():
                panel["title"] = _item_dict(it)
                break
        if panel["title"] is not None:
            break

    # Breadcrumb: second band, e.g. "璃月地中之盐" (possibly split into boxes).
    crumb_items = [it for it in in_panel
                   if 92 * scale <= center(it)[1] <= 150 * scale
                   and _item_text(it).strip() not in TITLE_KEYWORDS]
    crumb_items.sort(key=lambda i: (_item_bbox(i)[1] // 16, _item_bbox(i)[0]))
    if crumb_items:
        joined = "".join(_item_text(it).strip() for it in crumb_items)
        panel["breadcrumb"] = {
            "text": joined,
            "items": [_item_dict(it) for it in crumb_items],
        }

    # Confirm button: bottom of panel, short text containing 传送 or locale keyword.
    for it in sorted(in_panel, key=lambda i: -_item_score(i)):
        txt = ua.normalize_target(_item_text(it))
        cx, cy = center(it)
        if (cy >= 900 * scale
                and ("传送" in txt or txt in CONFIRM_TEXTS)
                and len(txt) <= 8):
            # Avoid the long description lines (they are wide and high up anyway).
            panel["confirm"] = _item_dict(it)
            break

    # Close button: top-right corner token.
    for it in sorted(in_panel, key=lambda i: -_item_score(i)):
        txt = ua.normalize_target(_item_text(it))
        x0, y0, x1, y1 = _item_bbox(it)
        if y1 <= 110 * scale and x0 >= 1780 * scale and txt in CLOSE_TEXTS:
            panel["close"] = _item_dict(it)
            break

    return panel
