# BetterGI 的 UI 识别工具箱与 Lumine2 复用评估

日期：2026-12-29
来源：`F:\github\better-genshin-impact`（BetterGI，C#/.NET WPF，GPLv3；本文只做只读分析，未复制代码）
目的：回答「BetterGI 还有哪些 UI 识别工具」以及「能否用到 Lumine2 客户端 + 8010 sidecar 的工具链里」。

## 一、结论

1. **BetterGI 的 UI 识别不止模板匹配**，它有一套完整分层：场景状态检测（BvStatus/BvChatUi）→ 声明式识别对象（模板/颜色/OCR/OCR+颜色/YOLO）→ 专用识别器（物品图标 ONNX embedding、头像网格、背包数字 OCR、地图标记）→ 任务级状态机（`ISoloTask`/`StateMachineBase`）。很多能力对 Lumine2 现阶段的 `ui.observe` / `bag.scan` / `map.teleport` 直接有用。
2. **可以应用，但推荐「复用素材/模型 + Python 重写薄逻辑」，而不是把 BetterGI 当服务接进来**。BetterGI 是 GUI 程序，识别与操作强绑定自己的 `GameRuntime`（截图、输入、配置），没有面向外部的识别 RPC；直接桥接成本高。
3. **最值得先搬的三块**：① 场景/按钮模板与 `Recognition.json` 声明式规则（立即可用，纯 OpenCV）；② 背包物品 ONNX 图标识别器 + 网格数量 OCR（可升级/替代我们的 wiki 图标模板匹配）；③ 地图缩放等级与 `TpTask` 的候选锚点逻辑（补完 `map.teleport`）。模型文件不在 git 仓库，需从 BetterGI release 包的 `Assets/Model` 获取。

## 二、BetterGI 识别工具清单

### 1. 场景 / UI 状态检测（`GameTask/Common/BgiVision/`）

| 能力 | 入口 | 技术 | 可识别的界面 |
| --- | --- | --- | --- |
| 顶层界面分类 | `Bv.WhichGameUi` → `Main/Talk/BigMap/Unknown` | 模板 + 状态组合 | 大世界主界面、对话、大地图 |
| 主界面 | `Bv.IsInMainUi` | 模板 `paimon_menu.png` + 排除复活提示 | 派蒙菜单图标在屏 |
| 大地图 | `Bv.IsInBigMapUi` / `BigMapIsUnderground` / `GetBigMapScale` | 模板 `MapScaleButton`/`MapSettingsButton`/`MapUndergroundSwitchButton`；缩放条位置换算 1.0–6.0 | 大地图、地底图层、当前缩放等级 |
| 对话 / 弹窗 | `IsInTalkUi`（`AutoSkip/disabled_ui.png`）、`IsInPromptDialog`、`IsInRevivePrompt`、`ClickIfInReviveModal` | 模板 + OCR | 剧情对话、底部提示、复活弹窗 |
| 任意可关闭 UI | `IsInAnyClosableUi` | 模板 `MapCloseButton` | 带右上角关闭按钮的菜单（背包/地图/纪行等） |
| 其它 | `IsInDomain`、`IsInGameReadyUi`、`IsInPartyViewUi`、`CurrentAvatarIsLowHp`、`Uid` | 模板 + 像素取色 + OCR | 秘境、队伍界面、血量、UID |
| 聊天界面 | `Bv.DetectChatUiState` → `Closed/PanelOpen/InputOpen` | 区域裁剪 + 亮色圆角按钮/省略号形状计数 | 聊天面板、输入框 |
| 技能/角色 | `Bv.IsSkillReady`、`IsCharacterActive` | 图标/颜色 | 技能是否就绪、当前出战角色 |

另有 `BvSimpleOperation`（通用按钮点击：`FindAndClick`、`ClickConfirmButton`、`ClickWhiteConfirmButton`、`ClickBlackCancelButton`、`ClickOnlineYesButton`、`FindFAndPress` 等，走 `Element/Assets` 的 `btn_*` 模板）和 `BvOcr.FindFKeyText`。

### 2. 模板素材库与声明式识别（`Core/Recognition/`）

