# -*- coding: utf-8 -*-
"""Import the BetterGI map assets used by the Lumine2 UI sidecar (stage 3 M0/M1).

Sources (all inside the BetterGI release package, nothing is vendored in git):

* ``Assets/Map/Teyvat/Teyvat_0_256.png`` - whole-Teyvat map at the 256 scale
  (5632x4864 image; world coordinate <-> image mapping is documented below).
* ``Assets/Map/Teyvat/Teyvat_0_2048_SIFT.kp.bin`` / ``.mat.png`` - BetterGI's
  precomputed SIFT keypoints/descriptors of the 2048-scale Teyvat map (used by
  its minimap locator).  They are spatially down-sampled here (top-N by SIFT
  response inside every 512px block) so a Python FLANN query stays fast enough
  for the sidecar.
* ``GameTask/AutoTrackPath/Assets/tp.json`` - teleport point table (name,
  country, areas, world position) used to resolve a region/name to map
  coordinates and to verify a teleport landing.

World coordinate convention (same as BetterGI ``GiWorldPosition``)::

    X = position[2]  (map east/west),  Y = position[0]  (map north/south)
    image256_x = 4096 - X / 4,         image256_y = 3072 - Y / 4

Output directory (default ``server/sash/ui_assets/map``, git-ignored)::

    teyvat_0_256.png
    teyvat_256_features.npz        kp_xy (image256 px) + des (uint8 128)
    teyvat_2048_features.npz       spatially sub-sampled, kp_xy in image256 px
    map_points.json                Teyvat teleport points in world coordinates
    manifest.json

Usage::

    python tools/import_bettergi_map_assets.py --src "F:/F盘共享文件夹/BetterGI.7z" \
        --tp-json F:/github/better-genshin-impact/BetterGenshinImpact/GameTask/AutoTrackPath/Assets/tp.json --verify
    python tools/import_bettergi_map_assets.py --check

The release archive's bundled ``tp.json`` can lag behind the source checkout
(e.g. the 0.67.2 archive has no 至冬/凝露镇 entries), so ``--tp-json`` lets a
newer table override it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "server" / "sash" / "ui_assets" / "map"
SEVEN_ZIP_CANDIDATES = [
    Path(r"D:\7-Zip\7z.exe"),
    Path(r"C:\Program Files\7-Zip\7z.exe"),
    Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
]

# map coordinate constants (TeyvatMap in BetterGI: 22x19 blocks of 2048 px)
GAME_MAP_COLS = 22
GAME_MAP_ROWS = 19
GAME_MAP_LEFT_COLS = 15
GAME_MAP_UP_ROWS = 11
BLOCK_2048 = 2048
SCALE_256 = 256
IMG256_SIZE = (GAME_MAP_COLS * SCALE_256, GAME_MAP_ROWS * SCALE_256)  # 5632 x 4864
ORIGIN_256 = ((GAME_MAP_LEFT_COLS + 1) * SCALE_256, (GAME_MAP_UP_ROWS + 1) * SCALE_256)  # 4096, 3072
WORLD_PER_PX256 = 4.0  # 1 game unit = 2 px at 2048 scale = 0.25 px at 256

# archive/staged members: canonical name -> relative paths to look for
MAP_FILES = {
    "teyvat_0_256.png": [
        "Assets/Map/Teyvat/Teyvat_0_256.png",
    ],
    "Teyvat_0_2048_SIFT.kp.bin": [
        "Assets/Map/Teyvat/Teyvat_0_2048_SIFT.kp.bin",
    ],
    "Teyvat_0_2048_SIFT.mat.png": [
        "Assets/Map/Teyvat/Teyvat_0_2048_SIFT.mat.png",
    ],
    "tp.json": [
        "GameTask/AutoTrackPath/Assets/tp.json",
        "Assets/AutoTrackPath/tp.json",
    ],
}

KEYPOINT_DTYPE = np.dtype([
    ("x", "<f4"), ("y", "<f4"), ("size", "<f4"), ("angle", "<f4"),
    ("response", "<f4"), ("octave", "<i4"), ("class_id", "<i4"),
])

SUBSAMPLE_BLOCK_2048 = 512
SUBSAMPLE_CAP = 250

# teleport point types that can be targeted by skills
POINT_TYPES = (
    "Goddess", "TeleportWaypoint", "OneTimeDomain", "BlessDomain", "TrounceDomain",
    "MasteryDomain", "ForgeryDomain", "Novokitezhgrad", "NatlanObsidianTotemPole",
    "NodKraiMeetingPoint", "Other",
)
POINT_TYPE_KINDS = {
    "statue": ("Goddess",),
    "waypoint": ("TeleportWaypoint",),
    "domain": ("OneTimeDomain", "BlessDomain", "TrounceDomain", "MasteryDomain", "ForgeryDomain"),
    "meeting": ("NodKraiMeetingPoint",),
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_seven_zip() -> str | None:
    found = shutil.which("7z") or shutil.which("7za")
    if found:
        return found
    for candidate in SEVEN_ZIP_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return None


def _stage_from_archive(archive: Path, stage: Path) -> None:
    seven = _find_seven_zip()
    if not seven:
        raise SystemExit("7z not found: install 7-Zip or pass an extracted BetterGI directory to --src")
    members = []
    for paths in MAP_FILES.values():
        members.extend(paths)
    stage.mkdir(parents=True, exist_ok=True)
    # extract by exact member names; 7z accepts forward slashes
    for path in members:
        proc = subprocess.run(
            [seven, "e", str(archive), f"-o{stage}", path, "-y"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode != 0:
            continue  # some candidates do not exist in a given release layout
    if not any((stage / name).is_file() for name in MAP_FILES):
        raise SystemExit(f"no map assets found inside {archive}")


def _stage_from_dir(src: Path, stage: Path) -> None:
    stage.mkdir(parents=True, exist_ok=True)
    for canonical, candidates in MAP_FILES.items():
        for rel in candidates:
            for base in (src, src / "BetterGenshinImpact"):
                path = base / rel
                if path.is_file():
                    shutil.copy2(path, stage / canonical)
                    break
            if (stage / canonical).is_file():
                break


def world_to_image256(x: float, y: float) -> tuple[float, float]:
    return ORIGIN_256[0] - float(x) / WORLD_PER_PX256, ORIGIN_256[1] - float(y) / WORLD_PER_PX256


def image256_to_world(ix: float, iy: float) -> tuple[float, float]:
    return (ORIGIN_256[0] - float(ix)) * WORLD_PER_PX256, (ORIGIN_256[1] - float(iy)) * WORLD_PER_PX256


def _extract_big_map_features(map_png: Path) -> tuple[np.ndarray, np.ndarray]:
    """SIFT features for big-map screenshots.

    Computed on a 2x up-scaled copy of the 256 map (keypoint coordinates are
    stored back in image256 pixels).  The 256 map alone is too coarse for the
    zoomed-out travel view (the query covers only ~100 img256 px and has too
    few keypoints there); the 2x version keeps ~277k features and matches from
    the default zoom (ratio ~0.35) down to the most zoomed-out travel view.
    """
    import cv2

    image = cv2.imread(str(map_png), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise SystemExit(f"cannot read map image: {map_png}")
    size = (image.shape[1], image.shape[0])
    if size != IMG256_SIZE:
        raise SystemExit(f"unexpected Teyvat 256 image size {size}, expected {IMG256_SIZE}")
    upscaled = cv2.resize(image, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    kps, des = cv2.SIFT_create().detectAndCompute(upscaled, None)
    if des is None or len(kps) == 0:
        raise SystemExit("SIFT found no features on the up-scaled map")
    des_u8 = np.rint(des.astype(np.float32))
    if des_u8.min() < 0 or des_u8.max() > 255:
        raise SystemExit("unexpected SIFT descriptor range")
    kp_xy = np.float32([[k.pt[0] / 2.0, k.pt[1] / 2.0] for k in kps])
    return kp_xy, des_u8.astype(np.uint8)


def _load_features_2048(kp_bin: Path, mat_png: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Parse BetterGI's precomputed 2048-scale SIFT features (image256 coordinates)."""
    import cv2

    raw = kp_bin.read_bytes()
    if len(raw) % KEYPOINT_DTYPE.itemsize != 0:
        raise SystemExit(f"unrecognized keypoint file: {kp_bin}")
    kp = np.frombuffer(raw, dtype=KEYPOINT_DTYPE)
    des = cv2.imread(str(mat_png), cv2.IMREAD_GRAYSCALE)
    if des is None:
        raise SystemExit(f"cannot read descriptor image: {mat_png}")
    if des.shape[0] != len(kp) or des.shape[1] != 128:
        raise SystemExit(f"descriptor shape {des.shape} does not match {len(kp)} keypoints")
    kp_xy = np.stack([kp["x"], kp["y"]], axis=1).astype(np.float32) / 8.0  # 2048 px -> 256 px
    return kp_xy, des.astype(np.uint8), kp["response"].astype(np.float32)


