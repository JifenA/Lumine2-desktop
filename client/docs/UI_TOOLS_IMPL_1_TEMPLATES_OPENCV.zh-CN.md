# 阶段一：模板 + OpenCV 工具链 · 代码修改大纲

> 对应分级：**现在就能做（只用模板 + OpenCV，地图锚点已验证）**
> 前置依据：`MAP_STEP1_REPORT.md`（锚点模板 24/24 命中、面板面包屑 OCR 1.00）、`BETTERGI_UI_TOOLS.zh-CN.md`
> 范围：界面状态感知、模板按钮点击、返回主界面、当前视野内 `map.teleport`（含面包屑校验和「传送」点击）、LLM 工具回灌框架。
> 不包含：ONNX 物品识别/背包扫描（阶段二）、地图瓦片定位/视野外寻址/自定义 YOLO（阶段三）。

## 1. 现状基线

| 文件 | 现有职责 | 本阶段关系 |
| --- | --- | --- |
| `server/sash/ui_service.py`（113 行） | FastAPI 8010：`/health`、`/ui/locate` | 扩展新路由，保持 `/ui/locate` 兼容 |
| `server/sash/ui_perception.py`（593 行） | `PerceptionEngine`：RapidOCR + `ui_templates/manifest.json` 图标模板（现仅 `close_x`） | 扩展模板角色与 `template` 指令；新增状态/地图模块不塞进该类 |
| `server/sash/ui_templates/` | `manifest.json` + `close_x.png` | 新增 `ui_assets/`（BetterGI 模板副本 + 清单），或环境变量指向外部目录 |
| `client/lumine2_client/env/ui_remote.py`（132 行） | `RemoteUiClient.locate()`、`plan_from_locate_response()` | 增 `observe()`、`map_markers()`、`click_template()` |
| `client/lumine2_client/env/ui_targeting.py`（555 行） | `<ui_click>`/`<ui_look>` 指令解析、文字点击、`click_client_point`、提示词片段 | 增 `<ui_call>` 解析、工具提示词、模板点击辅助 |
| `client/lumine2_client/env/ui_icons.py`（439 行） | 本地图标点击回退 | 无改动（保留回退） |
| `client/lumine2_client/run.py`（598 行） | 主循环：观察→推理→解析 UI 指令→发点击 | 增技能触发/暂停/恢复、`<tool_result>` 回灌 |
| `client/lumine2_client/cli.py`（243 行） | 启动、环境变量读取、预热 | 增新开关与参数 |
| `client/lumine2_client/env/game_env.py` | `observe()`、`ui_click()`、`_set_key()` | 技能层直接复用，新增少量按键/等待封装 |
| 测试 | `server/tests/test_ui_perception.py`、`client/tests/test_ui_remote.py` 等 | 新增状态/地图/技能测试与回放用例 |

已验证素材（本地回放固定样本）：
- 地图：`.workbuddy/wiki_icons/map/live_frame.png`、`map_after_click.png`、`map_hover.png`、`match_results.json`
- 背包：`.workbuddy/wiki_icons/bag/bag_frame.png`
- 远程抓帧/点击工具：`.workbuddy/ui_click/remote_src/ui_click_probe.py`、`.workbuddy/wiki_icons/map/remote/map_probe.py`

## 2. 改动文件总览

| 文件 | 类型 | 内容 |
| --- | --- | --- |
| `tools/import_bettergi_assets.py` | 新增 | 从 BetterGI 仓库/目录复制选定 PNG 并生成 `manifest.json`（带 md5，支持重跑） |
| `server/sash/ui_assets/manifest.json` + PNG | 新增（gitignore 可选） | 模板清单：角色 `state`/`button`/`icon`、别名、阈值、ROI、状态组合规则；也可用 `LUMINE_UI_ASSETS_DIR` 指向外部目录 |
| `server/sash/ui_assets.py` | 新增 | 模板/状态规则加载、1920×1080 缩放、ROI 裁剪、单模板多尺度匹配（带缓存） |
| `server/sash/ui_state.py` | 新增 | `observe(frame)`：界面分类、背包页签、大地图缩放/地底、模板命中列表 |
| `server/sash/ui_map.py` | 新增 | `markers(frame)`：锚点/神像/秘境模板多尺度匹配；`panel_fields(ocr_items)`：标题/面包屑/传送/关闭；`big_map_scale()` |
| `server/sash/ui_perception.py` | 修改 | manifest 支持 `role` 分组；`/ui/locate` 增加 `kind="template"` 指令；`detect_icons` 仅用 `role=icon` 模板 |
| `server/sash/ui_service.py` | 修改 | 新增 `POST /ui/observe`、`POST /map/markers`、`POST /ui/click_template`；`/health` 报告资产与状态检测器 |
| `client/lumine2_client/env/ui_remote.py` | 修改 | `observe()`、`map_markers()`、`click_template()` 及响应标准化 |
| `client/lumine2_client/env/ui_names.py` | 新增 | 名称归一化、地区别名表、模糊匹配（处理 OCR 形近字） |
| `client/lumine2_client/env/ui_skills.py` | 新增 | `SkillResult`、`UiSkillRuntime`、`ui.observe`、`ui.return_main`、`map.teleport`（v1） |
| `client/lumine2_client/env/ui_intent.py` | 新增 | 用户指令/模型 `<ui_call>` → 技能调用路由（兜底，不依赖模型格式遵循） |
| `client/lumine2_client/env/ui_targeting.py` | 修改 | `parse_ui_calls()`、`UI_TOOL_PROMPT_SECTION` |
| `client/lumine2_client/run.py` | 修改 | 技能触发时机、暂停推理/6-action、执行技能、`<tool_result>` 合并进观察并恢复循环 |
| `client/lumine2_client/cli.py` | 修改 | `LUMINE_UI_TOOLS`、`LUMINE_UI_DRY_RUN`、`LUMINE_UI_ASSETS_DIR` 等开关读取与日志 |
| `client/docs/UI_SKILLS.md`（或扩充 `CONFIGURATION`） | 新增 | 环境变量、工具清单、结果格式说明 |
| `server/tests/test_ui_assets.py` / `test_ui_state.py` / `test_ui_map.py` | 新增 | 离线帧回放与合成图单测 |
| `client/tests/test_ui_remote.py`（扩充）、`test_ui_skills.py`、`test_ui_intent.py` | 新增/修改 | 假 GameEnv + 桩 sidecar 的端到端状态机测试 |
| `.workbuddy/wiki_icons/map/remote/skill_probe.py` | 新增（测试脚本） | 远程干跑：只做 observe / 点锚点+OCR 面板 / 关闭面板，不点「传送」；完整传送需显式允许 |

