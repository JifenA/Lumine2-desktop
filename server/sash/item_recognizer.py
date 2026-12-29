# -*- coding: utf-8 -*-
"""Item icon recognition for the stage-2 bag skills (M1).

Two recognizers mirroring BetterGI's ``ItemIconRecognizer`` family:

* ``ItemV2`` (default): 125x125 icon -> ONNX ``embedding`` -> cosine
  similarity against the L2-normalised prototype rows in ``item.csv``;
  a hit requires ``score >= thresholds.item_cosine`` (default 0.75).
* ``GridIcon`` (fallback): 125x125 icon -> 64-d feature -> nearest prototype
  in ``items.csv`` by Euclidean distance; a hit requires ``distance < 10``.

The ONNX sessions come from :mod:`sash.ui_models` so the service only keeps
one session per model file.  Model files are git-ignored local imports made
by ``tools/import_bettergi_models.py``.
"""
from __future__ import annotations

import base64
import csv
import os
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Iterable

import cv2
import numpy as np

from sash import ui_models as um

INPUT_SIZE = 125
CARD_ASPECT_HEIGHT = 153
DEFAULT_ITEM_THRESHOLD = 0.75
DEFAULT_GRID_DISTANCE = 10.0
RECOGNIZER_ENV = "LUMINE_UI_RECOGNIZER"


@dataclass(frozen=True)
class IconPrediction:
    """Top-k icon recognition result for one icon / cell."""

    name: str | None
    score: float
    quality_level: int = -1
    is_relic: bool = False
    candidates: tuple = ()
    recognizer: str = "item_onnx"
    distance: float | None = None
    star: int | None = None

    @property
    def confident(self) -> bool:
        return bool(self.name)

    def as_dict(self) -> dict:
        out = {
            "name": self.name,
            "score": round(float(self.score), 4),
            "quality_level": int(self.quality_level),
            "is_relic": bool(self.is_relic),
            "recognizer": self.recognizer,
            "candidates": [{"name": n, "score": round(float(s), 4)} for n, s in self.candidates],
        }
        if self.distance is not None:
            out["distance"] = round(float(self.distance), 4)
        if self.star is not None:
            out["star"] = int(self.star)
        return out


@dataclass(frozen=True)
class ItemPrototypeSet:
    names: tuple[str, ...]
    matrix: np.ndarray  # (N, D) float32, rows L2-normalised
    quality_levels: tuple[int, ...]
    is_relic: tuple[bool, ...]


def _ensure_bgr(image) -> np.ndarray:
    if image is None:
        raise ValueError("empty image")
    arr = np.asarray(image)
    if arr.size == 0:
        raise ValueError("empty image")
    if arr.ndim == 2:
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    if arr.shape[2] == 4:
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
    return arr[..., :3]


def cell_to_icon(cell_bgr: np.ndarray, size: int = INPUT_SIZE) -> np.ndarray:
    """BetterGI ``GetGridIcon``: resize a full bag cell to 125x153, keep the top 125x125.

    Square inputs (an already cropped icon) are resized directly to ``size``.
    """
    img = _ensure_bgr(cell_bgr)
    h, w = img.shape[:2]
    if h == w:
        return cv2.resize(img, (size, size), interpolation=cv2.INTER_LINEAR)
    target_h = int(round(size * CARD_ASPECT_HEIGHT / 125.0))
    resized = cv2.resize(img, (size, target_h), interpolation=cv2.INTER_LINEAR)
    return resized[:size, :size]


def _decode_embedding(text: str) -> np.ndarray:
    raw = base64.b64decode((text or "").strip())
    if not raw or len(raw) % 4 != 0:
        raise ValueError(f"invalid embedding length {len(raw)}")
    return np.frombuffer(raw, dtype="<f4").astype(np.float32)


