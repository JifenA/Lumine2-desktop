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

## 11. 实现状态

### 11.1 M0 已实现：地图瓦片导入 + 小地图/大地图定位 + `/map/position` + 传送后校验（2026-12-29）

**资产导入 `tools/import_bettergi_map_assets.py`**（产物写入 git 忽略的 `server/sash/ui_assets/map/`）：

- 来源：BetterGI release 包（0.67.2）的 `Assets/Map/Teyvat/Teyvat_0_256.png`、`Teyvat_0_2048_SIFT.kp.bin/.mat.png`；传送点表取 `--tp-json` 指定的更新版 BetterGI 源码 `GameTask/AutoTrackPath/Assets/tp.json`（release 包内的 tp.json 较旧，缺少至冬/凝露镇等条目）。
- `--src` 支持 release 根目录、`Assets` 目录或 `.7z/.zip`；`--verify` 导入后校验 md5/特征；`--check [--verify]` 复核现有目录。
- 产物：`teyvat_0_256.png`（5632×4864）、`teyvat_512_features.npz`（在 2 倍放大 256 图上算的 277,467 个 SIFT 特征，坐标存回 256 像素）、`teyvat_2048_features.npz`（BetterGI 2048 尺度 730,553 个关键点按 512px 块响应 Top-250 抽稀为 291,897 个，坐标换到 256 像素）、`map_points.json`（851 个点位：`Goddess` 64、`TeleportWaypoint` 682、各类秘境等，`x=position[2]`、`y=position[0]`，含 `tran_x/tran_y` 落地坐标与 `country/areas`）、`manifest.json`（坐标参数、特征数、点位统计、各文件 md5/sha256）。
- 坐标：`image256 = (4096, 3072) - (X, Y) / 4`。

**服务端 `server/sash/map_locator.py`**（`LUMINE_UI_MAP_DIR` 可覆盖目录，按 manifest mtime 缓存）：

- `locate_minimap(frame)`：裁剪 1920×1080 参考下 `(62,19,212,212)` 的小地图（按帧宽缩放），SIFT + BF/FLANN 匹配 2048 特征（有 `previous` 时先在上一位置 ±900px 邻域做 nearby 匹配，再全局匹配），RANSAC 单应，校验缩放/长宽比/正交性；全局 ≥12、邻域 ≥8 内点。返回 `x, y, image, inliers, confidence, scale, mode, ms`。
- `locate_big_map(frame)`：整帧灰度缩 1/4 后 SIFT 匹配 512 特征，RANSAC 后要求可见地图为轴对齐矩形（角度/长宽比校验）且 ≥10 内点（允许未探索星图只露出一小块时部分匹配）；返回 `BigMapView`（`center_image/center_world/scale/rect_image/inliers`）。
- `find_points(query, kind, region, country, limit)` / `near_points(x, y, radius, kind, limit)`：按名称/区域/国家打分（完全相同 1.0、区域 0.98、国家 0.9、互含 0.92+、形近 SequenceMatcher），`kind` 支持 `statue/waypoint/domain/meeting` 与 `Goddess/TeleportWaypoint/...` 及中文别名；近邻按点位坐标与落地坐标的较小距离排序。无资产时抛 `MapAssetsMissing`，sidecar 返回 503 且不影响阶段一/二接口。

**服务端 `server/sash/ui_service.py`**：`SERVICE_VERSION=5`，能力新增 `map.position`、`map.points`、`map.plan_route`，`/health.map` 报告资产可用性/特征数/点位数；新增 `POST /map/position`、`POST /map/points`、`POST /map/plan_route`（参数校验 400）。

**客户端**：`ui_remote.py` 增 `map_position/map_points/map_plan_route` 与 `MAP_CAPABILITIES`；新增 `map_skills.py` 的 `map.position`（主界面小地图定位，失败重试一次，附最近传送点）；`ui_skills.py` 注册 `map.position`/`map.travel`，`map.teleport` 成功后若 sidecar 具备地图能力则调用 `_verify_teleport_landing`（`/map/position` + 附近点位与面板面包屑/地区交叉校验），结果写入 `verified/position/distance/verify_reason` 并在 summary 追加“位置校验通过/未通过（原因）”；sidecar 无地图能力时保持阶段一旧返回（无 `verified` 字段）。