## 3. 资产导入与清单（`ui_assets`）

### 3.1 首批需要的模板（来自 BetterGI，1920×1080 基准）

| 分组 | 模板（BetterGI 路径） | 用途 | 初始阈值 |
| --- | --- | --- | --- |
| state | `Element/Assets/1920x1080/paimon_menu.png` | 主界面 | 0.85 |
| state | `QuickTeleport/Assets/1920x1080/MapScaleButton.png`、`MapSettingsButton.png` | 大地图 | 0.85 |
| state | `QuickTeleport/.../MapUndergroundSwitchButton.png`、`MapUndergroundToGroundButton.png` | 地底图层 | 0.85 |
| state | `QuickTeleport/.../MapCloseButton.png` | 任意可关闭菜单 | 0.85 |
| state | `AutoSkip/Assets/1920x1080/disabled_ui.png` | 对话中 | 0.85 |
| state | `Element/.../in_domain.png`、`party_btn_choose_view.png`、`prompt_dialog_left_bottom_star.png` | 秘境/队伍/提示弹窗 | 0.85 |
| state | `Element/.../bag_{weapon,food,material,quest,preciousitem,furnishing,gadget,characterdevelopmentitem,artifact}_checked.png` | 背包页签（选中态即页面判定） | 0.85 |
| button | `Element/.../btn_white_confirm.png`、`btn_white_cancel.png`、`btn_black_confirm.png`、`btn_black_cancel.png`、`btn_online_yes.png`、`btn_online_no.png`、`page_close_white.png`、`btn_claim_encounter_points_rewards.png`、`btn_exit_door.png`、`btn_artifact_salvage.png`、`btn_artifact_salvage_confirm.png`、`key_space.png`、`key_x.png` | 通用按钮点击（中文/英文界面均可） | 0.85 |
| map | `QuickTeleport/.../TeleportWaypoint.png`（30×43）、`StatueOfTheSeven.png`、`Domain.png`、`Domain2.png`、`GoTeleport.png`、`MapChoose.png` | 地图标记与传送按钮 | 0.92（锚点） |
| icon | 现有 `close_x.png` | 保留 `/ui/locate` 旧行为 | 0.68 |

> 注意：`Element` 的 `bag_*_checked.png` 命名与实际页签一一对应，导入脚本以清单为准；页签中文名映射写在 manifest 的 `page_label` 里（武器/圣遗物/养成道具/食物/材料/小道具/任务/贵重物品/摆设）。

### 3.2 `server/sash/ui_assets/manifest.json` 结构

```json
{
  "reference_size": [1920, 1080],
  "templates": {
    "paimon_menu": {
      "file": "Element/paimon_menu.png",
      "role": "state",
      "threshold": 0.85,
      "roi": [0, 0, 260, 260],
      "aliases": ["派蒙菜单", "主界面图标"]
    },
    "map_scale_button": {
      "file": "QuickTeleport/MapScaleButton.png",
      "role": "state",
      "threshold": 0.85,
      "roi": [0, 0, 260, 1080]
    },
    "teleport_waypoint": {
      "file": "QuickTeleport/TeleportWaypoint.png",
      "role": "map_marker",
      "class": "teleport_waypoint",
      "threshold": 0.92,
      "scales": [0.70, 1.40, 0.05]
    },
    "bag_material_checked": {
      "file": "Element/bag_material_checked.png",
      "role": "bag_tab",
      "page": "material",
      "page_label": "材料",
      "threshold": 0.85,
      "roi": [0, 0, 280, 1080]
    }
  },
  "states": {
    "in_main_ui": {"all": ["paimon_menu"], "none": ["revive_prompt"]},
    "in_big_map": {"any": ["map_scale_button", "map_settings_button"]},
    "in_talk": {"any": ["talk_disabled_ui"]},
    "closable": {"any": ["map_close_button"]},
    "in_domain": {"any": ["in_domain"]},
    "party_view": {"any": ["party_btn_choose_view"]},
    "prompt_dialog": {"any": ["prompt_dialog_left_bottom_star"]}
  }
}
```

规则：
- `roi` 为 1920×1080 参考坐标，实际帧按 `scale = frame_w / 1920` 缩放（若帧高/宽比偏离 16:9 则先等比缩放到参考坐标系再映射回原帧点）。
- 匹配统一走 `ui_assets.match_one(frame, spec)`：灰度 + 可选 alpha/绿色掩膜（PNG 透明通道转掩膜）+ `TM_CCORR_NORMED` 局部峰值采样（吸取本次教训：阈值过滤后直接 `np.where` 会产生上千候选导致 NMS 卡死，必须先取局部峰值）。
- 模板清单变更 mtime 缓存（沿用 `load_templates` 模式）。

### 3.3 导入脚本 `tools/import_bettergi_assets.py`

```
python tools/import_bettergi_assets.py --bettergi-repo F:/github/better-genshin-impact --out server/sash/ui_assets
```
- 读取内置 `BETTERGI_ASSET_LIST`（上表路径），复制到 `ui_assets/<分组>/<原名>.png`。
- 生成统一 `manifest.json`（保留已有手工别名/阈值覆盖，新增项按默认值写入），记录每文件 md5。
- `--check` 只校验缺失/变更；`--out` 默认位于 `server/sash/ui_assets`，可被 `LUMINE_UI_ASSETS_DIR` 覆盖（便于不把 GPL/米哈游素材提交进仓库）。
- 只读引用 BetterGI 仓库，不修改它；许可证说明写在脚本 docstring。

## 4. Sidecar（8010）改动

### 4.1 `server/sash/ui_assets.py`

