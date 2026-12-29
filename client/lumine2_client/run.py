"""Real-time evaluation: send a fresh frame once the reply and action are complete."""

from collections import deque
from dataclasses import dataclass
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import os
from pathlib import Path
import time

from lumine2_client.step_log import StepLogger
from lumine2_client.cli import run_evaluation


RETRY_BACKOFF_SECONDS = 0.25
MAX_RETRY_BACKOFF_SECONDS = 2.0
INVALID_ACTION_RESET_THRESHOLD = 5
MAX_INPUT_HANDOFF_SECONDS = 0.500
MIN_HANDOFF_HOLD_SLICES = 3


@dataclass(frozen=True)
class ObservationWindow:
    captured_at: float
    expires_at: float
    focus_generation: int

    def discard_reason(self, game):
        focused, generation, _ = game.focus_state()
        if not focused or generation != self.focus_generation:
            return "game_focus_changed"
        if time.monotonic() >= self.expires_at:
            return "observation_expired"
        return None


@dataclass
class RetryBackoff:
    delay: float = 0.0
    deadline: float = 0.0

    def defer(self):
        self.delay = min(max(RETRY_BACKOFF_SECONDS, self.delay * 2), MAX_RETRY_BACKOFF_SECONDS)
        self.deadline = time.perf_counter() + self.delay
        return self.delay

    def reset(self):
        self.delay = self.deadline = 0.0

    def remaining(self):
        return max(0.0, self.deadline - time.perf_counter())


def _execute_batch(game, action, timing, window, release_keys, hold_keys, successor=None,
                   ui_click=None):
    from lumine2_client.env.game_env import GameFocusLost
    def successor_ready():
        timing["action_slices_finished_monotonic"] = time.perf_counter()
        if successor is None:
            return False
        next_response, next_window = successor
        if not next_response.done():
            # A late batch can extend a deliberate hold, but cannot repeat a
            # click, wheel event, mouse delta, or an unapproved key.
            continuing = game.active_keys & (hold_keys - release_keys)
            if len(action) < MIN_HANDOFF_HOLD_SLICES:
                continuing.clear()
            for _, keys in action[-MIN_HANDOFF_HOLD_SLICES:]:
                continuing.intersection_update(keys)
            game._release_keys(game.active_keys - continuing)
            if not continuing:
                return False
            started = time.monotonic()
            deadline = min(started + MAX_INPUT_HANDOFF_SECONDS, next_window.expires_at)
            try:
                while True:
                    game._check_realtime_input()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    if next_response.done():
                        break
                    wait((next_response,), timeout=min(0.005, remaining))
            finally:
                timing["action_input_grace_ms"] = (time.monotonic() - started) * 1000
        if next_response.cancelled() or next_response.exception() is not None:
            return False
        _, next_action, record = next_response.result()
        if (not next_action or "error" in record or record.get("action_refresh_required")
                or next_window.discard_reason(game)):
            return False
        game._release_keys(game.active_keys.difference(next_action[0][1]))
        return bool(game.active_keys)

    reason = window.discard_reason(game)
    if reason:
        game._execute_no_op_action()
        timing["discard_reason"] = reason
        return False
    timing.update(action_started_at_unix=time.time(), action_started_monotonic=time.perf_counter(),
                  action_frame_age_ms=(time.monotonic() - window.captured_at) * 1000)
    if ui_click:
        click_started = time.perf_counter()
        # The executor payload carries the OCR reference frame; the step-log
        # record (``ui_click["record"]``) must still receive the click outcome.
        target_info = ui_click["record"] if "record" in ui_click else ui_click
        try:
            info = game.ui_click(ui_click["point"], frame_size=tuple(ui_click["frame_size"]),
                                 bbox=ui_click.get("bbox"), reference=ui_click.get("reference"))
            ui_click["click"] = target_info["click"] = info
            if isinstance(info, dict) and info.get("skipped"):
                print(f"[ui_click] skipped ({info.get('reason')}): target region changed "
                      f"since the OCR frame", flush=True)
        except GameFocusLost:
            raise
        except Exception as exc:
            # A failed UI click must not drop the rest of the batch; the
            # model's relative action was suppressed, so just log the error.
            ui_click["click_error"] = target_info["click_error"] = f"{type(exc).__name__}: {exc}"
        finally:
            elapsed = round((time.perf_counter() - click_started) * 1000, 1)
            ui_click["click_ms"] = target_info["click_ms"] = elapsed
    try:
        game.step(action, keep_inputs=successor_ready, focus_generation=window.focus_generation)
    finally:
        timing.update(action_finished_at_unix=time.time(), action_finished_monotonic=time.perf_counter())
        timing["action_target_duration_ms"] = len(action) * game.action_duration * 1000
        slices_finished = timing.get("action_slices_finished_monotonic", timing["action_finished_monotonic"])
        timing["action_overrun_ms"] = max(0, (
            slices_finished - timing["action_started_monotonic"]
        ) * 1000 - timing["action_target_duration_ms"])
    return True


