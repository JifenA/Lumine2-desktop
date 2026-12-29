"""Command line, prompt loading, and startup for the evaluation loop."""

import argparse
import os
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from lumine2_client.config import CONFIG_PATH, apply_config
from lumine2_client.env.game_windows import WindowTarget
from lumine2_client.env.stop_hotkey import StopController
from lumine2_client.model.action_protocol import DEFAULT_STEP_MS, NUM_CHUNK, STEP_MS_RANGE, step_timing
from lumine2_client.model.interruptible import InterruptibleModel
from lumine2_client.paths import PROMPT_ROOT


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Manually open a game and run real-time evaluation. Press Ctrl+F12 to stop.")
    parser.add_argument("--instruction",
                        help="Task instruction; overrides games.<game>.instruction and "
                             "default_instruction in config.json")
    target_options = parser.add_mutually_exclusive_group()
    target_options.add_argument("--process-name",
                        help="Running game executable name, e.g. GTA5.exe (used to identify the game window); "
                             "overrides games.<game>.process_name in config.json")
    target_options.add_argument("--window-target", type=WindowTarget.parse, metavar="HWND:PID",
                                help="Capture and control this exact game window and owning process")
    parser.add_argument("--game", help="Prompt name in prompts/games/; omit to choose interactively")
    parser.add_argument("--start-delay", type=float, default=5,
                        help="Seconds before focusing/controlling the game (default: %(default)s)")
    capture_options = parser.add_mutually_exclusive_group()
    capture_options.add_argument("--monitor-index", type=int,
                                 help="Capture an entire display by its 1-based index (default: capture the game window)")
    capture_options.add_argument("--log-overlay", action="store_true",
                                 help="Show recent client output over the game while capturing only the game window")
    parser.add_argument("--max-steps", type=int, default=0, help="0 runs until Ctrl+F12")
    parser.add_argument("--execution-data-path", type=Path)
    parser.add_argument("--config", type=Path,
                        help=f"JSON config file (default: {CONFIG_PATH.name} in the client directory)")
    args = parser.parse_args(argv)
    if args.process_name is not None:
        args.process_name = args.process_name.strip()
        if not args.process_name:
            parser.error("--process-name must not be empty")
    if args.instruction is not None and not args.instruction.strip():
        parser.error("--instruction must not be empty")
    if not 0 <= args.start_delay < float("inf"):
        parser.error("--start-delay must be finite and >= 0")
    if (args.monitor_index is not None and args.monitor_index < 1) or args.max_steps < 0:
        parser.error("--monitor-index must be >= 1 and --max-steps must be >= 0")
    if args.window_target is not None and args.monitor_index is not None:
        parser.error("--window-target captures the selected window and cannot be used with --monitor-index")
    return args


# prompts/games/<game>.txt holds everything up to the mode section and is shared by
# both modes; prompts/modes/<mode>[.en].txt supplies the mode-specific ending.
# Games whose name ends in "_en" (or "-en") use the English mode endings.
GAME_ROOT = PROMPT_ROOT / "games"
MODE_ROOT = PROMPT_ROOT / "modes"


def prompt_language(game):
    """Prompt language: "en" for games named "*_en" (or "*-en"), otherwise "zh"."""
    return "en" if game.endswith(("_en", "-en")) else "zh"


def list_games():
    """Prompt names in prompts/games/, which are also the game names in config.json."""
    return sorted((path.stem for path in GAME_ROOT.glob("*.txt")), key=str.casefold)


def select_game(args, games):
    """Resolve --game, or ask for it, before connecting to the model server."""
    if not games:
        raise ValueError(f"No game prompts found in {GAME_ROOT}")
    if args.game is None:
        print(f"Select a game prompt ({GAME_ROOT}):", flush=True)
        for index, game in enumerate(games, 1):
            print(f"  {index}. {game}")
        while True:
            try:
                choice = input("Enter a game number or full game name: ").strip()
            except EOFError as exc:
                raise ValueError("Cannot choose interactively; pass --game with a prompt name.") from exc
            if choice in games:
                args.game = choice
                break
            if choice.isdecimal() and 1 <= int(choice) <= len(games):
                args.game = games[int(choice) - 1]
                break
            print("Invalid choice; enter a number or full game name from the list.", flush=True)
    if args.game not in games:
        raise ValueError(f"No prompt for game {args.game!r}; omit --game to list and choose one.")
    return args.game


