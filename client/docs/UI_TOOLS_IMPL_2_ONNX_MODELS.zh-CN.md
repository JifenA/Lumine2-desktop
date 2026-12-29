# 阶段二：接入 BetterGI 模型资源（Assets/Model）· 代码修改大纲

> 对应分级：**拿到 BetterGI release 的模型资源后就能做（Assets/Model）**
> 前置：阶段一（`ui.observe` 场景/背包页签识别、模板点击、`ui_skills` 框架、`<tool_result>` 回灌）
> 范围：物品图标 ONNX 识别（`ItemV2/item.onnx` 或 `Item/gridIcon.onnx`）、数量裁剪 OCR（`GridItemCountRecognizer` 移植）、物品元数据（页/排序/别名）、背包网格扫描技能 `bag.scan` / `bag.count` / `bag.find`、可选头像识别 `avatar.onnx`、可选 PP-OCRv6。
> 不包含：地图瓦片定位、自定义 YOLO、任务技能扩展（阶段三）。

## 1. 资源与依赖准备

### 1.1 需要从 BetterGI release 包获取的文件（git 仓库没有）

| 模型/数据 | release 内路径 | 输入/输出（C# 实现为准） | 用途 |
| --- | --- | --- | --- |
| 物品 embedding | `Assets/Model/ItemV2/item.onnx` | 输入 `input_image` `[1,3,125,125]` float32；输出含 `embedding`（L2 归一化后与原型余弦） | `ItemRecognizer` 主模式 |
| 物品原型 + 元数据 | `Assets/Model/ItemV2/item.csv` | 表头含 `item_name`、`item_class_id`、`quality_level`、`embedding`（base64 float32 小端），另有 `page`、`sort_order`、`aliases`（`ItemMetadataCache` 用，`|` 分隔别名） | 原型矩阵 + 页/排序/别名 |
| 网格图标模型 | `Assets/Model/Item/gridIcon.onnx` + `Assets/Model/Item/items.csv` | 输入 `input_image` `[1,3,125,125]`，归一化 `1/255`、RGB；输出 `results[0]` 特征（欧氏距离 <10 判命中）、`results[2]` 星级；模型元数据 `prefix_list`；CSV：第 1 列名称 + 第 2 列 base64 float32（约 918 条） | `GridIconRecognizer` 备选模式 |
| 头像模型 | `Assets/Model/AvatarGridIcon/avatar.onnx` + `avatar.csv` | 头像 115×115、元素 48→64 裁剪；原型 CSV 含角色名/元素/embedding | 阶段二可选：队伍/角色网格 |
| OCR v6（可选） | `Assets/Model/PaddleOCR/Det/V6/.../slim.onnx`、`Rec/V6/.../slim.onnx` | PP-OCRv6 det+rec | 替换/对比 RapidOCR（当前先保留 RapidOCR） |
| 小地图分类（阶段三） | `Assets/Model/Map/minimap_classify.onnx` | — | 暂不使用 |

> 版本绑定：把 release 版本号/文件 md5 写进 `manifest`，升级模型时重跑导入和回放测试，避免 `item.csv` 与 `item.onnx` 不配套。

### 1.2 依赖与目录

- `onnxruntime`：确认 `server/.venv-windows` 已装（当前已存在），并在 `server/pyproject.toml` 正式声明；默认 **CPUExecutionProvider**（图标模型很小，避免与 8000 的 Lumine2 抢显存）；可选 `LUMINE_ONNX_PROVIDER=cpu|cuda|dml`，GPU 需装 `onnxruntime-gpu` 且启动前设置 `CUDA_VISIBLE_DEVICES`/显存上限。
- 模型目录：`server/sash/ui_assets/models/bettergi/`（不提交，由脚本导入）；可用 `LUMINE_UI_MODELS_DIR` 覆盖。
- 导入脚本 `tools/import_bettergi_models.py --src <BetterGI 解压目录>/Assets/Model --out server/sash/ui_assets/models/bettergi --verify`：
  - 复制上表文件，生成 `manifest.json`（release 版本、文件 md5/size、`recognizer_default`）；
  - `--verify` 用 onnxruntime 创建 session，检查输入/输出名（`input_image`、`embedding` 等）与 CSV 行数、字段齐全；
  - 缺文件时打印可执行的下载说明；不让服务启动失败。

## 2. 改动文件总览

| 文件 | 类型 | 内容 |
| --- | --- | --- |
| `tools/import_bettergi_models.py` | 新增 | 导入/校验模型与 CSV，写 manifest |
| `server/sash/ui_assets/models/bettergi/` | 新增（gitignore） | 模型与 CSV 本地副本 |
| `server/sash/item_recognizer.py` | 新增 | `ItemIconRecognizer`（ItemV2 余弦 + GridIcon 距离）、`AvatarIconRecognizer`、CSV 解析、缓存、`recognize(icon_bgr) -> TopK` |
| `server/sash/grid_scan.py` | 新增 | 页面网格几何（`GridParams` 移植）、格子枚举（轮廓/标定两种）、`GridItemCountRecognizer` 移植、单帧扫描 `scan_frame()` |
| `server/sash/bag_meta.py` | 新增 | 移植 `ItemMetadataCache`：物品名/别名 → 页、sort_order、别名组 |
| `server/sash/ui_service.py` | 修改 | 新增 `POST /bag/scan_frame`、`POST /bag/meta`、`POST /bag/recognize_icon`（调试）；`/health` 报告模型/识别器状态；lifespan 预热 |
| `server/sash/ui_perception.py` | 修改（小） | OCR 无检测器调用封装 `ocr_rec_only(image)`（复用 RapidOCR，`use_det=False, use_cls=False, use_rec=True`），供数量识别使用 |
| `client/lumine2_client/env/ui_remote.py` | 修改 | `bag_scan_frame()`、`bag_meta()` |
| `client/lumine2_client/env/bag_skills.py` | 新增 | `bag.scan`、`bag.count`、`bag.find` 技能状态机（注册到阶段一 `UiSkillRuntime`） |
| `client/lumine2_client/env/ui_skills.py` | 修改 | 注册 bag 技能；共享 `open_bag(page)` / 切页 / 滚动 / 详情校验辅助 |
| `client/lumine2_client/env/ui_intent.py` | 修改 | 增“背包扫描/查数量/找物品”指令路由（配合阶段一） |
| `server/tests/test_item_recognizer.py`、`test_grid_scan.py`、`test_bag_meta.py`、`test_bag_scan_api.py` | 新增 | 离线单测 + `bag_frame.png` 回放 |
| `client/tests/test_bag_skills.py` | 新增 | 假 GameEnv + 桩 sidecar 的背包技能测试 |
| `client/docs/UI_SKILLS.md` | 修改 | 工具结果 `summary` 格式、置信度与回退策略说明 |

## 3. 服务端详细设计

