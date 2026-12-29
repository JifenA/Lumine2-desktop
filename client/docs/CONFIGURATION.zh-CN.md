<h1 align="center">客户端配置附录</h1>
<p align="center">连接、游戏配置、命令行与提示词</p>
<p align="center"><a href="CONFIGURATION.md">English</a> · <strong>简体中文</strong></p>
<p align="center"><a href="../README.zh-CN.md">客户端首页</a> · <a href="INSTALL.zh-CN.md">安装指南</a></p>

[A. 连接](#connection) · [B. 游戏配置](#games) · [C. 命令行](#command-line) · [D. 运行模式](#modes) · [E. 提示词](#prompts)

<a id="connection"></a>

## A. 连接服务

默认连接同一台电脑的 `http://localhost:8000`：游戏与 Client 在 Windows 中运行，Server 在本机 WSL2 中运行。Windows 可通过 `localhost` 访问 WSL2 内的网络服务，见 [Microsoft WSL 网络说明](https://learn.microsoft.com/en-us/windows/wsl/networking#accessing-linux-networking-apps-from-windows-localhost)。

<details>
<summary>分机部署与连接排查</summary>

- **使用另一台 GPU 主机**：将 `MODEL_BASE_URL` 改为 `http://<服务端地址>:8000`，并确认客户端能访问该主机的监听端口。
- **本机连不上**：先在 WSL2 中运行 `curl -s http://localhost:8000/health`，确认服务已就绪，再在 Windows 中检查同一地址。WSL 网络设置异常时，按上方官方说明检查 localhost 转发或使用 WSL 实例地址。
- **已有配置**：`MODEL_API_URL` 优先于 `MODEL_BASE_URL`。切换部署方式时，应同步更新或清除旧的完整 API 地址。

</details>

评测端通过环境变量连接服务。`client/` 目录和当前工作目录的 `.env` 会自动加载，已有环境变量优先：

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="26%" align="left">环境变量</th>
    <th width="50%" align="left">说明</th>
    <th width="24%" align="left">默认值</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>BASE_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">服务地址</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>http:/<wbr>/<wbr>localhost:8000</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>API_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">完整的 <code>/<wbr>v1/<wbr>chat/<wbr>completions</code> 地址（设置后优先于 <code>MODEL_<wbr>BASE_<wbr>URL</code>）</td>
      <td valign="top" style="overflow-wrap: anywhere;">无</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>NAME</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">模型名</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>Lumine2</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>API_<wbr>KEY</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">API Key</td>
      <td valign="top" style="overflow-wrap: anywhere;">无</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>MAX_<wbr>TOKENS</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">单次生成的最大 token 数</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>512</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>STEP_<wbr>MS</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">覆盖服务端 <code>/<wbr>health</code> 返回的 <code>step_<wbr>ms</code>，用于设置画面采样间隔与单步动作时长（100-1000 毫秒）</td>
      <td valign="top" style="overflow-wrap: anywhere;">服务端配置值（200）</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>UI_<wbr>CLICK</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">启用界面文字精准点击：客户端对画面做 OCR（需要在客户端环境安装 RapidOCR），把模型思考里点名的文字（<code>&lt;<wbr>ui_click&gt;文字&lt;/<wbr>ui_click&gt;</code> 或引号中的文字）用绝对坐标定位并点击；设为 <code>0/<wbr>false/<wbr>off/<wbr>no</code> 可关闭</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>1</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>UI_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">服务器端 UI 感知服务地址（如 <code>http://192.168.0.30:8010</code>，由服务端 <code>python -m sash.ui_service</code> 启动）。配置后客户端把截图和思考中的 <code>&lt;<wbr>ui_click&gt;</code>/<code>&lt;<wbr>ui_look&gt;</code> 指令发给服务器完成 OCR 与图标定位，游戏机不再加载 OCR；留空则用客户端本地 OCR</td>
      <td valign="top" style="overflow-wrap: anywhere;">空（本地 OCR）</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>UI_<wbr>LOOK_<wbr>MODEL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">实验项：当 <code>&lt;<wbr>ui_look&gt;</code> 图标目标无法用模板或序号直接定位时，把标注编号的候选图标图回传给模型选择（当前模型无法稳定遵循，默认关闭；设为 <code>1/<wbr>true/<wbr>on/<wbr>yes</code> 开启）</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>0</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>TIMEOUT</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">请求超时（秒）</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>60</code></td>
    </tr>
  </tbody>
</table>

采样参数（temperature、top-p）由服务端配置，客户端不发送。服务需要提供 `/health`、`/reset` 和 `/v1/chat/completions`，并在 `/health` 中返回上下文与思考配置。

<a id="games"></a>

## B. 游戏配置

启动时必须读取到配置文件：默认是 `client/` 目录的 `config.json`，也可以用 `--config` 指定其他路径。所有默认值都只写在配置文件里，代码中没有内置默认值。

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="30%" align="left">配置项</th>
    <th width="22%" align="left">位置</th>
    <th width="48%" align="left">说明</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>default_<wbr>instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅顶层（必填）</td>
      <td valign="top" style="overflow-wrap: anywhere;">默认任务指令，替换提示词中的 <code>&lt;instruction&gt;</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅 <code>games.&lt;游戏&gt;</code>（可选）</td>
      <td valign="top" style="overflow-wrap: anywhere;">该游戏的任务指令，覆盖 <code>default_<wbr>instruction</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>default_<wbr>handoff_<wbr>release_<wbr>keys</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅顶层（必填）</td>
      <td valign="top" style="overflow-wrap: anywhere;">默认的批次交接时先松开的按键</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>handoff_<wbr>release_<wbr>keys</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅 <code>games.&lt;游戏&gt;</code>（可选）</td>
      <td valign="top" style="overflow-wrap: anywhere;">该游戏的交接按键，整个替换 <code>default_<wbr>handoff_<wbr>release_<wbr>keys</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>process_<wbr>name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">仅 <code>games.&lt;游戏&gt;</code>（可选）</td>
      <td valign="top" style="overflow-wrap: anywhere;">游戏进程名，用于自动聚焦窗口；不写则需手动切回游戏</td>
    </tr>
  </tbody>
</table>

优先级：命令行参数（`--instruction`、`--process-name`）> `games.<游戏>` > 顶层。`games` 可以省略；它的键必须与 `prompts/games/` 下的文件名完全一致（不含 `.txt`，`_cn` / `_en` 后缀也要一致，中英文版为独立条目）。名字对不上时只打印警告，该游戏使用顶层默认值。

`process_name` 是任务管理器“详细信息”里的 exe 名，同一游戏的不同版本可能不同，例如原神国服为 `YuanShen.exe`、国际服为 `GenshinImpact.exe`。填写后游戏必须已经打开，否则启动时报错找不到窗口。示例：

```json
{
  "default_instruction": "推进游戏主线剧情",
  "default_handoff_release_keys": ["W", "A", "S", "D"],
  "games": {
    "genshin_impact_cn": {"instruction": "推进游戏主线剧情，逐步探索和解锁地图"},
    "cyberpunk_2077_cn": {"process_name": "Cyberpunk2077.exe"},
    "my_game_cn": {"handoff_release_keys": ["Up", "Down", "Left", "Right"]}
  }
}
```

一批动作结束时，如果下一批仍在推理，交接释放列表（`default_handoff_release_keys` / `handoff_release_keys`）里的键会立即松开。可续按列表（`default_handoff_hold_keys` / `handoff_hold_keys`）里的键必须在最后三个切片一直按住，才会多保持最多 500 ms；释放列表优先。默认允许续按左右 Shift、Alt 和鼠标三键，游戏可以单独覆盖，也可以用空数组禁用续按。切出游戏、停止、推理失败或动作过期时会释放输入。画面超过 2 秒的动作会丢弃，后续请求使用更新的画面。按键名沿用模型动作协议，例如 `Up`、`Shift`、`Space`、`LB`。

配置项名写错、类型不对或按键名不支持时，启动时会直接报错。

<a id="command-line"></a>

## C. 命令行参数

`lumine2-client`、`python run.py` 和 `python -m lumine2_client` 接受相同参数。所有参数都可省略：

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="26%" align="left">参数</th>
    <th width="50%" align="left">说明</th>
    <th width="24%" align="left">默认值</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--game</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">游戏名，即 <code>prompts/<wbr>games/<wbr></code> 下的文件名（不含 <code>.txt</code>）</td>
      <td valign="top" style="overflow-wrap: anywhere;">不传时列出所有游戏供选择</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">任务指令，覆盖 <code>config.json</code> 中的指令</td>
      <td valign="top" style="overflow-wrap: anywhere;">使用 <code>config.json</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--process-name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">游戏进程名（如 <code>GTA5.exe</code>），用于自动聚焦窗口，覆盖 <code>config.json</code> 中的 <code>process_<wbr>name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">使用 <code>config.json</code>；都没有时手动切回游戏</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--start-delay</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">启动后等待多少秒再开始控制游戏</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>5</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--monitor-index</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">显式切换为整块显示器截图，编号从 1 开始</td>
      <td valign="top" style="overflow-wrap: anywhere;">仅截取游戏窗口</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--max-steps</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">最多推理次数，<code>0</code> 表示持续运行</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>0</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--execution-data-path</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">JSONL 日志路径</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>execution_<wbr>data/<wbr>general_<wbr>game_<wbr>async_<wbr>&lt;时间&gt;.jsonl</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--config</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">配置文件路径</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>client/<wbr></code> 目录的 <code>config.json</code></td>
    </tr>
  </tbody>
</table>

默认只截取游戏窗口。客户端按 `process_name` 定位窗口；未设置进程名时，请在倒计时结束前切到游戏，客户端会截取当时处于前台的窗口。窗口采集失败时不会自动改截整个显示器。确实需要截取整块显示器时，可显式传入 `--monitor-index N`（编号由 Windows 决定，通常 1 是主显示器）。

在桌面面板勾选「在游戏画面上显示客户端日志」，或在命令行传入 `--log-overlay`，即可在游戏画面左下角查看浮窗。上栏只显示有文字的推理，下栏显示所有类型的客户端日志，包括动作。浮窗只在游戏位于前台时出现，鼠标可以点到下方的游戏，Lumine 的窗口截图不包含浮窗。`--log-overlay` 与 `--monitor-index` 不能同时使用。

<a id="modes"></a>

## D. 运行模式

评测模式由服务端 `/health` 返回的 `reasoning`（服务端启动参数 `--reasoning` / `--no-reasoning`）决定，客户端不需要传模式参数：

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="28%" align="left">服务端模式</th>
    <th width="22%" align="left">客户端模式</th>
    <th width="50%" align="left">提示词结尾</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>reasoning: true</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Reasoning</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>prompts/<wbr>modes/<wbr>reasoning.txt</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>reasoning: false</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Instant</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>prompts/<wbr>modes/<wbr>instant.txt</code></td>
    </tr>
  </tbody>
</table>

**Reasoning**

Adaptive Thinking：需要重新规划时输出思考与动作，其他帧只输出动作。服务端保留最近 `reasoning_history_rounds` 轮思考；默认 `force_thinking_steps` 与 `action_window_frames` 均为 `120`，连续 119 帧未思考时在第 120 帧强制思考并清空全部动作帧（锯齿式重置）；若关闭强制思考（`--force-thinking-steps -1`）或设为大于 `action_window_frames`，超出的动作帧在窗口内滑动，出现新的思考时清空。响应中必须包含 `reasoning_context`。

**Instant**

只输出动作，不保留历史思考。服务端按 `action_window_frames` 维护最近帧的滑动窗口，满了就淘汰最旧的一帧。请求带 `action_only: true`，由服务端在解码时禁止思考标记，保证只输出动作。

两种模式下 `/health` 都需要提供 `reasoning`、`force_thinking_steps`、`action_window_frames` 和 `max_len`；Reasoning 模式还需要 `reasoning_history_rounds`。配置不符合要求时会在启动时直接报错。

<a id="prompts"></a>

## E. 提示词与新增游戏

系统提示词由两部分组成：

- `prompts/games/<游戏>.txt` 是两种模式共用的部分（模式说明、输出格式、按键和玩法），写到 `**运行模式**`（英文模板为 `**Operating Mode**`）之前为止。内置提示词采用 `<game>_cn.txt` / `<game>_en.txt` 命名（如 `cyberpunk_2077_cn.txt`、`genshin_impact_en.txt`、`spider_man_2_cn.txt`）。
- `prompts/modes/<模式>.txt` 是对应模式的结尾（运行模式、目标，以及 Adaptive Thinking / `reasoning` 模式的历史思考说明）。文件名以 `_en` 结尾时自动匹配英文结尾 `<模式>.en.txt`。

拼接后只替换占位符：`<instruction>` 替换为任务目标，`<history_rounds>` 替换为服务端返回的 `reasoning_history_rounds`。

**新增与自定义提示词：** 新增游戏时，复制 `prompts/games/` 中已有的文件为 `prompts/games/<game>_cn.txt`（或 `_en.txt`），修改按键与玩法部分即可。推荐使 system prompt 的语言与游戏内使用的语言保持一致。你也可以自由添加或修改任意游戏的 system prompt，例如补充游戏背景知识、机制说明、注意事项或游玩策略，来引导模型行为并进一步提升其能力。

<a id="ui-tools"></a>

## F. UI 技能工具（`LUMINE_UI_TOOLS`，阶段一 M3–M4）

阶段一把确定性菜单技能（`ui.observe` / `ui.return_main` / `map.teleport`）接到客户端思考链中。默认全部关闭，旧行为不变；需要用环境变量显式开启。

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `LUMINE_UI_URL` | 未设置 | 8010 感知 sidecar 地址（如 `http://192.168.0.30:8010`）；未设置时文字/图标点击走本地 OCR，UI 技能自动停用并打印警告 |
| `LUMINE_UI_TOOLS` | `0` | `1` 开启客户端 UI 技能、思考链 `<ui_call>` 解析、指令路由与 `<tool_result>` 回灌；要求 sidecar `/health.capabilities` 含 `ui.observe`、`map.markers`、`ui.click_template`，否则自动降级为仅 `/ui/locate` 模式 |
| `LUMINE_UI_DRY_RUN` | `0` | `1` 时技能只记录/打印将要执行的按键与点击，不向游戏注入任何输入 |
| `LUMINE_UI_CLICK` | `1` | 原有文字/图标点击开关；`0` 会同时停用依赖它的 sidecar 连接 |

**使用方式**
1. 启动 8010 sidecar（需先执行 `python tools/import_bettergi_assets.py` 导入模板到本地 `server/sash/ui_assets/`）。
2. 设置 `LUMINE_UI_URL` 与 `LUMINE_UI_TOOLS=1`（首次可加 `LUMINE_UI_DRY_RUN=1` 只观察日志）。
3. 正常启动客户端。启动指令若形如“传送到地中之盐的传送锚点”“回到主界面”“看看现在是什么界面”，会在第一次模型请求前直接执行对应技能；模型在思考中输出 `<ui_call name="map.teleport">{"target":"地中之盐"}</ui_call>` 也会触发技能。
4. 技能结束后客户端重新截图，并把单条文本 `<tool_result name="..." ok="true|false">{...}</tool_result>`（前置“以此为准，忽略此前猜测”）与新截图一起作为下一轮用户消息；技能调用轮不执行模型动作、不触发 action-only 刷新。
5. 运行日志中搜索 `[ui_tools]` / `[ui_skill]`；`execution_data/*.jsonl` 的记录带 `ui_skill`（技能名、参数、结果）与 `ui_skill_calls`。

**回滚**：删除或设置 `LUMINE_UI_TOOLS=0` 即完全回到旧模式（`<ui_click>/<ui_look>` + `/ui/locate`）；无需改动代码或提示词。旧版 sidecar 缺少新接口时客户端会自动打印 `[ui_tools] disabled: sidecar lacks ...` 并降级，不会中断运行。

**当前限制**：`map.teleport` 优先处理当前地图视野内的锚点，视野内找不到或候选不匹配时，若 sidecar 支持地图能力会自动改走 `map.travel`（缩放/拖拽寻址，见 F.3）；右侧面板 OCR 单次约 2–7s，默认技能超时 120s（阶段二背包低置信校验路径实测约 72s，故由 90s 上调）、单次 sidecar 请求 45s；候选按离屏幕中心距离排序且默认只核对前 8 个（`args.max_candidates` 可调，上限 24），排在后面的可见锚点可能被漏掉；玩家正站在目标锚点上时蓝色位置箭头会遮住该锚点图标导致找不到；模板素材仅本地导入、不入库。

### F.1 阶段二模型资源（`onnxruntime`，可选）

阶段二接入 BetterGI release 的 `Assets/Model`（物品图标 embedding ONNX + 原型 CSV），为后续 `bag.scan`/`bag.count`/`bag.find` 做准备。模型默认从本地 `server/sash/ui_assets/models/bettergi/` 加载（不入库）；未导入时自动降级，阶段一功能不受影响。

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `LUMINE_UI_MODELS_DIR` | `server/sash/ui_assets/models/bettergi` | 模型与 `manifest.json` 所在目录；指向空目录时 `/health.models.available=false`，服务仍正常 |
| `LUMINE_ONNX_PROVIDER` | `cpu` | `cpu` / `cuda` / `dml`；请求的 provider 不可用时自动回退 `cpu`，原因记入 `/health.models.warnings`（GPU 需自行安装 `onnxruntime-gpu`，且 8000 推理服务已占显存，默认 CPU） |
| `LUMINE_UI_RECOGNIZER` | `item`（manifest `recognizer_default`） | `item` = ItemV2 余弦（默认，40/40）；`grid` = GridIcon 距离备选（实验，约 30/40） |

**导入方式**：从 BetterGI release（含 `Assets/Model`）导入并校验：

```powershell
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --src "F:\...\BetterGI.7z" --verify
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --check --verify
```

`--src` 支持 release 根目录、`Assets/Model` 目录或 release `.7z`（需 7z/7za）。`/health.models` 报告 `available`、`loaded`、`provider`、各识别器原型数与维度（`recognizers.item/grid/avatar`）、各文件 `md5_ok` 与 `errors`；导入脚本校验 6 个文件的 md5/sha256、ONNX 输入输出名与 CSV 行数/维度。缺失必需文件（`item.onnx`/`item.csv`）时导入返回非零并打印 release 下载提示；3 个可选模型（GridIcon 与 Avatar 的 onnx/csv）缺失只警告。

**回滚**：删除 `server/sash/ui_assets/models/bettergi` 或把 `LUMINE_UI_MODELS_DIR` 指向空目录即可；阶段一接口与行为不变。

### F.2 阶段二背包技能（`bag.scan` / `bag.count` / `bag.find`）

阶段二在客户端 UI 技能里新增 3 个背包工具（同样受 `LUMINE_UI_TOOLS=1`、`LUMINE_UI_DRY_RUN` 控制；`LUMINE_UI_TOOLS=0` 时全部停用）。要求 8010 sidecar 额外具备 `bag.scan_frame`、`bag.meta` 能力（`/health.capabilities`）；缺少时 bag 技能返回 `unsupported_capability` 并提示升级 sidecar，阶段一的 `map.teleport` 等不受影响。需先导入模型（F.1）。

| 工具 | 参数 | 行为与返回 |
| --- | --- | --- |
| `bag.scan` | `page`（材料/武器/圣遗物/养成道具/食物/小道具/任务/贵重物品/摆设，默认材料）、`mode`(auto)、`max_screens`(16, ≤24)、`scroll_notches`(20, 1–40；真实游戏 1 格 ≈ 18px，20 格 ≈ 2 行) | 从主界面/其它界面自动打开背包并切到目标页签（点击 `bag_<page>_unchecked` 模板）→ 光标移到网格 → 回滚到顶部（每步 40 格直到帧不变）→ 逐屏扫描并合并重叠行（按名称测行移位，失配返回 `error="scroll_lost_track"`；同一格多屏读数多数投票）→ 返回预计算汇总 `summary`（真实材料页 26 行示例：`材料页共 206 格（206 种）；可读数量合计 11068 个；数量最多：铁块 1077、白铁块 430、兽肉 315、竹节 269`）与 `data.items`（最多 40 项，按数量降序，`count` 可读合计或 null、`unreadable` 未读格数；`named/low_confidence/unnamed_count/screens/scrolls`）；`data` 不附逐格长列表 |
| `bag.count` | `target`（物品名/别名）、可选 `page`、`verify_low_confidence`(true) | 查 `/bag/meta` 定位背包页（「白铁」等内置简称可映射到白铁块；未收录且未给 `page` → `item_not_in_metadata`）；只扫该页并把所有同名格数量相加（跨屏重叠只算一次，多屏读数多数投票）；低置信格（候选含目标且分数≥0.50）自动导航回该格所在屏（回顶后下滚对应屏数）点击后 OCR 详情文字确认（需规范化完全相等或相似度≥0.85，避免「铁块」被「白铁块」误确认）再 ESC 关闭详情；返回 `材料页：铁块 × 1077，第 2 行第 7 列`；目标存在但数量被遮挡/不可读（如武器无堆叠数）→ `error="count_unreadable"`（不猜数字）；找不到 → `error="item_not_found"` 并附扫描范围 |
| `bag.find` | `target`、可选 `page`、`click`(false，打开详情)、`verify_low_confidence` | 返回 `「北陆弓原胚」在材料页第 1 行第 3 列，数量 3` 与 `data.cells[{row,col(1 基),count,count_ok,score,bbox}]`；`click=true` 会先导航到目标所在屏（无论目标在第几屏）再点击打开详情并把详情 OCR 文本放入 `data.detail_texts` |

启动指令示例：“背包里铁块有多少”（→ `bag.count`）、“统计背包材料”（→ `bag.scan`）、“北陆弓原胚在背包哪里”（→ `bag.find`）；思考链中也可输出 `<ui_call name="bag.count">{"target":"铁块"}</ui_call>`。结果按与阶段一相同的 `<tool_result>` 格式回灌（技能轮动作丢弃、不触发 action-only 刷新）。

**回滚/降级**：`LUMINE_UI_TOOLS=0` 或 `LUMINE_UI_DRY_RUN=1`（零输入演练）；模型缺失时 `/bag/*` 返回 503、客户端技能得到明确错误；`bag.scan`/`count`/`find` 失败均返回结构化 `error` 与 `next_hints`，不会崩溃或误注入。

**当前限制（M5 实测后更新）**：klvf-16 实测 `bag.scan` 材料页 26 行 / 206 格约 39–44s（12 屏 × 约 2.3s 扫描 + 每屏 0.65s 等待 + 滚动）；带低置信详情校验的 `bag.count` 最长约 72s（先扫全页，再回顶/下滚到目标屏点击 OCR），需在默认 120s 技能超时内；`scroll_notches` 与滚轮标定相关（当前版本 1080p 下 1 格 ≈ 18px），改分辨率/滚轮设置后需重新标定；只被单屏看到的格子（如最后一屏新增行）无多屏投票冗余，数量仍可能误读；`max_screens` 默认 16 可覆盖约 40 行（~320 件），更多物品的页需调大；单次只扫一个页签，跨页物品需多次调用；武器/圣遗物页无堆叠数字会返回 `count_unreadable`；`mode=grid` 备选仅实验（约 30/40）；`/bag/scan_frame` 的 `mode=wiki` 未实现；背包详情校验依赖全屏 OCR（`want=["state","texts"]`），仅在低置信格或 `click=true` 时触发。

### F.3 阶段三地图定位与寻址（`map.position` / `map.travel` / 传送后校验）

阶段三 M0/M1 接入 BetterGI 地图资产（大世界地图 + SIFT 特征 + 传送点表），让客户端能回答“我在哪”、自动缩放/拖拽大地图去当前视野外的锚点，并在传送后校验落点。地图资产不入库，需先导入到 `server/sash/ui_assets/map/`（或用 `LUMINE_UI_MAP_DIR` 指向本地目录）；**资产缺失时 `/map/*` 返回 503、`/health.map.loaded=false`，阶段一/二功能不受影响**（`map.teleport` 的 post-verify 与 `map.travel` 自动跳过/报 `unsupported_capability`）。

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `LUMINE_UI_MAP_DIR` | `server/sash/ui_assets/map` | 地图资产目录（`manifest.json`、`teyvat_0_256.png`、`teyvat_512_features.npz`（大地图 SIFT）、`teyvat_2048_features.npz`（小地图 SIFT）、`map_points.json`）；修改 manifest 后按 mtime 自动重载 |

**导入方式**（在仓库根目录）：

```powershell
server\.venv-windows\Scripts\python.exe tools\import_bettergi_map_assets.py --src "F:\...\BetterGI.7z" --tp-json "F:\github\better-genshin-impact\BetterGenshinImpact\GameTask\AutoTrackPath\Assets\tp.json" --verify
server\.venv-windows\Scripts\python.exe tools\import_bettergi_map_assets.py --check --verify
```

`--src` 支持 BetterGI 解压目录、`Assets` 目录或 release `.7z`（需 7z）；`--tp-json` 可覆盖包内较旧的传送点表（release 0.67.2 的 tp.json 不含至冬/凝露镇，需用 BetterGI 源码里的新版表，当前 851 点）。导入产物约 80 MB（`manifest.json` 记录 md5/sha256 与特征/点位统计）。

**服务端接口（sidecar v5，`/health.capabilities` 新增 `map.position` / `map.points` / `map.plan_route`）**：

| 接口 | 请求 | 返回 |
| --- | --- | --- |
| `POST /map/position` | `{"image": b64, "previous"?: {"x","y"}}` | `{"ok":true, "position": {"x","y","image","inliers","confidence","scale","mode","ms"} \| null}`；从主界面左上角小地图 SIFT 匹配 2048 特征定位；有 `previous` 时先做邻域匹配；非主界面/匹配不足返回 `null` |
| `POST /map/points` | `{"query"?, "kind"?, "region"?, "country"?, "near":[x,y]?, "radius"?, "limit"?}` | `{"ok":true,"count":n,"points":[{id,type,name,country,areas,x,y,tran_x,tran_y,height,score?,matched_field?,distance?}]}`；`kind` 支持 `statue/waypoint/domain/meeting` 或 `Goddess/TeleportWaypoint/...` 及中文“七天神像/锚点/秘境”；`near` 按点位与落地坐标的较小距离筛选 |
| `POST /map/plan_route` | `{"image": b64, "target":{"x","y","name"?}, "max_drag"?, "hint"?:{"center_image":[ix,iy],"scale"}}` | `{"located":bool,"located_via":"sift"\|"hint","view":{center_world,center_image,scale,...},"screen":[sx,sy],"screen_offset":[dx,dy],"in_view":bool,"centered":bool,"action":"click"\|"drag","drag":{from,to,dx,dy,clamped}, "big_map":{...}}`；SIFT 无法定位空旷/星图迷雾视野时按 `hint` 航位推算作答；参数非法 400、资产缺失 503 |

**客户端技能**（同样受 `LUMINE_UI_TOOLS=1`、`LUMINE_UI_DRY_RUN` 控制）：

| 工具 | 参数 | 行为与返回 |
| --- | --- | --- |
| `map.position` | 无（可选 `near_radius`） | 抓主界面帧 → `/map/position`（失败等待 0.5s 重试一次）→ 返回 `当前位置：(x, y)，最近传送点：七天神像-冰（至冬·古兽冰原·凝露镇）（距离 N）`；定位失败 `error="position_not_found"`；不注入任何输入 |
| `map.travel` | `target`（地区/锚点名或配合 `x,y`）、`kind`/`classes`（`statue`/`waypoint`/`domain`/`meeting` 等）、`region`、`max_drags`(18，上限 40)、`travel_ratio`(0.90)、`click_ratio`(0.33)、`verify_radius`(200)、`verify`(true)、`adjust_zoom`(true) | “传送到凝露镇的七天神像”：`/map/points` 解析目标（未命中 `target_not_in_map_points`，零输入）→ 打开大地图（必要时先关闭背包/菜单/面板）→ 闭环滚轮缩放到最宽视野（真机滑杆上限约 0.86）→ 循环 `/map/plan_route`：未居中则按计划拖拽（SIFT 失效时用客户端航位推算 `hint`，效率系数 0.81），居中后缩放到 0.33 让锚点图标渲染 → 在点击缩放下细调至 ~36×32px 内并点击锚点 → OCR 右侧面板并核对标题/面包屑（不符则关闭、`panel_mismatch`，不点传送）→ 点 OCR「传送」或 `go_teleport` 模板 → 等待离开大地图 → `/map/position` 校验落点与锚点 `tran_x/tran_y` 距离 ≤ `verify_radius`，把 `verified/position/distance/verify_reason` 写入结果。目标区域未解锁（星图迷雾点击无面板）→ `target_region_unexplored`。所有步骤记录在 `data.steps` |
| `map.teleport`（增强） | 同阶段一 | 视野内锚点流程不变；成功后若 sidecar 支持地图能力，额外调用小地图定位校验落点并把 `verified/position/distance/verify_reason` 写入结果、summary 追加“位置校验通过/未通过（原因）”；视野内找不到候选或候选均不匹配时自动回退 `map.travel`（`data.fallback_from="target_not_found_in_view"`，仍以 `tool="map.teleport"` 返回）；不支持地图能力时返回结构与阶段一一致 |

**实测（klvf-16，1920×1080）**：`"传送到凝露镇的七天神像"` → `map.teleport{target:"凝露镇", kind:"statue"}` → 回退 `map.travel`：从枫丹廷出发，6 次拖拽（3 次 SIFT + 2 次星图迷雾 hint + 1 次重新 SIFT 定位）、缩放到 0.32、4 次微调后点击锚点，面板「七天神像-冰 / 至冬凝露镇」匹配并传送，落地校验 `(7839.8, 7592.6)` 距落点 1.0，耗时 46.6s；同时 `/map/position` 在主界面枫丹廷给出 `(4497.2, 3635.5)`（12 内点，距最近锚点 12.7），与截图位置一致。

**当前限制**：只覆盖提瓦特表层地图（不含层岩巨渊/渊下宫等多层地图与特殊传送）；星图迷雾/未探索区域无 SIFT 特征，长距离拖动依赖航位推算系数 0.81，跨屏误差过大时会在点击阶段失败（`target_not_clickable`/`panel_missing`）而不会误点传送确认；`travel_ratio` 上限受游戏滑杆限制（实测约 0.86），目标很远时需多次拖拽（默认最多 18 次，远距离可调 `max_drags` ≤ 40）；单次 `map.travel` 通常 30–60s；目标区域未在游戏内解锁时返回 `target_region_unexplored`；`/map/position` 偶发首帧为空，调用方应重试；地图资产与 `tp.json` 受 BetterGI 原始条款约束且不入库。

### F.4 阶段三 M2：安全策略、稳定性、版本化与 `ui_eval`

sidecar（v6）与客户端新增安全硬规则和回放评测。安全规则在 `UiSkillRuntime` 内强制执行，技能参数无法绕过。

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `LUMINE_UI_REQUIRE_CONFIRM` | `1` | 高影响操作确认开关；设为 `0` 时关闭确认校验（仅建议探针/评测使用） |

**安全硬规则**
- **高影响操作确认**：`map.teleport` / `map.travel`（真正传送）只在调用来源为 `intent`（用户启动指令经 `route_instruction` 路由）或 `cli`（人工命令/评测）、或参数带 `"confirm": true`、或 `LUMINE_UI_DRY_RUN=1` 演练时执行；模型思考链发起的 `<ui_call>` 不带 `confirm` 会直接返回 `error="confirmation_required"` 且不发送任何输入。提示词已要求模型在用户明确要求时才传 `"confirm":true`。探测脚本 `SkillCall` 默认来源为 `intent`，不受影响。
- **点击白名单**：每次点击前校验目标在画面内（否则 `click_out_of_frame`）且在识别计划给出的 bbox 内（±2px，否则 `click_not_in_target`）；技能不接受裸像素坐标。
- **未知界面不乱按**：`ui.return_main` 在 `category=="unknown"`（含 `/ui/observe` 标记的 `loading` 黑屏/白屏帧）时立即失败 `ui_state_unknown`，不再盲按 ESC（`data.loading` 标明是否疑似加载帧）；已知界面（背包/菜单/大地图/对话/秘境）流程不变。
- **单技能动作预算**：每次技能调用重置，点击 ≤24、按键 ≤24、拖拽 ≤48、滚动事件 ≤96、光标移动 ≤80；超限返回 `action_budget_exceeded`（总时长仍由 `skill_timeout` 默认 120s 限制）。焦点不在前台仍立即 `focus_lost`。
- 阶段一/二错误码新增：`confirmation_required`、`click_out_of_frame`、`click_not_in_target`、`action_budget_exceeded`、`ui_state_unknown`（`ui.return_main`）。

**稳定性与校验**
- `/ui/observe` 新增 `loading`（顶层与 `ui.loading`）：仅当界面不可识别且画面为黑屏/白屏/纯色时为 true；`ui.observe` 技能返回 `data.loading` 并在摘要追加“（加载中）”。
- 客户端 `UiSkillRuntime.click_and_verify(point, frame_size, ...)` 提供“点击后帧差校验”原语：返回 `{ok, changed, reason, diff, click, attempts}`，期望变化但画面未变时 `reason="ui_not_responding"`；`ui_policy.verify_frames(before, after, roi, expect_change)` 可直接复用。原有 `wait_stable` / `map.teleport` 的点击后面板/帧差重试逻辑保留。

**多分辨率 / 版本化**
- 模板/ROI/锚点按帧宽相对 `reference_size`(1920×1080) 缩放；720p/900p/1080p/1440p/2160p 回归通过（24 锚点误差 ≤8px，720/900p 因模板变小引入 0.004 阈值边距防 1 个边界误检）。面板 OCR 关键词支持中文与英文（`Teleport Waypoint`/`Statue of The Seven`/`Domain`、`Teleport`/`Confirm`/`OK`），其余语种仍依赖模板回退。
- `/health` 新增 `assets_version`（如 `v1+bgi.0.68.1-alpha.1`）、`reference_size` 及 `assets.version/bettergi_version/assets_version/reference_size`，用于确认模板资产版本是否匹配。

**回放评测 `ui_eval`**

```bash
cd client
python -m lumine2_client.env.ui_eval --suite lumine2_client/env/eval_suites/ui_suite.jsonl --json report.json
```

- 套件为 JSONL（文件或目录），每行：`{"name","scenario","skill":{"name","args","source"},"expect":{"ok","error","summary_contains","summary_not_contains","clicks","max_clicks","max_ms","forbid_actions","forbid_clicks","misoperations"}}`；内置场景：`observe_main`、`return_main_bag`、`unknown_ui_stops`、`teleport_visible_pin`、`teleport_requires_confirm`、`map_position`。默认套件 7 条用例（7/7 通过、`misoperations=0`）；任一用例失败或存在误操作时退出码 1，可作为回归门禁。
- 指标：成功率、平均耗时（模拟时钟，确定性）、逐用例动作序列与误操作数（命中 `forbid_actions` / `forbid_clicks` 的输入次数须为 0）。

**当前限制**：`ui_eval` 为脚本化假环境 + 真实技能代码的离线回放，不直接重放任意录制的真实帧序列；动作预算为内置默认值；`loading` 仅识别空白/纯色帧，复杂过场动画仍会落入 `unknown`（此时技能按安全规则停止，不误操作）。

### F.5 阶段三 M4 先行：每日委托辅助技能（`daily.assist`）

- 技能与路由：`daily.assist`（参数 `commission`=委托名，如 `龙与山`；可用 `anchor_id` 指定锚点、`max_anchor_tries` 换锚点次数、`walk_seconds`/`timeout` 行走时长、`max_turn_px` 每步转向上限、`start_wait_seconds` 起始等待）以及可单独调用的 `quest.marker`、`nav.walk{x,y}`、`dialog.auto`。`ui_intent.route_instruction` 把「完成每日委托XXX」「做每日委托XXX」直接路由到 `daily.assist`。
- 流程：未知界面恢复阶梯（`_recover_to_main`：OCR 菜单词→ESC；HUD 隐藏（崖壁攀爬）→X 松手；已知浮层→ESC）→ J 任务界面 OCR 选行并「追踪目标」→ `quest.marker` 紫色标记→世界坐标→最近锚点 → `map.travel`（点中「标记」面板时 ESC→放大一级→重投影点击；仍被遮挡则 `pin_panel_blocked` 并换下一锚点）→ `nav.walk`（小地图闭环，转向增益在线学习，受阻绕行）→ `dialog.auto`（F+空格+选项）。
- 安全：`daily.assist` 属高影响确认工具（模型 `<ui_call>` 需 `"confirm":true`）；预算放宽为 点击 48 / 按键 72 / 拖拽 160 / 滚动 320 / 移动 200 / 转向 600；技能超时 420s；`run.py` 首轮意图技能失败即停（`LUMINE_UI_STOP_ON_INTENT_FAILURE=0` 可关）。
- 诊断：客户端日志出现 `[daily] {"tag": ...}` 结构化行；`LUMINE_UI_DUMP_DIR` 存在时保存 `diag_*.jpg` 现场帧（未知界面、标记面板、任务界面 OCR 失败等）；失败结果 `data.action_trace` 含动作计数与最近动作。
- 常见错误码：`track_failed`（任务界面没打开/找不到委托名/找不到追踪按钮）、`quest_marker_not_found`、`map_locate_failed`、`pin_panel_blocked`（锚点被自定义标点遮挡，已清理并尝试下一个）、`panel_missing`、`walk_blocked`（多次绕行仍无法移动）、`walk_timeout`、`walk_position_lost`、`talk_not_started`、`ui_state_unknown`、`action_budget_exceeded`、`click_failed`。
- 实测备注：目标锚点附近若有玩家自定义标点会弹出「标记」面板，这是最常见失败源，现由放大重试 + 换锚点覆盖；悬木人巨树等高差地形会让二维行走受阻，需要换锚点或人工；运行期间不要并行启动 `map_probe` 等会抢游戏焦点的程序（客户端会暂停输入）。
