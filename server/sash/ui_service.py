"""Standalone HTTP UI-perception service for Lumine2 tool use.

Runs next to ``sash.server`` (default 0.0.0.0:8010) and keeps OCR + icon
grounding + UI-state / map-marker template perception off the game PC:

    GET  /health            -> readiness, warm-up state, loaded templates/assets, model status
    POST /ui/locate         -> {"image", "directives":[...]} (text/icon/template)
    POST /ui/observe        -> {"image", "want":["state","templates","map","texts","panel","buttons"]}
    POST /map/markers       -> {"image", "classes"?, "panel_open"?} -> map pins + big-map info
    POST /ui/click_template -> {"image", "target":"<template_key|alias>"} -> click plan
    POST /bag/scan_frame    -> {"image", "page"?, "mode"?(auto|item|grid), "offset_y"?, "auto_align"?}
    POST /bag/meta          -> {"names":[...]} -> page/sort_order/aliases from item.csv
    POST /bag/recognize_icon-> {"image"} -> single icon prediction (debug/tests)
    POST /map/position      -> {"image", "previous"?:{x,y}} -> minimap SIFT position (world x,y)
    POST /map/points        -> {"query"?, "kind"?, "near":[x,y]?, "radius"?, "limit"?} -> teleport points
    POST /map/plan_route    -> {"image", "target":{x,y}} -> locate big map + click/drag plan

Start with::

    python -m sash.ui_service --host 0.0.0.0 --port 8010

No authentication: bind to a trusted LAN or localhost (same caveat as the
model server).
"""

from __future__ import annotations

import argparse
import base64
from contextlib import asynccontextmanager
import threading

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from sash import bag_meta as bm
from sash import grid_scan as gs
from sash import item_recognizer as irec
from sash import map_locator as mloc
from sash import map_route as mroute
from sash import ui_assets as ua
from sash import ui_map as um
from sash import ui_models as umodels
from sash import ui_state as us
from sash.ui_perception import PerceptionEngine, decode_image

SERVICE_NAME = "ui-perceive"
SERVICE_VERSION = 6
CAPABILITIES = [
    "ui.locate", "ui.observe", "map.markers", "ui.click_template",
    "bag.scan_frame", "bag.meta", "bag.recognize_icon",
    "map.position", "map.points", "map.plan_route",
]

ENGINE = PerceptionEngine()


def _warm_all() -> None:
    ENGINE.warmup()
    umodels.warmup()


def start_warmup() -> threading.Thread:
    thread = threading.Thread(target=_warm_all, name="ui-perceive-warmup", daemon=True)
    thread.start()
    return thread


def _assets_summary() -> dict:
    pack = ua.load_assets()
    if pack is None:
        return {"loaded": False, "dir": str(ua.assets_dir()), "assets_version": None}
    groups: dict[str, int] = {}
    for spec in pack.templates.values():
        groups[spec.role] = groups.get(spec.role, 0) + 1
    return {
        "loaded": True,
        "dir": str(pack.directory),
        "templates": len(pack.templates),
        "groups": groups,
        "version": pack.version,
        "bettergi_version": pack.bettergi_version,
        "assets_version": pack.assets_version,
        "reference_size": list(pack.reference_size),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    start_warmup()
    yield


app = FastAPI(title="Lumine UI Perception", lifespan=lifespan)


@app.get("/health")
def health():
    models_info = umodels.models_summary()
    assets_info = _assets_summary()
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "warmed": bool(ENGINE.warmed),
        "warmup_error": ENGINE.warmup_error,
        "templates": [template.key for template in ENGINE.templates],
        "capabilities": CAPABILITIES,
        "assets_version": assets_info.get("assets_version"),
        "reference_size": assets_info.get("reference_size"),
        "assets": assets_info,
        "models": models_info,
        "bag": {
            "recognizer_mode": irec.default_mode(),
            "models_loaded": bool(models_info.get("loaded")),
        },
        "map": mloc.map_summary(),
    }


async def _read_image(payload: dict):
    image_b64 = payload.get("image")
    if not isinstance(image_b64, str) or not image_b64.strip():
        raise HTTPException(status_code=400, detail="missing 'image' (base64 JPEG/PNG)")
    if image_b64.startswith("data:") and "," in image_b64:
        image_b64 = image_b64.split(",", 1)[1]
    try:
        return decode_image(base64.b64decode(image_b64))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid image: {exc}")


async def _read_payload(request: Request) -> dict:
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid JSON body: {exc}")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    return payload