- 仓库内共 292 张 PNG 模板，按任务分组，**1920×1080 基准，按捕获分辨率缩放**（`RecognitionAssets`）：
  - `Common/Element/Assets`（78 张）：`paimon_menu`、`in_domain`、`page_close_white`、`btn_white_confirm/cancel`、`btn_black_confirm/cancel`、`btn_online_yes/no`、`btn_artifact_salvage`、**9 个背包页签的 checked/unchecked 模板**（`bag_material_checked` 等）、`key_space/key_x/esc_*` 等。
  - `QuickTeleport/Assets`（34 张）：`TeleportWaypoint`、`StatueOfTheSeven`、`Domain/Domain2`、`MapCloseButton`、`MapScaleButton`、`MapSettingsButton`、`MapUnderground*`、`GoTeleport`、`MapChoose`、地区特色标记等。
  - `AutoSkip/Assets`（24 张）：对话/自动剧情相关按钮；`AutoLeyLineOutcrop`（22 张）、`AutoFight`（16 张）、`AutoGeniusInvokation`（33 张）等。
- `RecognitionObject` 支持 6 种识别类型：`TemplateMatch`（灰度/3 通道、可掩膜、二值化匹配、最大匹配数）、`ColorMatch`、`OcrMatch`、`Ocr`、`ColorRangeAndOcr`、`Detect`（YOLO）。
- 规则可 JSON 化：`GameTask/*/Assets/Recognition.json` 声明 ROI、模板名、阈值、颜色等，由 `RecognitionObjectJsonLoader` 加载（例：`QuickClaimReward/Assets/Recognition.json`、各任务目录）。**这套 JSON 结构可以原样搬给 Python sidecar 解析。**
- OpenCV 辅助：`MatchTemplateHelper`（单/多目标、多图匹配）、`ImageDifferenceDetector`（帧差）、`TemplateMatchStabilityDetector`（动画稳定等待）、`ContoursHelper`、`CommonRecognition.FindGameButton`。

### 3. OCR 栈（`Core/Recognition/OCR`、`ONNX`、`Ncnn`）

- 默认内置 **PP-OCRv6 small det + rec ONNX**（`Assets/Model/PaddleOCR/...`），可切换 NCNN 后端或专用模型（`YasModel`/`YapModel`，用于小地图/特定文字如 `PickTextInference`）。
- ONNX Runtime 后端可路由：CPU / CUDA / DirectML / OpenVINO / TensorRT（`BgiOnnxFactory`、`InferenceRuntimeService`）。
- 支持「仅识别」`RecognitionObject.Ocr(x,y,w,h)` 与「提取颜色再 OCR」`ColorRangeAndOcr`。
- **`GridItemCountRecognizer`**（背包数量专用）：裁剪格子底部 → 放大 3x → HSV 低饱和/低明度掩膜提取深灰数字 → 连通域过滤（面积/高度/贴底比例）→ 反色、归一化高度 48px 送无检测器 OCR → 解析 + 结构修正（`7` 误识 `1` 等）。

### 4. 背包 / 网格 / 图标识别（`GameTask/Common/Job`、`GameTask/Model/GameUI`、`GameTask/GetGridIcons`）

- 网格几何：`GridScreen` + `GridParams`（每页的行列、格子尺寸、偏移、可滚动区域；`GridScroller` 滚轮翻页）。
- 图标识别两种模式（`ItemIconRecognitionMode`）：
  - `Item`：`ItemV2/item.onnx` 提取 125×125 BGR 图标的 embedding（输入归一化 `(p-127.5)/127.5`、RGB、NCHW），与 `ItemV2/item.csv` 的原型向量做余弦相似度，阈值 0.75；同时带别名、背包页（`page`）、页内排序（`sort_order`）、稀有度等元数据（`ItemMetadataCache`、`InventoryCatalog`）。
  - `GridIcon`：`Item/gridIcon.onnx` + `Item/items.csv`（约 918 条原型），供网格图标任务使用。
- 头像识别：`AvatarGridIconRecognizer`（`AvatarGridIcon/avatar.onnx` + `avatar.csv` 原型余弦）。
- 业务逻辑：`CountInventoryItem`（按页分组、`ItemMetadataCache` 的 page/sort_order 提前结束、别名 `ResolveAliasedItemNameAsync` 点格子 OCR 详情名）、`GetGridIconsTask`、`AutoArtifactSalvageTask`（打开背包/切页/选五星/分解的完整状态机）。

### 5. 地图 / 传送（`GameTask/AutoTrackPath/TpTask.cs`、`Common/Map`、`QuickTeleport`）

