# Lumine2 界面工具（UI Tools）设计：确定性管线包装成思考链工具

> 目标：让 Lumine2 模型在思考链里“调用工具”完成原神菜单/背包等界面操作，角色移动、视角、攻击等实时操控继续使用现有的 6 帧 action 协议。
> 参考：本仓库现有 `<ui_click>` / `<ui_look>` 工具链、`server/sash/ui_service.py`，以及 BetterGI（`F:\github\better-genshin-impact`）的 `ISoloTask` / `GridScreen` / `StateMachineBase` 设计。

## 1. 结论（推荐方案）

**菜单操作用“确定性技能 + 客户端运行时”，模型只做三件高层的事：选工具/填参数、读结构化结果做决策、用自然语言汇总。**

- 不要用 6-action 协议逐帧控制菜单鼠标：菜单操作低频、离散、可验证，逐帧控制既慢又不可靠；实测当前 checkpoint 直接看图像识别 40 格只有 2/40 正确，强制思考后也大量幻觉，聊天通道（`plain_chat`）还会被动作格式守卫拒绝。
- 界面工具以“一个工具 = 一个有前置/后置条件的状态机技能”为单位，内部自己截图→识别→点击/按键/滚动→验证→循环，**一次工具调用完成整个多步流程**，只在最后把结构化 JSON 作为结果交给模型。
- 工具结果通过“下一轮用户消息里的单条 text part”回灌（`<tool_result>`），不改聊天模板、不加新 role、不改模型权重；模型在下一轮思考里看到 `[新截图 + 工具结果]`，再决定下一步工具、汇总回答，或者输出 6-action 回到大世界操控。
- 角色控制严格保留 6-action：工具只在界面/菜单阶段介入，执行工具时把模型本轮动作块中的指针/按键输入置空（复用 `suppress_pointer_action` 思路），工具结束后重新截图，回到正常 `GameEnv.step` 循环。

## 2. 为什么这样分工（来自本次实测的约束）

| 事实 | 对设计的影响 |
| --- | --- |
| 模型直接看图识别背包：整图 2/40 正确，单格 2/12，原胚 0/6 | 图像感知必须是确定性的（wiki 图标索引 + 网格 + 匹配 + OCR），不能交给 LLM |
| 默认 Adaptive Thinking 下模型几乎不主动输出思考；强制思考才出 thought | 不能把流程推进完全寄托在“模型愿意在思考里发工具调用”上，需要客户端路由兜底 |
| 现有 `<ui_click>`/`<ui_look>` 标签常被模型忽略，靠 `parse_ui_directives` 的引号/短语兜底才生效 | 工具调用解析要做多形态兼容（显式标签 + 自然语言短语），不要依赖严格 JSON/XML 格式遵循 |
| 推理服务 `_parse_user_content` 只保留**最后一条** text part 和**一张**图；server 自己维护 reasoning history | 工具结果必须合并进**单条** text part，和下一帧图一起作为一次普通 user 观测发回 |
| 模型输出非空 thought 时客户端会走 `action_refresh_required` → 下一轮 `refresh_action`（action-only，不能思考） | 发出工具调用的那一轮**不能**再走 refresh_action，否则模型拿到结果也被禁止思考；要让它作为新的“可思考观测轮”进入下一轮 |
| 当前 checkpoint 弱于格式遵循，但文本理解/汇总正常（待实验确认） | 让模型做“读 JSON 结果、筛选/汇总/在候选列表中选名字”，而不是读像素或算坐标 |

## 3. 总体架构