### 3.1 `item_recognizer.py`

```python
@dataclass(frozen=True)
class IconPrediction:
    name: str
    score: float            # ItemV2: cosine；GridIcon: -distance（保留原始 distance 字段）
    quality_level: int      # 圣遗物稀有度，非圣遗物 -1
    candidates: list[tuple[str, float]]  # top-k（k=3~5）

class ItemIconRecognizer:
    INPUT_SIZE = 125
    THRESHOLD_ITEM = 0.75
    def __init__(self, models_dir: Path, *, mode="item", provider="cpu", top_k=3)
    def recognize(self, icon_bgr: np.ndarray) -> IconPrediction | None
    def warmup(self) -> None
```

- **ItemV2 模式**（默认）：
  - 预处理对齐 C#：`cv2.resize(icon, (125,125))` → BGR→RGB → `(x/127.5 - 1.0)` → NCHW float32（等价 `BlobFromImage(scale=1/127.5, mean=127.5, swapRB=True)`）。
  - `session.run(None, {"input_image": tensor})`，按输出名取 `embedding`；L2 归一化。
  - 原型矩阵：从 `item.csv` 读 `embedding`（`base64.b64decode` → `np.frombuffer(..., dtype='<f4')`）后逐行 L2 归一化，堆成 `[N,D]` 矩阵；`scores = protos @ feat`，取 top-k。`score >= 0.75` 才算识别成功，否则返回 `None`（保留 candidates 供上层选择/detail OCR）。
  - CSV 解析：用 `csv.reader`（`quotechar='"'`），列名大小写不敏感找 `item_name/item_class_id/quality_level/embedding/page/sort_order/aliases`；`item_class_id` 以 `relic:` 开头视为圣遗物；空/非法行跳过并计数；启动时校验向量维度一致。
  - 别名/展示名：`item_name` 为展示名，`aliases` 在 `bag_meta.py` 中建反查索引。
- **GridIcon 模式**（`LUMINE_UI_RECOGNIZER=grid`）：
  - 预处理 `1/255`、RGB、NCHW；输入名同为 `input_image`；特征取 `results[0]`（按输出顺序）；最近邻欧氏距离 `< 10` 取最小距离原型；`results[2]` argmax 为星级；`prefix_list` 从模型 metadata 读取（onnxruntime `session.get_modelmeta().custom_metadata_map`）。
- **预热**：空 125×125 图跑一次；`/health` 暴露 `recognizer: {"mode":"item","prototypes":N,"dim":D,"loaded":true}`。
- **性能**：批量接口 `recognize_many(list[icon])`，一次 batch 或循环；单张 125×125 在 CPU 上应 < 10ms；原型矩阵常驻内存（N×D float32，约几 MB）。

### 3.2 `grid_scan.py`

#### 网格几何（移植 `GridParams` / `GridScreen`）

- 1080p 参考 ROI（来自 BetterGI `GridParams.cs`）：
  | 页面 | ROI (x,y,w,h) | 列数 | 备注 |
  | --- | --- | --- | --- |
  | Weapons / CharacterDevelopmentItems / Food / Materials / Gadget / Quest / PreciousItems / Furnishings | (106,110,1171,845) | 8 | 5 行可见（本机实测 117→124 宽、146.3 步长、120 起点；导出为 `CalibratedGrid` 覆盖值） |
  | Artifacts | (106,162,1171,783) | 8 | 首行 y 偏移不同 |
  | ArtifactSalvage | (48,106,1267,768) | 9 | 圣遗物分解页 |
  | Crafting | (45,175,705,780) | 5 | 合成台材料页 |
  | PartySetupCharacters | (24,86,766,743) | 5 | 队伍配置页 |
- 按 `scale = frame_w / 1920` 缩放 ROI；支持两种格子枚举：
  1. **标定网格**（默认，来自背包实测）：`x0=117, sx=146.3, w=124; y0=120, sy=175.25, h=124`，8 列 × 可见 5 行；按页面/分辨率偏移可由 manifest 覆盖（稳定、快）；
  2. **轮廓检测**（移植 `GridScreen.GetGridItems`）：HSV/亮度掩膜 → 外轮廓 → 宽度过滤 → 排序；在换分辨率/新页面时兜底。
- 每格裁剪：`icon = cell[0:w, 0:h]`，数量条 `count_strip = cell[0:w, h-2 : h+32]`（沿用背包实测；实际按格子高度比例参数化）。

#### 数量识别（移植 `GridItemCountRecognizer`）

- 参数默认：`Scale=3, MaxSaturation=140, MaxValue=210, MinComponentArea=20, MinComponentHeight=12, MinComponentBottomRatio=0.55, NarrowOneMaxAspectRatio=0.45, SevenMinAspectRatio=0.65, NormalizedHeight=48, VerticalPadding=6`。
- 步骤：
  1. `crop_count_area(item, scale=3)` 放大；
  2. 转 HSV，`inRange((0,0,0),(180,140,210))` 提取深灰数字；
  3. `findContours` 外轮廓 → `boundingRect` → 过滤宽>1、高≥12、面积≥20、底边≥55% 高度、按 x 排序；
  4. 合并前景外接矩形 → 紧裁 → 反色 → 等比例缩放到高 48（最近邻）→ 左右留白 24；
  5. OCR 仅识别：`engine(normalized_bgr, use_det=False, use_cls=False, use_rec=True)`（RapidOCR 已确认支持该签名）；
  6. 解析整数；结构修正：OCR 把 `7` 读成 `1` 且该字符宽高比 ≥0.65 时改回 7（按 C# 逻辑移植，结合连通域宽度）；失败返回 `-2` 并带 `reason`。
- 兼容原有替代路径：若移植版在旧样本上不如现有 4x 放大反转+全图 OCR（`ocr_counts.py`），保留 `count_mode="legacy"` 配置开关；验收以回放对比结果决定默认值。
- 第 5 行底部渐变遮罩：技能端在截图前先把鼠标移到物品网格区域（`/ui/observe` 后可移动光标到网格中心）让遮罩消失；或分两次取帧（滚动后/悬停后）。服务端 `scan_frame` 不负责移动光标，只在结果里标记 `count_ok:false` 的格子。

#### 单帧扫描 API 契约