**测试**：`server/tests/test_map_locator.py` 17 tests（真实大地图帧（蒙德全景）SIFT 定位中心 `(-876.0, 2277.6)`、scale≈0.26 并把苍风高地/风起地/星落湖三座神像投影到实测锚点像素（±6px）；真实主界面帧小地图全局/previous 邻域定位到望舒客栈附近 `(341.4, 548.4)`；点位检索/类别/区域过滤/近邻/资产缺失降级 503 与 `/health`）；`client/tests/test_map_skills.py` 的 `MapPositionTests` 与 `TeleportIntegrationTests`。全量：server UI 测试（9 个旧文件 48 + 新增 31）与 client 213 tests OK（skipped=3）。

### 11.2 M1 已实现：缩放/拖拽寻址 + `map.travel` + `map.teleport` 回退（2026-12-29）

**服务端 `server/sash/map_route.py`**：无状态 `plan_route(frame, target, max_drag, hint)`：

- 先 SIFT 定位当前大地图视野；失败时接受客户端 `hint = {"center_image":[ix,iy], "scale": img256_px_per_screen_px}` 做航位推算（拖动未知/星图迷雾区域时 SIFT 可能只剩极少特征而失败，纯拖拽向量可推算视野）。
- 目标投影到屏幕：`in_view` 按点击安全区（1920 参考 `(360,120)-(1560,960)`，避开左上通知、顶栏、右侧面板、底部控件）；`action = click | drag`，`drag.from/to` 以屏幕中心对称布置并夹在拖拽安全区 `(150,110)-(1750,985)` 内、单次 ≤450px（可被 `max_drag` 覆盖）；同时返回 `view/screen/screen_offset/centered`。
- `/map/plan_route` 端点额外附带 `big_map`（阶段一 `big_map_info` 的 `zoom_ratio`，仅信息性）。

**客户端 `env/map_skills.py` 的 `map.travel(target, kind/classes, region/x/y, ...)`**：

1. 用 `/map/points` 解析目标（地区名/锚点名/`x,y` 坐标，未知 → `target_not_in_map_points`，不输入任何按键）；`dry_run` 直接返回演练结果。
2. 自动打开大地图（已在主界面按 M；在背包/菜单等先复用阶段一关闭覆盖层）；若面板打开先关闭。
3. 闭环滚轮缩放到 `travel_ratio`（默认 0.90；真机滑杆上限约 0.86），每步重读 `/ui/observe.map.zoom_ratio`，探测滚动方向/每格增量与滑杆极限。
4. 平移循环（≤`max_drags` 默认 18）：每轮 `/map/plan_route` 定位视野 → 目标偏差在 `CENTER_TOLERANCE`(170,130) 内则进入下一步，否则按 `drag` 拖拽（缓出 18 步 + 释放前停顿防惯性）；`hint_state` 记录 SIFT 定位的 `center_image/scale`，拖拽后按 `PAN_EFFICIENCY=0.81 × 屏移量 × scale` 更新，缩放后按 `scale_per_ratio × zoom_ratio` 重估 `scale`，供下轮 SIFT 失败时使用。`map_locate_failed` 前重试采样 3 次。
5. 闭环缩放回 `click_ratio`（默认 0.33，锚点图标只在放大到一定等级后渲染）。
6. 细微调：在点击缩放下按 `FINE_TOLERANCE`(36,32)px 再微拖至多 4 次，然后点击锚点；面板 OCR 未弹出时可重试点击一次。
7. 面板校验：`/ui/observe` 的 `panel.title/breadcrumb` 与目标点位名称/区域/国家比对（复用 `breadcrumb_matches`/`name_matches`）；不符则点关闭 X 并返回 `panel_mismatch`（绝不点传送）。
8. 确认传送：点 OCR 的「传送」或模板 `go_teleport`，轮询直到离开大地图（`LEAVE_MAP_TIMEOUT=12s`）。
9. 落地校验：`/map/position` 小地图 SIFT 定位（`VERIFY_TIMEOUT=9s`），与锚点 `tran_x/tran_y` 距离 ≤ `verify_radius`(200) 记为 `verified:true`；结果与最近点位写入 `data`；面板/点击/校验步骤全部记录在 `data.steps` 供调试。
10. 失败错误码：`target_not_in_map_points`、`map_locate_failed`、`target_not_clickable`、`panel_missing`、`panel_mismatch`、`confirm_button_missing`、`teleport_timeout`、`target_region_unexplored`（按推算到达后点击未弹出面板：目标区域尚未解锁/星图迷雾，提示先到游戏内解锁）、`map_lost`、`unsupported_capability`。未确认（未误传）路径均关闭面板/停留大地图，不点确认。