```
                    ┌─────────────── 游戏机（客户端，lumine2_client）───────────────┐
用户指令 ──► 模型 ──►│ run.py 主循环                                               │
(8000, 思考+6动作)   │  1. 收到回复：解析 6-action（世界操控，照旧） + <ui_call> 工具调用 │
  ▲                  │  2. 若有工具调用：本轮动作置空/屏蔽指针 → 交给 UI Tool Runtime   │
  │                  │  3. Skill Runtime（确定性状态机，多步循环，不打断 LLM）：      │
  │                  │       截图(capture) ─► 感知RPC ─► 决策下一步 ─► 输入原语      │
  │                  │       输入原语：绝对点击 game.ui_click / 按键 / 滚轮 / 等待 / 校验 │
  │                  │  4. 技能结束：重新截图；把结果 JSON 压成单条 text part          │
  │                  │     与截图一起作为下一轮 user 消息；抑制 refresh_action      │
  └──────────────────│  5. 下一轮：模型看到 [新截图 + <tool_result>]，再思考/回答/发动作 │
                     └───────────────────────┬──────────────────────────────────────┘
                                             │ HTTP（8010，LAN）
                     ┌───────────────────────▼──────────────────────────────────────┐
                     │ 本机服务端 sidecar：sash.ui_service (8010)                    │
                     │  /ui/locate     现有：OCR 文字/图标定位（点击解析）            │
                     │  /ui/observe    新增：UI 场景判定 + 紧凑 OCR/图标候选           │
                     │  /bag/scan_frame 新增：单帧背包网格扫描（图标匹配 + 数量 OCR）     │
                     │  /bag/count_frame 新增：单帧内按物品名查数量（可选）              │
                     │  资源：wiki_icons 索引（10105 图标）、图标元数据、RapidOCR        │
                     └────────────────────────────────────────────────────────────┘
```

关键点：**多步技能的“循环”放在客户端**（截图和输入都在游戏机，sidecar 只做无状态感知/匹配），每步一次 8010 RPC；LLM 一轮只看到一次工具调用和一次最终结果，不会在 10 次滚屏/点击之间被反复唤醒。

## 4. 工具调用协议（模型侧）

### 4.1 模型思考里的调用形式

沿用现有 `<|thought_start|>...<|thought_end|>` 通道，新增通用工具指令（与 `<ui_click>`/`<ui_look>` 并存）：

```
<|thought_start|>我需要先看材料页里有哪些物品，调用扫描工具。<ui_call name="bag.scan">{"page":"材料"}</ui_call><|thought_end|><|action_start|>0 0 0<|action_sep|><|action_sep|><|action_sep|><|action_sep|><|action_sep|><|action_sep|><|action_end|>
```

- 参数为单行 JSON，缺省 `{}`；工具名与参数在客户端按目录校验，不合法时回 `ok:false, error:"bad_args"` 而不是崩。
- 兼容兜底（必须做）：
  1. `<ui_tool name="...">`、`<tool>...` 等别名都接受；
  2. 自然语言/引号兜底：如“扫描材料页”“打开背包查看物品”“点开「委托」”等，由客户端意图匹配器映射到工具（类似 `parse_ui_directives` 的 `_QUOTE_RE`/`_PHRASE_RE`）；
  3. 启动/目标级路由兜底：用户指令明确是菜单任务（关键词或外部 planner）时，客户端直接执行对应技能，不要求模型先说出来。

### 4.2 工具结果回灌格式

下一轮发给模型的 user 消息：

```json
{
  "content": [
    {"type": "image_url", "image_url": "data:image/jpeg;base64,...(工具执行后的新截图)"},
    {"type": "text", "text": "<tool_result name=\"bag.scan\" ok=\"true\">{\"page\":\"材料\",\"cells\":40,\"items\":[{\"r\":0,\"c\":0,\"name\":\"奇异的「牙齿」\",\"qty\":4}, ...],\"total\":2389}</tool_result>"}
  ]
}
```

- **单条 text part**：server 的 `_parse_user_content` 只取最后一条 text part；`infer_action` 现有的“上一步动作被打断”提示文本也要与工具结果合并进同一条 text。
- 预算：结果文本控制在 ~1200 字符（约 400–600 tokens）内；40 格名+数量+坐标的紧凑 JSON 约 800 字符。超限时返回 `summary + topN + truncated:true + detail_hint`，完整结果只进 step log。
- 结果字段统一：`ok`、`tool`、`summary`（**由工具确定性计算好的结论**，如筛选/排序/求和后的短文本）、`data`（紧凑明细）、`error`（`no_match` / `ui_state_unknown` / `timeout` / `low_confidence`）、`next_hints`（建议下一步工具/可选项）。
- `summary` 不是可选装饰：本次实验里模型读了 40 项 JSON 只写出了 8 个“>50”物品中的 4 个（数值都对但漏项）。筛选/求和/排序应由工具输出，模型只负责把 `summary` 自然地复述给用户或据此决策；明细 `data` 供调试与模型按需查单项。
- `ok:false` 也要回灌，让模型知道失败原因并可以改调 `ui.return_main` 等恢复工具，而不是瞎猜。
- 若此前模型在没有工具结果时已经产生过关于界面的猜测，回灌时应加权威提示（例如“此前关于界面的猜测可能不准确，以下为工具实测结果，以此为准；如与上文冲突请忽略上文”），必要时由客户端丢弃本轮 thought / 重置推理上下文，避免模型锚定自己的幻觉（实验中已观察到这种锚定）。

