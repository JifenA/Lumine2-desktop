# -*- coding: utf-8 -*-
"""Offline state-machine tests for the stage-2 bag skills (M3/M4)."""

import contextlib
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lumine2_client.env.ui_skills import SkillCall, UiSkillRuntime
from tests.test_ui_skills import Clock, FakeGame, hit

PAGE_LABELS = {"material": "材料", "weapon": "武器"}
GRID = {"x0": 35, "sx": 55, "w": 45, "y0": 35, "sy": 58, "h": 56, "columns": 8, "rows": 5}
TAB_POINTS = {"bag_weapon_unchecked": (300, 30), "bag_material_unchecked": (250, 30)}
CLOSE_POINT = (600, 20)


def cell(row, col, name, count, *, count_ok=True, score=0.95, candidates=None, flags=None):
    x = GRID["x0"] + GRID["sx"] * col
    y = GRID["y0"] + GRID["sy"] * row
    return {
        "row": row,
        "col": col,
        "bbox": [x, y, x + GRID["w"], y + GRID["h"]],
        "name": name,
        "score": score,
        "recognizer": "item_onnx",
        "candidates": candidates if candidates is not None else (
            [{"name": name, "score": score}] if name else []),
        "quality_level": -1,
        "is_relic": False,
        "count": count if count_ok else None,
        "count_raw": str(count) if count_ok else "",
        "count_ok": bool(count_ok),
        "flags": list(flags if flags is not None else ([] if count_ok else ["count_unreadable"])),
    }


def make_screen(cells, offset_y=0.0):
    return {"offset_y": float(offset_y), "cells": cells}


def grid_page(prefix_rows=5, unreadable_rows=(), prefix="物品"):
    """Full 8-column rows 0..prefix_rows-1 with counts 10*(row+1)+col."""
    cells = []
    expected = {}
    for row in range(prefix_rows):
        for col in range(8):
            name = f"{prefix}{row + 1:02d}{col + 1:02d}"
            count = (row + 1) * 10 + col
            cells.append(cell(row, col, name, count, count_ok=(row not in unreadable_rows)))
            expected[name] = count
    return make_screen(cells), expected


class BagGame(FakeGame):
    def __init__(self, state="main", frame_size=(640, 360), clock=None):
        super().__init__(state, frame_size, clock)
        self.bag_page = "material" if state == "bag" else None
        self.detail_open = False
        self.moves = []
        self.scrolls = []
        self.on_scroll = None

    def ui_move_cursor(self, point, frame_size=None):
        self.moves.append((int(point[0]), int(point[1])))
        return {"frame_point": [int(point[0]), int(point[1])]}

    def ui_scroll(self, notches):
        self.scrolls.append(int(notches))
        if self.on_scroll is not None:
            self.on_scroll(int(notches), self)
        return {"notches": int(notches)}