**`map.teleport` 回退**：阶段一视野内匹配不到候选或所有候选面板均不匹配时，若 sidecar 具备 `map.position/map.points/map.plan_route` 且非 dry-run，调用 `map.travel`（`fallback_from="target_not_found_in_view"`，`data` 与 `tool` 保持 `map.teleport`）；无地图能力时行为与阶段一完全一致。

**测试**：`server/tests/test_map_route.py` 14 tests（远端计划点击/拖拽/居中容差、hint 回退与非法 hint 忽略、无法定位、`/map/points` 与 `/map/plan_route` 端点校验/503、`/map/position` 空帧返回 null、`/health` 能力）；`client/tests/test_map_skills.py` 14 tests（`map.travel` 远目标缩放拖拽点击校验全流程、面板不符不确认、未知目标零输入、显式坐标、dry-run、计划失败重试、缺能力、星图迷雾区域靠 hint 到达并成功/目标未解锁干净失败、`map.teleport` 回退与视野内流程的 `verified`）。

**远程实测（klvf-16，1920×1080，2026-12-29 23:02–23:03）**：

- 起点为主界面枫丹廷（`/map/position` 给出 `(4497.2, 3635.5)`，12 内点，距最近传送锚点 12.7；小地图定位误差在 1 个锚点半径内）。
- 运行**阶段一遗留的“凝露镇需求”prompt 测试**：`"传送到凝露镇的七天神像"` → 客户端意图路由 `map.teleport{target:"凝露镇", kind:"statue"}` → 视野内无匹配 → 回退 `map.travel`：在 tp.json 解析到 `七天神像-冰（至冬·古兽冰原·凝露镇，x=7842.39, y=7607.96）`；M 开图 → 缩放 0.345→0.86（上限）→ 平移 6 次拖拽（前 3 次 SIFT、穿越星图迷雾后 2 次靠客户端 hint 航位推算、接近目标后 SIFT 重新定位）→ 缩放到 0.32 → 4 次微调 → 点击锚点（SIFT 定位，偏差 29.8/34.1px，达微调上限仍可点击）→ 面板 OCR「七天神像-冰 / 至冬凝露镇」匹配 → OCR 点「传送」(1692,1007) → 落地校验 `(7839.8, 7592.6)`，距落点 **1.0**，15 内点，`verified=true`；结束于主界面，总耗时 **46.57s**（< 240s 技能超时）。证据：`.workbuddy/wiki_icons/map/m6/prompt_nlz/run3/`（不入库）。
- 复现：本地 `start_services.ps1` 起 8010 sidecar（`/health.version=5`、`map.loaded=true`），同步 `client/lumine2_client/env/{map_skills,ui_remote,ui_skills,ui_intent}.py` 到远程 `D:/Lumine2/client/lumine2_client/env/`，`map_args.json` 设 `{"mode":"prompt","prompt":"传送到凝露镇的七天神像","skill_timeout":240}`，远程以计划任务运行 `map_probe.py`（即 `.workbuddy/wiki_icons/map/remote/map_skill_probe.py`）。

