# 阶段三：需要额外资源 / 后续工作 · 代码修改大纲

> 对应分级：**需要额外资源/后续工作才能做**
> 前置：阶段一（`ui.observe`/`ui.return_main`/`map.teleport` 当前视野 + `ui_skills` 框架）、阶段二（`bag.scan`/`bag.count`/`bag.find` + 模型资产）
> 范围：
> A. 地图瓦片 + 小地图 SIFT 定位（“我在哪”、传送落地校验、视野外坐标寻址）
> B. 通用检测模型（自定义 YOLO）与未知 UI 兜底
> C. 鲁棒性体系：多分辨率/多语言、动画稳定等待、模板版本化、安全策略
> D. 更多任务技能 + 完整的「模型思考链 → 工具 → 结果回灌」编排与评测
> 不包含：大世界寻路/战斗本体（仍由 6-action 负责；本阶段只做“传送到起点 + 交还 6-action”）。

## 1. 差距回顾（阶段一/二之后仍缺什么）

| 缺口 | 具体表现 | 本阶段对应模块 |
| --- | --- | --- |
| 不知道「我现在在哪」 | 传送后只能判断“离开大地图/回到主界面”，不能确认落在目标区域；也不能向模型报告当前位置 | A 地图定位 |
| 视野外锚点/跨地区寻址 | 阶段一 `map.teleport` 只匹配当前屏幕内锚点；大地图缩放/拖拽/切国家未实现 | A/B 地图寻址 |
| 新界面/新图标未覆盖 | 模板只覆盖导入过的界面；未见过按钮/图标只能 OCR 或失败 | B YOLO 兜底 + C 模板运营 |
| 多分辨率/多语言/动画 | 目前以 1920×1080 + 简体中文验证；缩放/过场动画/网络延迟下可能误点 | C 鲁棒性 |
| 任务级流程 | 领奖励、分解圣遗物、合成、换队、对话选项等只有 BetterGI 参考，尚未实现 | D 技能扩展 |
| 模型工具调用稳定性 | 实验证明模型不保证输出 `<ui_call>`；`<tool_result>` 回灌后可能延续旧幻觉 | D 编排 + 可选 SFT |
| 评测与回归 | 缺统一回放库、成功率/误操作率指标 | E 评测 |

## 2. 改动文件总览

| 文件 | 类型 | 内容 |
| --- | --- | --- |
| `tools/import_bettergi_map_assets.py` | 新增 | 导入 BetterGI 地图瓦片/`Assets/Map`（或自采瓦片）并生成坐标/缩放 manifest |
| `server/sash/map_locator.py` | 新增 | 小地图裁剪/掩膜/SIFT 特征匹配 → 世界坐标；区域分类；可选锚点星图回退 |
| `server/sash/map_route.py` | 新增 | 地图缩放/拖拽到目标坐标、国家切换、最近锚点选择（`TpTask` 精简移植） |
| `server/sash/yolo_detector.py` | 新增 | ONNX YOLO 推理（letterbox + NMS）、模型注册表、`/ui/detect` |
| `server/sash/ui_stability.py` | 新增 | 帧差/模板稳定检测（移植 `ImageDifferenceDetector`/`TemplateMatchStabilityDetector` 思路）、过场等待 |
| `server/sash/ui_service.py` | 修改 | 新增 `POST /map/position`、`POST /map/plan_route`、`POST /ui/detect`；health 报告能力 |
| `server/sash/bag_scan.py`（阶段二名 `grid_scan.py`） | 修改 | 多分辨率/自定义 ROI 校准接口；模型/模板版本上报 |
| `client/lumine2_client/env/ui_skills.py` | 修改 | 技能注册扩展：`map.position`、`map.travel`、`dialog.skip`、`dialog.choose`、`rewards.claim_mail` 等 |
| `client/lumine2_client/env/ui_pathing.py` | 新增 | 「地图传送到起点 → 交还 6-action 走最后一段」的衔接接口（不自研寻路） |
| `client/lumine2_client/env/ui_eval.py` | 新增 | 回放评测器：输入（帧序列 + 技能请求），输出成功率/耗时/误操作统计 |
| `client/lumine2_client/env/ui_intent.py` | 修改 | 更多技能路由；明确“需要用户确认”的意图分类（传送/消耗资源） |
| `client/lumine2_client/run.py` | 修改 | 技能状态上报、安全策略门控、评测模式（不真实输入） |
| `server/tests/test_map_locator.py`、`test_map_route.py`、`test_yolo_detector.py`、`test_ui_stability.py` | 新增 | 离线帧/合成图单测 |
| `client/tests/test_ui_skills_advanced.py`、`test_ui_eval.py` | 新增 | 状态机与评测器测试 |
| `client/docs/UI_TOOL_ASSETS.md` | 新增 | 地图瓦片/模型来源、版本/校验、GPL 与素材许可说明 |