class BagFakeRemote:
    CAPS = ["ui.locate", "ui.observe", "map.markers", "ui.click_template", "bag.scan_frame", "bag.meta"]

    def __init__(self, game, *, pages=None, meta=None, tabs=None, detail_texts=None,
                 capabilities=None):
        self.game = game
        self.pages = pages or {}
        self.meta = meta or {}
        self.tabs = {}
        for target, tab in (tabs or {}).items():
            if isinstance(tab, dict):
                point = tab["point"]
                self.tabs[target] = {"point": [int(point[0]), int(point[1])], "page": tab.get("page")}
            else:
                self.tabs[target] = {"point": [int(tab[0]), int(tab[1])],
                                     "page": target.replace("bag_", "").replace("_unchecked", "")}
        self.detail_texts = dict(detail_texts or {})
        self.capabilities = list(capabilities) if capabilities is not None else list(self.CAPS)
        self.screen_idx = 0
        self.calls = []
        self.scan_calls = []
        self.template_calls = []
        self.tab_fail_once = False
        self.fail_scan = False
        self.opened_detail = None
        game.on_click = self.handle_click
        game.on_press = self.handle_press
        game.on_scroll = self.handle_scroll

    def health(self):
        return {"ok": True, "capabilities": list(self.capabilities)}

    def _pages_for(self, page):
        return self.pages.get(page, [])

    def _current_screen(self):
        pages = self._pages_for(self.game.bag_page or "material")
        if not pages:
            return None
        index = min(max(self.screen_idx, 0), len(pages) - 1)
        return pages[index]

    def observe(self, frame, *, want=("state",), include_map=False, timeout=None):
        self.calls.append(("observe", tuple(want)))
        game = self.game
        state = game.state
        flags = {}
        bag_page = bag_label = None
        templates = []
        if state == "main":
            category, flags = "main", {"in_main_ui": True}
        elif state == "bag":
            category = "bag"
            bag_page = game.bag_page
            bag_label = PAGE_LABELS.get(bag_page, bag_page)
        elif state == "big_map":
            category = "big_map"
            if not game.panel_open:
                flags["closable"] = True
                templates = [hit("map_close_button", CLOSE_POINT)]
            else:
                category = "big_map"
        elif state == "menu":
            category, flags = "menu", {}
        else:
            category = state
        payload = {
            "ui": {"category": category, "flags": flags},
            "bag_page": bag_page,
            "bag_page_label": bag_label,
            "frame_size": list(game.frame_size),
            "templates": templates,
        }
        if "map" in want:
            payload["map"] = {"is_big_map": category == "big_map", "zoom_ratio": 0.5,
                              "zoom_slider_y": 540, "scale_level": None, "underground": False}
        if "texts" in want:
            texts = []
            if game.state == "bag" and game.detail_open and self.opened_detail:
                texts = [{"text": text, "score": 0.99} for text in self.opened_detail.get("texts", [])]
            payload["texts"] = texts
        return payload

    def click_template(self, frame, target, *, roi=None, timeout=None):
        self.template_calls.append(target)
        if self.tab_fail_once and target.startswith("bag_"):
            self.tab_fail_once = False
            return None
        if target == "page_close_white":
            return {"point": list(CLOSE_POINT), "bbox": [590, 10, 610, 30],
                    "frame_size": list(self.game.frame_size), "template": target, "score": 0.98}
        tab = self.tabs.get(target)
        if tab is None:
            return None
        x, y = tab["point"]
        return {"point": [x, y], "bbox": [x - 12, y - 10, x + 12, y + 10],
                "frame_size": list(self.game.frame_size), "template": target, "score": 0.96}

    def bag_meta(self, names, timeout=None):
        self.calls.append(("bag_meta", tuple(names)))
        items = []
        for raw in names:
            query = str(raw).strip()
            entry = self.meta.get(query)
            if entry is None:
                for value in self.meta.values():
                    if isinstance(value, dict) and value.get("matched_name") == query:
                        entry = value
                        break
            if entry is None:
                items.append({"name": query, "found": False, "matched_name": None, "page": None,
                              "page_label": None, "sort_order": None, "aliases": [query],
                              "is_ambiguous": False})
                continue
            if isinstance(entry, str):
                entry = {"matched_name": entry}
            item = {"name": query, "found": True, "matched_name": query, "page": "material",
                    "page_label": "材料", "sort_order": None, "aliases": [query],
                    "is_ambiguous": False}
            item.update(entry)
            items.append(item)
        return {"ok": True, "count": len(items), "items": items}

    def bag_scan_frame(self, frame, *, page="material", mode="auto", offset_y=None,
                       auto_align=False, include_debug=False, timeout=None):
        self.scan_calls.append({"page": page, "mode": mode, "offset_y": offset_y,
                                "auto_align": bool(auto_align)})
        if self.fail_scan:
            raise RuntimeError("sidecar bag scan failed")
        pages = self._pages_for(page)
        if not pages:
            return {"ok": True, "page": page, "page_label": PAGE_LABELS.get(page, page),
                    "frame_size": list(self.game.frame_size),
                    "grid": {"columns": 8, "rows_visible": 5, "offset_y": 0.0,
                             "offset_auto": bool(auto_align), "sy": 175.25},
                    "cells": [], "summary": {"cells": 0}, "ms": {"total": 1.0}}
        index = min(max(self.screen_idx, 0), len(pages) - 1)
        screen = pages[index]
        cells = [dict(item) for item in screen["cells"]]
        return {"ok": True, "page": page, "page_label": PAGE_LABELS.get(page, page),
                "frame_size": list(self.game.frame_size),
                "grid": {"columns": 8, "rows_visible": 5,
                         "offset_y": float(screen.get("offset_y", 0.0)),
                         "offset_auto": bool(auto_align), "sy": 175.25},
                "cells": cells, "summary": {"cells": len(cells)}, "ms": {"total": 1.0},
                "recognizer": {"mode": mode}}

    def handle_scroll(self, notches, game):
        if game.state != "bag":
            return
        pages = self._pages_for(game.bag_page or "material")
        if notches > 0:
            if self.screen_idx > 0:
                self.screen_idx = 0
                game.touch()
            return
        if notches < 0 and self.screen_idx < len(pages) - 1:
            self.screen_idx += 1
            game.touch()

    def handle_click(self, point, game):
        point = (int(point[0]), int(point[1]))
        if game.state == "big_map":
            if point == CLOSE_POINT:
                game.state = "main"
                game.panel_open = False
                game.touch()
            return
        if game.state != "bag":
            return
        for target, tab in self.tabs.items():
            if tuple(tab["point"]) == point:
                game.bag_page = tab.get("page") or game.bag_page
                game.detail_open = False
                self.opened_detail = None
                self.screen_idx = 0
                game.touch()
                return
        if point == CLOSE_POINT:
            game.state = "main"
            game.touch()
            return
        screen = self._current_screen()
        if screen:
            for item in screen["cells"]:
                x0, y0, x1, y1 = item["bbox"]
                if x0 <= point[0] <= x1 and y0 <= point[1] <= y1:
                    row, col = item["row"], item["col"]
                    texts = self.detail_texts.get((row, col))
                    if texts is None:
                        texts = self.detail_texts.get((game.bag_page, row, col))
                    if texts is None:
                        texts = [item["name"]] if item.get("name") else []
                    self.opened_detail = {"row": row, "col": col, "texts": list(texts)}
                    game.detail_open = True
                    game.touch()
                    return

    def handle_press(self, key, game):
        if key == "b" and game.state == "main":
            game.state = "bag"
            if not game.bag_page:
                game.bag_page = "material"
            game.detail_open = False
            self.opened_detail = None
            self.screen_idx = 0
            game.touch()
        elif key == "esc":
            if game.state == "bag" and game.detail_open:
                game.detail_open = False
                self.opened_detail = None
                game.touch()
            elif game.state in ("bag", "menu", "big_map", "prompt", "unknown"):
                game.state = "main"
                game.detail_open = False
                self.opened_detail = None
                game.touch()
        elif key == "m" and game.state == "main":
            game.state = "big_map"
            game.panel_open = False
            game.touch()


