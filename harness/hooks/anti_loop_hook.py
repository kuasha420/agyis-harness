#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: PreToolUse Anti-Loop Hook

Intercepts consecutive redundant tool calls to prevent agent thrashing loops
(such as repeated view_file or grep_search calls).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

from harness.hooks.anti_loop_classifiers import (  # noqa: F401 - re-exported for test contracts
    CODE_EDIT_TOOLS,
    COORDINATION_BASENAMES,
    COORDINATION_DIRS,
    EXPLORATORY_SWEEP_TOOLS,
    MCP_READONLY_EXACT_TOOLS,
    MCP_READONLY_PREFIXES,
    PATH_KEYS,
    SPEC_DIR_PREFIXES,
    SWARM_OBSERVATION_TOOLS,
    SWARM_READONLY_ACTIONS,
    TEST_VERIFICATION_PATTERNS,
    _COMPACT_PRESERVE_MARKERS,
    _CROSSTALK_POLL_RE,
    _EXPLORATORY_SHELL_BINS,
    _NON_FUNCTIONAL_METADATA_KEYS,
    _compact_history_args,
    _extract_crosstalk_poll_key,
    _extract_preserved_classification_markers,
    _extract_task_log_id,
    _format_tool_label,
    _is_background_poll,
    _is_code_edit,
    _is_crosstalk_poll,
    _is_cua_readonly_observation,
    _is_exploratory_sweep,
    _is_idempotent_status_command,
    _is_manage_task_status,
    _is_mcp_readonly_observation,
    _is_peer_heartbeat,
    _is_readonly_observation_item,
    _is_regent_readonly_observation,
    _is_spec_file,
    _is_swarm_readonly_observation,
    _is_task_log_inspection,
    _is_test_verification_command,
    _mcp_signature_key,
    _signatures_match,
)
from harness.hooks.wire_compat import (
    PRE_TOOL_WIRE_KEYS,
    emit_stderr_diagnostic,
    enqueue_pending_advisory,
    strip_wire_keys,
)
from harness.trajectory.health import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    SOFT_CHECKPOINT_STEP_ADVISORY,
    normalize_role_str,
)
from harness.utils.state import get_state_dir, load_history, save_history

STEP_INTERRUPT_THRESHOLD: int = SOFT_CHECKPOINT_STEP_ADVISORY
EXECUTIONER_HORIZON_STEPS: int = SOFT_CHECKPOINT_STEP_ADVISORY
_normalize_role_str = normalize_role_str

MAX_REPEATS = 3
HISTORY_WINDOW = 30
FREQUENCY_WINDOW = 15
MAX_FREQUENCY_REPEATS = 4
MAX_IDEMPOTENT_FREQUENCY_REPEATS = 8
MAX_CUA_OBSERVATION_FREQUENCY_REPEATS = 12
MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS = 10
MAX_REGENT_OBSERVATION_FREQUENCY_REPEATS = 16
SPEC_WINDOW_MAX_CALLS = 8
CYCLE_PERIODS = (2, 3, 4, 5)
OBSERVATION_CYCLE_MIN_REPEATS = 4
MAX_TASK_INSPECTION_CONSECUTIVE = 2
MAX_TASK_INSPECTION_WINDOW_FREQUENCY = 3
TASK_INSPECTION_WINDOW = 10


def _persist_history(conv_id: str, history: list[dict], sig: dict, target_dir: Path) -> None:
    """Appends signature to bounded history window and persists atomically."""
    updated = (history + [sig])[-HISTORY_WINDOW:]
    try:
        save_history(conv_id, updated, target_dir=target_dir)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS ANTI-LOOP] Warning: Failed saving history: {exc}\n")


def _evaluate_crosstalk_poll(
    raw_sig: dict,
    sig: dict,
    history: list[dict],
    conv_id: str,
    target_dir: Path,
) -> dict | None:
    """Handles advisory-only crosstalk polling notice (Decision D6 — never hard-deny)."""
    poll_key = _extract_crosstalk_poll_key(raw_sig)
    if poll_key is None:
        return None
    prior_same = sum(
        1 for item in history[-TASK_INSPECTION_WINDOW:]
        if _extract_crosstalk_poll_key(item) == poll_key
    )
    _persist_history(conv_id, history, sig, target_dir)
    min_prior = 2 if poll_key[0].startswith("crosstalk:") else 1
    if prior_same >= min_prior:
        sub_label = (
            poll_key[0].replace(":", " ")
            if poll_key[0].startswith("crosstalk:")
            else "GetConversation/ListConversations"
        )
        adv = (
            f"[AGYIS:LOOP kind=crosstalk_poll target={sub_label} count={prior_same + 1} "
            "action=use_schedule_or_single_shot]"
        )
        emit_stderr_diagnostic(f"[AGYIS ANTI-LOOP] {adv}")
        enqueue_pending_advisory(
            conv_id,
            adv,
            user_markdown=f"> **Agyis Anti-Loop Notice**: Repeated `{sub_label}` polling; prefer `schedule` or single-shot `agyis crosstalk status`.",
            state_dir=target_dir,
        )
        return {"decision": "allow", "reason": adv}
    return {"decision": "allow"}