def load_prompt(game, mode):
    """Join the shared game prompt with the ending for the server-selected mode."""
    game_path = GAME_ROOT / f"{game}.txt"
    suffix = "" if prompt_language(game) == "zh" else f".{prompt_language(game)}"
    mode_path = MODE_ROOT / f"{mode}{suffix}.txt"
    body = game_path.read_text(encoding="utf-8-sig").rstrip()
    if not body:
        raise ValueError(f"Empty system prompt: {game_path}")
    ending = mode_path.read_text(encoding="utf-8-sig").strip()
    print(f"Using game prompt ({mode} mode): {game_path} + {mode_path.name}", flush=True)
    return body + "\n\n" + ending


def apply_step_timing(prompt, step_ms):
    """Rewrite the prompt's 200 ms / 33 ms timing contract for a custom step."""
    if step_ms == DEFAULT_STEP_MS:
        return prompt
    slice_ms = round(step_ms / NUM_CHUNK, 1)
    slice_text = str(int(slice_ms)) if slice_ms == int(slice_ms) else f"{slice_ms:g}"
    for old, new in (("200ms", f"{step_ms}ms"), ("200 ms", f"{step_ms} ms"),
                     ("33ms", f"{slice_text}ms"), ("33 ms", f"{slice_text} ms")):
        prompt = prompt.replace(old, new)
    return prompt


STEP_MS_ENV = "LUMINE_STEP_MS"


def prewarm_ui_ocr():
    """Start loading the UI-click OCR models during the start countdown.

    Best effort: a missing optional OCR dependency only disables the UI-click
    path, it must never stop the evaluation client from starting.
    """
    try:
        from lumine2_client.env import ui_targeting as ui
    except Exception as exc:  # pragma: no cover - depends on environment
        print(f"[ui_click] OCR unavailable: {type(exc).__name__}: {exc}", flush=True)
        return None
    if not ui.ui_click_enabled():
        return None
    try:
        from lumine2_client.env.ui_remote import remote_ui_service_url
    except Exception:
        remote_ui_service_url = None
    if remote_ui_service_url is not None and remote_ui_service_url():
        # Server-side perception service: nothing to load on the game PC.
        return None
    import threading

    thread = threading.Thread(target=ui.warmup_ocr_engine, name="ui-ocr-warmup", daemon=True)
    thread.start()
    return thread


def ui_tool_switches(environ=None):
    """Read the UI skill switches (LUMINE_UI_TOOLS / LUMINE_UI_DRY_RUN).

    LUMINE_UI_TOOLS=0 (default) keeps the legacy click path unchanged; a
    missing sidecar URL degrades to legacy mode with a warning instead of
    stopping the client.
    """
    try:
        from lumine2_client.env.ui_intent import ui_dry_run_enabled, ui_tools_enabled
        from lumine2_client.env.ui_remote import remote_ui_service_url
    except Exception:
        return {"enabled": False, "dry_run": False, "url": None, "degraded": False}
    enabled = ui_tools_enabled(environ)
    url = remote_ui_service_url(environ)
    return {"enabled": enabled, "dry_run": ui_dry_run_enabled(environ), "url": url,
            "degraded": bool(enabled and not url)}


def resolve_step_ms(server_config, environ=None):
    """Return the step duration: LUMINE_STEP_MS overrides /health step_ms."""
    env = os.environ if environ is None else environ
    raw = env.get(STEP_MS_ENV, "").strip()
    if not raw:
        return server_config.get("step_ms", DEFAULT_STEP_MS)
    try:
        step_ms = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{STEP_MS_ENV} must be an integer between "
                           f"{STEP_MS_RANGE[0]} and {STEP_MS_RANGE[1]} ms, got {raw!r}") from exc
    if not STEP_MS_RANGE[0] <= step_ms <= STEP_MS_RANGE[1]:
        raise RuntimeError(f"{STEP_MS_ENV} must be an integer between "
                           f"{STEP_MS_RANGE[0]} and {STEP_MS_RANGE[1]} ms, got {step_ms}")
    server_step_ms = server_config.get("step_ms", DEFAULT_STEP_MS)
    if step_ms != server_step_ms:
        print(f"Step duration override: {STEP_MS_ENV}={step_ms} ms "
              f"(server reports {server_step_ms} ms)", flush=True)
    return step_ms