def make_bag_runtime(testcase, state="main", **remote_kwargs):
    clock = Clock()
    game = BagGame(state, clock=clock)
    remote = BagFakeRemote(game, **remote_kwargs)
    runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                             sleep=clock.sleep, clock=clock.monotonic)
    return game, remote, runtime


def single_screen_page(prefix="材料"):
    screen, expected = grid_page(prefix_rows=5, prefix=prefix)
    # Make one cell 铁块 with count 1047 and drop its generic name from expected.
    target_cell = cell(1, 6, "铁块", 1047)
    original_name = screen["cells"][1 * 8 + 6]["name"]
    expected.pop(original_name)
    screen["cells"][1 * 8 + 6] = target_cell
    expected["铁块"] = 1047
    return [screen], expected


def overlap_pages():
    """Screen 0: content rows 0..4 (row 4 counts unreadable); screen 1: rows 3..7 (row 7 partial)."""
    names = [[f"物品{r + 1:02d}{c + 1:02d}" for c in range(8)] for r in range(8)]
    counts = {(r, c): (r + 1) * 10 + c for r in range(8) for c in range(8)}
    screen0 = [cell(r, c, names[r][c], counts[(r, c)], count_ok=(r != 4))
               for r in range(5) for c in range(8)]
    screen1 = []
    for screen_row, content_row in ((0, 3), (1, 4), (2, 5), (3, 6), (4, 7)):
        for col in range(8):
            if content_row == 7 and col >= 2:
                continue
            screen1.append(cell(screen_row, col, names[content_row][col],
                                counts[(content_row, col)], count_ok=True))
    expected = {names[r][c]: counts[(r, c)] for r in range(8) for c in range(8)
                if not (r == 7 and c >= 2)}
    return [make_screen(screen0, 0.0), make_screen(screen1, -175.25)], expected


