"""Offline tests for the stage-3 M0/M1 map skills (map.position / map.travel + fallback)."""

import math
import unittest

from lumine2_client.env.ui_skills import SkillCall, UiSkillRuntime
from tests.test_ui_skills import Clock, FakeGame, FakeRemote, markers_around_center, panel

# point table modelled on BetterGI tp.json entries used by the map skills
POINTS = [
    {"id": 1757, "type": "Goddess", "name": "七天神像-冰", "country": "至冬",
     "areas": ["古兽冰原", "凝露镇"], "x": 7842.39, "y": 7607.96,
     "tran_x": 7840.712, "tran_y": 7592.543},
    {"id": 2198, "type": "TeleportWaypoint", "name": "传送锚点", "country": "至冬",
     "areas": ["古兽冰原", "凝露镇"], "x": 7668.392, "y": 7721.667,
     "tran_x": 7677.619, "tran_y": 7726.933},
    {"id": 3, "type": "Goddess", "name": "七天神像-风", "country": "蒙德",
     "areas": ["苍风高地"], "x": -575.6, "y": 1859.34,
     "tran_x": -578.4, "tran_y": 1853.9},
    {"id": 116, "type": "TeleportWaypoint", "name": "传送锚点", "country": "璃月",
     "areas": ["地中之盐"], "x": 600.0, "y": 1500.0, "tran_x": 603.0, "tran_y": 1502.0},
]
POINT_KIND = {
    "statue": {"Goddess"}, "statue_of_the_seven": {"Goddess"}, "神像": {"Goddess"},
    "waypoint": {"TeleportWaypoint"}, "teleport_waypoint": {"TeleportWaypoint"},
    "domain": {"OneTimeDomain", "BlessDomain", "TrounceDomain", "MasteryDomain", "ForgeryDomain"},
}


