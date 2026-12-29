"""Standalone HTTP UI-perception service for Lumine2 tool use.

Runs next to ``sash.server`` (default 0.0.0.0:8010) and keeps OCR + icon
grounding off the game PC:

    GET  /health      -> service readiness, warm-up state, loaded templates
    POST /ui/locate   -> {"image": base64 frame, "directives": [...]}
                         -> {"results": [{kind,target,plan|None,tried}], "texts", "icons", "ms"}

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

from sash.ui_perception import PerceptionEngine, decode_image

SERVICE_NAME = "ui-perceive"
SERVICE_VERSION = 1

ENGINE = PerceptionEngine()


def start_warmup() -> threading.Thread:
    thread = threading.Thread(target=ENGINE.warmup, name="ui-perceive-warmup", daemon=True)
    thread.start()
    return thread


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
    }


@app.post("/ui/locate")
async def ui_locate(request: Request):
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid JSON body: {exc}")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    image_b64 = payload.get("image")
    if not isinstance(image_b64, str) or not image_b64.strip():
        raise HTTPException(status_code=400, detail="missing 'image' (base64 JPEG/PNG)")
    if image_b64.startswith("data:") and "," in image_b64:
        image_b64 = image_b64.split(",", 1)[1]
    try:
        frame = decode_image(base64.b64decode(image_b64))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid image: {exc}")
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


def main(argv=None):
    import uvicorn

    parser = argparse.ArgumentParser(description="Lumine2 UI perception service (OCR + icon grounding)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--prewarm-delay", type=float, default=0.0,
                        help="seconds to wait before preloading OCR models")
    parser.add_argument("--access-log", action="store_true")
    args = parser.parse_args(argv)
    if args.prewarm_delay > 0:
        timer = threading.Timer(args.prewarm_delay, ENGINE.warmup)
        timer.daemon = True
        timer.start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info",
                access_log=args.access_log)


if __name__ == "__main__":
    main()