### 4.3 与现有 run.py 的接线点

1. `run.py` 解析 `record["thought"]` 时同时跑 `parse_ui_directives()` 与新的 `parse_ui_tool_calls()`；若命中工具调用：
   - 本轮 `action` 全部置空/屏蔽（至少调用 `suppress_pointer_action(action)`；建议工具期间直接 no-op，并先 `game._release_keys(game.active_keys)`）；
   - 不排队执行模型动作，改在 action executor（单线程输入 worker）里执行 skill，避免与 `game.step` 并发操作输入；
   - 工具执行完重新 `game.observe()` 取新帧，丢弃旧 `pending_window`，构造带 `<tool_result>` 的新观测；
   - **不要置 `refresh_pending` / 忽略该轮的 `action_refresh_required`**，让下一轮以正常推理轮进入（允许模型继续思考、连续调工具或汇总），否则会被 `refresh_action=True` 强制成 action-only。
2. 无工具调用的轮次完全走原逻辑（6-action、`refresh_action`、handoff 都不变）。
3. 单步工具（`ui.click_text` / `ui.click_icon`）保留现有快路径（在 `_execute_batch` 里先 `game.ui_click`），只额外把点击结果作为 `tool_result` 文本回灌。
4. 观测新鲜度：技能执行期间旧窗口过期即可（不要像 `<ui_click>` 那样把过期时间拉长到工具耗时，因为工具最后会给新截图）；工具结束后的首个模型请求以新截图为准。
5. 开关与日志：`LUMINE_UI_TOOLS=1`（默认关），每个工具调用写进 step record：`tool_call`、`skill_steps[]`（每步 scene/ops/verify/耗时）、`result`、`frame_id`；失败不影响后续 6-action 恢复。

## 5. 工具目录（建议先做背包/主界面闭环）

| 工具 | 参数 | 返回 | 类型 | 对应 BetterGI |
| --- | --- | --- | --- | --- |
| `ui.observe` | `{}` | `{scene, texts, icons, hints}`：当前 UI 场景 + 紧凑可读标签 | 只读 | `Bv.WhichGameUi` / `Bv.IsInMainUi`（`GameTask/Common/BgiVision/BvStatus.cs`） |
| `ui.click_text` | `{"text":"委托"}` | `{clicked, matched_text, point, score}` | 动作 | 现有 `<ui_click>` 路径 + `parse_ui_directives` |
| `ui.click_icon` | `{"target":"右上角的关闭按钮"}` | `{clicked, source, point}` | 动作 | 现有 `<ui_look>` / `ui_icons.resolve_icon_click` + sidecar 模板库 |
| `ui.open_bag` | `{"page":"材料"}` | `{ok, scene, page}` | 动作 | `AutoArtifactSalvageTask.OpenInventory`（B 键 + 重试等界面 + 点未选中页签 + 确认选中） |
| `ui.switch_tab` | `{"page":"武器"}` | `{ok, page}` | 动作 | `AutoArtifactSalvageTask.SwitchInventoryTab` |
| `ui.return_main` | `{}` | `{ok, scene:"main_world"}` | 动作 | `ReturnMainUiTask`（循环 ESC + 退出门，最多 8 次） |
| `bag.scan` | `{"page"?:"材料", "max_pages"?:"当前页"}` | `{page, grid, items:[{r,c,name,qty,conf}], total, truncated}` | 只读+内部滚动 | `GetGridIconsTask` + `CountInventoryItem` + `GridScreen`/`GridParams` + `GridItemCountRecognizer` |
| `bag.count` | `{"items":["铁块","白铁块"]}` | `{counts:{铁块:1047,...}, missing:[...]}` | 只读+内部翻页 | `CountInventoryItem` + `ItemMetadataCache.TryGetPage/TryGetSortOrder`（按页分组、按排序提前停） |
| `bag.find` / `bag.click_item` | `{"name":"铁块"}` | `{found, point, selected}` | 只读 / 动作 | `CountInventoryItem.ScanPageForTargets` 的查找逻辑 + `ImageRegion.Click` |
| `ui.scroll` | `{"direction":"down","amount":1}` | `{ok, frame}` | 动作 | `GridScroller.TryVerticalScollDown`（一般由技能内部调用，也可暴露） |
| `dialog.choose` / `dialog.skip`（二期） | `{"text":"..."}` | `{ok}` | 动作 | `AutoSkip` / `BvChatUi` |