def _norm(text):
    return "".join(ch for ch in str(text or "").casefold() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


class MapGame(FakeGame):
    """Fake game: main UI <-> big map with zoom, pan (drag), pins and a detail panel."""

    def __init__(self, state="main", clock=None, frame_size=(640, 360)):
        super().__init__(state, clock=clock, frame_size=frame_size)
        self.player = (-876.0, 2277.6)  # 蒙德 (matches the saved live fixture's view centre)
        self.view_center = self.player
        self.zoom_ratio = 0.345
        self.scrolls = []
        self.drags = []
        self.cursor_moves = []
        self.pan_factor = 1.12  # measured live: drag of D px pans the map by ~0.81*D px (plus inertia)
        self.dark = False       # unexplored starry-fog view: SIFT cannot locate (needs hint)
        self.pin_clickable = True
        self.pin_world = None
        self.panel_content = None
        self.panel = None
        self.confirm_point = (500, 300)
        self.close_point = (600, 26)
        self.landing = None
        self.marker_pin = False        # a player-placed pin sits on/near the anchor
        self.pin_marker = None         # world coords of that custom pin (None = on the anchor)
        self.marker_palette = False    # the 「标记」 palette is open
        self.chooser_rows = None       # overlapping icons show a vertical option list
        self.chooser_open = False

    # -- geometry -----------------------------------------------------------
    def scale(self):
        """image256 px per screen px (matches live measurements: scale ~ 0.75 * ratio)."""
        ratio = min(max(self.zoom_ratio, 0.0), 1.0)
        return max(0.05, 0.75 * ratio)

    def center_image(self):
        return (4096.0 - self.view_center[0] / 4.0, 3072.0 - self.view_center[1] / 4.0)

    def world_to_screen(self, wx, wy):
        ix, iy = 4096.0 - wx / 4.0, 3072.0 - wy / 4.0
        cx, cy = self.center_image()
        s = self.scale()
        w, h = self.frame_size
        return (w / 2.0 + (ix - cx) / s, h / 2.0 + (iy - cy) / s)

    # -- UI hooks -----------------------------------------------------------
    def _set_key(self, key, pressed):
        self.keys.append((key, pressed))
        if pressed:
            if key == "m" and self.state == "main":
                self.state = "big_map"
                self.panel_open = False
                self.panel = None
                self.view_center = self.player  # map opens centred on the player
                self.touch()
            elif key == "esc" and self.state == "big_map" and self.marker_palette:
                self.marker_palette = False
                self.touch()
            elif key == "esc" and self.state in ("big_map", "bag", "menu"):
                if self.state == "big_map" and self.panel_open:
                    self.panel_open = False
                    self.panel = None
                else:
                    self.state = "main"
                self.touch()
        return True

    def ui_click(self, point, *, frame_size=(1920, 1080), hold_ms=45, settle_ms=60,
                 bbox=None, reference=None):
        if not self.focused:
            raise RuntimeError("Game focus changed during the action")
        point = (int(point[0]), int(point[1]))
        self.clicks.append(point)
        if self.state == "big_map":
            if self.marker_palette:
                pass  # clicks on the palette are not used by map.travel
            elif self.chooser_open:
                for row in (self.chooser_rows or []):
                    b = row["bbox"]
                    if b[0] <= point[0] <= b[2] and b[1] <= point[1] <= b[3]:
                        self.chooser_open = False
                        self.chooser_rows = None
                        self.panel_open = True
                        self.panel = self.panel_content
                        break
            elif not self.panel_open:
                if self.pin_world is not None and self.pin_clickable:
                    px, py = self.world_to_screen(*self.pin_world)
                    dx, dy = abs(px - point[0]), abs(py - point[1])
                    if self.marker_pin:
                        # the custom pin has a fixed ~28 px hit radius on screen;
                        # zooming in separates it from the anchor icon
                        if self.pin_marker is not None:
                            mx, my = self.world_to_screen(*self.pin_marker)
                            d_pin = max(abs(mx - point[0]), abs(my - point[1]))
                        else:
                            d_pin = max(dx, dy)
                        if d_pin <= 28:
                            self.marker_palette = True
                        elif max(dx, dy) <= 34:
                            self.panel_open = True
                            self.panel = self.panel_content
                    elif dx <= 12 and dy <= 14:
                        if self.chooser_rows:
                            self.chooser_open = True
                        else:
                            self.panel_open = True
                            self.panel = self.panel_content
                    elif dx <= 30 and dy <= 30:
                        self.panel_open = True
                        self.panel = self.panel_content
            else:
                if point == self.close_point:
                    self.panel_open = False
                    self.panel = None
                elif point == self.confirm_point:
                    self.panel_open = False
                    self.panel = None
                    self.state = "main"
                    if self.pin_world is not None:
                        self.player = self.landing or self.pin_world
        self.touch()
        return {"frame_point": list(point)}

    def ui_move_cursor(self, point, frame_size=None):
        self.cursor_moves.append((int(point[0]), int(point[1])))
        return {"frame_point": list(point)}

    def ui_scroll(self, notches):
        # live calibration: one wheel notch changes the slider ratio by ~0.0117 and
        # positive notches zoom IN (ratio decreases)
        value = int(notches)
        self.scrolls.append(value)
        self.zoom_ratio = min(1.0, max(0.0, self.zoom_ratio - 0.0117 * value))
        self.touch()
        return {"notches": value}

    def ui_drag(self, start, end, frame_size=None):
        if self.state != "big_map":
            return {"skipped": True, "reason": "not_big_map"}
        dx, dy = float(end[0]) - float(start[0]), float(end[1]) - float(start[1])
        self.drags.append((tuple(int(v) for v in start), tuple(int(v) for v in end)))
        s = self.scale()
        cx, cy = self.center_image()
        cx -= dx * self.pan_factor * s
        cy -= dy * self.pan_factor * s
        self.view_center = ((4096.0 - cx) * 4.0, (3072.0 - cy) * 4.0)
        self.touch()
        return {"frame_point": [int(end[0]), int(end[1])]}


class MapRemote(FakeRemote):
    CAPS = ["ui.locate", "ui.observe", "map.markers", "ui.click_template",
            "map.position", "map.points", "map.plan_route"]

    def __init__(self, game, *, points=None, position=None, markers=None,
                 templates=None, fail_plan=False):
        super().__init__(game, markers=markers or [], templates=templates or {})
        self.points = list(POINTS if points is None else points)
        self.position = position if position is not None else None  # None -> game.player
        self.plan_calls = 0
        self.position_calls = 0
        self.points_calls = []
        self.fail_plan = fail_plan

    # -- observe: report the dynamic zoom ratio ------------------------------
    def observe(self, frame, *, want=("state",), include_map=False, timeout=None):
        payload = super().observe(frame, want=want, include_map=include_map, timeout=timeout)
        if isinstance(payload.get("map"), dict):
            payload["map"]["zoom_ratio"] = (round(self.game.zoom_ratio, 4)
                                            if self.game.state == "big_map" else None)
        if isinstance(payload.get("panel"), dict) and self.game.panel is not None:
            payload["panel"] = self.game.panel
        return payload

    def _state_payload(self, want):
        payload = super()._state_payload(want)
        game = self.game
        if game.state == "big_map" and game.marker_palette:
            # custom-pin palette covers the map close button and shows OCR text
            payload["ui"]["flags"] = {"in_big_map": True}
            if "panel" in want:
                payload["panel"] = panel(None, None)
            if "texts" in want:
                payload["texts"] = [
                    {"text": "标记（点击更改标记名称）", "bbox": [1330, 8, 1900, 40]},
                    {"text": "总标记87/350", "bbox": [1330, 900, 1500, 930]},
                    {"text": "确认", "bbox": [1620, 1010, 1700, 1040]},
                ]
        elif game.state == "big_map" and game.chooser_open:
            payload["ui"]["flags"] = {"in_big_map": True}
            if "panel" in want:
                payload["panel"] = panel(None, None)
            if "texts" in want:
                payload["texts"] = [{"text": r["text"], "bbox": r["bbox"]} for r in (game.chooser_rows or [])]
        elif "panel" in want and game.state == "big_map" and game.panel_open and game.panel:
            payload["panel"] = game.panel
        return payload

    def map_points(self, *, query=None, kind=None, region=None, near=None, radius=None,
                   limit=None, timeout=None):
        self.points_calls.append({"query": query, "kind": kind, "near": near, "radius": radius})
        if near is not None:
            radius = float(radius if radius is not None else 300.0)
            found = []
            for point in self.points:
                d = min(math.hypot(point["x"] - near[0], point["y"] - near[1]),
                        math.hypot(point["tran_x"] - near[0], point["tran_y"] - near[1]))
                if d <= radius:
                    found.append({**point, "distance": round(d, 1)})
            found.sort(key=lambda item: item["distance"])
            return {"ok": True, "points": found[: int(limit or 5)]}
        allowed = None
        if kind is not None:
            token = kind[0] if isinstance(kind, (list, tuple)) else kind
            allowed = POINT_KIND.get(str(token).strip().lower()) or POINT_KIND.get(str(token))
        rn = _norm(region)
        q = _norm(query)
        found = []
        for point in self.points:
            if allowed is not None and point["type"] not in allowed:
                continue
            fields = [point["name"], *point["areas"], point["country"]]
            norm_fields = [_norm(f) for f in fields]
            if rn and not any(rn in f or f in rn for f in norm_fields if f):
                continue
            if q:
                score = 0.0
                for f in norm_fields:
                    if not f:
                        continue
                    if q == f:
                        score = max(score, 1.0)
                    elif len(q) >= 2 and (q in f or f in q):
                        score = max(score, 0.95)
                if score <= 0:
                    continue
            else:
                score = 0.5
            found.append({**point, "score": score})
        found.sort(key=lambda item: -item["score"])
        return {"ok": True, "points": found[: int(limit or 8)]}

    def map_position(self, frame, *, previous=None, timeout=None):
        self.position_calls += 1
        if self.game.state != "main":
            return {"ok": True, "position": None}
        pos = self.position if self.position is not None else self.game.player
        if pos is None:
            return {"ok": True, "position": None}
        return {"ok": True, "position": {"x": float(pos[0]), "y": float(pos[1]),
                                         "inliers": 24, "confidence": 0.6, "scale": 0.42}}

    def map_plan_route(self, frame, target, *, max_drag=None, hint=None, timeout=None):
        self.plan_calls += 1
        if self.fail_plan:
            return {"ok": True, "located": False, "reason": "big_map_locate_failed"}
        game = self.game
        if game.state != "big_map":
            return {"ok": True, "located": False}
        w, h = game.frame_size
        if game.dark and self.plan_calls > 1:
            # after the first (anchoring) plan the view is fully dark: SIFT-only fails
            if not isinstance(hint, dict):
                return {"ok": True, "located": False, "reason": "big_map_locate_failed"}
            cx_img, cy_img = float(hint["center_image"][0]), float(hint["center_image"][1])
            scale = float(hint["scale"])
            ix, iy = 4096.0 - float(target["x"]) / 4.0, 3072.0 - float(target["y"]) / 4.0
            sx = w / 2.0 + (ix - cx_img) / scale
            sy = h / 2.0 + (iy - cy_img) / scale
            via = "hint"
        else:
            sx, sy = game.world_to_screen(float(target["x"]), float(target["y"]))
            via = "sift"
        mx0, my0, mx1, my1 = w * 360 / 1920, h * 120 / 1080, w * 1560 / 1920, h * 960 / 1080
        in_view = mx0 <= sx <= mx1 and my0 <= sy <= my1
        cx, cy = w / 2.0, h / 2.0
        tol_x, tol_y = 170 * w / 1920, 130 * h / 1080
        centered = abs(sx - cx) <= tol_x and abs(sy - cy) <= tol_y
        limit = float(max_drag) if max_drag else min(w, h) * 450 / 1080
        vx, vy = cx - sx, cy - sy
        dist = math.hypot(vx, vy)
        if dist > limit and dist > 1e-6:
            vx *= limit / dist
            vy *= limit / dist
        dx0, dy0, dx1, dy1 = w * 150 / 1920, h * 110 / 1080, w * 1750 / 1920, h * 985 / 1080
        hx, hy = abs(vx) / 2.0, abs(vy) / 2.0
        fx = min(max(cx - vx / 2.0, dx0 + hx), dx1 - hx)
        fy = min(max(cy - vy / 2.0, dy0 + hy), dy1 - hy)
        view = {
            "center_world": [round(game.view_center[0], 2), round(game.view_center[1], 2)],
            "center_image": [round(game.center_image()[0], 2), round(game.center_image()[1], 2)],
            "scale": round(game.scale(), 5),
        }
        return {
            "ok": True, "located": True, "located_via": via, "view": view,
            "screen": [round(sx, 1), round(sy, 1)],
            "in_view": bool(in_view), "centered": bool(centered),
            "screen_offset": [round(sx - cx, 1), round(sy - cy, 1)],
            "action": "click" if in_view else "drag",
            "drag": {"from": [fx, fy], "to": [fx + vx, fy + vy], "dx": round(vx, 1),
                     "dy": round(vy, 1), "distance": round(dist, 1), "clamped": dist > limit},
        }


def make_map_runtime(testcase, state="main", *, remote_kwargs=None, dry_run=False,
                     skill_timeout=240.0):
    clock = Clock()
    game = MapGame(state, clock=clock)
    remote = MapRemote(game, **(remote_kwargs or {}))
    runtime = UiSkillRuntime(game, remote, dry_run=dry_run, logger=lambda *a, **k: None,
                             sleep=clock.sleep, clock=clock.monotonic,
                             skill_timeout=skill_timeout)
    testcase.addCleanup(lambda: None)
    return game, remote, runtime


class MapPositionTests(unittest.TestCase):
    def test_reports_position_and_nearest_point(self):
        game, remote, runtime = make_map_runtime(self, "main")
        game.player = (7841.0, 7596.0)
        result = runtime.run(SkillCall("map.position", {}, "cli"))
        self.assertTrue(result.ok, result.summary)
        self.assertIn("当前位置", result.summary)
        self.assertIn("七天神像-冰", result.summary)
        pos = result.data["position"]
        self.assertAlmostEqual(pos["x"], 7841.0, delta=1.0)
        self.assertAlmostEqual(pos["y"], 7596.0, delta=1.0)
        self.assertEqual(result.data["nearest"][0]["id"], 1757)
        self.assertEqual(remote.position_calls, 1)

    def test_not_found_returns_error_after_retry(self):
        game, remote, runtime = make_map_runtime(self, "menu", remote_kwargs={"position": None})
        # state menu -> map_position returns None both times
        result = runtime.run(SkillCall("map.position", {}, "cli"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "position_not_found")
        self.assertEqual(remote.position_calls, 2)

    def test_position_requires_capability(self):
        clock = Clock()
        game = MapGame("main", clock=clock)
        remote = FakeRemote(game)  # stage-1 caps only
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic)
        result = runtime.run(SkillCall("map.position", {}, "cli"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "unsupported_capability")


class MapTravelTests(unittest.TestCase):
    def _nlz_game(self, **kwargs):
        game, remote, runtime = make_map_runtime(self, "main", **kwargs)
        # player stands in 蒙德; the 凝露镇 statue is far away in 至冬
        game.player = (-876.0, 2277.6)
        game.pin_world = (7842.39, 7607.96)
        game.panel_content = panel("七天神像-冰", "至冬凝露镇", confirm_point=(500, 300),
                                   close_point=(600, 26))
        game.landing = (7840.712, 7592.543)
        return game, remote, runtime

    def test_far_target_zooms_pans_clicks_and_verifies(self):
        game, remote, runtime = self._nlz_game()
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 30}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertIn("已传送到 七天神像-冰", result.summary)
        self.assertIn("位置校验通过", result.summary)
        self.assertTrue(result.data["verified"])
        self.assertGreaterEqual(result.data["drags"], 1)
        self.assertEqual(result.data["final_category"], "main")
        self.assertEqual(game.state, "main")
        # travelled via the big map: zoomed out for panning, back in before the click
        self.assertIn(("m", True), game.keys)
        self.assertTrue(any(n > 0 for n in game.scrolls))
        self.assertTrue(any(n < 0 for n in game.scrolls))
        self.assertGreaterEqual(len(game.drags), 1)
        # panel confirm was clicked
        self.assertIn((500, 300), game.clicks)
        # final zoom is the click zoom (~0.335) not the pan zoom
        self.assertAlmostEqual(game.zoom_ratio, 0.33, delta=0.04)
        # verification polled /map/position at the landing spot
        self.assertGreaterEqual(remote.position_calls, 1)
        self.assertAlmostEqual(result.data["distance"], 0.0, delta=20.0)
        actions = [step.get("action") for step in result.data["steps"]]
        self.assertIn("drag", actions)
        self.assertIn("click_pin", actions)
        self.assertIn("confirm_teleport", actions)
        self.assertIn("verify_position", actions)

    def test_marker_pin_palette_zooms_in_separates_and_succeeds(self):
        # A custom pin sits 26 px left of the anchor at click zoom (ratio 0.33):
        # the first click hits the pin palette -> ESC -> map.travel zooms in a
        # step, the pin and anchor separate to ~30 px, the next click opens the
        # real anchor panel and the teleport goes through.
        game, remote, runtime = self._nlz_game()
        game.marker_pin = True
        game.pin_world = (7842.39, 7607.96)
        game.pin_marker = (7842.39 + 26.0 * 0.75 * 0.33 * 4.0, 7607.96)
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 30}, "intent"))
        self.assertTrue(result.ok, result.summary)
        actions = [step.get("action") for step in result.data["steps"]]
        self.assertIn("close_marker_panel", actions)
        self.assertIn("zoom_in_for_pin", actions)
        self.assertIn(("esc", True), game.keys)          # palette cancelled with ESC
        self.assertIn((500, 300), game.clicks)           # teleport confirmed
        self.assertLess(game.zoom_ratio, 0.30)           # zoomed in after the palette
        self.assertEqual(game.state, "main")

    def test_marker_pin_everywhere_reports_pin_panel_blocked(self):
        game, remote, runtime = self._nlz_game()
        game.marker_pin = True
        # every offset still hits the player's pin
        orig_click = game.ui_click
        def blocked(point, **kwargs):
            if game.state == "big_map" and not game.panel_open:
                game.marker_palette = True
                game.clicks.append((int(point[0]), int(point[1])))
                return {"frame_point": list(point)}
            return orig_click(point, **kwargs)
        game.ui_click = blocked
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 30}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "pin_panel_blocked")
        self.assertNotIn((500, 300), game.clicks)       # never confirmed a teleport
        self.assertFalse(game.marker_palette)           # palette cleaned up

    def test_overlapping_icons_chooser_picks_the_statue_row(self):
        game, remote, runtime = self._nlz_game()
        # 640x360 fake frame: the option list is a vertical column of rows
        game.chooser_rows = [
            {"text": "传送锚点", "bbox": [300, 140, 360, 160]},
            {"text": "冒险家协会", "bbox": [300, 180, 380, 200]},
            {"text": "七天神像", "bbox": [300, 220, 360, 240]},
        ]
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 30}, "intent"))
        self.assertTrue(result.ok, result.summary)
        actions = [step.get("action") for step in result.data["steps"]]
        self.assertIn("chooser_click", actions)
        chooser = next(step for step in result.data["steps"] if step.get("action") == "chooser_click")
        self.assertEqual(chooser["text"], "七天神像")
        self.assertIn((330, 230), game.clicks)           # row centre clicked
        self.assertIn((500, 300), game.clicks)           # teleport confirmed

    def test_panel_mismatch_closes_without_confirm(self):
        game, remote, runtime = self._nlz_game()
        game.panel_content = panel("七天神像-风", "蒙德苍风高地",
                                   confirm_point=(500, 300), close_point=(600, 26))
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 30}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "panel_mismatch")
        self.assertNotIn((500, 300), game.clicks)  # no 传送 click
        self.assertEqual(game.state, "big_map")
        self.assertFalse(game.panel_open)

    def test_unknown_target_reports_point_table_error(self):
        game, remote, runtime = self._nlz_game()
        result = runtime.run(SkillCall("map.travel", {"target": "不存在的城镇XYZ"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "target_not_in_map_points")
        # never touched the game
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.drags, [])
        self.assertEqual(remote.plan_calls, 0)

    def test_explicit_coordinates_skip_point_lookup(self):
        game, remote, runtime = self._nlz_game()
        result = runtime.run(SkillCall("map.travel", {"x": 7842.39, "y": 7607.96,
                                                      "max_drags": 30}, "cli"))
        self.assertTrue(result.ok, result.summary)
        self.assertTrue(result.data["verified"])
        # no query lookup call was needed, but near() was used for verification
        self.assertFalse(any(call.get("query") for call in remote.points_calls))

    def test_dry_run_previews_without_input(self):
        game, remote, runtime = make_map_runtime(self, "main", dry_run=True)
        game.pin_world = (7842.39, 7607.96)
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue"},
                                       "intent"))
        self.assertTrue(result.ok)
        self.assertIn("演练", result.summary)
        self.assertTrue(result.data["dry_run"])
        self.assertEqual(result.data["anchor"]["id"], 1757)
        self.assertEqual(game.keys, [])
        self.assertEqual(game.clicks, [])
        self.assertEqual(game.drags, [])
        self.assertEqual(game.scrolls, [])

    def test_plan_failure_reports_map_locate_failed(self):
        game, remote, runtime = self._nlz_game(remote_kwargs={"fail_plan": True})
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue"},
                                       "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "map_locate_failed")
        self.assertGreaterEqual(remote.plan_calls, 2)

    def test_requires_map_capabilities(self):
        clock = Clock()
        game = MapGame("main", clock=clock)
        remote = FakeRemote(game)  # lacks map_plan_route/map_points/map_position
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic)
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇"}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "unsupported_capability")
        self.assertEqual(game.keys, [])