## 3. 模块 A：地图定位与全量寻址

### 3.1 资源

- BetterGI release 的 `Assets/Map/`（大世界瓦片、区域/楼层定义、`minimap_routes.json` 等；`MapManager`、`TeyvatMap.cs`、`TheChasmMap.cs` 等坐标转换实现）。
- 导入脚本 `tools/import_bettergi_map_assets.py --src <release>/Assets/Map --out server/sash/ui_assets/map --verify`：
  - 写出 `manifest.json`：地图名、缩放层级范围、瓦片尺寸、每个区域的世界坐标↔像素映射参数、文件 md5；
  - 体积较大时允许不拷贝瓦片、仅通过 `LUMINE_UI_MAP_DIR` 指向本地目录；
  - 校验失败时 `map.position` 不可用但其他接口照常。

### 3.2 `map_locator.py`（移植 `MiniMapSiftLocator` / `MiniMapPreprocessor` / `MiniMapRegionClassifier`）

```python
@dataclass
class MapPosition:
    x: float; y: float            # 提瓦特世界坐标（与 BetterGI Tp(x,y) 同参考系）
    map_name: str = "Teyvat"
    region: str | None = None
    confidence: float = 0.0       # 内点率/匹配置信度
    matched_points: int = 0

class MiniMapLocator:
    def __init__(self, map_dir: Path, map_name="Teyvat")
    def locate(self, frame: np.ndarray, *, previous: MapPosition | None = None) -> MapPosition | None
    def classify_region(self, frame) -> str | None
    def warmup(self)
```

实现要点：
1. **小地图裁剪**：从主界面左上角圆形小地图区域裁剪（ROI 按 1920×1080 标定、按帧宽缩放；可先用模板 `paimon_menu`/UI 状态确认在主界面）。
2. **预处理**（移植 `MiniMapPreprocessor`）：掩膜去掉圆形外的 UI、玩家箭头/图标等干扰；提取地形特征。
3. **定位**：SIFT 特征 → 候选区域（先 `MiniMapRegionClassifier` 或上次位置邻域 `LocateNearby`，失败再 `LocateGlobal`）→ 与预生成瓦片特征匹配 → 估计单应/仿射 → 换算世界坐标；返回置信度（内点数/重投影误差）。
4. **性能**：SIFT 全图搜索慢 → 预计算地图瓦片 keypoints 并落盘缓存（`ui_assets/map/features/*.npz`，导入脚本生成）；在线只做小地图特征提取 + 匹配（目标 < 300ms）。
5. **回退**：瓦片/特征不可用或置信度低时不猜坐标 → 返回 `None`，上层降级为「仅 UI 状态 + 面板 OCR」；不阻塞 `map.teleport`。

服务端接口：
```
POST /map/position  {"image": b64} ->
{"ok": true, "position": {"x": 1234.5, "y": 678.9, "map_name":"Teyvat", "region":"璃月", "confidence":0.86, "matched_points": 57}, "ms": ...}
```
客户端 `map.position` 技能：capture → 调接口 → `SkillResult(summary="当前位置：璃月 ...(x,y)")`。