def _resolve_look_with_model(model_client, frame, candidates, target):
    """Tool round trip: send numbered candidate icons to the model for a choice."""
    from lumine2_client.env.ui_icons import (
        UI_LOOK_CHOICE_PROMPT, UI_LOOK_SYSTEM_PROMPT, annotate_candidates, parse_icon_choice,
    )

    image = annotate_candidates(frame, candidates)
    prompt = UI_LOOK_CHOICE_PROMPT.format(count=len(candidates), target=target or "图标")
    messages = [
        {"role": "system", "content": UI_LOOK_SYSTEM_PROMPT},
        {"role": "user", "content": [{"type": "image_url", "image_url": image},
                                     {"type": "text", "text": prompt}]},
    ]
    reply = model_client.complete(messages, plain_chat=True)
    index = parse_icon_choice(reply or "", len(candidates))
    return {"index": index, "reply": (reply or "")[:200]}


def _resolve_ui_thought(thought_text, frame, items, model_client, look_model):
    """Resolve <ui_click> (OCR text) and <ui_look> (icons) directives in one thought."""
    from lumine2_client.env.ui_targeting import parse_ui_directives, resolve_text_click

    frame_size = (frame.shape[1], frame.shape[0])
    directives = parse_ui_directives(thought_text)
    need_click = any(d.kind == "click" for d in directives)
    need_look = any(d.kind == "look" for d in directives)
    plan, info = None, {}
    if need_click:
        plan, info = resolve_text_click(thought_text, items, frame_size)
    if plan is None and need_look:
        from lumine2_client.env.ui_icons import IconCandidate, plan_from_candidate, resolve_icon_click

        look_plan, look_info = resolve_icon_click(thought_text, frame, items)
        if look_plan is None and look_info.get("candidates") and look_model:
            target = next((d.target for d in directives if d.kind == "look"), "")
            try:
                choice = _resolve_look_with_model(model_client, frame, look_info["candidates"], target)
            except Exception as exc:
                look_info["look_error"] = f"{type(exc).__name__}: {exc}"
            else:
                look_info["look_choice"] = choice
                index = choice.get("index")
                if index:
                    chosen = look_info["candidates"][index - 1]
                    candidate = IconCandidate(int(chosen["index"]), chosen["kind"], chosen["label"],
                                              tuple(chosen["bbox"]), float(chosen["score"]))
                    look_plan = plan_from_candidate(target, candidate, frame_size,
                                                    source=f"model_choice:{index}")
        if need_click and info:
            merged = dict(info)
            merged["look"] = look_info
            info = merged
        else:
            info = look_info
        plan = plan if plan is not None else look_plan
    return plan, info