`POST /bag/scan_frame`
```json
{
  "image": "<base64>",
  "page": "material",
  "mode": "auto",            // auto: item onnx → wiki fallback；item；grid；wiki_only
  "include_debug": false
}
```
响应：
```json
{
  "frame_size": [1920, 1080],
  "page": "material",
  "grid": {"columns": 8, "rows_visible": 5, "roi": [106,110,1277,955], "geometry": "calibrated"},
  "cells": [
    {
      "row": 0, "col": 0, "bbox": [117,120,241,244],
      "name": "奇异的「牙齿」", "score": 0.93, "recognizer": "item_onnx",
      "candidates": [{"name": "奇异的「牙齿」", "score": 0.93}, {"name": "…", "score": 0.61}],
      "quality_level": -1, "is_relic": false,
      "count": 4, "count_raw": "4", "count_ok": true,
      "flags": []
    }
  ],
  "summary": {"cells": 40, "named_cells": 40, "count_ok_cells": 40, "low_confidence": 0},
  "ms": {"geometry": 8.0, "icons": 210.0, "counts": 640.0, "total": 870.0}
}
```
- `cells` 按行优先；空位（最后一页尾部）不返回或 `empty:true`。
- 识别器回退：`mode=auto` 时 ONNX 命中（score≥0.75）直接用；未命中/低置信则调用阶段一之外的 wiki 图标索引匹配（可复用我们的 `wiki_icons/index.json` 做图标 sha/模板匹配，作为可选后端 `wiki`）；仍失败则 `name=null` + `candidates` 供 detail OCR。
- `/bag/meta`：`{"names":["铁块","北陆弓原胚"]}` → 返回各自 `{name, page, page_label, sort_order, aliases}`；未收录返回 `found:false`。
- `/bag/recognize_icon`（调试/单测）：`{"image"}` → `IconPrediction`。
- `/health` 增加 `models`: 文件存在性、md5、加载状态、原型数量、provider。

### 3.3 `bag_meta.py`

- 从 `item.csv` 的 `item_name/page/sort_order/aliases` 建索引（直接对应 BetterGI `ItemMetadataCache`）：
  - `TryGetPage(name_or_alias) -> page`
  - `TryGetSortOrder(name) -> int|None`（页内排序，靠前优先）
  - `GetAliases(name) -> list[str]`
- 注意 `page` 字段的枚举字符串与 `GridScreenName` 的对应（导入时打印未知 page 值并跳过，不崩溃）。
- 别名用于 `bag.find`：用户说“铁块”“白铁块”等别名都能落到同一物品条目。

## 4. 客户端详细设计

### 4.1 `ui_remote.py`

```python
def bag_scan_frame(self, frame, *, page="material", mode="auto", timeout=None) -> dict
def bag_meta(self, names, timeout=None) -> dict
```
- 复用 JPEG 编码；响应校验 `cells` 为 list。

### 4.2 `bag_skills.py`（注册到 `UiSkillRuntime`）

技能一：`bag.scan`
- 参数：`{"page": "材料"|"material", "mode":"auto", "max_pages": 6}`
- 流程：
  ```
  1. page 归一化（中文名/枚举映射）；调 /bag/meta 不需要，只需页面。
  2. ensure_bag_page(page):
       obs=ui.observe；若 cat in ("big_map","menu","talk")→先 ui.return_main（或 ESC）
       若 cat=="main"→press("b")（背包键）→wait 0.8s→observe
       若 cat!="bag"→失败 ui_state_unknown
       若 bag_page != page：点击对应 bag_<page>_checked/unchecked 模板中心→wait 0.5→观察确认 bag_page==page
  3. 把光标移到网格中心（避免底部渐变遮挡数量条）→ wait 0.2
  4. 逐屏扫描：
       seen_rows / merged = {}
       for screen in range(max_pages):
           frame=capture；r=remote.bag_scan_frame(frame, page=page)
           merge cells：按 (row,col) 位置 + 名称/图标指纹去重；首屏外每屏去掉与上屏重复的行
           if screen == 0: 记住 last_frame
           滚轮向下 1–2 格（按页面 S1Round/S2Round/S3Scale 或先固定 1 格 + 观察移动量）
           等 0.5s；frame2=capture；if frame_change(last_frame, frame2) < 阈值 → break（到底）
           if 连续两次没有新物品 → break
  5. 汇总：按 name 聚合数量（同名多格相加）；summary 文本给模型（“材料页共 40 格、36 种，共 2389 个；数量>100：铁块 1047、白铁块 537、水晶块 101；低置信 1 个：……”）；data 返回完整 cells（可按上限截断，如最多 60 项）。
  ```
- 去重说明：滚动后同一物品可能出现在上下屏重叠行；用 `(name, count, +/- 位置偏移)` 或让每屏只取新进入的行（按滚动像素偏移对齐）避免重复计数。若滚动量不稳定，改用“先滚到顶（连续上滚直到帧不变）→ 逐格滚，每次记录按行号”策略；实现时以远程实测校准。

技能二：`bag.count`
- 参数：`{"target":"铁块","page": null}`
- 流程：`meta = /bag/meta(["铁块"])` → 若命中 page 则只扫该页；否则扫当前页（或全部页，有上限）。用 `meta.sort_order` 做上限估计：若目标 sort_order 存在，可在累计物品行数超过 sort_order + 容差后提前停止（BetterGI `CountInventoryItem` 思路）。找到目标后累加所有同名格子的 `count`；detail OCR 校验（可选）确认名称一致后返回 `summary="材料页：铁块 × 1047（1 组，位于第 2 页第 7 格）"`。
- 低置信处理：若目标名的格子 score<0.75 或出现别名冲突 → 点击该格 → wait → OCR 右侧详情标题 → 与目标比对 → 关闭面板，确认后再计入。

技能三：`bag.find`
- 参数：`{"target":"北陆弓原胚"}` → 返回页/屏/格坐标与 bbox；可选 `click=True` 打开详情（不消耗、不操作）。

通用辅助（放 `ui_skills.py` 或 `bag_skills.py`）：
- `open_bag(page=None)`、`switch_bag_page(page)`（模板点击 + 校验）、`move_cursor_to_grid()`、`scroll_grid(direction, notches)`、`resolve_cell_detail(point)`（点格子 → OCR 面板标题/关闭 → 返回确认名）。
- 复用阶段一的 `SkillResult` 与远程/干跑模式；`bag.find`/`bag.count` 在 `dry_run` 不点击格子。

### 4.3 LLM 工具接入（沿用阶段一框架）

- 意图路由增加：“背包里(有)?(多少|几个)X”“统计背包/扫描背包”“找一下X在背包哪” → `bag.count` / `bag.scan` / `bag.find`；`<ui_call name="bag.scan">{"page":"材料"}</ui_call>` 也接受。
- 工具结果必须是**客户端预计算 summary**（模型不遍历长列表；此前实验证明它会漏项）。`data.cells` 最多附前 60 条，summary 中用“共 N 格/共 M 个/低置信 K 个”概述，模型只做复述。
- 与阶段一相同的门控：工具轮暂停推理与 6-action、动作块置空、不走 `refresh_action`、结果与提示合并为单条 text part 随新截图回灌，并声明“以此为准，忽略此前对背包的猜测”。

## 5. 测试计划与验收

### 5.1 离线回放（本地固定样本）