用途：
- 传送后校验：`map.teleport` 成功后轮询 `/map/position`，确认落在目标锚点附近（阈值半径可按区域配置），否则标记 `verified:false` 提示模型/用户；
- 探索/寻路前确认起点；`map.travel` 视野外寻址的先决信息。

### 3.3 `map_route.py`（地图缩放/拖拽，移植 `TpTask` 子集）

目标：支持「目标锚点不在当前屏幕」时的地图移动与缩放。

- 需要的原语：
  - `get_zoom_level(frame) -> float`（阶段一已有 `big_map_scale()`；1.0–6.0）；
  - `set_zoom_level(target)`：滚轮批次 + 每步重读缩放条位置闭环（BetterGI `SetBigMapZoomLevel` 思路）；
  - `drag_map(dx_px, dy_px)`：按步长拖动并等待稳定；
  - `world_to_map_pixel(x, y, zoom)` / `map_pixel_to_world`：从地图 manifest 的坐标↔像素参数换算；
  - `switch_area(country)`：点击地区切换面板/模板（manifest 配置按钮与选项）；
  - `find_nearest_anchor_to(x, y)`：把地图移到目标坐标附近后，复用阶段一 `/map/markers` 找最近锚点/神像，再走面板面包屑校验 + 传送。
- 接口：`POST /map/plan_route` 可做成无状态计算（输入当前缩放/目标坐标/当前画面标记），输出一系列动作建议（缩放目标、拖拽方向像素、候选锚点）；实际点击/等待仍由客户端技能执行（保持服务端无副作用）。
- 客户端 `map.travel(target)`：
  - v1 只支持“坐标/已知锚点名”：先 `map.teleport`（当前视野），失败 → 读取 `/map/plan_route` → 移动/缩放地图 → 再匹配锚点 → 传送 → `/map/position` 校验；
  - 若目标只是“去某地区”，可先切地区再在视野内匹配；不承诺精确坐标落点（原神只能在锚点/神像/秘境落点）。
- 明确不移植：`TpTask` 的候选列表 UI 细节/多层地图（层岩巨渊、渊下宫、旧日之海等）先留接口，按需按地区逐个补；阶段一/二的地图只覆盖提瓦特表层。

## 4. 模块 B：通用检测模型（YOLO）与未知 UI 兜底

### 4.1 `yolo_detector.py`

- 依赖：`onnxruntime`（已有）；后处理自实现（letterbox 预处理、`x1y1x2y2+conf+cls` 输出解析、按类别 NMS、坐标还原），与训练框架解耦；输入尺寸/类别表放 manifest。
- 接口：`POST /ui/detect {"image", "model": "ui_v1", "conf": 0.35, "iou": 0.45}` → `{"detections":[{"label","score","bbox"}], "model":..., "ms":...}`。
- 模型注册表：`ui_assets/models/yolo/manifest.json`（每个模型：文件、输入尺寸、labels、训练数据版本、适用场景）。
- 何时用：
  1. 模板库没有覆盖的新图标/新按钮（例如版本新增活动入口、非标准形状按钮）；
  2. 需要定位**同类多目标**且无固定模板的情况（如剧情对话头像、背包某类高亮标记）；
  3. 世界目标（宝箱/采集物等）——可选，非本阶段重点。
- 何时不用：文字按钮优先 OCR；固定按钮优先模板；不要把 YOLO 当作模板匹配的低成本替代（它需要采集、标注、训练、验证）。
- 数据与训练流程（离线）：
  - 采集：从回放/远程抓帧中按界面状态自动抽帧（`ui.observe` 过滤），去重（帧差/哈希）；
  - 标注：少量指令用 Label Studio/CVAT 或半自动（模板匹配先出框→人工修正），目标 50–200 张/类起步；
  - 训练：YOLOv8n/s 等轻量模型（导出 ONNX opset 与 onnxruntime 兼容）；
  - 评测：留出集 mAP/召回，与模板+OCR 对比，决定是否上线。