def load_item_prototypes(path) -> ItemPrototypeSet:
    """Load ``item.csv`` rows: item_name / embedding (+ relic quality fields)."""
    names: list[str] = []
    vectors: list[np.ndarray] = []
    qualities: list[int] = []
    relics: list[bool] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        columns = {str(c).strip().lower(): c for c in (reader.fieldnames or [])}
        missing = [key for key in ("item_name", "embedding") if key not in columns]
        if missing:
            raise ValueError(f"item.csv missing column(s): {', '.join(missing)}")
        name_col = columns["item_name"]
        emb_col = columns["embedding"]
        class_col = columns.get("item_class_id")
        quality_col = columns.get("quality_level")
        for row in reader:
            name = str(row.get(name_col) or "").strip()
            if not name:
                continue
            try:
                vec = _decode_embedding(str(row.get(emb_col) or ""))
            except Exception:
                continue
            norm = float(np.linalg.norm(vec))
            if vec.size == 0 or norm <= 1e-12:
                continue
            class_id = str(row.get(class_col) or "").strip().lower() if class_col else ""
            is_relic = class_id.startswith("relic:")
            quality = -1
            if is_relic and quality_col:
                try:
                    quality = int(str(row.get(quality_col) or "").strip())
                except ValueError:
                    quality = -1
            names.append(name)
            vectors.append(vec / norm)
            qualities.append(quality)
            relics.append(is_relic)
    if not vectors:
        raise ValueError("item.csv has no usable prototype rows")
    dims = {int(v.shape[0]) for v in vectors}
    if len(dims) != 1:
        raise ValueError(f"item.csv has inconsistent embedding dims: {sorted(dims)}")
    matrix = np.stack(vectors).astype(np.float32)
    return ItemPrototypeSet(tuple(names), matrix, tuple(qualities), tuple(relics))


def load_grid_prototypes(path) -> tuple[tuple[str, ...], np.ndarray]:
    """Load ``items.csv`` (name, base64 float32 vector; header optional)."""
    rows: list[list[str]] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.reader(fh):
            if row and any(str(cell).strip() for cell in row):
                rows.append(row)
    if not rows:
        raise ValueError("items.csv is empty")
    try:
        _decode_embedding(rows[0][1] if len(rows[0]) > 1 else "")
        data_rows = rows
    except Exception:
        data_rows = rows[1:]
    names: list[str] = []
    vectors: list[np.ndarray] = []
    for row in data_rows:
        if len(row) < 2:
            continue
        name = str(row[0]).strip()
        if not name:
            continue
        try:
            vec = _decode_embedding(str(row[1]))
        except Exception:
            continue
        names.append(name)
        vectors.append(vec)
    if not vectors:
        raise ValueError("items.csv has no usable prototype rows")
    dims = {int(v.shape[0]) for v in vectors}
    if len(dims) != 1:
        raise ValueError(f"items.csv has inconsistent embedding dims: {sorted(dims)}")
    return tuple(names), np.stack(vectors).astype(np.float32)


