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
    _is_background_poll,
    _is_code_edit,
    _is_crosstalk_poll,
    _is_cua_readonly_observation,
    _is_exploratory_sweep,
    _is_idempotent_status_command,
    _is_manage_task_status,
    _is_peer_heartbeat,
    _is_spec_file,
    _is_swarm_readonly_observation,
    _is_task_log_inspection,
    _is_test_verification_command,
    _signatures_match,
)
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.wire_compat import (
    PRE_TOOL_WIRE_KEYS,
    emit_stderr_diagnostic,
    enqueue_pending_advisory,
    strip_wire_keys,
)
from harness.trajectory.health import (
    CONTEXT_WINDOW_TOKENS,
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    SOFT_CHECKPOINT_STEP_ADVISORY,
    extract_payload_context_window,
    get_scaled_step_horizon,
    normalize_role_str,
)
from harness.trajectory.sqlite_reader import (
    read_db_trajectory_state,
    resolve_checkpoint_invocation_count,
    resolve_checkpoint_step_count,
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
SPEC_WINDOW_MAX_CALLS = 8
CYCLE_PERIODS = (2, 3, 4, 5)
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


def _maybe_emit_horizon_sweep_advisory(
    tool_name: str,
    tool_args: dict,
    norm_role: str,
    effective_step: int | None,
    payload: dict | None,
    conv_id: str,
    target_dir: Path,
) -> None:
    """Emits a soft checkpoint horizon advisory for deep-execution exploratory sweeps."""
    if not _is_exploratory_sweep(tool_name, tool_args):
        return
    if norm_role != ROLE_DEEP_EXECUTION or effective_step is None or effective_step < 40:
        return
    max_ctx = extract_payload_context_window(payload)
    if max_ctx is None and conv_id and conv_id != "default":
        db_metrics = read_db_trajectory_state(conv_id)
        max_ctx = db_metrics.max_context_tokens if db_metrics else CONTEXT_WINDOW_TOKENS
    horizon = get_scaled_step_horizon(max_ctx)
    if effective_step >= horizon:
        advisory_msg = (
            f"[CHECKPOINT HORIZON: {effective_step}/{horizon} STEPS] "
            "Extended checkpoint window reached — prefer targeted symbol lookups over broad sweeps."
        )
        emit_stderr_diagnostic(advisory_msg)
        enqueue_pending_advisory(conv_id, advisory_msg, state_dir=target_dir)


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
            f"[AGYIS ANTI-LOOP] Advisory: Cross-thread status polling ({sub_label}) "
            f"appeared {prior_same + 1} times within the recent window with unchanged arguments. "
            "Avoid tight polling loops; use bounded 'schedule' timers or single-shot 'agyis crosstalk status'."
        )
        emit_stderr_diagnostic(adv)
        enqueue_pending_advisory(
            conv_id,
            adv,
            user_markdown=f"> **Agyis Anti-Loop Notice**: Repeated `{sub_label}` polling detected; prefer bounded `schedule` timers or single-shot `agyis crosstalk status`.",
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
    """Enforces strict rate limiting on background task log and status polling."""
    if not (_is_task_log_inspection(raw_sig) or _is_manage_task_status(raw_sig)):
        return None
    consecutive_inspections = 0
    for prev in reversed(history):
        if _is_task_log_inspection(prev) or _is_manage_task_status(prev):
            consecutive_inspections += 1
        else:
            break
    if consecutive_inspections >= MAX_TASK_INSPECTION_CONSECUTIVE:
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS ANTI-LOOP] Intercepted {consecutive_inspections + 1} consecutive background task inspections. "
                "Never poll background task logs ('tail', 'cat', 'view_file' on .system_generated/tasks/ or .system_generated/logs/ or manage_task 'status') "
                "for progress updates. Stop calling tools and await reactive wakeup."
            ),
        }

    window_tasks = (history + [sig])[-TASK_INSPECTION_WINDOW:]
    freq_tasks = sum(1 for item in window_tasks if (_is_task_log_inspection(item) or _is_manage_task_status(item)))
    if freq_tasks >= MAX_TASK_INSPECTION_WINDOW_FREQUENCY:
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS ANTI-LOOP] Background task inspection appeared {freq_tasks} times "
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