- 模型许可：自训模型版权清晰；若使用 BetterGI 内置 YOLO 模型仅用于其原场景（fish/tree/world/mine），不做 UI 检测。

## 5. 模块 C：鲁棒性体系

### 5.1 稳定性与校验（`ui_stability.py`）

- `wait_stable(frame_provider, *, roi=None, timeout=2.0, diff_eps=0.01)`：
  - 连续两帧 ROI 平均绝对差/变化像素比例低于阈值才算稳定（移植 `ImageDifferenceDetector`/`TemplateMatchStabilityDetector` 思想）；
  - 用于：点击前（动画中不点）、点击后（等界面切换完成）。
- `verify_click(before, after, roi, *, expect_change=True)`：点击前后 ROI diff；预期无变化（如对勾开关）用模板命中验证。
- 集成到阶段一技能：`click_point` 前后自动调用；超时带状态返回 `error="ui_not_responding"`。
- 处理加载屏（传送后白屏/黑屏/过场）：`observe` 增加 `loading` 标记（黑屏/高亮无 UI 特征 + 长时间非 main/big_map），`map.teleport` 轮询逻辑不把 loading 当失败；超时（如 15s）才失败。

### 5.2 多分辨率 / 多语言 / 版本化

- 资产缩放：manifest 统一 `reference_size`；非 1920×1080 帧按宽缩放模板与 ROI；支持 1280×720、1600×900、2560×1440、3840×2160 的回归截图（如有）。
- 多语言：BetterGI 模板多与语言无关（按钮图标），依赖文字的地方（「传送」确认）用 OCR 词表按语言切换或优先模板 `GoTeleport.png`；在 manifest 里加 `locale_overrides`。
- 模板/规则版本化：`ui_assets/CHANGELOG.md` + manifest 版本号；`/health` 输出 `assets_version`；`ui_eval` 回归失败时报警；游戏版本更新后先跑回放集再上线。
- 自动校准工具（可选）：`tools/calibrate_templates.py` 用一帧截图交互式/离线裁切新模板并写入 manifest（ROI、阈值自动初值），降低新界面适配成本。

### 5.3 安全策略（客户端硬规则）

- **白名单点击**：技能只能点击「识别计划」给出的点（OCR 文本/模板/锚点/确认按钮 bbox 内）；禁止模型给出裸坐标。
- **高影响操作确认**：
  - 真正传送、消耗体力/原石、购买、分解圣遗物、删除物品、退出登录等，必须由用户消息明确意图或 `args.confirm=true`（技能路由层校验），默认 `dry_run` 测试不触发；
  - 任何未知界面（`category=="unknown"` 且无模板命中）技能直接失败，不盲按 ESC/点击；
  - 单次技能动作上限（点击 ≤ N 次、总时长 ≤ 30s，硬超时停止并恢复主循环）。
- **focus 守卫**：每次输入前校验游戏窗口前台；焦点丢失立刻中止。

## 6. 模块 D：任务技能扩展与完整 LLM 编排

### 6.1 扩展技能清单（按收益/成本排序）

