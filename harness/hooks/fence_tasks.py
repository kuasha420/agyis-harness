# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Background Task Tracking, Shell Mutation & PostToolUse Handlers for Completion Fence Hook (ADR-022).
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Optional

from harness.hooks.fence_classifiers import (
    CODE_MUTATION_TOOLS,
    classify_test_tier,
    extract_exit_code,
    is_mutation_test_command,
    is_test_command,
)
from harness.hooks.fence_state import (
    clear_spec_dirty,
    get_brain_dir,
    load_state,
    record_edit,
    record_verification,
    save_state,
)
from harness.hooks.fence_tasks_sync import (  # noqa: F401 - re-exported for test/hook contracts
    _EXIT_CODE_RE,
    _MAX_PROCESSED_TASK_IDS,
    _apply_transcript_command_outcome,
    _extract_shell_mutation_targets,
    _find_shell_mutation_target,
    _is_step_after_dirtied,
    _parse_iso_timestamp,
    _resolve_transcript_path,
    _unwrap_arg_str,
    check_background_task_detachment,
    check_command_verification,
    sync_transcript_test_evidence,
)
from harness.trajectory.transcript_reader import load_transcript_steps


def resolve_turn_id(
    payload: Optional[dict] = None,
    conv_id: str = "default",
    brain_dir: Path | str | None = None,
    cwd: Path | str | None = None,
    turn_id: Optional[str] = None,
) -> Optional[str]:
    """
    Resolves turn identifier from explicit turnId/turn_id, falling back to a
    synthetic turn boundary from transcriptPath (latest USER_INPUT or non-SDK
    SYSTEM_MESSAGE step index) or payload invocationNum when turnId is omitted.
    """
    if turn_id is not None and str(turn_id).strip():
        return str(turn_id).strip()
    if isinstance(payload, dict):
        explicit = payload.get("turnId") or payload.get("turn_id")
        if explicit is not None and str(explicit).strip():
            return str(explicit).strip()

    t_path = _resolve_transcript_path(conv_id, payload=payload, brain_dir=brain_dir, cwd=cwd)
    if t_path is not None:
        steps, _, _ = load_transcript_steps(t_path)
        latest_boundary_idx: Optional[int] = None
        for list_idx, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            s_type = str(step.get("type") or "").strip().upper()
            s_source = str(step.get("source") or "").strip().upper()
            s_idx = (
                int(step.get("step_index", list_idx))
                if isinstance(step.get("step_index"), (int, float))
                else list_idx
            )
            if s_type == "USER_INPUT" or s_source == "USER":
                latest_boundary_idx = s_idx
            elif s_type == "SYSTEM_MESSAGE" and s_source != "SYSTEM_SDK":
                content = str(step.get("content") or "")
                if (
                    "injected by a PreInvocation hook" in content
                    or "[AGYIS ROLE " in content
                    or "finished with result:" in content
                ):
                    continue
                latest_boundary_idx = s_idx
        if latest_boundary_idx is not None:
            return f"transcript-turn:{latest_boundary_idx}"

    if isinstance(payload, dict):
        inv = payload.get("invocationNum") if "invocationNum" in payload else payload.get("invocation_num")
        if inv is not None and str(inv).strip():
            return f"invocation:{str(inv).strip()}"

    return None