约定：
- 每个工具声明 `read_only`、`allowed_scenes`、`timeout_s`；写操作（使用/丢弃/购买/合成/领取）必须由用户指令明确授权或 `confirm:true` 才执行。
- 物品 `name` 存在同图标多别名时（如各类“新鲜/刚摘下/被史莱姆吹拂”变体），`Bag.scan` 先返回候选组 + `ambiguous:true`，需要时点击该格 OCR 右上/底部详情标题确认（对应 BetterGI `CountInventoryItem.ResolveAliasedItemNameAsync`：点击后对详情标题区域 OCR，连续两次一致且落在别名组内才采信）。
- 元数据：把 `bag_page` / `bag_sort` / `aliases` 补进 `wiki_icons/index.json` 或 sidecar 独立表。BetterGI 的 `Assets/Model/ItemV2/item.csv` 可作字段格式参考，但它是 GPLv3 项目资产，直接复制数据需注意许可证，优先从观测枢条目标签/页面数据推导。

## 6. 确定性技能（工具实现）设计

借鉴 BetterGI 的 `ISoloTask<TParam,TData>`（`GameTask/SoloTask/ISoloTask.cs`）和 `StateMachineBase`（`GameTask/Common/StateMachine/README.md`）：

- 一个技能 = 类型化参数 + 类型化结果 + 一个运行函数：`run(params, ctx) -> ToolResult`，只跑一次（每次工具调用新实例），输入/截图/取消都走 `ctx`（绑定游戏焦点、stop event、focus_state 检查）。
- 内部是一个小状态机：
  - **Detector（看）**：`ui.observe` 返回场景；需要更强判定时用 sidecar 模板/OCR（主界面 Paimon 图标、背包标题、页签选中态等）。
  - **Handler（做）**：绝对点击（`game.ui_click`，先 `verify_region_unchanged` 防过期目标）、按键（esc/b/enter/tab）、滚轮（悬停物品区后滚，避免底部遮罩遮挡第 5 行数量——本次已实测该坑）、等待。
  - **Verify（确认）**：动作后重截图，比较场景/区域变化（复用 `frame_change` / `verify_region_unchanged`）；不满足则重试（如 BetterGI `NewRetry.WaitForAction` / `WaitForElementAppear` 最多 5 次）。
  - **Unknown 处理**：场景不认识时直接返回 `ok:false, error:"ui_state_unknown", scene`，不要盲点；可选先调 `ui.return_main` 复位。
- 典型链路：
  - `bag.scan`：`observe` 判场景 → 非背包则 `open_bag(page)`（B 键→等背包出现/弹窗确认→点页签→确认选中） → 固定/轮廓网格切 40 格（按页预设列数与 ROI，参考 BetterGI `GridParams.Templates`；建议轮廓聚类 + 网格补齐以适应滚动偏移，本次截图滚动一格拉动约 18px） → 每格 crop → sidecar `/bag/scan_frame` 返回名称 + 数量（数量条放大 + 低饱和/低亮前景 + 无检测器 OCR，同 `GridItemCountRecognizer`） → 若需翻页：hover 物品区、滚轮、重截、去重 → 汇总网格坐标 `(r,c)` 便于后续 `click_item` 直接落点。
  - `bag.count([names])`：按元数据把物品分组到页 → 每页扫描到目标全部找到或按 `sort_order` 超过阈值即提前停 → 返回数量；对应 BetterGI `CountInventoryItem`。
  - `ui.return_main`：已在大世界直接返回；否则 ESC 最多 8 次，遇到“退出门”确认按钮则点击并等待。
- 输入原语在游戏机本地：沿用 `client/lumine2_client/env/windows_input.py` / `game_env.ui_click`；sidecar 不直接操控输入。