| 项目 | 方法 | 验收标准 |
| --- | --- | --- |
| 整帧识别 | `bag_frame.png`（材料页 40 格）→ `/bag/scan_frame` 与 `bag_identified.json` 对照 | 名称 top-1 正确 ≥ 38/40（目标 40/40；与 wiki 模板匹配 40/40 对比，记录差异项）；低置信项被正确标出 |
| 数量识别 | 与之前 `counts_ocr.json`/人工标准答案对照（前 4 行；第 5 行用 `scroll_down2.png` 或悬停帧） | 可读数量 ≥ 38/40；已知第 5 行遮罩帧返回 `count_ok:false` 而非错误数字 |
| 单图标 | 从 `bag_frame` 裁 40 个 icon 逐个 `recognize_icon` | top-1 准确率 ≥ 38/40，原胚/同形类有候选列表 |
| Spark 性能 | 单帧 40 格在 8 核 CPU（不占 GPU）| 目标 < 1.5s；`/health` 预热后首请求不冷启动 |
| 元数据 | `bag_meta` 查“铁块/白铁块/水晶块/北陆弓原胚/奇异的「牙齿」” | page/sort/aliases 正确；未知名字 `found:false` |
| 无模型降级 | `LUMINE_UI_MODELS_DIR` 指向空目录 | 服务启动成功，`/health.models.loaded=false`；`/bag/scan_frame` 返回 503 或 `recognition: unavailable`；旧 `/ui/locate` 不受影响 |

### 5.2 客户端技能单测（假 GameEnv + 桩 sidecar）

- `bag.scan`：从 main 开始 → 按 B → 切到材料页（模板命中）→ 扫描 2 屏（第 2 屏与第 1 屏重叠 2 行，验证去重）→ 汇总数量正确；从 big_map 开始会先返回主界面；页签点击失败会重试并报错。
- `bag.count`：meta 指定材料页直接打开；目标在第 2 屏命中；低置信时触发 detail OCR 查询；同名多格求和。
- `bag.find`：目标不存在 → `ok:false, error="item_not_found"` 带扫描范围提示。
- 干跑模式无真实点击；焦点丢失/远端超时安全退出。

### 5.3 远程验证（需用户同意改动背包界面）

1. `skill_probe.py --bag-scan-dry`：klvf-16 背包材料页截图 → 服务端识别，与已知 40 格比对；
2. `skill_probe.py --bag-tab`：仅切页（材料↔武器）再切回，验证模板点击与页签校验；
3. 完整 `bag.scan` / `bag.count 铁块`：允许滚动与悬停；验收汇总与之前人工结果一致（40 格、总量 2389、铁块 1047 等）。
4. 结束恢复原页面/位置（可选：滚回顶部）。

## 6. 实施里程碑

| 里程碑 | 内容 | 验收 |
| --- | --- | --- |
| M0 | 模型导入脚本 + 依赖声明 + `/health` 状态 | 导入校验通过；无模型时优雅降级 |
| M1 | `item_recognizer.py`（ItemV2 主 + GridIcon 备选）+ 单图标回放 | 40 格图标 top-1 ≥38/40；原胚类有候选 |
| M2 | `grid_scan.py`（几何 + 数量 OCR）+ `/bag/scan_frame` | 整帧 40 格名称 ≥38/40、数量 ≥38/40；耗时达标 |
| M3 | `bag_meta.py` + `/bag/meta` + client `bag.scan` 技能单测 | 技能模拟测试通过；summary 格式稳定 |
| M4 | `bag.count`/`bag.find` + detail OCR 校验 + 回灌 | 假环境 E2E 通过；回放/远程 dry-run 通过 |
| M5（可选） | 远程真实滚动 E2E；AvatarGridIcon 头像识别；PP-OCRv6 对比实验 | 远程 `bag.scan` 与既有结果一致；按需决定是否切换 OCR |

## 7. 风险与回滚

- **模型不可得/许可**：模型与 `item.csv` 来自 BetterGI release，不在 git 中，且不自动受 GPLv3 覆盖；仅内部测试使用，公开分发前确认条款或改用自训模型/自建 wiki 索引；导出/移除模型后系统必须可降级运行。
- **版本漂移**：`item.onnx` 与 `item.csv` 版本不匹配会全线误判 → 导入时绑定 md5、回放测试门禁；游戏大版本新增物品时更新 CSV/模型并回归。
- **域偏移**：背包背景色/皮肤/分辨率变化会影响图标与数字识别 → 保留 wiki 匹配回退与 detail OCR 权威校验；`score` 阈值（0.75/距离 10）做成 manifest 可调。
- **GPU 显存竞争**：8000 推理服务已占大量显存 → 图标识别默认 CPU；如需 GPU 必须显式开关并测过共存。
- **滚动重复/漏格**：翻页滚动量不稳导致重算/漏算 → 首屏对齐 + 行去重 + 帧差终止；实测校准后写死参数；`bag.count` 用 sort_order 提前停止降低依赖。
- **底部遮罩**：第 5 行数量不可读 → 技能先悬停物品区再截图；服务端不猜测，标 `count_ok:false`；汇总里注明未读到的数量而不是编造。
- **回滚**：`LUMINE_UI_TOOLS=0` 或 `LUMINE_UI_RECOGNIZER=wiki`（不启用 ONNX）即可回退到阶段一 + wiki 图标匹配。

## 8. 实现状态

### 8.1 M0 已实现（2026-12-29）

**新增/修改文件**

| 文件 | 说明 |
| --- | --- |
| `tools/import_bettergi_models.py` | 模型导入/校验脚本：`--src` 接受 BetterGI release 根目录（含 `Assets/Model`）、`Assets/Model` 目录或 release `.7z` 压缩包；复制 `item.onnx/item.csv/gridIcon.onnx/items.csv/avatar.onnx/avatar.csv` 并写 `manifest.json`（md5/sha256/size、BetterGI 版本、ONNX 输入输出、CSV 行数/维度/页签）；`--verify` 用 onnxruntime 建 session 校验 I/O 名并全量校验 CSV embedding；`--check` 校验已导入目录（缺文件/大小/哈希/manifest 行数） |
| `server/sash/ui_models.py` | 运行时模型注册表：`LUMINE_UI_MODELS_DIR`（默认 `server/sash/ui_assets/models/bettergi`）、`LUMINE_ONNX_PROVIDER=cpu|cuda|dml`（默认 cpu；不可用时回退 cpu 并记 warning）、按 manifest mtime 缓存 ONNX session、md5 校验、`models_summary()` 输出 `/health.models`；所有异常收敛为 `available/loaded=false + errors`，不向服务抛错 |
| `server/sash/ui_service.py` | `SERVICE_VERSION=3`；`/health` 新增 `models` 段；lifespan 预热 OCR 后顺带预热模型（`--prewarm-delay` 同样走 `_warm_all`） |
| `server/pyproject.toml` | 依赖新增 `onnxruntime==1.32.0`（server venv 已装同版本） |
| `server/tests/test_ui_models.py` | 12 个单测：缺目录/空目录降级、env 覆盖、provider 回退、导入复制 + manifest 哈希/CSV 统计、缺必需文件提示、缺可选文件仍成功、CSV 缺列失败、假 ONNX 在注册表降级 + `check --verify` 报错、篡改 md5 检出、真实模型集成（本机导入后不跳过）、`/health` 含 `models` |

