# -*- coding: utf-8 -*-
"""Tests for item metadata lookup (M3)."""
import tempfile
import unittest
from pathlib import Path

from sash import bag_meta as bm

ROOT = Path(__file__).resolve().parents[2]
REAL_CSV = ROOT / "server" / "sash" / "ui_assets" / "models" / "bettergi" / "item.csv"


class BagMetaSyntheticTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        csv_path = Path(self._tmp.name) / "item.csv"
        csv_path.write_text(
            "item_name,item_class_id,quality_level,page,sort_order,aliases\n"
            "铁块,material:101001,0,材料,21,铁块|白铁块|铁矿\n"
            "白铁块,material:101002,0,材料,22,\n"
            "北陆弓原胚,material:101102,4,材料,7,\n"
            "某圣遗物,relic:999,5,圣遗物,3,\n"
            "无页物品,material:123,0,,,\n"
            "铁块,material:101001,0,材料,,\n",
            encoding="utf-8",
        )
        self.index = bm.build_index(csv_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_lookup_by_name_alias_and_shorthand(self):
        hit = self.index.lookup("铁块")
        self.assertTrue(hit["found"])
        self.assertEqual(hit["matched_name"], "铁块")
        self.assertEqual(hit["page"], "material")
        self.assertEqual(hit["page_label"], "材料")
        self.assertEqual(hit["sort_order"], 21)
        self.assertIn("白铁块", hit["aliases"])
        self.assertIn("铁矿", hit["aliases"])
        self.assertTrue(hit["is_ambiguous"])

        by_alias = self.index.lookup("铁矿")
        self.assertTrue(by_alias["found"])
        self.assertEqual(by_alias["matched_name"], "铁块")

        # Duplicate rows merge aliases and keep the first sort_order.
        merged = self.index.entries["铁块"]
        self.assertEqual(merged.sort_order, 21)
        self.assertEqual(merged.aliases.count("铁矿"), 1)

    def test_shorthand_and_relic_and_missing(self):
        shorthand = self.index.lookup("白铁")  # builtin shorthand -> 白铁块
        self.assertTrue(shorthand["found"])
        self.assertEqual(shorthand["matched_name"], "白铁块")
        # 白铁块 alias list must not be polluted by 铁块's aliases.
        self.assertFalse(shorthand["is_ambiguous"])
        self.assertEqual(shorthand["aliases"], ["白铁块"])

        relic = self.index.lookup("某圣遗物")
        self.assertTrue(relic["found"])
        self.assertEqual(relic["page"], "artifact")
        self.assertEqual(relic["page_label"], "圣遗物")
        self.assertTrue(relic["is_relic"])
        self.assertEqual(relic["quality_level"], 5)

        empty_page = self.index.lookup("无页物品")
        self.assertTrue(empty_page["found"])
        self.assertIsNone(empty_page["page"])
        self.assertIsNone(empty_page["page_label"])
        self.assertIsNone(empty_page["sort_order"])

        missing = self.index.lookup("完全不存在的物品")
        self.assertFalse(missing["found"])
        self.assertIsNone(missing["matched_name"])
        self.assertEqual(missing["aliases"], ["完全不存在的物品"])
        self.assertFalse(self.index.lookup("")["found"])

    def test_lookup_many(self):
        items = self.index.lookup_many(["铁块", "不存在"])
        self.assertEqual([item["found"] for item in items], [True, False])


class BagMetaRealCsvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not REAL_CSV.is_file():
            raise unittest.SkipTest("real item.csv not imported locally")
        cls.index = bm.build_index(REAL_CSV)

    def test_real_items(self):
        cases = {
            "铁块": ("铁块", "material", "材料", 21),
            "白铁块": ("白铁块", "material", "材料", 22),
            "北陆弓原胚": ("北陆弓原胚", "material", "材料", 7),
            "奇异的「牙齿」": ("奇异的「牙齿」", "material", "材料", 4),
            "清水玉": ("清水玉", "material", "材料", 46),
        }
        for query, (canonical, page, label, sort_order) in cases.items():
            hit = self.index.lookup(query)
            self.assertTrue(hit["found"], query)
            self.assertEqual(hit["matched_name"], canonical)
            self.assertEqual(hit["page"], page)
            self.assertEqual(hit["page_label"], label)
            self.assertEqual(hit["sort_order"], sort_order)
        # BetterGI 0.67.2 CSV has no aliases column -> single-name entries.
        self.assertFalse(self.index.lookup("铁块")["is_ambiguous"])
        # Builtin shorthand resolves through the real CSV.
        short = self.index.lookup("白铁")
        self.assertTrue(short["found"])
        self.assertEqual(short["matched_name"], "白铁块")
        # Unknown and deliberately ambiguous shorthands stay unresolved.
        self.assertFalse(self.index.lookup("原胚")["found"])
        self.assertFalse(self.index.lookup("不存在物品XYZ")["found"])


if __name__ == "__main__":
    unittest.main()