| 技能 | 复用资产/流程 | 关键步骤 |
| --- | --- | --- |
| `dialog.skip` / `dialog.choose(option)` | 阶段一 `in_talk` 检测 + 对话选项 OCR + `btn_white_confirm`/点击 | 轮询对话状态；选项文字匹配（`match_text_target`）点击；超时退出 |
| `rewards.claim_mail` | 邮件页 OCR + `btn_white_confirm`/领取按钮模板 + 红点检测 | 打开邮件菜单→领取全部→关闭弹窗→回主界面 |
| `rewards.claim_daily` | 委托奖励流程（参考 `ClaimDailyRewardsTask`） | 与凯瑟琳对话选项 OCR → 领取 → 确认 |
| `party.switch(name)` | 头像 ONNX（阶段二可选）+ 队伍界面模板 | 打开队伍界面→OCR/头像匹配角色→点击→确认 |
| `artifact.salvage(filter)` | `bag_*` 模板 + `GridScreen` + 分解按钮/确认模板 | 只删用户明确的低星/指定词条（需二次确认，默认干跑） |
| `craft.make(item, n)` | 合成台流程参考 `CraftMaterialTask` + 背包模型 | 地图传送到合成台→交互→选择配方→数量→合成 |
| `map.travel(name_or_xy)` | 阶段一 + A 模块 | 见 3.3 |

这些技能**只抄流程和边界处理，不拷 C# 代码**；全部走同一 `UiSkillRuntime` 模板与 `SkillResult` 契约。

### 6.2 LLM 编排完善（`run.py` / `ui_targeting.py` / 可选 SFT）

已知模型行为（此前实验）：不会稳定输出 `<ui_call>` 标签；长工具 JSON 会漏项；不给结果时会先编造“已扫描”；回灌后可能延续旧幻觉。对应改造：
1. **双通道触发**：客户端意图路由（保守正则 + 地点/物品词表）兜底 + 显式 `<ui_call>` 解析；模型不配合也能跑。
2. **工具结果压缩**：`summary` 由技能确定性生成（一行结论 + 最多 3–5 条关键项），`data` 仅调试/截断；提示词只要求模型复述 `summary` / 在候选里二选一。
3. **上下文治理**：工具轮动作块置空、不走 `refresh_action`；结果随新截图以**单条 text part** 注入（服务端 `_parse_user_content` 只保留最后一条 text）；文本前缀声明“以此为准、忽略此前推测”；当上一轮 thought 含未验证界面结论且与结果冲突时，客户端可丢弃该 thought 或重置推理上下文（配置开关）。
4. **可选微调（SFT）**：若希望模型稳定自主发 `<ui_call>`，可收集「截图/状态摘要 + 工具目录 → 正确工具调用」样本做 LoRA；工具协议不变（文本标签），失败仍由客户端路由兜底。
5. **多步技能编排**：允许一个用户请求触发链式技能（如 `bag.find` 命中后 `bag.count`；`map.travel` 前先 `ui.return_main`），由客户端 skill planner 组合，每步都有 `SkillResult` 日志，可中断。

## 7. 模块 E：评测、观测与许可替代

### 7.1 `ui_eval.py` 回放评测

- 用例格式（JSONL/目录）：`{name, frames: [...], remote_stub_or_live, skill_call, expect: {result_ok, summary_contains, clicks:[...], max_ms}}`；支持录制真实帧序列（`bag_frame.png`、`map_before/hover/after_click.png` 等已有素材）。
- 指标：界面分类准确率、模板召回/误检、锚点 24/24、面包屑匹配成功率、技能成功率、平均耗时、**误操作数（必须为 0）**、干跑点击序列与期望对比。
- 入口：`python -m lumine2_client.env.ui_eval --suite ...`；可作为游戏版本更新后的回归门禁。

### 7.2 观测与日志

- 每步记录：`ui_state`、templates 命中、工具调用、候选列表、面板 OCR、点击坐标/结果、耗时；帧只存缩略/哈希（按开关存全帧）。
- `/health` 汇总：assets 版本、模型列表、OCR 后端、上次 warmup 耗时、GPU/CPU 占用（可选）。

### 7.3 若 BetterGI 资产/模型不可用：自建替代路线