def _resolve_remote_ui(ui_remote, directives, frame):
    """Server-side perception tool call: frame + directives -> (plan, info)."""
    from lumine2_client.env.ui_remote import plan_from_locate_response

    response = ui_remote.locate(frame, [directive.as_dict() for directive in directives])
    return plan_from_locate_response(response, directives)


def run_loop(game, model_client, args, fout, *, system_prompt, overlay_log=None):
    """Run inference and actions on the game capture prepared by the CLI."""
    from lumine2_client.env.game_env import GameFocusLost
    from lumine2_client.model.action_protocol import parse_output
    from lumine2_client.model.inference import infer_action, error_details, process_frame, cancelled_record

    ui_enabled = False
    ui_look_model = False
    ui_remote = None
    ui_tools = False
    ui_dry_run = False
    intent_stop_on_failure = True
    intent_retry_count = 1
    skill_runtime = None
    ui_route = None
    parse_ui_calls = None
    format_tool_message = None
    try:
        from lumine2_client.env.ui_targeting import (
            RapidOcrEngine, UI_CLICK_PROMPT_SECTION, parse_ui_directives,
            resolve_text_click, suppress_pointer_action, ui_click_enabled, ui_look_model_enabled,
        )
        from lumine2_client.env.ui_remote import RemoteUiClient, remote_ui_service_url
        ui_enabled = ui_click_enabled()
        ui_look_model = ui_look_model_enabled()
    except Exception as exc:  # optional OCR dependency missing/broken
        print(f"[ui_click] disabled: {type(exc).__name__}: {exc}", flush=True)
    service_url = remote_ui_service_url() if ui_enabled else None
    if service_url:
        try:
            ui_remote = RemoteUiClient(service_url)
        except Exception as exc:
            print(f"[ui_click] remote perception unavailable: {type(exc).__name__}: {exc}", flush=True)
    ui_engine = RapidOcrEngine() if (ui_enabled and ui_remote is None) else None
    ui_frames = {}
    if ui_enabled:
        if ui_engine is not None:
            import threading
            # Load OCR models in the background so the first click directive
            # does not pay a multi-second cold-start cost (cli.py prewarms too).
            threading.Thread(target=ui_engine.warmup, name="ui-ocr-warmup", daemon=True).start()
        mode = f"server {service_url}" if ui_remote is not None else "local OCR"
        print(f"[ui_click] perception mode: {mode}", flush=True)
        system_prompt = system_prompt + UI_CLICK_PROMPT_SECTION

    # Client-side UI skills (LUMINE_UI_TOOLS=1) require the sidecar's stage-1
    # endpoints.  An older sidecar without them only disables skills; the
    # existing /ui/locate click path keeps working.
    if ui_remote is not None:
        try:
            from lumine2_client.env.ui_intent import (
                UI_TOOL_PROMPT_SECTION, intent_error_retryable, intent_retries,
                route_instruction, stop_on_intent_failure, ui_dry_run_enabled, ui_tools_enabled,
            )
            from lumine2_client.env.ui_remote import missing_capabilities
            from lumine2_client.env.ui_skills import UiSkillRuntime, format_tool_message as _tool_message
            from lumine2_client.env.ui_targeting import parse_ui_calls as _parse_ui_calls
            if ui_tools_enabled():
                try:
                    health = ui_remote.health()
                except Exception as exc:
                    health = None
                    print(f"[ui_tools] disabled: sidecar health check failed: "
                          f"{type(exc).__name__}: {exc}", flush=True)
                if health is not None:
                    missing = missing_capabilities(health)
                    if missing:
                        print(f"[ui_tools] disabled: sidecar lacks {', '.join(missing)}; "
                              f"falling back to /ui/locate only", flush=True)
                    else:
                        ui_tools = True
                        ui_dry_run = ui_dry_run_enabled()
                        skill_runtime = UiSkillRuntime(
                            game, ui_remote, dry_run=ui_dry_run,
                            logger=lambda message: print(message, flush=True))
                        ui_route = route_instruction
                        intent_stop_on_failure = stop_on_intent_failure()
                        intent_retry_count = intent_retries()
                        parse_ui_calls = _parse_ui_calls
                        format_tool_message = _tool_message
                        system_prompt = system_prompt + UI_TOOL_PROMPT_SECTION
                        print(f"[ui_tools] enabled dry_run={ui_dry_run}", flush=True)
        except Exception as exc:  # optional skills must never block legacy UI clicks
            print(f"[ui_tools] disabled: {type(exc).__name__}: {exc}", flush=True)

    instruction = args.instruction

    inference_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="general-game-inference")
    action_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="general-game-action")
    logger = StepLogger(fout)
    pending = pending_window = executing = queued = None
    active_record = None
    active_timing = {}
    records = deque()
    observations = {}
    requests = 0
    fresh_from = 0
    after_frame_id = None
    action_interrupted = False
    refresh_pending = False
    invalid_actions = 0
    recovery_record = None
    retry = RetryBackoff()
    pending_tool_text = None
    pending_tool_meta = None
    pending_skills = []
    started = time.perf_counter()

    def record_skill_result(call, result):
        """Append every executed UI skill's full result next to the step log.

        The monitor/analysis then still has the step list (drag points, click
        point, panel OCR) even when the run stops right after the skill.
        """
        try:
            base = getattr(args, "execution_data_path", None)
            if not base:
                return
            path = Path(str(base) + ".skills.jsonl")
            record = {
                "wall_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "name": call.name, "args": dict(call.args or {}),
                "source": call.source, "result": result.as_dict(),
            }
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 - diagnostics must never break the run
            pass
        try:
            dump_dir = os.environ.get("LUMINE_UI_DUMP_DIR")
            if dump_dir and not result.ok and skill_runtime is not None:
                Path(dump_dir).mkdir(parents=True, exist_ok=True)
                import cv2
                frame = skill_runtime.capture()
                if frame is not None:
                    cv2.imwrite(str(Path(dump_dir) / f"skill_{call.name.replace('.', '_')}_fail.jpg"), frame)
        except Exception:  # noqa: BLE001
            pass

    def flush_records():
        # Preserve observation order for history/video readers, including an
        # inference error received before the preceding action finishes.
        while records and records[0]["action_status"] not in {"queued", "executing"}:
            if records[0].get("context_recovery_status") in {"pending", "retrying"}:
                break
            record = records[0]
            action_index = (record["observation_index"]
                            if "action_started_elapsed_ms" in record else None)
            step = record["observation_index"] + 1
            logger.submit(record, step, action_index)
            if overlay_log is not None:
                overlay_log.add_step(step, record)
            records.popleft()

    def submit_observation():
        nonlocal requests, fresh_from, after_frame_id, action_interrupted, refresh_pending
        nonlocal pending_tool_text, pending_tool_meta
        game._check_stop()
        obs, metadata = game.observe(after_frame_id=after_frame_id)
        captured = metadata["observation_captured_monotonic"]
        window = ObservationWindow(captured, captured + game.max_frame_age_seconds,
                                   metadata["observation_focus_generation"])
        if metadata.get("focus_resumed"):
            fresh_from = requests
        observations[requests] = dict(metadata, request_queued_at_unix=time.time(), instruction=instruction,
                                      previous_action_interrupted=action_interrupted)
        tool_text = pending_tool_text
        tool_meta = pending_tool_meta
        pending_tool_text = pending_tool_meta = None
        if tool_meta is not None:
            observations[requests]["ui_skill"] = tool_meta
        if ui_enabled:
            ui_frames[requests] = obs
        options = {"previous_action_interrupted": action_interrupted}
        if tool_text:
            options["user_text"] = tool_text
        elif refresh_pending:
            options["refresh_action"] = True
        future = inference_executor.submit(
            infer_action, model_client, obs,
            instruction, {"role": "system", "content": system_prompt},
            requests, process_frame, parse_output,
            **options,
        )
        after_frame_id = None
        action_interrupted = False
        refresh_pending = False
        requests += 1
        return future, window

    def mark_interrupted(record):
        nonlocal after_frame_id, action_interrupted
        frame_id = record["observation_frame_id"]
        after_frame_id = frame_id if after_frame_id is None else max(after_frame_id, frame_id)
        action_interrupted = True

    def discard_action(record, reason):
        nonlocal refresh_pending
        record.update(action_status="discarded", discard_reason=reason)
        mark_interrupted(record)
        refresh_pending |= bool(record.get("action_refresh_required") or record.get("refresh_action"))

    def discard_reason(record, window):
        return window.discard_reason(game) or (
            "action_sequence_interrupted" if record["observation_index"] < fresh_from else None)

    def collect_action():
        try:
            if not executing.result():
                discard_action(active_record, active_timing["discard_reason"])
                return False
        except GameFocusLost as exc:
            active_record.update(action_status="interrupted", action_error=str(exc))
            mark_interrupted(active_record)
            return False
        except BaseException as exc:
            active_record.update(action_status="interrupted",
                                 action_error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            active_record.update(active_timing)
            if "action_started_monotonic" in active_timing:
                active_record["action_started_elapsed_ms"] = (active_timing["action_started_monotonic"] - started) * 1000
            if "action_finished_monotonic" in active_timing:
                active_record["action_finished_elapsed_ms"] = (active_timing["action_finished_monotonic"] - started) * 1000
        active_record.update(action_status="executed",
                             action_completed_at_unix=active_timing["action_finished_at_unix"],
                             action_completed_elapsed_ms=active_record["action_finished_elapsed_ms"])
        return True

    def collect_response(future):
        thought, action, record = future.result()
        received_at = record.get("response_received_monotonic")
        if received_at is None:
            received_at = record["inference_finished_monotonic"]
        record.update(observations.pop(record["observation_index"], {}))
        record.update(
            response_elapsed_ms=(received_at - started) * 1000,
            action_status="inference_error" if "error" in record else "empty_action",
            has_input=any(any(delta) or keys for delta, keys in action),
        )
        records.append(record)
        if overlay_log is not None:
            overlay_log.add_thought(record["observation_index"] + 1, thought)
        return thought, action, record

    try:
        # Route an obvious startup menu instruction (e.g. 传送到地中之盐) to a
        # deterministic skill before the first model request; its result is
        # attached to that request as the authoritative <tool_result>.
        abort_message = None
        initial_call = ui_route(instruction) if (ui_tools and ui_route is not None and instruction) else None
        if initial_call is not None and skill_runtime is not None:
            result = skill_runtime.run(initial_call)
            for _ in range(intent_retry_count):
                if result.ok or not intent_error_retryable(result.error):
                    break
                print(f"[ui_skill] {initial_call.name} failed ({result.error}): {result.summary}; "
                      f"retrying in 2s", flush=True)
                time.sleep(2.0)
                result = skill_runtime.run(initial_call)
            record_skill_result(initial_call, result)
            pending_tool_text = format_tool_message(result)
            pending_tool_meta = {"name": initial_call.name, "args": dict(initial_call.args or {}),
                                 "source": "intent", "result": result.as_dict()}
            refresh_pending = False
            action_interrupted = False
            if skill_runtime.last_frame_id is not None:
                after_frame_id = skill_runtime.last_frame_id
            if not result.ok and intent_stop_on_failure:
                # Do not hand the game to the model's raw mouse/keyboard loop
                # after an instruction-routed skill failed: on the 00:22 live
                # run it wandered off and offered Statue-of-Seven rewards on
                # its own.  Stop with the structured error instead.
                abort_message = (
                    f"首轮意图技能 {initial_call.name} 执行失败（{result.error}）: {result.summary}。"
                    f"已按安全策略停止本轮，不会让模型自由接管；请修复后重试"
                    f"（设环境变量 LUMINE_UI_STOP_ON_INTENT_FAILURE=0 可关闭该保护）。")
                print(f"[ui_skill] {abort_message}", flush=True)

        if abort_message is None:
            pending, pending_window = submit_observation()
        while abort_message is None:
            # Pump foreground transitions even when no batch currently owns the input.
            game.focus_state()
            logger.check()
            if executing is not None and executing.done():
                if not collect_action():
                    fresh_from = requests
                executing = None
                active_record = None

            if pending is not None and pending.done():
                _, action, record = collect_response(pending)
                pending = None
                ui_plan = None
                ui_frame = ui_frames.pop(record["observation_index"], None) if ui_enabled else None
                tool_call = None
                if ui_tools and "error" not in record and parse_ui_calls is not None:
                    calls = parse_ui_calls(record.get("thought") or "")
                    if calls:
                        tool_call = calls[0]
                        record["ui_skill_calls"] = [call.as_dict() for call in calls]
                if (ui_enabled and tool_call is None and ui_frame is not None and "error" not in record
                        and action and not record.get("action_refresh_required")):
                    thought_text = record.get("thought") or ""
                    directives = parse_ui_directives(thought_text)
                    if any(d.kind in ("click", "look") for d in directives):
                        ui_started = time.perf_counter()
                        if ui_remote is not None:
                            # Tool call executed by the server-side perception
                            # service: frame + thought directives -> plan.
                            try:
                                plan, info = _resolve_remote_ui(ui_remote, directives, ui_frame)
                            except Exception as exc:
                                plan, info = None, {
                                    "mode": "server",
                                    "reason": f"remote_error: {type(exc).__name__}: {exc}",
                                    "directives": [d.as_dict() for d in directives],
                                }
                            ui_seconds = time.perf_counter() - ui_started
                            info.setdefault("mode", "server")
                            info["ui_ms"] = round(ui_seconds * 1000, 1)
                        else:
                            try:
                                items = ui_engine.recognize(ui_frame)
                                ocr_error = None
                            except Exception as exc:
                                items = []
                                ocr_error = f"{type(exc).__name__}: {exc}"
                            ocr_seconds = time.perf_counter() - ui_started
                            try:
                                plan, info = _resolve_ui_thought(
                                    thought_text, ui_frame, items, model_client, ui_look_model)
                            except Exception as exc:
                                plan, info = None, {
                                    "reason": f"resolver_error: {type(exc).__name__}: {exc}",
                                    "directives": [d.as_dict() for d in directives],
                                }
                            ui_seconds = time.perf_counter() - ui_started
                            info["ocr_ms"] = round(ocr_seconds * 1000, 1)
                            info["ocr_items"] = len(items)
                            info["ui_ms"] = round(ui_seconds * 1000, 1)
                            if ocr_error:
                                info["ocr_error"] = ocr_error
                        record["ui_click"] = info
                        has_look = any(d.kind == "look" for d in directives)
                        if plan is not None:
                            # Executor payload keeps the OCR frame for a pre-click
                            # freshness check; the logged plan stays JSON-friendly.
                            ui_plan = {"point": plan["point"], "frame_size": plan["frame_size"],
                                       "bbox": plan["bbox"], "reference": ui_frame,
                                       "record": info}
                            info["plan"] = plan
                            action = suppress_pointer_action(action)
                            # The click is grounded on the OCR'd frame and issued
                            # immediately; do not let local OCR/model compute time
                            # eat into the observation freshness budget.
                            if pending_window is not None:
                                pending_window = ObservationWindow(
                                    pending_window.captured_at,
                                    pending_window.expires_at + ui_seconds,
                                    pending_window.focus_generation)
                            if plan.get("kind") == "icon":
                                print(f"[ui_look] target={plan['target']!r} -> {plan['source']} "
                                      f"{plan['text']!r} at {plan['point']} "
                                      f"(score {plan['score']}, {info['ui_ms']:.0f}ms)", flush=True)
                            else:
                                print(f"[ui_click] target={plan['target']!r} -> OCR {plan['text']!r} "
                                      f"at {plan['point']} (score {plan['score']}, {info['ui_ms']:.0f}ms)",
                                      flush=True)
                        else:
                            info.pop("plan", None)
                            reason = info.get("reason") or (info.get("look") or {}).get("reason")
                            tag = "ui_look" if has_look else "ui_click"
                            print(f"[{tag}] fallback ({reason}): "
                                  f"thought={thought_text[:80]!r}", flush=True)
                # A failed request must not insert a timed six-frame empty action.
                if tool_call is not None:
                    # The thought asked for a deterministic UI skill.  Drop this
                    # model action (not queued, not executed), do NOT request an
                    # action-only refresh, and run the skill once inputs are idle.
                    record.update(action_status="discarded", discard_reason="ui_skill_call")
                    pending_skills.append(tool_call)
                    print(f"[ui_skill] queued tool call {tool_call.name} "
                          f"args={tool_call.args} from {tool_call.source}", flush=True)
                elif "error" not in record and action:
                    invalid_actions = 0
                    retry.reset()
                    reason = ("refresh_after_reasoning" if record.get("action_refresh_required")
                              else discard_reason(record, pending_window))
                    if reason:
                        discard_action(record, reason)
                        if executing is None:
                            game._execute_no_op_action()
                    else:
                        record["action_status"] = "queued"
                        queued = (action, record, pending_window, ui_plan)
                else:
                    action_interrupted |= record["previous_action_interrupted"]
                    refresh_pending |= bool(record.get("refresh_action"))
                    invalid_output = ("error" not in record or
                                      (record.get("error_phase") == "parse"
                                       and record.get("retryable", False)))
                    # Retry recoverable failures until stopped or the request
                    # limit is reached; permanent errors still fail fast.
                    if not record.get("retryable", True):
                        raise RuntimeError(f"Inference stopped for a non-retryable error: "
                                           f"{record.get('error', 'Model returned no action frames')}")
                    if invalid_output:
                        invalid_actions += 1
                        record["consecutive_invalid_actions"] = invalid_actions
                        if invalid_actions >= INVALID_ACTION_RESET_THRESHOLD:
                            recovery_record = record
                            record.update(context_recovery_status="pending",
                                          context_recovery_attempts=[])
                    record["retry_delay_seconds"] = retry.defer()
                    failure_kind = "invalid model action" if invalid_output else "inference request failed"
                    print(f"Observation {record['observation_index']}: {failure_kind}; "
                          f"discarding and retrying in {retry.delay:g}s: "
                          f"{record.get('error', 'Model returned no action frames')}", flush=True)
                pending_window = None

            if pending is None and executing is None:
                if pending_skills and skill_runtime is not None:
                    # Both workers are idle: safe to own the input for a skill.
                    call = pending_skills.pop(0)
                    result = skill_runtime.run(call)
                    record_skill_result(call, result)
                    pending_tool_text = format_tool_message(result)
                    pending_tool_meta = {"name": call.name, "args": dict(call.args or {}),
                                         "source": call.source, "result": result.as_dict()}
                    # A skill round must never trigger an action-only refresh:
                    # the model needs to think about the <tool_result> next.
                    refresh_pending = False
                    action_interrupted = False
                    if skill_runtime.last_frame_id is not None:
                        after_frame_id = max(after_frame_id or 0, skill_runtime.last_frame_id)
                if queued is not None:
                    _, record, window, _ = queued
                    reason = discard_reason(record, window)
                    if reason:
                        discard_action(record, reason)
                        game._execute_no_op_action()
                        queued = None
                # An early reply waits for the current batch to finish. A late
                # reply ends the idle wait immediately. In both cases sample
                # NOW, before dispatching the returned action, not at reply
                # arrival or batch completion if the other is still pending.
                if (args.max_steps == 0 or requests < args.max_steps) and retry.remaining() == 0:
                    if recovery_record is not None:
                        # Both workers are idle; no request or action can race
                        # the server reset. Capture a new frame only afterwards.
                        game._execute_no_op_action()
                        attempt = {"started_at_unix": time.time()}
                        recovery_record["context_recovery_attempts"].append(attempt)
                        print("Repeated invalid actions; clearing model history and KV cache.", flush=True)
                        try:
                            model_client.reset_context()
                        except Exception as exc:
                            details = error_details(exc, "request")
                            attempt.update(error=str(exc), **details)
                            recovery_record["context_recovery_status"] = (
                                "retrying" if details["retryable"] else "failed")
                            if not details["retryable"]:
                                raise
                            retry.defer()
                            print(f"Model context reset failed; retrying in {retry.delay:g}s: {exc}", flush=True)
                        else:
                            recovery_record["context_recovery_status"] = "completed"
                            recovery_record = None
                            invalid_actions = 0
                            instruction = args.instruction
                            retry.reset()
                            print("Model context reset; capturing a new frame and continuing.", flush=True)
                        finally:
                            attempt["finished_at_unix"] = time.time()
                    if recovery_record is None:
                        pending, pending_window = submit_observation()

            if executing is None and queued is not None:
                action, record, window, ui_plan = queued
                queued = None
                game._check_stop()
                active_record = record
                active_timing = {}
                executing = action_executor.submit(
                    _execute_batch, game, action, active_timing, window,
                    args.handoff_release_keys, args.handoff_hold_keys,
                    (pending, pending_window) if pending is not None else None,
                    ui_click=ui_plan)
                active_record["action_status"] = "executing"

            flush_records()
            futures = [future for future in (pending, executing) if future is not None]
            if futures:
                # Future completion wakes this immediately; the timeout only
                # bounds stop checks while both workers are still busy.
                wait(futures, timeout=0.02, return_when=FIRST_COMPLETED)
            elif args.max_steps and requests >= args.max_steps:
                break
            else:
                # Only consecutive inference failures take this backoff path.
                # A normal late response still hands off immediately.
                game._wait(min(0.02, retry.remaining()))
        if abort_message is not None:
            print(f"[ui_skill] stopped: {abort_message}", flush=True)
            raise SystemExit(2)
    finally:
        if recovery_record is not None and recovery_record.get("context_recovery_status") in {"pending", "retrying"}:
            recovery_record["context_recovery_status"] = "cancelled"
        # Both workers share this event. Never release keys on the coordinator
        # while the action worker can still press them.
        game.stop_event.set()
        if pending is not None:
            pending.cancel()
        action_executor.shutdown(wait=True, cancel_futures=True)
        if active_record is not None and active_record["action_status"] == "executing":
            # Stop can race with a successfully completed batch. Read its real
            # outcome after the input worker has drained instead of guessing.
            try:
                collect_action()
            except BaseException:
                pass  # Status/error are logged; preserve the original exit.
        try:
            try:
                game._execute_no_op_action()
            finally:
                inference_executor.shutdown(wait=True, cancel_futures=True)
                if pending is not None and not pending.cancelled() and pending.exception() is None:
                    # Retain an already-completed late reply without executing it.
                    _, action, record = collect_response(pending)
                    if action and "error" not in record:
                        record["action_status"] = "discarded"
                elif pending is not None:
                    # An interrupted HTTP wait is still a requested step. Keep
                    # its identity and known times without inventing a reply.
                    index = requests - 1
                    record = cancelled_record(
                        model_client, index, observations.pop(index, {}),
                        cancelled=pending.cancelled())
                    records.append(record)
                for record in records:
                    if record["action_status"] == "queued":
                        record["action_status"] = "discarded"
                flush_records()
        finally:
            logger.close()


def main(argv=None):
    run_evaluation(run_loop, argv)


if __name__ == "__main__":
    main()
