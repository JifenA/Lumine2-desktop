# -*- coding: utf-8 -*-
"""Unit tests for the local BetterGI-style template asset pack (synthetic assets)."""
import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from sash import ui_assets as ua


def _make_template_and_frame(tmp: Path):
    """Create a 640x360 reference pack with one patterned template."""
    tpl = np.zeros((24, 30, 3), dtype=np.uint8)
    tpl[:] = (30, 40, 60)
    cv2.rectangle(tpl, (2, 2), (27, 21), (240, 240, 250), 2)
    cv2.circle(tpl, (15, 12), 6, (40, 160, 240), -1)
    cv2.line(tpl, (4, 4), (25, 19), (10, 10, 10), 2)

    tpl_dir = tmp / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(tpl_dir / "pin.png"), tpl)

    manifest = {
        "version": 1,
        "reference_size": [640, 360],
        "templates": {
            "pin": {
                "file": "templates/pin.png",
                "role": "state",
                "threshold": 0.90,
                "roi": [0, 0, 640, 360],
                "aliases": ["圆点图标", "标记"],
            },
        },
        "states": {"has_pin": {"any": ["pin"]}},
        "map": {"forbidden_regions": [{"name": "top_bar", "rect": [0, 0, 640, 40]}]},
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    frame = np.full((360, 640, 3), 110, dtype=np.uint8)
    frame[80:104, 100:130] = tpl
    frame[200:224, 400:430] = tpl
    frame[10:34, 500:530] = tpl  # inside forbidden top bar for marker tests
    return tmp, tpl, frame


class AssetPackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir, self.tpl, self.frame = _make_template_and_frame(Path(self._tmp.name))
        self.pack = ua.load_assets(self.dir, force=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_load_pack_and_alias_lookup(self):
        self.assertIsNotNone(self.pack)
        self.assertEqual(self.pack.reference_size, (640, 360))
        spec = self.pack.find_template("圆点图标")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.key, "pin")
        self.assertEqual(self.pack.find_template("pin").key, "pin")
        self.assertIsNone(self.pack.find_template("不存在的图标"))

    def test_missing_manifest_returns_none(self):
        self.assertIsNone(ua.load_assets(self.dir / "nope", force=True))

    def test_match_template_and_scaling(self):
        spec = self.pack.templates["pin"]
        hit = ua.match_template(self.frame, spec, reference_size=self.pack.reference_size)
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(hit.score, 0.99)
        self.assertEqual(hit.bbox, (100, 80, 130, 104))
        self.assertEqual(hit.point, (115, 92))

    def test_candidate_hits_finds_all_copies(self):
        spec = self.pack.templates["pin"]
        hits = ua.candidate_hits(self.frame, spec, reference_size=(640, 360), max_candidates=10)
        centers = sorted(h.point for h in hits)
        self.assertEqual(len(hits), 3)
        self.assertIn((115, 92), centers)
        self.assertIn((415, 212), centers)
        self.assertIn((515, 22), centers)

    def test_roi_limits_search(self):
        spec = self.pack.templates["pin"]
        hit = ua.match_template(self.frame, spec, reference_size=(640, 360), roi=(360, 160, 600, 300))
        self.assertIsNotNone(hit)
        self.assertEqual(hit.point, (415, 212))

    def test_scale_box_and_frame_scale(self):
        self.assertEqual(ua.frame_scale(self.frame, (640, 360)), 1.0)
        self.assertEqual(ua.scale_box([0, 0, 640, 360], 0.5, 1920, 1080), (0, 0, 320, 180))

    def test_asset_version_fields(self):
        self.assertEqual(self.pack.version, 1)
        self.assertEqual(self.pack.assets_version, "v1")
        self.assertEqual(ua.format_assets_version(2, "0.68.1-alpha.1"), "v2+bgi.0.68.1-alpha.1")
        self.assertEqual(ua.format_assets_version(None), "v0")


if __name__ == "__main__":
    unittest.main()
