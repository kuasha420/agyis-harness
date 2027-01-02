# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Background Task Tracking, Shell Mutation & PostToolUse Handlers for Completion Fence Hook (ADR-022).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import sys
from typing import Optional

from harness.hooks.drift_auditor import (
    _FILE_REDIR_RE,
    _HARMLESS_REDIR_RE,
    _QUOTED_LITERAL_RE,
    _QUOTED_PLACEHOLDER_RE,
)
from harness.hooks.fence_classifiers import (
    CODE_MUTATION_TOOLS,
    SHELL_MUTATION_PATTERNS,
    classify_test_tier,
    extract_exit_code,
    is_artifact_or_scratch_path,
    is_cleanroom_contract_file,
    is_code_file,
    is_test_command,
)
from harness.hooks.fence_state import (
    clear_spec_dirty,
    get_brain_dir,
    load_state,
    record_edit,
    record_verification,
    save_state,
    save_test_verification_receipt,
)
from harness.trajectory.transcript_reader import find_transcript_path, load_transcript_steps
from harness.utils.context import is_in_temp_dir

_MAX_PROCESSED_TASK_IDS = 256
_EXIT_CODE_RE = re.compile(
    r"(?:failed with exit code|exited with code|exit status|exit code)\s*[:=]?\s*(\d+)",
    re.IGNORECASE,
)


def _unwrap_arg_str(val: object) -> str:
    """Unwraps single-layer JSON string quoting used in Antigravity transcript tool args."""
    if not isinstance(val, str):
        return ""
    s = val.strip()
    if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except (json.JSONDecodeError, ValueError, TypeError):
            pass
    return s


def _parse_iso_timestamp(ts_str: object) -> tuple[Optional[float], bool]:
    """Parses an ISO-8601 timestamp to (epoch_seconds, has_subsecond_precision)."""
    if not isinstance(ts_str, str) or not ts_str.strip():
        return None, False
    clean = ts_str.strip().replace("Z", "+00:00")
    has_subsec = "." in clean
    try:
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp(), has_subsec
    except (ValueError, TypeError):
        return None, False


def _resolve_transcript_path(
    conv_id: str,
    payload: Optional[dict] = None,
    brain_dir: Path | str | None = None,
    cwd: Path | str | None = None,
) -> Optional[Path]:
    """Resolves transcript JSONL path from payload, explicit brain_dir, or non-temp conversation."""
    if isinstance(payload, dict):
        for key in ("transcriptPath", "transcript_path"):
            raw = payload.get(key)
            if isinstance(raw, str) and raw.strip():
                cand = Path(raw.strip())
                if cand.is_file():
                    return cand

    has_explicit_brain = brain_dir is not None or (
        isinstance(payload, dict)
        and any(payload.get(k) for k in ("brain_dir", "brainDirectory", "brainPath", "artifactDirectoryPath"))
    )
    if not has_explicit_brain:
        if not conv_id or conv_id == "default":
            return None
        if cwd is not None:
            try:
                if is_in_temp_dir(Path(cwd)):
                    return None
            except OSError:
                pass

    target_brain = get_brain_dir(conv_id, payload=payload, brain_dir=brain_dir)
    if target_brain is None:
        return None
    t_path, _ = find_transcript_path(conv_id, brain_dir=target_brain)
    return t_path


def _extract_shell_mutation_targets(cmd_clean: str, pat: re.Pattern) -> list[str]:
    """Extracts file targets for sed -i or git restore/checkout -- commands."""
    pat_str = pat.pattern
    if "sed" in pat_str:
        m_seg = re.search(r"\bsed\b([^;&|\n]+)", cmd_clean)
        if m_seg:
            try:
                tokens = shlex.split(m_seg.group(1))
            except ValueError:
                tokens = m_seg.group(1).split()
            positional: list[str] = []
            used_expr_flag = False
            skip_next = False
            for tok in tokens:
                if skip_next:
                    skip_next = False
                    continue
                if tok in ("-e", "-f", "--expression", "--file"):
                    used_expr_flag = True
                    skip_next = True
                    continue
                if tok.startswith("-"):
                    continue
                positional.append(tok)
            file_args = positional if used_expr_flag else positional[1:]
            return [f.strip("\"'") for f in file_args if f.strip("\"'")]
    elif "git" in pat_str:
        m_git = re.search(r"\bgit\s+(?:restore|checkout\s+--)\s+([^;&|\n]+)", cmd_clean)
        if m_git:
            try:
                tokens = shlex.split(m_git.group(1))
            except ValueError:
                tokens = m_git.group(1).split()
            return [t.strip("\"'") for t in tokens if t and not t.startswith("-")]
    return []


