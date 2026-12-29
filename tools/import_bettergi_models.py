# -*- coding: utf-8 -*-
"""Import the BetterGI release model assets used by the Lumine2 UI sidecar (stage 2).

The ONNX models and prototype CSVs ship inside the BetterGI release package
(``Assets/Model/...``), not in its git repository.  This script copies the
files needed by the stage-2 recognizers into a local, git-ignored directory
together with a manifest (checksums, BetterGI version, dataset shapes) that
``sash.ui_models`` reads at runtime.

Licensing note: BetterGI is GPLv3 and its models/game data remain miHoYo's
copyrighted material.  Like ``import_bettergi_assets.py`` this script only
copies local files for internal testing; nothing is vendored in the repo.

Usage::

    # from a BetterGI release directory (the one containing Assets/Model)
    python tools/import_bettergi_models.py --src D:/BetterGI --verify
    # directly from its Assets/Model directory
    python tools/import_bettergi_models.py --src D:/BetterGI/Assets/Model --verify
    # or straight from the release .7z archive (needs 7z / 7za on PATH or in Program Files)
    python tools/import_bettergi_models.py --src F:/F盘共享文件夹/BetterGI.7z --verify
    # verify an already imported directory
    python tools/import_bettergi_models.py --check --verify
"""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "server" / "sash" / "ui_assets" / "models" / "bettergi"
RELEASE_URL = "https://github.com/babalae/better-genshin-impact/releases"

# canonical file name, path inside Assets/Model, role, required for stage 2 M0
MODEL_FILES = [
    {"name": "item.onnx", "src": "ItemV2/item.onnx", "role": "item_recognizer", "required": True},
    {"name": "item.csv", "src": "ItemV2/item.csv", "role": "item_prototypes", "required": True},
    {"name": "gridIcon.onnx", "src": "Item/gridIcon.onnx", "role": "grid_recognizer", "required": False},
    {"name": "items.csv", "src": "Item/items.csv", "role": "grid_prototypes", "required": False},
    {"name": "avatar.onnx", "src": "AvatarGridIcon/avatar.onnx", "role": "avatar_recognizer", "required": False},
    {"name": "avatar.csv", "src": "AvatarGridIcon/avatar.csv", "role": "avatar_prototypes", "required": False},
]

# expected ONNX I/O names (subset check; validated against BetterGI 0.67.2)
ONNX_SPECS = {
    "item.onnx": {"inputs": ("input_image",), "outputs": ("embedding",), "required": True},
    "gridIcon.onnx": {"inputs": ("input_image",), "outputs": ("class_prototypes", "star_logits"), "required": False},
    "avatar.onnx": {"inputs": ("input_image", "input_element_image"), "outputs": ("embedding",), "required": False},
}

# CSV layouts (validated against BetterGI 0.67.2)
CSV_SPECS = {
    "item.csv": {
        "format": "dict",
        "required": ("item_name", "embedding"),
        "optional": ("aliases",),
        "embedding_col": "embedding",
        "name_col": "item_name",
        "required_dataset": True,
    },
    "items.csv": {"format": "pair", "embedding_col": "特征向量", "name_col": "标注名称", "required_dataset": False},
    "avatar.csv": {
        "format": "dict",
        "required": ("character_name", "embedding"),
        "optional": (),
        "embedding_col": "embedding",
        "name_col": "character_name",
        "required_dataset": False,
    },
}

SEVEN_ZIP_CANDIDATES = [
    Path(r"D:\7-Zip\7z.exe"),
    Path(r"C:\Program Files\7-Zip\7z.exe"),
    Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_exe_version(path: Path) -> str | None:
    """Return the Windows fixed file version of an .exe (e.g. ``0.67.2``), or None."""
    if os.name != "nt" or not Path(path).is_file():
        return None
    try:
        import ctypes
        from ctypes import wintypes

        version = ctypes.WinDLL("version", use_last_error=True)
        version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        version.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        ]
        version.GetFileVersionInfoW.restype = wintypes.BOOL
        version.VerQueryValueW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        version.VerQueryValueW.restype = wintypes.BOOL

        size = version.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(path), 0, size, ctypes.cast(buf, ctypes.c_void_p)):
            return None
        ptr = ctypes.c_void_p()
        length = wintypes.UINT()
        if not version.VerQueryValueW(
            ctypes.cast(buf, ctypes.c_void_p), "\\", ctypes.byref(ptr), ctypes.byref(length)
        ) or not ptr.value:
            return None

        class _FixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        info = ctypes.cast(ptr, ctypes.POINTER(_FixedFileInfo)).contents
        if info.dwSignature != 0xFEEF04BD:
            return None
        parts = [
            info.dwFileVersionMS >> 16,
            info.dwFileVersionMS & 0xFFFF,
            info.dwFileVersionLS >> 16,
            info.dwFileVersionLS & 0xFFFF,
        ]
        while parts and parts[-1] == 0:
            parts.pop()
        return ".".join(str(p) for p in parts) if parts else None
    except Exception:
        return None