**导入与校验命令**

```powershell
# 直接从 release 压缩包导入（本机实际执行）
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --src "F:\F盘共享文件夹\BetterGI.7z" --verify
# 已有解压目录时
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --src D:\BetterGI --verify
# 复核已导入目录
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --check --verify
```

本机（BetterGI release `0.67.2` / `BetterGI.7z`，exe 版本由脚本从 `BetterGI.exe` 读取）实测输出：

```
bettergi version: 0.67.2
copied: 6, unchanged: 0, missing required: 0, missing optional: 0
item.csv: 3650 prototypes, dim 256
items.csv: 918 prototypes, dim 64
avatar.csv: 192 prototypes, dim 256
verification: ok
```

**实际模型/CSV 形态（与上文设计稿的差异，M1 以此为准）**

- `item.onnx`：输入 `input_image` `[batch,3,125,125]` float32 → 输出 `embedding` `[batch,256]`；无自定义 metadata。
- `gridIcon.onnx`：输入 `input_image` `[batch,3,125,125]` → 输出按名称而非位置：`class_prototypes` `[batch,64]`、`prefix_logits` `[batch,3]`、`star_logits` `[batch,6]`、`is_food_logits`；metadata `prefix_list=["", "美味的", "奇怪的"]`。
- `avatar.onnx`：输入 `input_image` `[batch,3,115,115]` + `input_element_image` `[batch,3,64,64]` → 输出 `embedding` `[batch,256]`、`rarity_logits`、`element_logits`（7 类）；metadata `element_types`。
- `item.csv`（3650 行，256 维）：列为 `variant_id,item_class_id,item_name,material_type,food_base_name,quality_level,weapon_state,weapon_type,page,sort_order,embedding`；`page` 为中文页签名（`武器/圣遗物/养成道具/食物/材料/小道具/贵重物品`，另有空值）。**该版本没有 `aliases` 列** → M3 `bag_meta` 不能依赖 CSV 别名列，需要时用本地同义词表补充。
- `items.csv`（918 行，64 维）：带 BOM 表头 `标注名称,特征向量`（脚本兼容无表头情况）。
- `avatar.csv`（192 行，256 维）：列为 `variant_id,character_id,character_name,skin_id,skin_name,element_type,weapon_type,rarity,embedding`。

**`/health.models` 示例（8010 实际返回，已预热）**

```json
{
  "available": true, "loaded": true,
  "dir": "E:\\Lumine2-desktop\\server\\sash\\ui_assets\\models\\bettergi",
  "provider": "cpu", "provider_requested": "cpu", "recognizer_default": "item",
  "recognizers": {
    "item":   {"loaded": true, "model": "item.onnx",     "prototype_file": "item.csv",  "prototypes": 3650, "dim": 256},
    "grid":   {"loaded": true, "model": "gridIcon.onnx", "prototype_file": "items.csv", "prototypes": 918,  "dim": 64},
    "avatar": {"loaded": true, "model": "avatar.onnx",   "prototype_file": "avatar.csv","prototypes": 192,  "dim": 256}
  },
  "files": {"item.onnx": {"exists": true, "md5_ok": true, "size": 6582142, "role": "item_recognizer", "required": true}},
  "errors": [], "warnings": []
}
```

**无模型降级**：`LUMINE_UI_MODELS_DIR` 指向空目录时 `/health` 仍返回 `ok=true`、`warmed` 正常、`templates=38`，`models.available=false, loaded=false, errors=["models_manifest_missing: run tools/import_bettergi_models.py --src <bettergi release>"]`；模型文件损坏或 `md5` 不一致时 `available` 可能为真但 `loaded=false` 并在 `errors` 中注明 `load_failed: item.onnx` / `md5_mismatch: ...`，阶段一接口不受影响。单个可选模型缺失只记入 `missing_optional`，不阻塞导入。

**测试**：`server` venv 下 `python -m unittest tests.test_ui_models` → 12 tests OK；`tests.test_ui_assets tests.test_ui_state tests.test_ui_map tests.test_ui_perception tests.test_ui_models` → 48 tests OK。

**M0 验收对照**：导入校验通过（`--check --verify` OK，6 文件 md5/sha256 全对，ONNX I/O 名与 CSV 行数/维度通过）✔；无模型优雅降级（单测 + 空目录 `/health` 实测）✔；依赖已在 `pyproject.toml` 声明 ✔。下一步 M1：`item_recognizer.py`（ItemV2 余弦 + GridIcon 距离）+ 单图标回放。

### 8.2 M1–M4 已实现（2026-12-29）

**M1：`server/sash/item_recognizer.py`（单图标识别）**

- `ItemIconRecognizer(models_dir=None, mode="item"|"grid")`：复用 `ui_models` 的 ONNX session；`item` 模式（默认）按 BetterGI `ItemRecognizer` 实现：`cell_to_icon` 将整格（约 124×153）缩放到 125×153 取上 125×125 → RGB → `(p/127.5 - 1)` NCHW → `embedding` L2 归一化 → 与 `item.csv` 归一化原型矩阵点积取余弦，`score >= 0.75` 才给 `name`，否则 `name=None` 但保留 top-3 `candidates`；`quality_level` 仅 `relic:` 类有值，非圣遗物 -1。`grid` 模式按 `GridIconRecognizer`：`p/255` RGB → `class_prototypes` → 与 `items.csv` 欧氏距离最近邻，`distance < 10` 才算命中，另取 `star_logits` argmax、`prefix_list`（metadata）。
- `get_item_recognizer(mode=None)` 按（目录、mode、manifest mtime）缓存；`LUMINE_UI_RECOGNIZER=item|grid` 可切换（manifest `recognizer_default=item`）。模型未导入时抛 `RuntimeError("models_unavailable: ...")`，服务转 503。
- 实测（真实 `bag_frame.png` 40 格，PNG 解码，CPU）：**ItemV2 模式 top-1 40/40**，单图标约 3ms（40 格推理约 0.25s）；`threshold=1.01` 时 name 全为 None 且 candidates 非空（阈值生效）。原胚类 13 个图标 top-3 候选均含「原胚」同类名。**GridIcon 备选模式 top-1 仅 30/40**（最近邻本身即 30/40，部分距离 10–15 被距离阈值 10 拒识），仅作回退实验模式，默认仍用 ItemV2。`load_item_prototypes` 对坏行/空向量跳过、维度不一致报错；真实 CSV 859 条 `relic:` 原型 quality 1–5、非圣遗物 -1。
- `server/tests/test_item_recognizer.py`：6 个合成/真实测试（含 40/40 回放）。