def _find_shell_mutation_target(
    cmd: str,
    cwd: Path | str | None = None,
    artifact_dir: Path | str | None = None,
) -> Optional[str]:
    """Returns mutated non-scratch target path (or '<shell-mutation>') if cmd mutates code/specs."""
    if not cmd or not cmd.strip():
        return None
    cmd_clean = cmd.strip()
    quoted_vals: list[str] = []

    def _mask_q(m: re.Match[str]) -> str:
        raw_q = m.group(0)
        quoted_vals.append(raw_q[2:-1] if raw_q.startswith("$'") else raw_q[1:-1])
        return f"__Q{len(quoted_vals) - 1}__"

    def _unmask_target(raw_t: str) -> str:
        return _QUOTED_PLACEHOLDER_RE.sub(lambda qm: quoted_vals[int(qm.group(1))], raw_t).strip("\"'")

    unquoted = _HARMLESS_REDIR_RE.sub(" ", _QUOTED_LITERAL_RE.sub(_mask_q, cmd_clean))
    for redir_match in _FILE_REDIR_RE.finditer(unquoted):
        target = _unmask_target(redir_match.group(1))
        is_benign = target in ("/dev/null", "/tmp", "&1", "&2") or target.startswith(("/dev/", "/tmp/", "&"))
        if not is_benign and not is_artifact_or_scratch_path(target, cwd=cwd, artifact_dir=artifact_dir):
            if is_code_file(target) or is_cleanroom_contract_file(target):
                return target
    m_tee = re.search(r"\btee\s+(?:-[a-zA-Z]*a\s+)?([^\s;&|)}]+)", unquoted)
    if m_tee:
        target = _unmask_target(m_tee.group(1))
        is_benign = target in ("/dev/null", "/tmp", "&1", "&2") or target.startswith(("/dev/", "/tmp/", "&"))
        if not is_benign and not is_artifact_or_scratch_path(target, cwd=cwd, artifact_dir=artifact_dir):
            if is_code_file(target) or is_cleanroom_contract_file(target):
                return target
    for pat in SHELL_MUTATION_PATTERNS:
        if pat.search(unquoted):
            targets = _extract_shell_mutation_targets(cmd_clean, pat)
            if targets and all(is_artifact_or_scratch_path(t, cwd=cwd, artifact_dir=artifact_dir) for t in targets):
                return None
            return targets[0] if len(targets) == 1 else "<shell-mutation>"
    return None


def _parse_tc_args(tc: dict) -> dict:
    """Normalizes toolCall args/arguments field into a dict."""
    raw_args = tc.get("args") or tc.get("arguments") or {}
    if isinstance(raw_args, str):
        try:
            raw_args = json.loads(raw_args)
        except (json.JSONDecodeError, ValueError, TypeError):
            return {}
    return raw_args if isinstance(raw_args, dict) else {}


def _collect_transcript_commands(
    steps: list,
    effective_cwd: Path | str | None,
    artifact_dir: Path | str | None = None,
) -> tuple[int, list[tuple[int, dict, dict]], list[tuple[int, dict]]]:
    """Collects paired GENERIC run_command steps, SYSTEM_MESSAGE steps, and last mutation index."""
    pending_calls: list[dict] = []
    last_mutation_step_idx = -1
    paired_commands: list[tuple[int, dict, dict]] = []
    system_messages: list[tuple[int, dict]] = []

    def _is_non_artifact_mutation(tc_args: dict) -> bool:
        for key in ("Path", "TargetFile", "FilePath", "AbsolutePath", "file_path", "path"):
            val = _unwrap_arg_str(tc_args.get(key))
            if val:
                return not is_artifact_or_scratch_path(val, cwd=effective_cwd, artifact_dir=artifact_dir)
        return True

    for list_idx, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        s_type = str(step.get("type") or "").strip().upper()
        s_idx = int(step.get("step_index", list_idx)) if isinstance(step.get("step_index"), (int, float)) else list_idx
        if s_type == "USER_INPUT":
            pending_calls = []
        elif s_type == "PLANNER_RESPONSE":
            tcs = step.get("tool_calls") or step.get("toolCalls") or []
            pending_calls = [tc for tc in tcs if isinstance(tc, dict)]
        elif s_type == "GENERIC":
            tc = step.get("toolCall") or step.get("tool_call")
            if not isinstance(tc, dict):
                tc = pending_calls.pop(0) if pending_calls else None
            if isinstance(tc, dict):
                t_name = str(tc.get("name") or "").strip()
                raw_args = _parse_tc_args(tc)
                if t_name in CODE_MUTATION_TOOLS:
                    if _is_non_artifact_mutation(raw_args):
                        last_mutation_step_idx = max(last_mutation_step_idx, s_idx)
                elif t_name in ("run_command", "execute_command", "bash"):
                    cmd_str = _unwrap_arg_str(raw_args.get("CommandLine") or raw_args.get("command"))
                    cmd_cwd = _unwrap_arg_str(raw_args.get("Cwd") or raw_args.get("cwd")) or effective_cwd
                    if cmd_str and _find_shell_mutation_target(cmd_str, cwd=cmd_cwd, artifact_dir=artifact_dir) is not None:
                        last_mutation_step_idx = max(last_mutation_step_idx, s_idx)
                    paired_commands.append((s_idx, {"name": t_name, "args": raw_args}, step))
        elif s_type == "SYSTEM_MESSAGE":
            system_messages.append((s_idx, step))

    if pending_calls:
        last_step_idx = len(steps) - 1
        for tc in pending_calls:
            if str(tc.get("name") or "").strip() in CODE_MUTATION_TOOLS:
                if _is_non_artifact_mutation(_parse_tc_args(tc)):
                    last_mutation_step_idx = max(last_mutation_step_idx, last_step_idx)

    return last_mutation_step_idx, paired_commands, system_messages