@app.post("/ui/locate")
async def ui_locate(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    directives = payload.get("directives") or []
    if not isinstance(directives, list):
        raise HTTPException(status_code=400, detail="'directives' must be a list")
    result = await run_in_threadpool(
        ENGINE.locate,
        frame,
        directives,
        include_texts=bool(payload.get("include_texts", False)),
        include_icons=bool(payload.get("include_icons", True)),
    )
    result["ok"] = True
    return result


@app.post("/ui/observe")
async def ui_observe(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    pack = await run_in_threadpool(ua.load_assets)
    if pack is None:
        raise HTTPException(status_code=503, detail="ui_assets_missing: run tools/import_bettergi_assets.py")
    want = payload.get("want")
    if want is None:
        want = ["state", "templates"]
        if payload.get("include_texts"):
            want.append("texts")
    if not isinstance(want, list):
        raise HTTPException(status_code=400, detail="'want' must be a list")
    try:
        result = await run_in_threadpool(us.observe, frame, pack, engine=ENGINE, want=want)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    result["ok"] = True
    return result


@app.post("/map/markers")
async def map_markers(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    pack = await run_in_threadpool(ua.load_assets)
    if pack is None:
        raise HTTPException(status_code=503, detail="ui_assets_missing: run tools/import_bettergi_assets.py")
    classes = payload.get("classes")
    if classes is not None and (not isinstance(classes, list) or not all(isinstance(c, str) for c in classes)):
        raise HTTPException(status_code=400, detail="'classes' must be a list of strings")
    scales = payload.get("scales")
    if scales is not None and (not isinstance(scales, list) or len(scales) != 3
                               or not all(isinstance(v, (int, float)) for v in scales)):
        raise HTTPException(status_code=400, detail="'scales' must be [start, end, step]")
    threshold = payload.get("threshold")
    if threshold is not None and not isinstance(threshold, (int, float)):
        raise HTTPException(status_code=400, detail="'threshold' must be a number")
    panel_open = bool(payload.get("panel_open", False))
    try:
        result = await run_in_threadpool(
            um.markers, frame, pack,
            classes=classes, threshold=float(threshold) if threshold is not None else None,
            scales=tuple(float(v) for v in scales) if scales is not None else None,
            panel_open=panel_open,
        )
        result["big_map"] = await run_in_threadpool(us.big_map_info, frame, pack)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    result["ok"] = True
    return result


@app.post("/ui/click_template")
async def ui_click_template(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    target = payload.get("target")
    if not isinstance(target, str) or not target.strip():
        raise HTTPException(status_code=400, detail="missing 'target' (template key or alias)")
    pack = await run_in_threadpool(ua.load_assets)
    if pack is None:
        raise HTTPException(status_code=503, detail="ui_assets_missing: run tools/import_bettergi_assets.py")
    hit, spec = await run_in_threadpool(ua.resolve_template, frame, pack, target.strip())
    if spec is None:
        return {"ok": False, "target": target, "plan": None, "reason": "no_template"}
    if hit is None:
        return {"ok": False, "target": target, "plan": None, "reason": "no_match",
                "template": spec.key, "threshold": spec.threshold}
    x0, y0, x1, y1 = hit.bbox
    plan = {
        "target": target,
        "text": spec.key,
        "kind": "icon",
        "source": f"template:{spec.key}",
        "bbox": [int(x0), int(y0), int(x1), int(y1)],
        "point": [int(hit.point[0]), int(hit.point[1])],
        "score": round(float(hit.score), 3),
        "frame_size": [int(frame.shape[1]), int(frame.shape[0])],
    }
    return {"ok": True, "target": target, "template": spec.key, "plan": plan, "score": plan["score"]}


@app.post("/map/points")
async def map_points(request: Request):
    payload = await _read_payload(request)
    near = payload.get("near")
    if near is not None:
        if (not isinstance(near, (list, tuple)) or len(near) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in near)):
            raise HTTPException(status_code=400, detail="'near' must be [x, y]")
    radius = payload.get("radius")
    if radius is not None and (isinstance(radius, bool) or not isinstance(radius, (int, float))):
        raise HTTPException(status_code=400, detail="'radius' must be a number")
    limit = payload.get("limit", 8)
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise HTTPException(status_code=400, detail="'limit' must be an integer")
    limit = max(1, min(limit, 64))
    query = payload.get("query")
    if query is not None and not isinstance(query, str):
        raise HTTPException(status_code=400, detail="'query' must be a string")
    kind = payload.get("kind")
    if isinstance(kind, list):
        kind = [str(item) for item in kind]
    elif kind is not None and not isinstance(kind, str):
        raise HTTPException(status_code=400, detail="'kind' must be a string or list")
    region = payload.get("region")
    country = payload.get("country")
    if region is not None and not isinstance(region, str):
        raise HTTPException(status_code=400, detail="'region' must be a string")
    if country is not None and not isinstance(country, str):
        raise HTTPException(status_code=400, detail="'country' must be a string")
    try:
        assets = await run_in_threadpool(mloc.load_map)
        if near is not None:
            points = await run_in_threadpool(
                assets.near_points, float(near[0]), float(near[1]),
                radius=float(radius) if radius is not None else 300.0, kind=kind, limit=limit)
        else:
            points = await run_in_threadpool(
                assets.find_points, query, kind=kind, region=region, country=country, limit=limit)
    except (RuntimeError, mloc.MapAssetsMissing) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"ok": True, "count": len(points), "points": points}


@app.post("/map/position")
async def map_position(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    previous = payload.get("previous")
    if previous is not None and not isinstance(previous, dict):
        raise HTTPException(status_code=400, detail="'previous' must be an object with x/y")
    try:
        assets = await run_in_threadpool(mloc.load_map)
    except (RuntimeError, mloc.MapAssetsMissing) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    position = await run_in_threadpool(assets.locate_minimap, frame, previous=previous)
    return {"ok": True, "available": True, "position": position}


@app.post("/map/plan_route")
async def map_plan_route(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    target = payload.get("target")
    if not isinstance(target, dict):
        raise HTTPException(status_code=400, detail="'target' must be an object with x/y")
    for axis in ("x", "y"):
        value = target.get(axis)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise HTTPException(status_code=400, detail=f"'target.{axis}' must be a number")
    max_drag = payload.get("max_drag")
    if max_drag is not None and (isinstance(max_drag, bool) or not isinstance(max_drag, (int, float))):
        raise HTTPException(status_code=400, detail="'max_drag' must be a number")
    hint = payload.get("hint")
    if hint is not None and not isinstance(hint, dict):
        raise HTTPException(status_code=400, detail="'hint' must be an object with center_image/scale")
    try:
        result = await run_in_threadpool(
            mroute.plan_route, frame, target,
            max_drag=float(max_drag) if max_drag is not None else None,
            hint=hint)
    except (RuntimeError, mloc.MapAssetsMissing) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    pack = await run_in_threadpool(ua.load_assets)
    if pack is not None:
        try:
            result["big_map"] = await run_in_threadpool(us.big_map_info, frame, pack)
        except Exception:  # noqa: BLE001 - zoom readout is informational only
            result["big_map"] = None
    result["ok"] = True
    return result


async def _bag_recognizer(mode):
    try:
        return await run_in_threadpool(irec.get_item_recognizer, mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/bag/scan_frame")
async def bag_scan_frame(request: Request):
    payload = await _read_payload(request)
    frame = await _read_image(payload)
    page = payload.get("page", "material")
    if not isinstance(page, str) or not page.strip():
        raise HTTPException(status_code=400, detail="'page' must be a non-empty string")
    mode = payload.get("mode", "auto")
    if not isinstance(mode, str):
        raise HTTPException(status_code=400, detail="'mode' must be a string")
    mode_key = mode.strip().lower()
    if mode_key in ("", "auto"):
        mode_key = None
    elif mode_key not in ("item", "grid"):
        raise HTTPException(status_code=400, detail="'mode' must be auto|item|grid")
    auto_align = bool(payload.get("auto_align", False))
    offset_y = payload.get("offset_y")
    if offset_y is not None:
        if isinstance(offset_y, bool) or not isinstance(offset_y, (int, float)):
            raise HTTPException(status_code=400, detail="'offset_y' must be a number")
        offset_y = float(offset_y)
    include_debug = bool(payload.get("include_debug", False))
    grid = payload.get("grid")
    if grid is not None and not isinstance(grid, dict):
        raise HTTPException(status_code=400, detail="'grid' must be an object")
    recognizer = await _bag_recognizer(mode_key)
    try:
        result = await run_in_threadpool(
            gs.scan_frame, frame, page=page, mode=mode, recognizer=recognizer,
            ocr_rec=ENGINE.ocr_rec_only, offset_y=offset_y, auto_align=auto_align,
            include_debug=include_debug, grid_override=grid,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    result["ok"] = True
    return result


@app.post("/bag/meta")
async def bag_meta(request: Request):
    payload = await _read_payload(request)
    names = payload.get("names")
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise HTTPException(status_code=400, detail="'names' must be a list of strings")
    if len(names) > 64:
        raise HTTPException(status_code=400, detail="'names' exceeds 64 entries")
    try:
        items = await run_in_threadpool(bm.lookup_names, [name.strip() for name in names])
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"ok": True, "count": len(items), "items": items}


@app.post("/bag/recognize_icon")
async def bag_recognize_icon(request: Request):
    payload = await _read_payload(request)
    icon = await _read_image(payload)
    mode = payload.get("mode")
    if mode is not None and not isinstance(mode, str):
        raise HTTPException(status_code=400, detail="'mode' must be a string")
    mode_key = (mode or "").strip().lower() or None
    if mode_key not in (None, "item", "grid"):
        raise HTTPException(status_code=400, detail="'mode' must be item|grid")
    recognizer = await _bag_recognizer(mode_key)
    prediction = await run_in_threadpool(recognizer.recognize, icon)
    return {
        "ok": True,
        "prediction": prediction.as_dict() if prediction is not None else None,
        "recognizer": recognizer.describe(),
    }


def main(argv=None):
    import uvicorn

    parser = argparse.ArgumentParser(description="Lumine2 UI perception service (OCR + icon/state/map grounding)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--prewarm-delay", type=float, default=0.0,
                        help="seconds to wait before preloading OCR models")
    parser.add_argument("--access-log", action="store_true")
    args = parser.parse_args(argv)
    if args.prewarm_delay > 0:
        timer = threading.Timer(args.prewarm_delay, _warm_all)
        timer.daemon = True
        timer.start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info",
                access_log=args.access_log)


if __name__ == "__main__":
    main()