```python
@dataclass(frozen=True)
class TemplateSpec:
    key: str; role: str; image_path: Path; threshold: float
    roi: tuple[int,int,int,int] | None; aliases: tuple[str, ...]
    scales: tuple[float, float, float] | None  # (start, end, step)
    meta: dict  # class / page / page_label ...

@dataclass(frozen=True)
class AssetPack:
    reference_size: tuple[int, int]
    templates: dict[str, TemplateSpec]
    states: dict[str, dict]

def load_assets(dir_or_none=None) -> AssetPack          # mtime 缓存
def frames_scale(frame_w: int, frame_h: int, ref=(1920,1080)) -> float
def scale_box(box, scale) -> tuple[int,int,int,int]
def match_template(frame, image, *, threshold, roi=None, scales=(1.0,1.0,0.0), mask_alpha=True) -> Hit | None
def match_by_role(frame, pack, roles: set[str]) -> dict[str, Hit]   # 一次只跑该角色模板
```

- `Hit = {"key","score","bbox":[x0,y0,x1,y1],"point":[cx,cy],"scale":s}`。
- 所有坐标输出用原帧像素，不暴露缩放后坐标。
- 兼容现有 `ui_templates/manifest.json`：`ui_perception.load_templates()` 若没配 `role` 默认 `icon`；新 `/ui/locate` 可通过 `LUMINE_UI_ASSETS_DIR` 同时加载 `ui_assets` 的 `icon` 组（或保持独立，避免图标库膨胀影响 `/ui/locate` 延迟）。

### 4.2 `server/sash/ui_state.py`

```python
def observe(frame, pack, *, ocr_items=None, want=None) -> dict
```

判定顺序（与 BetterGI `WhichGameUi` 一致并扩展）：

1. `in_talk` → `ui.category = "talk"`
2. `in_big_map` → `"big_map"`
3. 任一 `bag_*_checked` 命中 → `"bag"`（附 `bag_page` 与 `bag_page_label`）
4. `in_main_ui` → `"main"`
5. `closable` 或 `prompt_dialog`/`party_view` → `"menu"`（附命中的关闭/弹窗标记）
6. `in_domain` → `"domain"`
7. 否则 `"unknown"`

返回契约：

```json
{
  "frame_size": [1920, 1080],
  "ui": {
    "category": "big_map",
    "flags": {
      "in_main_ui": false, "in_talk": false, "in_big_map": true,
      "closable": true, "in_domain": false, "party_view": false,
      "prompt_dialog": false, "revive_prompt": false, "bag_tab": null
    }
  },
  "bag_page": null,
  "bag_page_label": null,
  "templates": [{"key": "map_scale_button", "score": 0.97, "bbox": [..], "point": [..]}],
  "map": {"is_big_map": true, "underground": false, "scale_level": 4.4},
  "ms": {"templates": 62.0, "ocr": 0.0, "total": 62.0}
}
```

- `want` 支持 `["state","templates","texts","map"]`；`texts` 走 `PerceptionEngine.ocr`（复用，避免重复 OCR）。
- `/ui/observe` 默认不跑 OCR（纯模板约 50–150ms），`want` 含 `texts`/`map.scale` 时才跑；若上层同时需要文字，一次调用传 `want=["state","texts","map_panel"]`。
- 阈值与 ROI 全部来自 manifest；ROI 未标时默认全屏（注意性能：全屏模板数量控制在 ~12 个以内或补 ROI）。
- `revive_prompt` 的确认按钮 + OCR 文字判定可后置；首版先用 `btn_white_confirm`/模板存在性近似，标注 TODO。

### 4.3 `server/sash/ui_map.py`

```python
DEFAULT_MARKERS = ("teleport_waypoint", "statue_of_the_seven", "domain", "domain2")

def markers(frame, pack, *, classes=None, scales=None, threshold=None) -> dict
def panel_fields(ocr_items) -> dict
def big_map_scale(frame, pack) -> dict
```

`markers()` 算法（沿用已验证脚本 `.workbuddy/wiki_icons/map/map_template_match.py`，整理进服务）：

1. 灰度化 + 模板 alpha 掩膜 → `TM_CCORR_NORMED`；默认 `scales = 0.70..1.40 step 0.05`；阈值取 manifest（锚点 0.92）。
2. 每尺度取局部峰值（最多 60 个，抑制窗 `tw×th`），跨尺度按中心距离 `nms_radius=22px` 去重。
3. 过滤禁区：右侧面板区 `x > 1428`（面板展开时）、顶部资源条 `y < 80`、左上通知浮层区（可参数化）；返回按置信度/区域筛选后的 Markers。
4. 颜色复核可选：alpha 掩膜下模板/帧 RGB 余弦，`score_color < 0.85` 丢弃（主要用于神像/秘境降误检，锚点可先不启用）。

返回：
```json
{
  "frame_size": [1920,1080],
  "big_map": {"scale_button": [x,y,w,h], "scale_level": 4.4, "underground": false},
  "markers": [
    {"class": "teleport_waypoint", "score": 0.971, "scale": 1.05,
     "bbox": [1707,622,1739,667], "point": [1723,644]}
  ],
  "classes_requested": ["teleport_waypoint", "statue_of_the_seven", "domain", "domain2"],
  "ms": {"markers": 780.0, "total": 790.0}
}
```

`panel_fields(ocr_items)`：
- `title`：匹配含「传送锚点 / 七天神像 / 秘境 / 征讨领域」等标题（取最高分；
  可用模板 `panel_title` 区 OCR 坐标过滤 `x>1420`）。
- `breadcrumb`：在面板区（`x > 1420` 且 `y` 约 90–150）找地区路径文本，拼接相邻文本（本次实测 OCR 直接给出 `璃月地中之盐` 1.00）；同时输出原始 `breadcrumb_items`。
- `confirm`：文字匹配「传送」（并在面板底部 `y>900, x>1400` 范围）；返回 bbox/center。
- `close`：面板关闭按钮（`x > 1800, y < 90` 的 OCR `X`，或 `MapCloseButton` 模板）。

### 4.4 `server/sash/ui_service.py` 路由

```python
@app.post("/ui/observe")        # {"image", "want": ["state","templates","texts"], "include_map": true}
@app.post("/map/markers")       # {"image", "classes"?, "scales"?, "threshold"?}
@app.post("/ui/click_template") # {"image", "target": "<template_key|alias>", "roi"?} -> 单模板定位 plan
```
- `/ui/locate` 增加指令 `{"kind":"template","target":"btn_white_confirm"}`（缺省行为不变）；`kind=click` 的图标回退可继续走 `find_template_by_description` 匹配到 `role in ("icon","button")` 的模板别名。
- `/health` 增加：
  ```json
  "assets": {"dir": "...", "templates": 42, "groups": {"state": 20, "button": 12, "map_marker": 4}},
  "capabilities": ["ui.observe", "map.markers", "ui.locate", "ui.click_template"]
  ```
