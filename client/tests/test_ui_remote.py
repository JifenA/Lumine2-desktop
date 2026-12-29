"""Tests for the server-side UI perception client (LUMINE_UI_URL path)."""

import base64
import json
import os
import unittest
from unittest.mock import patch

from lumine2_client.env import ui_remote
from lumine2_client.env.ui_targeting import UiDirective


class ServiceUrlTests(unittest.TestCase):
    def test_unset_or_disabled_returns_none(self):
        self.assertIsNone(ui_remote.remote_ui_service_url({}))
        for value in ("0", "false", "OFF", "no", "  "):
            self.assertIsNone(ui_remote.remote_ui_service_url({"LUMINE_UI_URL": value}))

    def test_url_normalisation(self):
        self.assertEqual(ui_remote.remote_ui_service_url({"LUMINE_UI_URL": "http://192.168.0.30:8010/"}),
                         "http://192.168.0.30:8010")
        self.assertEqual(ui_remote.remote_ui_service_url({"LUMINE_UI_URL": "192.168.0.30:8010"}),
                         "http://192.168.0.30:8010")


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append((url, json, timeout))
        return _FakeResponse(self.payload)


class _FakeRemote:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def locate(self, frame, directives, **kwargs):
        self.calls.append((frame, directives, kwargs))
        return self.response


def _server_response(plan=True):
    result = {"kind": "click", "target": "秘境"}
    if plan:
        result.update(plan={"target": "秘境", "text": "秘境", "kind": "text",
                            "source": "server:ocr", "bbox": [263, 428, 323, 461],
                            "point": [293, 444], "score": 1.0, "explicit": True,
                            "frame_size": [1920, 1080]},
                      reason="ok", tried=[{"mode": "text", "matched": True}])
    else:
        result.update(plan=None, reason="no_match",
                      tried=[{"mode": "text", "matched": False}])
    return {
        "ok": True, "frame_size": [1920, 1080], "ocr_items": 29,
        "results": [result],
        "icons": [{"index": 1, "kind": "template", "label": "close_x",
                   "bbox": [1652, 214, 1700, 262], "center": [1676, 238], "score": 1.0}],
        "ms": {"ocr": 812.5, "icons": 98.0, "total": 925.0},
        "client_ms": 940.0,
    }


class RemoteClientTests(unittest.TestCase):
    def test_encode_frame_returns_decodable_jpeg(self):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            self.skipTest(f"image dependency missing: {exc}")
        frame = np.zeros((32, 48, 3), dtype=np.uint8)
        frame[:, :24] = (10, 120, 240)
        encoded = ui_remote.RemoteUiClient("http://x:8010").encode_frame(frame)
        data = base64.b64decode(encoded)
        decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape, (32, 48, 3))

    def test_locate_posts_directives_and_encodes_frame(self):
        try:
            import numpy as np
        except ImportError as exc:
            self.skipTest(f"numpy missing: {exc}")
        session = _FakeSession(_server_response())
        client = ui_remote.RemoteUiClient("http://10.0.0.2:8010/", timeout=12.0, session=session)
        frame = np.zeros((16, 32, 3), dtype=np.uint8)
        response = client.locate(frame, [
            {"kind": "click", "target": "秘境", "explicit": True},
            {"kind": "look", "target": "右上角的关闭按钮"},
        ], include_texts=False)
        url, payload, timeout = session.calls[0]
        self.assertEqual(url, "http://10.0.0.2:8010/ui/locate")
        self.assertEqual(timeout, 12.0)
        self.assertEqual(payload["directives"], [
            {"kind": "click", "target": "秘境", "explicit": True},
            {"kind": "look", "target": "右上角的关闭按钮", "explicit": False},
        ])
        self.assertFalse(payload["include_texts"])
        self.assertTrue(base64.b64decode(payload["image"]))
        self.assertIn("client_ms", response)
        self.assertEqual(response["results"][0]["plan"]["point"], [293, 444])

    def test_health_uses_get(self):
        class _Session:
            def __init__(self):
                self.url = None

            def get(self, url, timeout=None):
                self.url = (url, timeout)
                return _FakeResponse({"ok": True})

        session = _Session()
        client = ui_remote.RemoteUiClient("http://10.0.0.2:8010", session=session)
        self.assertTrue(client.health()["ok"])
        self.assertEqual(session.url, ("http://10.0.0.2:8010/health", 3.0))