## 7. sidecar（8010）新增接口

`server/sash/ui_service.py` 目前只有 `GET /health`、`POST /ui/locate`（`sash/ui_perception.py` 的 `PerceptionEngine`）。建议新增：

1. `POST /ui/observe`：`{image, want:["scene","texts","icons"]}` → `{scene, ocr_items, icons, ms}`。
   - 场景判定：主世界/背包（分页）/对话/弹窗/未知；可先用模板（`sash/ui_templates/manifest.json` 扩展背包页签、标题、确认按钮等）+ OCR 关键词；后续再加颜色/布局特征。
2. `POST /bag/scan_frame`：`{image, page?}` → `{page, cells:40, items:[{r,c,name,qty,score,ambiguous}], unknown_cells, ms}`。
   - 包装本次已验证的确定性管线：网格定位 → 图标与 wiki 索引匹配（颜色/形状/IoU/NCC 组合，40/40 人工复核） → 数量 OCR。
   - 返回 top-k 仅用于调试日志；给模型的结果只要确认后的名称+数量。
3. 可选 `POST /bag/match_icons`（抽离纯图标匹配，便于 `click_item` 按名称在页内找格子）、`POST /ui/locate` 保持不变给 `<ui_click>`/`<ui_look>` 用。

性能：整图 OCR 约 0.9s（冷）、网格 40 格可在一次调用内完成（裁剪 + 匹配 + OCR 批处理）；每步技能 RPC 控制在 0.3–1.5s 可接受；模型一轮推理 ~1–3s，工具只在关键节点触发。

## 8. 模型提示词与退化策略

- 新增 `UI_TOOL_PROMPT_SECTION`（由工具目录自动生成，和 `UI_CLICK_PROMPT_SECTION` 一起拼进 system prompt），写明：可用工具、何时用、`<ui_call>` 格式、调用后本轮可输出空动作、结果会以 `<tool_result>` 出现在下一轮画面消息、不要用动作块模拟菜单点击、完成后用 `ui.return_main` 回主世界再继续 6-action 操控。
- **不要假设模型一定遵守**：
  - 本次实验（`FORCE_THINKING_STEPS=1`，真实客户端消息格式，见 `.workbuddy/wiki_icons/bag/ui_tool_experiment.json`）：明确要求“在思考中输出 `<ui_call name="bag.scan">...</ui_call>`”时，模型只写了“我准备使用扫描工具”而**没有输出标签**（0/1）；这说明工具触发必须靠客户端能力，不能靠模型自觉格式化。
  - 保留客户端意图路由：菜单类用户指令（查看/统计背包、打开某界面、点击某文字/图标）即使模型没发 `<ui_call>`，也由 coordinator 直接运行 `ui.observe` / 对应技能；也可先用规则识别“扫描/查看材料页/点击「委托」”等短语，把模型思考里的自然语言意图映射成工具调用。
  - 模型对工具的可靠用途定位为：① 读 `summary`/`<tool_result>` 复述结论（实验：给它结果 JSON 后数值引用正确，但会漏项，所以结论应由工具算好）；② 在工具返回的有限候选名字里做选择（例如同名/别名/近似物品）；③ 决定“继续用工具 / 回主世界 / 输出 6-action”。坐标、图标识别、翻页、滚动、计数筛选永远不由模型决定。
  - 如果模型在收到工具结果前已经在思考里编造过界面内容，回灌消息必须声明“以上工具结果为准”；否则它会延续自己上一轮的幻觉（实验中 two_turn_step2 已观察到）。
  - 若后续微调 checkpoint，可把 `<ui_call>` 作为正式 tool-call token 训练，协议无需变（当前先兼容文本形式）。

## 9. 里程碑

