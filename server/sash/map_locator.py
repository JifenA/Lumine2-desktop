# -*- coding: utf-8 -*-
"""Teyvat map localisation (SIFT) and teleport-point lookup (stage 3 M0/M1).

Three deterministic capabilities live here, all from the locally imported
BetterGI map assets (``tools/import_bettergi_map_assets.py``):

* ``locate_minimap(frame)``  - crop the top-left minimap of a main-UI frame,
  SIFT-match it against the 2048-scale features of the Teyvat map and return
  the player's world position.
* ``locate_big_map(frame)``  - SIFT-match the big-map screenshot (1/4 scale)
  against the 256-scale map features and return the visible map rectangle in
  256-image pixels plus its centre in world coordinates.
* ``find_points(query, ...)`` / ``near_points(x, y, ...)`` - look up teleport
  points (``map_points.json``, derived from BetterGI's ``tp.json``) by name /
  region / country, or nearest to a coordinate.

Coordinate convention (BetterGI ``GiWorldPosition`` / ``TeyvatMap``)::

    image256 = origin256 - (X, Y) / 4          origin256 = (4096, 3072)
    (X, Y)   = (origin256 - image256) * 4      image256 spans 5632 x 4864

with ``X`` = tp.json ``position[2]`` and ``Y`` = tp.json ``position[0]``.

All functions fail soft: missing assets raise ``RuntimeError("map_assets_missing...")``
so the sidecar can report the reason and keep serving stage-1/2 endpoints.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import threading
import time

import cv2
import numpy as np

MAP_DIR_ENV = "LUMINE_UI_MAP_DIR"
DEFAULT_MAP_DIR = Path(__file__).resolve().parent / "ui_assets" / "map"

# reference geometry (1920x1080) from BetterGI MapAssets.MimiMapRect1080P
MINIMAP_RECT_1080P = (62.0, 19.0, 212.0, 212.0)  # x, y, w, h
BIG_MAP_QUERY_SCALE = 0.25
SIFT_RATIO = 0.75
RANSAC_REPROJ = 3.0

MIN_MINIMAP_INLIERS_GLOBAL = 12
MIN_MINIMAP_INLIERS_NEARBY = 8
# Partial SIFT matches are normal while panning across unexplored (dark) map
# regions: only the revealed patch matches, down to ~10 inliers with a
# perfectly aligned rectangle (checked by aspect/orthogonality/scale below).
MIN_BIGMAP_INLIERS = 10
MINIMAP_NEARBY_RADIUS = 900.0  # image256 px around the previous position
MINIMAP_SCALE_RANGE = (0.05, 3.0)  # image256 px per minimap screen px
ORIGIN_256 = (4096.0, 3072.0)
WORLD_PER_PX_256 = 4.0


def world_to_image256(x: float, y: float) -> tuple[float, float]:
    return ORIGIN_256[0] - float(x) / WORLD_PER_PX_256, ORIGIN_256[1] - float(y) / WORLD_PER_PX_256


def image256_to_world(ix: float, iy: float) -> tuple[float, float]:
    return (ORIGIN_256[0] - float(ix)) * WORLD_PER_PX_256, (ORIGIN_256[1] - float(iy)) * WORLD_PER_PX_256

POINT_TYPE_KINDS = {
    "statue": ("Goddess",),
    "waypoint": ("TeleportWaypoint",),
    "domain": ("OneTimeDomain", "BlessDomain", "TrounceDomain", "MasteryDomain", "ForgeryDomain"),
    "meeting": ("NodKraiMeetingPoint",),
    "other": ("Other", "NatlanObsidianTotemPole", "Novokitezhgrad"),
}
KIND_ALIASES = {
    "statue": "statue", "statue_of_the_seven": "statue", "goddess": "statue",
    "七天神像": "statue", "神像": "statue", "神像类": "statue",
    "waypoint": "waypoint", "teleport_waypoint": "waypoint", "传送锚点": "waypoint", "锚点": "waypoint",
    "domain": "domain", "domain2": "domain", "秘境": "domain", "秘境类": "domain",
    "meeting": "meeting", "nodkraimeetingpoint": "meeting",
    "any": "any", "all": "any", "": "any", "none": "any",
}


class MapAssetsMissing(RuntimeError):
    """Raised when the map asset directory has not been imported."""


def map_dir() -> Path:
    raw = os.environ.get(MAP_DIR_ENV)
    return Path(raw) if raw else DEFAULT_MAP_DIR


def _norm(text) -> str:
    raw = str(text or "").strip().casefold()
    return "".join(ch for ch in raw if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [part for part in value.replace("，", ",").split(",") if part.strip()]
    return list(value)


@dataclass
class BigMapView:
    image_size: tuple[float, float]
    center_image: tuple[float, float]
    center_world: tuple[float, float]
    scale: float  # image256 px per screen px
    rect_image: tuple[float, float, float, float]  # x, y, w, h in image256 px
    inliers: int
    good: int
    ms: float
    frame_size: tuple[int, int]

    def world_to_screen(self, x: float, y: float) -> tuple[float, float]:
        ix, iy = world_to_image256(x, y)
        return self.image_to_screen(ix, iy)

    def image_to_screen(self, ix: float, iy: float) -> tuple[float, float]:
        sx = self.frame_size[0] / 2.0 + (ix - self.center_image[0]) / self.scale
        sy = self.frame_size[1] / 2.0 + (iy - self.center_image[1]) / self.scale
        return float(sx), float(sy)

    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        ix = self.center_image[0] + (sx - self.frame_size[0] / 2.0) * self.scale
        iy = self.center_image[1] + (sy - self.frame_size[1] / 2.0) * self.scale
        return image256_to_world(ix, iy)

    def as_dict(self) -> dict:
        return {
            "center_world": [round(self.center_world[0], 2), round(self.center_world[1], 2)],
            "center_image": [round(self.center_image[0], 2), round(self.center_image[1], 2)],
            "scale": round(self.scale, 5),
            "rect_image": [round(v, 2) for v in self.rect_image],
            "inliers": self.inliers,
            "good": self.good,
            "ms": round(self.ms, 1),
            "source": "sift",
        }


class MapAssets:
    """Loaded Teyvat map assets with lazily built matchers."""

    def __init__(self, directory: Path, manifest: dict):
        self.dir = directory
        self.manifest = manifest
        coords = manifest.get("coordinates", {})
        self.image_size = tuple(coords.get("image_size", (5632, 4864)))
        self.origin = tuple(coords.get("origin_256", (4096.0, 3072.0)))
        self.world_per_px = float(coords.get("world_per_px256", 4.0))
        self._lock = threading.Lock()
        self._sift = cv2.SIFT_create()

        big = np.load(directory / manifest["features"]["big_map"]["file"])
        self.big_kp = big["kp_xy"].astype(np.float32)
        self.big_des = big["des"].astype(np.float32)
        self._big_flann = cv2.FlannBasedMatcher(dict(algorithm=1, trees=1), dict(checks=32))
        self._big_flann.add([self.big_des])
        self._big_flann.train()

        mini = np.load(directory / manifest["features"]["minimap"]["file"])
        self.mini_kp = mini["kp_xy"].astype(np.float32)
        self.mini_des = mini["des"].astype(np.float32)
        self._mini_flann = cv2.FlannBasedMatcher(dict(algorithm=1, trees=1), dict(checks=32))
        self._mini_flann.add([self.mini_des])
        self._mini_flann.train()
        self._mini_bf = cv2.BFMatcher(cv2.NORM_L2)

        points_doc = json.loads((directory / manifest["points"]["file"]).read_text(encoding="utf-8"))
        self.points = list(points_doc.get("points") or [])
        self.points_meta = {
            "language": points_doc.get("language"),
            "tp_version": points_doc.get("tp_version"),
            "count": len(self.points),
        }

    # ── geometry helpers ────────────────────────────────────────────────

    def world_to_image(self, x: float, y: float) -> tuple[float, float]:
        return (self.origin[0] - float(x) / self.world_per_px,
                self.origin[1] - float(y) / self.world_per_px)

    def image_to_world(self, ix: float, iy: float) -> tuple[float, float]:
        return ((self.origin[0] - float(ix)) * self.world_per_px,
                (self.origin[1] - float(iy)) * self.world_per_px)

    # ── minimap localisation ─────────────────────────────────────────────

    def _minimap_crop(self, frame):
        height, width = frame.shape[:2]
        k = width / 1920.0
        x, y, w, h = (int(round(v * k)) for v in MINIMAP_RECT_1080P)
        if x < 0 or y < 0 or x + w > width or y + h > height or w < 16 or h < 16:
            return None
        return frame[y:y + h, x:x + w]

    @staticmethod
    def _scale_stats(H, cx: float, cy: float, step: float = 10.0):
        pts = np.float32([[[cx, cy]], [[cx + step, cy]], [[cx, cy + step]]])
        out = cv2.perspectiveTransform(pts, H).reshape(-1, 2)
        ex = (out[1] - out[0]) / step
        ey = (out[2] - out[0]) / step
        sx, sy = float(np.hypot(*ex)), float(np.hypot(*ey))
        cos_angle = float(np.dot(ex, ey) / max(sx * sy, 1e-9))
        return (float(out[0][0]), float(out[0][1])), sx, sy, cos_angle

    def locate_minimap(self, frame, *, previous: dict | None = None) -> dict | None:
        """Locate the player via the main-UI minimap.  Returns a dict or None."""
        if frame is None or getattr(frame, "ndim", 0) != 3:
            return None
        started = time.perf_counter()
        crop = self._minimap_crop(frame)
        if crop is None:
            return None
        grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        with self._lock:
            qk, qd = self._sift.detectAndCompute(grey, None)
            if qd is None or len(qk) < 6:
                return None
            candidate_results = []
            prev_xy = None
            if isinstance(previous, dict):
                try:
                    if previous.get("x") is not None and previous.get("y") is not None:
                        prev_xy = self.world_to_image(float(previous["x"]), float(previous["y"]))
                except (TypeError, ValueError):
                    prev_xy = None
            if prev_xy is not None:
                d2 = (self.mini_kp[:, 0] - prev_xy[0]) ** 2 + (self.mini_kp[:, 1] - prev_xy[1]) ** 2
                local_idx = np.flatnonzero(d2 <= MINIMAP_NEARBY_RADIUS ** 2)
                if len(local_idx) >= 32:
                    local_des = self.mini_des[local_idx]
                    matches = self._mini_bf.knnMatch(qd, local_des, k=2)
                    good = [m[0] for m in matches if len(m) == 2 and m[0].distance < SIFT_RATIO * m[1].distance]
                    if len(good) >= 7:
                        src = np.float32([qk[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                        dst = np.float32([self.mini_kp[local_idx[m.trainIdx]] for m in good]).reshape(-1, 1, 2)
                        candidate_results.append(("nearby", src, dst, MIN_MINIMAP_INLIERS_NEARBY))
            matches = self._mini_flann.knnMatch(qd, self.mini_des, k=2)
            good = [m[0] for m in matches if len(m) == 2 and m[0].distance < SIFT_RATIO * m[1].distance]
            if len(good) >= 7:
                src = np.float32([qk[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                dst = np.float32([self.mini_kp[m.trainIdx] for m in good]).reshape(-1, 1, 2)
                candidate_results.append(("global", src, dst, MIN_MINIMAP_INLIERS_GLOBAL))

        h, w = grey.shape[:2]
        best = None
        for mode, src, dst, min_inliers in candidate_results:
            H, mask = cv2.findHomography(src, dst, cv2.RANSAC, RANSAC_REPROJ)
            if H is None or mask is None:
                continue
            inliers = int(mask.sum())
            if inliers < min_inliers:
                continue
            center, sx, sy, cos_angle = self._scale_stats(H, w / 2.0, h / 2.0)
            if sx <= 0 or sy <= 0:
                continue
            if not (1.0 / 1.12 <= sx / sy <= 1.12) or abs(cos_angle) > 0.15:
                continue
            if not (MINIMAP_SCALE_RANGE[0] <= sx <= MINIMAP_SCALE_RANGE[1]):
                continue
            ix, iy = center
            if not (0 <= ix < self.image_size[0] and 0 <= iy < self.image_size[1]):
                continue
            result = {
                "x": round((self.origin[0] - ix) * self.world_per_px, 2),
                "y": round((self.origin[1] - iy) * self.world_per_px, 2),
                "image": [round(ix, 2), round(iy, 2)],
                "inliers": inliers,
                "good": int(len(src)),
                "mode": mode,
                "scale": round(sx, 4),
                "confidence": round(min(1.0, inliers / 40.0), 3),
                "ms": round((time.perf_counter() - started) * 1000.0, 1),
            }
            if best is None or result["inliers"] > best["inliers"]:
                best = result
            if mode == "nearby" and result["inliers"] >= MIN_MINIMAP_INLIERS_NEARBY:
                break
        return best

    # ── big-map localisation ─────────────────────────────────────────────

    def locate_big_map(self, frame) -> BigMapView | None:
        if frame is None or getattr(frame, "ndim", 0) != 3:
            return None
        started = time.perf_counter()
        height, width = frame.shape[:2]
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        qw = max(32, int(round(width * BIG_MAP_QUERY_SCALE)))
        qh = max(32, int(round(height * BIG_MAP_QUERY_SCALE)))
        small = cv2.resize(grey, (qw, qh), interpolation=cv2.INTER_AREA)
        with self._lock:
            qk, qd = self._sift.detectAndCompute(small, None)
            if qd is None or len(qk) < 12:
                return None
            matches = self._big_flann.knnMatch(qd, self.big_des, k=2)
        good = [m[0] for m in matches if len(m) == 2 and m[0].distance < SIFT_RATIO * m[1].distance]
        if len(good) < 12:
            return None
        src = np.float32([qk[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
        dst = np.float32([self.big_kp[m.trainIdx] for m in good]).reshape(-1, 1, 2)
        H, mask = cv2.findHomography(src, dst, cv2.RANSAC, RANSAC_REPROJ)
        if H is None or mask is None:
            return None
        inliers = int(mask.sum())
        if inliers < MIN_BIGMAP_INLIERS:
            return None
        corners = np.float32([[0, 0], [qw - 1, 0], [qw - 1, qh - 1], [0, qh - 1]]).reshape(-1, 1, 2)
        mapped = cv2.perspectiveTransform(corners, H).reshape(4, 2)
        top = mapped[1] - mapped[0]
        left = mapped[3] - mapped[0]
        bottom = mapped[2] - mapped[3]
        right = mapped[2] - mapped[1]
        width_img = (float(np.hypot(*top)) + float(np.hypot(*bottom))) / 2.0
        height_img = (float(np.hypot(*left)) + float(np.hypot(*right))) / 2.0
        if width_img <= 1 or height_img <= 1:
            return None
        # the visible map is an axis-aligned rectangle: reject rotated/keystoned fits
        angle_cos = abs(float(np.dot(top, left))) / max(float(np.hypot(*top)) * float(np.hypot(*left)), 1e-9)
        aspect = width_img / height_img
        expected_aspect = qw / qh
        if angle_cos > 0.06 or not (0.9 <= aspect / expected_aspect <= 1.1):
            return None
        scale = width_img / float(width)  # image256 px per screen px
        if not (0.03 <= scale <= 3.0):
            return None
        center_q = np.float32([[[qw / 2.0, qh / 2.0]]])
        cx, cy = cv2.perspectiveTransform(center_q, H).reshape(2)
        if not (0 <= cx < self.image_size[0] and 0 <= cy < self.image_size[1]):
            return None
        x0, y0 = float(mapped[:, 0].min()), float(mapped[:, 1].min())
        rect = (x0, y0, width_img, height_img)
        wx, wy = self.image_to_world(float(cx), float(cy))
        return BigMapView(
            image_size=self.image_size,
            center_image=(float(cx), float(cy)),
            center_world=(wx, wy),
            scale=float(scale),
            rect_image=rect,
            inliers=inliers,
            good=int(len(good)),
            ms=(time.perf_counter() - started) * 1000.0,
            frame_size=(width, height),
        )

    # ── teleport point lookup ────────────────────────────────────────────

    def resolve_kind(self, kind) -> str | None:
        """Normalise a kind/class token to a POINT_TYPE_KINDS bucket, or None (any)."""
        if kind is None:
            return None
        if isinstance(kind, (list, tuple, set)):
            for item in kind:
                resolved = self.resolve_kind(item)
                if resolved:
                    return resolved
            return None
        token = str(kind).strip().lower()
        if token in KIND_ALIASES:
            bucket = KIND_ALIASES[token]
            return None if bucket in ("any", "") else bucket
        raw = str(kind).strip()
        for bucket, types in POINT_TYPE_KINDS.items():
            if raw in types:
                return bucket
        return None

    def _allowed_types(self, kind) -> set[str] | None:
        bucket = self.resolve_kind(kind)
        if bucket is None:
            return None
        return set(POINT_TYPE_KINDS.get(bucket, ()))

    def find_points(self, query=None, *, kind=None, region=None, country=None, limit: int = 8) -> list[dict]:
        q = _norm(query)
        allowed = self._allowed_types(kind)
        rn = _norm(region)
        cn = _norm(country)
        scored: list[tuple[float, dict]] = []
        for point in self.points:
            if allowed is not None and point.get("type") not in allowed:
                continue
            if cn and _norm(point.get("country")) != cn:
                if not any(cn in _norm(area) or _norm(area) in cn for area in point.get("areas", [])):
                    continue
            fields = [point.get("name", "")] + list(point.get("areas") or []) + [point.get("country", "")]
            if q:
                score, field = self._score_point(point, q)
                if score < 0.72:
                    continue
                if rn and not any(rn in _norm(v) or _norm(v) in rn for v in fields if v):
                    continue
            else:
                score, field = 0.5, "any"
            region_bonus = 0.0
            if rn and any(rn == _norm(v) for v in fields if v):
                region_bonus = 0.04
            scored.append((min(1.0, score + region_bonus), {
                **point,
                "score": round(min(1.0, score + region_bonus), 3),
                "matched_field": field,
            }))
        type_rank = {"Goddess": 0, "TeleportWaypoint": 1, "NodKraiMeetingPoint": 2}
        scored.sort(key=lambda item: (-item[0], type_rank.get(item[1].get("type"), 3),
                                      len(item[1].get("name", "")), item[1].get("id") or 0))
        return [item[1] for item in scored[:max(1, int(limit or 8))]]

    @staticmethod
    def _score_point(point: dict, q: str) -> tuple[float, str]:
        name = _norm(point.get("name"))
        country = _norm(point.get("country"))
        areas = [_norm(area) for area in point.get("areas", [])]
        if q == name:
            return 1.0, "name"
        if q in areas:
            return 0.98, "area"
        if q == country:
            return 0.9, "country"
        best, field = 0.0, ""
        candidates = [(name, 0.92, "name"), (country, 0.86, "country")]
        candidates += [(area, 0.95, "area") for area in areas]
        for value, base, label in candidates:
            if not value:
                continue
            if len(q) >= 2 and len(value) >= 2 and (q in value or value in q):
                if base > best:
                    best, field = base, label
        if best > 0:
            return best, field
        for value, label in [(name, "name"), (country, "country")] + [(a, "area") for a in areas]:
            if not value:
                continue
            ratio = SequenceMatcher(None, q, value).ratio()
            if ratio >= 0.72:
                score = round(ratio * 0.9, 4)
                if score > best:
                    best, field = score, label
        return best, field

    def near_points(self, x: float, y: float, *, radius: float = 300.0, kind=None, limit: int = 5) -> list[dict]:
        allowed = self._allowed_types(kind)
        radius = max(1.0, float(radius))
        found: list[tuple[float, dict]] = []
        for point in self.points:
            if allowed is not None and point.get("type") not in allowed:
                continue
            dx = float(point.get("x", 0)) - float(x)
            dy = float(point.get("y", 0)) - float(y)
            ex = float(point.get("tran_x", point.get("x", 0))) - float(x)
            ey = float(point.get("tran_y", point.get("y", 0))) - float(y)
            distance = min((dx * dx + dy * dy) ** 0.5, (ex * ex + ey * ey) ** 0.5)
            if distance <= radius:
                found.append((distance, {**point, "distance": round(distance, 1)}))
        found.sort(key=lambda item: item[0])
        return [item[1] for item in found[:max(1, int(limit or 5))]]


# ── module-level cache (per directory + manifest mtime) ────────────────────

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, MapAssets]] = {}


def load_map(*, force: bool = False) -> MapAssets:
    directory = map_dir()
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise MapAssetsMissing(
            "map_assets_missing: run tools/import_bettergi_map_assets.py --src <bettergi release> --verify")
    mtime = manifest_path.stat().st_mtime
    key = str(directory.resolve()) if directory.exists() else str(directory)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and not force and cached[0] == mtime:
            return cached[1]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assets = MapAssets(directory, manifest)
    except Exception as exc:  # noqa: BLE001
        raise MapAssetsMissing(f"map_assets_invalid: {type(exc).__name__}: {exc}") from exc
    with _CACHE_LOCK:
        _CACHE[key] = (mtime, assets)
    return assets


def map_summary() -> dict:
    """Best-effort status block for the sidecar /health output."""
    directory = map_dir()
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        return {
            "available": False,
            "loaded": False,
            "dir": str(directory),
            "errors": ["map_assets_missing: run tools/import_bettergi_map_assets.py --src <bettergi release> --verify"],
        }
    try:
        assets = load_map()
    except MapAssetsMissing as exc:
        return {"available": True, "loaded": False, "dir": str(directory), "errors": [str(exc)]}
    return {
        "available": True,
        "loaded": True,
        "dir": str(assets.dir),
        "image_size": list(assets.image_size),
        "features": {
            "big_map": int(len(assets.big_kp)),
            "minimap": int(len(assets.mini_kp)),
        },
        "points": assets.points_meta,
        "errors": [],
    }


def decode_frame(image_b64: str):
    from sash.ui_perception import decode_image

    return decode_image(base64.b64decode(image_b64))