**M2：`server/sash/grid_scan.py` + `/bag/*` 接口（整帧扫描 + 数量 OCR）**

- 网格几何：`CALIBRATED_GRID`（x0=117, sx=146.3, w=124; y0=120, sy=175.25, card h=153；8 列×5 行，按 `frame_w/1920` 缩放）；圣遗物页 y+52；`artifact_salvage/crafting/party_setup_characters` 用 ROI 均分兜底（geometry=`roi`）。`enumerate_cells` 跳过超出画面边界的格子，支持 `offset_y` 与 `grid_override`。
- 数量识别（`GridItemCountRecognizer` 移植）：`cell[h*128//153:h*150//153, w*5//125:w*120//125]` → 放大 3× → HSV `inRange((0,0,0),(180,140,210))` → 外轮廓 boundingRect 过滤（宽>1、高≥12、面积≥20、底边≥55%）→ 合并紧裁 → 反色 → 等比缩到高 48（最近邻）→ 画布上下 6px、左右 24px 白边 → RapidOCR 仅识别（`use_det=False, use_cls=False, use_rec=True`，`PerceptionEngine.ocr_rec_only`）→ 全角转半角后严格纯数字解析；单窄连通域（宽高比≤0.45）强制判 1（`NARROW_ONE`）；单连通域 OCR 为 "1" 且宽高比≥0.65 判 7（`WIDE_SEVEN`）；失败返回 count=-2 并在 cell 标 `count_ok:false / count=None / count_reason`，**不编造数字**。
- 空位：图标区灰度标准差 <8（及 item 模式原始相似度<0.5）判为空位跳过，不进入 cells；`summary.skipped_empty` 计数。
- 自动网格对齐 `align_offset_y`：粗扫 dy∈[-124,60] 步长 8 + 细扫步长 2（M5 实测后由 [-104,40] 扩宽，覆盖整行节距 175.25px），采样 3×3 格，用「图标识别置信度 + 数量条掩膜结构分（digits 掩膜占比/高度）」打分，取最高分平台中心（例如滚动帧平台 -42..-32 → -37）。仅当请求 `auto_align=true` 且未给 `offset_y` 时运行（耗时约 0.7s）。
- 接口（`ui_service.py`，`SERVICE_VERSION=4`，capabilities 增 `bag.scan_frame / bag.meta / bag.recognize_icon`；`/health` 增 `bag: {recognizer_mode, models_loaded}`）：
  - `POST /bag/scan_frame`：`{"image", "page"="材料"|"material"|..., "mode"="auto|item|grid", "offset_y"?, "auto_align"?, "include_debug"?, "grid"?}` → `{ok, frame_size, page, page_label, grid{columns, rows_visible, geometry, roi, offset_y, offset_auto, sy, ...}, cells[{row,col,bbox,name,score,recognizer,candidates,quality_level,is_relic,count,count_raw,count_ok,count_reason?,flags}], summary{cells,named_cells,count_ok_cells,low_confidence,unreadable_counts,skipped_empty}, ms{geometry,icons,counts,total}, recognizer}`；未知页/非法 mode/offset 400；无模型 503 `models_unavailable`。
  - `POST /bag/meta`：`{"names":[...]}`（≤64）→ `{ok, count, items[{name, found, matched_name, page, page_label, sort_order, aliases, is_ambiguous, quality_level, is_relic}]}`；无模型 503。
  - `POST /bag/recognize_icon`：`{"image", "mode"?}` → `{ok, prediction, recognizer}`（单图标调试）。
- 离线回放（server venv，PNG，CPU）：`bag_frame.png` → **names 40/40，count_ok 32/40（第 5 行 8 格因底部渐变遮罩全部 `count_ok:false, count_reason:"PARSE"`，可读 32 格与真值 32/32 一致）**，`summary={cells:40, named_cells:40, count_ok_cells:32, low_confidence:0, unreadable_counts:8}`，耗时约 1.15s（目标 <1.5s）。`scroll_down2.png`（内容上移后 40 格数量可见）`auto_align` → offset **-37**，**names 40/40，counts 40/40**（40 格真值全对），总耗时约 1.9s（对齐 0.7s）。第 5 行在真实滚动/悬停后由客户端合并补读（见 8.3）。
- 真实 HTTP 回放（8010 sidecar + 客户端 `RemoteUiClient`，JPEG92 编码）：`bag_frame` names 40/40、可读数量 32/32 一致，wall 1.09s（server 997ms）；`scroll_down2` + `auto_align=true` offset -36、names 40/40、counts 40/40，wall 2.07s（server 2044ms）。
- 模板资源补充：`tools/import_bettergi_assets.py` 增导入 9 张 `bag_<page>_unchecked.png`（role=`bag_tab_unchecked`，不参与 `ui_state` 状态判定），本地模板 38→47 张；切页技能用 `click_template("bag_<page>_unchecked")`。
- `server/tests/test_grid_scan.py`（16 个：数量修正/几何/合成数字条/真实两帧回放）、`test_bag_api.py`（7 个 TestClient 接口测试）。

**M3：`server/sash/bag_meta.py` + 客户端 `bag.scan`**