def build_system_prompt(template, instruction, history_rounds=None):
    """Fill the runtime placeholders of a complete system prompt template."""
    if "<instruction>" not in template:
        raise ValueError("System prompt template is missing the <instruction> placeholder")
    if "<history_rounds>" in template:
        if history_rounds is None:
            raise ValueError("Template contains <history_rounds>, but the server did not report reasoning_history_rounds")
        template = template.replace("<history_rounds>", str(history_rounds))
    return template.replace("<instruction>", instruction)


def run_evaluation(run_loop, argv=None):
    args = parse_args(argv)
    games = list_games()
    select_game(args, games)
    if args.game in ("other", "other_en") and args.window_target is None:
        raise ValueError("Select a game window or supply --window-target HWND:PID for the Other game profile")
    apply_config(args, games)
    print(f"Instruction: {args.instruction}", flush=True)
    switches = ui_tool_switches()
    if switches["enabled"] and switches["degraded"]:
        print("[ui_tools] LUMINE_UI_TOOLS=1 but LUMINE_UI_URL is unset/disabled; "
              "UI skills will stay off (legacy mode).", flush=True)
    elif switches["enabled"]:
        print(f"[ui_tools] requested (url={switches['url']}, "
              f"dry_run={int(switches['dry_run'])})", flush=True)
    print(f"Keys released at batch handoff: {', '.join(sorted(args.handoff_release_keys)) or '(none)'}", flush=True)
    from lumine2_client.env.game_env import GeneralGameEnv
    from lumine2_client.env.log_overlay import game_log_overlay
    from lumine2_client.model.client import make_model_client
    save_path = args.execution_data_path or Path(
        f"execution_data/general_game_async_{datetime.now():%Y%m%d_%H%M%S_%f}.jsonl"
    )
    save_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Execution log: {save_path.resolve()}", flush=True)
    print("Press Ctrl+F12 to stop at any time (Ctrl+C also works).", flush=True)
    try:
        with StopController() as stop, make_model_client() as client:
            # Start loading the UI-click OCR models before the server check and
            # countdown so the first click directive is not delayed.
            prewarm_ui_ocr()
            server_config = stop.call(client.check_server_config, log_path=save_path)
            step_ms = resolve_step_ms(server_config)
            try:
                obs_fps, action_fps, slice_ms = step_timing(step_ms)
            except ValueError as exc:
                raise RuntimeError(f"Invalid server step_ms {step_ms!r}: {exc}") from exc
            print(f"Step duration: {step_ms} ms ({NUM_CHUNK} slices of {slice_ms:g} ms)", flush=True)
            prompt = apply_step_timing(load_prompt(args.game, client.mode), step_ms)
            system_prompt = build_system_prompt(
                prompt, args.instruction, server_config.get("reasoning_history_rounds"))
            model = InterruptibleModel(client, stop)
            # Reset before the countdown so server setup cannot consume switch time.
            model.reset()
            if args.window_target is not None:
                print(f"Model ready; focusing the selected game window in {args.start_delay:g}s.", flush=True)
            elif args.process_name:
                print(f"Model ready; focusing game process {args.process_name} in {args.start_delay:g}s.", flush=True)
            else:
                print(f"Model ready; switch to the open game within {args.start_delay:g}s.", flush=True)
            stop.wait(args.start_delay)
            game = GeneralGameEnv(obs_fps=obs_fps, action_fps=action_fps,
                                  monitor_index=args.monitor_index, stop_event=stop.event,
                                  process_name=args.process_name, window_target=args.window_target)
            try:
                with save_path.open("a", encoding="utf-8") as fout:
                    model.reset()
                    game.reset()
                    # The overlay needs the HWND selected by game.reset().
                    overlay = game_log_overlay(game) if args.log_overlay else nullcontext()
                    with overlay as overlay_log:
                        run_loop(game, model, args, fout, system_prompt=system_prompt, overlay_log=overlay_log)
            finally:
                game.close()
    except KeyboardInterrupt:
        print("Stopped. Model-controlled keys and mouse buttons released.", flush=True)
