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

import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.runtime.tool_checks_cua import CUA_OBSERVATION_LOOP_TOOLS, CUA_SERVER_NAMES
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

EXPLORATORY_SWEEP_TOOLS: frozenset[str] = frozenset({
    "list_dir",
    "find_by_name",
    "grep_search",
    "find_files",
    "list_files",
    "search_files",
})
_EXPLORATORY_SHELL_BINS: frozenset[str] = frozenset({
    "ls", "find", "fd", "fdfind", "rg", "grep", "egrep", "fgrep", "tree", "du", "ag", "ack",
})
STEP_INTERRUPT_THRESHOLD: int = SOFT_CHECKPOINT_STEP_ADVISORY
EXECUTIONER_HORIZON_STEPS: int = SOFT_CHECKPOINT_STEP_ADVISORY
_normalize_role_str = normalize_role_str


MAX_REPEATS = 3
HISTORY_WINDOW = 30
FREQUENCY_WINDOW = 15
MAX_FREQUENCY_REPEATS = 4
MAX_IDEMPOTENT_FREQUENCY_REPEATS = 8
MAX_CUA_OBSERVATION_FREQUENCY_REPEATS = 12
SPEC_WINDOW_MAX_CALLS = 8
SPEC_DIR_PREFIXES = ("/docs/specs/", "docs/specs/", "/.agents/ledger/", ".agents/ledger/")
CYCLE_PERIODS = (2, 3, 4, 5)
MAX_TASK_INSPECTION_CONSECUTIVE = 2
MAX_TASK_INSPECTION_WINDOW_FREQUENCY = 3
TASK_INSPECTION_WINDOW = 10

CODE_EDIT_TOOLS = frozenset({
    "write_file",
    "edit_file",
    "create_file",
    "insert_edit_into_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
})

TEST_VERIFICATION_PATTERNS = (
    r"(?:^|[\s;&|])(?:\./)?agyis\s+test\b",
    r"(?:^|[\s;&|])python3?\s+-m\s+harness(?:\.cli)?\s+test\b",
    r"(?:^|[\s;&|])python3?\s+-m\s+unittest\b",
    r"(?:^|[\s;&|])pytest\b",
    r"(?:^|[\s;&|])cargo\s+test\b",
    r"(?:^|[\s;&|])pnpm(?:\s+--filter\s+\S+)?\s+test\b",
    r"(?:^|[\s;&|])npm\s+test\b",
    r"(?:^|[\s;&|])yarn\s+test\b",
    r"(?:^|[\s;&|])go\s+test\b",
    r"(?:^|[\s;&|])rea\s+(?:verify|verify-reconstruction|test)\b",
    r"(?:^|[\s;&|])python3?\s+-m\s+harness(?:\.cli)?\s+(?:verify|verify-cleanroom)\b",
    r"(?:^|[\s;&|])(?:\./)?agyis\s+verify\b",
)


_NON_FUNCTIONAL_METADATA_KEYS: frozenset[str] = frozenset({
    "toolSummary",
    "description",
    "WaitMsBeforeAsync",
    "timeout",
})


_COMPACT_PRESERVE_MARKERS: tuple[str, ...] = (
    ".system_generated/tasks",
    ".system_generated/logs",
    "/tasks/task-",
)


def _extract_preserved_classification_markers(text: str) -> str:
    """Extracts normalized classification tokens from >max_len args so polling/test checks remain accurate."""
    markers: list[str] = []
    for pat in TEST_VERIFICATION_PATTERNS:
        m = re.search(pat, text)
        if m:
            markers.append(m.group(0).strip())
            break
    m_ct = _CROSSTALK_POLL_RE.search(text)
    if m_ct:
        markers.append(m_ct.group(0).strip())
    for needle in _COMPACT_PRESERVE_MARKERS:
        if needle in text:
            markers.append(needle)
    if text.rstrip().endswith(".log") or ".log" in text:
        markers.append(".log")
    return " ".join(markers)


def _compact_history_args(args: Any, max_len: int = 512) -> Any:
    """Hash and truncate oversized string arguments while preserving classification markers and tail."""
    if isinstance(args, str):
        if len(args) > max_len:
            digest16 = hashlib.sha256(args.encode("utf-8", errors="replace")).hexdigest()[:16]
            markers = _extract_preserved_classification_markers(args)
            tail = args[-128:]
            mid = f"|{markers}|" if markers else ""
            return f"__sha256:{digest16}:{len(args)}:{args[:64]}...{mid}{tail}"
        return args
    if isinstance(args, dict):
        return {k: _compact_history_args(v, max_len=max_len) for k, v in args.items()}
    if isinstance(args, list):
        return [_compact_history_args(item, max_len=max_len) for item in args]
    return args