def _preprocess_item_icon(icon_bgr: np.ndarray) -> np.ndarray:
    icon = _ensure_bgr(icon_bgr)
    if icon.shape[0] != INPUT_SIZE or icon.shape[1] != INPUT_SIZE:
        icon = cv2.resize(icon, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(icon, cv2.COLOR_BGR2RGB).astype(np.float32)
    return ((rgb / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]


def _preprocess_grid_icon(icon_bgr: np.ndarray) -> np.ndarray:
    icon = _ensure_bgr(icon_bgr)
    if icon.shape[0] != INPUT_SIZE or icon.shape[1] != INPUT_SIZE:
        icon = cv2.resize(icon, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(icon, cv2.COLOR_BGR2RGB).astype(np.float32)
    return (rgb / 255.0).transpose(2, 0, 1)[None, ...]


class ItemIconRecognizer:
    """Item icon recognizer backed by the imported BetterGI release models."""

    INPUT_SIZE = INPUT_SIZE

    def __init__(self, models_dir=None, *, mode: str | None = None, top_k: int = 3,
                 threshold: float | None = None, grid_distance: float | None = None):
        self.models_dir = um.models_dir(models_dir)
        state = um.load_models(self.models_dir)
        if state is None or not state.available:
            raise RuntimeError(
                "models_unavailable: run tools/import_bettergi_models.py --src <bettergi release>")
        self.state = state
        manifest = state.manifest or {}
        thresholds = manifest.get("thresholds") if isinstance(manifest.get("thresholds"), dict) else {}
        requested = (mode or os.environ.get(RECOGNIZER_ENV) or state.recognizer_default or "item")
        requested = str(requested).strip().lower()
        if requested not in ("item", "grid"):
            raise ValueError(f"unknown recognizer mode: {requested!r} (expect item|grid)")
        self.mode = requested
        self.top_k = max(1, int(top_k))
        self.threshold = float(threshold if threshold is not None
                              else thresholds.get("item_cosine", DEFAULT_ITEM_THRESHOLD))
        self.grid_distance = float(grid_distance if grid_distance is not None
                                   else thresholds.get("grid_distance", DEFAULT_GRID_DISTANCE))
        self.prefix_list: tuple[str, ...] = ()
        self._protos: ItemPrototypeSet | None = None
        self._grid_names: tuple[str, ...] = ()
        self._grid_matrix: np.ndarray | None = None
        if self.mode == "item":
            session = state.session("item.onnx")
            if session is None:
                raise RuntimeError("model_not_loaded: item.onnx")
            self._session = session
            self._protos = load_item_prototypes(self.models_dir / "item.csv")
        else:
            session = state.session("gridIcon.onnx")
            if session is None:
                raise RuntimeError("model_not_loaded: gridIcon.onnx")
            self._session = session
            self._grid_names, self._grid_matrix = load_grid_prototypes(self.models_dir / "items.csv")
            meta = {}
            try:
                meta = session.get_modelmeta().custom_metadata_map or {}
            except Exception:
                meta = {}
            import json as _json
            try:
                prefixes = _json.loads(meta.get("prefix_list") or "[]")
                if isinstance(prefixes, list):
                    self.prefix_list = tuple(str(p) for p in prefixes)
            except Exception:
                self.prefix_list = ()

    def describe(self) -> dict:
        info = {"mode": self.mode, "recognizer": self._recognizer_name(), "top_k": self.top_k}
        if self.mode == "item" and self._protos is not None:
            info.update(prototypes=len(self._protos.names), dim=int(self._protos.matrix.shape[1]),
                        threshold=self.threshold)
        elif self.mode == "grid" and self._grid_matrix is not None:
            info.update(prototypes=len(self._grid_names), dim=int(self._grid_matrix.shape[1]),
                        distance=self.grid_distance, prefix_list=list(self.prefix_list))
        return info

    def _recognizer_name(self) -> str:
        return "item_onnx" if self.mode == "item" else "grid_onnx"

    def recognize(self, icon_bgr: np.ndarray) -> IconPrediction | None:
        """Recognize one icon (125x125, or a full cell which is cropped first)."""
        if icon_bgr is None:
            return None
        img = _ensure_bgr(icon_bgr)
        if img.shape[0] != img.shape[1]:
            img = cell_to_icon(img)
        if self.mode == "item":
            return self._recognize_item(img)
        return self._recognize_grid(img)

    def _recognize_item(self, icon: np.ndarray) -> IconPrediction | None:
        if self._protos is None or self._protos.matrix.shape[0] == 0:
            return None
        tensor = _preprocess_item_icon(icon)
        outputs = self._session.run(["embedding"], {"input_image": tensor})
        feature = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(feature))
        if feature.size == 0 or norm <= 1e-12:
            return None
        feature = feature / norm
        scores = self._protos.matrix @ feature
        order = np.argsort(-scores)
        candidates: list[tuple[str, float]] = []
        seen: set[str] = set()
        for index in order:
            name = self._protos.names[int(index)]
            if name in seen:
                continue
            seen.add(name)
            candidates.append((name, round(float(scores[int(index)]), 4)))
            if len(candidates) >= self.top_k:
                break
        best_index = int(order[0])
        best_score = float(scores[best_index])
        accepted = candidates[0][0] if candidates and candidates[0][1] >= self.threshold else None
        return IconPrediction(
            name=accepted,
            score=best_score,
            quality_level=self._protos.quality_levels[best_index] if accepted else -1,
            is_relic=self._protos.is_relic[best_index] if accepted else False,
            candidates=tuple(candidates),
            recognizer="item_onnx",
        )

    def _recognize_grid(self, icon: np.ndarray) -> IconPrediction | None:
        if self._grid_matrix is None or self._grid_matrix.shape[0] == 0:
            return None
        tensor = _preprocess_grid_icon(icon)
        outputs = self._session.run(None, {"input_image": tensor})
        out_names = [item.name for item in self._session.get_outputs()]
        by_name = {name: value for name, value in zip(out_names, outputs)}
        feature = np.asarray(by_name.get("class_prototypes", outputs[0]), dtype=np.float32).reshape(-1)
        diffs = self._grid_matrix - feature[None, :]
        dist2 = np.einsum("ij,ij->i", diffs, diffs)
        order = np.argsort(dist2)
        candidates: list[tuple[str, float]] = []
        for index in order[: self.top_k]:
            distance = float(np.sqrt(max(float(dist2[int(index)]), 0.0)))
            candidates.append((self._grid_names[int(index)], round(-distance, 4)))
        best_index = int(order[0])
        best_distance = float(np.sqrt(max(float(dist2[best_index]), 0.0)))
        accepted = self._grid_names[best_index] if best_distance < self.grid_distance else None
        star = None
        if "star_logits" in by_name:
            logits = np.asarray(by_name["star_logits"], dtype=np.float32).reshape(-1)
            if logits.size:
                star = int(np.argmax(logits))
        return IconPrediction(
            name=accepted,
            score=round(-best_distance, 4),
            candidates=tuple(candidates),
            recognizer="grid_onnx",
            distance=round(best_distance, 4),
            star=star,
        )


_RECOGNIZER_CACHE: dict[tuple, ItemIconRecognizer] = {}
_RECOGNIZER_LOCK = threading.Lock()


def default_mode(models_dir=None) -> str:
    env = os.environ.get(RECOGNIZER_ENV, "").strip().lower()
    if env in ("item", "grid"):
        return env
    state = um.load_models(models_dir)
    if state is not None and isinstance(state.manifest.get("recognizer_default"), str):
        mode = state.manifest["recognizer_default"].strip().lower()
        if mode in ("item", "grid"):
            return mode
    return "item"


def get_item_recognizer(mode: str | None = None, models_dir=None) -> ItemIconRecognizer:
    """Cached recognizer for the service (keyed by dir + mode + manifest mtime)."""
    directory = um.models_dir(models_dir)
    requested = (mode or default_mode(directory)).strip().lower()
    manifest = directory / "manifest.json"
    try:
        mtime = manifest.stat().st_mtime
    except OSError:
        mtime = 0.0
    key = (str(directory.resolve()), requested, mtime)
    with _RECOGNIZER_LOCK:
        recognizer = _RECOGNIZER_CACHE.get(key)
        if recognizer is None:
            recognizer = ItemIconRecognizer(directory, mode=requested)
            _RECOGNIZER_CACHE[key] = recognizer
        return recognizer


def reset_item_recognizer() -> None:
    with _RECOGNIZER_LOCK:
        _RECOGNIZER_CACHE.clear()


def recognize_many(recognizer: ItemIconRecognizer, icons: Iterable[np.ndarray]) -> list[IconPrediction | None]:
    return [recognizer.recognize(icon) for icon in icons]
