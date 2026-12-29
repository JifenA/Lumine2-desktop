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
    "点选并核对面板面包屑、点击「传送」）；ui.observe（识别当前界面，无可选参数）；"
    "ui.return_main（关闭菜单/地图/弹窗回到主界面）。"
    "你只需给出目标名称；坐标、点击、翻页、滚动由客户端工具完成，不要在动作块里计算鼠标移动。"
    "每轮最多调用一个工具；工具执行后客户端会返回以 <tool_result> 开头的结果和新截图，"
    "请以 <tool_result> 为准，忽略此前对界面的猜测，再决定继续调用工具或输出动作。"
)

__all__ = [
    "UI_DRY_RUN_ENV", "UI_TOOL_PROMPT_SECTION", "UI_TOOLS_ENV",
    "route_instruction", "ui_dry_run_enabled", "ui_tools_enabled",
]