def _evaluate_background_poll(
    raw_sig: dict,
    sig: dict,
    history: list[dict],
    conv_id: str,
    target_dir: Path,
) -> dict | None:
    """Enforces strict rate limiting on background task log and status polling (scoped per task_id when extractable)."""
    if not (_is_task_log_inspection(raw_sig) or _is_manage_task_status(raw_sig)):
        return None
    cur_task_id = _extract_task_log_id(raw_sig)

    def _matches_task_scope(item: dict) -> bool:
        if not (_is_task_log_inspection(item) or _is_manage_task_status(item)):
            return False
        if cur_task_id is None:
            return True
        prev_id = _extract_task_log_id(item)
        # Directory-level unscoped polls (prev_id is None) still count against inspections.
        if prev_id is None:
            return True
        return prev_id == cur_task_id

    consecutive_inspections = 0
    for prev in reversed(history):
        if _matches_task_scope(prev):
            consecutive_inspections += 1
        else:
            break
    if consecutive_inspections >= MAX_TASK_INSPECTION_CONSECUTIVE:
        scope_note = f" on '{cur_task_id}'" if cur_task_id else ""
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS ANTI-LOOP] Intercepted {consecutive_inspections + 1} consecutive background task inspections{scope_note}. "
                "Never poll background task logs ('tail', 'cat', 'view_file' on .system_generated/tasks/ or .system_generated/logs/ or manage_task 'status') "
                "for progress updates. Stop calling tools and await reactive wakeup."
            ),
        }

    window_tasks = (history + [sig])[-TASK_INSPECTION_WINDOW:]
    freq_tasks = sum(1 for item in window_tasks if _matches_task_scope(item))
    if freq_tasks >= MAX_TASK_INSPECTION_WINDOW_FREQUENCY:
        scope_note = f" for '{cur_task_id}'" if cur_task_id else ""
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS ANTI-LOOP] Background task inspection{scope_note} appeared {freq_tasks} times "
                f"within sliding window of {len(window_tasks)} calls. "
                "Never poll background task logs or status. Stop calling tools and await reactive wakeup."
            ),
        }

    if _is_manage_task_status(raw_sig):
        _persist_history(conv_id, history, sig, target_dir)
        return {
            "decision": "allow",
            "reason": "Advisory: Background tasks notify reactively upon exit. Avoid polling status to conserve steps.",
        }
    return None


def _build_repeat_denial_reason(tool_name: str, repeats: int, tool_args: dict | None = None) -> str:
    """Builds a tool-specific recovery guidance message for consecutive exact-repeat denials."""
    norm = (tool_name or "").strip().lower()
    label = _format_tool_label(tool_name, tool_args)
    if norm == "edit_file":
        guidance = (
            "Re-read the target lines first, verify exact whitespace and indentation in Target, "
            "or consolidate changes into Edits/write_file."
        )
    elif norm == "read_file":
        guidance = (
            "Advance StartLine/EndLine/ByteOffset to paginate further, "
            "or use grep_search/rg to locate the exact symbol instead of re-reading the same slice."
        )
    elif norm == "run_command":
        guidance = (
            "Inspect prior command stderr/exit status, narrow flags or arguments, "
            "or switch to an alternative diagnostic approach."
        )
    elif norm in SWARM_OBSERVATION_TOOLS:
        guidance = (
            "Advance the 'since' sequence cursor after reading messages, "
            "or park with swarm_wait instead of polling identical board arguments."
        )
    else:
        guidance = "Refine arguments, inspect prior outputs, or pursue an alternative strategy."
    return (
        f"[AGYIS ANTI-LOOP] Intercepted {repeats + 1} identical consecutive executions "
        f"of '{label}'. {guidance}"
    )


