# -*- coding: utf-8 -*-
"""Import the BetterGI UI template PNGs used by the Lumine2 UI perception sidecar.

BetterGI (https://github.com/babalae/better-genshin-impact) is GPLv3; its UI
template images are cropped from the game and remain miHoYo's copyrighted
material.  This script only reads the local BetterGI checkout and copies the
selected PNGs into a local (git-ignored) asset directory together with a
manifest describing thresholds, ROIs and aliases used by ``sash.ui_assets``.

Usage::

    python tools/import_bettergi_assets.py \
        --bettergi-repo F:/github/better-genshin-impact \
        --out server/sash/ui_assets
    python tools/import_bettergi_assets.py --check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = Path(r"F:\github\better-genshin-impact")
DEFAULT_OUT = ROOT / "server" / "sash" / "ui_assets"
GAME_TASK = Path("BetterGenshinImpact") / "GameTask"

REFERENCE_SIZE = [1920, 1080]

# ROI values are in 1920x1080 reference pixels; taken from BetterGI's
# GameTask/*/Assets/Recognition.json where available.
ELEMENT = "Common/Element/Assets/1920x1080"
QUICK_TP = "QuickTeleport/Assets/1920x1080"
AUTO_SKIP = "AutoSkip/Assets/1920x1080"

BAG_PAGES = [
    ("weapon", "武器"),
    ("artifact", "圣遗物"),
    ("characterdevelopmentitem", "养成道具"),
    ("food", "食物"),
    ("material", "材料"),
    ("gadget", "小道具"),
    ("quest", "任务"),
    ("preciousitem", "贵重物品"),
    ("furnishing", "摆设"),
]

# key, source (relative to GameTask/), role, threshold, roi, aliases, meta, scales, color_min_cos
TEMPLATES = [
    # ---- scene / state templates -------------------------------------------
    dict(key="paimon_menu", src=f"{ELEMENT}/paimon_menu.png", role="state",
         threshold=0.80, roi=[0, 0, 480, 270],
         aliases=["主界面", "派蒙菜单", "派蒙菜单图标"]),
    dict(key="map_scale_button", src=f"{QUICK_TP}/MapScaleButton.png", role="state",
         threshold=0.80, roi=[35, 440, 70, 640],
         aliases=["地图缩放按钮", "缩放条", "地图缩放条"]),
    dict(key="map_settings_button", src=f"{QUICK_TP}/MapSettingsButton.png", role="state",
         threshold=0.80, roi=[33, 996, 81, 1044],
         aliases=["地图设置按钮", "地图设置"]),
    dict(key="map_underground_switch", src=f"{QUICK_TP}/MapUndergroundSwitchButton.png", role="state",
         threshold=0.80, roi=[1800, 250, 1890, 820],
         aliases=["地下地图切换", "地底切换按钮"]),
    dict(key="map_underground_to_ground", src=f"{QUICK_TP}/MapUndergroundToGroundButton.png", role="state",
         threshold=0.80, roi=[1800, 250, 1890, 820],
         aliases=["回到地面", "地面切换按钮"]),
    dict(key="map_close_button", src=f"{QUICK_TP}/MapCloseButton.png", role="state",
         threshold=0.80, roi=[1813, 19, 1871, 77],
         aliases=["地图关闭按钮", "关闭地图", "关闭界面"]),
    dict(key="talk_disabled_ui", src=f"{AUTO_SKIP}/disabled_ui.png", role="state",
         threshold=0.80, roi=[0, 0, 640, 135],
         aliases=["对话中", "剧情对话"]),
    dict(key="in_domain", src=f"{ELEMENT}/in_domain.png", role="state",
         threshold=0.985, roi=[0, 0, 480, 270],
         aliases=["秘境中", "秘境"]),
    dict(key="party_btn_choose_view", src=f"{ELEMENT}/party_btn_choose_view.png", role="state",
         threshold=0.80, roi=[0, 960, 274, 1080],
         aliases=["队伍界面", "队伍选择"]),
    dict(key="prompt_dialog_left_bottom_star", src=f"{ELEMENT}/prompt_dialog_left_bottom_star.png",
         role="state", threshold=0.80, roi=[0, 540, 960, 1080],
         aliases=["提示弹窗", "弹窗提示"]),
    # ---- buttons (template click targets) ----------------------------------
    dict(key="btn_white_confirm", src=f"{ELEMENT}/btn_white_confirm.png", role="button",
         threshold=0.80, roi=None,
         aliases=["白色确认按钮", "确认按钮", "确认", "确定", "确定按钮", "ok"]),
    dict(key="btn_white_cancel", src=f"{ELEMENT}/btn_white_cancel.png", role="button",
         threshold=0.80, roi=None,
         aliases=["白色取消按钮", "取消按钮", "取消"]),
    dict(key="btn_black_confirm", src=f"{ELEMENT}/btn_black_confirm.png", role="button",
         threshold=0.80, roi=None,
         aliases=["黑色确认按钮", "黑色确定按钮"]),
    dict(key="btn_black_cancel", src=f"{ELEMENT}/btn_black_cancel.png", role="button",
         threshold=0.80, roi=None,
         aliases=["黑色取消按钮", "黑色取消"]),
    dict(key="btn_online_yes", src=f"{ELEMENT}/btn_online_yes.png", role="button",
         threshold=0.80, roi=None,
         aliases=["在线的是按钮", "是的按钮"]),
    dict(key="btn_online_no", src=f"{ELEMENT}/btn_online_no.png", role="button",
         threshold=0.80, roi=None,
         aliases=["在线的否按钮", "否的按钮"]),
    dict(key="page_close_white", src=f"{ELEMENT}/page_close_white.png", role="button",
         threshold=0.80, roi=[1680, 0, 1920, 135],
         aliases=["白色关闭按钮", "页面关闭按钮", "关闭"]),
    dict(key="btn_claim_encounter_points_rewards", src=f"{ELEMENT}/btn_claim_encounter_points_rewards.png",
         role="button", threshold=0.80, roi=[1344, 540, 1920, 1080],
         aliases=["领取历练点奖励", "领取奖励按钮"]),
    dict(key="btn_exit_door", src=f"{ELEMENT}/btn_exit_door.png", role="button",
         threshold=0.80, roi=None,
         aliases=["退出秘境", "离开秘境按钮"]),
    dict(key="btn_artifact_salvage", src=f"{ELEMENT}/btn_artifact_salvage.png", role="button",
         threshold=0.80, roi=[0, 972, 1920, 1080],
         aliases=["圣遗物分解按钮", "分解按钮"]),
    dict(key="btn_artifact_salvage_confirm", src=f"{ELEMENT}/btn_artifact_salvage_confirm.png",
         role="button", threshold=0.80, roi=[1344, 972, 1920, 1080],
         aliases=["分解确认按钮", "确认分解"]),
    dict(key="key_space", src=f"{ELEMENT}/key_space.png", role="button",
         threshold=0.80, roi=[1570, 1010, 1770, 1080],
         aliases=["空格键", "空格提示"]),
    dict(key="key_x", src=f"{ELEMENT}/key_x.png", role="button",
         threshold=0.80, roi=[1570, 1010, 1770, 1080],
         aliases=["X键", "X键提示"]),
    dict(key="go_teleport", src=f"{QUICK_TP}/GoTeleport.png", role="button",
         threshold=0.80, roi=[1440, 960, 1540, 1080],
         aliases=["传送按钮", "传送"]),
    dict(key="map_choose", src=f"{QUICK_TP}/MapChoose.png", role="button",
         threshold=0.80, roi=[1440, 0, 1540, 70],
         aliases=["地图候选", "选择传送点"]),
    # ---- map markers -------------------------------------------------------
    dict(key="teleport_waypoint", src=f"{QUICK_TP}/TeleportWaypoint.png", role="map_marker",
         threshold=0.92, roi=None, scales=[0.85, 1.20, 0.05], color_min_cos=0.85, metric="ccorr",
         meta={"class": "teleport_waypoint"}, aliases=["传送锚点", "锚点"]),
    dict(key="statue_of_the_seven", src=f"{QUICK_TP}/StatueOfTheSeven.png", role="map_marker",
         threshold=0.97, roi=None, scales=[0.85, 1.20, 0.05], color_min_cos=0.96, metric="ccorr",
         meta={"class": "statue_of_the_seven"}, aliases=["七天神像", "神像"]),
    dict(key="domain", src=f"{QUICK_TP}/Domain.png", role="map_marker",
         threshold=0.92, roi=None, scales=[0.85, 1.20, 0.05], color_min_cos=0.95, metric="ccorr",
         meta={"class": "domain"}, aliases=["秘境", "秘境入口"]),
    dict(key="domain2", src=f"{QUICK_TP}/Domain2.png", role="map_marker",
         threshold=0.92, roi=None, scales=[0.85, 1.20, 0.05], color_min_cos=0.95, metric="ccorr",
         meta={"class": "domain"}, aliases=["秘境2"]),
]

for _page, _label in BAG_PAGES:
    TEMPLATES.append(dict(
        key=f"bag_{_page}_checked",
        src=f"{ELEMENT}/bag_{_page}_checked.png",
        role="bag_tab",
        threshold=0.80,
        roi=[0, 0, 1920, 108],
        aliases=[f"{_label}页签", f"{_label}标签", _label],
        meta={"page": _page, "page_label": _label},
    ))
    # Inactive tabs (click target when switching to another bag page).
    # Role "bag_tab_unchecked" is deliberately excluded from state detection:
    # only the checked (selected) tab identifies the current page.
    TEMPLATES.append(dict(
        key=f"bag_{_page}_unchecked",
        src=f"{ELEMENT}/bag_{_page}_unchecked.png",
        role="bag_tab_unchecked",
        threshold=0.80,
        roi=[0, 0, 1920, 108],
        aliases=[f"{_label}页签未选中", f"{_label}未选中页签"],
        meta={"page": _page, "page_label": _label, "selected": False},
    ))

STATES = {
    "in_main_ui": {"all": ["paimon_menu"]},
    "in_big_map": {"any": ["map_scale_button", "map_settings_button"]},
    "in_talk": {"any": ["talk_disabled_ui"]},
    "closable": {"any": ["map_close_button"]},
    "in_domain": {"any": ["in_domain"]},
    "party_view": {"any": ["party_btn_choose_view"]},
    "prompt_dialog": {"any": ["prompt_dialog_left_bottom_star"]},
}

MAP_CONFIG = {
    # The zoom slider track was located from the MapScaleButton template ROI;
    # raw slider position is reported until a zoom-level calibration is added.
    "zoom_track": {"top_y": 440, "bottom_y": 640},
    "forbidden_regions": [
        {"name": "right_panel", "rect": [1428, 0, 1920, 1080], "when": "panel_open"},
        {"name": "top_bar", "rect": [0, 0, 1920, 80], "when": "always"},
        {"name": "left_notifications", "rect": [0, 140, 330, 440], "when": "always"},
    ],
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(out_dir: Path, repo: Path | None = None) -> dict:
    templates = {}
    version = None
    if repo is not None:
        version_file = repo / "BetterGenshinImpact" / "BetterGenshinImpact.csproj"
        if version_file.is_file():
            import re
            m = re.search(r"<Version>([^<]+)</Version>", version_file.read_text(encoding="utf-8", errors="ignore"))
            if m:
                version = m.group(1)
    for spec in TEMPLATES:
        dest = out_dir / "templates" / f"{spec['key']}.png"
        entry = {
            "file": f"templates/{spec['key']}.png",
            "role": spec["role"],
            "threshold": spec.get("threshold", 0.8),
            "aliases": list(spec.get("aliases", [])),
        }
        if spec.get("roi"):
            entry["roi"] = list(spec["roi"])
        if spec.get("scales"):
            entry["scales"] = list(spec["scales"])
        if spec.get("metric"):
            entry["metric"] = spec["metric"]
        if spec.get("color_min_cos") is not None:
            entry["color_min_cos"] = spec["color_min_cos"]
        if spec.get("meta"):
            entry["meta"] = dict(spec["meta"])
        if dest.is_file():
            entry["sha256"] = sha256_file(dest)
        templates[spec["key"]] = entry
    manifest = {
        "version": 1,
        "reference_size": REFERENCE_SIZE,
        "source": "bettergi",
        "bettergi_version": version,
        "templates": templates,
        "states": STATES,
        "map": MAP_CONFIG,
    }
    return manifest


def import_assets(repo: Path, out_dir: Path) -> tuple[int, int, list[str]]:
    task_root = repo / GAME_TASK
    if not task_root.is_dir():
        raise SystemExit(f"BetterGI GameTask not found: {task_root}")
    tpl_dir = out_dir / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    skipped = 0
    missing: list[str] = []
    for spec in TEMPLATES:
        src = task_root / spec["src"]
        if not src.is_file():
            missing.append(f"{spec['key']}: {src}")
            continue
        dest = tpl_dir / f"{spec['key']}.png"
        if dest.is_file() and dest.read_bytes() == src.read_bytes():
            skipped += 1
        else:
            shutil.copy2(src, dest)
            copied += 1
    manifest = build_manifest(out_dir, repo)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return copied, skipped, missing


def check_assets(out_dir: Path) -> list[str]:
    problems: list[str] = []
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        return [f"manifest missing: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    templates = manifest.get("templates") or {}
    if not templates:
        problems.append("manifest has no templates")
    for key, meta in templates.items():
        path = out_dir / meta["file"]
        if not path.is_file():
            problems.append(f"missing template file: {key} -> {path}")
            continue
        expected = meta.get("sha256")
        if expected and sha256_file(path) != expected:
            problems.append(f"sha256 mismatch: {key}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import BetterGI UI templates for the Lumine2 sidecar")
    parser.add_argument("--bettergi-repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="only verify an existing asset directory")
    args = parser.parse_args(argv)

    if args.check:
        problems = check_assets(args.out)
        if problems:
            print("CHECK FAILED:")
            for p in problems:
                print(" -", p)
            return 1
        print(f"OK: {args.out} templates verified")
        return 0

    copied, skipped, missing = import_assets(args.bettergi_repo, args.out)
    print(f"assets dir: {args.out}")
    print(f"copied: {copied}, unchanged: {skipped}, missing: {len(missing)}")
    for m in missing:
        print(" - missing:", m)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