**已知限制**：只覆盖提瓦特表层地图（不含层岩巨渊/渊下宫等多层地图）；`travel_ratio` 上限定在滑杆可达范围附近，不同分辨率需重标定点击/拖拽安全区像素比例（已按 1920 基准缩放）；星图迷雾区域无 SIFT 特征，长距离拖动完全依赖 `PAN_EFFICIENCY=0.81` 的航位推算，误差过大时会在放大后微调失败（`target_not_clickable`）或点空（`panel_missing`），不会误传；目标区域未在游戏内解锁时返回 `target_region_unexplored`；单次 `map.travel` 通常 30–60s，默认技能超时 120s；`/map/position` 初次调用偶尔空帧失败，调用方需重试一次（`map.position` 技能已内置）。

### 11.3 M2 已实现：稳定性 + 安全策略 + 多分辨率/资产版本化 + `ui_eval` 初版（2026-12-29）

**稳定性（`server/sash/ui_stability.py` + 客户端校验原语）**

- `server/sash/ui_stability.py`：`frame_diff(before, after, roi, pixel_threshold)`（ROI 内 `mean_abs`/`max_abs`/`changed_fraction`，尺寸不符或 ROI 越界返回 None）、`is_loading_frame`（平坦帧 std≤2.5 或均值≤12 黑屏 / ≥243 高亮）、`wait_stable(frame_provider, roi, timeout, interval, diff_eps, mean_eps, sleep, clock)`（连续两帧变化比例≤1% 且平均差≤2.0 判稳定；超时返回最后一帧与 `stable:false`）、`verify_click(before, after, roi, expect_change)`（返回 `ok/changed/diff/reason`，期望变化但没变时 `reason="ui_not_responding"`，期望不变却变了 `unexpected_change`）。
- `/ui/observe` 新增 `loading`（顶层与 `ui.loading` 均输出）：仅当分类为 `unknown` 且画面是黑屏/白屏/纯色时置 true，主界面/地图/背包等不会误标。
- 客户端 `ui_policy.verify_frames` 与 sidecar 同语义（复用 `ui_targeting.frame_change`，不增加网络往返）；`UiSkillRuntime.click_and_verify(point, frame_size, reference, bbox, expect_change, timeout, roi)` 封装“点前帧→点击→轮询帧差”：超时未变化返回 `{ok:false, reason:"ui_not_responding", attempts, click}`；dry-run 返回 `reason:"dry_run"` 不输入。阶段一的 `map.teleport` 等已有自己的“点击后面板/帧差重试一次”逻辑；未知界面（含 loading）由安全规则直接失败，不盲按。
- `ui.observe` 技能返回 `data.loading`，摘要追加“（加载中）”。

**安全策略（`client/lumine2_client/env/ui_policy.py`，在 `UiSkillRuntime` 硬执行）**

- **高影响操作确认**：`map.teleport` / `map.travel` 仅在调用来源为 `intent`（用户启动指令路由）或 `cli`（人工/评测命令）、或参数 `confirm=true`、或 `dry_run` 演练时放行；模型思考链 `<ui_call>` 不带 `confirm` 直接返回 `error="confirmation_required"` 且零输入。可用 `LUMINE_UI_REQUIRE_CONFIRM=0` 关闭（探针/评测用）；提示词段落已补充该规则与 `"confirm":true` 写法。
- **点击白名单**：`click_point` 校验目标在画面内（`click_out_of_frame`）且当识别计划提供 bbox 时点必须落在 bbox（±2px 容差，`click_not_in_target`）；技能参数不接受裸像素坐标，坐标只来自模板/OCR/锚点/路线规划的识别结果。焦点守卫在任何输入前执行（`focus_lost`，原有）。
- **未知界面不乱按**：`ui.return_main` 遇到 `category=="unknown"`（含加载中）立即返回 `error="ui_state_unknown"`（`data.loading` 标记是否黑/白屏），不再按 ESC；已知类别（bag/menu/big_map/domain/prompt/talk）流程不变，已知类别卡死仍 6 次后 `return_main_failed`。
- **单技能动作预算**（每次 `run()` 重置）：点击 ≤24、按键 ≤24、拖拽 ≤48、滚动事件 ≤96、光标移动 ≤80；超限抛 `error="action_budget_exceeded"` 安全中止（总时长仍由 `skill_timeout` 120s 约束；实测 `map.travel` 约 10 次拖拽 + 十几次滚动、`bag.scan` ≤ 数十次滚动均在预算内）。

