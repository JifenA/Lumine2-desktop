"""HTTP client for the server-side UI perception service (OCR + icon grounding).

When ``LUMINE_UI_URL`` is configured (e.g. ``http://192.168.0.30:8010``) the
game client no longer runs OCR locally: it JPEG-encodes the observation frame
and sends the tool directives parsed from Lumine2's thought to the server,
which returns ready-to-click plans (frame-pixel points).  The client keeps only
capture, absolute cursor movement, clicking and verification.
"""

from __future__ import annotations

import base64
import os
import time

UI_URL_ENV = "LUMINE_UI_URL"
_DISABLED_VALUES = {"0", "false", "off", "no"}
TOOL_CAPABILITIES = ("ui.observe", "map.markers", "ui.click_template")
BAG_CAPABILITIES = ("bag.scan_frame", "bag.meta")
MAP_CAPABILITIES = ("map.position", "map.points", "map.plan_route")


def remote_ui_service_url(environ=None):
    """Base URL of the UI perception service, or None when unset/disabled."""
    env = os.environ if environ is None else environ
    value = env.get(UI_URL_ENV, "").strip()
    if not value or value.casefold() in _DISABLED_VALUES:
        return None
    if "://" not in value:
        value = "http://" + value
    return value.rstrip("/")


class RemoteUiClient:
    """Small requests-based client for ``POST /ui/locate`` and ``GET /health``."""

    def __init__(self, base_url=None, *, timeout: float = 20.0, jpeg_quality: int = 92,
                 session=None):
        base = base_url if base_url is not None else remote_ui_service_url()
        if not base:
            raise ValueError(f"UI perception service URL is not configured ({UI_URL_ENV})")
        self.base_url = base.rstrip("/")
        self.timeout = float(timeout)
        self.jpeg_quality = int(jpeg_quality)
        self._session = session

    def _session_or_create(self):
        if self._session is None:
            import requests

            self._session = requests.Session()
        return self._session

    def encode_frame(self, frame) -> str:
        """Encode a BGR frame as base64 JPEG text for the JSON request."""
        import cv2
        import numpy as np

        image = np.ascontiguousarray(frame[..., :3]) if getattr(frame, "ndim", 0) == 3 else frame
        ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        if not ok:
            raise RuntimeError("Failed to encode observation frame as JPEG")
        return base64.b64encode(buffer.tobytes()).decode("ascii")

    def locate(self, frame, directives, *, include_texts: bool = False,
               include_icons: bool = True, timeout=None) -> dict:
        """Ask the service to resolve directives on this frame."""
        payload = {
            "image": self.encode_frame(frame),
            "directives": [
                {"kind": str(d.get("kind", "click")),
                 "target": str(d.get("target", "")),
                 "explicit": bool(d.get("explicit", False))}
                for d in directives
            ],
            "include_texts": bool(include_texts),
            "include_icons": bool(include_icons),
        }
        started = time.perf_counter()
        response = self._session_or_create().post(
            self.base_url + "/ui/locate", json=payload,
            timeout=timeout if timeout is not None else self.timeout)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise RuntimeError("UI service returned an unexpected payload")
        data.setdefault("client_ms", round((time.perf_counter() - started) * 1000.0, 1))
        return data

    def _post(self, path: str, payload: dict, timeout=None) -> dict:
        started = time.perf_counter()
        response = self._session_or_create().post(
            self.base_url + path, json=payload,
            timeout=timeout if timeout is not None else self.timeout)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(f"UI service returned invalid JSON for {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"UI service returned an unexpected payload for {path}")
        data.setdefault("client_ms", round((time.perf_counter() - started) * 1000.0, 1))
        return data

    def observe(self, frame, *, want=("state",), include_map: bool = False,
                timeout=None) -> dict:
        """POST /ui/observe: classify the UI scene, bag tab and map state."""
        wants = [str(item) for item in (want or ("state",))]
        if not wants:
            wants = ["state"]
        if include_map and "map" not in wants:
            wants.append("map")
        data = self._post("/ui/observe",
                          {"image": self.encode_frame(frame), "want": wants}, timeout)
        if not isinstance(data.get("ui"), dict) or not isinstance(data["ui"].get("category"), str):
            raise RuntimeError("UI service returned an unexpected observe payload")
        return data

    def map_markers(self, frame, *, classes=None, scales=None, threshold=None,
                    panel_open: bool = False, timeout=None) -> dict:
        """POST /map/markers: detect big-map pins on the current frame."""
        payload = {"image": self.encode_frame(frame)}
        if classes:
            payload["classes"] = [str(item) for item in classes]
        if scales is not None:
            payload["scales"] = [float(value) for value in scales]
        if threshold is not None:
            payload["threshold"] = float(threshold)
        if panel_open:
            payload["panel_open"] = True
        data = self._post("/map/markers", payload, timeout)
        if not isinstance(data.get("markers"), list):
            raise RuntimeError("UI service returned an unexpected markers payload")
        return data

    def click_template(self, frame, target, *, roi=None, timeout=None) -> dict | None:
        """POST /ui/click_template: locate one UI template and return its plan."""
        name = str(target or "").strip()
        if not name:
            raise ValueError("template target must not be empty")
        payload = {"image": self.encode_frame(frame), "target": name}
        if roi is not None:
            payload["roi"] = [int(value) for value in roi]
        data = self._post("/ui/click_template", payload, timeout)
        plan = data.get("plan")
        if not isinstance(plan, dict):
            return None
        plan = dict(plan)
        point = plan.get("point")
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise RuntimeError("UI service returned a click_template plan without a point")
        plan["point"] = [int(point[0]), int(point[1])]
        if plan.get("bbox") is not None:
            plan["bbox"] = [int(value) for value in plan["bbox"]]
        if not plan.get("frame_size"):
            plan["frame_size"] = [int(frame.shape[1]), int(frame.shape[0])]
        else:
            plan["frame_size"] = [int(value) for value in plan["frame_size"]]
        if "template" not in plan and data.get("template"):
            plan["template"] = data["template"]
        return plan

    def bag_scan_frame(self, frame, *, page: str = "material", mode: str = "auto",
                       offset_y=None, auto_align: bool = False, include_debug: bool = False,
                       timeout=None) -> dict:
        """POST /bag/scan_frame: recognize icon names + stack counts on a bag frame."""
        payload = {"image": self.encode_frame(frame), "page": str(page), "mode": str(mode)}
        if offset_y is not None:
            payload["offset_y"] = float(offset_y)
        if auto_align:
            payload["auto_align"] = True
        if include_debug:
            payload["include_debug"] = True
        data = self._post("/bag/scan_frame", payload, timeout)
        if not isinstance(data.get("cells"), list) or not isinstance(data.get("grid"), dict):
            raise RuntimeError("UI service returned an unexpected bag scan payload")
        return data

    def bag_meta(self, names, *, timeout=None) -> dict:
        """POST /bag/meta: item metadata (page / sort order / aliases) lookup."""
        if isinstance(names, str):
            names = [names]
        clean = [str(name).strip() for name in (names or []) if str(name).strip()]
        if not clean:
            raise ValueError("names must not be empty")
        data = self._post("/bag/meta", {"names": clean}, timeout)
        if not isinstance(data.get("items"), list):
            raise RuntimeError("UI service returned an unexpected bag meta payload")
        return data

    def map_position(self, frame, *, previous=None, timeout=None) -> dict:
        """POST /map/position: locate the player through the minimap (SIFT)."""
        payload = {"image": self.encode_frame(frame)}
        if isinstance(previous, dict) and previous.get("x") is not None and previous.get("y") is not None:
            payload["previous"] = {"x": float(previous["x"]), "y": float(previous["y"])}
        data = self._post("/map/position", payload, timeout)
        position = data.get("position")
        if position is not None and not isinstance(position, dict):
            raise RuntimeError("UI service returned an unexpected map position payload")
        return data

    def map_points(self, *, query=None, kind=None, region=None, country=None,
                   near=None, radius=None, limit=None, timeout=None) -> dict:
        """POST /map/points: teleport point lookup by name/region or nearest to (x, y)."""
        payload: dict = {}
        if query is not None:
            payload["query"] = str(query)
        if kind is not None:
            payload["kind"] = [str(item) for item in kind] if isinstance(kind, (list, tuple)) else str(kind)
        if region is not None:
            payload["region"] = str(region)
        if country is not None:
            payload["country"] = str(country)
        if near is not None:
            payload["near"] = [float(near[0]), float(near[1])]
        if radius is not None:
            payload["radius"] = float(radius)
        if limit is not None:
            payload["limit"] = int(limit)
        data = self._post("/map/points", payload, timeout)
        if not isinstance(data.get("points"), list):
            raise RuntimeError("UI service returned an unexpected map points payload")
        return data

    def map_plan_route(self, frame, target, *, max_drag=None, hint=None, timeout=None) -> dict:
        """POST /map/plan_route: locate the big map and plan the next click/drag.

        ``hint`` = {"center_image": [ix, iy], "scale": s} is the client's
        dead-reckoning view used by the sidecar when SIFT cannot locate the
        frame (dark/unexplored map regions).
        """
        if not isinstance(target, dict) or target.get("x") is None or target.get("y") is None:
            raise ValueError("map_plan_route requires target with x and y")
        payload = {"image": self.encode_frame(frame),
                   "target": {"x": float(target["x"]), "y": float(target["y"])}}
        if target.get("name"):
            payload["target"]["name"] = str(target["name"])
        if max_drag is not None:
            payload["max_drag"] = float(max_drag)
        if isinstance(hint, dict) and hint.get("center_image") is not None and hint.get("scale") is not None:
            payload["hint"] = {"center_image": [float(hint["center_image"][0]),
                                                float(hint["center_image"][1])],
                               "scale": float(hint["scale"])}
        data = self._post("/map/plan_route", payload, timeout)
        if "located" not in data:
            raise RuntimeError("UI service returned an unexpected plan_route payload")
        return data

    def health(self, timeout: float = 3.0) -> dict:
        response = self._session_or_create().get(self.base_url + "/health", timeout=timeout)
        response.raise_for_status()
        return response.json()


def service_capabilities(health) -> set[str]:
    """Capability names advertised by a sidecar /health payload."""
    if not isinstance(health, dict):
        return set()
    raw = health.get("capabilities") or []
    if not isinstance(raw, (list, tuple, set)):
        return set()
    return {str(item) for item in raw}


def missing_capabilities(health, required=TOOL_CAPABILITIES) -> list[str]:
    """Capabilities required by the client UI skills but missing on the sidecar."""
    have = service_capabilities(health)
    return [name for name in required if name not in have]


def plan_from_locate_response(response: dict, directives) -> tuple[dict | None, dict]:
    """Pick the first resolved plan from a service response and build log info."""
    frame_size = response.get("frame_size") or [0, 0]
    results = response.get("results") or []
    plan = None
    summary = []
    for res in results:
        entry = res.get("plan") if isinstance(res, dict) else None
        if isinstance(entry, dict):
            plan_dict = dict(entry)
            if not plan_dict.get("frame_size"):
                plan_dict["frame_size"] = [int(frame_size[0]), int(frame_size[1])]
            else:
                plan_dict["frame_size"] = [int(v) for v in plan_dict["frame_size"]]
            if plan is not None:
                plan_dict = None
        else:
            plan_dict = None
        if plan_dict is not None:
            plan = plan_dict
        if isinstance(res, dict):
            summary.append({"kind": res.get("kind"), "target": res.get("target"),
                            "reason": res.get("reason"), "tried": res.get("tried")})
    ms = response.get("ms") or {}
    info = {
        "mode": "server",
        "directives": [d.as_dict() if hasattr(d, "as_dict") else d for d in directives],
        "results": summary,
        "ocr_ms": ms.get("ocr"),
        "icon_ms": ms.get("icons"),
        "server_ms": ms.get("total"),
        "client_ms": response.get("client_ms"),
        "ocr_items": response.get("ocr_items"),
        "icons": response.get("icons") or [],
        "reason": "ok" if plan is not None else "no_match",
    }
    if plan is not None:
        info["tried"] = next((item["tried"] for item in summary if item.get("reason") == "ok"),
                             summary[0]["tried"] if summary else [])
    return plan, info
