# -*- coding: utf-8 -*-
"""Local UI template asset pack (imported from BetterGI by tools/import_bettergi_assets.py).

The pack is a JSON manifest plus small PNG templates.  Everything here is pure
OpenCV: template loading/scaling, ROI handling, alpha-masked template matching
and a colour-similarity check for map markers.

No BetterGI code is vendored: only the template PNGs are copied locally by the
import script (see its module docstring for licensing notes).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import threading
import time

DEFAULT_ASSET_DIR = Path(__file__).resolve().parent / "ui_assets"
REFERENCE_WIDTH = 1920.0
REFERENCE_HEIGHT = 1080.0

_PACK_CACHE: dict[str, tuple[float, "AssetPack"]] = {}
_IMAGE_CACHE: dict[tuple[str, float], "object"] = {}
_IMAGE_LOCK = threading.Lock()


@dataclass(frozen=True)
class TemplateSpec:
    key: str
    role: str
    path: Path
    threshold: float = 0.8
    aliases: tuple[str, ...] = ()
    roi: tuple[int, int, int, int] | None = None  # (x0, y0, x1, y1) in 1920x1080
    scales: tuple[float, float, float] | None = None  # (start, end, step), absolute factors
    color_min_cos: float | None = None
    metric: str = "ccoeff"  # "ccoeff" for UI widgets; "ccorr" for map markers (validated)
    meta: dict = field(default_factory=dict)


@dataclass(frozen=True)
class AssetPack:
    directory: Path
    reference_size: tuple[int, int]
    templates: dict[str, TemplateSpec]
    states: dict[str, dict]
    map_config: dict
    manifest_mtime: float
    version: int = 0
    bettergi_version: str = ""
    locale_overrides: dict = field(default_factory=dict)

    @property
    def assets_version(self) -> str:
        """Human-readable asset pack version, e.g. ``v1+bgi.0.68.1-alpha.1``."""
        return format_assets_version(self.version, self.bettergi_version)

    def by_role(self, *roles: str) -> list[TemplateSpec]:
        return [t for t in self.templates.values() if t.role in roles]

    def find_template(self, target: str) -> TemplateSpec | None:
        key = normalize_target(target)
        if not key:
            return None
        exact = self.templates.get(target) or self.templates.get(key)
        if exact is not None:
            return exact
        best: tuple[float, TemplateSpec] | None = None
        for spec in self.templates.values():
            score = 0.0
            for alias in (spec.key, *spec.aliases):
                a = normalize_target(alias)
                if not a:
                    continue
                if a == key:
                    return spec
                if len(a) >= 2 and (a in key or key in a):
                    score = max(score, 0.8 + 0.15 * min(len(a), len(key)) / max(len(a), len(key)))
            if score > 0 and (best is None or score > best[0]):
                best = (score, spec)
        return best[1] if best is not None and best[0] >= 0.6 else None


@dataclass(frozen=True)
class Hit:
    key: str
    score: float
    bbox: tuple[int, int, int, int]  # frame pixels (x0, y0, x1, y1)
    scale: float
    role: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def point(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bbox
        return ((x0 + x1) // 2, (y0 + y1) // 2)

    def as_dict(self) -> dict:
        x0, y0, x1, y1 = self.bbox
        out = {
            "key": self.key,
            "role": self.role,
            "score": round(float(self.score), 4),
            "bbox": [int(x0), int(y0), int(x1), int(y1)],
            "point": [int(self.point[0]), int(self.point[1])],
            "scale": round(float(self.scale), 3),
        }
        if self.meta:
            out.update({k: v for k, v in self.meta.items() if k not in out})
        return out


def normalize_target(text: str) -> str:
    text = (text or "").strip().lower()
    return re.sub(r"[\s，,。.、；;：:！!？?·•\-—_/\\|()（）\[\]【】<>《》「」『』“”\"']+", "", text)


def format_assets_version(version, bettergi_version="") -> str:
    """Stable version string reported in /health for cache/compat checks."""
    try:
        major = int(version)
    except (TypeError, ValueError):
        major = 0
    suffix = str(bettergi_version or "").strip()
    return f"v{major}+bgi.{suffix}" if suffix else f"v{major}"


def assets_dir(dir_or_none=None) -> Path:
    if dir_or_none is not None:
        return Path(dir_or_none)
    env = os.environ.get("LUMINE_UI_ASSETS_DIR")
    if env:
        return Path(env)
    return DEFAULT_ASSET_DIR


def load_assets(dir_or_none=None, *, force: bool = False) -> AssetPack | None:
    """Load the asset manifest (cached per directory + manifest mtime)."""
    directory = assets_dir(dir_or_none)
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        return None
    mtime = manifest_path.stat().st_mtime
    key = str(directory.resolve())
    cached = _PACK_CACHE.get(key)
    if cached is not None and cached[0] == mtime and not force:
        return cached[1]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    templates: dict[str, TemplateSpec] = {}
    for name, meta in (manifest.get("templates") or {}).items():
        if not isinstance(meta, dict):
            continue
        file_rel = str(meta.get("file", f"templates/{name}.png"))
        roi = meta.get("roi")
        scales = meta.get("scales")
        templates[str(name)] = TemplateSpec(
            key=str(name),
            role=str(meta.get("role", "icon")),
            path=directory / file_rel,
            threshold=float(meta.get("threshold", 0.8)),
            aliases=tuple(str(a) for a in (meta.get("aliases") or [])),
            roi=tuple(int(v) for v in roi[:4]) if isinstance(roi, (list, tuple)) and len(roi) == 4 else None,
            scales=tuple(float(v) for v in scales[:3]) if isinstance(scales, (list, tuple)) and len(scales) == 3 else None,
            color_min_cos=float(meta["color_min_cos"]) if meta.get("color_min_cos") is not None else None,
            metric=str(meta.get("metric", "ccoeff")),
            meta=dict(meta.get("meta") or {}),
        )
    ref = manifest.get("reference_size") or [1920, 1080]
    pack = AssetPack(
        directory=directory,
        reference_size=(int(ref[0]), int(ref[1])),
        templates=templates,
        states=dict(manifest.get("states") or {}),
        map_config=dict(manifest.get("map") or {}),
        manifest_mtime=mtime,
        version=int(manifest.get("version") or 0),
        bettergi_version=str(manifest.get("bettergi_version") or ""),
        locale_overrides=dict(manifest.get("locale_overrides") or {}),
    )
    _PACK_CACHE[key] = (mtime, pack)
    return pack


def template_image(spec: TemplateSpec):
    """Load a template image as BGRA (cached per path+mtime)."""
    import cv2

    try:
        mtime = spec.path.stat().st_mtime
    except OSError:
        return None
    key = (str(spec.path), mtime)
    image = _IMAGE_CACHE.get(key)
    if image is None:
        with _IMAGE_LOCK:
            image = _IMAGE_CACHE.get(key)
            if image is None:
                raw = cv2.imread(str(spec.path), cv2.IMREAD_UNCHANGED)
                if raw is None or raw.size == 0:
                    return None
                if raw.ndim == 2:
                    raw = cv2.cvtColor(raw, cv2.COLOR_GRAY2BGRA)
                elif raw.shape[2] == 3:
                    raw = cv2.cvtColor(raw, cv2.COLOR_BGR2BGRA)
                image = raw
                _IMAGE_CACHE[key] = image
    return image


def frame_scale(frame, reference_size=(1920, 1080)) -> float:
    w = int(frame.shape[1]) if getattr(frame, "ndim", 0) >= 2 else 1920
    return w / float(reference_size[0])


def scale_box(roi, scale: float, frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = roi
    sx0 = max(0, min(frame_w, int(round(x0 * scale))))
    sy0 = max(0, min(frame_h, int(round(y0 * scale))))
    sx1 = max(0, min(frame_w, int(round(x1 * scale))))
    sy1 = max(0, min(frame_h, int(round(y1 * scale))))
    return sx0, sy0, sx1, sy1


def _color_cosine(tmpl_bgr, alpha, crop_bgr) -> float:
    import numpy as np

    if alpha is not None:
        mask = alpha > 128
        if int(mask.sum()) < 16:
            mask = None
    else:
        mask = None
    if mask is not None:
        a = tmpl_bgr[mask].astype(np.float32)
        b = crop_bgr[mask].astype(np.float32)
    else:
        a = tmpl_bgr.reshape(-1, 3).astype(np.float32)
        b = crop_bgr.reshape(-1, 3).astype(np.float32)
    if a.size == 0 or a.shape != b.shape:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-6:
        return 0.0
    return float((a * b).sum() / denom)


def _prepare_template(spec: TemplateSpec):
    import cv2

    rgba = template_image(spec)
    if rgba is None:
        return None
    bgr = rgba[:, :, :3]
    alpha = rgba[:, :, 3]
    has_alpha = bool((alpha < 250).any())
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return bgr, gray, alpha if has_alpha else None, has_alpha


def candidate_hits(frame, spec: TemplateSpec, *, threshold: float | None = None,
                   scales=None, roi=None, reference_size=(1920, 1080),
                   max_candidates: int = 12) -> list[Hit]:
    """Return up to ``max_candidates`` matches sorted by score (best first)."""
    import cv2
    import numpy as np

    if frame is None or getattr(frame, "size", 0) == 0 or frame.ndim < 2:
        return []
    prepared = _prepare_template(spec)
    if prepared is None:
        return []
    bgr, gray, alpha, has_alpha = prepared
    frame_h, frame_w = frame.shape[:2]
    base = frame_w / float(reference_size[0])
    roi_use = roi if roi is not None else spec.roi
    if roi_use is not None:
        x0, y0, x1, y1 = scale_box(roi_use, base, frame_w, frame_h)
        if x1 - x0 < 4 or y1 - y0 < 4:
            return []
    else:
        x0, y0, x1, y1 = 0, 0, frame_w, frame_h
    crop = frame[y0:y1, x0:x1]
    crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    crop_gray_f32 = crop_gray.astype(np.float32)
    thr = spec.threshold if threshold is None else float(threshold)

    if scales is None:
        if spec.scales is not None:
            start, end, step = spec.scales
            n = max(1, int(round((end - start) / step)) + 1)
            scale_list = [base * (start + step * i) for i in range(n)]
        else:
            scale_list = [base]
    else:
        scale_list = [float(s) for s in scales]

    th0, tw0 = gray.shape[:2]
    raw: list[tuple[float, int, int, int, int, float]] = []
    for scale in scale_list:
        tw = max(4, int(round(tw0 * scale)))
        th = max(4, int(round(th0 * scale)))
        if tw > crop_gray.shape[1] or th > crop_gray.shape[0]:
            continue
        interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
        if (tw, th) == (tw0, th0):
            tpl_gray = gray
            tpl_alpha = alpha
        else:
            tpl_gray = cv2.resize(gray, (tw, th), interpolation=interp)
            tpl_alpha = cv2.resize(alpha, (tw, th), interpolation=interp) if has_alpha else None
        try:
            if tpl_alpha is not None:
                mask_f32 = tpl_alpha.astype(np.float32) / 255.0
                res = cv2.matchTemplate(crop_gray_f32, tpl_gray.astype(np.float32),
                                        cv2.TM_CCORR_NORMED, mask=mask_f32)
            elif spec.metric == "ccorr":
                res = cv2.matchTemplate(crop_gray_f32, tpl_gray.astype(np.float32),
                                        cv2.TM_CCORR_NORMED)
            else:
                res = cv2.matchTemplate(crop_gray, tpl_gray, cv2.TM_CCOEFF_NORMED)
        except cv2.error:
            continue
        res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
        rh, rw = res.shape
        suppress_h, suppress_w = max(1, th // 2), max(1, tw // 2)
        # Local peaks per scale (flat regions produce thousands of candidates if
        # we simply threshold the whole response map).
        for _ in range(40):
            idx = int(np.argmax(res))
            ry, rx = divmod(idx, rw)
            score = float(res[ry, rx])
            if score < thr:
                break
            res[max(0, ry - suppress_h):ry + suppress_h + 1,
                max(0, rx - suppress_w):rx + suppress_w + 1] = 0.0
            raw.append((score, x0 + int(rx), y0 + int(ry), tw, th, scale))

    raw.sort(key=lambda r: r[0], reverse=True)
    hits: list[Hit] = []
    kept_centers: list[tuple[float, float]] = []
    nms_radius = 12.0
    for score, bx0, by0, tw, th, scale in raw:
        if len(hits) >= max_candidates:
            break
        cx, cy = bx0 + tw / 2.0, by0 + th / 2.0
        if any((cx - kx) ** 2 + (cy - ky) ** 2 < nms_radius ** 2 for kx, ky in kept_centers):
            continue
        if spec.color_min_cos is not None:
            rgba = template_image(spec)
            if rgba is not None:
                tpl_bgr = cv2.resize(rgba[:, :, :3], (tw, th), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC) \
                    if (tw, th) != (rgba.shape[1], rgba.shape[0]) else rgba[:, :, :3]
                alpha_raw = rgba[:, :, 3] if rgba.shape[2] == 4 else None
                if alpha_raw is not None and bool((alpha_raw < 250).any()):
                    tpl_alpha = cv2.resize(alpha_raw, (tw, th), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC) \
                        if (tw, th) != (rgba.shape[1], rgba.shape[0]) else alpha_raw
                else:
                    tpl_alpha = None
                try:
                    cos = _color_cosine(tpl_bgr, tpl_alpha, frame[by0:by0 + th, bx0:bx0 + tw, :3])
                except Exception:
                    cos = 0.0
                if cos < spec.color_min_cos:
                    continue
        kept_centers.append((cx, cy))
        hits.append(Hit(spec.key, score, (bx0, by0, bx0 + tw, by0 + th), scale, spec.role, spec.meta))
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits


def match_template(frame, spec: TemplateSpec, *, threshold: float | None = None,
                   scales=None, roi=None, reference_size=(1920, 1080)) -> Hit | None:
    hits = candidate_hits(frame, spec, threshold=threshold, scales=scales, roi=roi,
                          reference_size=reference_size, max_candidates=1)
    return hits[0] if hits else None


def match_role(frame, pack: AssetPack, roles: tuple[str, ...], *,
               keys=None) -> list[Hit]:
    hits: list[Hit] = []
    for spec in pack.templates.values():
        if keys is not None and spec.key not in keys:
            continue
        if spec.role not in roles:
            continue
        hit = match_template(frame, spec, reference_size=pack.reference_size)
        if hit is not None:
            hits.append(hit)
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits


def resolve_template(frame, pack: AssetPack, target: str) -> tuple[Hit | None, TemplateSpec | None]:
    spec = pack.find_template(target)
    if spec is None:
        return None, None
    hit = match_template(frame, spec, reference_size=pack.reference_size)
    return hit, spec


def image_sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
