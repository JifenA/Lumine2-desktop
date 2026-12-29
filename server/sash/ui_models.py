# -*- coding: utf-8 -*-
"""Runtime registry for the stage-2 UI perception models (BetterGI release assets).

Model files are imported locally by ``tools/import_bettergi_models.py`` into
``server/sash/ui_assets/models/bettergi`` (git-ignored) together with a
``manifest.json``.  This module owns provider selection, ONNX session loading,
checksum checks and the ``/health.models`` summary.

It never raises into the service: when models are missing or broken the
sidecar reports ``available``/``loaded`` false plus ``errors`` and keeps
serving the stage-1 endpoints (template/OCR perception).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import threading

DEFAULT_MODELS_DIR = Path(__file__).resolve().parent / "ui_assets" / "models" / "bettergi"
MODELS_DIR_ENV = "LUMINE_UI_MODELS_DIR"
PROVIDER_ENV = "LUMINE_ONNX_PROVIDER"

PROVIDER_MAP = {
    "cpu": "CPUExecutionProvider",
    "cuda": "CUDAExecutionProvider",
    "dml": "DmlExecutionProvider",
}

# recognizer key -> (model file, prototype csv)
RECOGNIZERS = {
    "item": ("item.onnx", "item.csv"),
    "grid": ("gridIcon.onnx", "items.csv"),
    "avatar": ("avatar.onnx", "avatar.csv"),
}
ONNX_FILES = ("item.onnx", "gridIcon.onnx", "avatar.onnx")
REQUIRED_FILES = ("item.onnx", "item.csv")

_STATE_CACHE: dict[tuple[str, str], tuple[float, "ModelState"]] = {}
_LOCK = threading.Lock()


def models_dir(dir_or_none=None) -> Path:
    if dir_or_none is not None:
        return Path(dir_or_none)
    env = os.environ.get(MODELS_DIR_ENV)
    if env:
        return Path(env)
    return DEFAULT_MODELS_DIR


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def provider_name(key: str) -> str:
    return PROVIDER_MAP.get((key or "").strip().lower(), "CPUExecutionProvider")


def select_provider(requested: str | None = None, available: list[str] | None = None) -> tuple[str, str, str | None]:
    """Resolve ``LUMINE_ONNX_PROVIDER`` -> (requested_key, actual_key, warning)."""
    raw = requested if requested is not None else os.environ.get(PROVIDER_ENV, "cpu")
    requested_key = (raw or "").strip().lower() or "cpu"
    if requested_key not in PROVIDER_MAP:
        return requested_key, "cpu", f"unknown ONNX provider {requested_key!r}; falling back to cpu"
    if requested_key == "cpu":
        return requested_key, "cpu", None
    if available is None:
        try:
            import onnxruntime as ort
            available = list(ort.get_available_providers())
        except Exception:
            available = []
    if PROVIDER_MAP[requested_key] not in available:
        return requested_key, "cpu", f"ONNX provider {requested_key!r} is unavailable; falling back to cpu"
    return requested_key, requested_key, None


@dataclass
class ModelState:
    directory: Path
    manifest: dict
    recognizer_default: str = "item"
    available: bool = False
    loaded: bool = False
    provider_requested: str = "cpu"
    provider: str | None = None
    sessions: dict = field(default_factory=dict)  # model file name -> ort.InferenceSession
    files: dict = field(default_factory=dict)
    recognizers: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def session(self, name: str):
        """Return the loaded ONNX session for a model file (e.g. ``item.onnx``)."""
        return self.sessions.get(name)

    def summary(self) -> dict:
        return {
            "available": self.available,
            "loaded": self.loaded,
            "dir": str(self.directory),
            "provider": self.provider,
            "provider_requested": self.provider_requested,
            "recognizer_default": self.recognizer_default,
            "recognizers": self.recognizers,
            "files": self.files,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def _build_state(directory: Path, manifest_path: Path, provider: str | None) -> ModelState:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
    except Exception as exc:
        state = ModelState(directory=directory, manifest={})
        state.errors.append(f"manifest_parse_error: {exc}")
        return state

    state = ModelState(directory=directory, manifest=manifest)
    state.recognizer_default = str(manifest.get("recognizer_default") or "item")
    manifest_files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}

    for name, meta in manifest_files.items():
        if not isinstance(meta, dict):
            continue
        path = directory / str(meta.get("path") or name)
        entry: dict = {
            "exists": path.is_file(),
            "role": meta.get("role"),
            "required": bool(meta.get("required", name in REQUIRED_FILES)),
            "md5_ok": False,
        }
        if entry["exists"]:
            try:
                entry["size"] = path.stat().st_size
            except OSError:
                entry["size"] = None
            expected_md5 = meta.get("md5")
            if expected_md5:
                try:
                    actual = md5_file(path)
                except OSError:
                    actual = None
                entry["md5"] = actual
                entry["md5_ok"] = actual == expected_md5
            else:
                entry["md5"] = None
                entry["md5_ok"] = None
        state.files[name] = entry

    missing_required = []
    for name in REQUIRED_FILES:
        if not state.files.get(name, {}).get("exists"):
            missing_required.append(name)
    for name, entry in state.files.items():
        if entry.get("required") and name not in REQUIRED_FILES and not entry.get("exists"):
            missing_required.append(name)
    for name in missing_required:
        state.errors.append(f"missing_required_file: {name}")
    for name, entry in state.files.items():
        if entry.get("exists") and entry.get("md5_ok") is False:
            state.errors.append(f"md5_mismatch: {name}")
    state.available = not missing_required

    datasets = manifest.get("datasets") if isinstance(manifest.get("datasets"), dict) else {}
    requested_key, actual_key, warning = select_provider(provider)
    state.provider_requested = requested_key
    state.provider = actual_key
    if warning:
        state.warnings.append(warning)

    if state.available:
        try:
            import onnxruntime as ort
        except Exception as exc:
            ort = None
            state.errors.append(f"onnxruntime_unavailable: {exc}")
        if ort is not None:
            ep = provider_name(actual_key)
            names = list(ONNX_FILES)
            for name in manifest_files:
                if name.endswith(".onnx") and name not in names:
                    names.append(name)
            for name in names:
                path = directory / str((manifest_files.get(name) or {}).get("path") or name)
                if not path.is_file():
                    continue
                try:
                    session = ort.InferenceSession(str(path), providers=[ep])
                except Exception as exc:
                    state.errors.append(f"load_failed: {name}: {exc}")
                    continue
                state.sessions[name] = session
            state.loaded = "item.onnx" in state.sessions

    for key, (model_name, proto_name) in RECOGNIZERS.items():
        info = datasets.get(proto_name) if isinstance(datasets.get(proto_name), dict) else {}
        state.recognizers[key] = {
            "loaded": model_name in state.sessions,
            "model": model_name,
            "prototype_file": proto_name,
            "prototypes": int(info.get("rows") or 0),
            "dim": info.get("dim"),
        }
    return state


def load_models(dir_or_none=None, *, force: bool = False, provider: str | None = None) -> ModelState | None:
    """Load (and cache) the model state for a directory; None when no manifest exists."""
    directory = models_dir(dir_or_none)
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        mtime = manifest_path.stat().st_mtime
    except OSError:
        return None
    provider_key = (provider if provider is not None else os.environ.get(PROVIDER_ENV, "cpu"))
    provider_key = (provider_key or "").strip().lower() or "cpu"
    cache_key = (str(directory.resolve()), provider_key)
    with _LOCK:
        cached = _STATE_CACHE.get(cache_key)
        if cached is not None and cached[0] == mtime and not force:
            return cached[1]
        state = _build_state(directory, manifest_path, provider)
        _STATE_CACHE[cache_key] = (mtime, state)
        return state


def models_summary(dir_or_none=None, *, force: bool = False) -> dict:
    """Return the ``/health.models`` payload. Never raises."""
    directory = models_dir(dir_or_none)
    error = None
    try:
        state = load_models(directory, force=force)
    except Exception as exc:
        state = None
        error = f"models_status_error: {exc}"
    if state is None:
        requested_key = (os.environ.get(PROVIDER_ENV, "cpu") or "").strip().lower() or "cpu"
        return {
            "available": False,
            "loaded": False,
            "dir": str(directory),
            "provider": None,
            "provider_requested": requested_key,
            "recognizer_default": None,
            "recognizers": {},
            "files": {},
            "errors": [error or "models_manifest_missing: run tools/import_bettergi_models.py --src <bettergi release>"],
            "warnings": [],
        }
    summary = state.summary()
    if error:
        summary["errors"].append(error)
    return summary


def warmup() -> bool:
    """Best-effort preload used by the sidecar lifespan; returns True when models loaded."""
    try:
        state = load_models()
        return bool(state is not None and state.loaded)
    except Exception:
        return False


def reset_cache() -> None:
    with _LOCK:
        _STATE_CACHE.clear()