def _find_seven_zip() -> str | None:
    found = shutil.which("7z") or shutil.which("7za")
    if found:
        return found
    for candidate in SEVEN_ZIP_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return None


def _locate_model_dir(src: Path) -> Path:
    candidates = [
        src / "Assets" / "Model",
        src / "BetterGenshinImpact" / "Assets" / "Model",
        src,
    ]
    for candidate in candidates:
        if (candidate / "ItemV2").is_dir() or (candidate / "Item").is_dir():
            return candidate
    raise SystemExit(
        f"Assets/Model not found under: {src}\n"
        f"Pass the extracted BetterGI release root (the folder containing Assets/Model), "
        f"an Assets/Model directory, or the release .7z archive."
    )


def resolve_sources(src: Path, tmp: Path) -> tuple[dict[str, Path], str | None, str | None]:
    """Locate model files from a release dir, Assets/Model dir, or release .7z.

    Returns ``(found, bettergi_version, source_archive)`` where ``found`` maps
    canonical file names (e.g. ``item.onnx``) to local paths.
    """
    src = Path(src)
    if not src.exists():
        raise SystemExit(f"source not found: {src}")
    if src.is_dir():
        model_dir = _locate_model_dir(src)
        found: dict[str, Path] = {}
        for spec in MODEL_FILES:
            candidate = model_dir / spec["src"]
            if candidate.is_file():
                found[spec["name"]] = candidate
        version = None
        exe_candidates = [src / "BetterGI.exe"]
        if model_dir.name == "Model" and model_dir.parent.name == "Assets":
            exe_candidates.append(model_dir.parent.parent / "BetterGI.exe")
        elif model_dir != src:
            exe_candidates.append(model_dir.parent / "BetterGI.exe")
        for exe in exe_candidates:
            version = read_exe_version(exe)
            if version:
                break
        return found, version, None
    if src.is_file() and src.suffix.lower() == ".7z":
        seven = _find_seven_zip()
        if not seven:
            raise SystemExit(
                "7z.exe not found; extract the archive manually and pass --src <release>/Assets/Model"
            )
        staging = tmp / "extract"
        staging.mkdir(parents=True, exist_ok=True)
        patterns = [f"Assets/Model/{spec['src']}" for spec in MODEL_FILES] + ["BetterGI.exe"]
        cmd = [seven, "e", str(src), f"-o{staging}", "-y", *patterns]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise SystemExit(f"7z extraction failed ({proc.returncode}): {(proc.stdout or proc.stderr)[-400:]}")
        found = {}
        for spec in MODEL_FILES:
            candidate = staging / spec["name"]
            if candidate.is_file():
                found[spec["name"]] = candidate
        version = read_exe_version(staging / "BetterGI.exe")
        return found, version, src.name
    raise SystemExit(
        f"unsupported source (expect BetterGI release dir, Assets/Model dir or .7z archive): {src}"
    )


def _embedding_dim(value: str) -> int:
    text = (value or "").strip()
    if not text:
        raise ValueError("empty embedding")
    raw = base64.b64decode(text)
    if not raw or len(raw) % 4 != 0:
        raise ValueError(f"invalid float32 embedding length {len(raw)}")
    return len(raw) // 4


