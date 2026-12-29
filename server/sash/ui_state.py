# -*- coding: utf-8 -*-
"""Scene / UI-state detection on top of the local template asset pack.

This is a small, independent Python re-implementation of the state signals we
need from BetterGI's BvStatus (main UI / big map / bag page / closable menu /
talk / party / prompt), driven by the JSON rules in ``ui_assets/manifest.json``.
"""
from __future__ import annotations

import time

from sash import ui_assets as ua
from sash import ui_stability as stability

DEFAULT_STATE_KEYS = (
    "in_main_ui", "in_big_map", "in_talk", "closable",
    "in_domain", "party_view", "prompt_dialog",
)


def _rule_matches(rule: dict, found: set[str]) -> bool:
    all_keys = list(rule.get("all") or [])
    any_keys = list(rule.get("any") or [])
    none_keys = list(rule.get("none") or [])
    if all_keys and not all(k in found for k in all_keys):
        return False
    if any_keys and not any(k in found for k in any_keys):
        return False
    if any(k in found for k in none_keys):
        return False
    return bool(all_keys or any_keys)


def _hit_point_in_rect(hit, rect) -> bool:
    x, y = hit.point
    x0, y0, x1, y1 = rect
    return x0 <= x <= x1 and y0 <= y <= y1


def big_map_info(frame, pack: ua.AssetPack, hits: list[ua.Hit] | None = None) -> dict:
    """Big-map flags plus zoom slider readout (raw slider position, not a guessed level)."""
    by_key = {h.key: h for h in (hits or [])}
    scale = by_key.get("map_scale_button")
    if scale is None:
        spec = pack.templates.get("map_scale_button")
        if spec is not None:
            scale = ua.match_template(frame, spec, reference_size=pack.reference_size)
    settings = by_key.get("map_settings_button")
    if settings is None:
        spec = pack.templates.get("map_settings_button")
        if spec is not None:
            settings = ua.match_template(frame, spec, reference_size=pack.reference_size)
    underground_hit = by_key.get("map_underground_switch") or by_key.get("map_underground_to_ground")
    if underground_hit is None:
        for key in ("map_underground_switch", "map_underground_to_ground"):
            spec = pack.templates.get(key)
            if spec is not None:
                hit = ua.match_template(frame, spec, reference_size=pack.reference_size)
                if hit is not None:
                    underground_hit = hit
                    break
    is_big_map = scale is not None or settings is not None
    info = {
        "is_big_map": is_big_map,
        "underground": underground_hit is not None,
        "scale_button": scale.as_dict() if scale is not None else None,
        "settings_button": settings.as_dict() if settings is not None else None,
        "zoom_slider_y": None,
        "zoom_ratio": None,
        "scale_level": None,  # needs calibrated zoom-track mapping; see map.zoom_track in manifest
    }
    if scale is not None:
        track = (pack.map_config.get("zoom_track") or {}) if pack else {}
        top = float(track.get("top_y", 440))
        bottom = float(track.get("bottom_y", 640))
        cy = float(scale.point[1])
        info["zoom_slider_y"] = cy
        if bottom > top:
            ratio = (cy - top) / (bottom - top)
            info["zoom_ratio"] = round(max(0.0, min(1.0, ratio)), 3)
        calibration = track.get("level_at_y")
        if isinstance(calibration, dict) and calibration:
            # Optional two-point calibration: {"440": 6.0, "640": 1.0}
            try:
                pts = sorted((float(k), float(v)) for k, v in calibration.items())
                if len(pts) >= 2:
                    y0, v0 = pts[0]
                    y1, v1 = pts[-1]
                    if y1 != y0:
                        lvl = v0 + (cy - y0) * (v1 - v0) / (y1 - y0)
                        info["scale_level"] = round(max(min(v0, v1), min(max(v0, v1), lvl)), 2)
            except Exception:
                pass
    return info


