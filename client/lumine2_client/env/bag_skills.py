# -*- coding: utf-8 -*-
"""Deterministic bag skills for stage 2 (M3/M4): ``bag.scan``, ``bag.count``, ``bag.find``.

The runtime only names a goal (``bag.count(target="铁块")``); this module
opens the bag, switches to the right page tab (template click), hovers the
grid, scrolls and scans with the sidecar's ``/bag/scan_frame`` + ``/bag/meta``
endpoints, verifies low-confidence cells through the item detail panel, and
returns a compact client-precomputed summary for the model.

Merging scrolled screens: each screen's cells are aligned by comparing row
name signatures with the previous screen (the row shift ``k``), so content
rows stay stable even when the grid scrolls by fractions of a row.
"""
from __future__ import annotations

from difflib import SequenceMatcher

from lumine2_client.env.ui_skills import CATEGORY_LABELS, SkillError, SkillResult
from lumine2_client.env.ui_targeting import frame_change

BAG_CAPABILITIES = ("bag.scan_frame", "bag.meta")
SCROLL_NOTCHES_DEFAULT = 6
MAX_SCREENS_DEFAULT = 4
MAX_SCREENS_CAP = 8
MAX_SCROLL_ATTEMPTS = 4
LOW_CONFIDENCE_MIN_SCORE = 0.60

PAGE_LABELS = {
    "weapon": "武器",
    "artifact": "圣遗物",
    "characterdevelopmentitem": "养成道具",
    "food": "食物",
    "material": "材料",
    "gadget": "小道具",
    "quest": "任务",
    "preciousitem": "贵重物品",
    "furnishing": "摆设",
}
PAGE_ALIASES: dict[str, str] = {}
for _page, _label in PAGE_LABELS.items():
    PAGE_ALIASES[_page] = _page
    PAGE_ALIASES[_label] = _page
PAGE_ALIASES.update({
    "materials": "material",
    "weapons": "weapon",
    "artifacts": "artifact",
    "foods": "food",
    "gadgets": "gadget",
    "quests": "quest",
    "preciousitems": "preciousitem",
    "贵重道具": "preciousitem",
    "furnishings": "furnishing",
})
VALID_PAGES_TEXT = "材料/武器/圣遗物/养成道具/食物/小道具/任务/贵重物品/摆设"


def normalize_page(value):
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    return PAGE_ALIASES.get(text)


def page_label(page) -> str:
    if not page:
        return "背包"
    return PAGE_LABELS.get(page, str(page))