def inspect_csv(name: str, path: Path) -> tuple[dict | None, list[str]]:
    """Validate a prototype CSV and return (info, problems)."""
    spec = CSV_SPECS.get(name)
    if spec is None:
        return None, []
    problems: list[str] = []
    if spec["format"] == "pair":
        try:
            with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
                raw_rows = [row for row in csv.reader(fh) if row and any(cell.strip() for cell in row)]
        except Exception as exc:
            return None, [f"{name}: cannot read csv: {exc}"]
        if not raw_rows:
            return None, [f"{name}: empty csv"]
        header = None
        data_rows = raw_rows
        try:
            _embedding_dim(raw_rows[0][1] if len(raw_rows[0]) > 1 else "")
        except Exception:
            header = [cell.strip() for cell in raw_rows[0]]
            data_rows = raw_rows[1:]
        dims: set[int] = set()
        bad = 0
        first_error = None
        for row in data_rows:
            if len(row) < 2:
                bad += 1
                continue
            try:
                dims.add(_embedding_dim(row[1]))
            except Exception as exc:
                bad += 1
                first_error = first_error or str(exc)
        if not data_rows:
            problems.append(f"{name}: no prototype rows")
        if bad:
            problems.append(f"{name}: {bad} row(s) with invalid embedding ({first_error})")
        if len(dims) > 1:
            problems.append(f"{name}: inconsistent embedding dims {sorted(dims)}")
        info = {
            "format": "pair",
            "rows": max(len(data_rows) - bad, 0),
            "dim": next(iter(dims)) if len(dims) == 1 else None,
        }
        if header:
            info["columns"] = header
        return info, problems

    try:
        with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            columns = list(reader.fieldnames or [])
            rows = list(reader)
    except Exception as exc:
        return None, [f"{name}: cannot read csv: {exc}"]
    col_map = {str(c).strip().lower(): c for c in columns}
    missing_cols = [c for c in spec["required"] if c.lower() not in col_map]
    if missing_cols:
        return None, [f"{name}: missing column(s): {', '.join(missing_cols)}"]
    emb_col = col_map[spec["embedding_col"].lower()]
    name_col = col_map[spec["name_col"].lower()]
    dims: set[int] = set()
    bad = 0
    first_error = None
    names = 0
    for row in rows:
        if not row or not str(row.get(name_col) or "").strip():
            continue
        names += 1
        try:
            dims.add(_embedding_dim(str(row.get(emb_col) or "")))
        except Exception as exc:
            bad += 1
            first_error = first_error or str(exc)
    if names == 0:
        problems.append(f"{name}: no prototype rows")
    if bad:
        problems.append(f"{name}: {bad} row(s) with invalid embedding ({first_error})")
    if len(dims) > 1:
        problems.append(f"{name}: inconsistent embedding dims {sorted(dims)}")
    info = {
        "format": "dict",
        "rows": max(names - bad, 0),
        "dim": next(iter(dims)) if len(dims) == 1 else None,
        "columns": columns,
        "name_column": name_col,
    }
    if "page" in col_map:
        info["pages"] = sorted({str(row.get(col_map["page"]) or "").strip() for row in rows} - {""})
    if "aliases" in col_map:
        info["has_aliases"] = any(str(row.get(col_map["aliases"]) or "").strip() for row in rows)
    elif "aliases" in spec.get("optional", ()):
        info["has_aliases"] = False
    return info, problems


def inspect_onnx(name: str, path: Path) -> tuple[dict | None, list[str]]:
    """Load an ONNX model with onnxruntime and check its input/output names."""
    try:
        import onnxruntime as ort
    except Exception as exc:
        return None, [f"onnxruntime unavailable: {exc}"]
    try:
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    except Exception as exc:
        return None, [f"{name}: failed to load onnx: {exc}"]
    inputs = [
        {
            "name": item.name,
            "shape": [int(d) if isinstance(d, int) else str(d) for d in (item.shape or [])],
            "type": item.type,
        }
        for item in session.get_inputs()
    ]
    outputs = [
        {
            "name": item.name,
            "shape": [int(d) if isinstance(d, int) else str(d) for d in (item.shape or [])],
            "type": item.type,
        }
        for item in session.get_outputs()
    ]
    problems: list[str] = []
    spec = ONNX_SPECS.get(name, {})
    in_names = {item["name"] for item in inputs}
    out_names = {item["name"] for item in outputs}
    for wanted in spec.get("inputs", ()):
        if wanted not in in_names:
            problems.append(f"{name}: missing input '{wanted}' (expected {', '.join(spec.get('inputs', ()))})")
    for wanted in spec.get("outputs", ()):
        if wanted not in out_names:
            problems.append(f"{name}: missing output '{wanted}' (expected {', '.join(spec.get('outputs', ()))})")
    custom = session.get_modelmeta().custom_metadata_map or {}
    info = {
        "inputs": inputs,
        "outputs": outputs,
        "metadata_keys": sorted(custom.keys()),
    }
    for key in ("prefix_list", "element_types"):
        if key in custom:
            info["metadata"] = dict(info.get("metadata") or {})
            info["metadata"][key] = custom[key]
    return info, problems