- 线程安全：模板匹配无共享可变状态；OCR 仍走 `PerceptionEngine._infer_lock`；大图多尺度搜索用 `run_in_threadpool`，并加单请求 10s 超时与 32MB body 限制。
- 预热：`lifespan` 里除 OCR 外加一次空帧 `observe`/`markers`（触发 OpenCV 缓存/模板解码），并把 `ui_assets` 加载失败记录在 `warmup_error` 而不阻止服务启动。

## 5. 客户端改动

### 5.1 `client/lumine2_client/env/ui_remote.py`

```python
class RemoteUiClient:
    def observe(self, frame, *, want=("state",), include_map=False, timeout=None) -> dict
    def map_markers(self, frame, *, classes=None, scales=None, threshold=None, timeout=None) -> dict
    def click_template(self, frame, target, *, roi=None, timeout=None) -> dict | None   # 返回 plan 或 None
```
- 复用现有 `encode_frame` JPEG 92；请求/响应做最小字段校验并抛出 `RuntimeError`（沿用 `locate` 风格）。
- `health()` 增加 `capabilities` 检查：旧 sidecar 没有 `/ui/observe` 时客户端自动降级为仅 `/ui/locate` 模式并打印警告。

### 5.2 `client/lumine2_client/env/ui_names.py`

```python
REGION_ALIASES = {  # OCR 形近字/简称 → 标准名（可持续补）
  "器块坡": "翠玦坡", "绿华池": "渌华池", "达达乌快": "达达乌帕", "雪葬之都旧宫": "雪葬之都·旧宫",
}
def normalize_name(s: str) -> str          # 去空白/标点、繁简暂不处理
def name_matches(target: str, ocr_text: str, *, threshold=0.72) -> tuple[bool, float]
    # 1) normalize + alias 替换；2) 互相包含 → 1.0（如「地中之盐」⊂「璃月地中之盐」）；
    # 3) difflib.SequenceMatcher ratio >= threshold
```
- 供 `map.teleport` 的面包屑比对和后续 `bag.find` 复用。

### 5.3 `client/lumine2_client/env/ui_skills.py`

```python
@dataclass
class SkillCall:
    name: str
    args: dict
    source: str  # "intent" | "ui_call" | "cli"

@dataclass
class SkillResult:
    ok: bool
    tool: str
    summary: str
    data: dict | None = None
    error: str | None = None
    next_hints: list[str] = field(default_factory=list)

class UiSkillRuntime:
    def __init__(self, game, remote, *, dry_run=False, logger=print, regions=None)
    # 基础动作
    def capture(self, *, after_frame_id=None) -> np.ndarray      # 走 game.observe()/_read_observation 取最新帧
    def press(self, key: str, hold_ms=45)                       # 先确保无残留按键；复用 windows_input.set_key
    def click_point(self, point, frame_size, *, bbox=None, reference=None) -> dict  # 走 game.ui_click
    def wait(self, seconds: float) -> None
    def wait_stable(self, *, timeout=1.5, diff_threshold=...) -> np.ndarray  # 连续帧差收敛（简单版）
    def observe(self, frame, **want) -> dict
    def find_template_plan(self, frame, target) -> dict | None
    # 技能入口（按名字注册）
    def run(self, call: SkillCall) -> SkillResult
```

技能一：`ui.observe`
- 输入：无（或 `want`）。
- 行为：capture → `/ui/observe`（want 含 state/templates；可选 texts），返回 `SkillResult(ok=True, tool="ui.observe", summary="当前在大地图（缩放 4.4），可见 24 个锚点，屏幕文字 26 条"...)`。

技能二：`ui.return_main`
- 伪代码：
  ```python
  for attempt in range(6):
      frame = capture(); obs = observe(frame, want=("state",))
      cat = obs["ui"]["category"]
      if cat == "main": return ok(summary="已回到主界面")
      if cat == "talk":
          press("space"); or click_text("跳过/继续")  # 先只实现 ESC/点击空白
      elif cat == "big_map" or cat == "bag" or cat == "menu":
          # 优先点 page_close_white / map_close_button 模板，否则按 esc
          hit = obs["templates"] 里 close 类命中
          if hit: click_point(hit.point)
          else: press("esc")
      elif cat == "unknown":
          press("esc")
      wait(0.5); verify frame changed or category changed
  return fail("return_main_failed", hints=["当前界面无法识别，请人工查看"])
  ```
- 确认弹窗（`prompt_dialog`）时先识别 `btn_black_cancel/btn_white_cancel` 点击取消，避免误退出；`revive_prompt` 不在本技能处理范围（返回失败提示）。

技能三：`map.teleport`（v1：当前视野内）
- 参数：`{"target": "地中之盐", "region": "璃月"?, "max_candidates": 8}`。
- 状态机：
  ```
  1. frame/obs=observe → 若 bag/menu → ui.return_main 逻辑按 ESC（保留地图已打开分支）
     若 talk → 失败提示；若 main → press("m")；若 big_map → 继续；其他 → 失败 ui_state_unknown
  2. 等 0.8s，capture → observe 确认 in_big_map（最多重试 2 次 M）
  3. 循环候选（每次重新 /map/markers，避免面板打开后地图位移）：
     m = markers(frame) 中 class=teleport_waypoint（可含 statue/domain，按 target 类型决定）
     候选排序：距屏幕中心近者优先 / 或在 target 含区域名时用 OCR 地区标签位置粗排（可选）
     对前 max_candidates 个：
       a. click_point(m.point)（dry_run 时只记录）
       b. wait 0.55–0.9s（等面板动画）→ capture
       c. obs2 = /ui/observe(want=["texts"]) → panel_fields(texts)
       d. if panel.title 为空: 可能未点中/地图移动 → 跳过
       e. matched = name_matches(target, panel.breadcrumb) or (region and region in breadcrumb and 子名匹配)
          - 若 target 含「传送锚点」等泛称，只按 region 匹配
       f. if matched:
            plan = panel.confirm（OCR「传送」）→ 若 None 用模板 GoTeleport/OCR 重试
            if dry_run: return ok(summary=f"将传送至 {breadcrumb}", data={...}, dry_run=True)
            click_point(plan.point, bbox=plan.bbox)
            等待离开地图：每 0.4s capture/observe 最多 12s：
               in_big_map 仍 true 且 panel 仍在 → 继续等；出现 loading/未知但 not big_map → 继续等；
               一旦 in_main_ui 或 (not in_big_map and not closable) → 成功，再等待 1s 取干净帧
            return ok(summary=f"已传送到 {breadcrumb}", data={marker, breadcrumb, title, ...})
          - 否则：点面板关闭（panel.close 或 MapCloseButton 模板）→ wait 0.4s → 重新 capture/markers → 下一个候选
  4. 返回 fail("target_not_found_in_view", next_hints=["需要地图移动/缩放（阶段一 M5 或阶段三）"])
  ```