def _arg_int(args: dict, key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(args.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(int(value), high))


def _normalize_name_text(text) -> str:
    return "".join(ch for ch in str(text or "").strip().casefold()
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _same_name(target: str, candidate: str) -> bool:
    """Exact item-name equality (after stripping spacing/punctuation)."""
    a = _normalize_name_text(target)
    b = _normalize_name_text(candidate)
    return bool(a) and a == b


def _detail_matches(target: str, ocr_text: str) -> bool:
    """Detail-panel title check: exact match or a close OCR spelling (>= 0.85).

    Deliberately stricter than ``name_matches``: "铁块" must not verify against
    the different item "白铁块" just because one name contains the other.
    """
    a = _normalize_name_text(target)
    b = _normalize_name_text(ocr_text)
    if not a or not b:
        return False
    if a == b:
        return True
    return SequenceMatcher(None, a, b).ratio() >= 0.85


def _require_bag_caps(runtime):
    remote = runtime.remote
    for method in ("bag_scan_frame", "bag_meta"):
        if remote is None or not hasattr(remote, method):
            raise SkillError(
                "unsupported_capability",
                "sidecar 不支持背包扫描接口 /bag/scan_frame 或 /bag/meta",
                hints=["升级并重启 8010 sidecar，或关闭 LUMINE_UI_TOOLS 回退旧模式"],
            )
    health_fn = getattr(remote, "health", None)
    if callable(health_fn):
        try:
            health = health_fn()
        except Exception:  # noqa: BLE001 - capability probe is best effort
            health = None
        if isinstance(health, dict) and health.get("capabilities") is not None:
            have = {str(cap) for cap in (health.get("capabilities") or [])}
            missing = [cap for cap in BAG_CAPABILITIES if cap not in have]
            if missing:
                raise SkillError(
                    "unsupported_capability",
                    f"sidecar 缺少背包能力：{', '.join(missing)}",
                    hints=["升级并重启 8010 sidecar，或关闭 LUMINE_UI_TOOLS 回退旧模式"],
                )
    return remote


def _dry_run_preview(runtime, tool: str, page: str, extra: dict | None = None) -> SkillResult:
    label = page_label(page)
    data = {"dry_run": True, "page": page, "page_label": label}
    if extra:
        data.update(extra)
    return SkillResult(
        True, tool,
        f"演练：将打开背包「{label}」页，悬停网格并扫描（最多 {extra.get('max_screens', MAX_SCREENS_DEFAULT) if extra else MAX_SCREENS_DEFAULT} 屏，不注入输入）",
        data=data,
    )


def _ensure_bag_page(runtime, page: str, steps: list[dict]):
    """Open the bag (B from main / close overlays first) and select ``page``."""
    frame = runtime.capture()
    obs = runtime.observe(frame, want=("state", "templates", "buttons"))
    category = runtime._category(obs)
    if category != "bag":
        if category != "main":
            steps.append({"action": "return_main", "from": category})
            back = runtime._skill_ui_return_main({})
            if back.data and isinstance(back.data.get("steps"), list):
                steps.extend(back.data["steps"])
            if not back.ok:
                raise SkillError("return_main_failed", f"无法关闭当前界面回到主界面：{back.summary}",
                                 hints=back.next_hints or ["先调用 ui.observe 查看当前界面"])
            frame = runtime.capture()
            obs = runtime.observe(frame, want=("state", "templates", "buttons"))
            category = runtime._category(obs)
        if category == "main":
            steps.append({"action": "key:b", "reason": "open_bag"})
            runtime.press("b")
            runtime.wait(0.8)
            frame, obs = runtime._wait_for_category(("bag",), timeout=2.5)
            category = runtime._category(obs)
        if category != "bag":
            raise SkillError(
                "ui_state_unknown",
                f"无法打开背包（当前：{CATEGORY_LABELS.get(category, category)}）",
                hints=["确认游戏窗口在前台且没有阻塞对话；可先调用 ui.observe 查看当前界面"],
            )
    current = obs.get("bag_page")
    if page and current != page:
        label = page_label(page)
        plan = None
        for attempt in range(2):
            try:
                plan = runtime.find_template_plan(frame, f"bag_{page}_unchecked")
            except SkillError:
                plan = None
            if plan is not None:
                break
            if attempt == 0:
                runtime.wait(0.25)
                frame = runtime.capture()
        if plan is None:
            raise SkillError(
                "page_switch_failed",
                f"未找到「{label}」页签的可点击图标（当前页：{obs.get('bag_page_label') or current or '未知'}）",
                hints=["确认已重新导入模板（tools/import_bettergi_assets.py）且当前在背包界面；可先手动切到目标页"],
            )
        frame_size = runtime._frame_size(frame, obs)
        point = [int(plan["point"][0]), int(plan["point"][1])]
        steps.append({"action": "click_template", "template": plan.get("template") or f"bag_{page}_unchecked",
                      "point": point, "reason": "switch_bag_page", "to": page})
        runtime.click_point(point, frame_size=frame_size, bbox=plan.get("bbox"), reference=frame)
        runtime.wait(0.5)
        frame = runtime.capture()
        obs = runtime.observe(frame, want=("state", "templates"))
        now_page = obs.get("bag_page")
        if runtime._category(obs) != "bag" or (now_page and now_page != page):
            raise SkillError(
                "page_switch_failed",
                f"点击「{label}」页签后当前页为「{obs.get('bag_page_label') or now_page or '未知'}」",
                hints=["确认背包页签未被遮挡后重试"],
            )
    return frame, obs


def _hover_grid(runtime, frame, obs):
    """Move the cursor into the grid so the bottom gradient stops covering counts."""
    size = runtime._frame_size(frame, obs)
    point = (int(round(size[0] * 0.33)), int(round(size[1] * 0.52)))
    try:
        runtime.move_cursor(point, frame_size=size)
    except SkillError:
        return False
    runtime.wait(0.2)
    return True


def _row_names(cells: list[dict]) -> dict[int, dict[int, str]]:
    names: dict[int, dict[int, str]] = {}
    for cell in cells:
        name = cell.get("name")
        if not name:
            continue
        row = int(cell.get("row", 0))
        col = int(cell.get("col", 0))
        names.setdefault(row, {})[col] = str(name)
    return names


def _estimate_row_shift(prev_names: dict[int, dict[int, str]], new_names: dict[int, dict[int, str]],
                        rows: int) -> int:
    """Rows scrolled up between two screens (0 = same rows, 1 = shifted one row...)."""
    best_k, best_matches, best_compared = 0, 0, 0
    for k in range(0, max(1, rows)):
        matches = compared = 0
        for row in range(0, rows - k):
            prev_row = prev_names.get(row + k) or {}
            new_row = new_names.get(row) or {}
            for col, name in new_row.items():
                prev_name = prev_row.get(col)
                if prev_name is None:
                    continue
                compared += 1
                if prev_name == name:
                    matches += 1
        ratio = (matches / compared) if compared else 0.0
        if compared >= 2 and ratio >= 0.75 and matches > best_matches:
            best_k, best_matches, best_compared = k, matches, compared
    if best_matches < 2:
        return 0
    return best_k


def _last_row_full(cells: list[dict], rows_visible: int, columns: int) -> bool:
    if not cells:
        return False
    max_row = max(int(cell.get("row", 0)) for cell in cells)
    if max_row < rows_visible - 1:
        return False
    count = sum(1 for cell in cells if int(cell.get("row", 0)) == max_row)
    return count >= columns


def _frame_unchanged(before, after) -> bool:
    change = frame_change(before, after)
    if change is None:
        return True
    return change.get("changed_fraction", 1.0) < 0.004 and change.get("mean_abs", 1.0) < 0.5


def _scroll_to_top(runtime, frame, steps: list[dict], scroll_notches: int):
    """Wheel up until the grid stops moving so content rows always start from page top."""
    for attempt in range(MAX_SCROLL_ATTEMPTS):
        runtime._check_deadline()
        runtime.scroll(int(scroll_notches))
        runtime.wait(0.45)
        next_frame = runtime.capture()
        unchanged = _frame_unchanged(frame, next_frame)
        steps.append({"action": "scroll_to_top", "notches": int(scroll_notches),
                      "attempt": attempt + 1, "reached_top": bool(unchanged)})
        frame = next_frame
        if unchanged:
            break
    return frame


def _scan_bag_page(runtime, page: str, *, mode: str = "auto", max_screens: int = MAX_SCREENS_DEFAULT,
                   scroll_notches: int = SCROLL_NOTCHES_DEFAULT, steps: list[dict] | None = None) -> dict:
    """Scan the current bag page across scrolled screens and merge cells by content row."""
    steps = steps if steps is not None else []
    merged: dict[tuple[int, int], dict] = {}
    screens_detail: list[dict] = []
    scrolls = 0

    def add_screen(cells: list[dict], new_base: int, screen_index: int, rows_visible: int) -> int:
        added = 0
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            row = int(cell.get("row", 0))
            col = int(cell.get("col", 0))
            key = (new_base + row, col)
            item = dict(cell)
            item["row"] = new_base + row
            item["screen"] = screen_index
            existing = merged.get(key)
            if existing is None:
                merged[key] = item
                added += 1
                continue
            # Overlapping row seen again after scrolling: refresh bbox/position and
            # fill in names/counts that were unreadable on the earlier screen.
            existing["bbox"] = item.get("bbox", existing.get("bbox"))
            existing["screen"] = screen_index
            if not existing.get("name") and item.get("name"):
                for field in ("name", "score", "recognizer", "candidates", "quality_level",
                              "is_relic", "star"):
                    if field in item:
                        existing[field] = item[field]
                existing["flags"] = [flag for flag in (item.get("flags") or [])
                                     if flag != "low_confidence"]
            if (not existing.get("count_ok")) and item.get("count_ok"):
                existing["count"] = item.get("count")
                existing["count_raw"] = item.get("count_raw")
                existing["count_ok"] = True
                existing.pop("count_reason", None)
                existing["flags"] = [flag for flag in (existing.get("flags") or [])
                                     if flag != "count_unreadable"]
        return added

    # Reset to the top of the page so content row numbering is stable across runs.
    frame = runtime.capture()
    frame = _scroll_to_top(runtime, frame, steps, scroll_notches)
    # First screen (known grid offset 0).
    resp = runtime._call_remote("bag_scan_frame", frame, page=page, mode=mode, auto_align=False)
    grid = resp.get("grid") if isinstance(resp.get("grid"), dict) else {}
    rows_visible = int(grid.get("rows_visible") or 5)
    columns = int(grid.get("columns") or 8)
    cells = [cell for cell in (resp.get("cells") or []) if isinstance(cell, dict)]
    add_screen(cells, 0, 0, rows_visible)
    screens_detail.append({"screen": 1, "offset_y": grid.get("offset_y"), "cells": len(cells),
                           "row_shift": 0, "new_cells": len(merged)})
    base = 0
    prev_names = _row_names(cells)
    prev_frame = frame
    screens = 1
    attempts_without_gain = 0

    while (screens < max_screens and attempts_without_gain < MAX_SCROLL_ATTEMPTS
           and _last_row_full(cells, rows_visible, columns)):
        runtime._check_deadline()
        runtime.scroll(-int(scroll_notches))
        scrolls += 1
        runtime.wait(0.55)
        frame = runtime.capture()
        if _frame_unchanged(prev_frame, frame):
            steps.append({"action": "scroll", "notches": -int(scroll_notches), "reason": "reached_bottom"})
            break
        resp = runtime._call_remote("bag_scan_frame", frame, page=page, mode=mode, auto_align=True)
        grid = resp.get("grid") if isinstance(resp.get("grid"), dict) else {}
        cells = [cell for cell in (resp.get("cells") or []) if isinstance(cell, dict)]
        screens += 1
        new_names = _row_names(cells)
        shift = _estimate_row_shift(prev_names, new_names, rows_visible)
        new_base = base + shift
        added = add_screen(cells, new_base, screens - 1, rows_visible)
        screens_detail.append({"screen": screens, "offset_y": grid.get("offset_y"),
                               "cells": len(cells), "row_shift": shift, "new_cells": added})
        steps.append({"action": "scroll", "notches": -int(scroll_notches), "screen": screens,
                      "offset_y": grid.get("offset_y"), "row_shift": shift, "new_cells": added})
        base = new_base
        prev_names = new_names
        prev_frame = frame
        if added > 0:
            attempts_without_gain = 0
        else:
            attempts_without_gain += 1
        if shift > 0 and not _last_row_full(cells, rows_visible, columns):
            break

    final_visible = {(base + int(cell.get("row", 0)), int(cell.get("col", 0))) for cell in cells}
    merged_cells = [merged[key] for key in sorted(merged)]
    return {
        "cells": merged_cells,
        "grid": grid,
        "screens": screens,
        "scrolls": scrolls,
        "screens_detail": screens_detail,
        "final_frame": frame,
        "final_visible": final_visible,
    }


def _lookup_meta(runtime, target: str) -> dict | None:
    resp = runtime._call_remote("bag_meta", [target])
    items = resp.get("items") if isinstance(resp, dict) else None
    if isinstance(items, list) and items and isinstance(items[0], dict):
        return items[0]
    return None


def _aggregate_items(cells: list[dict]) -> dict:
    buckets: dict[str, dict] = {}
    named_cells = count_ok_cells = low_confidence = 0
    for cell in cells:
        name = cell.get("name")
        if not name:
            low_confidence += 1
            continue
        named_cells += 1
        entry = buckets.setdefault(name, {"name": name, "count": 0, "cells": 0,
                                          "readable": 0, "unreadable": 0})
        entry["cells"] += 1
        if cell.get("count_ok") and cell.get("count") is not None:
            count_ok_cells += 1
            entry["readable"] += 1
            entry["count"] += int(cell["count"])
        else:
            entry["unreadable"] += 1
    items = []
    for entry in buckets.values():
        items.append({
            "name": entry["name"],
            "count": entry["count"] if entry["readable"] else None,
            "cells": entry["cells"],
            "unreadable": entry["unreadable"],
        })
    items.sort(key=lambda item: (-(item["count"] if item["count"] is not None else -1), item["name"]))
    total_readable = sum(item["count"] for item in items if item["count"] is not None)
    return {
        "cells": len(cells),
        "named_cells": named_cells,
        "count_ok_cells": count_ok_cells,
        "unreadable_counts": named_cells - count_ok_cells,
        "low_confidence": low_confidence,
        "items": items,
        "total_readable": total_readable,
    }


def _scan_summary_text(label: str, agg: dict, page_total_cells: int) -> str:
    parts = [f"{label}页共 {page_total_cells} 格（{len(agg['items'])} 种）",
             f"可读数量合计 {agg['total_readable']} 个"]
    top = [item for item in agg["items"] if item["count"] is not None][:4]
    if top:
        parts.append("数量最多：" + "、".join(f"{item['name']} {item['count']}" for item in top))
    if agg["unreadable_counts"]:
        parts.append(f"{agg['unreadable_counts']} 格数量被遮挡未读出")
    if agg["low_confidence"]:
        parts.append(f"{agg['low_confidence']} 格名称置信度低")
    return "；".join(parts)


def _detail_verify(runtime, frame, frame_size, cell: dict, canonical: str, steps: list[dict]) -> bool:
    """Click a cell and confirm the item name through the detail panel's OCR texts."""
    bbox = cell.get("bbox") or [0, 0, 0, 0]
    point = [int((bbox[0] + bbox[2]) // 2), int((bbox[1] + bbox[3]) // 2)]
    steps.append({"action": "click_cell_detail", "point": point, "candidate": canonical})
    runtime.click_point(point, frame_size=frame_size, bbox=bbox, reference=frame)
    runtime.wait(0.65)
    frame2 = runtime.capture()
    obs = runtime.observe(frame2, want=("state", "texts"))
    texts = []
    for entry in (obs.get("texts") or []):
        if isinstance(entry, dict):
            texts.append(str(entry.get("text") or ""))
        elif isinstance(entry, str):
            texts.append(entry)
    verified = any(_detail_matches(canonical, text) for text in texts if text.strip())
    steps.append({"action": "detail_ocr", "texts": texts[:6], "verified": bool(verified)})
    runtime.press("esc")
    runtime.wait(0.45)
    return verified


def _candidate_cells(cells: list[dict], canonical: str, *, verify: bool = False,
                     min_score: float = LOW_CONFIDENCE_MIN_SCORE) -> tuple[list[dict], list[dict]]:
    """Exact-name cells plus low-confidence candidate cells (to verify via detail OCR)."""
    matched = [cell for cell in cells if cell.get("name") and _same_name(canonical, cell["name"])]
    candidates = []
    if verify:
        for cell in cells:
            if cell.get("name"):
                continue
            for cand in (cell.get("candidates") or []):
                if not isinstance(cand, dict):
                    continue
                if _same_name(canonical, cand.get("name")) and float(cand.get("score", -1)) >= min_score:
                    candidates.append(cell)
                    break
    return matched, candidates


def _cell_location(cell: dict) -> str:
    return f"第 {int(cell.get('row', 0)) + 1} 行第 {int(cell.get('col', 0)) + 1} 列"


def _cell_brief(cell: dict) -> dict:
    return {
        "row": int(cell.get("row", 0)) + 1,
        "col": int(cell.get("col", 0)) + 1,
        "name": cell.get("name"),
        "count": cell.get("count") if cell.get("count_ok") else None,
        "count_ok": bool(cell.get("count_ok")),
        "score": cell.get("score"),
        "bbox": cell.get("bbox"),
    }


def _resolve_page_for_target(runtime, args: dict, target: str):
    page_arg = args.get("page")
    explicit = normalize_page(page_arg) if page_arg else None
    if page_arg and explicit is None:
        raise SkillError("unknown_page", f"未知背包页：{page_arg}",
                         hints=[f"可用页名：{VALID_PAGES_TEXT}"])
    meta = _lookup_meta(runtime, target)
    meta_page = normalize_page(meta.get("page")) if meta and meta.get("found") else None
    page = meta_page or explicit
    canonical = meta.get("matched_name") if meta and meta.get("found") and meta.get("matched_name") else target
    return page, canonical, meta


# ── bag.scan ──────────────────────────────────────────────────────────────


def _bag_scan(runtime, tool: str, args: dict) -> SkillResult:
    page_arg = args.get("page")
    page = normalize_page(page_arg) if page_arg else None
    if page_arg and page is None:
        return SkillResult(False, tool, f"未知背包页：{page_arg}", error="unknown_page",
                           next_hints=[f"可用页名：{VALID_PAGES_TEXT}"])
    page = page or "material"
    mode = str(args.get("mode") or "auto")
    max_screens = _arg_int(args, "max_screens", _arg_int(args, "max_pages", MAX_SCREENS_DEFAULT, 1, MAX_SCREENS_CAP),
                           1, MAX_SCREENS_CAP)
    scroll_notches = _arg_int(args, "scroll_notches", SCROLL_NOTCHES_DEFAULT, 1, 12)
    if runtime.dry_run:
        return _dry_run_preview(runtime, tool, page, {"max_screens": max_screens})
    steps: list[dict] = []
    try:
        frame, obs = _ensure_bag_page(runtime, page, steps)
        _hover_grid(runtime, frame, obs)
        scan = _scan_bag_page(runtime, page, mode=mode, max_screens=max_screens,
                              scroll_notches=scroll_notches, steps=steps)
    except SkillError as exc:
        return SkillResult(False, tool, exc.message, error=exc.code, next_hints=list(exc.hints),
                           data={"page": page, "page_label": page_label(page), "steps": steps})
    cells = scan["cells"]
    if not cells:
        return SkillResult(False, tool, f"未在背包「{page_label(page)}」页识别到物品（画面可能未停留在背包页）",
                           error="bag_scan_empty", data={"page": page, "steps": steps},
                           next_hints=["调用 ui.observe 确认当前界面，或检查 LUMINE_UI_DRY_RUN/焦点状态"])
    agg = _aggregate_items(cells)
    label = page_label(page)
    summary = _scan_summary_text(label, agg, agg["cells"])
    data = {
        "page": page,
        "page_label": label,
        "cells": agg["cells"],
        "named": agg["named_cells"],
        "count_ok": agg["count_ok_cells"],
        "unreadable_counts": agg["unreadable_counts"],
        "low_confidence": agg["low_confidence"],
        "total_count": agg["total_readable"],
        "unique_items": len(agg["items"]),
        "items": agg["items"][:40],
        "screens": scan["screens"],
        "scrolls": scan["scrolls"],
    }
    if len(agg["items"]) > 40:
        data["items_truncated"] = len(agg["items"]) - 40
    return SkillResult(True, tool, summary, data=data)


# ── bag.count ─────────────────────────────────────────────────────────────


def _bag_count(runtime, tool: str, args: dict) -> SkillResult:
    target = str(args.get("target") or "").strip()
    if not target:
        return SkillResult(False, tool, "缺少目标物品名 target", error="missing_target",
                           next_hints=['调用示例：<ui_call name="bag.count">{"target":"铁块"}</ui_call>'])
    mode = str(args.get("mode") or "auto")
    max_screens = _arg_int(args, "max_screens", _arg_int(args, "max_pages", 6, 1, MAX_SCREENS_CAP),
                           1, MAX_SCREENS_CAP)
    scroll_notches = _arg_int(args, "scroll_notches", SCROLL_NOTCHES_DEFAULT, 1, 12)
    verify = bool(args.get("verify_low_confidence", True))
    steps: list[dict] = []
    try:
        page, canonical, meta = _resolve_page_for_target(runtime, args, target)
        if page is None:
            return SkillResult(
                False, tool, f"未在物品元数据中收录「{target}」，无法确定其所在背包页",
                error="item_not_in_metadata",
                data={"target": target, "found_meta": bool(meta and meta.get("found"))},
                next_hints=[f"确认物品名称，或指定 page 参数（{VALID_PAGES_TEXT}）后重试"],
            )
        label = page_label(page)
        if runtime.dry_run:
            preview = _dry_run_preview(runtime, tool, page, {"target": target, "matched_name": canonical})
            preview.data.update({"page": page, "page_label": label, "matched_name": canonical})
            return preview
        frame, obs = _ensure_bag_page(runtime, page, steps)
        _hover_grid(runtime, frame, obs)
        scan = _scan_bag_page(runtime, page, mode=mode, max_screens=max_screens,
                              scroll_notches=scroll_notches, steps=steps)
        cells = scan["cells"]
        frame_size = runtime._frame_size(scan["final_frame"])
        matched, low_candidates = _candidate_cells(cells, canonical, verify=verify)
        checks = 0
        for cell in low_candidates:
            key = (int(cell.get("row", 0)), int(cell.get("col", 0)))
            if key not in scan["final_visible"]:
                continue
            checks += 1
            if _detail_verify(runtime, scan["final_frame"], frame_size, cell, canonical, steps):
                verified = dict(cell)
                verified["name"] = canonical
                verified["flags"] = [flag for flag in (cell.get("flags") or []) if flag != "low_confidence"]
                matched.append(verified)
    except SkillError as exc:
        return SkillResult(False, tool, exc.message, error=exc.code, next_hints=list(exc.hints),
                           data={"target": target, "steps": steps})
    label = page_label(page)
    scanned = len(cells)
    if not matched:
        return SkillResult(
            False, tool, f"在{label}页（扫描 {scanned} 格）中未找到「{target}」",
            error="item_not_found",
            data={"target": target, "matched_name": canonical, "page": page, "page_label": label,
                  "scanned_cells": scanned, "screens": scan["screens"],
                  "low_confidence_checks": checks, "search_scope": f"{label}页", "steps": steps},
            next_hints=["确认物品名称是否正确，或先用 bag.scan 查看该页全部物品"],
        )
    readable = [cell for cell in matched if cell.get("count_ok") and cell.get("count") is not None]
    unreadable = len(matched) - len(readable)
    if not readable:
        return SkillResult(
            False, tool,
            f"找到了「{canonical}」（{label}页 {_cell_location(matched[0])}），但数量被遮挡或无法读出",
            error="count_unreadable",
            data={"target": target, "matched_name": canonical, "page": page, "page_label": label,
                  "cells": [_cell_brief(cell) for cell in matched], "scanned_cells": scanned,
                  "screens": scan["screens"], "low_confidence_checks": checks, "steps": steps},
            next_hints=["让鼠标悬停在物品网格上或滚动一下背包后重试"],
        )
    total = sum(int(cell["count"]) for cell in readable)
    location = ""
    if len(matched) == 1:
        location = f"，{_cell_location(matched[0])}"
    extra = f"（{len(matched)} 格" + (f"，{unreadable} 格数量未读出" if unreadable else "") + "）" if len(matched) > 1 or unreadable else ""
    summary = f"{label}页：{canonical} × {total}{location}{extra}"
    data = {
        "target": target,
        "matched_name": canonical,
        "page": page,
        "page_label": label,
        "count": total,
        "cells": [_cell_brief(cell) for cell in matched],
        "scanned_cells": scanned,
        "screens": scan["screens"],
        "low_confidence_checks": checks,
    }
    return SkillResult(True, tool, summary, data=data)


# ── bag.find ──────────────────────────────────────────────────────────────


def _bag_find(runtime, tool: str, args: dict) -> SkillResult:
    target = str(args.get("target") or "").strip()
    if not target:
        return SkillResult(False, tool, "缺少目标物品名 target", error="missing_target",
                           next_hints=['调用示例：<ui_call name="bag.find">{"target":"北陆弓原胚"}</ui_call>'])
    mode = str(args.get("mode") or "auto")
    max_screens = _arg_int(args, "max_screens", _arg_int(args, "max_pages", 6, 1, MAX_SCREENS_CAP),
                           1, MAX_SCREENS_CAP)
    scroll_notches = _arg_int(args, "scroll_notches", SCROLL_NOTCHES_DEFAULT, 1, 12)
    click = bool(args.get("click", False))
    verify = bool(args.get("verify_low_confidence", True))
    if runtime.dry_run:
        return _dry_run_preview(runtime, tool, normalize_page(args.get("page")) or "material",
                                {"target": target, "max_screens": max_screens})
    steps: list[dict] = []
    try:
        page, canonical, meta = _resolve_page_for_target(runtime, args, target)
        if page is None:
            return SkillResult(
                False, tool, f"未在物品元数据中收录「{target}」，无法确定其所在背包页",
                error="item_not_in_metadata",
                data={"target": target, "found_meta": bool(meta and meta.get("found"))},
                next_hints=[f"确认物品名称，或指定 page 参数（{VALID_PAGES_TEXT}）后重试"],
            )
        label = page_label(page)
        if runtime.dry_run:
            preview = _dry_run_preview(runtime, tool, page, {"target": target, "matched_name": canonical})
            preview.data.update({"page": page, "page_label": label, "matched_name": canonical})
            return preview
        frame, obs = _ensure_bag_page(runtime, page, steps)
        _hover_grid(runtime, frame, obs)
        scan = _scan_bag_page(runtime, page, mode=mode, max_screens=max_screens,
                              scroll_notches=scroll_notches, steps=steps)
        cells = scan["cells"]
        frame_size = runtime._frame_size(scan["final_frame"])
        matched, low_candidates = _candidate_cells(cells, canonical, verify=verify)
        checks = 0
        for cell in low_candidates:
            key = (int(cell.get("row", 0)), int(cell.get("col", 0)))
            if key not in scan["final_visible"]:
                continue
            checks += 1
            if _detail_verify(runtime, scan["final_frame"], frame_size, cell, canonical, steps):
                verified = dict(cell)
                verified["name"] = canonical
                matched.append(verified)
    except SkillError as exc:
        return SkillResult(False, tool, exc.message, error=exc.code, next_hints=list(exc.hints),
                           data={"target": target, "steps": steps})
    label = page_label(page)
    scanned = len(cells)
    if not matched:
        return SkillResult(
            False, tool, f"在{label}页（扫描 {scanned} 格）中未找到「{target}」",
            error="item_not_found",
            data={"target": target, "matched_name": canonical, "page": page, "page_label": label,
                  "scanned_cells": scanned, "screens": scan["screens"],
                  "low_confidence_checks": checks, "search_scope": f"{label}页", "steps": steps},
            next_hints=["确认物品名称是否正确，或先用 bag.scan 查看该页全部物品"],
        )
    first = matched[0]
    count_text = ""
    if first.get("count_ok") and first.get("count") is not None:
        count_text = f"，数量 {first['count']}"
    more = f"（共 {len(matched)} 格）" if len(matched) > 1 else ""
    summary = f"「{canonical}」在{label}页{_cell_location(first)}{more}{count_text}"
    data = {
        "target": target,
        "matched_name": canonical,
        "page": page,
        "page_label": label,
        "cells": [_cell_brief(cell) for cell in matched],
        "scanned_cells": scanned,
        "screens": scan["screens"],
        "low_confidence_checks": checks,
    }
    if click:
        key = (int(first.get("row", 0)), int(first.get("col", 0)))
        if key in scan["final_visible"]:
            bbox = first.get("bbox") or [0, 0, 0, 0]
            point = [int((bbox[0] + bbox[2]) // 2), int((bbox[1] + bbox[3]) // 2)]
            steps.append({"action": "click_cell_detail", "point": point})
            runtime.click_point(point, frame_size=frame_size, bbox=bbox, reference=scan["final_frame"])
            runtime.wait(0.6)
            frame2 = runtime.capture()
            obs2 = runtime.observe(frame2, want=("state", "texts"))
            texts = []
            for entry in (obs2.get("texts") or []):
                if isinstance(entry, dict) and entry.get("text"):
                    texts.append(str(entry["text"]))
                elif isinstance(entry, str):
                    texts.append(entry)
            data["clicked"] = True
            data["detail_texts"] = texts[:8]
            summary += "；已打开详情"
        else:
            data["clicked"] = False
            data["click_reason"] = "not_on_current_screen"
            summary += "；目标不在当前屏，未点击详情"
    return SkillResult(True, tool, summary, data=data)


def run_bag_skill(runtime, tool: str, args: dict) -> SkillResult:
    """Entry point used by :class:`UiSkillRuntime` for the bag.* skills."""
    args = dict(args or {})
    _require_bag_caps(runtime)
    if tool == "bag.scan":
        return _bag_scan(runtime, tool, args)
    if tool == "bag.count":
        return _bag_count(runtime, tool, args)
    if tool == "bag.find":
        return _bag_find(runtime, tool, args)
    return SkillResult(False, tool, f"未知工具：{tool}", error="unknown_skill")


__all__ = [
    "BAG_CAPABILITIES", "PAGE_LABELS", "normalize_page", "page_label", "run_bag_skill",
]