**多分辨率 / 多语言 / 资产版本化**

- 回归测试覆盖 1280×720、1600×900、1920×1080、2560×1440、3840×2160（由实测 1080p 大地图帧缩放）：状态分类均为 `big_map`、24 个传送锚点全部命中且与参考缩放位置误差 ≤8px。修复：小地图（<0.95×参考尺寸）下锚点模板匹配阈值增加 0.004 边距（720p/900p 原来各有 1 个 0.9209 边界误检），1080p 及以上不变。
- 面板 OCR 关键词增加英文兜底：标题 `Teleport Waypoint`/`Statue of The Seven`/`Domain`，确认按钮 `Teleport`/`Confirm`/`OK`；`go_teleport` 模板仍作为语言无关回退。完整多语言（其他语种 OCR 文案/字体）仍未覆盖。
- 资产版本化：`AssetPack` 增加 `version/bettergi_version/locale_overrides` 与 `assets_version` 属性（`v1+bgi.0.68.1-alpha.1`）；`/health`（`SERVICE_VERSION=6`）新增顶层 `assets_version`、`reference_size` 及 `assets.version/bettergi_version/assets_version/reference_size`，客户端/运维可据此判断模板资产是否需要重新导入。

**`ui_eval` 回放评测初版（`client/lumine2_client/env/ui_eval.py`）**

- JSONL 用例（文件或目录）：`{name, scenario, skill:{name,args,source}, expect:{ok,error,summary_contains,summary_not_contains,clicks,max_clicks,max_ms,forbid_actions,forbid_clicks,misoperations}}`；内置 6 个确定性脚本场景（`observe_main`、`return_main_bag`、`unknown_ui_stops`、`teleport_visible_pin`、`teleport_requires_confirm`、`map_position`），用假 Game/Sidecar + 模拟时钟驱动真实 `UiSkillRuntime`；默认套件 `client/lumine2_client/env/eval_suites/ui_suite.jsonl` 7 条用例。
- 指标：成功率、平均耗时（模拟时钟，确定性）、逐用例动作序列与**误操作数**（命中 `forbid_actions` / `forbid_clicks` 的输入次数，必须为 0）；CLI：`python -m lumine2_client.env.ui_eval [--suite <path>] [--json out.json]`，任一用例失败或误操作 >0 时退出码 1，可直接作为回归门禁。当前默认套件结果：7/7 通过，`misoperations=0`，平均 763ms（模拟）。

**测试与验收**：服务端新增 `server/tests/test_ui_stability.py`（14）、`server/tests/test_ui_resolution.py`（3，含 `/health` 版本断言）、`test_ui_assets.py` 版本字段、`test_ui_state.py` 英文确认词；服务端 UI 测试 67 + 地图 31 全过（`test_ui_*.py`、`test_map_*.py`）。客户端新增 `tests/test_ui_policy.py`（16：确认/来源/演练/开关、白名单、预算、`click_and_verify`、`verify_frames`）与 `tests/test_ui_eval.py`（7：默认套件、误操作统计、失败检查、CLI）；原 `test_ui_skills` 未知界面用例改为“禁止盲按”、`test_map_skills` 的 `map.travel` 用例来源由 `ui_call` 改为 `intent`（测试语义为显式用户指令）；客户端全套 **238 tests OK (skipped=3)**。8010 sidecar 已重启为 v6（`assets_version=v1+bgi.0.68.1-alpha.1`、`reference_size=1920x1080`、`map.loaded=true`、`warmed=true`）。