def _load_sorted_task_messages(messages_dir: Path) -> Optional[list[tuple[float, Path, dict]]]:
    """Loads and chronologically sorts JSON message files in `.system_generated/messages/`."""
    try:
        msg_files = list(messages_dir.glob("*.json"))
    except OSError:
        return None
    parsed: list[tuple[float, Path, dict]] = []
    for msg_file in msg_files:
        try:
            data = json.loads(msg_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            parsed_ts, _ = _parse_iso_timestamp(data.get("timestamp"))
            sort_val = parsed_ts if parsed_ts is not None else 0.0
            if sort_val == 0.0:
                try:
                    sort_val = msg_file.stat().st_mtime
                except OSError:
                    sort_val = 0.0
            parsed.append((sort_val, msg_file, data))
        except (OSError, json.JSONDecodeError):
            continue
    parsed.sort(key=lambda x: x[0])
    return parsed


def _extract_task_command(
    data: dict,
    task_id: str,
    pending_tests: dict,
    cwd: Path | str | None,
) -> tuple[Optional[str], Path | str | None]:
    """Extracts command line and cwd from message sourceMetadata or pending_tests."""
    cmd: Optional[str] = None
    cmd_cwd = cwd
    source_meta = data.get("sourceMetadata")
    if isinstance(source_meta, dict):
        tool_obj = source_meta.get("tool")
        tool_call_obj = tool_obj.get("toolCall") if isinstance(tool_obj, dict) else None
        args_json_str = tool_call_obj.get("argumentsJson") if isinstance(tool_call_obj, dict) else None
        if args_json_str:
            try:
                args_obj = json.loads(args_json_str)
                if isinstance(args_obj, dict):
                    cmd = args_obj.get("CommandLine") or args_obj.get("command")
                    cmd_cwd = args_obj.get("Cwd") or cmd_cwd
            except (json.JSONDecodeError, TypeError):
                pass
    if not cmd and task_id in pending_tests:
        cmd = pending_tests[task_id].get("command")
        cmd_cwd = pending_tests[task_id].get("cwd") or cmd_cwd
    if not cmd:
        for pending_k, pending_v in pending_tests.items():
            if pending_k.endswith(task_id):
                cmd = pending_v.get("command")
                cmd_cwd = pending_v.get("cwd") or cmd_cwd
                break
    return cmd, cmd_cwd


def _process_task_message(
    data: dict,
    processed_ids: set[str],
    pending_tests: dict,
    last_dirtied_at: object,
    cwd: Path | str | None,
    conv_id: str,
    state_dir: Path | None,
) -> Optional[bool]:
    """Processes a single background task message; returns True/False if state updated, else None."""
    sender = str(data.get("sender", ""))
    content = str(data.get("content", ""))
    if not ("/task-" in sender or "task-" in sender or "The command exited with code" in content or "failed with exit code" in content):
        return None

    task_id = sender.split("/")[-1] if "/task-" in sender else None
    if not task_id:
        m_id = re.search(r"Task id\s*\"(?:[^\"]+/)?(task-\d+)\"", content)
        if m_id:
            task_id = m_id.group(1)
    if not task_id or task_id in processed_ids:
        return None

    m_exit = re.search(r"(?:failed with exit code|exited with code)\s*[:=]?\s*(\d+)", content)
    if not m_exit:
        return None
    exit_code = int(m_exit.group(1))

    cmd, cmd_cwd = _extract_task_command(data, task_id, pending_tests, cwd)
    if not cmd or not is_test_command(cmd, cwd=cmd_cwd):
        return None

    msg_timestamp = data.get("timestamp")
    msg_ts, msg_subsec = _parse_iso_timestamp(msg_timestamp)
    if last_dirtied_at:
        dirtied_ts, dirtied_subsec = _parse_iso_timestamp(last_dirtied_at)
        if dirtied_ts is not None:
            if msg_ts is None:
                return None
            min_ts = int(dirtied_ts) if (not msg_subsec and dirtied_subsec) else dirtied_ts
            if msg_ts < min_ts:
                return None
    elif msg_timestamp is not None and msg_ts is None:
        return None

    task_tier = pending_tests.get(task_id, {}).get("tier") or classify_test_tier(cmd)
    if exit_code == 0:
        record_verification(success=True, tier=task_tier, conv_id=conv_id, state_dir=state_dir)
        outcome = True
    else:
        record_verification(success=False, tier=task_tier, conv_id=conv_id, state_dir=state_dir)
        cur_st = load_state(conv_id=conv_id, state_dir=state_dir)
        cur_st["code_dirty"] = True
        cur_st["verified_tier"] = None
        save_state(cur_st, conv_id=conv_id, state_dir=state_dir)
        outcome = False

    processed_ids.add(task_id)
    for k in [k for k in pending_tests if k == task_id or k.endswith("/" + task_id)]:
        del pending_tests[k]
    return outcome


def sync_background_tasks(
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
    brain_dir: Path | str | None = None,
    payload: Optional[dict] = None,
) -> bool:
    """
    Reconciles transcript run_command outcomes and background task completion
    messages in .system_generated/messages/ against the dirty state.

    Returns True if an exit code 0 test runner completion cleared code_dirty.
    """
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    if (
        not state.get("code_dirty")
        and not state.get("spec_dirty")
        and not state.get("pending_background_tests")
        and not state.get("session_modified_files")
    ):
        return False

    transcript_cleared = sync_transcript_test_evidence(
        conv_id=conv_id, state_dir=state_dir, cwd=cwd, brain_dir=brain_dir, payload=payload
    )
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    if not state.get("code_dirty") and not state.get("pending_background_tests"):
        return transcript_cleared

    target_brain = get_brain_dir(conv_id, payload=payload, brain_dir=brain_dir)
    messages_dir = (target_brain / ".system_generated" / "messages") if target_brain else None
    if not messages_dir or not messages_dir.is_dir():
        return transcript_cleared

    parsed_messages = _load_sorted_task_messages(messages_dir)
    if parsed_messages is None:
        return transcript_cleared

    pending_tests = state.get("pending_background_tests", {})
    processed_ids = set(state.get("processed_task_ids", []))
    last_dirtied_at = state.get("last_dirtied_at")
    cleared_state = False

    for _, msg_file, data in parsed_messages:
        try:
            outcome = _process_task_message(
                data, processed_ids, pending_tests, last_dirtied_at, cwd, conv_id, state_dir
            )
            if outcome is not None:
                cleared_state = outcome
        except Exception as exc:
            sys.stderr.write(f"[AGYIS FENCE] Warning: Failed syncing task message '{msg_file}': {exc}\n")

    state = load_state(conv_id=conv_id, state_dir=state_dir)
    merged_processed = set(state.get("processed_task_ids", [])) | processed_ids
    state["processed_task_ids"] = sorted(merged_processed)[-_MAX_PROCESSED_TASK_IDS:]
    state["pending_background_tests"] = pending_tests
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    return cleared_state or transcript_cleared


def check_shell_command_mutation(
    cmd: str,
    cwd: Path | str | None = None,
    conv_id: str = "default",
    state_dir: Path | None = None,
    turn_id: str | None = None,
    artifact_dir: Path | str | None = None,
) -> bool:
    """Detects if a shell command mutated project code files."""
    target = _find_shell_mutation_target(cmd, cwd=cwd, artifact_dir=artifact_dir)
    if target is None:
        return False
    record_edit(target, conv_id=conv_id, state_dir=state_dir, cwd=cwd, turn_id=turn_id, artifact_dir=artifact_dir)
    return True


def handle_post_tool_use(
    tool_name: str,
    args: dict,
    result: dict,
    conv_id: str = "default",
    state_dir: Path | None = None,
) -> None:
    """
    PostToolUse handler: intercepts MCP tools (verify_reconstruction,
    evaluate_reconstruction_coverage) and clears spec_dirty state upon success.
    """
    if tool_name == "call_mcp_tool":
        inner_tool = args.get("ToolName", "")
        if inner_tool in ("verify_reconstruction", "evaluate_reconstruction_coverage"):
            status = result.get("status") if isinstance(result, dict) else None
            is_err = bool(result.get("error")) or bool(result.get("isError")) or bool(result.get("is_error")) if isinstance(result, dict) else False
            if status != "error" and not is_err:
                clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)
    elif "verify_reconstruction" in tool_name or "evaluate_reconstruction_coverage" in tool_name:
        status = result.get("status") if isinstance(result, dict) else None
        is_err = bool(result.get("error")) or bool(result.get("isError")) or bool(result.get("is_error")) if isinstance(result, dict) else False
        if status != "error" and not is_err:
            clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)
    elif tool_name in ("run_command", "execute_command", "bash"):
        cmd = args.get("CommandLine") or args.get("command") or ""
        res_dict = result if isinstance(result, dict) else {}
        exit_code = extract_exit_code(res_dict)
        if exit_code is None and res_dict:
            is_err = bool(res_dict.get("error")) or bool(res_dict.get("isError")) or bool(res_dict.get("is_error"))
            status = str(res_dict.get("status") or "").strip().lower()
            if status not in ("error", "failed") and not is_err:
                exit_code = 0
        if exit_code == 0 and cmd:
            cmd_lower = cmd.lower()
            if any(
                p in cmd_lower
                for p in ("verify --spec", "verify-reconstruction", "agyis verify", "harness.cli verify")
            ):
                clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)