- 细节约定：
  - 每次点击前校验 `game.focus_state()`/前台窗口；焦点丢失直接失败，不盲点。
  - 点击后若画面 ROI 完全无变化（frame diff），允许一次重点击（防点击丢失），最多 2 次。
  - 所有等待用「轮询条件 + 超时」而非固定 sleep；日志逐步记录候选、面板 OCR、匹配分。
  - `dry_run` 不执行真实点击（或只做无害的点击锚点+立即关面板？建议完全无点击，用 `click_point` 返回假 plan 记录坐标），远程首测用 `map_probe.py` 既定模式单独验证点击。

### 5.4 `ui_intent.py` 与 `ui_targeting.py`

- `ui_targeting.parse_ui_calls(text)`：宽松解析 `<ui_call name="map.teleport">{"target": "..."}</ui_call>`（容忍大小写、单引号、JSON 不合法时退回正则抓 `target`）；返回 `[SkillCall]`。模型不稳时仍可用。
- `ui_intent.route_instruction(text) -> SkillCall | None`（只在 `LUMINE_UI_TOOLS=1` 启用）：
  - 匹配「传送到?(.+?)(锚点|七天神像|秘境)?$」「去(.+?)的传送锚点」→ `map.teleport`；需过滤明显非地图语句，规则尽量保守，可先用正则 + 地名表（地区名表从配置/词表加载）。
  - 匹配「回到主界面/退出当前界面/关掉这个界面」→ `ui.return_main`。
  - 匹配「看看(现在)?(在)?什么界面/识别当前界面」→ `ui.observe`。
- `UI_TOOL_PROMPT_SECTION`（追加到 system prompt）：简洁列出可用工具名与调用格式、强调“目标名由你说，坐标/点击由客户端完成”；保留现有 `UI_CLICK_PROMPT_SECTION` 兼容 `<ui_click>/<ui_look>`。
- 环境变量：`LUMINE_UI_TOOLS=1` 启用技能与工具路由；`0` 保持现状；`LUMINE_UI_DRY_RUN=1` 技能点击改为记录。

### 5.5 `run.py` 集成（关键）

触发点（按优先级）：
1. 启动时：`args.instruction` → `ui_intent.route_instruction()` 命中则在开始 6-action 推理前先执行技能，把结果写入初始上下文/日志；
2. 推理轮：拿到 `record.thought` 后，除现有 `<ui_click>/<ui_look>` 外，解析 `<ui_call>`；若有则执行技能。

执行门控（避免与 6-action/推理并发冲突）：
```
pause_new_inference()               # 不再提交新的 observation（或标记 skill_pending）
wait_inflight_action_done()         # 等当前执行中的 6-action 片段结束并释放按键
result = skill_runtime.run(call)    # 内部完成 截图→RPC→点击→等待→校验
frame = capture_fresh()             # 技能结束后的新观察
tool_text = format_tool_result(result)   # <tool_result name=".." ok="..">{"summary":..,"data":..}</tool_result>
# 注意 server/_parse_user_content 只保留最后一条 text part → 把原提示/新截图说明与 tool_text 合并为一条 text
resume_inference_with(frame, tool_text)   # 工具调用轮不走 refresh_action；下一轮带新截图+工具结果作为 user 文本
```
- 若当前轮动作块为空（工具轮通常 `action_refresh_required` 或空动作），不要触发 action-only 刷新；沿用 `ui_tool_experiment` 的结论：工具轮不能用 `refresh_action`，否则模型无法继续思考。
- 工具结果格式（单行 JSON，控制长度；明细截断）：
  ```xml
  <tool_result name="map.teleport" ok="true">{"summary":"已传送到 璃月·地中之盐","data":{"breadcrumb":"璃月地中之盐","marker":{"point":[937,407]},"attempts":1}}</tool_result>
  ```
  文本前可加一句「以下为客户端工具实测结果，以此为准，忽略此前对界面的猜测」。
- 日志：在 `observations` 记录 `record["ui_skill"] = {"name":..., "args":..., "result":...}`，并打印 `[ui_skill] ...`。
- 失败/超时安全：技能超时（阶段一 M5 时由 30s 上调为 90s，阶段二 M5 背包实测后再上调为默认 120s；单次 sidecar 请求默认 45s）强制放弃并恢复主循环；`ui.return_main` 失败时打印人工介入提示，不继续盲操作。

### 5.6 `cli.py`

- 读取并保存开关：
  - `LUMINE_UI_TOOLS`（默认 0，兼容旧行为）
  - `LUMINE_UI_DRY_RUN`（默认 0）
  - `LUMINE_UI_ASSETS_DIR`（传给 sidecar 由 sidecar 自己读；客户端只显示 health 里资产状态）
- 启动时若 `LUMINE_UI_TOOLS=1` 且 remote 不可用 → 打印错误并退出或降级（明确选择：降级为旧模式并警告更安全）。
- README/CONFIGURATION 增补说明与回滚方法。

## 6. 测试计划与验收

### 6.1 服务端单测（无网络、无 OCR 可用 stub）

