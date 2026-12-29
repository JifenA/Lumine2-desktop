"""Conservative instruction/thought routing for client-side UI tools.

The current Lumine2 checkpoint rarely emits ``<ui_call>`` tags on its own, so
the client keeps two entry points: explicit tool tags in a thought (parsed by
``ui_targeting.parse_ui_calls``) and a small rule-based router for obvious
menu instructions (``LUMINE_UI_TOOLS=1``).  Coordinates and clicks are never
decided here; a route only names a deterministic client skill.
"""

from __future__ import annotations

import os
import re

UI_TOOLS_ENV = "LUMINE_UI_TOOLS"
UI_DRY_RUN_ENV = "LUMINE_UI_DRY_RUN"
_TRUTHY = {"1", "true", "on", "yes"}


def _flag(name: str, environ=None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(name, "0").strip().casefold() in _TRUTHY


def ui_tools_enabled(environ=None) -> bool:
    """Whether client UI skills + tool-result feedback are enabled."""
    return _flag(UI_TOOLS_ENV, environ)


def ui_dry_run_enabled(environ=None) -> bool:
    """Whether UI skills only log intended actions instead of sending input."""
    return _flag(UI_DRY_RUN_ENV, environ)


UI_STOP_ON_INTENT_FAILURE_ENV = "LUMINE_UI_STOP_ON_INTENT_FAILURE"
UI_INTENT_RETRIES_ENV = "LUMINE_UI_INTENT_RETRIES"
_INTENT_RETRYABLE_ERRORS = (
    "ui_state_unknown", "not_in_main", "map_locate_failed",
    "ui_not_responding", "remote_error",
)


def stop_on_intent_failure(environ=None) -> bool:
    """Whether a failed instruction-routed skill stops the run instead of
    handing control to the model's raw mouse/keyboard loop.

    Default on: the free-roam model once offered Statue-of-Seven rewards on
    its own after a skill failure, which is an irreversible account action.
    """
    env = os.environ if environ is None else environ
    return env.get(UI_STOP_ON_INTENT_FAILURE_ENV, "1").strip().casefold() not in (
        "0", "false", "off", "no")


def intent_retries(environ=None) -> int:
    """Extra attempts for transient failures of the routed intent skill."""
    env = os.environ if environ is None else environ
    try:
        return max(0, min(3, int(env.get(UI_INTENT_RETRIES_ENV, "1"))))
    except (TypeError, ValueError):
        return 1


def intent_error_retryable(error) -> bool:
    return str(error or "") in _INTENT_RETRYABLE_ERRORS


_TELEPORT_RE = re.compile(
    r"^(?:请|麻烦|帮我|帮忙|现在|先|直接)*"
    r"(?:传送到|传去|传送至|前往|去)"
    r"(?:到)?"
    r"(?P<target>.+?)"
    r"(?:的)?(?:传送锚点|锚点|七天神像|神像|秘境|征讨领域)?"
    r"(?:那里|那边|附近|旁边)?"
    r"[。.!！?？\s]*$"
)
_RETURN_MAIN_RE = re.compile(
    r"(?:回到|返回|退出|退回|关掉|关闭|离开)"
    r"(?:游戏)?(?:的)?(?:主界面|主页面|大世界|当前界面|这个界面|当前页面|这个页面)"
    r"|退出当前界面|关掉这个界面|关闭当前界面"
)
_OBSERVE_RE = re.compile(
    r"(?:看看|看一下|查看|识别|判断|瞧瞧)(?:现在|当前|目前)?(?:是|在)?(?:什么|哪个|啥)?(?:界面|页面)"
    r"|识别当前界面|当前是什么界面|现在是什么界面"
)
_BAG_SCAN_RE = re.compile(
    r"(?:统计|统计一下|扫描|扫描一下|清点|盘点|列一下)(?:一下)?(?:我的|背包里的?|整个)?背包"
    r"|背包(?:全量)?(?:扫描|统计|清单|物品列表)"
)
_BAG_FIND_RE = re.compile(
    r"(?:找|找一下|找找|寻找|查找|查一查|查)(?:一下)?(?P<t1>[^，。,.!！?？]{1,20}?)"
    r"在(?:我的)?(?:背包|包里)(?:的)?(?:哪里|哪儿|什么位置|哪个位置|第几[页格行]?|哪一?[页格行])?"
    r"|(?P<t2>[^，。,.!！?？]{1,20}?)在(?:我的)?(?:背包|包里)(?:的)?(?:哪里|哪儿|什么位置|哪个位置|第几[页格行]?)"
    r"|(?:背包|包里)(?:里|中)?(?:找|找一下|找找|寻找|查|查一下|查查)(?:一下)?(?P<t3>[^，。,.!！?？]{1,20})$"
    r"|(?:找|找一下|找找|寻找|查找)(?:一下)?(?:背包|包里)(?:里|中)?(?:的)?(?P<t4>[^，。,.!！?？]{1,20})$"
)
_BAG_COUNT_RES = (
    re.compile(
        r"^(?:请问|请|帮我|帮忙|查一下|查查|查询|查|看看|看一下|告诉我|我想知道)*"
        r"(?:我的|背包里的?|背包中|背包)?(?P<target>[^，。,.!！?？\s]{1,20}?)"
        r"(?:在背包(?:里|中)?)?(?:还)?(?:有|剩)(?:多少|几个)(?:个|个呢|呢)?[啊呀吗？?。.!！\s]*$"
    ),
    re.compile(
        r"^(?:请问|请|帮我|帮忙|查一下|查查|查询|查|看看|看一下|告诉我|我想知道)*"
        r"(?:我的|背包里的?|背包中|背包)?(?P<target>[^，。,.!！?？\s]{1,20}?)"
        r"的?(?:数量|个数)(?:是)?(?:多少|几个)?[啊呀吗？?。.!！\s]*$"
    ),
)
_BAG_PAGE_WORDS = (
    ("材料", "material"), ("武器", "weapon"), ("圣遗物", "artifact"),
    ("养成道具", "characterdevelopmentitem"), ("养成", "characterdevelopmentitem"),
    ("食物", "food"), ("小道具", "gadget"), ("任务", "quest"),
    ("贵重物品", "preciousitem"), ("贵重道具", "preciousitem"), ("摆设", "furnishing"),
)
_BAG_TARGET_STOPWORDS = {
    "物品", "东西", "材料", "道具", "什么", "哪些", "多少", "数量", "装备", "武器",
    "背包", "我", "这个", "那个", "一下", "全部", "所有",
}
_BAG_TARGET_PREFIX_RE = re.compile(
    r"^(?:请问|请|帮我|帮忙|查一下|查查|查询|查|看看|看一下|找一下|找|找找|告诉我|我想知道|"
    r"我的|我|背包里的|背包中的|背包里|背包中|背包|的|一下)+"
)
_BAG_TARGET_SUFFIX_RE = re.compile(
    r"(?:在背包(?:里|中)?(?:哪里|哪儿|什么位置|第几[页格行]?)?|的?(?:数量|个数)|"
    r"(?:还)?有(?:多少|几个)(?:个)?|放在哪(?:里|儿)?|的)+$"
)
# Targets that indicate a gameplay instruction rather than a place to teleport.
_NON_PLACE_WORDS = (
    "打怪", "刷怪", "杀", "找", "采", "抓", "买", "卖", "做", "完成", "领",
    "对话", "切换", "打开", "关闭", "合成", "锻造", "烹饪", "强化", "升级",
    "背包", "地图", "任务", "委托", "哪里", "怎么", "什么", "这个", "那个",
    "拿", "取", "送", "交", "捡", "挖", "钓", "聊", "问", "附近", "旁边",
    "那里", "那边", "这里", "这边",
)
_GENERIC_TARGET_WORDS = {
    "传送锚点", "锚点", "七天神像", "神像", "秘境", "征讨领域", "传送点", "传送",
}


def _clean_target(value: str) -> str:
    target = (value or "").strip(" 「」『』“”\"'《》")
    target = re.sub(r"^(?:到|去|往)", "", target)
    target = re.sub(r"的(?:传送锚点|锚点|七天神像|神像|秘境|征讨领域)$", "", target)
    return target.strip(" 的")


def _is_generic_target(target: str) -> bool:
    return target in _GENERIC_TARGET_WORDS


def _clean_bag_target(value: str) -> str:
    target = (value or "").strip(" 「」『』“”\"'《》，。,.!！?？")
    for _ in range(2):
        target = _BAG_TARGET_PREFIX_RE.sub("", target)
        target = _BAG_TARGET_SUFFIX_RE.sub("", target)
        target = target.strip(" 的")
    return target


def _valid_bag_target(target: str) -> bool:
    if not target or len(target) > 20:
        return False
    if target in _BAG_TARGET_STOPWORDS:
        return False
    if any(word in target for word in ("多少", "几个", "哪些", "什么", "怎么样")):
        return False
    return True


def _route_bag(text: str, source: str):
    from lumine2_client.env.ui_skills import SkillCall

    if _BAG_SCAN_RE.search(text) and "背包" in text:
        args: dict = {}
        for word, page in _BAG_PAGE_WORDS:
            if word in text:
                args["page"] = page
                break
        return SkillCall("bag.scan", args, source)
    match = _BAG_FIND_RE.search(text)
    if match:
        target = _clean_bag_target(match.group("t1") or match.group("t2")
                                   or match.group("t3") or match.group("t4") or "")
        if _valid_bag_target(target):
            return SkillCall("bag.find", {"target": target}, source)
    for pattern in _BAG_COUNT_RES:
        match = pattern.match(text)
        if not match:
            continue
        target = _clean_bag_target(match.group("target"))
        if _valid_bag_target(target):
            return SkillCall("bag.count", {"target": target}, source)
    return None


def route_instruction(text: str, *, source: str = "intent"):
    """Map an obvious menu instruction to a ``SkillCall``, else ``None``."""
    if not text:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    # Imported lazily so importing this module never pulls in numpy/cv2.
    from lumine2_client.env.ui_skills import SkillCall

    if _RETURN_MAIN_RE.search(raw):
        return SkillCall("ui.return_main", {}, source)
    if _OBSERVE_RE.search(raw) and len(raw) <= 24:
        return SkillCall("ui.observe", {}, source)
    bag_call = _route_bag(raw, source)
    if bag_call is not None:
        return bag_call
    if "每日委托" in raw and re.search(r"完成|做|清|跑|处理|龙与山", raw):
        args = {"commission": raw}
        match = re.search(r"每日委托[“\"「『]?(?P<name>[^”\"」』\s，。、]+)", raw)
        if match and match.group("name") not in ("完成", "任务", "奖励"):
            args["commission"] = match.group("name")
        return SkillCall("daily.assist", args, source)
    match = _TELEPORT_RE.match(raw)
    if match:
        target = _clean_target(match.group("target"))
        if not target or len(target) > 16:
            return None
        if any(word in target for word in _NON_PLACE_WORDS):
            return None
        # "去...锚点" style phrases must not swallow whole sentences.
        if len(target) < 2:
            return None
        args = {"target": target}
        for marker, kind in (("七天神像", "statue"), ("神像", "statue"),
                             ("秘境", "domain"), ("征讨领域", "domain")):
            if marker in raw:
                args["kind"] = kind
                break
        return SkillCall("map.teleport", args, source)
    return None


UI_TOOL_PROMPT_SECTION = (
    "\n\n**界面技能工具（思考链工具调用）**\n"
    "需要完成多步菜单操作时，在 <|thought_start|> 的思考中输出一行："
    "<ui_call name=\"工具名\">{\"参数\":\"值\"}</ui_call>。"
    "可用工具：map.teleport（参数 target=锚点名/地区名，可选 region；客户端自动开图、匹配锚点、"
    "点选并核对面板面包屑、点击「传送」；目标不在当前地图视野时会自动改走 map.travel）；"
    "map.travel（参数 target=地区/锚点名，可选 region、kind=statue/waypoint/domain；"
    "客户端按传送点表解析坐标，自动缩放、拖动大地图到目标并点选锚点、面板核对、传送后用位置校验）；"
    "map.position（报告当前角色在世界地图上的坐标，无可选参数）；ui.observe（识别当前界面，无可选参数）；"
    "ui.return_main（关闭菜单/地图/弹窗回到主界面）；"
    "bag.scan（可选参数 page=材料/武器/圣遗物/养成道具/食物/小道具/任务/贵重物品/摆设；客户端自动打开背包、"
    "切页、滚动并识别每格物品与数量，返回汇总）；bag.count（参数 target=物品名；客户端按元数据定位背包页、"
    "扫描并累加同名格数量）；bag.find（参数 target=物品名，可选 click=true 打开详情）；"
    "quest.marker（打开地图识别紫色每日委托标记，返回世界坐标与最近传送锚点）；"
    "nav.walk（参数 x、y=世界坐标；基于小地图定位闭环走向目标）；"
    "dialog.auto（按 F 交互并自动推进对话，结束回到主界面）；"
    "daily.assist（一键辅助：回主界面→任务界面追踪指定委托（参数 commission=委托名）→定位每日委托标记→传送到最近锚点→自动走到任务点→自动对话；"
    "只在用户明确要求完成每日委托时使用）。"
    "背包数量/位置问题必须调用 bag.* 工具，不要凭印象或截图猜测数量。"
    "真正传送属于高影响操作：只有用户明确要求时才调用 map.teleport/map.travel，"
    "并在参数中带 \"confirm\":true（用户启动指令直接路由时不需要）；界面无法识别时不要盲按 ESC 或乱点。"
    "严禁执行与用户指令无关或不可逆的操作：供奉神像、全部供奉、购买、兑换、分解、合成消耗、"
    "消耗原石/相遇之缘/摩拉、祈愿等一律不要点；宁可停下并说明，也不要用裸鼠标乱点。"
    "当 <tool_result> 以 ok=false 结尾时，不要绕过工具用裸鼠标接管，"
    "可调用 ui.observe 确认界面（等加载结束后再试一次工具）或直接汇报失败原因。"
    "你只需给出目标名称；坐标、点击、翻页、滚动由客户端工具完成，不要在动作块里计算鼠标移动。"
    "每轮最多调用一个工具；工具执行后客户端会返回以 <tool_result> 开头的结果和新截图，"
    "请以 <tool_result> 为准，忽略此前对界面的猜测，再决定继续调用工具或输出动作。"
)

__all__ = [
    "UI_DRY_RUN_ENV", "UI_TOOL_PROMPT_SECTION", "UI_TOOLS_ENV",
    "route_instruction", "ui_dry_run_enabled", "ui_tools_enabled",
]