def _verify_content(out_dir: Path, manifest: dict, report: dict) -> list[str]:
    problems: list[str] = []
    for name, spec in ONNX_SPECS.items():
        path = out_dir / name
        if not path.is_file():
            if spec.get("required"):
                problems.append(f"missing required model: {name}")
            continue
        info, probs = inspect_onnx(name, path)
        if info is not None:
            report["onnx"][name] = info
        problems.extend(probs)
    datasets = manifest.get("datasets") if isinstance(manifest.get("datasets"), dict) else {}
    for name, spec in CSV_SPECS.items():
        path = out_dir / name
        if not path.is_file():
            if spec.get("required_dataset"):
                problems.append(f"missing required dataset: {name}")
            continue
        info, probs = inspect_csv(name, path)
        if info is not None:
            report["datasets"][name] = info
            recorded = datasets.get(name) if isinstance(datasets.get(name), dict) else {}
            for key in ("rows", "dim"):
                if recorded.get(key) is not None and recorded.get(key) != info.get(key):
                    problems.append(f"{name}: manifest {key}={recorded.get(key)} but file has {info.get(key)}")
        problems.extend(probs)
    return problems


def check_models(out_dir: Path, *, verify: bool = False) -> tuple[dict, list[str]]:
    """Verify an imported model directory. Returns ``(report, problems)``."""
    out_dir = Path(out_dir)
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        return {"ok": False}, [f"manifest missing: {manifest_path}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
    except Exception as exc:
        return {"ok": False}, [f"manifest unreadable: {exc}"]
    problems: list[str] = []
    report: dict = {"files": {}, "onnx": {}, "datasets": {}}
    manifest_files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    for name, meta in manifest_files.items():
        if not isinstance(meta, dict):
            problems.append(f"invalid manifest entry: {name}")
            continue
        path = out_dir / str(meta.get("path") or name)
        if not path.is_file():
            problems.append(f"missing file: {name}")
            continue
        size = path.stat().st_size
        if meta.get("size") is not None and size != meta["size"]:
            problems.append(f"size mismatch: {name} (manifest {meta['size']}, actual {size})")
        md5_actual = md5_file(path)
        if meta.get("md5") and md5_actual != meta["md5"]:
            problems.append(f"md5 mismatch: {name}")
        if meta.get("sha256") and sha256_file(path) != meta["sha256"]:
            problems.append(f"sha256 mismatch: {name}")
        report["files"][name] = {"exists": True, "size": size, "md5": md5_actual}
    for spec in MODEL_FILES:
        if spec["required"] and spec["name"] not in manifest_files:
            problems.append(f"missing required entry in manifest: {spec['name']}")
    if verify:
        problems.extend(_verify_content(out_dir, manifest, report))
    datasets = manifest.get("datasets") if isinstance(manifest.get("datasets"), dict) else {}
    report["summary"] = {
        "files": len(manifest_files),
        "item_prototypes": (datasets.get("item.csv") or {}).get("rows"),
        "item_dim": (datasets.get("item.csv") or {}).get("dim"),
    }
    return report, problems


def verify_models(out_dir: Path) -> tuple[dict, list[str]]:
    return check_models(out_dir, verify=True)


def import_models(
    src: Path,
    out_dir: Path,
    *,
    verify: bool = False,
    version_label: str | None = None,
) -> dict:
    """Copy model files from a BetterGI release source into ``out_dir`` + manifest."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    unchanged = 0
    missing_required: list[str] = []
    missing_optional: list[str] = []
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="bettergi_models_") as tmp_name:
        found, exe_version, archive_name = resolve_sources(Path(src), Path(tmp_name))
        for spec in MODEL_FILES:
            name = spec["name"]
            found_path = found.get(name)
            if found_path is None:
                entry = f"{name} (expected Assets/Model/{spec['src']})"
                (missing_required if spec["required"] else missing_optional).append(entry)
                continue
            dest = out_dir / name
            if dest.is_file() and dest.stat().st_size == found_path.stat().st_size and dest.read_bytes() == found_path.read_bytes():
                unchanged += 1
            else:
                shutil.copy2(found_path, dest)
                copied += 1

    files_meta: dict[str, dict] = {}
    for spec in MODEL_FILES:
        name = spec["name"]
        dest = out_dir / name
        if not dest.is_file():
            continue
        files_meta[name] = {
            "path": name,
            "role": spec["role"],
            "required": bool(spec["required"]),
            "size": dest.stat().st_size,
            "md5": md5_file(dest),
            "sha256": sha256_file(dest),
        }
    datasets: dict[str, dict] = {}
    for name in CSV_SPECS:
        dest = out_dir / name
        if not dest.is_file():
            continue
        info, csv_problems = inspect_csv(name, dest)
        if info is not None:
            datasets[name] = info
        problems.extend(csv_problems)

    manifest: dict = {
        "version": 1,
        "source": "bettergi-release",
        "bettergi_version": version_label or exe_version,
        "source_archive": archive_name,
        "imported_at": _now(),
        "recognizer_default": "item",
        "thresholds": {"item_cosine": 0.75, "grid_distance": 10.0},
        "files": files_meta,
        "datasets": datasets,
        "verified": False,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    if verify:
        report, verify_problems = verify_models(out_dir)
        for name, info in (report.get("onnx") or {}).items():
            if name in manifest["files"]:
                manifest["files"][name].update(info)
        for name, info in (report.get("datasets") or {}).items():
            manifest["datasets"][name] = info
        problems.extend(verify_problems)
        manifest["verified"] = not problems and not missing_required
        manifest["verified_at"] = _now()
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = not missing_required and not problems
    return {
        "ok": ok,
        "copied": copied,
        "unchanged": unchanged,
        "missing_required": missing_required,
        "missing_optional": missing_optional,
        "problems": problems,
        "manifest": manifest,
        "out_dir": str(out_dir),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Import BetterGI release model assets for the Lumine2 UI sidecar")
    parser.add_argument(
        "--src", type=Path, default=None,
        help="BetterGI release root (containing Assets/Model), an Assets/Model dir, or the release .7z archive",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="verify an existing imported model directory")
    parser.add_argument("--verify", action="store_true", help="verify ONNX sessions and CSV datasets after import/check")
    parser.add_argument("--version-label", default=None, help="override the BetterGI version written to manifest")
    args = parser.parse_args(argv)

    if args.check:
        report, problems = check_models(args.out, verify=args.verify)
        if problems:
            print("CHECK FAILED:")
            for problem in problems:
                print(" -", problem)
            return 1
        summary = report.get("summary") or {}
        print(f"OK: {args.out} models verified ({summary.get('files', 0)} files, "
              f"item prototypes: {summary.get('item_prototypes')}, dim {summary.get('item_dim')})")
        return 0

    if args.src is None:
        parser.error("--src is required unless --check is given")

    result = import_models(args.src, args.out, verify=args.verify, version_label=args.version_label)
    manifest = result["manifest"]
    print(f"models dir: {result['out_dir']}")
    print(f"bettergi version: {manifest.get('bettergi_version')}")
    print(f"copied: {result['copied']}, unchanged: {result['unchanged']}, "
          f"missing required: {len(result['missing_required'])}, missing optional: {len(result['missing_optional'])}")
    for missing in result["missing_required"]:
        print(" - missing required:", missing)
    for missing in result["missing_optional"]:
        print(" - missing optional:", missing)
    for problem in result["problems"]:
        print(" - problem:", problem)
    if result["missing_required"]:
        print(
            f"Download a BetterGI release ({RELEASE_URL}), extract it, then pass the release root "
            f"(containing Assets/Model) or its .7z to --src."
        )
        return 1
    if not result["ok"]:
        return 1
    datasets = manifest.get("datasets") or {}
    for name in ("item.csv", "items.csv", "avatar.csv"):
        info = datasets.get(name)
        if info:
            print(f"{name}: {info.get('rows')} prototypes, dim {info.get('dim')}")
    print("verification:", "ok" if manifest.get("verified") else "skipped (pass --verify to load ONNX models)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