| 测试文件 | 用例 | 期望 |
| --- | --- | --- |
| `test_ui_assets.py` | manifest 加载、mtime 缓存、scale_box、ROI 缩放、透明掩膜匹配、局部峰值 NMS | 合成图命中；不因多个候选卡死（性能回归） |
| `test_ui_state.py` | `live_frame.png`(地图) → `big_map`、scale_button 命中、scale_level≈4.4；`map_after_click.png` → `big_map`+`closable`、panel 字段正确；`bag_frame.png` → `bag`/`material`；纯色图 → `unknown` | 各帧分类正确；面板 OCR 字段 `title=传送锚点`、`breadcrumb=璃月地中之盐`、`confirm=传送` |
| `test_ui_map.py` | `live_frame.png` `markers()` 命中 24 个 `teleport_waypoint`（误差 ≤1 个，人工对照 `anchor_candidates`），右侧面板区域被过滤；`map_after_click.png` 面板左侧 ≥18 个；`Domain` 结果有记录 | 召回 24/24，0 误检（对照表）；耗时记录 < 1.5s（CPU） |
| `test_ui_service.py` | FastAPI TestClient：`/ui/observe`、`/map/markers`、`/ui/click_template`、错误入参 400、`/health.capabilities` | 状态码与 schema；旧 `/ui/locate` 回归不坏 |

使用固定样本时可直接引用 `.workbuddy/wiki_icons/map/*.png`、`bag_frame.png`（测试内跳过不存在则 skip，CI 可把样本 copy 到 `server/tests/data/ui/`）。

### 6.2 客户端单测（假 GameEnv + 桩 RemoteUiClient）

- `test_ui_skills.py`
  - `ui.return_main`：菜单/背包/地图/对话不同起始状态，按 ESC/模板按钮能回到 `main`；失败路径返回 `ok=False`。
  - `map.teleport`：假 remote 返回 24 markers；目标「地中之盐」在第 5 个候选的面包屑「璃月地中之盐」命中 → 验证点击序列（锚点→传送）、等待状态转换、返回 summary；前面候选面包屑不匹配时先点关闭再试下一个；`dry_run` 不产生点击。
  - 焦点丢失、远端 500、超时、面板无 OCR 字段时的失败/重试路径。
- `test_ui_intent.py`：指令路由正例/反例（“传送到地中之盐的传送锚点”“去青墟浦”“帮我打怪”不路由）。
- `test_ui_remote.py`（扩充）：新方法请求格式/schema 校验/旧服务缺能力报错。
- `test_ui_targeting.py`（扩充）：`parse_ui_calls` 正常/畸形 JSON/多标签。

### 6.3 远程验证（klvf-16，计划任务方式）

| 步骤 | 脚本 | 是否改变游戏状态 | 通过标准 |
| --- | --- | --- | --- |
| 1 | `skill_probe.py --dry-run` | 否（只抓帧/无点击） | observe 判 `big_map`；markers 24；面板打开态判 `closable` |
| 2 | `skill_probe.py --observe-map-panel` | 是（只点锚点+关闭面板） | 面包屑 OCR 正确、关闭面板后回到 big_map |
| 3 | `skill_probe.py --teleport 地中之盐`（需用户明确同意） | 是（真实传送） | 从地图/主界面任意状态开始，最终 `in_main_ui=true`，日志显示面包屑匹配与传送点击 |

## 7. 实施里程碑

| 里程碑 | 内容 | 验收 |
| --- | --- | --- |
| M0 | 资产导入工具 + manifest + `ui_assets.py` + 单测 | 选定 42 张模板可加载；合成图匹配通过 |
| M1 | `ui_state.py` + `/ui/observe` | 地图/面板/背包三张样本分类与面板字段全对；耗时达标 |
| M2 | `ui_map.py` + `/map/markers` + `/ui/click_template` | 锚点 24/24；`click_template` 能定位 `page_close_white` 等 |
| M3 | 客户端 `ui_remote` + `ui_skills`（observe/return_main/map.teleport）+ 单测 | 假环境状态机测试全过；dry-run 日志可读 |
| M4 | `run.py` 技能门控 + `<ui_call>`/意图路由 + `<tool_result>` 回灌 | 离线 stub 模型 E2E：指令→技能→结果回灌；真实 8000 服务短测不崩 |
| M5 | 远程验证（probe → 真实传送需同意）；可选地图缩放/拖拽寻址 | 第 6.3 节全过；失败可安全退出不误操作 |

## 8. 风险与回滚

- **资产缺失/不可用**：`ui_assets` 不存在时 `/ui/observe`、`/map/markers` 返回 503 + 明确错误，客户端自动回退旧 `/ui/locate` 模式；`LUMINE_UI_TOOLS=0` 一键回滚。
- **模板误检**：全部状态判定需多信号组合（状态规则 `all/none/any`），单模板命中不直接下结论；阈值与 ROI 从 manifest 可热调（重启生效）。
- **面板位移/遮挡**：`map.teleport` 每轮重新匹配 markers，不缓存坐标；面板区域禁区固定 `x>1428` 需按实测更新。
- **性能**：避免把全部状态模板塞进 `/ui/locate` 的 `detect_icons`；`/ui/observe` 模板数量与 ROI 控制预算 < 200ms 目标；`/map/markers` 仅跑请求的 marker 类，多尺度峰值采样避免候选爆炸。
- **许可**：BetterGI 代码 GPLv3、模板/图标版权属米哈游；本阶段只复制素材并以 Python 重写逻辑，素材目录不提交进公开仓库（`LUMINE_UI_ASSETS_DIR` 指向本地副本）；如需对外分发需按 `BETTERGI_UI_TOOLS.zh-CN.md` 的许可注意事项评估。

## 9. 实现状态（2026-12-29，M0–M2 已完成）