def _signatures_match(sig1: dict, sig2: dict) -> bool:
    """Helper to check if two tool call signatures are identical after stripping metadata."""
    if sig1.get("name") != sig2.get("name"):
        return False
    a1, a2 = sig1.get("args"), sig2.get("args")
    n1 = {k: v for k, v in a1.items() if k not in _NON_FUNCTIONAL_METADATA_KEYS} if isinstance(a1, dict) else a1
    n2 = {k: v for k, v in a2.items() if k not in _NON_FUNCTIONAL_METADATA_KEYS} if isinstance(a2, dict) else a2
    return n1 == n2


PATH_KEYS = (
    "AbsolutePath",
    "Path",
    "TargetFile",
    "file_path",
    "filePath",
    "target_file",
    "path",
)

COORDINATION_DIRS = (
    "/.agents/teamwork/",
    ".agents/teamwork/",
    "/.agents/ledger/",
    ".agents/ledger/",
)

COORDINATION_BASENAMES = (
    "progress.md",
    "dispatch.md",
    "briefing.md",
    "handoff.md",
    "task.md",
    "obligations.json",
)


def _is_peer_heartbeat(tool_name: str, tool_args: dict) -> bool:
    """
    Exempts read-only inspections of peer heartbeat and coordination files.
    - Exempts files in /.agents/teamwork/ or /.agents/ledger/.
    - Exempts coordination basenames (progress.md, dispatch.md, briefing.md,
      handoff.md, task.md, obligations.json) unless they reside within
      production source directories (harness/, src/, crates/, tests/).
    """
    if tool_name not in ("view_file", "read_file") or not isinstance(tool_args, dict):
        return False

    path = ""
    for key in PATH_KEYS:
        val = tool_args.get(key)
        if isinstance(val, str) and val.strip():
            path = val.strip()
            break

    if not path:
        return False

    norm_path = path.replace("\\", "/")

    if any(coord_dir in norm_path for coord_dir in COORDINATION_DIRS):
        return True

    basename = norm_path.rstrip("/").split("/")[-1].lower()
    if basename in COORDINATION_BASENAMES:
        if re.search(r"(?:^|/)(?:harness|src|crates|tests)/", norm_path):
            return False
        return True

    return False


def _is_cua_readonly_observation(tool_name: str, tool_args: dict) -> bool:
    """Return True if tool_name/tool_args targets a read-only CUA observation loop tool."""
    if tool_name == "call_mcp_tool" and isinstance(tool_args, dict):
        srv = str(tool_args.get("ServerName") or tool_args.get("server_name") or "").strip().lower()
        sub = str(tool_args.get("ToolName") or tool_args.get("tool_name") or "").strip()
        return srv in CUA_SERVER_NAMES and sub in CUA_OBSERVATION_LOOP_TOOLS
    if tool_name.startswith("mcp_"):
        rest = tool_name[4:]
        rest_norm = rest.replace("-", "_").lower()
        for prefix in ("cua_driver_",):
            if rest_norm.startswith(prefix) and len(rest) > len(prefix):
                return rest[len(prefix):] in CUA_OBSERVATION_LOOP_TOOLS
    return False


def _is_spec_file(tool_name: str, tool_args: dict) -> bool:
    """Helper to detect if a tool call is inspecting cleanroom specification or ledger files."""
    if tool_name not in ("view_file", "read_file") or not isinstance(tool_args, dict):
        return False
    path = ""
    for key in PATH_KEYS:
        val = tool_args.get(key)
        if isinstance(val, str) and val.strip():
            path = val.strip()
            break
    norm = path.replace("\\", "/").strip()
    return any(p in norm for p in SPEC_DIR_PREFIXES) or norm.startswith("docs/specs/") or norm.startswith(".agents/ledger/")


def _is_code_edit(sig: dict) -> bool:
    """Helper to check if a tool call is a code edit mutation."""
    return sig.get("name") in CODE_EDIT_TOOLS


def _is_test_verification_command(sig: dict) -> bool:
    """Helper to check if a tool call is a test verification runner invocation."""
    if sig.get("name") != "run_command":
        return False
    args = sig.get("args")
    if not isinstance(args, dict):
        return False
    cmd = str(args.get("CommandLine") or "").strip()
    return any(re.search(pat, cmd) for pat in TEST_VERIFICATION_PATTERNS)


def _is_idempotent_status_command(sig: dict) -> bool:
    """
    Helper to detect idempotent read-only inspection commands:
    ('git status', 'git branch', 'stat', 'pwd').
    """
    if sig.get("name") != "run_command":
        return False
    args = sig.get("args")
    if not isinstance(args, dict):
        return False
    cmd = str(args.get("CommandLine") or "").strip()
    if cmd.startswith("PAGER=cat "):
        cmd = cmd[len("PAGER=cat "):].strip()
    tokens = cmd.split()
    if not tokens:
        return False
    if tokens[0] in ("pwd", "stat"):
        return True
    if len(tokens) >= 2 and tokens[0] == "git" and tokens[1] in ("status", "branch"):
        return True
    return False