def _evaluate_repeat_and_frequency(
    tool_name: str,
    tool_args: dict,
    raw_sig: dict,
    sig: dict,
    history: list[dict],
    max_repeats: int,
) -> dict | None:
    """Checks consecutive exact-repeat and rolling sliding-window frequency thresholds."""
    repeats = 0
    for prev in reversed(history):
        if _signatures_match(prev, sig):
            repeats += 1
        else:
            break

    is_idempotent = _is_idempotent_status_command(raw_sig)
    is_regent_obs = _is_regent_readonly_observation(tool_name, tool_args)
    is_regent_wakeup_freq = (
        not is_regent_obs
        and (tool_name or "").strip().lower() in ("schedule", "update_focus")
        and any(
            _is_regent_readonly_observation(
                str(item.get("name") or ""),
                item.get("args") if isinstance(item.get("args"), dict) else {},
            )
            for item in history[-FREQUENCY_WINDOW:]
        )
    )
    is_spec = _is_spec_file(tool_name, tool_args)
    norm_tool = (tool_name or "").strip().lower()
    if is_idempotent:
        effective_max_repeats = MAX_IDEMPOTENT_FREQUENCY_REPEATS
    elif is_regent_obs:
        effective_max_repeats = MAX_REGENT_OBSERVATION_FREQUENCY_REPEATS
    elif norm_tool in ("edit_file", "read_file") and max_repeats == MAX_REPEATS and not is_spec:
        effective_max_repeats = 2
    else:
        effective_max_repeats = max_repeats

    if repeats >= effective_max_repeats:
        return {
            "decision": "deny",
            "reason": _build_repeat_denial_reason(tool_name, repeats, tool_args=tool_args),
        }

    window_seq = (history + [sig])[-FREQUENCY_WINDOW:]
    freq_count = sum(1 for item in window_seq if _signatures_match(item, sig))
    is_cua_obs = _is_cua_readonly_observation(tool_name, tool_args)
    is_swarm_obs = _is_swarm_readonly_observation(tool_name, tool_args)
    is_mcp_obs = _is_mcp_readonly_observation(tool_name, tool_args)
    if is_idempotent:
        max_freq = MAX_IDEMPOTENT_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_regent_obs or is_regent_wakeup_freq:
        max_freq = MAX_REGENT_OBSERVATION_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_cua_obs:
        max_freq = MAX_CUA_OBSERVATION_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_swarm_obs or is_mcp_obs:
        max_freq = MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_spec:
        max_freq = SPEC_WINDOW_MAX_CALLS
        frequency_exceeded = freq_count > max_freq
    else:
        max_freq = MAX_FREQUENCY_REPEATS
        frequency_exceeded = freq_count >= max_freq

    if frequency_exceeded:
        label = _format_tool_label(tool_name, tool_args)
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS ANTI-LOOP] Tool signature '{label}' appeared {freq_count} times "
                f"within a sliding window of {len(window_seq)} calls (threshold is {max_freq}). "
                "Denying execution to prevent thrashing loop. Refine arguments or pursue an alternative strategy."
            ),
        }
    return None


def _is_regent_wakeup_step(item: dict) -> bool:
    """Returns True for steps in the canonical Regent wakeup cycle."""
    name = str(item.get("name") or "").strip().lower()
    if name in ("schedule", "update_focus"):
        return True
    args = item.get("args")
    return _is_regent_readonly_observation(name, args if isinstance(args, dict) else {})


def _evaluate_cyclic_pattern(sig: dict, history: list[dict]) -> dict | None:
    """Detects N-gram cyclic tool execution patterns (periods 2..5)."""
    full_seq = history + [sig]
    for p in CYCLE_PERIODS:
        if len(full_seq) < 2 * p:
            continue
        cycle_tail = full_seq[-p:]
        if all(_signatures_match(cycle_tail[0], item) for item in cycle_tail):
            continue
        if all(_is_idempotent_status_command(item) for item in cycle_tail):
            continue
        # Exempt canonical swarm wakeup loop (swarm_wait <-> read_board);
        # consecutive identical read_board(since=N) remains strictly denied.
        if p == 2:
            cycle_pair = {str(item.get("name") or "").strip().lower() for item in cycle_tail}
            if cycle_pair == {"swarm_wait", "read_board"}:
                continue
        # Exempt canonical Regent wakeup cycle ({regent readonly obs, schedule, update_focus}).
        if all(_is_regent_wakeup_step(item) for item in cycle_tail) and any(
            _is_regent_readonly_observation(
                str(item.get("name") or ""),
                item.get("args") if isinstance(item.get("args"), dict) else {},
            )
            for item in cycle_tail
        ):
            continue
        min_cycles = (
            OBSERVATION_CYCLE_MIN_REPEATS
            if all(_is_readonly_observation_item(item) for item in cycle_tail)
            else 2
        )
        if len(full_seq) < min_cycles * p:
            continue
        if all(
            all(_signatures_match(full_seq[-c * p + i], cycle_tail[i]) for i in range(p))
            for c in range(2, min_cycles + 1)
        ):
            cycle_names = " -> ".join(
                _format_tool_label(str(item.get("name") or "unknown"), item.get("args"))
                for item in cycle_tail
            )
            return {
                "decision": "deny",
                "reason": (
                    f"[AGYIS ANTI-LOOP] Intercepted cyclic tool execution pattern of period {p} "
                    f"({cycle_names}) repeating >= {min_cycles} consecutive cycles. "
                    "Break the cycle by altering parameters, inspecting past outputs, or changing approach."
                ),
            }
    return None