- **M0**：`tools/import_bettergi_assets.py` 从 BetterGI 仓库导入 38 张模板并生成 `server/sash/ui_assets/manifest.json`（模板目录已 gitignore，可用 `LUMINE_UI_ASSETS_DIR` 覆盖）；`server/sash/ui_assets.py` 完成加载/ROI/缩放/局部峰值 NMS/颜色余弦校验。实测要点：状态与按钮模板用 `TM_CCOEFF_NORMED`，地图标记（`TeleportWaypoint` 等）用 `TM_CCORR_NORMED` + 颜色余弦（`metric` 字段区分）；标记缩放范围收窄为 0.85–1.20；`in_domain` 阈值 0.985、神像 0.97 以避免样本帧误检。
- **M1**：`server/sash/ui_state.py` + `POST /ui/observe`：地图帧 → `big_map`（107ms，命中 `map_scale_button` 0.916 / `map_settings_button` 0.967 / `map_close_button` 0.995，`zoom_slider_y=540`、`zoom_ratio=0.5`，`scale_level` 待标定）；打开面板帧 → `big_map`；背包帧 → `bag` / `material`（`bag_material_checked` 1.000）。`want` 支持 `state/templates/buttons/map/texts/panel`。
- **M2**：`server/sash/ui_map.py` + `POST /map/markers`、`POST /ui/click_template`、`/ui/locate` 的 `kind="template"`：
  - 地图帧 `teleport_waypoint` 命中 **24/24**（PNG 与 JPEG92 均为 24，耗时约 0.5s；`panel_open=true` 时过滤右侧面板区，面板帧命中 18 个）；神像 3、秘境 ≥6。
  - 面板 OCR（真实 HTTP + JPEG92 + RapidOCR）输出：`title=传送锚点`、`breadcrumb=璃月地中之盐`、`confirm=传送` [point 1691,1008]、`close=X` [point 1878,37]（全屏 OCR 约 8–10s，是当前瓶颈，M3 可改为面板 ROI OCR 或换 OCR 后端）。
  - `POST /ui/click_template` `page_close_white` → point (1843,48)；别名「传送按钮」→ `go_teleport`；未知目标返回 `no_template`。
- **测试**：新增 `server/tests/test_ui_assets.py`、`test_ui_state.py`、`test_ui_map.py`（含 TestClient 接口测试）与 `server/tests/data/ui/map_panel_ocr.json`；`python -m unittest tests.test_ui_assets tests.test_ui_state tests.test_ui_map tests.test_ui_perception` 共 **34 tests OK**；依赖本地模板与截图样本的用例在缺失时自动 skip。
- **M3+**：客户端 `ui_remote`/`ui_skills`、`run.py` 技能门控与 `<tool_result>` 回灌已在 M3–M4 完成（见第 10 节）；远程 probe 暂缓。`/ui/observe` 在仅请求 `panel`（不含 `texts`）时改为只 OCR 右侧面板 ROI（自 x=1300/1920 起裁剪，保留 JPEG 下可检出的关闭 X），真实 sidecar 实测 1.6–6.5s（整屏约 9.6s），字段 title/breadcrumb/confirm/close 均正确；新增 2 个单测。

## 10. 实现状态（2026-12-29，M3–M4 已完成；M5 远程实测见第 11 节）

- **M3 客户端**：
  - `client/lumine2_client/env/ui_remote.py`：新增 `observe()`、`map_markers()`、`click_template()`（最小 schema 校验、`frame_size` 回填、`roi` 透传）与 `service_capabilities` / `missing_capabilities` 能力检查；旧 `locate` 不变。
  - `client/lumine2_client/env/ui_names.py`：`normalize_name`（去空白/标点 + OCR 形近字 `REGION_ALIASES`）与 `name_matches`（互含 1.0，否则 `SequenceMatcher >= 0.72`）。
  - `client/lumine2_client/env/ui_skills.py`：`SkillCall`/`SkillResult`/`UiSkillRuntime`，基础动作 `capture/press/click_point/wait/wait_stable/observe/find_template_plan`；技能 `ui.observe`、`ui.return_main`（模板关闭/取消优先、对话空格、unknown ESC，6 次失败返回 `return_main_failed`）、`map.teleport`（开图 → 每次重新 `map_markers` 按屏幕中心排序 → 点锚点 → `observe(want=["state","panel"])` 面包屑比对 → 不匹配点面板 X 换下一个 → 匹配点 `confirm`（缺失回退 `go_teleport` 模板）→ 轮询离开地图 → 返回 `final_category`）；`dry_run` 完全不注入输入；焦点丢失/远端失败/超时均转为 `SkillResult`；`format_tool_result`/`format_tool_message`。
  - `client/lumine2_client/env/ui_targeting.py`：新增 `parse_ui_calls`（容忍单引号/Python 字面量/代码块/畸形 JSON 抓 `target`、自闭合标签、去重）。
  - `client/lumine2_client/env/ui_intent.py`：`ui_tools_enabled/ui_dry_run_enabled`、保守的 `route_instruction`（`map.teleport`/`ui.return_main`/`ui.observe`，过滤非地名指令）、`UI_TOOL_PROMPT_SECTION`。
- **M4 集成**：
  - `client/lumine2_client/model/inference.py`：`infer_action(..., user_text=...)`，把工具结果与“上一步动作被打断”提示合并为**单条 text part**（服务端只保留最后一个 text part）。
  - `client/lumine2_client/run.py`：启动指令路由（第一次模型请求前执行技能）；`LUMINE_UI_TOOLS=1` 且 sidecar 能力齐全时启用（否则打印 `[ui_tools] disabled...` 并保持旧 `/ui/locate`）；思考中 `<ui_call>` 在双方 worker 空闲时同步执行，技能轮 `action_status="discarded"/discard_reason="ui_skill_call"`，不执行模型动作、不设 `refresh_pending`、不请求 `refresh_action`；技能后 `after_frame_id=last_frame_id` 取新帧，下一请求带 `user_text=<tool_result>`；`observations` 记录 `ui_skill`。
  - `client/lumine2_client/cli.py`：`ui_tool_switches()` + 启动状态/降级警告；`docs/CONFIGURATION*.md` 增补 F 节开关、用法与回滚。
- **测试**：新增 `client/tests/test_ui_skills.py`（20 例：return_main 各状态/dry-run/失败、map.teleport 跳过不匹配面板/模板回退/未找到/焦点丢失/远端失败/对话拒绝）、`test_ui_intent.py`（路由正反例、`parse_ui_calls` 容错、名称匹配）、`test_ui_remote.py` 扩充（新接口与能力检查）、`test_ui_tools_loop.py`（离线 stub 模型 E2E：启动指令→技能→`<tool_result>` 回灌→模型 `<ui_call>`→二次技能→无 `refresh_action`；旧 sidecar 降级；默认关闭）；`D:/Python312/python.exe -m unittest` 全部通过（见工作日志汇总）。
- **补充验证（本机）**：真实 8010 sidecar 上 `RemoteUiClient.observe/map_markers/click_template` 冒烟通过（地图帧 → `big_map`、zoom_ratio 0.5、24 个锚点、`page_close_white` → (1843,48)；面板帧 → `传送锚点 / 璃月地中之盐 / 传送 [1692,1007] / X [1877,35]`）；真实 8000 服务在默认配置下接受“工具结果 + 新截图”的单条 text part 请求并返回 HTTP 200 与合法动作块（4.3s，未触发思考，服务保持健康）。
- **M5**：klvf-16 远程实测同日完成，`--dry-run` / `--observe-map-panel` / 真实传送均通过，并修复了实测暴露的两个问题（见第 11 节）。