class PlanParsingTests(unittest.TestCase):
    def test_plan_and_info_from_response(self):
        directives = [UiDirective("click", "秘境", explicit=True)]
        plan, info = ui_remote.plan_from_locate_response(_server_response(True), directives)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["kind"], "text")
        self.assertEqual(plan["source"], "server:ocr")
        self.assertEqual(plan["point"], [293, 444])
        self.assertEqual(plan["frame_size"], [1920, 1080])
        self.assertEqual(info["mode"], "server")
        self.assertEqual(info["reason"], "ok")
        self.assertEqual(info["ocr_items"], 29)
        self.assertEqual(info["ocr_ms"], 812.5)
        self.assertEqual(info["icon_ms"], 98.0)
        self.assertEqual(info["server_ms"], 925.0)
        self.assertEqual(len(info["icons"]), 1)
        self.assertEqual(info["directives"], [{"kind": "click", "target": "秘境", "explicit": True}])

    def test_no_match_returns_none_and_reason(self):
        directives = [UiDirective("click", "秘境")]
        plan, info = ui_remote.plan_from_locate_response(_server_response(False), directives)
        self.assertIsNone(plan)
        self.assertEqual(info["reason"], "no_match")
        self.assertEqual(info["results"][0]["reason"], "no_match")

    def test_first_resolved_plan_wins(self):
        response = _server_response(True)
        response["results"].insert(0, {"kind": "click", "target": "不存在", "plan": None,
                                       "reason": "no_match", "tried": []})
        response["results"].append({
            "kind": "look", "target": "第二个头像", "reason": "ok",
            "plan": {"target": "第二个头像", "text": "Lv.104", "kind": "icon",
                     "source": "avatar:Lv.104", "bbox": [443, 282, 556, 395],
                     "point": [499, 338], "score": 0.8, "explicit": True},
            "tried": []})
        directives = [UiDirective("click", "不存在"), UiDirective("click", "秘境")]
        plan, info = ui_remote.plan_from_locate_response(response, directives)
        self.assertEqual(plan["target"], "秘境")
        self.assertEqual(info["reason"], "ok")

    def test_missing_frame_size_is_filled(self):
        response = _server_response(True)
        response["frame_size"] = [1280, 720]
        del response["results"][0]["plan"]["frame_size"]
        plan, _ = ui_remote.plan_from_locate_response(response, [])
        self.assertEqual(plan["frame_size"], [1280, 720])


class RunLoopRemoteHelperTests(unittest.TestCase):
    def test_resolve_remote_ui_forwards_directives(self):
        try:
            import gymnasium  # noqa: F401
            from lumine2_client import run
        except ImportError as exc:
            self.skipTest(f"client runtime dependency missing: {exc}")
        remote = _FakeRemote(_server_response(True))
        directives = [UiDirective("click", "秘境", explicit=True)]
        plan, info = run._resolve_remote_ui(remote, directives, "frame-token")
        self.assertEqual(remote.calls[0][0], "frame-token")
        self.assertEqual(remote.calls[0][1], [{"kind": "click", "target": "秘境", "explicit": True}])
        self.assertEqual(plan["point"], [293, 444])
        self.assertEqual(info["mode"], "server")

    def test_cli_prewarm_skipped_when_service_url_set(self):
        try:
            import gymnasium  # noqa: F401
            from lumine2_client import cli
        except ImportError as exc:
            self.skipTest(f"client runtime dependency missing: {exc}")
        with patch.dict(os.environ, {"LUMINE_UI_CLICK": "1", "LUMINE_UI_URL": "http://10.0.0.2:8010"}):
            self.assertIsNone(cli.prewarm_ui_ocr())