def _build_repeat_denial_reason(tool_name: str, repeats: int) -> str:
    """Builds a tool-specific recovery guidance message for consecutive exact-repeat denials."""
    norm = (tool_name or "").strip().lower()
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
        f"of '{tool_name}'. {guidance}"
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
    is_spec = _is_spec_file(tool_name, tool_args)
    norm_tool = (tool_name or "").strip().lower()
    if is_idempotent:
        effective_max_repeats = MAX_IDEMPOTENT_FREQUENCY_REPEATS
    elif norm_tool in ("edit_file", "read_file") and max_repeats == MAX_REPEATS and not is_spec:
        effective_max_repeats = 2
    else:
        effective_max_repeats = max_repeats

    if repeats >= effective_max_repeats:
        return {
            "decision": "deny",
            "reason": _build_repeat_denial_reason(tool_name, repeats),
        }

    window_seq = (history + [sig])[-FREQUENCY_WINDOW:]
    freq_count = sum(1 for item in window_seq if _signatures_match(item, sig))
    is_cua_obs = _is_cua_readonly_observation(tool_name, tool_args)
    is_swarm_obs = _is_swarm_readonly_observation(tool_name, tool_args)
    if is_idempotent:
        max_freq = MAX_IDEMPOTENT_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_cua_obs:
        max_freq = MAX_CUA_OBSERVATION_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_swarm_obs:
        max_freq = MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_spec:
        max_freq = SPEC_WINDOW_MAX_CALLS
        frequency_exceeded = freq_count > max_freq
    else:
        max_freq = MAX_FREQUENCY_REPEATS
        frequency_exceeded = freq_count >= max_freq

    if frequency_exceeded:
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS ANTI-LOOP] Tool signature '{tool_name}' appeared {freq_count} times "
                f"within a sliding window of {len(window_seq)} calls (threshold is {max_freq}). "
                "Denying execution to prevent thrashing loop. Refine arguments or pursue an alternative strategy."
            ),
        }
    return None


def _evaluate_cyclic_pattern(sig: dict, history: list[dict]) -> dict | None:
    """Detects N-gram cyclic tool execution patterns (periods 2..5)."""
    full_seq = history + [sig]
    for p in CYCLE_PERIODS:
        if len(full_seq) < 2 * p:
            continue
        cycle1 = full_seq[-2 * p : -p]
        cycle2 = full_seq[-p :]
        if all(_signatures_match(cycle2[0], item) for item in cycle2):
            continue
        if all(_is_idempotent_status_command(item) for item in cycle2):
            continue
        if all(_signatures_match(cycle1[i], cycle2[i]) for i in range(p)):
            cycle_names = " -> ".join(item.get("name", "unknown") for item in cycle2)
            return {
                "decision": "deny",
                "reason": (
                    f"[AGYIS ANTI-LOOP] Intercepted cyclic tool execution pattern of period {p} "
                    f"({cycle_names}) repeating >= 2 consecutive cycles. "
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
    effective_step = resolve_checkpoint_invocation_count(payload, conv_id=conv_id, explicit_step=step_count)
    target_dir = state_dir or get_state_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS ANTI-LOOP] Warning: Failed creating state dir '{target_dir}': {exc}\n")

    resolved_role, exact_agent = resolve_hook_role_and_agent(
        payload,
        role=role,
        conv_id=conv_id,
        state_dir=state_dir,
    )
    norm_role = _normalize_role_str(resolved_role or exact_agent)
    _maybe_emit_horizon_sweep_advisory(tool_name, tool_args, norm_role, effective_step, payload, conv_id, target_dir)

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