class BagScanSkillTests(unittest.TestCase):
    def test_scan_from_main_opens_bag_scans_and_summarizes(self):
        pages, expected = single_screen_page()
        game, remote, runtime = make_bag_runtime(self, "main", pages={"material": pages},
                                                 meta={"铁块": {"matched_name": "铁块", "page": "material"}})
        result = runtime.run(SkillCall("bag.scan", {"page": "材料"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(game.state, "bag")
        self.assertIn(("b", True), game.keys)
        self.assertTrue(game.moves, "hover cursor should be moved into the grid")
        self.assertTrue(any(0.25 < x / 640 < 0.45 and 0.4 < y / 360 < 0.65 for x, y in game.moves))
        self.assertEqual(result.data["page"], "material")
        self.assertEqual(result.data["page_label"], "材料")
        self.assertEqual(result.data["cells"], 40)
        self.assertEqual(result.data["named"], 40)
        self.assertEqual(result.data["count_ok"], 40)
        self.assertEqual(result.data["unique_items"], 40)
        self.assertEqual(result.data["total_count"], sum(expected.values()))
        self.assertEqual(result.data["screens"], 1)
        # Full 5-row screen: one probe scroll detects the bottom without changing the frame.
        self.assertEqual(result.data["scrolls"], 1)
        self.assertIn("材料页共 40 格（40 种）", result.summary)
        self.assertIn(f"可读数量合计 {sum(expected.values())} 个", result.summary)
        self.assertIn("铁块 1047", result.summary)
        self.assertEqual(remote.scan_calls[0]["page"], "material")
        # First screen is auto-aligned too: the live grid rests a few pixels off.
        self.assertTrue(remote.scan_calls[0]["auto_align"])
        self.assertEqual(remote.scan_calls[0]["mode"], "auto")

    def test_scan_marks_unreadable_counts(self):
        screen, expected = grid_page(prefix_rows=5, unreadable_rows=(4,))
        game, remote, runtime = make_bag_runtime(self, "main", pages={"material": [screen]})
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "ui_call"))
        self.assertTrue(result.ok)
        self.assertEqual(result.data["cells"], 40)
        self.assertEqual(result.data["count_ok"], 32)
        self.assertEqual(result.data["unreadable_counts"], 8)
        self.assertIn("8 格数量被遮挡未读出", result.summary)
        readable_total = sum(v for k, v in expected.items() if not k.startswith("物品05"))
        self.assertEqual(result.data["total_count"], readable_total)
        unreadable_items = [item for item in result.data["items"] if item["count"] is None]
        self.assertEqual(len(unreadable_items), 8)
        self.assertTrue(all(item["unreadable"] == 1 for item in unreadable_items))

    def test_scan_from_big_map_returns_main_first_then_opens_bag(self):
        screen, expected = grid_page(prefix_rows=5, prefix="材料")
        game, remote, runtime = make_bag_runtime(self, "big_map", pages={"material": [screen]})
        game.panel_open = False
        result = runtime.run(SkillCall("bag.scan", {"page": "材料"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertIn(CLOSE_POINT, game.clicks)
        self.assertIn(("b", True), game.keys)
        self.assertEqual(game.state, "bag")
        self.assertIn("材料页共 40 格", result.summary)

    def test_scan_switches_bag_page_via_template_click(self):
        material_screen, _ = grid_page(prefix_rows=2, prefix="材料")
        weapon_screen, weapon_expected = grid_page(prefix_rows=2, prefix="武器")
        game, remote, runtime = make_bag_runtime(
            self, "bag",
            pages={"material": [material_screen], "weapon": [weapon_screen]},
            tabs={"bag_weapon_unchecked": {"point": TAB_POINTS["bag_weapon_unchecked"], "page": "weapon"}},
        )
        game.bag_page = "weapon"  # start on weapon? force a real switch below
        game.bag_page = "material"
        remote.screen_idx = 0
        result = runtime.run(SkillCall("bag.scan", {"page": "武器"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(game.bag_page, "weapon")
        self.assertIn(TAB_POINTS["bag_weapon_unchecked"], game.clicks)
        self.assertIn("bag_weapon_unchecked", remote.template_calls)
        self.assertEqual(result.data["total_count"], sum(weapon_expected.values()))
        self.assertEqual(remote.scan_calls[0]["page"], "weapon")

    def test_scan_retries_page_tab_once_then_succeeds(self):
        material_screen, _ = grid_page(prefix_rows=1, prefix="材料")
        weapon_screen, _ = grid_page(prefix_rows=1, prefix="武器")
        game, remote, runtime = make_bag_runtime(
            self, "bag",
            pages={"material": [material_screen], "weapon": [weapon_screen]},
            tabs={"bag_weapon_unchecked": {"point": TAB_POINTS["bag_weapon_unchecked"], "page": "weapon"}},
        )
        remote.tab_fail_once = True
        result = runtime.run(SkillCall("bag.scan", {"page": "weapon"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(remote.template_calls.count("bag_weapon_unchecked"), 2)
        self.assertEqual(game.bag_page, "weapon")

    def test_scan_page_switch_failure_is_clean(self):
        material_screen, _ = grid_page(prefix_rows=1, prefix="材料")
        game, remote, runtime = make_bag_runtime(self, "bag", pages={"material": [material_screen]},
                                                 tabs={})
        result = runtime.run(SkillCall("bag.scan", {"page": "武器"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "page_switch_failed")
        self.assertIn("武器", result.summary)
        self.assertNotIn("武器", [s.get("to") for s in (result.data or {}).get("steps", [])])
        self.assertEqual(remote.scan_calls, [])

    def test_scan_rejects_unknown_page(self):
        game, remote, runtime = make_bag_runtime(self, "main")
        result = runtime.run(SkillCall("bag.scan", {"page": "不存在"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "unknown_page")
        self.assertEqual(game.keys, [])

    def test_scan_merges_two_screens_with_overlap_and_refreshes_counts(self):
        pages, expected = overlap_pages()
        game, remote, runtime = make_bag_runtime(self, "bag", pages={"material": pages})
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["screens"], 2)
        self.assertEqual(result.data["scrolls"], 1)
        self.assertEqual(result.data["cells"], 58)
        self.assertEqual(result.data["named"], 58)
        self.assertEqual(result.data["count_ok"], 58)
        self.assertEqual(result.data["unique_items"], 58)
        self.assertEqual(result.data["total_count"], sum(expected.values()))
        self.assertIn(f"材料页共 58 格（58 种）", result.summary)
        self.assertIn(f"可读数量合计 {sum(expected.values())} 个", result.summary)
        self.assertEqual(game.scrolls[0], 40)  # reset-to-top jump (~4 rows)
        self.assertEqual([value for value in game.scrolls if value < 0], [-20])
        self.assertTrue(remote.scan_calls[1]["auto_align"])

    def test_scan_dry_run_injects_no_input(self):
        pages, _ = single_screen_page()
        game, remote, runtime = make_bag_runtime(self, "main", pages={"material": pages})
        runtime.dry_run = True
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "intent"))
        self.assertTrue(result.ok)
        self.assertTrue(result.data["dry_run"])
        self.assertIn("演练", result.summary)
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.scrolls, [])
        self.assertEqual(remote.scan_calls, [])

    def test_scan_reports_remote_failure_cleanly(self):
        pages, _ = single_screen_page()
        game, remote, runtime = make_bag_runtime(self, "bag", pages={"material": pages})
        remote.fail_scan = True
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "remote_error")
        self.assertIn("bag scan failed", result.summary)

    def test_scan_without_bag_capabilities_is_unsupported(self):
        pages, _ = single_screen_page()
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": pages},
            capabilities=["ui.observe", "map.markers", "ui.click_template"])
        result = runtime.run(SkillCall("bag.scan", {}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "unsupported_capability")
        self.assertIn("sidecar", result.summary)

    def test_scan_majority_votes_counts_across_overlapping_screens(self):
        names = [[f"物品{r + 1:02d}{c + 1:02d}" for c in range(8)] for r in range(9)]
        counts = {(r, c): (r + 1) * 10 + c for r in range(9) for c in range(8)}

        def screen_for(base):
            cells = [cell(r, c, names[base + r][c], counts[(base + r, c)])
                     for r in range(5) for c in range(8)]
            return make_screen(cells, -175.25 * base)

        pages = [screen_for(0), screen_for(2), screen_for(4)]
        # Content row 4 appears on all three screens; inject OCR slips on two of them.
        pages[0]["cells"][4 * 8 + 0]["count"] = 3      # misread of 50
        pages[1]["cells"][2 * 8 + 0]["count"] = 50     # correct
        pages[2]["cells"][0 * 8 + 0]["count"] = 50     # correct -> majority 50
        pages[0]["cells"][4 * 8 + 1]["count"] = 51     # correct
        pages[1]["cells"][2 * 8 + 1]["count"] = 5      # misread of 51
        pages[2]["cells"][0 * 8 + 1]["count"] = 51     # correct -> majority 51
        game, remote, runtime = make_bag_runtime(self, "bag", pages={"material": pages})
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "ui_call"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["screens"], 3)
        self.assertEqual(result.data["cells"], 72)
        self.assertEqual(result.data["total_count"], sum(counts.values()))

    def test_scan_includes_readable_unnamed_cell_in_total(self):
        screen, expected = grid_page(prefix_rows=2, prefix="材料")
        screen["cells"][3] = cell(0, 3, None, 88, score=0.56,
                                  candidates=[{"name": "月落银", "score": 0.56}],
                                  flags=["low_confidence"])
        removed = expected.pop("材料0104")
        game, remote, runtime = make_bag_runtime(self, "bag", pages={"material": [screen]})
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "ui_call"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["named"], 15)
        self.assertEqual(result.data["low_confidence"], 1)
        self.assertEqual(result.data["cells"], 16)
        # The readable 88 belongs to the unnamed cell and stays in the total.
        self.assertEqual(result.data["total_count"], sum(expected.values()) + 88)
        self.assertIn("1 格名称置信度低（其中未命名格数量 88 已计入合计）", result.summary)

    def test_row_shift_helper_returns_none_without_overlap(self):
        from lumine2_client.env.bag_skills import _estimate_row_shift
        base = {r: {c: f"A{r}{c}" for c in range(8)} for r in range(5)}
        self.assertEqual(_estimate_row_shift(base, dict(base), 5), 0)
        shifted = {r: dict(base[r + 1]) for r in range(4)}
        self.assertEqual(_estimate_row_shift(base, shifted, 5), 1)
        disjoint = {r: {c: f"Z{r}{c}" for c in range(8)} for r in range(5)}
        self.assertIsNone(_estimate_row_shift(base, disjoint, 5))

    def test_scan_flags_continuity_loss_instead_of_corrupting_rows(self):
        first, _ = grid_page(prefix_rows=5, prefix="甲")
        second, _ = grid_page(prefix_rows=5, prefix="乙")  # no shared names at all
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": [make_screen(first["cells"], 0.0),
                                              make_screen(second["cells"], -350.0)]})
        result = runtime.run(SkillCall("bag.scan", {"page": "material"}, "ui_call"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "scroll_lost_track")
        self.assertIn("失去行对齐", result.summary)
        self.assertEqual(result.data["screens"], 1)
        self.assertEqual(result.data["cells"], 40)


class BagCountSkillTests(unittest.TestCase):
    def test_count_uses_metadata_page_and_sums_matching_cells(self):
        screen, _ = grid_page(prefix_rows=5, prefix="材料")
        # 铁块 appears in two cells -> counts must be summed once each (no scroll needed if both visible)
        screen["cells"][1 * 8 + 6] = cell(1, 6, "铁块", 1047)
        screen["cells"][3 * 8 + 0] = cell(3, 0, "铁块", 53)
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [screen]},
            meta={"铁块": {"matched_name": "铁块", "page": "material", "page_label": "材料",
                           "sort_order": 21}},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "铁块"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["matched_name"], "铁块")
        self.assertEqual(result.data["page"], "material")
        self.assertEqual(result.data["count"], 1100)
        self.assertEqual(len(result.data["cells"]), 2)
        self.assertIn("材料页：铁块 × 1100", result.summary)
        self.assertEqual(remote.calls[0], ("bag_meta", ("铁块",)))
        self.assertEqual(game.state, "bag")
        self.assertEqual(remote.scan_calls[0]["page"], "material")

    def test_count_resolves_alias_via_meta(self):
        screen, _ = grid_page(prefix_rows=2, prefix="材料")
        screen["cells"][7] = cell(0, 7, "白铁块", 537)
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [screen]},
            meta={"白铁": {"matched_name": "白铁块", "page": "material", "page_label": "材料"}},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "白铁"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["matched_name"], "白铁块")
        self.assertEqual(result.data["count"], 537)
        self.assertIn("白铁块 × 537", result.summary)

    def test_count_multi_screen_dedupes_overlap(self):
        pages, _ = overlap_pages()
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": pages},
            meta={"物品0407": {"matched_name": "物品0407", "page": "material", "page_label": "材料"},
                  "物品0503": {"matched_name": "物品0503", "page": "material", "page_label": "材料"}},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "物品0407"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        # Row 4 index 3 (1-based) col 7: count 46, seen on both screens -> must count once.
        self.assertEqual(result.data["count"], 46)
        self.assertEqual(len(result.data["cells"]), 1)
        self.assertEqual(result.data["cells"][0]["row"], 4)
        self.assertEqual(result.data["cells"][0]["col"], 7)
        self.assertEqual(result.data["screens"], 2)
        # Row 5 (unreadable on screen 0) becomes readable on the overlapping screen 1.
        result2 = runtime.run(SkillCall("bag.count", {"target": "物品0503"}, "intent"))
        self.assertTrue(result2.ok, result2.summary)
        self.assertEqual(result2.data["count"], 52)
        self.assertEqual(result2.data["cells"][0]["row"], 5)
        self.assertEqual(result2.data["cells"][0]["col"], 3)

    def test_count_verifies_low_confidence_cell_on_earlier_screen(self):
        pages, _ = overlap_pages()
        target = "物品0201"  # content row 2 col 1: only on screen 0
        pages[0]["cells"][1 * 8 + 0] = cell(
            1, 0, None, 90, score=0.58,
            candidates=[{"name": target, "score": 0.58}],
            flags=["low_confidence"],
        )
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": pages},
            meta={target: {"matched_name": target, "page": "material", "page_label": "材料"}},
            detail_texts={(1, 0): [target, "材料"]},
        )
        result = runtime.run(SkillCall("bag.count", {"target": target}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["count"], 90)
        self.assertEqual(result.data["low_confidence_checks"], 1)
        self.assertIn(("esc", True), game.keys)
        # The scan ended on screen 2; verification scrolled back to screen 1.
        self.assertIn(40, game.scrolls)

    def test_count_unknown_item_without_page_returns_metadata_error(self):
        game, remote, runtime = make_bag_runtime(self, "main", pages={}, meta={})
        result = runtime.run(SkillCall("bag.count", {"target": "不存在的物品"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "item_not_in_metadata")
        self.assertIn("不存在的物品", result.summary)
        self.assertEqual(game.keys, [])

    def test_count_item_not_on_page(self):
        screen, _ = grid_page(prefix_rows=2, prefix="材料")
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": [screen]},
            meta={"白铁块": {"matched_name": "白铁块", "page": "material", "page_label": "材料"}},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "白铁块"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "item_not_found")
        self.assertIn("未找到", result.summary)
        self.assertEqual(result.data["scanned_cells"], 16)
        self.assertEqual(result.data["search_scope"], "材料页")

    def test_count_verifies_low_confidence_cell_via_detail_ocr(self):
        screen, _ = grid_page(prefix_rows=2, prefix="材料")
        low_cell = cell(
            0, 3, None, 88, score=0.71,
            candidates=[{"name": "铁块", "score": 0.71}, {"name": "白铁块", "score": 0.63}],
            flags=["low_confidence"],
        )
        screen["cells"][3] = low_cell
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [screen]},
            meta={"铁块": {"matched_name": "铁块", "page": "material", "page_label": "材料"}},
            detail_texts={(0, 3): ["铁块", "材料"]},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "铁块"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["count"], 88)
        self.assertEqual(result.data["low_confidence_checks"], 1)
        self.assertEqual(result.data["cells"][0]["score"], 0.71)
        x0, y0, x1, y1 = low_cell["bbox"]
        self.assertIn(((x0 + x1) // 2, (y0 + y1) // 2), game.clicks)
        self.assertIn(("esc", True), game.keys)
        self.assertEqual(game.state, "bag")
        self.assertFalse(game.detail_open)
        self.assertTrue(game.clicks)

    def test_count_rejects_low_confidence_cell_when_detail_differs(self):
        screen, _ = grid_page(prefix_rows=2, prefix="材料")
        screen["cells"][3] = cell(
            0, 3, None, 88, score=0.71,
            candidates=[{"name": "铁块", "score": 0.71}, {"name": "白铁块", "score": 0.63}],
            flags=["low_confidence"],
        )
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [screen]},
            meta={"铁块": {"matched_name": "铁块", "page": "material", "page_label": "材料"}},
            detail_texts={(0, 3): ["白铁块", "材料"]},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "铁块"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "item_not_found")
        self.assertEqual(result.data["low_confidence_checks"], 1)

    def test_count_unreadable_count_is_reported_not_guessed(self):
        cells = [cell(0, 0, "铁块", 0, count_ok=False)]
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": [make_screen(cells)]},
            meta={"铁块": {"matched_name": "铁块", "page": "material", "page_label": "材料"}},
        )
        result = runtime.run(SkillCall("bag.count", {"target": "铁块"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "count_unreadable")
        self.assertIn("铁块", result.summary)
        self.assertIn("第 1 行第 1 列", result.summary)
        self.assertEqual(result.data["cells"][0]["count"], None)

    def test_count_requires_target(self):
        game, remote, runtime = make_bag_runtime(self, "main")
        result = runtime.run(SkillCall("bag.count", {}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "missing_target")


class BagFindSkillTests(unittest.TestCase):
    def setUp(self):
        self.screen, _ = grid_page(prefix_rows=2, prefix="材料")
        self.target_cell = cell(0, 2, "北陆弓原胚", 3)
        self.screen["cells"][2] = self.target_cell
        self.meta = {"北陆弓原胚": {"matched_name": "北陆弓原胚", "page": "material",
                                    "page_label": "材料", "sort_order": 7}}

    def test_find_returns_location_count_and_bbox(self):
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [self.screen]}, meta=self.meta)
        result = runtime.run(SkillCall("bag.find", {"target": "北陆弓原胚"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.data["page"], "material")
        self.assertEqual(result.data["cells"][0]["row"], 1)
        self.assertEqual(result.data["cells"][0]["col"], 3)
        self.assertEqual(result.data["cells"][0]["count"], 3)
        self.assertEqual(result.data["cells"][0]["bbox"], self.target_cell["bbox"])
        self.assertIn("「北陆弓原胚」在材料页第 1 行第 3 列", result.summary)
        self.assertIn("数量 3", result.summary)
        self.assertEqual(game.clicks, [])
        self.assertNotIn("clicked", result.data)

    def test_find_click_opens_detail_panel(self):
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [self.screen]}, meta=self.meta,
            detail_texts={(0, 2): ["北陆弓原胚", "材料", "武器原胚"]})
        result = runtime.run(SkillCall("bag.find", {"target": "北陆弓原胚", "click": True}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertTrue(result.data["clicked"])
        self.assertIn("北陆弓原胚", result.data["detail_texts"])
        self.assertIn("已打开详情", result.summary)
        x0, y0, x1, y1 = self.target_cell["bbox"]
        self.assertIn(((x0 + x1) // 2, (y0 + y1) // 2), game.clicks)
        self.assertTrue(game.detail_open)

    def test_find_click_on_earlier_screen_navigates_back(self):
        pages, _ = overlap_pages()
        target = "物品0201"
        pages[0]["cells"][1 * 8 + 0] = cell(1, 0, target, 3)
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": pages},
            meta={target: {"matched_name": target, "page": "material", "page_label": "材料"}},
            detail_texts={(1, 0): [target, "材料"]},
        )
        result = runtime.run(SkillCall("bag.find", {"target": target, "click": True}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertTrue(result.data["clicked"])
        self.assertIn(target, result.data["detail_texts"])
        self.assertIn(40, game.scrolls)

    def test_find_not_found(self):
        game, remote, runtime = make_bag_runtime(
            self, "bag", pages={"material": [self.screen]},
            meta={"不存在物品": {"matched_name": "不存在物品", "page": "material", "page_label": "材料"}})
        result = runtime.run(SkillCall("bag.find", {"target": "不存在物品"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "item_not_found")
        self.assertEqual(result.data["scanned_cells"], 16)

    def test_find_dry_run(self):
        game, remote, runtime = make_bag_runtime(
            self, "main", pages={"material": [self.screen]}, meta=self.meta)
        runtime.dry_run = True
        result = runtime.run(SkillCall("bag.find", {"target": "北陆弓原胚", "click": True}, "intent"))
        self.assertTrue(result.ok)
        self.assertTrue(result.data["dry_run"])
        self.assertEqual(game.clicks, [])
        self.assertEqual(remote.scan_calls, [])


class BagSkillDispatchTests(unittest.TestCase):
    def test_catalog_lists_bag_tools_and_unknown_skill_hints_them(self):
        from lumine2_client.env.ui_skills import TOOL_CATALOG
        for tool in ("bag.scan", "bag.count", "bag.find"):
            self.assertIn(tool, TOOL_CATALOG)

    def test_remote_error_on_scan_is_clean(self):
        game, remote, runtime = make_bag_runtime(self, "main")
        result = runtime.run(SkillCall("bag.count", {"target": "铁块"}, "intent"))
        self.assertFalse(result.ok)
        # meta not found first -> metadata error before any input
        self.assertEqual(result.error, "item_not_in_metadata")


class BagLoopEndToEndTests(unittest.TestCase):
    def _run_loop(self, game, remote, model, instruction, max_steps):
        from lumine2_client import run
        args = SimpleNamespace(instruction=instruction, max_steps=max_steps,
                               handoff_release_keys=frozenset(), handoff_hold_keys=frozenset())
        output = io.StringIO()
        env = {"LUMINE_UI_TOOLS": "1", "LUMINE_UI_DRY_RUN": "0",
               "LUMINE_UI_CLICK": "1", "LUMINE_UI_URL": "http://fake:8010"}
        stdout = io.StringIO()
        with patch.dict(os.environ, env), \
                patch("lumine2_client.env.ui_remote.RemoteUiClient", return_value=remote):
            with contextlib.redirect_stdout(stdout):
                run.run_loop(game, model, args, output, system_prompt="SYSTEM")
        rows = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
        return stdout.getvalue(), rows

    @staticmethod
    def _loop_game_class():
        from tests.test_ui_tools_loop import LoopGame

        class BagLoopGame(LoopGame):
            def __init__(self, state="main"):
                super().__init__(state)
                self.bag_page = "material" if state == "bag" else None
                self.detail_open = False
                self.moves = []
                self.scrolls = []
                self.on_scroll = None

            ui_move_cursor = BagGame.ui_move_cursor
            ui_scroll = BagGame.ui_scroll

        return BagLoopGame

    def test_instruction_routes_bag_count_and_feeds_tool_result(self):
        from tests.test_ui_tools_loop import FakeModelClient, user_parts

        game = self._loop_game_class()("main")
        pages, expected = single_screen_page()
        remote = BagFakeRemote(
            game, pages={"material": pages},
            meta={"铁块": {"matched_name": "铁块", "page": "material", "page_label": "材料"}},
        )
        model = FakeModelClient(["根据工具结果，背包里铁块有 1047 个。"])
        stdout, rows = self._run_loop(game, remote, model, "背包里铁块有多少", 1)
        self.assertEqual(len(model.requests), 1)
        request = model.requests[0]
        parts = user_parts(request)
        self.assertEqual([part["type"] for part in parts], ["image_url", "text"])
        text = parts[1]["text"]
        self.assertIn('<tool_result name="bag.count" ok="true">', text)
        self.assertIn("材料页：铁块 × 1047", text)
        self.assertIn("以此为准", text)
        self.assertEqual(request["options"], {"observation_index": 0})
        self.assertIn("bag.scan", model.requests[0]["messages"][0]["content"])
        self.assertIn("界面技能工具", model.requests[0]["messages"][0]["content"])
        self.assertTrue(rows)

    def test_thought_ui_call_runs_bag_find_and_feeds_result(self):
        from tests.test_ui_tools_loop import FakeModelClient, user_parts

        game = self._loop_game_class()("main")
        screen, _ = grid_page(prefix_rows=2, prefix="材料")
        screen["cells"][2] = cell(0, 2, "北陆弓原胚", 3)
        remote = BagFakeRemote(
            game, pages={"material": [screen]},
            meta={"北陆弓原胚": {"matched_name": "北陆弓原胚", "page": "material", "page_label": "材料"}},
        )
        model = FakeModelClient([
            '先查一下位置。<ui_call name="bag.find">{"target":"北陆弓原胚"}</ui_call>',
            "它在第 1 行第 3 列。",
        ])
        stdout, rows = self._run_loop(game, remote, model, "我想知道北陆弓原胚的位置", 2)
        self.assertEqual(len(model.requests), 2)
        second_text = user_parts(model.requests[1])[1]["text"]
        self.assertIn('<tool_result name="bag.find" ok="true">', second_text)
        self.assertIn("北陆弓原胚", second_text)
        self.assertIn("第 1 行第 3 列", second_text)
        self.assertIn("bag.find", rows[0].get("ui_skill_calls", [{}])[0].get("name", ""))


if __name__ == "__main__":
    unittest.main()