class ToolEndpointTests(unittest.TestCase):
    def _frame(self):
        try:
            import numpy as np
        except ImportError as exc:
            self.skipTest(f"numpy missing: {exc}")
        return np.zeros((24, 48, 3), dtype=np.uint8)

    def test_observe_posts_want_and_validates_payload(self):
        session = _FakeSession({"ok": True, "ui": {"category": "big_map", "flags": {}},
                                "map": {"is_big_map": True}, "frame_size": [1920, 1080]})
        client = ui_remote.RemoteUiClient("http://10.0.0.2:8010", session=session)
        data = client.observe(self._frame(), want=("state",), include_map=True, timeout=7.5)
        url, payload, timeout = session.calls[0]
        self.assertEqual(url, "http://10.0.0.2:8010/ui/observe")
        self.assertEqual(payload["want"], ["state", "map"])
        self.assertEqual(timeout, 7.5)
        self.assertTrue(payload["image"])
        self.assertEqual(data["ui"]["category"], "big_map")
        self.assertIn("client_ms", data)

        bad = ui_remote.RemoteUiClient("http://x", session=_FakeSession({"ok": True}))
        with self.assertRaises(RuntimeError):
            bad.observe(self._frame())

    def test_map_markers_payload_and_validation(self):
        markers = {"markers": [{"class": "teleport_waypoint", "point": [10, 20]}],
                   "frame_size": [1920, 1080]}
        session = _FakeSession(markers)
        client = ui_remote.RemoteUiClient("http://x", session=session)
        data = client.map_markers(self._frame(), classes=["teleport_waypoint", "domain"],
                                  scales=(0.9, 1.1, 0.05), threshold=0.93, panel_open=True)
        url, payload, _ = session.calls[0]
        self.assertEqual(url, "http://x/map/markers")
        self.assertEqual(payload["classes"], ["teleport_waypoint", "domain"])
        self.assertEqual(payload["scales"], [0.9, 1.1, 0.05])
        self.assertAlmostEqual(payload["threshold"], 0.93)
        self.assertTrue(payload["panel_open"])
        self.assertEqual(len(data["markers"]), 1)

        # Minimal payload omits unset optional keys.
        minimal = _FakeSession({"markers": []})
        ui_remote.RemoteUiClient("http://x", session=minimal).map_markers(self._frame())
        self.assertEqual(set(minimal.calls[0][1]), {"image"})

        bad = ui_remote.RemoteUiClient("http://x", session=_FakeSession({"markers": "nope"}))
        with self.assertRaises(RuntimeError):
            bad.map_markers(self._frame())

    def test_click_template_returns_plan_or_none(self):
        session = _FakeSession({"ok": True, "template": "go_teleport",
                                "plan": {"point": [1691, 1008], "bbox": [1630, 985, 1752, 1031],
                                         "text": "go_teleport"}})
        client = ui_remote.RemoteUiClient("http://x", session=session)
        plan = client.click_template(self._frame(), "go_teleport", roi=(0, 0, 100, 100))
        url, payload, _ = session.calls[0]
        self.assertEqual(url, "http://x/ui/click_template")
        self.assertEqual(payload["target"], "go_teleport")
        self.assertEqual(payload["roi"], [0, 0, 100, 100])
        self.assertEqual(plan["point"], [1691, 1008])
        self.assertEqual(plan["frame_size"], [48, 24])
        self.assertEqual(plan["bbox"], [1630, 985, 1752, 1031])
        self.assertEqual(plan["template"], "go_teleport")

        missing = ui_remote.RemoteUiClient("http://x", session=_FakeSession({"ok": False, "plan": None}))
        self.assertIsNone(missing.click_template(self._frame(), "go_teleport"))
        with self.assertRaises(ValueError):
            client.click_template(self._frame(), "  ")

    def test_capability_helpers(self):
        health = {"ok": True, "capabilities": ["ui.locate", "ui.observe", "map.markers",
                                               "ui.click_template"]}
        self.assertEqual(ui_remote.service_capabilities(health),
                         {"ui.locate", "ui.observe", "map.markers", "ui.click_template"})
        self.assertEqual(ui_remote.missing_capabilities(health), [])
        old = {"ok": True, "capabilities": ["ui.locate"]}
        self.assertEqual(ui_remote.missing_capabilities(old),
                         ["ui.observe", "map.markers", "ui.click_template"])
        self.assertEqual(ui_remote.missing_capabilities(None),
                         ["ui.observe", "map.markers", "ui.click_template"])
        self.assertEqual(ui_remote.service_capabilities({"capabilities": "ui.observe"}), set())
        self.assertEqual(ui_remote.BAG_CAPABILITIES, ("bag.scan_frame", "bag.meta"))

    def test_bag_scan_frame_payload_and_validation(self):
        session = _FakeSession({"ok": True, "cells": [], "grid": {"columns": 8, "rows_visible": 5},
                                "page": "material", "page_label": "材料"})
        client = ui_remote.RemoteUiClient("http://x", timeout=45.0, session=session)
        data = client.bag_scan_frame(self._frame(), page="材料", mode="item", auto_align=True,
                                     include_debug=True, timeout=30.0)
        url, payload, timeout = session.calls[0]
        self.assertEqual(url, "http://x/bag/scan_frame")
        self.assertEqual(timeout, 30.0)
        self.assertEqual(payload["page"], "材料")
        self.assertEqual(payload["mode"], "item")
        self.assertTrue(payload["auto_align"])
        self.assertTrue(payload["include_debug"])
        self.assertNotIn("offset_y", payload)
        self.assertTrue(payload["image"])
        self.assertEqual(data["grid"]["columns"], 8)
        self.assertIn("client_ms", data)

        session2 = _FakeSession({"ok": True, "cells": [], "grid": {}})
        ui_remote.RemoteUiClient("http://x", timeout=45.0, session=session2).bag_scan_frame(
            self._frame(), offset_y=-37.5)
        _, payload2, timeout2 = session2.calls[0]
        self.assertEqual(payload2["offset_y"], -37.5)
        self.assertEqual(payload2["page"], "material")
        self.assertEqual(payload2["mode"], "auto")
        self.assertNotIn("auto_align", payload2)
        self.assertEqual(timeout2, 45.0)

        bad = ui_remote.RemoteUiClient("http://x", session=_FakeSession({"ok": True, "cells": []}))
        with self.assertRaises(RuntimeError):
            bad.bag_scan_frame(self._frame())

    def test_bag_meta_payload_and_validation(self):
        session = _FakeSession({"ok": True, "items": [
            {"name": "铁块", "found": True, "page": "material", "page_label": "材料",
             "sort_order": 21, "aliases": ["铁块"]},
        ]})
        client = ui_remote.RemoteUiClient("http://x", session=session)
        data = client.bag_meta("铁块")
        url, payload, _ = session.calls[0]
        self.assertEqual(url, "http://x/bag/meta")
        self.assertEqual(payload, {"names": ["铁块"]})
        self.assertEqual(data["items"][0]["page"], "material")

        session2 = _FakeSession({"ok": True, "items": []})
        ui_remote.RemoteUiClient("http://x", session=session2).bag_meta(["铁块", " 白铁块 ", ""])
        self.assertEqual(session2.calls[0][1], {"names": ["铁块", "白铁块"]})
        with self.assertRaises(ValueError):
            client.bag_meta([])
        bad = ui_remote.RemoteUiClient("http://x", session=_FakeSession({"ok": True}))
        with self.assertRaises(RuntimeError):
            bad.bag_meta("铁块")


if __name__ == "__main__":
    unittest.main()