def check_anti_loop(
    tool_name: str,
    tool_args: dict,
    conv_id: str = "default",
    state_dir: Path | None = None,
    max_repeats: int = MAX_REPEATS,
    step_count: int | None = None,
    role: str | None = None,
    payload: dict | None = None,
) -> dict:
    """
    Evaluates a tool call against recent history for the given conversation ID:
    1. Consecutive repeat check (denies on >= max_repeats consecutive identical calls; 2 for edit_file/read_file).
    2. Rolling frequency-window check (denies if identical signature appears >= 4 times within sliding window of 15 calls).
    3. N-gram cyclic pattern check (denies if repeating sequences of length P in [2, 5] repeat >= 2 consecutive cycles).
    """
    _ = (step_count, role, payload)
    target_dir = state_dir or get_state_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS ANTI-LOOP] Warning: Failed creating state dir '{target_dir}': {exc}\n")

    history = load_history(conv_id, target_dir=target_dir)
    raw_sig = {"name": tool_name, "args": tool_args}
    sig = {"name": tool_name, "args": _compact_history_args(tool_args)}

    if _is_peer_heartbeat(tool_name, tool_args):
        _persist_history(conv_id, history, sig, target_dir)
        return {"decision": "allow"}

    if _is_code_edit(raw_sig):
        history = [item for item in history if not _is_test_verification_command(item)]

    for evaluator in (
        lambda: _evaluate_crosstalk_poll(raw_sig, sig, history, conv_id, target_dir),
        lambda: _evaluate_background_poll(raw_sig, sig, history, conv_id, target_dir),
        lambda: _evaluate_repeat_and_frequency(tool_name, tool_args, raw_sig, sig, history, max_repeats),
        lambda: _evaluate_cyclic_pattern(sig, history),
    ):
        verdict = evaluator()
        if verdict is not None:
            return verdict

    _persist_history(conv_id, history, sig, target_dir)
    return {"decision": "allow"}


def evaluate_tool_call(
    tool_name: str,
    tool_args: dict,
    conv_id: str = "default",
    state_dir: Path | None = None,
    max_repeats: int = MAX_REPEATS,
    step_count: int | None = None,
    role: str | None = None,
    payload: dict | None = None,
) -> dict:
    """Evaluates a tool call against anti-loop and compulsory convergence invariants."""
    return check_anti_loop(
        tool_name=tool_name,
        tool_args=tool_args,
        conv_id=conv_id,
        state_dir=state_dir,
        max_repeats=max_repeats,
        step_count=step_count,
        role=role,
        payload=payload,
    )


def handle_pre_tool_use(payload: dict, state_dir: Path | None = None) -> dict:
    """Handles PreToolUse hook payload, evaluating anti-loop and horizon convergence policies."""
    if not isinstance(payload, dict):
        return {"decision": "allow"}
    conv_id = payload.get("conversationId") or payload.get("conversation_id") or "default"
    tool_call = payload.get("toolCall") or {}
    tool_name = tool_call.get("name") or payload.get("tool_name") or ""
    tool_args = tool_call.get("args") or payload.get("tool_args") or {}

    return check_anti_loop(
        tool_name=tool_name,
        tool_args=tool_args,
        conv_id=conv_id,
        state_dir=state_dir,
        payload=payload,
    )


def main() -> None:
    try:
        raw_stdin = sys.stdin.read()
        if not raw_stdin.strip():
            print(json.dumps({"decision": "allow"}))
            return
        payload = json.loads(raw_stdin)
        if not isinstance(payload, dict):
            print(json.dumps({"decision": "allow"}))
            return
    except Exception as exc:
        # Default allow if input cannot be read
        sys.stderr.write(f"[AGYIS ANTI-LOOP] Warning: Failed parsing stdin payload: {exc}\n")
        print(json.dumps({"decision": "allow"}))
        return

    result = handle_pre_tool_use(payload)
    print(json.dumps(strip_wire_keys(result, allowed_keys=PRE_TOOL_WIRE_KEYS)))


if __name__ == "__main__":
    main()