def detect_state(frame, pack: ua.AssetPack, *, extra_roles: tuple[str, ...] = ()) -> dict:
    """Run state/bag-tab (and optional extra) templates and classify the frame."""
    started = time.perf_counter()
    hits = ua.match_role(frame, pack, ("state", "bag_tab") + tuple(extra_roles))
    found = {h.key for h in hits}
    flags = {key: _rule_matches(pack.states.get(key, {}), found) for key in DEFAULT_STATE_KEYS}
    # Unknown rule keys defined in the manifest are evaluated too.
    for key, rule in pack.states.items():
        flags.setdefault(key, _rule_matches(rule, found))
    bag_hits = [h for h in hits if h.role == "bag_tab"]
    bag_hit = bag_hits[0] if bag_hits else None

    if flags.get("in_talk"):
        category = "talk"
    elif flags.get("in_big_map"):
        category = "big_map"
    elif bag_hit is not None:
        category = "bag"
    elif flags.get("in_main_ui"):
        category = "main"
    elif flags.get("closable") or flags.get("prompt_dialog") or flags.get("party_view"):
        category = "menu"
    elif flags.get("in_domain"):
        category = "domain"
    else:
        category = "unknown"

    return {
        "category": category,
        "flags": flags,
        "bag_page": bag_hit.meta.get("page") if bag_hit else None,
        "bag_page_label": bag_hit.meta.get("page_label") if bag_hit else None,
        "hits": hits,
        "ms": round((time.perf_counter() - started) * 1000.0, 1),
    }


def observe(frame, pack: ua.AssetPack | None = None, *, engine=None, want=None,
            ocr_items=None) -> dict:
    """Main perception entry point behind POST /ui/observe.

    ``want`` keys: "state" (default), "templates" (default), "buttons", "map",
    "texts", "panel" (map right-panel title/breadcrumb/confirm/close).
    """
    started = time.perf_counter()
    if pack is None:
        pack = ua.load_assets()
    if pack is None:
        raise RuntimeError("ui_assets_missing: run tools/import_bettergi_assets.py or set LUMINE_UI_ASSETS_DIR")
    want_set = set(want or ("state", "templates"))
    extra_roles = ("button",) if "buttons" in want_set else ()
    state = detect_state(frame, pack, extra_roles=extra_roles)

    frame_size = [int(frame.shape[1]), int(frame.shape[0])]
    # A blank / flat frame is a loading transition (black fade, white flash,
    # region load).  Template hits on such frames are noise - a white fade once
    # matched the close button and made the client "close" a loading screen.
    loading = bool(stability.is_loading_frame(frame))
    if loading and state["category"] != "unknown":
        state["category"] = "unknown"
        state["hits"] = []
        state["flags"] = {key: False for key in state["flags"]}
        state["bag_page"] = None
        state["bag_page_label"] = None
    loading = bool(state["category"] == "unknown" and loading)
    response: dict = {
        "frame_size": frame_size,
        "loading": loading,
        "ui": {
            "category": state["category"],
            "flags": state["flags"],
            "loading": loading,
        },
        "bag_page": state["bag_page"],
        "bag_page_label": state["bag_page_label"],
    }
    if "templates" in want_set or "buttons" in want_set or "state" in want_set:
        response["templates"] = [h.as_dict() for h in state["hits"]]

    map_info = None
    if "map" in want_set or "panel" in want_set:
        map_info = big_map_info(frame, pack, hits=state["hits"])
    if "map" in want_set:
        response["map"] = map_info

    if "texts" in want_set or "panel" in want_set or ocr_items is not None:
        if ocr_items is None:
            if engine is None:
                raise RuntimeError("ocr engine not available for requested texts/panel")
            ocr_input = frame
            offset_x = 0
            # Panel-only requests only need the right-hand detail panel; OCR'ing
            # that ROI is ~10x faster than a full-screen pass (see M3 notes).
            if "panel" in want_set and "texts" not in want_set:
                frame_h, frame_w = frame.shape[:2]
                # 1300px (not 1420px) keeps the top-right OCR "X" detectable on
                # JPEG frames; the narrower crop lost it after JPEG compression.
                crop_x = max(0, int(round(1300 * frame_w / 1920.0)))
                if crop_x >= 48 and frame_w - crop_x >= 64:
                    ocr_input = frame[:, crop_x:]
                    offset_x = crop_x
            ocr_items = engine.ocr(ocr_input)
            if offset_x:
                from sash.ui_perception import OcrItem

                ocr_items = [
                    OcrItem(item.text,
                            (item.bbox[0] + offset_x, item.bbox[1],
                             item.bbox[2] + offset_x, item.bbox[3]),
                            item.score)
                    for item in ocr_items
                ]
        if "texts" in want_set:
            response["texts"] = [item.as_dict() for item in ocr_items]
        if "panel" in want_set:
            from sash import ui_map

            response["panel"] = ui_map.panel_fields(ocr_items, frame_size=frame_size)

    ms = state["ms"]
    response["ms"] = {
        "templates": round(ms, 1),
        "total": round((time.perf_counter() - started) * 1000.0, 1),
    }
    return response