class DarkRegionTravelTests(unittest.TestCase):
    """Panning across unexplored starry-fog regions where SIFT cannot locate frames."""

    def _make(self, *, pin_clickable: bool):
        game, remote, runtime = make_map_runtime(self, "main")
        game.player = (-876.0, 2277.6)
        game.pin_world = (7842.39, 7607.96)
        game.panel_content = panel("七天神像-冰", "至冬凝露镇", confirm_point=(500, 300),
                                   close_point=(600, 26))
        game.landing = (7840.712, 7592.543)
        game.dark = True
        game.pan_factor = 0.81  # matches the client's dead-reckoning factor
        game.pin_clickable = pin_clickable
        return game, remote, runtime

    def test_dark_region_navigates_by_hint_and_succeeds_when_pin_clickable(self):
        game, remote, runtime = self._make(pin_clickable=True)
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 36}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertTrue(result.data["verified"])
        self.assertTrue(any(step.get("via") == "hint" for step in result.data["steps"]
                            if step.get("action") == "plan_route"))
        # SIFT is only available before the zoom-in; after that the hint carries the view

    def test_dark_region_without_pin_reports_unexplored(self):
        game, remote, runtime = self._make(pin_clickable=False)
        result = runtime.run(SkillCall("map.travel", {"target": "凝露镇", "kind": "statue",
                                                      "max_drags": 36}, "intent"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "target_region_unexplored")
        self.assertIn("未解锁", result.summary)
        self.assertEqual(game.state, "big_map")


class TeleportIntegrationTests(unittest.TestCase):
    def test_teleport_falls_back_to_travel_when_no_pin_in_view(self):
        clock = Clock()
        game = MapGame("main", clock=clock)
        game.player = (-876.0, 2277.6)
        game.pin_world = (7842.39, 7607.96)
        game.panel_content = panel("七天神像-冰", "至冬凝露镇", confirm_point=(500, 300),
                                   close_point=(600, 26))
        game.landing = (7840.712, 7592.543)
        remote = MapRemote(game, markers=[])  # no visible pins -> stage-1 flow finds nothing
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic, skill_timeout=240.0)
        result = runtime.run(SkillCall("map.teleport", {"target": "凝露镇", "kind": "statue",
                                                        "max_drags": 30}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.tool, "map.teleport")
        self.assertEqual(result.data.get("fallback_from"), "target_not_found_in_view")
        self.assertTrue(result.data["verified"])
        self.assertIn("已传送到 七天神像-冰", result.summary)

    def test_teleport_verifies_landing_in_visible_pin_flow(self):
        clock = Clock()
        game = MapGame("main", clock=clock)
        # stand right next to the 苍风高地 statue so its pin is on-screen in the small fake frame
        game.player = (-475.6, 1939.3)
        game.view_center = game.player  # map opens centred on the player
        game.pin_world = (-575.6, 1859.34)
        game.panel_content = panel("七天神像-风", "蒙德苍风高地", confirm_point=(500, 300),
                                   close_point=(600, 26))
        game.landing = (-578.4, 1853.9)
        pin_x, pin_y = game.world_to_screen(*game.pin_world)
        markers = [{"class": "teleport_waypoint", "key": "teleport_waypoint",
                    "point": [int(round(pin_x)), int(round(pin_y))],
                    "bbox": [int(pin_x) - 10, int(pin_y) - 12, int(pin_x) + 10, int(pin_y) + 12],
                    "score": 0.99}]
        remote = MapRemote(game, markers=markers)
        runtime = UiSkillRuntime(game, remote, logger=lambda *a, **k: None,
                                 sleep=clock.sleep, clock=clock.monotonic, skill_timeout=120.0)
        result = runtime.run(SkillCall("map.teleport", {"target": "苍风高地"}, "intent"))
        self.assertTrue(result.ok, result.summary)
        self.assertIn("位置校验通过", result.summary)
        self.assertTrue(result.data["verified"])
        self.assertIsNotNone(result.data.get("position"))
        self.assertEqual(result.data["final_category"], "main")
        # stage-1 flow did not pan the map
        self.assertEqual(game.drags, [])


if __name__ == "__main__":
    unittest.main()
