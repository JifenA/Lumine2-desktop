"""Offline tests for UI instruction routing and tolerant <ui_call> parsing."""

import unittest

from lumine2_client.env import ui_intent
from lumine2_client.env.ui_names import REGION_ALIASES, name_matches, normalize_name
from lumine2_client.env.ui_targeting import parse_ui_calls
from lumine2_client.env.ui_skills import SkillCall


class IntentRoutingTests(unittest.TestCase):
    def test_teleport_instructions_route_with_clean_target(self):
        cases = {
            "传送到地中之盐的传送锚点": {"target": "地中之盐"},
            "传送到地中之盐": {"target": "地中之盐"},
            "请传送至璃月地中之盐": {"target": "璃月地中之盐"},
            "去青墟浦": {"target": "青墟浦"},
            "前往望舒客栈的锚点": {"target": "望舒客栈"},
            "传送到璃月地中之盐的七天神像": {"target": "璃月地中之盐", "kind": "statue"},
            "传送到绝云间的秘境": {"target": "绝云间", "kind": "domain"},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                call = ui_intent.route_instruction(text)
                self.assertIsNotNone(call, text)
                self.assertEqual(call.name, "map.teleport")
                self.assertEqual(call.args, expected)
                self.assertEqual(call.source, "intent")

    def test_non_place_instructions_are_not_routed_to_teleport(self):
        for text in ("帮我打怪", "打开背包", "看看背包里有什么", "去拿快递",
                     "去附近看看", "去死", "合成一个武器", "传送到哪里"):
            with self.subTest(text=text):
                call = ui_intent.route_instruction(text)
                if call is not None:
                    self.assertNotEqual(call.name, "map.teleport")

    def test_return_main_and_observe_instructions(self):
        for text in ("回到主界面", "返回主界面", "退出当前界面", "关掉这个界面", "关闭当前界面"):
            call = ui_intent.route_instruction(text)
            self.assertIsNotNone(call, text)
            self.assertEqual(call.name, "ui.return_main")
        for text in ("看看现在是什么界面", "识别当前界面", "查看当前界面"):
            call = ui_intent.route_instruction(text)
            self.assertIsNotNone(call, text)
            self.assertEqual(call.name, "ui.observe")
        self.assertIsNone(ui_intent.route_instruction(""))
        self.assertIsNone(ui_intent.route_instruction(None))

    def test_env_switches(self):
        self.assertFalse(ui_intent.ui_tools_enabled({}))
        self.assertTrue(ui_intent.ui_tools_enabled({"LUMINE_UI_TOOLS": "1"}))
        self.assertTrue(ui_intent.ui_tools_enabled({"LUMINE_UI_TOOLS": "TRUE"}))
        self.assertFalse(ui_intent.ui_tools_enabled({"LUMINE_UI_TOOLS": "0"}))
        self.assertFalse(ui_intent.ui_dry_run_enabled({}))
        self.assertTrue(ui_intent.ui_dry_run_enabled({"LUMINE_UI_DRY_RUN": "yes"}))
        self.assertIn("map.teleport", ui_intent.UI_TOOL_PROMPT_SECTION)
        self.assertIn("<ui_call", ui_intent.UI_TOOL_PROMPT_SECTION)
        for tool in ("bag.scan", "bag.count", "bag.find"):
            self.assertIn(tool, ui_intent.UI_TOOL_PROMPT_SECTION)


class BagIntentRoutingTests(unittest.TestCase):
    def test_bag_count_instructions(self):
        cases = {
            "背包里铁块有多少": "铁块",
            "铁块有多少个": "铁块",
            "背包里白铁块有多少个？": "白铁块",
            "查询铁块的数量": "铁块",
            "铁块还有多少": "铁块",
            "请告诉我背包里北陆弓原胚有几个": "北陆弓原胚",
        }
        for text, target in cases.items():
            with self.subTest(text=text):
                call = ui_intent.route_instruction(text)
                self.assertIsNotNone(call, text)
                self.assertEqual(call.name, "bag.count")
                self.assertEqual(call.args, {"target": target})

    def test_bag_scan_instructions_and_page_words(self):
        cases = {
            "统计背包材料": {"page": "material"},
            "扫描背包": {},
            "统计一下背包": {},
            "盘点背包里的武器": {"page": "weapon"},
            "背包扫描": {},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                call = ui_intent.route_instruction(text)
                self.assertIsNotNone(call, text)
                self.assertEqual(call.name, "bag.scan")
                self.assertEqual(call.args, expected)

    def test_bag_find_instructions(self):
        cases = {
            "北陆弓原胚在背包哪里": "北陆弓原胚",
            "找一下北陆弓原胚在背包哪里": "北陆弓原胚",
            "找一下背包里的北陆弓原胚": "北陆弓原胚",
            "背包里找北陆弓原胚": "北陆弓原胚",
            "帮我看看铁块在背包的什么位置": "铁块",
        }
        for text, target in cases.items():
            with self.subTest(text=text):
                call = ui_intent.route_instruction(text)
                self.assertIsNotNone(call, text)
                self.assertEqual(call.name, "bag.find")
                self.assertEqual(call.args, {"target": target})

    def test_bag_routes_do_not_break_teleport_or_other_instructions(self):
        call = ui_intent.route_instruction("传送到地中之盐的传送锚点")
        self.assertEqual((call.name, call.args), ("map.teleport", {"target": "地中之盐"}))
        for text in ("背包里有什么", "今天天气怎么样", "打开背包", "合成一个武器"):
            with self.subTest(text=text):
                call = ui_intent.route_instruction(text)
                if call is not None:
                    self.assertFalse(call.name.startswith("bag.") and call.name != "bag.scan", text)


class UiCallParsingTests(unittest.TestCase):
    def test_json_call(self):
        calls = parse_ui_calls('先传送。<ui_call name="map.teleport">{"target": "地中之盐"}</ui_call>')
        self.assertEqual(calls, [SkillCall("map.teleport", {"target": "地中之盐"}, "ui_call")])

    def test_single_quotes_python_literal_and_code_fence(self):
        text = "<ui_call name='map.teleport'>{'target': '青墟浦', 'region': '璃月'}</ui_call>"
        calls = parse_ui_calls(text)
        self.assertEqual(calls[0].args, {"target": "青墟浦", "region": "璃月"})
        fenced = '<ui_call name="ui.observe">```json\n{}\n```</ui_call>'
        self.assertEqual(parse_ui_calls(fenced), [SkillCall("ui.observe", {}, "ui_call")])

    def test_malformed_json_still_recovers_target(self):
        calls = parse_ui_calls('<ui_call name="map.teleport">{"target":"地中之盐", </ui_call>')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args.get("target"), "地中之盐")

    def test_self_closing_and_multiple_tags_dedupe(self):
        text = ('<ui_call name="ui.observe"/> then <UI_CALL NAME="ui.return_main"></UI_CALL>'
                '<ui_call name="ui.observe"/>')
        calls = parse_ui_calls(text)
        self.assertEqual([(c.name, c.args) for c in calls],
                         [("ui.observe", {}), ("ui.return_main", {})])

    def test_ignores_text_without_valid_call(self):
        self.assertEqual(parse_ui_calls(""), [])
        self.assertEqual(parse_ui_calls("普通思考，没有工具调用"), [])
        self.assertEqual(parse_ui_calls("<ui_call>{}</ui_call>"), [])
        self.assertEqual(parse_ui_calls('<ui_click>传送</ui_click>'), [])


class NameMatchingTests(unittest.TestCase):
    def test_normalize_and_alias(self):
        self.assertEqual(normalize_name(" 璃月·地中之盐 "), "璃月地中之盐")
        self.assertEqual(normalize_name("器块坡"), "翠玦坡")
        self.assertEqual(normalize_name("绿华池"), "渌华池")
        self.assertEqual(normalize_name("达达乌快"), "达达乌帕")
        for alias, canonical in REGION_ALIASES.items():
            self.assertEqual(normalize_name(alias), normalize_name(canonical))

    def test_name_matches_exact_containment_fuzzy(self):
        self.assertEqual(name_matches("地中之盐", "璃月地中之盐"), (True, 1.0))
        self.assertEqual(name_matches("璃月地中之盐", "地中之盐"), (True, 1.0))
        self.assertEqual(name_matches("翠玦坡", "璃月器块坡"), (True, 1.0))
        ok, score = name_matches("地中之盐", "地中之监")
        self.assertTrue(ok)
        self.assertGreaterEqual(score, 0.72)
        ok, score = name_matches("地中之盐", "璃月明蕴镇")
        self.assertFalse(ok)
        self.assertEqual(name_matches("", "璃月"), (False, 0.0))


if __name__ == "__main__":
    unittest.main()