def check_command_verification(
    command: str,
    exit_code: int = 0,
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
) -> bool:
    """
    Evaluates whether a command invocation represents test verification.
    If the command matches a recognized test runner:
      - If exit_code == 0: clears code dirty state and emits a monotonic tree-OID receipt.
      - If exit_code != 0: marks code dirty and clears stale pass receipts for the repo.
    Returns True if the command was recognized as a test runner, False otherwise.
    """
    effective_cwd = cwd
    if effective_cwd is None:
        state = load_state(conv_id=conv_id, state_dir=state_dir)
        effective_cwd = state.get("cwd")

    if not is_test_command(command, cwd=effective_cwd):
        return False

    tier = classify_test_tier(command)
    record_verification(success=(exit_code == 0), tier=tier, conv_id=conv_id, state_dir=state_dir)
    if effective_cwd:
        save_test_verification_receipt(effective_cwd, tier=tier, exit_code=exit_code, state_dir=state_dir)
    return True


def check_background_task_detachment(
    tool_name: str,
    tool_args: dict,
    raw_output: str,
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
) -> Optional[dict]:
    """
    Detects if a run_command tool execution was detached as a background task.
    If the command is a recognized test runner, registers it in pending_background_tests.
    """
    if tool_name not in ("run_command", "execute_command", "bash"):
        return None
    if "Tool is running as a background task with task id:" not in raw_output:
        return None

    m_task = re.search(r"task id:\s*([^\s\n\r]+)", raw_output)
    if not m_task:
        return None
    task_id = m_task.group(1).strip()

    cmd = tool_args.get("CommandLine") or tool_args.get("command") or ""
    effective_cwd = cwd or tool_args.get("Cwd")
    if not cmd or not is_test_command(cmd, cwd=effective_cwd):
        return None

    m_log = re.search(r"Task logs are available at:\s*(?:file://)?([^\s\n\r]+)", raw_output)
    log_path = m_log.group(1).strip() if m_log else None

    task_tier = classify_test_tier(cmd)
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    pending = state.setdefault("pending_background_tests", {})
    pending[task_id] = {
        "command": cmd,
        "tier": task_tier,
        "cwd": str(effective_cwd) if effective_cwd else None,
        "log_path": log_path,
        "launched_at": datetime.now(timezone.utc).isoformat(),
    }
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    return pending[task_id]


def sync_transcript_test_evidence(
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
    brain_dir: Path | str | None = None,
    payload: Optional[dict] = None,
) -> bool:
    """Retired legacy transcript regex scraper (scheduled for full deletion in v3.0).

    Tree-hash receipts emitted by ``agyis test`` and ``PostToolUse`` replace transcript
    scraping. Returns ``False`` unless ``AGYIS_LEGACY_TRANSCRIPT_SCRAPER=1`` is set.
    """
    if os.environ.get("AGYIS_LEGACY_TRANSCRIPT_SCRAPER", "").strip() != "1":
        return False
    return False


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
        if cmd_cwd:
            save_test_verification_receipt(cmd_cwd, tier=task_tier, exit_code=0, state_dir=state_dir)
        outcome = True
    else:
        record_verification(success=False, tier=task_tier, conv_id=conv_id, state_dir=state_dir)
        if cmd_cwd:
            save_test_verification_receipt(cmd_cwd, tier=task_tier, exit_code=exit_code, state_dir=state_dir)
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
    Reconciles background task completion messages in .system_generated/messages/
    against the dirty state.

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

    transcript_cleared = False
    if os.environ.get("AGYIS_LEGACY_TRANSCRIPT_SCRAPER", "").strip() == "1":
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