- **P0（已完成）**：`wiki_icons/` 索引（14,329 条、10,105 图标）与查询；背包截图 40 格确定性识别 40/40；8010 sidecar OCR/模板/`/ui/locate`；客户端 `<ui_click>`/`<ui_look>` 精确点击。
- **P1（MVP 闭环）**：sidecar `/ui/observe` + `/bag/scan_frame`；客户端 `env/ui_tools.py`（目录、`<ui_call>` 解析、结果压缩/回灌、预算）与 `env/ui_skills.py`（`bag.scan`、`ui.return_main`）；`run.py` 钩子与 `LUMINE_UI_TOOLS` 开关；离线用 `bag_frame.png` 回放 + 单测；再上 klvf-16 E2E。
- **P2（完整背包工具）**：`ui.open_bag` / `ui.switch_tab` / `bag.count` / `bag.click_item`；页签模板与各页网格预设；滚动翻页与别名详情 OCR；`wiki_icons` 元数据补 `bag_page/bag_sort/aliases`。
- **P3（扩展与评测）**：对话/合成/领取等菜单技能；建立工具选择与结果利用评测集（固定截图 + 指令，量工具选择正确率、汇总正确率）；按需评估 BetterGI 式的 ONNX 图标 embedding 匹配作为颜色/形状匹配的补充。

## 10. 风险与对策

| 风险 | 对策 |
| --- | --- |
| 模型不输出 `<ui_call>` 或格式错误 | 多形态解析 + 客户端意图路由兜底；即使模型不提工具也能执行菜单技能 |
| 工具结果太长挤占上下文 | 单条 text part + 字符/token 预算 + topN/truncated + 完整结果仅落日志 |
| 工具执行期间旧动作/按键残留 | 执行前释放按键、置空模型本轮动作；工具只走绝对点击/显式按键原语，不与 `game.step` 并发 |
| 界面状态变化/延迟导致点错 | 每步先判场景与 `verify_region_unchanged`，动作后 `frame_change` 验证；未知场景返回错误不盲点 |
| 误操作消耗/丢弃/购买物品 | 写操作白名单 + 需显式指令/confirm；默认只读扫描 |
| server 历史/KV 契约 | 工具结果作为普通 user 文本进入已有 reasoning history；不新增 role、不改模板；工具轮不走 refresh_action |

## 11. 本次协议实验记录（2026-12-24）

环境：临时 `FORCE_THINKING_STEPS=1` 的 8000 推理服务（其余消息格式/系统提示与客户端一致），素材 `bag_frame.png`（材料页 40 格），工具结果是离线确定性管线的 40 格名称+数量；脚本与原始回复在 `.workbuddy/wiki_icons/bag/ui_tool_experiment.py` / `ui_tool_experiment.json`。

| 实验 | 输入 | 模型回复要点 | 结论 |
| --- | --- | --- | --- |
| `read_tool_result` | 单轮：`<tool_result name="bag.scan">` 40 格 JSON + “列出数量>50 的物品（从高到低）” | 正确说出铁块 1047、白铁块 537、水晶块 101、魔晶块 62，但漏掉 84/82/76/64 的 4 项；数值无幻觉 | 工具结果文本可被模型读取，但不要指望它遍历长列表；筛选/排序应由工具 `summary` 给出 |
| `tool_call_compliance` | 单轮：目录提示 + “在思考中输出 `<ui_call name="bag.scan">`” | 思考写“我准备使用扫描工具”，**未输出任何标签** | 当前 checkpoint 工具调用格式遵循为 0；触发必须由客户端路由/兜底解析完成 |
| `two_turn_step1` | 单轮：要求先调用 `bag.scan` 再回答矿类数量 | 未调用工具，直接从画面编造“已扫描”结果（数量/名称错乱） | 不能让模型在无工具结果时先自由发挥 |
| `two_turn_step2` | 不重置，追加 true `<tool_result>` 后要求回答 | 只复述“我已根据扫描结果列出……”，延续上一轮幻觉，不纠正 | 工具结果必须显式声明为权威/覆盖上文，必要时清空推理上下文 |

对设计的直接修正：
1. **触发层**：客户端 coordinator 在每轮响应后同时做 `<ui_call>` 显式解析 + 引号/短语意图匹配 + 任务级路由器；模型不配合也能跑通菜单技能。
2. **结果层**：工具返回 `summary`（确定性结论）+ `data`（明细）；模型主职是复述 `summary` / 在候选里选名字。
3. **回灌层**：`<tool_result>` 文本前加“以此为准、忽略此前关于界面的推测”；若本轮 thought 含未经工具验证的界面结论且被工具结果否定，客户端可丢弃该 thought 或重置推理上下文后再继续。
4. **执行层**：工具调用轮不走 `refresh_action`，动作块置空，工具完成后带新截图+结果作为普通推理轮继续。