| 依赖 | 替代方案 |
| --- | --- |
| 按钮/状态模板 | 用自己的截图裁剪生成（`tools/calibrate_templates.py`），或运行时从用户自己游戏画面抓取（不打包分发） |
| 物品图标识别 | 用我们已采集的 `wiki_icons/` 图标库训练轻量 embedding（或继续用模板+特征匹配 + 人工校验 UI） |
| 地图瓦片 | 用游戏内地图界面分块截图自建瓦片/特征库（注意分辨率/缩放层） |
| OCR | RapidOCR 已可用；需要更高精度时换开源 PP-OCR 模型自部署 |
| YOLO | 自采自训（版权清晰） |

## 8. 测试计划与验收

| 模块 | 离线测试 | 远程/验收 |
| --- | --- | --- |
| A 地图定位 | 用主界面小地图样本（需补采）+ 地图瓦片：定位坐标误差（目标区域内）、耗时 <300ms；无瓦片时返回 None 不崩 | klvf-16 传送后 `/map/position` 与目标锚点区域一致（误差在容差内） |
| A 地图寻址 | 合成/回放测试缩放等级读取（4.4 基准）、拖拽方向计算 | 地图移到目标锚点附近并完成 `map.travel`（需用户同意） |
| B YOLO | 合成图检测/NMS 单测；模型缺省时 404/降级 | 新图标样本召回率对比（至少优于“无检测”）；不影响旧技能 |
| C 稳定性/安全 | 帧差稳定等待、超时、未知界面不点击、焦点丢失中止、高影响操作确认校验 | 误操作数=0；重点异常用例全过 |
| D 技能 | 每个新技能假环境状态机单测 + 回放 | 按需远程逐技能验证（消耗资源类需明确同意） |
| E 评测 | 评测器能跑通现有全部回放集并输出报告 | 回归门禁接入；版本升级前后对比 |

## 9. 实施里程碑（按依赖顺序）

| 里程碑 | 内容 | 验收 |
| --- | --- | --- |
| M0 | 地图瓦片导入 + `map_locator` + `/map/position` + 传送后校验接入 `map.teleport` | 定位接口可用；`map.teleport` 返回 `verified` 字段 |
| M1 | `map_route`（缩放/拖拽/切地区）+ `map.travel`（视野外锚点） | 目标不在当前屏幕时可寻址传送；失败安全回滚到主界面 |
| M2 | `ui_stability` + 安全策略 + 多分辨率适配/资产版本化 + `ui_eval` 初版 | 回放集全过、误操作 0；`/health` 版本化 |
| M3 | 通用 YOLO 管线（采集→标注→训练→`/ui/detect`→技能兜底） | 至少 1 类新 UI 目标上线并优于无检测；不影响延迟预算 |
| M4 | 任务技能扩展（对话/领奖/队伍/分解/合成等，按需求排序） | 每个技能单测 + 回放 + 远程验证（高影响需同意） |
| M5 | LLM 编排完善（工具结果压缩/上下文治理/多步 planner）+（可选）SFT | 真实模型 E2E：用户指令→技能→工具结果→模型正确复述；幻觉率对比旧版下降 |

## 10. 风险与边界

- **阶段三不是必须串行**：M0 可与阶段一并行准备瓦片；M4 可按用户需求挑 1–2 个技能先做；B（YOLO）收益不确定，建议先用模板+OCR 跑通再上检测。
- **TpTask 移植范围**：只移植缩放/拖拽/候选验证，不整体翻译 C#；多层地图（层岩巨渊/渊下宫等）与特殊传送机制（尘歌壶等）另行评估。
- **许可**：BetterGI 地图资源/模型同样不在 git 且受其原始条款约束；`Assets/Map` 可能较大，建议只放 `LUMINE_UI_MAP_DIR` 不入库；公开分发前按第 7.3 节评估替换。
- **安全**：高影响操作（传送、分解、购买、消耗货币）必须有明确用户意图与确认；未知状态一律中止而不是猜测。
- **性能与显存**：SIFT/特征匹配与 YOLO 在 CPU 上跑，避免与 8000 推理服务争显存；所有在线接口设超时与降级返回。