**限制**：`ui_eval` 当前是“脚本化假环境 + 真实技能代码”的确定性回放，不直接重放任意录制的真实帧序列（实时 sidecar 感知回放可后续作为第二类用例扩展）；动作预算为常量默认值（未做参数化 CLI 配置）；点击白名单对没有 bbox 的规划点（如地图路线投影点）只能做画面范围校验，依赖服务端计划本身的可靠性；多语言仅补英文关键词与模板回退。

### 11.4 M4 先行：每日委托确定性技能 `daily.assist` 与实机迭代（2026-12-30）

**目标与约束**：实机任务「完成每日委托龙与山」；约束为不微调模型权重、不引入更大的 LLM。VLM 直控实测 527 步零 `<ui_call>`、不会主动追踪委托且误触供奉，因此把探索性决策交给确定性技能链，模型仅负责汇报结果。

**新增**（`client/lumine2_client/env/daily_skills.py`，全部经 `UiSkillRuntime` 并受安全策略/动作预算约束）：

- `quest.marker`：`_ensure_big_map` 开图 → HSV 找紫色每日委托标记（V 中位 ≥176、S 中位 ≥80、填充 ≥0.18，面积/尺寸按 1280 基准缩放）→ `/map/plan_route` SIFT 视图把屏幕点投影到世界坐标 → `/map/points` 取 450m 内最近传送点（`TeleportWaypoint`/`Goddess`）。
- `nav.walk`：仅用 `/map/position`（小地图 SIFT）闭环：按住 W，按相邻两次定位位移求朝向误差，鼠标转向（在线学习 `deg/px` 增益并在方向矛盾时翻转符号），受阻时 跳跃 → 绕行（偏离目标方向 65°，左右交替，时长 2.8+0.9×轮次）→ `walk_blocked`/`walk_timeout`。
- `dialog.auto`：F 交互 → 空格推进 → OCR 选项 → 回到主界面。
- `daily.assist`：未知界面恢复阶梯 → 回主界面 →（J 打开任务界面，OCR 选「龙与山」行，点「追踪目标」；若已是「停止追踪」则只关界面）→ `quest.marker` → 最近锚点 `map.travel`（失败自动换下一锚点，默认最多 3 个）→ `nav.walk` 到标记 → `dialog.auto`。路由：`完成每日委托*` → `daily.assist{commission}`（`ui_intent.route_instruction`）。
- 安全与诊断：`daily.assist` 纳入高影响确认（模型 `<ui_call>` 需 `confirm=true`）；`run.py` 首轮意图技能失败即停（`LUMINE_UI_STOP_ON_INTENT_FAILURE`，退出码 2）；`SKILL_BUDGET_OVERRIDES["daily.assist"]` 放宽预算（点击 48 / 键 72 / 拖 160 / 滚 320 / 移 200 / 转 600）；`wait()` 也校验技能总超时；`SkillError` 结果附 `action_trace`（动作计数 + 最近 40 条）；`daily_skills._dbg` 输出 `[daily] {...}` 结构化日志，`LUMINE_UI_DUMP_DIR` 下转储诊断帧 `diag_*.jpg`。

**实机迭代（klvf-16，run_1–run_23）暴露的问题与修复**