- `bag_meta.py`：读 `item.csv` 建 `BagMetaIndex`（同名多行合并别名/保留首个 page/sort_order；中文 page → 规范 key：`贵重道具→preciousitem` 等；`|` 分隔 aliases）；`get_meta_index` 按 mtime 缓存；`lookup` 顺序：正式名 → 别名 → 内置简称表（因 0.67.2 CSV 无 aliases 列，内置 `白铁→白铁块 / 水晶→水晶块 / 魔晶→魔晶块 / 星银→星银矿石 / 紫晶→紫晶块 / 萃凝→萃凝晶 / 虹滴→虹滴晶`，`原胚` 故意不解析）→ 唯一包含匹配；未收录返回 `found:false`。真实 CSV 核对：铁块(material,21)、白铁块(material,22)、北陆弓原胚(material,7)、奇异的「牙齿」(material,4)、清水玉(material,46)；`白铁` 命中白铁块；`原胚`/不存在返回 false。
- 客户端 `ui_remote.py`：`BAG_CAPABILITIES=("bag.scan_frame","bag.meta")`；`bag_scan_frame(frame, page, mode, offset_y, auto_align, include_debug)`、`bag_meta(names)`，响应结构校验。
- 客户端 `bag_skills.py`（`run_bag_skill(runtime, tool, args)`，由 `UiSkillRuntime._skill_bag_*` 委托；`ui_skills.py` 新增 `move_cursor(point, frame_size)` / `scroll(notches)` 基础动作，优先调用 `game.ui_move_cursor/ui_scroll` 钩子，否则用 `windows_input.set_cursor_pos/scroll`；`TOOL_CATALOG` 增 3 个 bag 工具）：
  - `bag.scan` 流程：校验 sidecar capabilities（缺失 → `unsupported_capability`）→ `_ensure_bag_page`（不在背包：主界面按 B，其它界面先 `ui.return_main` 再按 B；当前页不符：`find_template_plan(frame, "bag_<page>_unchecked")` 点击并重查 `bag_page`，失败重试 1 次，仍失败 `page_switch_failed`）→ `_hover_grid`（光标移到画面 (0.33w, 0.52h) 网格中部）→ `_scroll_to_top`（向上滚轮直到帧不变，保证多次调用间内容行号从页首计）→ 首屏 `auto_align=false` 扫描 → 若最后一行满列（可能还有内容）则向下滚 `scroll_notches`（默认 6）再截帧；帧无变化视为到底；否则 `auto_align=true` 扫描 → 行合并：用相邻两屏的「按列名称签名」做重叠匹配估计上移行数 k（matched/compared ≥0.75 且匹配≥2，取匹配最多者），内容行号 = base + k + 屏内行；重叠行只更新此前缺失的名称/数量（第 5 行遮罩数量在滚动后被补读）与 bbox，不重复计数；新增行追加；最多 `max_screens`（默认 4，可调上限 8）与连续 4 次无新增行即止。
  - 汇总完全在客户端预计算：`items[{name, count(可读合计，全不可读为 null), cells, unreadable}]` 按可读数量降序，`total_count` 只计可读格；summary 示例（真实 bag_frame 单屏）：**`材料页共 40 格（40 种）；可读数量合计 2115 个；数量最多：铁块 1047、白铁块 537、水晶块 101、蒲公英籽 76；8 格数量被遮挡未读出`**；滚动补读后（scroll_down2 数据）为「材料页 40 格、40 种、可读 2389 个」口径（真实 M5 待验）。`data.items` 最多 40 项并给出 `items_truncated`，`data` 不含逐格长列表以适配 `tool_result` 长度上限。
  - 意图路由（`ui_intent.py`）：`统计/扫描/清点/盘点…背包` → `bag.scan`（带页名则透传 page）；`背包里X有多少 / X有几个 / 查X的数量 / X数量` → `bag.count`；`X在背包哪里 / 找一下背包里的X / 背包里找X` → `bag.find`；`UI_TOOL_PROMPT_SECTION` 补 3 个 bag 工具说明与「背包数量/位置必须调用 bag.* 工具，不要猜」约束。
  - 测试：`client/tests/test_bag_skills.py` 28 tests（scan 从主界面开包、悬停、单屏/遮罩/双屏重叠合并与数量补读、主界面→大世界地图返回、切页成功/重试/失败、未知页、dry_run、远端失败、缺能力；count 元数据定页+多格求和+别名+跨屏去重+未收录+未找到+低置信详情 OCR 确认/否定+数量不可读；find 位置/点击详情/未找到/dry-run；`run.run_loop` E2E 两条：启动指令 bag.count 回灌与思考链 `<ui_call name="bag.find">` 回灌）；`test_ui_intent.py` 增背包路由；`test_ui_remote.py` 增 bag 接口 payload/校验。客户端全套 `D:/Python312/python.exe -m unittest discover -s tests` → M4 时 193 tests OK；M5 后为 **199 tests OK (skipped=3)**。

**M4：`bag.count` / `bag.find` + 详情校验 + 回灌**

- `bag.count(target, page?, mode?, max_screens?, scroll_notches?, verify_low_confidence?)`：`/bag/meta` 定页（未收录且未指定 page → `item_not_in_metadata` 并提示可用页名）→ 打开对应页并扫描 → 名称精确匹配（去空格/标点、casefold）的格子计数相加，同屏与跨屏重叠都只算一次 → 低置信候选（`name=null` 且候选含目标且 score≥0.60）点击格心 → 等待 → `/ui/observe want=["state","texts"]` 读详情文字 → 与目标规范化精确相等或相似度≥0.85 才算确认（**「铁块」不会被「白铁块」误确认**）→ ESC 关闭 → 确认后计入，否则忽略；结果 summary 如 `材料页：铁块 × 1047，第 2 行第 7 列`，多格时附 `（N 格）`/未读提示；目标找到但数量不可读 → `error="count_unreadable"` 不猜数字；未找到 → `error="item_not_found"` 带 `scanned_cells/search_scope/screens`。
- `bag.find(target, page?, click?, mode?)`：同一定页/扫描/低置信校验；返回 `cells[{row,col(1 基),name,count,count_ok,score,bbox}]` 与 summary `「北陆弓原胚」在材料页第 1 行第 3 列，数量 3`；`click=true` 且目标在当前屏时点击打开详情并把详情 OCR 文本写入 `data.detail_texts`（目标不在当前屏则 `clicked:false, click_reason:"not_on_current_screen"`）。
- 回灌：`run.py` 既有技能门控直接复用（技能轮动作丢弃 `ui_skill_call`、不请求 refresh_action、结果与中断提示合并单条 text part 带「以此为准」前缀）；`format_tool_result` 默认 3600 字符上限下 bag 结果可完整放入（items 汇总紧凑）。
- 验收对照：
  - M1 单图标 top-1 ≥38/40 → **40/40** ✔（GridIcon 备选 30/40，仅实验模式）；
  - M2 整帧名称 ≥38/40、数量 ≥38/40（可读格）→ **40/40 名称、可读 32/32 数量（8 格遮罩如实标 count_ok:false）**；滚动帧 40/40+40/40 ✔；耗时 PNG 1.15s / HTTP 1.09s（目标 <1.5s）✔；
  - M3 技能模拟测试通过、summary 格式稳定 ✔；元数据真实 CSV 核对 ✔；
  - M4 假环境 E2E 通过 ✔（含低置信详情 OCR 与回灌）；远程真实对局（M5）见 8.3。
- 已知限制：M5 实测后滚动参数与限制已更新，见 8.3 末尾「限制」与 CONFIGURATION F.2。


### 8.3 M5 已实现：远程真实背包实测与调参（2026-12-29）

**实测环境**：klvf-16（1920×1080，原神），客户端模块同步到 `D:/Lumine2/client/lumine2_client/env`；8010 sidecar v4 在本机（192.168.0.30:8010）；远程探针 `bag_probe.py` + `run_bag_probe_task.ps1`（无 trigger 计划任务，手动 Start，参数经 `ui_click_out\bag_args.json` 传入），脚本在 `.workbuddy/wiki_icons/bag/remote/`，实测日志/截图/报告在 `.workbuddy/wiki_icons/bag/m5/`。

**关键标定结论（全部为 klvf-16 实测）**