def _is_manage_task_status(sig: dict) -> bool:
    """Helper to detect manage_task(Action='status') background task inspections."""
    if sig.get("name") != "manage_task":
        return False
    args = sig.get("args")
    if not isinstance(args, dict):
        return False
    action = str(args.get("Action") or args.get("action") or "").strip().lower()
    return action == "status"


def _is_exploratory_sweep(tool_name: str, tool_args: Any) -> bool:
    """Detects legacy exploratory sweep tools and v2.34+ run_command sweep invocations."""
    if tool_name in EXPLORATORY_SWEEP_TOOLS:
        return True
    if tool_name == "run_command" and isinstance(tool_args, dict):
        cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or "").strip()
        if not cmd:
            return False
        for tok in cmd.split():
            if "=" in tok and not tok.startswith("-"):
                continue
            if tok in ("sudo", "env", "time", "command", "nohup"):
                continue
            if tok.startswith("-"):
                continue
            return tok.split("/")[-1] in _EXPLORATORY_SHELL_BINS
    return False


def _is_task_log_inspection(sig: dict) -> bool:
    """Helper to detect if a tool call is inspecting background task or session logs."""
    name = sig.get("name", "")
    args = sig.get("args")
    if not isinstance(args, dict):
        return False
    if name in ("view_file", "read_file"):
        path = ""
        for key in PATH_KEYS:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                path = val.strip()
                break
        return (
            ".system_generated/tasks" in path
            or ".system_generated/logs" in path
            or "/tasks/task-" in path
        ) and path.endswith(".log")
    if name == "grep_search":
        search_path = str(args.get("SearchPath") or "")
        norm_search = search_path.rstrip("/")
        return (
            ".system_generated/tasks" in search_path
            or ".system_generated/logs" in search_path
            or "/tasks/task-" in search_path
        ) and (
            norm_search.endswith(".log")
            or norm_search.endswith("/tasks")
            or norm_search.endswith("/logs")
        )
    if name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        return (
            ".system_generated/tasks" in cmd
            or ".system_generated/logs" in cmd
            or "/tasks/task-" in cmd
        ) and ".log" in cmd
    return False


_CROSSTALK_POLL_RE = re.compile(
    r"\b(?:ConversationService/(?:GetConversation|ListConversations)"
    r"|LanguageServerService/(?:GetAllCascadeTrajectories|GetCascadeTrajectory)"
    r"|agentapi\s+get-conversation-metadata"
    r"|(?:agyis|psl)\s+crosstalk\s+(?:status|list|inspect))\b"
)


def _is_crosstalk_poll(sig: dict) -> bool:
    """Detects cross-thread ConversationService/LS/crosstalk status polling shell commands."""
    if sig.get("name") not in ("run_command", "execute_command", "bash"):
        return False
    args = sig.get("args")
    if not isinstance(args, dict):
        return False
    cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
    return bool(cmd and _CROSSTALK_POLL_RE.search(cmd))


def _is_background_poll(sig: dict) -> bool:
    """Returns True for background task log inspections, manage_task status, or crosstalk status polls."""
    return _is_task_log_inspection(sig) or _is_manage_task_status(sig) or _is_crosstalk_poll(sig)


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
    if not _is_crosstalk_poll(raw_sig):
        return None
    prior_crosstalk = sum(1 for item in history[-TASK_INSPECTION_WINDOW:] if _is_crosstalk_poll(item))
    _persist_history(conv_id, history, sig, target_dir)
    if prior_crosstalk >= 1:
        adv = (
            f"[AGYIS ANTI-LOOP] Advisory: Cross-thread status polling (GetConversation/ListConversations) "
            f"appeared {prior_crosstalk + 1} times within the recent window. "
            "Avoid tight polling loops; use bounded 'schedule' timers or single-shot 'agyis crosstalk status'."
        )
        emit_stderr_diagnostic(adv)
        enqueue_pending_advisory(
            conv_id,
            adv,
            user_markdown="> **Agyis Anti-Loop Notice**: Repeated `GetConversation`/`ListConversations` polling detected; prefer bounded `schedule` timers or single-shot `agyis crosstalk status`.",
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
    if is_idempotent:
        max_freq = MAX_IDEMPOTENT_FREQUENCY_REPEATS
        frequency_exceeded = freq_count > max_freq
    elif is_cua_obs:
        max_freq = MAX_CUA_OBSERVATION_FREQUENCY_REPEATS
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

