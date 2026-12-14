# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Transcript Evidence & Background Task Reconciliation for Completion Fence Hook (ADR-022).

Extracted from `fence_tasks.py` for modular complexity and AFF compliance:
- Transcript command pairing & test outcome recovery (`sync_transcript_test_evidence`)
- Background task detachment & message reconciliation (`sync_background_tasks`)
- Shell mutation target discovery & verification recording
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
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
    is_artifact_or_scratch_path,
    is_cleanroom_contract_file,
    is_code_file,
    is_mutation_test_command,
    is_test_command,
    resolve_artifact_dir,
)
from harness.hooks.fence_state import (
    clear_spec_dirty,
    get_brain_dir,
    load_state,
    record_verification,
    save_state,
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


def _is_step_after_dirtied(
    step_ts_str: object,
    content: str,
    last_dirtied_at: object,
) -> bool:
    """Checks whether a transcript step occurred at or after last_dirtied_at."""
    if not last_dirtied_at:
        return True
    dirtied_ts, dirtied_subsec = _parse_iso_timestamp(last_dirtied_at)
    if dirtied_ts is None:
        return True

    m_comp = re.search(r"Completed At:\s*([^\s\n\r]+)", content)
    cand_ts = m_comp.group(1) if m_comp else step_ts_str
    step_ts, step_subsec = _parse_iso_timestamp(cand_ts)
    if step_ts is None:
        return True

    if not step_subsec and dirtied_subsec:
        return step_ts >= int(dirtied_ts)
    return step_ts >= dirtied_ts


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
      - If exit_code == 0: auto-clears code dirty state via record_verification(success=True).
      - If exit_code != 0: records record_verification(success=False).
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
    return True


def _apply_transcript_command_outcome(
    cmd: str,
    exit_code: int,
    conv_id: str,
    state_dir: Path | None,
    cmd_cwd: Path | str | None,
) -> Optional[bool]:
    """Applies verification outcome for a completed transcript run_command; returns True/False if test cmd, else None."""
    if not is_test_command(cmd, cwd=cmd_cwd):
        return None
    if not check_command_verification(cmd, exit_code=exit_code, conv_id=conv_id, state_dir=state_dir, cwd=cmd_cwd):
        return None
    if is_mutation_test_command(cmd):
        cur = load_state(conv_id=conv_id, state_dir=state_dir)
        if exit_code == 0:
            cur["mutation_verified"] = True
            cur["surviving_mutants"] = []
            cur["last_mutation_timestamp"] = datetime.now(timezone.utc).isoformat()
        else:
            cur["mutation_verified"] = False
            cur["mutation_receipt"] = None
        save_state(cur, conv_id=conv_id, state_dir=state_dir)
    if exit_code == 0 and any(p in cmd.lower() for p in ("verify --spec", "verify-reconstruction", "agyis verify", "harness.cli verify")):
        clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)
    return exit_code == 0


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


def _reconcile_paired_commands(
    paired_commands: list[tuple[int, dict, dict]],
    last_mutation_step_idx: int,
    last_dirtied_at: object,
    processed_ids: set[str],
    effective_cwd: Path | str | None,
    conv_id: str,
    state_dir: Path | None,
) -> bool:
    """Reconciles completed/detached GENERIC run_command transcript steps against fence state."""
    cleared_any = False
    for s_idx, tc, g_step in paired_commands:
        marker = f"transcript-step:{s_idx}"
        if marker in processed_ids:
            continue
        g_status = str(g_step.get("status") or "").strip().upper()
        if (g_status and g_status not in ("DONE", "COMPLETED")) or s_idx <= last_mutation_step_idx:
            continue

        content = str(g_step.get("content") or "")
        if not _is_step_after_dirtied(g_step.get("created_at") or g_step.get("timestamp"), content, last_dirtied_at):
            continue

        raw_args = tc["args"]
        cmd = _unwrap_arg_str(raw_args.get("CommandLine") or raw_args.get("command"))
        cmd_cwd = _unwrap_arg_str(raw_args.get("Cwd") or raw_args.get("cwd")) or effective_cwd
        if not cmd:
            continue

        header = content.split("\nCommand output:", 1)[0].split("\nOutput:", 1)[0]
        if "Tool is running as a background task with task id:" in header:
            m_task = re.search(r"task id:\s*([^\s\n\r]+)", header)
            task_id = m_task.group(1).strip() if m_task else ""
            short_id = task_id.split("/")[-1] if task_id else ""
            if task_id and task_id not in processed_ids and short_id not in processed_ids:
                clean_args = {"CommandLine": cmd}
                if cmd_cwd:
                    clean_args["Cwd"] = str(cmd_cwd)
                check_background_task_detachment(
                    tc["name"], clean_args, header, conv_id=conv_id, state_dir=state_dir, cwd=cmd_cwd
                )
            processed_ids.add(marker)
            continue

        m_exit = _EXIT_CODE_RE.search(header)
        exit_code: Optional[int] = int(m_exit.group(1)) if m_exit else (1 if g_step.get("error") else None)
        if exit_code is None:
            continue

        outcome = _apply_transcript_command_outcome(cmd, exit_code, conv_id, state_dir, cmd_cwd)
        if outcome is not None:
            cleared_any = outcome
            processed_ids.add(marker)
    return cleared_any