| run | 暴露的问题 | 修复 |
|---|---|---|
| 1/2 | 旧客户端无 UI 技能：527 步 0 次 `<ui_call>`、不思考、掉塔后 330 步翻背包找食物 | 启用 UI 技能；新增 `tools/monitor_run.py` 推理链监控（逐步截图/思考/告警） |
| 3 | 加载黑屏被误判 `menu` 并“点关闭”；技能失败后模型自由操作，向七天神像执行“全部供奉” | `ui_state.observe` 对 loading 帧强制 `unknown+loading`；失败即停 + 提示词禁令 + 监控高风险词告警 |
| 4 | 点击锚点未弹传送面板（`panel_missing`），且残留面板 | 面板校验后清理 + 提示重试 |
| 5 | 派蒙菜单（无模板，`unknown`）上死等 60s | 稳定未知界面按 OCR：有菜单词 → ESC |
| 6 | 传送成功但行走原地转圈（转向增益偏小 4 倍、每步打满 700px） | 每步上限降到 180px（≈19°），转后等待镜头稳定 |
| 7 | 圣火竞技场蓝雾被判为紫色委托标记，传错锚点 | HSV 中位 V/S 阈值收紧并按 V+S 排序 |
| 8 | 发现左上追踪的是活动任务「冒险试炼·全域镇卫」而非委托 | 新增 `_track_commission`（J → OCR 选行 → 追踪目标/已追踪） |
| 9/10 | 确认已追踪；run_10 传送后 105s 在 389m 处 `walk_blocked`（地形 + 增益符号错误越走越远） | 行走转向改为在线学习增益（可翻转符号） |
| 11/12/13 | 点到玩家自定义标点弹出「标记」面板（`panel_missing`）并留屏；随后从带面板的大地图/派蒙菜单出发 60s `ui_state_unknown` 且无现场证据 | 增加 `[daily]` 诊断日志 + 诊断帧转储；`map.travel` 识别「标记」面板（OCR 含 标记/总标记/确认）→ ESC → 偏移重点击 → 新错误 `pin_panel_blocked`；`daily.assist` 自动换下一锚点 |
| 14 | 确认标点遮挡锚点；清理浮层时用过期观测多按 ESC 把地图关掉 | 清理前重新抓帧观测；`map.travel` 偏移重点击；`pin_panel_blocked` |
| 15 | 同一区域多个锚点被标点挡住，反复 ESC/换锚点耗尽按键预算（key 25/24） | 上调 `daily.assist` 预算；`wait()` 校验超时；失败结果带 `action_trace` |
| 16 | 回退到 1182（隆崛坡）传送成功；行走到 108m 被巨树/崖壁挡住 `walk_blocked` | 行走受阻改为绕行（替代原地跳/小侧移） |
| 17–21 | 角色停在崖壁/巨树干上：HUD 隐藏、OCR 只有 UID 与杂字，J 无效，ESC 只能在菜单间来回 | 新增 `_recover_to_main` 阶梯：OCR 判「菜单词」→ESC、「无 UI 文本」→X 松手落地；`_track_commission` 按 J 后轮询 5s 等任务界面出现，必要时恢复后重试 |
| 22 | 追踪、标记、传送 1182 全成功；行走 170m→108m 稳定收敛后被悬木人巨树挡住 | 增益符号与学习验证正常；绕行逻辑已加 |
| 23 | 锚点 1304 遮挡 → 改为「ESC→放大一级→重新投影点击（偏移环 ±34px）」；测试中途并行 `map_probe` 抢焦点导致客户端暂停输入并 `click_failed` | `zoom_in_for_pin` 重试；运行期间禁止并行探针（会抢焦点） |

**状态**：截至 run_23，`daily.assist` 已稳定完成「回主界面 → 追踪委托 → 地图定位标记 → 换锚点传送（含被标点遮挡时的放大重试）」；行走在直线可达段（170m→108m）已稳定；剩余卡点在悬木人巨树的高差地形与对话步骤（尚未走到）。远程主机 02:11 起暂时失联，恢复后继续。测试：client 262 OK（skipped=3，新增 `test_daily_skills` 21、`test_map_skills` 17）。

**泛化到其他任务**：`_track_commission`（J → OCR 任务名 → 追踪/已追踪）与 `dialog.auto` 与任务类型无关；`quest.marker` 目前只识别每日委托的紫色菱形标记，魔神/世界任务标记颜色与形状不同，需要补充对应阈值或改用「追踪后从任务界面读取目标区域」。因此把委托技能改造成通用 `task.assist` 只需要少量适配。
