"""Standalone HTTP UI-perception service for Lumine2 tool use.

Runs next to ``sash.server`` (default 0.0.0.0:8010) and keeps OCR + icon
grounding + UI-state / map-marker template perception off the game PC:

    GET  /health            -> readiness, warm-up state, loaded templates/assets, model status
    POST /ui/locate         -> {"image", "directives":[...]} (text/icon/template)
    POST /ui/observe        -> {"image", "want":["state","templates","map","texts","panel","buttons"]}
    POST /map/markers       -> {"image", "classes"?, "panel_open"?} -> map pins + big-map info
    POST /ui/click_template -> {"image", "target":"<template_key|alias>"} -> click plan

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

from sash import ui_assets as ua
from sash import ui_map as um
from sash import ui_models as umodels
from sash import ui_state as us
from sash.ui_perception import PerceptionEngine, decode_image

SERVICE_NAME = "ui-perceive"
SERVICE_VERSION = 3
CAPABILITIES = ["ui.locate", "ui.observe", "map.markers", "ui.click_template"]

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
        return {"loaded": False, "dir": str(ua.assets_dir())}
    groups: dict[str, int] = {}
    for spec in pack.templates.values():
        groups[spec.role] = groups.get(spec.role, 0) + 1
    return {
        "loaded": True,
        "dir": str(pack.directory),
        "templates": len(pack.templates),
        "groups": groups,
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    start_warmup()
    yield


app = FastAPI(title="Lumine UI Perception", lifespan=lifespan)


@app.get("/health")
def health():
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "warmed": bool(ENGINE.warmed),
        "warmup_error": ENGINE.warmup_error,
        "templates": [template.key for template in ENGINE.templates],
        "capabilities": CAPABILITIES,
        "assets": _assets_summary(),
        "models": umodels.models_summary(),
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