def _reconcile_transcript_system_messages(
    system_messages: list[tuple[int, dict]],
    last_mutation_step_idx: int,
    last_dirtied_at: object,
    processed_ids: set[str],
    pending_tests: dict,
    effective_cwd: Path | str | None,
    conv_id: str,
    state_dir: Path | None,
) -> Optional[bool]:
    """Reconciles background task completion SYSTEM_MESSAGE entries in transcript."""
    cleared_result: Optional[bool] = None
    for s_idx, sm_step in system_messages:
        if s_idx <= last_mutation_step_idx:
            continue
        sm_content = str(sm_step.get("content") or "")
        if "finished with result:" not in sm_content and not _EXIT_CODE_RE.search(sm_content):
            continue
        m_id = re.search(r'Task id\s*"(?:[^"]+/)?(task-\d+)"', sm_content)
        if not m_id:
            continue
        short_tid = m_id.group(1)
        if short_tid in processed_ids:
            continue
        if not _is_step_after_dirtied(sm_step.get("created_at") or sm_step.get("timestamp"), sm_content, last_dirtied_at):
            continue
        m_exit = _EXIT_CODE_RE.search(sm_content)
        matched_key = next((k for k in pending_tests if k == short_tid or k.endswith("/" + short_tid)), None)
        if not m_exit or not matched_key:
            continue
        info = pending_tests[matched_key]
        cmd = info.get("command") or ""
        cmd_cwd = info.get("cwd") or effective_cwd
        if not cmd or not is_test_command(cmd, cwd=cmd_cwd):
            continue
        exit_code = int(m_exit.group(1))
        task_tier = info.get("tier") or classify_test_tier(cmd)
        record_verification(success=(exit_code == 0), tier=task_tier, conv_id=conv_id, state_dir=state_dir)
        cleared_result = (exit_code == 0)
        processed_ids.add(short_tid)
        processed_ids.add(matched_key)
    return cleared_result


def sync_transcript_test_evidence(
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
    brain_dir: Path | str | None = None,
    payload: Optional[dict] = None,
) -> bool:
    """
    Recovers synchronous and detached run_command test outcomes from transcriptPath
    when Antigravity PostToolUse omits toolResponse/result/exitCode or flushes GENERIC
    steps slightly after PostToolUse. Returns True if an exit-0 test cleared dirtiness.
    """
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    if (
        not state.get("code_dirty")
        and not state.get("spec_dirty")
        and not state.get("pending_background_tests")
        and not state.get("session_modified_files")
    ):
        return False

    t_path = _resolve_transcript_path(conv_id, payload=payload, brain_dir=brain_dir, cwd=cwd)
    if t_path is None:
        return False
    steps, _, _ = load_transcript_steps(t_path)
    if not steps:
        return False

    effective_cwd = cwd if cwd is not None else state.get("cwd")
    eff_ad = resolve_artifact_dir(payload, brain_dir=brain_dir)
    last_mutation_step_idx, paired_commands, system_messages = _collect_transcript_commands(
        steps, effective_cwd, artifact_dir=eff_ad,
    )
    processed_ids = set(state.get("processed_task_ids", []))
    last_dirtied_at = state.get("last_dirtied_at")

    cleared_any = _reconcile_paired_commands(
        paired_commands, last_mutation_step_idx, last_dirtied_at, processed_ids, effective_cwd, conv_id, state_dir
    )

    cur_state = load_state(conv_id=conv_id, state_dir=state_dir)
    pending_tests = dict(cur_state.get("pending_background_tests", {}))
    sm_outcome = _reconcile_transcript_system_messages(
        system_messages, last_mutation_step_idx, last_dirtied_at, processed_ids, pending_tests, effective_cwd, conv_id, state_dir
    )
    if sm_outcome is not None:
        cleared_any = sm_outcome

    final_state = load_state(conv_id=conv_id, state_dir=state_dir)
    merged_processed = set(final_state.get("processed_task_ids", [])) | processed_ids
    final_state["processed_task_ids"] = sorted(merged_processed)[-_MAX_PROCESSED_TASK_IDS:]
    final_pending = final_state.get("pending_background_tests", {})
    for k in list(final_pending.keys()):
        if k in merged_processed or k.split("/")[-1] in merged_processed:
            del final_pending[k]
    final_state["pending_background_tests"] = final_pending
    save_state(final_state, conv_id=conv_id, state_dir=state_dir)
    return cleared_any