1. **滚轮事件语义**：原神把「一次 SendInput 滚轮事件」当作 1 格，与其 delta 大小无关——单次事件 delta=6×120 只移动约 18px，1 格事件也是约 18px；拆成 6 次单格事件（间隔 12ms）累计移动约 108px。→ 新增 `windows_input.wheel_notches(clicks, interval=0.012)`（按格逐次发送）；`UiSkillRuntime.scroll()` 在无 `game.ui_scroll` 钩子时改用它（有钩子的 `ProbeGame.ui_scroll` 同样改用它）。旧 `windows_input.scroll()` 保留给 6-action 旧路径不变。
2. **行节距与步长**：行节距 175.25px；10 格 ≈ 180px ≈ 1.03 行，20 格 ≈ 360px ≈ 2.05 行。默认 `scroll_notches` 6→**20**（每次约 2 行，相邻屏仍重叠 3 行供名称匹配），`max_screens` 默认 4→**16**、上限 8→**24**；`scroll_notches` 允许范围 1–12→**1–40**。
3. **到底与到顶**：滚过页底后画面完全不变（`_frame_unchanged` 命中，直接停止，不浪费一次扫描）；页顶向上滚只会产生约 0.3s 的弹性拉伸（10 格拉伸 +40px 后 0.3s 内弹回）。`_scroll_to_top` 改为每步 40 格（≈4 行）最多 10 次，直到画面不再变化。
4. **材料页实际有 26 行、206 件物品**（此前 12-24 人工记录的「40 格、2389 个」只是首屏 5 行）。12-24→12-29 账号库存有变化：铁块 1047→**1077**、白铁块 537→**430**、水晶块 101→**51**，其余 37 格数量未变；当前真实首屏 40 格口径为 40 格、总量 2262。
5. **`auto_align` 范围扩宽**：连续 2 行步进时对齐偏移每步漂移约 10px，实测 26 行扫描偏移从 -4 漂到 -99.5（原范围 [-104,+40] 在更长页面上会越界）。改为粗扫 **[-124,+60]** 步长 8（跨度 184px > 行节距 175.25px）。扩宽后第 10 行第 1 列「月落银」（右上角带「新」角标，余弦 top-1 仅 0.56–0.63）也能被正确命名，整页 206/206 名称。
6. **多屏重复读数多数投票**：每格在连续 2 行步进下会被 3 屏左右重复识别，合并时对同一 content row/col 的 `count` 投票（多数胜；平票保留先到值），修正单屏 OCR 抖动：实测修掉 赤念果 3→30、苍晶螺 5→15、海露花 7→17、圣金虫 7→1。连续两轮完整扫描逐格完全一致（206/206 名称、206/206 数量、总量 11068）。并行改进了 `_aggregate_items`：低置信未命名格若数量可读也计入 `total_readable`（新增 `unnamed_count`，summary 注明「其中未命名格数量 N 已计入合计」）。
7. **低置信格跨屏详情校验**：`_candidate_cells` 阈值 0.60→**0.50**；合并时记录每格最后出现屏 `cell["screen"]`，新增 `_goto_cell_screen`（当前屏命中直接用；否则回顶后向下滚 `screen` 次），`bag.count`/`bag.find` 对任意扫描屏上的低置信候选都能点击 → 全屏 OCR 读详情 → ESC 关闭；`bag.find(click=true)` 同样先导航到目标所在屏再点击。实测 `bag.count 月落银`：低置信格（score 0.5648）被详情 OCR 确认（详情文字含「月落银」「挪德卡莱区域特产」），ESC 正确关闭详情面板且仍留在背包，返回 90。
8. **超时上调**：`skill_timeout` 默认 90→**120s**（低置信校验路径实测 71.75s：扫描 43s + 回顶/下滚 ~14s + 详情 OCR ~8s）。普通精准匹配路径 39–44s。

**远程实测结果（2026-12-29，真实原神窗口）**

| 用例 | 结果 | 耗时 |
| --- | --- | --- |
| `bag.scan` 材料页（默认参数） | **ok**：206 格、206 种、206 种可读、总量 **11068**；`数量最多：铁块 1077、白铁块 430、兽肉 315、竹节 269`；12 屏 / 11 次滚动；连续两轮逐格一致 | 39.5–44.2s |
| `bag.count` 铁块 | **ok**：`材料页：铁块 × 1077，第 2 行第 7 列` | 38.7s |
| `bag.count` 月落银（低置信 + 详情校验） | **ok**：`材料页：月落银 × 90，第 10 行第 1 列`，`low_confidence_checks=1`，详情 OCR 确认成功 | 71.8s |
| `bag.find` 北陆弓原胚 `click=true` | **ok**：`「北陆弓原胚」在材料页第 1 行第 3 列，数量 3；已打开详情`，detail_texts 含「北陆弓原胚/素材/★★★★」 | 55.7s |
| `bag.count` 和璞鸢（武器页，切页） | 切页成功并找到 2 格；武器不显示堆叠数（`count_ok:false`）→ 如实返回 `error="count_unreadable"` | 6.1s |
| 8 个非材料页签逐页切换（武器/圣遗物/养成道具/食物/小道具/任务/贵重物品/摆设） | 全部通过 `bag_<page>_unchecked` 模板点中并校验页名成功；该账号这些页当前均 ≤5 行（39/40/40/40/39/5/36/9 格），故多屏滚动仅在材料页真实覆盖 | 2.3–3.4s/页 |

**M5 验收对照**：远程 `bag.scan` 全页 206 格 / 11068 个，首屏 40 格与人工复核一致（40 格名称、40 格数量，含 3 个库存变化格 1077/430/51 已用截图逐格核对）；连续两轮结果一致；`bag.count`/`bag.find`/低置信校验/切页/负路径全部实测通过 ✔。

**测试**：`server/sash/grid_scan.py` 对齐范围修改后 `test_grid_scan` + `test_bag_api` 22 tests OK，服务端 UI 全套 9 文件 82 tests OK；客户端 `test_bag_skills.py` 34 tests（新增：多数投票、未命名格数量计入合计、失配返回 `scroll_lost_track`、低置信跨屏验证、跨屏 find 点击；更新边界/默认值断言），客户端全套 **199 tests OK (skipped=3)**。

**限制（写入 CONFIGURATION F.2）**：206 格材料页一次 `bag.scan` 约 40s、低置信校验可达 ~72s（默认 120s 超时内）；只被单屏看到的格子（如最后一屏新增行）没有投票冗余，数量误读仍可能；`max_screens` 默认 16（约 40 行约 320 件），更多物品的页需显式调大；滚轮「1 事件 = 1 格 ≈ 18px」是当前游戏版本/1080p 下的实测行为，改分辨率或改滚轮设置后需重新标定 `scroll_notches`；武器/圣遗物页无堆叠数字，`bag.count` 会返回 `count_unreadable`；低置信阈值 0.50 仅用于「候选进入详情校验」，图标命名仍要求余弦 ≥ 0.75。