## 11. M5 远程实测（2026-12-29，klvf-16 实机）

**环境**：klvf-16（`192.168.0.76`）交互桌面，`YuanShen.exe` pid 25824 / hwnd 9701594，客户端帧 1920×1080；本机 `192.168.0.30:8010` sidecar（warmed，38 模板，能力 `ui.locate, ui.observe, map.markers, ui.click_template`）。远程脚本 `D://Lumine2//skill_probe.py` + `run_skill_probe_task.ps1`（计划任务 `LumineSkillProbe`，参数经 `ui_click_out\skill_args.json` 传入），直接驱动真实 `UiSkillRuntime`；本地副本在 `.workbuddy/wiki_icons/map/remote/`，全部报告/截图在 `.workbuddy/wiki_icons/map/m5/`。

| 场景 | 初始状态 / 目标 | 实测结果 | 证据目录 |
| --- | --- | --- | --- |
| `--dry-run`（主界面） | 主界面 → 演练 | `ui.observe`：主界面（`paimon_menu` 0.9995）；`map.teleport` 演练“当前在主界面，将按 M 打开地图并寻找「地中之盐」”；`dry_run_actions=[]`（零输入注入） | `m5/dry_run/` |
| `--dry-run`（大地图） | 已开地图 → 演练 | `big_map`、`zoom_ratio=0.5`、flags `in_big_map+closable`、**24 个传送锚点**；`map.teleport` 演练报告 24 个候选；`dry_run_actions=[]` | `m5/dry_map2/` |
| `--observe-map-panel` | 大地图 → 点中心候选 (937,407) | 面板：title `传送锚点`、breadcrumb `璃月地中之盐`、confirm `传送` [1692,1007]、close `X` [1877,35]；点 X 关闭后 `big_map`、面板 OCR 为空、锚点恢复 24 个（全程约 23s） | `m5/panel2/` |
| 真实传送（大地图） | 目标 地中之盐 | attempts 1，9.86s，`已传送到 璃月地中之盐`，最终主界面 `in_main_ui=true`（截图显示到达地中之盐） | `m5/teleport/` |
| 真实传送（多候选跳过） | 大地图，目标 望舒客栈 | 候选 1–4（龙脊雪山/龙脊雪山/石门/琼玑野）逐一核对面包屑→点面板 X 关闭；候选 5 `璃月望舒客栈` 命中→点「传送」→主界面；attempts 5，24.4s | `m5/teleport_wangshu/` |
| 真实传送（主界面起始） | 主界面（归离原），目标 望舒客栈 | 按 M 开图→候选 1 命中 `璃月望舒客栈`→传送→主界面；attempts 1，7.2s | `m5/teleport_from_main_ok2/` |
| 真实传送（大地图） | 目标 归离原 | attempts 1，主界面 `in_main_ui=true` | `m5/teleport_guili/` |
| 负例：站在目标锚点上 | 主界面（地中之盐），目标 地中之盐 | 玩家位置箭头盖住该锚点图标→检测不到；8 个候选（龙脊雪山×2/石门/琼玑野/望舒客栈/无妄坡/苍风高地/龙脊雪山）全部核对并关闭面板，返回 `target_not_found_in_view`（66.8s），最终停在大地图无面板，无误点击 | `m5/teleport_from_main/` |
| 负例：目标不在前 8 候选 | 主界面（望舒客栈），目标 石门 | 该视角候选为归离原/珉林/琼玑野/地中之盐/碧水原/翠玦坡/归离原/珉林（石门不在其中），返回 `target_not_found_in_view`（28.0s），最终停在大地图无面板 | `m5/teleport_shimen_fail/` |

**实测暴露并修复的问题（已提交）**
1. **`panel_open` 判反**：真实帧上纯地图 `closable=true`（`map_close_button` 可见），面板打开时该按钮被面板遮住→`closable=false`。原先 `ui.observe`/演练用 `panel_open=closable` 过滤掉右侧 x>1428 的锚点，导致 24→18。新增 `UiSkillRuntime._panel_open(category, flags)`（`big_map and not closable`）用于 `ui.observe`、`map.teleport` 演练与实跑；`test_ui_skills` 的 FakeRemote flags 改为与真实一致并断言纯地图 `panel_open=False`。
2. **开图后锚点渲染延迟**：从主界面按 M 开图约 2s 时 `map_markers` 曾返回 0（地图按钮先出现、锚点图标稍后渲染），稍后同视野 24 个。新增 `_wait_for_markers`（首次扫描为空时最多重试 3.5s，0.4s 间隔）用于演练与实跑首轮；新增单测 `test_waits_for_map_pins_to_render_after_opening`。
3. **超时上调**：面板 ROI OCR 实测单次 2–7s，多候选（5 个约 24s，8 个约 28–67s）；默认 `skill_timeout` 30→90s、`remote_timeout` 30→45s、`SKILL_TIMEOUT_DEFAULT=90.0`，对应文档同步更新。

**已知限制（后续阶段处理）**
- 仅支持当前地图视野内的锚点；缩放/拖拽/切地区寻址属阶段三 `map.travel`。
- 玩家站在目标锚点正上方时，蓝色位置箭头会遮挡锚点图标导致找不到（实测负例）；需先走开或换目标。
- 候选按离屏幕中心距离排序，默认 `max_candidates=8`（参数可调，上限 24）；多锚点视角中排在后面的可见锚点会被漏掉（石门负例）；90s 超时按实测 OCR 速度约够 10–12 个候选。
- OCR 耗时波动较大（2–7s/次），是进一步扩大候选数的瓶颈。
- 远程 probe 为覆盖多候选显式设了 `skill_timeout=180s`；真实客户端阶段一时默认 90s（后于阶段二 M5 上调为 120s；上面的成功/失败用例耗时 7–67s，均在 90s 内）。
- 测试：修改后 `client` 全套 `158 tests OK (skipped=3)`；服务端本轮未改动。