def _subsample(kp_xy: np.ndarray, des: np.ndarray, response: np.ndarray,
               block_256: float = SUBSAMPLE_BLOCK_2048 / 8.0, cap: int = SUBSAMPLE_CAP):
    bx = np.floor(kp_xy[:, 0] / block_256).astype(np.int64)
    by = np.floor(kp_xy[:, 1] / block_256).astype(np.int64)
    bid = bx * 10000 + by
    order = np.lexsort((-response, bid))
    bid_sorted = bid[order]
    starts = np.r_[0, np.flatnonzero(np.diff(bid_sorted)) + 1]
    counts = np.diff(np.r_[starts, len(bid_sorted)])
    rank = np.arange(len(bid_sorted)) - np.repeat(starts, counts)
    keep = np.sort(order[rank < cap])
    return kp_xy[keep], des[keep]


def _parse_points(tp_json: Path) -> dict:
    data = json.loads(tp_json.read_text(encoding="utf-8-sig"))
    teyvat = [scene for scene in data.get("data", []) if scene.get("mapName") == "Teyvat"]
    if not teyvat:
        raise SystemExit(f"no Teyvat scene in {tp_json}")
    points = []
    by_type: dict[str, int] = {}
    for item in teyvat[0].get("points", []):
        pos = item.get("position") or [0, 0, 0]
        tran = item.get("tranPosition") or pos
        point = {
            "id": item.get("id"),
            "type": item.get("type"),
            "name": str(item.get("name") or ""),
            "country": str(item.get("country") or ""),
            "areas": [str(a) for a in (item.get("areas") or [])],
            # BetterGI GiWorldPosition: X = position[2], Y = position[0]
            "x": round(float(pos[2]), 3),
            "y": round(float(pos[0]), 3),
            "tran_x": round(float(tran[2]), 3),
            "tran_y": round(float(tran[0]), 3),
            "height": round(float(pos[1]), 3),
        }
        points.append(point)
        by_type[point["type"]] = by_type.get(point["type"], 0) + 1
    return {
        "map": "Teyvat",
        "language": data.get("language"),
        "tp_version": data.get("version"),
        "count": len(points),
        "by_type": by_type,
        "points": points,
    }