- 地图标记模板 34 张（见上）；`GetBigMapScale` 由缩放条位置换算缩放等级。
- `TpTask`（约 3800 行）实现完整传送状态机：切换国家/地图层 → 缩放/拖拽到目标坐标 → 模板匹配附近锚点（`TeleportWaypoint`/神像/秘境等）→ 处理重叠候选（`MapChoose` 候选面板 + 名称 OCR）→ 点选 → 点「传送」→ 失败重试；脚本层暴露 `Genshin.Tp(x, y)`、`MoveMapTo`、`ClickMapPoint`、`SetBigMapZoomLevel`、`GetBigMapScale` 等。
- 小地图/位置：`MiniMapSiftLocator` + `MapManager`（SIFT 匹配大世界瓦片地图，`GetPositionFromMap`/`GetPositionFromBigMap`），用于「我现在在哪」和传送落地校验；需要额外地图瓦片资源（`Assets/Map`，不在 git 中）。

### 6. 检测模型（YOLO / ONNX）

- `BgiOnnxModel` 注册的模型：`ItemIcon`、`GridIcon`、`AvatarGridIcon`、`MiniMapClassify`（小地图区域分类）、`PpOcrDetV6`/`PpOcrRecV6`、`SileroVad`，以及场景模型 `BgiFish`、`BgiTree`、`BgiWorld`、`BgiMine`（大世界目标检测，非 UI）。
- 脚本层 `YoloPredictorFactory` 允许脚本加载任意 `.onnx` YOLO 模型对当前游戏截图推理（可自训 UI 检测器，但当前内置模型不针对 UI）。
- 模型本体不在仓库，发布包运行时位于 `Assets/Model/...`。

### 7. 可借鉴的任务状态机（不直接复用代码）

`ReturnMainUiTask`（ESC/B 回主界面 + 校验）、`ChooseTalkOptionTask`（对话选项 OCR + 点击）、`GoToCraftingBenchTask` / `GoToAdventurersGuildTask`（地图选点 + 传送）、`CraftMaterialTask`（合成台流程）、`SwitchPartyTask` / `SwitchCharacterStateMachineTask`、`ClaimMailRewardsTask` / `ClaimBattlePassRewardsTask`、`WaitForGameReadyTask`、`AutoArtifactSalvageTask`、`AutoCookTask`。以及 `ISoloTask<TParam,TData>` / `StateMachineBase`（`[StateDetector]`/`[StateHandler]`）的「检测-处理-重试」范式。

## 三、怎么用到 Lumine2（推荐架构）

```
BetterGI 素材/模型 (PNG 模板 + Recognition.json + ONNX + item.csv)
        │  只读复用/格式兼容
        ▼
Python 侧车 8010 (server/sash/ui_service.py + 新 perception 模块)
  ├─ ui_state(frame)      场景/页签/弹窗检测（BvStatus 等价物）
  ├─ ui_locate(frame, ...) 现有 OCR + 图标模板（扩展模板库）
  ├─ bag_scan(frame)       网格 + 图标识别（ONNX 或 wiki 索引）+ 数量 OCR
  └─ map_markers(frame)    锚点/神像/秘境模板 + 缩放等级 + 候选面板 OCR
        ▲ HTTP RPC（截图 JPEG + JSON）
客户端 Lumine2（技能状态机 + 6-action）
  ├─ ui.observe / ui.return_main / bag.scan / map.teleport ...
  └─ LLM 只在两端：选工具/说目标名、读 <tool_result> 汇总；不看图找像素
```

### 三种复用方式对比

| 方式 | 做法 | 优点 | 缺点 / 风险 |
| --- | --- | --- | --- |
| A. 复用素材/模型，Python 重写薄逻辑（推荐） | 直接读 BetterGI 的 PNG 模板、`Recognition.json` 语义、ONNX 模型、`item.csv`；在 sidecar 用 `opencv-python` + `onnxruntime` 实现几十行检测函数 | 见效快；与现有 Python 栈一致；已有地图锚点匹配验证成功 | 需获取 release 里的 `Assets/Model`；注意 GPLv3 与素材版权 |
| B. 移植 C# 算法 | 逐段翻译 `BvStatus`/`GridItemCountRecognizer`/`ItemIconRecognizer`/`TpTask` 等 | 行为贴近 BetterGI | 工作量大；`TpTask` 强耦合 BetterGI 运行时，不建议整体移植 |
| C. 把 BetterGI 当外部服务 | 启动 BetterGI 进程/脚本引擎，通过桥接调用其 `Genshin.*` | 直接复用全部任务 | WPF GUI、绑定自身截图/输入/配置，无 headless RPC；不适合作为 Lumine2 依赖 |

### 与当前工具链的接入优先级

