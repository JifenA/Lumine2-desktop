<h1 align="center">Client Configuration</h1>
<p align="center">Connection, game settings, command line and prompts</p>
<p align="center"><strong>English</strong> · <a href="CONFIGURATION.zh-CN.md">简体中文</a></p>
<p align="center"><a href="../README.md">Client</a> · <a href="INSTALL.md">Installation</a></p>

[A. Connection](#connection) · [B. Game settings](#games) · [C. Command line](#command-line) · [D. Modes](#modes) · [E. Prompts](#prompts)

<a id="connection"></a>

## A. Connection

The default address is `http://localhost:8000` on the same PC: the game and Client run on Windows, and Server runs in local WSL2. Windows can reach WSL2 networking applications through `localhost`; see [Microsoft's WSL networking guide](https://learn.microsoft.com/en-us/windows/wsl/networking#accessing-linux-networking-apps-from-windows-localhost).

<details>
<summary>Remote hosts and connection troubleshooting</summary>

- **Separate GPU host:** set `MODEL_BASE_URL` to `http://<server-address>:8000` and make sure its listening port is reachable from the client.
- **Local connection fails:** first run `curl -s http://localhost:8000/health` inside WSL2 to confirm readiness, then check the same URL from Windows. For WSL networking issues, use the official guide above to check localhost forwarding or connect through the WSL instance address.
- **Existing settings:** `MODEL_API_URL` overrides `MODEL_BASE_URL`. Update or remove an old full API URL when switching deployments.

</details>

The client reads connection settings from environment variables. It also loads `.env` from `client/` and the current working directory; existing environment variables take precedence.

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="26%" align="left">Environment variable</th>
    <th width="50%" align="left">Meaning</th>
    <th width="24%" align="left">Default</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>BASE_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Server base URL</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>http:/<wbr>/<wbr>localhost:8000</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>API_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Full <code>/<wbr>v1/<wbr>chat/<wbr>completions</code> URL; overrides <code>MODEL_<wbr>BASE_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Unset</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>NAME</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Model name</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>Lumine2</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>API_<wbr>KEY</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">API key</td>
      <td valign="top" style="overflow-wrap: anywhere;">Unset</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>MAX_<wbr>TOKENS</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Maximum generated tokens per request</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>512</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>STEP_<wbr>MS</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Overrides the server's <code>/<wbr>health</code> <code>step_<wbr>ms</code> sampling interval and action step duration (100-1000 ms)</td>
      <td valign="top" style="overflow-wrap: anywhere;">Server value (200)</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>UI_<wbr>CLICK</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Enables precise UI text clicking: the client OCRs the frame (RapidOCR must be installed in the client environment) and clicks the label named in the model's thought (<code>&lt;<wbr>ui_click&gt;label&lt;/<wbr>ui_click&gt;</code> or a quoted label) with an absolute cursor move; set to <code>0/<wbr>false/<wbr>off/<wbr>no</code> to disable</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>1</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>UI_<wbr>URL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Server-side UI perception service URL (e.g. <code>http://192.168.0.30:8010</code>, started on the server with <code>python -m sash.ui_service</code>). When set, the client sends frames and <code>&lt;<wbr>ui_click&gt;</code>/<code>&lt;<wbr>ui_look&gt;</code> thought directives to the server for OCR and icon grounding and no longer loads OCR on the game PC; leave empty to use local OCR</td>
      <td valign="top" style="overflow-wrap: anywhere;">empty (local OCR)</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>LUMINE_<wbr>UI_<wbr>LOOK_<wbr>MODEL</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Experimental: when a <code>&lt;<wbr>ui_look&gt;</code> icon target cannot be resolved by template or ordinal, sends the numbered candidate icon image back to the model for a choice (the current checkpoint does not follow this reliably; off by default, set <code>1/<wbr>true/<wbr>on/<wbr>yes</code> to enable)</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>0</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>MODEL_<wbr>TIMEOUT</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Request timeout in seconds</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>60</code></td>
    </tr>
  </tbody>
</table>

Temperature and top-p are configured on the server; the client does not send sampling parameters. The service must expose `/health`, `/reset` and `/v1/chat/completions`, with context and reasoning settings reported by `/health`.

<a id="games"></a>

## B. Game Settings

The configuration file is required. It defaults to `config.json` in `client/`; use `--config` to select another path. Defaults for these configuration fields live in that file rather than being built into the code.

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="30%" align="left">Field</th>
    <th width="22%" align="left">Location</th>
    <th width="48%" align="left">Meaning</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>default_<wbr>instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Top level only, required</td>
      <td valign="top" style="overflow-wrap: anywhere;">Default task objective, substituted for <code>&lt;instruction&gt;</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>games.&lt;game&gt;</code> only, optional</td>
      <td valign="top" style="overflow-wrap: anywhere;">Per-game objective; overrides <code>default_<wbr>instruction</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>default_<wbr>handoff_<wbr>release_<wbr>keys</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Top level only, required</td>
      <td valign="top" style="overflow-wrap: anywhere;">Keys released immediately during a batch handoff</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>handoff_<wbr>release_<wbr>keys</code></td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>games.&lt;game&gt;</code> only, optional</td>
      <td valign="top" style="overflow-wrap: anywhere;">Replaces the entire default handoff-key list for that game</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>process_<wbr>name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>games.&lt;game&gt;</code> only, optional</td>
      <td valign="top" style="overflow-wrap: anywhere;">Executable name for automatic window focus; omit to switch manually</td>
    </tr>
  </tbody>
</table>

Precedence is **CLI arguments** (`--instruction`, `--process-name`) **> per-game settings > top-level settings**. The `games` object is optional. Its keys must exactly match prompt filenames in `prompts/games/` without `.txt`, including the `_cn` / `_en` suffix; the English version is a separate game entry. Unmatched names produce a warning, and the game uses the top-level defaults.

`process_name` is the executable name shown in Task Manager's Details tab. It can differ between releases: the Chinese Genshin Impact client uses `YuanShen.exe`, while the international client uses `GenshinImpact.exe`. If a process name is configured, the game must already be running; otherwise startup fails because no matching window is found.

```json
{
  "default_instruction": "推进游戏主线剧情",
  "default_handoff_release_keys": ["W", "A", "S", "D"],
  "games": {
    "genshin_impact_cn": {"instruction": "推进游戏主线剧情，逐步探索和解锁地图"},
    "cyberpunk_2077_cn": {"process_name": "Cyberpunk2077.exe"},
    "my_game_en": {"handoff_release_keys": ["Up", "Down", "Left", "Right"]}
  }
}
```

If the next batch is still being inferred, the release list (`default_handoff_release_keys` / `handoff_release_keys`) releases its keys immediately. Keys in the hold list (`default_handoff_hold_keys` / `handoff_hold_keys`) can stay pressed for up to another 500 ms if held throughout the last three slices. The release list takes priority. Left and right Shift, Alt and all three mouse buttons can hold by default. Override the list per game or set it to an empty array to disable the extension. Losing focus, stopping, a failed reply or an expired action releases held inputs. Actions based on frames older than two seconds are discarded and the next request uses a newer frame.

Key names follow `FORMAT_MAPPING` in `lumine2_client/model/action_protocol.py` and are case-insensitive, for example `Up`, `Shift`, `Space` and `LB`. Unknown settings, incorrect types and unsupported key names cause startup errors.

<a id="command-line"></a>

## C. Command-Line Arguments

`lumine2-client`, `python run.py` and `python -m lumine2_client` accept the same arguments. Every argument is optional:

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="26%" align="left">Argument</th>
    <th width="50%" align="left">Meaning</th>
    <th width="24%" align="left">Default</th>
  </tr></thead>
  <tbody>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--game</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Prompt filename under <code>prompts/<wbr>games/<wbr></code>, without <code>.txt</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Choose interactively from the available games</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--instruction</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Task instruction; overrides <code>config.json</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Read from <code>config.json</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--process-name</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Game executable name, such as <code>GTA5.exe</code>, for automatic window focus; overrides <code>process_<wbr>name</code> in the config</td>
      <td valign="top" style="overflow-wrap: anywhere;">Read from <code>config.json</code>; if absent, switch to the game manually</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--start-delay</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Seconds to wait before controlling the game</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>5</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--monitor-index</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Explicitly capture an entire display by its 1-based index</td>
      <td valign="top" style="overflow-wrap: anywhere;">Capture only the game window</td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--max-steps</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Maximum inference steps; 0 runs continuously</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>0</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--execution-data-path</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">JSONL log path</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>execution_<wbr>data/<wbr>general_<wbr>game_<wbr>async_<wbr>&lt;timestamp&gt;.jsonl</code></td>
    </tr>
    <tr>
      <td valign="top" style="overflow-wrap: anywhere;"><code>--config</code></td>
      <td valign="top" style="overflow-wrap: anywhere;">Configuration file path</td>
      <td valign="top" style="overflow-wrap: anywhere;"><code>client/<wbr>config.json</code></td>
    </tr>
  </tbody>
</table>

By default, the client captures only the game window. If `process_name` is not set, switch to the game before the countdown ends: the client captures the window that is in the foreground at that point. Capture failures never fall back to a full display. To explicitly capture a full display, pass `--monitor-index N` (Windows determines the numbering; display 1 is usually the primary display).

Enable the client log overlay in the desktop panel or pass `--log-overlay` to show it in the bottom-left corner while the game is in the foreground. The upper pane shows reasoning when the model emits text. The lower pane shows all kinds of recent client logs, including actions. Mouse input passes through to the game, and Lumine's game window capture excludes the overlay. `--log-overlay` and `--monitor-index` are mutually exclusive.

<a id="modes"></a>

## D. Operating Modes

The server's `/health` response selects the mode through its `reasoning` field, controlled by `--reasoning` / `--no-reasoning`. No client-side mode flag is needed.

<table width="100%" style="display: table; width: 100%; table-layout: fixed;">
  <thead><tr>
    <th width="28%" align="left">Server mode</th>
    <th width="22%" align="left">Client mode</th>
    <th width="50%" align="left">Prompt ending</th>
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

Adaptive Thinking produces thoughts and actions when replanning is needed, and actions only otherwise. The server retains the latest `reasoning_history_rounds` thoughts. By default, `force_thinking_steps` and `action_window_frames` are both 120: after 119 frames without a thought, frame 120 forces one and clears all action frames, producing a sawtooth reset. If forced thinking is disabled (`--force-thinking-steps -1`) or its interval exceeds the action window, excess frames slide out; any new thought clears the action frames. Responses must include `reasoning_context`.

**Instant**

Instant produces actions only, with no retained thought history. The server keeps the latest `action_window_frames` frames and evicts the oldest when full. Requests carry `action_only: true`; the server blocks thought markers during decoding.

Both modes require `/health` to provide `reasoning`, `force_thinking_steps`, `action_window_frames` and `max_len`. Reasoning mode additionally requires `reasoning_history_rounds`. Invalid server configuration causes an error at startup.

<a id="prompts"></a>

## E. Prompts and New Games

The system prompt has two parts:

- `prompts/games/<game>.txt` is shared by both modes and contains the mode description, output format, controls, and gameplay instructions (ending before the `**Operating Mode**` / `**运行模式**` section). Built-in prompts follow the `<game>_en.txt` / `<game>_cn.txt` convention (e.g., `cyberpunk_2077_en.txt`, `genshin_impact_cn.txt`, `spider_man_2_en.txt`).
- `prompts/modes/<mode>.txt` supplies the mode-specific ending: operating mode, objective, and—for Adaptive Thinking (`reasoning`)—history instructions. Prompts ending in `_en` automatically pair with `<mode>.en.txt`.

After joining them, `<instruction>` is replaced with the task objective and `<history_rounds>` with the server's `reasoning_history_rounds`.

**Adding or customizing prompts:** To add a new game, copy an existing file in `prompts/games/` to `prompts/games/<game>_en.txt` (or `_cn.txt`) and adapt its controls and gameplay section. We recommend matching the system prompt language to the game's in-game language. You can also freely customize or expand any system prompt—for example, by adding game-specific knowledge, mechanics, tips, or strategies—to steer the agent's behavior and improve its performance.

<a id="ui-tools"></a>

## F. UI Skill Tools (`LUMINE_UI_TOOLS`, stage 1 M3–M4)

Stage 1 wires deterministic menu skills (`ui.observe`, `ui.return_main`, `map.teleport`) into the client reasoning loop. Everything is off by default so the legacy path is unchanged.

| Variable | Default | Meaning |
| --- | --- | --- |
| `LUMINE_UI_URL` | unset | 8010 perception sidecar URL (e.g. `http://192.168.0.30:8010`); when unset UI clicks use local OCR and UI skills stay disabled with a warning |
| `LUMINE_UI_TOOLS` | `0` | `1` enables UI skills, `<ui_call>` parsing, instruction routing and `<tool_result>` feedback; requires sidecar `/health.capabilities` to include `ui.observe`, `map.markers`, `ui.click_template`, otherwise the client degrades to `/ui/locate` only |
| `LUMINE_UI_DRY_RUN` | `0` | `1` logs intended keys/clicks without injecting any input |
| `LUMINE_UI_CLICK` | `1` | legacy text/icon click switch; `0` also disables the sidecar connection |

**Usage**: import templates first (`python tools/import_bettergi_assets.py`), start the 8010 sidecar, set `LUMINE_UI_URL` + `LUMINE_UI_TOOLS=1` (optionally `LUMINE_UI_DRY_RUN=1`), then launch the client. Startup instructions such as “传送到地中之盐的传送锚点” / “回到主界面” / “看看现在是什么界面” run the matching skill before the first model request; thoughts containing `<ui_call name="map.teleport">{"target":"地中之盐"}</ui_call>` trigger skills later. After a skill, the client captures a fresh frame and sends one text part `<tool_result name="..." ok="true|false">{...}</tool_result>` (prefixed with an authoritative note) together with the image as the next user message. Tool-call rounds discard the model action and do not request an action-only refresh. Look for `[ui_tools]` / `[ui_skill]` in stdout and `ui_skill` / `ui_skill_calls` in `execution_data/*.jsonl`.

**Rollback**: unset or set `LUMINE_UI_TOOLS=0` to return to the legacy `<ui_click>/<ui_look>` + `/ui/locate` path. An old sidecar without the new endpoints prints `[ui_tools] disabled: sidecar lacks ...` and keeps running in legacy mode.

**Limits**: `map.teleport` handles pins visible in the current map view first; when no visible pin matches and the sidecar exposes the map capabilities it falls back to `map.travel` (zoom/drag routing, see F.3); the right-hand panel OCR takes ~2–7s per call, default skill timeout is 120s (raised from 90s because the stage-2 low-confidence bag verification path measured ~72s) and per-request sidecar timeout 45s; candidates are ordered by distance from screen centre and only the first 8 are checked by default (`args.max_candidates`, cap 24), so lower-ranked visible pins can be missed; when the player stands right on the target pin the blue position arrow hides it. Template assets are imported locally and are not committed.

### F.1 Stage-2 Model Assets (`onnxruntime`, optional)

Stage 2 adds the BetterGI release `Assets/Model` assets (item icon embedding ONNX + prototype CSVs) as groundwork for `bag.scan`/`bag.count`/`bag.find`. Models are loaded from the local (git-ignored) `server/sash/ui_assets/models/bettergi/` directory; when absent the sidecar degrades gracefully and stage-1 behaviour is unchanged.

| Variable | Default | Meaning |
| --- | --- | --- |
| `LUMINE_UI_MODELS_DIR` | `server/sash/ui_assets/models/bettergi` | Directory holding the models and `manifest.json`; pointing it at an empty directory yields `/health.models.available=false` while the service keeps running |
| `LUMINE_ONNX_PROVIDER` | `cpu` | `cpu` / `cuda` / `dml`; unavailable providers fall back to `cpu` with the reason in `/health.models.warnings` (GPU needs `onnxruntime-gpu`; the 8000 inference server already uses most VRAM, so CPU is the default) |
| `LUMINE_UI_RECOGNIZER` | `item` (manifest `recognizer_default`) | `item` = ItemV2 cosine (default, 40/40); `grid` = GridIcon distance fallback (experimental, ~30/40) |

**Import**: from a BetterGI release (containing `Assets/Model`):

```powershell
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --src "F:\...\BetterGI.7z" --verify
server\.venv-windows\Scripts\python.exe tools\import_bettergi_models.py --check --verify
```

`--src` accepts the release root, the `Assets/Model` directory, or the release `.7z` archive (needs 7z/7za). `/health.models` reports `available`, `loaded`, `provider`, prototype counts/dims per recognizer (`recognizers.item/grid/avatar`), per-file `md5_ok`, and `errors`; the import script checks md5/sha256 of all 6 files, ONNX input/output names and CSV row counts/dims. Missing required files (`item.onnx`/`item.csv`) make the import exit non-zero with a release download hint; the 3 optional models (GridIcon and Avatar onnx/csv) only warn when absent.

**Rollback**: delete `server/sash/ui_assets/models/bettergi` or point `LUMINE_UI_MODELS_DIR` at an empty directory; stage-1 endpoints and behaviour are unchanged.

### F.2 Stage-2 Bag Skills (`bag.scan` / `bag.count` / `bag.find`)

Stage 2 adds three bag tools to the client UI skills (same `LUMINE_UI_TOOLS=1` / `LUMINE_UI_DRY_RUN` switches; `LUMINE_UI_TOOLS=0` disables them). The 8010 sidecar must additionally advertise `bag.scan_frame` and `bag.meta` in `/health.capabilities`; an older sidecar makes bag skills return `unsupported_capability` while stage-1 skills keep working. Models must be imported first (F.1).

| Tool | Arguments | Behaviour / result |
| --- | --- | --- |
| `bag.scan` | `page` (材料/武器/圣遗物/养成道具/食物/小道具/任务/贵重物品/摆设, default 材料), `mode`(auto), `max_screens`(16, ≤24), `scroll_notches`(20, 1–40; 1 notch ≈ 18px, 20 notches ≈ 2 rows on the live game) | Opens the bag from main/other screens, switches to the page tab (clicks `bag_<page>_unchecked`), hovers the grid, scrolls back to top (40-notch steps until the frame stops changing), scans screen by screen and merges overlapping rows (name-based row shift; overlap loss → `error="scroll_lost_track"`; repeated counts across screens are majority-voted). Returns a client-precomputed `summary` (live 26-row example: `材料页共 206 格（206 种）；可读数量合计 11068 个；数量最多：铁块 1077、白铁块 430、兽肉 315、竹节 269`) and `data.items` (max 40, sorted by count, `count` readable total or null, `unreadable` slot count; `named/low_confidence/unnamed_count/screens/scrolls`); no long per-cell list |
| `bag.count` | `target` (item name/alias), optional `page`, `verify_low_confidence`(true) | Resolves the bag page via `/bag/meta` (built-in shorthands like 白铁→白铁块; unknown name without `page` → `item_not_in_metadata`), scans only that page, sums every cell with the exact item name (overlapping rows counted once; repeated counts are majority-voted). Low-confidence cells (candidate matches with score ≥0.50) are navigated to on whichever screen showed them (scroll to top then down N screens), clicked and verified through the detail OCR text (normalised exact match or similarity ≥0.85, so 铁块 is never confirmed by 白铁块), then ESC closes the detail panel. Returns `材料页：铁块 × 1077，第 2 行第 7 列`; found but unreadable count (e.g. weapons have no stack count) → `error="count_unreadable"` (never guesses); not found → `error="item_not_found"` with scan scope |
| `bag.find` | `target`, optional `page`, `click`(false, open detail), `verify_low_confidence` | Returns `「北陆弓原胚」在材料页第 1 行第 3 列，数量 3` and `data.cells[{row,col(1-based),count,count_ok,score,bbox}]`; with `click=true` it first navigates to the screen that showed the target (whatever screen that is) and then clicks the cell, putting the detail OCR texts in `data.detail_texts` |

Example startup instructions: “背包里铁块有多少” (→ `bag.count`), “统计背包材料” (→ `bag.scan`), “北陆弓原胚在背包哪里” (→ `bag.find`); thoughts may also emit `<ui_call name="bag.count">{"target":"铁块"}</ui_call>`. Results feed back as the same `<tool_result>` message as stage 1 (skill-round action discarded, no action-only refresh).

**Rollback/degradation**: `LUMINE_UI_TOOLS=0` or `LUMINE_UI_DRY_RUN=1` (zero-input preview); missing models make `/bag/*` return 503 and the skill reports a clear error; every bag skill failure returns a structured `error` and `next_hints` instead of crashing or injecting wrong input.

**Current limits (updated after M5 live tests)**: on klvf-16 the live 26-row / 206-cell materials page takes 39–44s for `bag.scan` (12 screens × ~2.3s scan + 0.65s settle + scrolling); `bag.count` with low-confidence detail verification takes up to ~72s (full scan, then scroll back to the cell's screen for click + OCR), which fits the default 120s skill timeout; `scroll_notches` depends on the wheel calibration (1 notch ≈ 18px at 1080p on this game build) and must be recalibrated if resolution or wheel settings change; cells seen on only one screen (e.g. new rows on the last screen) have no majority-vote redundancy and can still be misread; `max_screens` default 16 covers ~40 rows (~320 items), raise it for larger pages; one call scans one tab only; weapons/artifacts have no stack number → `count_unreadable`; `mode=grid` is experimental (~30/40); `/bag/scan_frame` `mode=wiki` is not implemented; detail verification uses full-frame OCR (`want=["state","texts"]`) only for low-confidence cells or `click=true`.

### F.3 Stage-3 Map Localisation and Routing (`map.position` / `map.travel` / post-teleport verification)

Stage-3 M0/M1 imports the BetterGI map assets (world map image + SIFT features + teleport point table) so the client can answer “where am I”, zoom/pan the big map to anchors outside the current view, and verify the landing after a teleport. Assets are not committed; import them into `server/sash/ui_assets/map/` (or point `LUMINE_UI_MAP_DIR` at a local directory). **When assets are missing, `/map/*` returns 503 and `/health.map.loaded=false`, while stage-1/2 features keep working** (post-teleport verification and `map.travel` are skipped/return `unsupported_capability`).

| Env | Default | Meaning |
| --- | --- | --- |
| `LUMINE_UI_MAP_DIR` | `server/sash/ui_assets/map` | Map asset directory (`manifest.json`, `teyvat_0_256.png`, `teyvat_512_features.npz` big-map SIFT, `teyvat_2048_features.npz` minimap SIFT, `map_points.json`); reloaded when the manifest mtime changes |

**Import** (from the repo root; on Windows PowerShell):

```powershell
server\.venv-windows\Scripts\python.exe tools\import_bettergi_map_assets.py --src "F:\...\BetterGI.7z" --tp-json "F:\github\better-genshin-impact\BetterGenshinImpact\GameTask\AutoTrackPath\Assets\tp.json" --verify
server\.venv-windows\Scripts\python.exe tools\import_bettergi_map_assets.py --check --verify
```

`--src` accepts an extracted BetterGI release directory, its `Assets` directory, or the release `.7z` (7-Zip needed); `--tp-json` overrides the teleport table (the 0.67.2 archive's `tp.json` lacks 至冬/凝露镇, so use a newer one from the BetterGI checkout — currently 851 points). Output is about 80 MB (`manifest.json` records md5/sha256 plus feature/point counts).

**Sidecar endpoints (v5; `/health.capabilities` adds `map.position` / `map.points` / `map.plan_route`)**:

| Endpoint | Request | Response |
| --- | --- | --- |
| `POST /map/position` | `{"image": b64, "previous"?: {"x","y"}}` | `{"ok":true, "position": {"x","y","image","inliers","confidence","scale","mode","ms"} \| null}`; SIFT matches the top-left minimap against the 2048 features (nearby search first when `previous` is given); non-main frames / too few inliers return `null` |
| `POST /map/points` | `{"query"?, "kind"?, "region"?, "country"?, "near":[x,y]?, "radius"?, "limit"?}` | `{"ok":true,"count":n,"points":[{id,type,name,country,areas,x,y,tran_x,tran_y,height,score?,matched_field?,distance?}]}`; `kind` accepts `statue/waypoint/domain/meeting`, raw `Goddess/TeleportWaypoint/...` or Chinese aliases; `near` ranks by the smaller distance to the marker or its landing coordinate |
| `POST /map/plan_route` | `{"image": b64, "target":{"x","y","name"?}, "max_drag"?, "hint"?:{"center_image":[ix,iy],"scale"}}` | `{"located":bool,"located_via":"sift"\|"hint","view":{center_world,center_image,scale,...},"screen":[sx,sy],"screen_offset":[dx,dy],"in_view":bool,"centered":bool,"action":"click"\|"drag","drag":{from,to,dx,dy,clamped},"big_map":{...}}`; when SIFT cannot locate a mostly unexplored/starry-fog view the `hint` dead-reckoning is used; invalid parameters 400, missing assets 503 |

**Client skills** (also gated by `LUMINE_UI_TOOLS=1` / `LUMINE_UI_DRY_RUN`):

| Tool | Arguments | Behaviour / result |
| --- | --- | --- |
| `map.position` | none (optional `near_radius`) | Captures a main-UI frame, calls `/map/position` (retries once after 0.5s), returns `当前位置：(x, y)，最近传送点：七天神像-冰（至冬·古兽冰原·凝露镇）（距离 N）`; failure → `error="position_not_found"`; injects no input |
| `map.travel` | `target` (area/anchor name, or with `x,y`), `kind`/`classes` (`statue`/`waypoint`/`domain`/`meeting`), `region`, `max_drags`(18, cap 40), `travel_ratio`(0.90), `click_ratio`(0.33), `verify_radius`(200), `verify`(true), `adjust_zoom`(true) | E.g. “传送到凝露镇的七天神像”: resolves the target via `/map/points` (miss → `target_not_in_map_points`, no input) → opens the big map (closing bag/menu/panel overlays first) → closed-loop wheel zoom to the widest travel view (live slider max ≈ 0.86) → loops `/map/plan_route`: drags as planned until the target is centred (when SIFT fails over starry fog it sends the client dead-reckoning `hint`, pan efficiency 0.81), then zooms in to 0.33 so pins render → fine-adjusts at click zoom to ~36×32 px and clicks the anchor → OCRs the right-hand panel and checks title/breadcrumb (mismatch → closes panel, `panel_mismatch`, never clicks 传送) → clicks OCR 传送 or the `go_teleport` template → waits until the map closes → verifies the landing with `/map/position` against the anchor's `tran_x/tran_y` within `verify_radius`, returning `verified/position/distance/verify_reason`. Unexplored target region (no panel after click) → `target_region_unexplored`. Every step is recorded in `data.steps` |
| `map.teleport` (enhanced) | same as stage 1 | The visible-pin flow is unchanged; after success, when the sidecar exposes map capabilities, it additionally verifies the landing via the minimap fix and adds `verified/position/distance/verify_reason` plus “位置校验通过/未通过（原因）” to the summary; when no visible candidate matches it falls back to `map.travel` (`data.fallback_from="target_not_found_in_view"`, result `tool` stays `map.teleport`); without map capabilities the result shape matches stage 1 |

**Live result (klvf-16, 1920×1080)**: `"传送到凝露镇的七天神像"` → `map.teleport{target:"凝露镇", kind:"statue"}` → fallback `map.travel`: starting in 枫丹廷, 6 drags (3 SIFT + 2 dead-reckoning hint over starry fog + 1 SIFT re-lock), zoom to 0.32, 4 fine drags, pin click, panel「七天神像-冰 / 至冬凝露镇」matched and 传送 clicked; landing verified at `(7839.8, 7592.6)`, 1.0 unit from the anchor, 46.6s total. `/map/position` on the main-UI frame reported `(4497.2, 3635.5)` in 枫丹廷 (12 inliers, 12.7 from the nearest waypoint), matching the frame.

**Current limits**: Teyvat surface map only (no Chasm/Enkanomiya underground layers or special teleports); unexplored starry-fog areas have no SIFT features, so long pans rely on the 0.81 dead-reckoning factor and a large accumulated error fails safely at click time (`target_not_clickable`/`panel_missing`) without confirming a wrong teleport; the slider caps the travel zoom ratio (~0.86 on the live build), so far targets may need many drags (default 18, raise `max_drags` up to 40); a `map.travel` usually takes 30–60s; regions not unlocked in-game end in `target_region_unexplored`; `/map/position` occasionally returns null on the very first frame and callers should retry; map assets and `tp.json` remain under BetterGI's original terms and are not committed.

### F.4 Stage-3 M2: Safety Policy, Stability, Versioning and `ui_eval`

Sidecar v6 and the client add hard safety rules and an offline replay evaluator. The safety rules are enforced inside `UiSkillRuntime`; skill arguments cannot bypass them.

| Env | Default | Meaning |
| --- | --- | --- |
| `LUMINE_UI_REQUIRE_CONFIRM` | `1` | High-impact confirmation switch; `0` disables the confirmation check (probes/evals only) |

**Hard safety rules**
- **High-impact confirmation**: `map.teleport` / `map.travel` really teleport the player and only run when the call source is `intent` (startup instruction routed by `route_instruction`) or `cli` (operator/eval), when the arguments carry `"confirm": true`, or when `LUMINE_UI_DRY_RUN=1`. A model `<ui_call>` without `confirm` returns `error="confirmation_required"` and sends zero input. The prompt now tells the model to pass `"confirm":true` only when the user explicitly asked. Probe `SkillCall`s default to `intent` and keep working.
- **Click whitelist**: every click is checked to be inside the frame (`click_out_of_frame`) and, when the perception plan supplied a bbox, inside that bbox (±2px, `click_not_in_target`). Skills never accept raw pixel coordinates from the model.
- **No blind input on unknown screens**: `ui.return_main` fails immediately with `ui_state_unknown` when `category=="unknown"` (including frames flagged `loading` by `/ui/observe`), instead of pressing ESC; `data.loading` reports whether the frame looked like a loading screen. Known categories (bag/menu/big-map/talk/domain) behave as before.
- **Per-skill action budget** (reset on every skill call): clicks ≤24, key presses ≤24, drags ≤48, wheel events ≤96, cursor moves ≤80; exceeding a cap aborts with `action_budget_exceeded` (the wall-clock cap stays `skill_timeout`, default 120s). Focus loss still aborts immediately with `focus_lost`.
- New error codes: `confirmation_required`, `click_out_of_frame`, `click_not_in_target`, `action_budget_exceeded`, `ui_state_unknown`.

**Stability and verification**
- `/ui/observe` adds `loading` (top level and `ui.loading`): true only when the UI is unclassified and the frame is black/white/flat; the `ui.observe` skill returns `data.loading` and appends “（加载中）” to its summary.
- `UiSkillRuntime.click_and_verify(point, frame_size, ...)` clicks and verifies the frame difference: returns `{ok, changed, reason, diff, click, attempts}` with `reason="ui_not_responding"` when a change was expected but the frame stayed still; `ui_policy.verify_frames(before, after, roi, expect_change)` is reusable directly. The existing `wait_stable` and `map.teleport` retry-after-click logic remain.

**Multi-resolution / versioning**
- Templates, ROIs and anchors scale with frame width relative to `reference_size` (1920×1080); regressions pass at 720p/900p/1080p/1440p/2160p (24 anchors within 8px). Downscaled frames (<0.95× reference) get a +0.004 marker threshold margin, removing one borderline false positive at 720p/900p while leaving 1080p+ unchanged. Panel OCR keywords accept Chinese and English (`Teleport Waypoint`/`Statue of The Seven`/`Domain`, `Teleport`/`Confirm`/`OK`); other languages still rely on template fallback.
- `/health` now reports `assets_version` (e.g. `v1+bgi.0.68.1-alpha.1`), `reference_size` and `assets.version/bettergi_version/assets_version/reference_size` so clients/operators can tell whether the local template assets match.

**Replay evaluator `ui_eval`**

```bash
cd client
python -m lumine2_client.env.ui_eval --suite lumine2_client/env/eval_suites/ui_suite.jsonl --json report.json
```

- Suites are JSONL files or directories of them; each line: `{"name","scenario","skill":{"name","args","source"},"expect":{"ok","error","summary_contains","summary_not_contains","clicks","max_clicks","max_ms","forbid_actions","forbid_clicks","misoperations"}}`. Built-in scenarios: `observe_main`, `return_main_bag`, `unknown_ui_stops`, `teleport_visible_pin`, `teleport_requires_confirm`, `map_position`. The bundled suite has 7 cases (7/7 pass, `misoperations=0`); exit code is 1 on any failed case or misoperation, so it can gate regressions.
- Metrics: success rate, average simulated duration, per-case action sequence and misoperation count (inputs matching `forbid_actions` / `forbid_clicks`, must be 0).

**Current limits**: `ui_eval` replays deterministic scripted fake environments plus the real skill code (not arbitrary recorded live frame streams yet); budgets are built-in defaults; `loading` only recognises blank/dark/bright frames, so complex cutscenes stay `unknown` and skills stop safely there.

### F.5 Daily commission helper (`daily.assist`, stage-3 M4 preview)

- Skills: `daily.assist` (`commission` = commission name, e.g. `龙与山`; optional `anchor_id`, `max_anchor_tries`, `walk_seconds`, `timeout`, `max_turn_px`, `start_wait_seconds`) plus standalone `quest.marker`, `nav.walk{x,y}`, `dialog.auto`. `ui_intent.route_instruction` routes「完成每日委托XXX」straight to `daily.assist`.
- Flow: bounded recovery ladder for unknown screens (OCR menu words → ESC; hidden HUD / climbing → X to drop) → `J` journal OCR, select the commission row and click 追踪目标 (or accept 停止追踪) → `quest.marker` (purple commission marker → world coords → nearest anchors) → `map.travel` per anchor (on the 「标记」 player-pin palette: ESC → zoom in one step → re-project & click; otherwise `pin_panel_blocked` and the next anchor is tried) → `nav.walk` (minimap closed loop, online turn-gain learning with sign flip, detour on obstacles) → `dialog.auto`.
- Safety/budget: `daily.assist` is a high-impact tool (model `<ui_call>` needs `"confirm":true`); budget override click 48 / key 72 / drag 160 / scroll 320 / move 200 / turn 600; skill timeout 420 s; `run.py` stops the run when the first intent skill fails (`LUMINE_UI_STOP_ON_INTENT_FAILURE=0` disables).
- Diagnostics: client log carries `[daily] {"tag": ...}` JSON lines; `LUMINE_UI_DUMP_DIR` receives `diag_*.jpg` snapshots; failed results include `data.action_trace`.
- Error codes: `track_failed`, `quest_marker_not_found`, `map_locate_failed`, `pin_panel_blocked`, `panel_missing`, `walk_blocked`, `walk_timeout`, `walk_position_lost`, `talk_not_started`, `ui_state_unknown`, `action_budget_exceeded`, `click_failed`.
- Notes: player custom pins on an anchor are the most common failure (handled by zoom-retry + anchor fallback); tall terrain (e.g. the giant tree at 悬木人) can still block 2D walking; do not run probes that steal game focus (e.g. `map_probe`) while a client run is in progress.