def _file_info(path: Path, role: str, required: bool = True) -> dict:
    return {
        "size": path.stat().st_size,
        "sha256": _sha256(path),
        "md5": _md5(path),
        "role": role,
        "required": required,
    }


def import_assets(src: Path, out: Path, *, verify: bool = False, tp_json: Path | None = None) -> dict:
    if not src.exists():
        raise SystemExit(f"source not found: {src}")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bgi-map-") as tmp:
        stage = Path(tmp)
        if src.is_file() and src.suffix.lower() in (".7z", ".zip"):
            _stage_from_archive(src, stage)
        else:
            _stage_from_dir(src, stage)
        if tp_json is not None:
            if not tp_json.is_file():
                raise SystemExit(f"tp.json not found: {tp_json}")
            shutil.copy2(tp_json, stage / "tp.json")
        missing = [name for name in MAP_FILES if not (stage / name).is_file()]
        if missing:
            raise SystemExit(f"missing map source files: {missing}")
        shutil.copy2(stage / "teyvat_0_256.png", out / "teyvat_0_256.png")

        kp_xy, des = _extract_big_map_features(stage / "teyvat_0_256.png")
        np.savez(out / "teyvat_512_features.npz", kp_xy=kp_xy, des=des)
        n_big = int(len(kp_xy))

        kp_full, des_full, response = _load_features_2048(
            stage / "Teyvat_0_2048_SIFT.kp.bin", stage / "Teyvat_0_2048_SIFT.mat.png")
        base_count = int(len(kp_full))
        kp_sub, des_sub = _subsample(kp_full, des_full, response)
        np.savez(out / "teyvat_2048_features.npz", kp_xy=kp_sub, des=des_sub)
        n2048 = int(len(kp_sub))

        points = _parse_points(stage / "tp.json")
        (out / "map_points.json").write_text(
            json.dumps(points, ensure_ascii=False, indent=1), encoding="utf-8")

    manifest = {
        "version": 1,
        "created_at": _now(),
        "source": "bettergi",
        "coordinates": {
            "map_image": "teyvat_0_256.png",
            "image_size": list(IMG256_SIZE),
            "scale": SCALE_256,
            "origin_256": list(ORIGIN_256),
            "world_per_px256": WORLD_PER_PX256,
            "world_axes": {"X": "position[2]", "Y": "position[0]"},
        },
        "features": {
            "big_map": {
                "file": "teyvat_512_features.npz",
                "count": n_big,
                "source": "sift_on_2x_upscaled_256_map",
            },
            "minimap": {
                "file": "teyvat_2048_features.npz",
                "count": n2048,
                "source": "bettergi_sift_2048_subsampled",
                "base_count": base_count,
                "block_px_2048": SUBSAMPLE_BLOCK_2048,
                "cap_per_block": SUBSAMPLE_CAP,
            },
        },
        "points": {
            "file": "map_points.json",
            "count": points["count"],
            "by_type": points["by_type"],
            "language": points["language"],
            "tp_version": points["tp_version"],
        },
        "files": {
            "teyvat_0_256.png": _file_info(out / "teyvat_0_256.png", "map_image"),
            "teyvat_512_features.npz": _file_info(out / "teyvat_512_features.npz", "big_map_features"),
            "teyvat_2048_features.npz": _file_info(out / "teyvat_2048_features.npz", "minimap_features"),
            "map_points.json": _file_info(out / "map_points.json", "teleport_points"),
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    if verify:
        errors = check_assets(out, verify_features=True)
        if errors:
            raise SystemExit("verification failed:\n  " + "\n  ".join(errors))
    return manifest


def check_assets(out: Path, *, verify_features: bool = False) -> list[str]:
    errors: list[str] = []
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        return [f"manifest missing: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, info in manifest.get("files", {}).items():
        path = out / name
        if not path.is_file():
            errors.append(f"missing file: {name}")
            continue
        if path.stat().st_size != info.get("size"):
            errors.append(f"size mismatch: {name}")
        elif _md5(path) != info.get("md5"):
            errors.append(f"md5 mismatch: {name}")
    if manifest["coordinates"]["image_size"] != list(IMG256_SIZE):
        errors.append("unexpected image_size in manifest")
    if verify_features and not errors:
        errors.extend(_verify_features(out, manifest))
    return errors


def _verify_features(out: Path, manifest: dict) -> list[str]:
    import cv2

    errors: list[str] = []
    img = cv2.imread(str(out / "teyvat_0_256.png"), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return ["cannot read teyvat_0_256.png"]
    w, h = img.shape[1], img.shape[0]
    for role in ("big_map", "minimap"):
        meta = manifest["features"][role]
        path = out / meta["file"]
        try:
            archive = np.load(path)
            kp_xy, des = archive["kp_xy"], archive["des"]
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{role}: cannot load {meta['file']}: {exc}")
            continue
        if len(kp_xy) != meta["count"]:
            errors.append(f"{role}: kp count {len(kp_xy)} != manifest {meta['count']}")
        if des.shape != (len(kp_xy), 128) or des.dtype != np.uint8:
            errors.append(f"{role}: bad descriptor shape {des.shape}/{des.dtype}")
        if len(kp_xy) and (kp_xy[:, 0].min() < 0 or kp_xy[:, 0].max() > w
                           or kp_xy[:, 1].min() < 0 or kp_xy[:, 1].max() > h):
            errors.append(f"{role}: keypoints outside {w}x{h} map image")
    points = json.loads((out / "map_points.json").read_text(encoding="utf-8"))
    if points.get("count") != len(points.get("points", [])):
        errors.append("map_points count mismatch")
    if points.get("count") != manifest["points"]["count"]:
        errors.append("map_points count != manifest")
    return errors


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Import BetterGI map assets for the UI sidecar")
    parser.add_argument("--src", default="", help="BetterGI release dir, Assets/Map dir or release .7z")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    parser.add_argument("--tp-json", default="",
                        help="optional newer tp.json (e.g. from the BetterGI source checkout) overriding the one in --src")
    parser.add_argument("--verify", action="store_true", help="verify after import")
    parser.add_argument("--check", action="store_true", help="verify an existing import directory")
    args = parser.parse_args(argv)

    out = Path(args.out)
    if args.check:
        errors = check_assets(out, verify_features=args.verify)
        if errors:
            print("check failed:")
            for line in errors:
                print("  -", line)
            return 1
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        print(f"check ok: map={out} features_big={manifest['features']['big_map']['count']} "
              f"features_minimap={manifest['features']['minimap']['count']} "
              f"points={manifest['points']['count']}")
        return 0
    if not args.src:
        parser.error("--src is required unless --check is used")
    tp_override = Path(args.tp_json) if args.tp_json else None
    manifest = import_assets(Path(args.src), out, verify=args.verify, tp_json=tp_override)
    print(f"imported map assets -> {out}")
    print(f"  big_map features: {manifest['features']['big_map']['count']}")
    print(f"  minimap features: {manifest['features']['minimap']['count']} "
          f"(from {manifest['features']['minimap']['base_count']})")
    print(f"  teleport points: {manifest['points']['count']} {manifest['points']['by_type']}")
    if args.verify:
        print("verification: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