| 优先级 | 能力 | 用的 BetterGI 资产 | 解决 Lumine2 什么问题 |
| --- | --- | --- | --- |
| **P0** | `ui.observe` 场景/界面状态 | `paimon_menu`、`MapScaleButton`、`MapSettingsButton`、`MapCloseButton`、`disabled_ui`、`page_close_white`、9 个 `bag_*_checked` 页签、`Recognition.json` 规则 | 现在 sidecar 只会 OCR + `close_x`，不知道「当前在哪个界面/哪个背包页」；技能无法安全决定按 ESC/切页/点关闭 |
| **P0** | 通用按钮模板点击 | `btn_white_confirm/cancel`、`btn_black_confirm/cancel`、`btn_online_yes/no`、`btn_claim_encounter_points_rewards`、`page_close_white` 等 | 图标按钮/确认弹窗不依赖 OCR 文案，中英文/错字都能点；补齐 `icons` 只有 `close_x` 的缺口 |
| **P1** | `bag.scan` 升级 | `ItemV2/item.onnx` + `item.csv`（或 `gridIcon.onnx`）、`GridItemCountRecognizer`、`ItemMetadataCache`（page/sort/aliases）、`CountInventoryItem` 逻辑 | 替代/兜底我们的 wiki 图标匹配（40 格曾靠人工复核原胚区分）；模型 embedding 对同类原胚/变体更稳；页/排序/别名支持 `bag.find` 免翻全背包 |
| **P1** | `map.teleport` 完整技能 | `QuickTeleport` 34 张模板（已用）、`GetBigMapScale`、`TpTask` 候选/重试/缩放拖拽逻辑、`MapChoose` | 已证明「点锚点→OCR 面包屑→点传送」可行；补齐视野外锚点、缩放等级、同区多锚点消歧 |
| **P2** | OCR 引擎替换/补充 | PP-OCRv6 ONNX（det+rec slim），按需切 CPU/CUDA/DirectML | RapidOCR 已可用；遇到地图地区名 3 处误字、数字 7/1 混淆时可对比换引擎或加 `GridItemCountRecognizer` 预处理 |
| **P2** | 位置定位与校验 | `MiniMapSiftLocator` + 地图瓦片、`GetPositionFromMap` | 传送前确认当前位置、传送后验证落地；需要额外地图瓦片资源 |
| **P2** | 其它 UI 技能蓝图 | `ReturnMainUiTask`、`ChooseTalkOptionTask`、`AutoArtifactSalvageTask`、`ClaimMailRewardsTask` 等 | 直接抄流程与边界处理（弹窗、动画等待、失败重试）到客户端技能状态机 |
| **P3** | 自定义 YOLO 检测 | `BgiYoloPredictor` + 自训 ONNX | 以后做通用图标/怪物/目标检测；当前 UI 需求用模板+OCR 已够 |

## 四、注意点

- **许可**：BetterGI 代码为 GPLv3。内部自用无碍；若 Lumine2 要分发，直接拷贝其代码/素材需评估 GPLv3 传染性，或只参考思路自行实现、自采素材。模板/图标/游戏数据版权归米哈游；模型文件在 release 包中，需遵守其附带条款。
- **分辨率**：BetterGI 素材以 1920×1080 为基准并按捕获分辨率缩放；我们当前抓帧是 1920×1080，若支持 1280×720/其它分辨率需在 sidecar 里加同样的缩放系数。
- **模型获取**：git 仓库没有 `Assets/Model` 与 `Assets/Map`；需要下载 BetterGI release 包（或单独的资源包）取 `ItemV2/item.onnx`、`item.csv`、`GridIcon`、`AvatarGridIcon`、`PaddleOCR` 等；模板 PNG 与 `Recognition.json` 已在仓库里可直接用。
- **不要做的事**：不要把 `TpTask` 3800 行整体翻译；不要让模型直接看图找锚点/图标；不要把 BetterGI 当作 headless 服务依赖。

## 五、建议的下一步试点

1. 把 `Element/Assets` + `QuickTeleport/Assets` 的模板与 `Recognition.json` 规则接入 sidecar，实现 `ui_state`（Main/Talk/BigMap/Closable/BagTab）并在已有 `live_frame.png`（地图）、`map_after_click.png`（地图+面板）、`bag_frame.png`（背包）上回归。
2. 下载 BetterGI release 的 `Assets/Model/ItemV2` 等资源，在 server venv 装 `onnxruntime`，用 `ItemIconRecognizer` 的预处理+原型余弦在背包 40 格上复测，与 wiki 匹配结果对比准确率/速度。
3. 基于已通过的锚点匹配 + 面包屑 OCR，先实现最小 `map.teleport(target)` 状态机（当前视野内锚点），再补 `GetBigMapScale` 与拖拽缩放。
