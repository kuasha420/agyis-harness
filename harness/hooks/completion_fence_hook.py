#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: Deterministic Stop-Hook Verification Fence (ADR-022)

Thin CLI/hook facade delegating classification, state lifecycle, task tracking,
and gate evaluation to decomposed submodules while preserving 100% public and
test-imported symbol compatibility.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from harness.discovery import detect_project_test_runner, get_git_modified_files
from harness.hooks.fence_classifiers import (
    CODE_EXTENSIONS, CODE_MUTATION_TOOLS, COMMAND_PREFIX, DECLARATIVE_SPEC_EXTENSIONS,
    EXECUTIONER_HORIZON_STEPS, EXEMPT_EXTENSIONS, EXEMPT_FILENAMES,
    HARNESS_TEST_RUNNER_PATTERNS, ROLE_DEEP_EXECUTION, ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR, ROLE_SWARM_ORCHESTRATOR, SHELL_MUTATION_PATTERNS,
    TIER_RANKS, UNIVERSAL_TEST_RUNNER_PATTERNS, check_has_mutable_code,
    classify_test_tier, extract_exit_code, is_artifact_or_scratch_path,
    is_cleanroom_contract_file, is_code_file,
    is_commit_or_pr_command, is_ephemeral_scratch_path, is_manifest_verified,
    is_mutation_test_command, is_test_command, is_test_file, normalize_role,
    resolve_artifact_dir,
)
from harness.hooks.fence_gates import check_completion_fence_pre_tool, check_pre_tool_use, evaluate_commit_gate, evaluate_stop
from harness.hooks.fence_state import (
    clear_spec_dirty, get_brain_dir, get_state_file, load_state,
    record_edit, record_verification, reset_state, save_state,
)
from harness.hooks.fence_tasks import (
    check_background_task_detachment, check_command_verification,
    check_shell_command_mutation, handle_post_tool_use, resolve_turn_id,
    sync_background_tasks, sync_transcript_test_evidence,
)
from harness.hooks.wire_compat import PRE_TOOL_WIRE_KEYS, STOP_WIRE_KEYS, strip_wire_keys
from harness.utils.state import get_state_dir
from harness.utils.workspace import is_harness_workspace

__all__ = [
    "EXEMPT_EXTENSIONS", "EXEMPT_FILENAMES", "CODE_EXTENSIONS", "DECLARATIVE_SPEC_EXTENSIONS",
    "COMMAND_PREFIX", "UNIVERSAL_TEST_RUNNER_PATTERNS", "HARNESS_TEST_RUNNER_PATTERNS",
    "SHELL_MUTATION_PATTERNS", "get_state_file", "get_brain_dir", "is_code_file",
    "is_cleanroom_contract_file", "is_ephemeral_scratch_path", "is_test_command",
    "is_manifest_verified", "extract_exit_code", "load_state", "save_state", "record_edit",
    "record_verification", "clear_spec_dirty", "reset_state", "evaluate_stop",
    "check_command_verification", "check_background_task_detachment", "sync_background_tasks",
    "check_shell_command_mutation", "handle_post_tool_use", "classify_test_tier",
    "is_commit_or_pr_command", "is_test_file", "is_mutation_test_command",
    "check_has_mutable_code", "TIER_RANKS", "ROLE_DEEP_EXECUTION", "ROLE_FLIGHT_DIRECTOR",
    "ROLE_FORENSIC_AUDITOR", "ROLE_SWARM_ORCHESTRATOR", "EXECUTIONER_HORIZON_STEPS",
    "CODE_MUTATION_TOOLS", "normalize_role", "check_pre_tool_use",
    "check_completion_fence_pre_tool", "get_state_dir", "detect_project_test_runner",
    "get_git_modified_files", "is_harness_workspace", "main",
]


def _handle_action(
    action: str, payload: dict, conv_id: str, state_dir: Path | None,
    cwd: Path | str | None, turn_id: str | None, brain_dir: Path | str | None,
    artifact_dir: Path | str | None = None,
) -> dict:
    """Dispatches explicit CLI action payloads to fence handlers."""
    eff_ad = resolve_artifact_dir(payload, artifact_dir=artifact_dir, brain_dir=brain_dir)
    if action == "record_edit":
        fp = payload.get("file_path") or payload.get("path") or ""
        return {
            "status": "ok",
            "state": record_edit(
                fp, conv_id=conv_id, state_dir=state_dir, cwd=cwd, turn_id=turn_id, artifact_dir=eff_ad
            ),
        }
    if action == "record_verification":
        st = record_verification(success=bool(payload.get("success", True)), conv_id=conv_id, state_dir=state_dir)
        return {"status": "ok", "state": st}
    if action == "task_completed":
        task_id = payload.get("task_id") or payload.get("taskId") or ""
        cmd = payload.get("command") or payload.get("CommandLine") or ""
        extracted = extract_exit_code(payload)
        exit_code = extracted if extracted is not None else 0
        state = load_state(conv_id=conv_id, state_dir=state_dir)
        matched = is_test_command(cmd, cwd=cwd)
        if matched:
            pending = state.get("pending_background_tests", {})
            task_tier = pending.get(task_id, {}).get("tier") or classify_test_tier(cmd)
            record_verification(success=(exit_code == 0), tier=task_tier, conv_id=conv_id, state_dir=state_dir)
            state = load_state(conv_id=conv_id, state_dir=state_dir)
            pending = state.get("pending_background_tests", {})
            pending.pop(task_id, None)
            for k in [k for k in pending if k.endswith("/" + task_id)]:
                del pending[k]
            processed = set(state.get("processed_task_ids", []))
            if task_id:
                processed.add(task_id)
            state["pending_background_tests"] = pending
            state["processed_task_ids"] = list(processed)
            save_state(state, conv_id=conv_id, state_dir=state_dir)
        return {"status": "ok", "matched": matched, "state": state}
    if action == "check_command_verification":
        cmd = payload.get("command") or payload.get("CommandLine") or ""
        extracted = extract_exit_code(payload)
        matched = check_command_verification(cmd, exit_code=(extracted if extracted is not None else 0), conv_id=conv_id, state_dir=state_dir, cwd=cwd)
        return {"status": "ok", "matched": matched, "state": load_state(conv_id=conv_id, state_dir=state_dir)}
    if action == "clear_spec_dirty":
        return {"status": "ok", "state": clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)}
    if action == "reset":
        return {"status": "ok", "state": reset_state(conv_id=conv_id, state_dir=state_dir)}
    return _evaluate_stop_with_evasion(
        conv_id=conv_id, state_dir=state_dir, cwd=cwd, turn_id=turn_id,
        brain_dir=brain_dir, payload=payload, artifact_dir=eff_ad,
    )


def _check_assertion_evasion_smells(effective_cwd: Path | str | None, staged: bool = False) -> list:
    """Run SM006 diff-based assertion evasion check when not explicitly bypassed."""
    if os.environ.get("AGYIS_ANTI_SYNTHETIC_BYPASS") == "1" or os.environ.get("AGYIS_FENCE_BYPASS") == "1":  # agyis: no-mutant bypass check
        return []
    try:
        from harness.test_smells.assertion_evasion import audit_workspace_assertion_evasion
        if staged:
            return audit_workspace_assertion_evasion(workspace_root=effective_cwd, staged=True)
        return audit_workspace_assertion_evasion(workspace_root=effective_cwd)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS FENCE] Warning: Assertion evasion check failed: {exc}\n")
        return []


def _evaluate_stop_with_evasion(
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
    turn_id: str | None = None,
    brain_dir: Path | str | None = None,
    payload: dict | None = None,
    artifact_dir: Path | str | None = None,
) -> dict:
    """Delegate to evaluate_stop and enforce SM006 diff assertion-evasion check on test edits."""
    eff_ad = resolve_artifact_dir(payload, artifact_dir=artifact_dir, brain_dir=brain_dir)
    res = evaluate_stop(
        conv_id=conv_id, state_dir=state_dir, cwd=cwd, turn_id=turn_id,
        brain_dir=brain_dir, payload=payload, artifact_dir=eff_ad,
    )
    if res.get("decision") != "allow":
        return res
    if os.environ.get("AGYIS_COMPLETION_FENCE_DISABLED", "").lower() in ("1", "true", "yes"):
        return res
    if payload and (payload.get("continuationActive") or payload.get("error")):
        return res

    state = load_state(conv_id=conv_id, state_dir=state_dir)
    effective_cwd = cwd if cwd is not None else state.get("cwd")
    candidate_files = [
        f for f in dict.fromkeys(
            state.get("turn_modified_files", []) + state.get("last_modified_files", []) + state.get("session_modified_files", [])
        )
        if not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=eff_ad)
    ]
    if not any(is_test_file(f) or f == "<shell-mutation>" for f in candidate_files):
        return res

    smells = _check_assertion_evasion_smells(effective_cwd)
    if not smells:
        return res

    hard = [s for s in smells if getattr(s, "severity", "").lower() in ("hard_rejection", "error", "reject", "hard_reject")]
    for w in smells:
        if w not in hard:
            sys.stderr.write(f"[AGYIS FENCE] Warning ({w.rule_id}): {w.message} in {w.file_path}:{w.line_number}\n")
    if not hard:
        return res

    first = hard[0]
    block_count = state.get("block_count", 0)
    if block_count < 2:
        state["block_count"] = block_count + 1
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        return {
            "decision": "continue",
            "reason": (
                f"Anti-Synthetic Assertion Evasion Blocked ({first.rule_id} / assertion-evasion): "
                f"{first.message} in {first.file_path}:{first.line_number}. "
                "Restore deleted/weakened assertions or update the SUT alongside deliberate test changes "
                "(or document '# agyis: no-smell SM006')."
            ),
        }

    state["turn_mutated"] = False
    state["turn_modified_files"] = []
    state["block_count"] = 0
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    sys.stderr.write("[AGYIS FENCE] Anti-deadlock valve tripped after 2 assertion-evasion blocks.\n")
    return res


def _handle_pre_tool_commit_gate(cmd: str, payload: dict, conv_id: str, state_dir: Path | None, cwd: Path | str | None) -> dict | None:
    """Enforces full test suite, micro-mutation, and assertion-evasion checks before git commit / PR commands."""
    if is_commit_or_pr_command(cmd):
        sync_transcript_test_evidence(conv_id=conv_id, state_dir=state_dir, cwd=cwd, payload=payload)
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    effective_cwd = cwd if cwd is not None else state.get("cwd")
    gate_res = evaluate_commit_gate(state=state, effective_cwd=effective_cwd, payload=payload, cmd=cmd, state_dir=state_dir)
    if gate_res is not None:
        return gate_res
    if is_commit_or_pr_command(cmd):
        cmd_lower = (cmd or "").strip().lower()
        is_staged_commit = False
        if re.search(r"\bgit\s+commit\b", cmd_lower) and not re.search(r"(?:^|\s)(?:-[a-z]*a[a-z]*|--all)\b", cmd_lower):
            try:
                st_proc = subprocess.run(
                    ["git", "diff", "--cached", "--name-only"],
                    cwd=str(Path(effective_cwd or Path.cwd())),
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                is_staged_commit = st_proc.returncode == 0 and bool(st_proc.stdout.strip())
            except (subprocess.SubprocessError, OSError):
                is_staged_commit = False
        smells = _check_assertion_evasion_smells(effective_cwd, staged=is_staged_commit)
        hard = [s for s in smells if getattr(s, "severity", "").lower() in ("hard_rejection", "error", "reject", "hard_reject")]
        if hard:
            first = hard[0]
            return {
                "decision": "deny",
                "reason": (
                    f"Anti-Synthetic Assertion Evasion Blocked ({first.rule_id} / assertion-evasion): "
                    f"{first.message} in {first.file_path}:{first.line_number}."
                ),
            }
    return None


def _is_pre_tool_denied_by_guards(
    tool_name: str, tool_args: dict, payload: dict, cwd: Path | str | None,
) -> bool:
    """Checks read-only PreToolUse safety/drift guards so denied edits never dirty code_dirty."""
    if payload.get("decision") == "deny" or payload.get("denied") is True:
        return True
    try:
        from harness.hooks.anti_drift_hook import check_auditor_write_block, check_plan_mode_lock
        if check_plan_mode_lock(payload) is not None:
            return True
        if check_auditor_write_block(payload) is not None:
            return True
    except Exception as exc:
        sys.stderr.write(f"[AGYIS FENCE] Warning: PreToolUse drift precheck error: {exc}\n")
    try:
        from harness.hooks.anti_clobber import check_anti_clobber
        if check_anti_clobber(payload, cwd=cwd) is not None:
            return True
    except Exception as exc:
        sys.stderr.write(f"[AGYIS FENCE] Warning: PreToolUse anti-clobber precheck error: {exc}\n")
    try:
        from harness.hooks.command_safety_hook import DANGEROUS_PATTERNS, INTERACTIVE_COMMANDS, check_pause_safety
        ws_dir = Path(cwd) if cwd and Path(cwd).is_dir() else None
        p_dec, _ = check_pause_safety(tool_name, tool_args, workspace_dir=ws_dir)
        if p_dec == "deny":
            return True
        if tool_name in ("run_command", "execute_command", "bash"):
            cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or "").strip()
            if cmd:
                if any(re.search(pat, cmd) for pat in DANGEROUS_PATTERNS):
                    return True
                first_tok = cmd.split()[0].split("/")[-1]
                if first_tok in INTERACTIVE_COMMANDS:
                    return True
                from harness.hooks.resource_semaphore import check_memory_guard
                if check_memory_guard(cmd, workspace_dir=ws_dir) is not None:
                    return True
    except Exception as exc:
        sys.stderr.write(f"[AGYIS FENCE] Warning: PreToolUse safety precheck error: {exc}\n")
    return False


def _post_tool_has_error(payload: dict) -> bool:
    """Returns True when a PostToolUse payload indicates the tool invocation failed."""
    if payload.get("error") or payload.get("isError") is True or payload.get("is_error") is True:
        return True
    if str(payload.get("status", "")).strip().lower() in ("error", "failed"):
        return True
    ec = extract_exit_code(payload)
    if ec is not None and ec != 0:
        return True
    for k in ("toolResponse", "result", "toolOutput", "toolResult", "tool_result", "response"):
        sub = payload.get(k)
        if isinstance(sub, dict) and (
            bool(sub.get("error"))
            or bool(sub.get("isError"))
            or bool(sub.get("is_error"))
            or str(sub.get("status", "")).strip().lower() in ("error", "failed")
        ):
            return True
    return False


def _handle_post_tool_run_command(
    tool_name: str, tool_args: dict, payload: dict, cmd: str,
    conv_id: str, state_dir: Path | None, cwd: Path | str | None, turn_id: str | None,
    artifact_dir: Path | str | None = None,
) -> None:
    """Processes PostToolUse state updates for shell commands."""
    result_keys = ("toolResponse", "result", "toolOutput", "toolResult", "tool_result")
    has_result_fields = (
        any(payload.get(k) is not None for k in result_keys)
        or payload.get("exitCode") is not None
        or payload.get("exit_code") is not None
        or payload.get("returncode") is not None
        or payload.get("error") is not None
    )
    if not has_result_fields:
        check_shell_command_mutation(
            cmd, cwd=cwd, conv_id=conv_id, state_dir=state_dir, turn_id=turn_id, artifact_dir=artifact_dir
        )
        sync_transcript_test_evidence(conv_id=conv_id, state_dir=state_dir, cwd=cwd, payload=payload)
        return

    raw_out = str(next((payload.get(k) for k in result_keys if payload.get(k) is not None), "") or "")
    detached = check_background_task_detachment(tool_name, tool_args, raw_out, conv_id=conv_id, state_dir=state_dir, cwd=cwd)
    exit_code = extract_exit_code(payload)
    if exit_code is None:
        has_nested_err = any(
            isinstance(payload.get(k), dict)
            and (
                bool(payload[k].get("error"))
                or bool(payload[k].get("isError"))
                or bool(payload[k].get("is_error"))
                or str(payload[k].get("status", "")).strip().lower() in ("error", "failed")
            )
            for k in result_keys
        )
        if has_nested_err:
            exit_code = 1
        elif (
            not detached
            and not payload.get("error")
            and any(k in payload for k in result_keys)
        ):
            exit_code = 0
    if exit_code == 0 or (exit_code is None and not payload.get("error")):
        check_shell_command_mutation(
            cmd, cwd=cwd, conv_id=conv_id, state_dir=state_dir, turn_id=turn_id, artifact_dir=artifact_dir
        )
    if exit_code is not None and cmd:
        check_command_verification(cmd, exit_code=exit_code, conv_id=conv_id, state_dir=state_dir, cwd=cwd)
        if is_mutation_test_command(cmd):
            state = load_state(conv_id=conv_id, state_dir=state_dir)
            if exit_code == 0:  # agyis: no-mutant mutation exit check
                state["mutation_verified"] = True  # agyis: no-mutant record pass
                state["surviving_mutants"] = []
                state["last_mutation_timestamp"] = datetime.now(timezone.utc).isoformat()
            else:
                state["mutation_verified"] = False  # agyis: no-mutant record fail
                state["mutation_receipt"] = None
            save_state(state, conv_id=conv_id, state_dir=state_dir)  # agyis: no-mutant state persistence
        if exit_code == 0 and any(p in cmd.lower() for p in ("verify --spec", "verify-reconstruction", "agyis verify", "harness.cli verify")):
            clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)


def _infer_is_post_tool_event(payload: dict) -> bool:
    """Infers whether a hook payload represents a PostToolUse event."""
    event = str(payload.get("hookEventName") or payload.get("hookEvent") or payload.get("hook_event") or payload.get("event") or "").strip().lower()
    if "post" in event:
        return True
    if "pre" in event:
        return False
    return any(k in payload for k in (
        "error", "toolResponse", "tool_response", "toolOutput", "tool_output",
        "toolResult", "tool_result", "result", "response", "exitCode", "exit_code",
    ))


def _sync_active_turn_state(
    payload: dict, conv_id: str, state_dir: Path | None, cwd: Path | str | None, turn_id: str | None,
) -> str | None:
    """Resolves turn_id and resets per-turn mutation flags when transitioning turns."""
    resolved = resolve_turn_id(payload, conv_id=conv_id, cwd=cwd, turn_id=turn_id)
    if resolved is None:
        return None
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    active = state.get("active_turn_id")
    if active is not None and resolved != active:
        state.update({
            "active_turn_id": resolved,
            "turn_mutated": False,
            "turn_modified_files": [],
            "handoff_modified": False,
        })
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    elif active is None:
        state["active_turn_id"] = resolved
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    return resolved


def _extract_mutation_target(tool_args: dict) -> str:
    """Extracts the target file path from a code mutation tool's arguments."""
    for key in ("Path", "TargetFile", "FilePath", "AbsolutePath", "file_path", "path"):
        val = tool_args.get(key)
        if val:
            return val
    return ""


def _parse_post_tool_result_dict(payload: dict) -> dict:
    """Normalizes PostToolUse tool response fields into a dictionary."""
    raw_res = (
        payload.get("toolResponse")
        or payload.get("result")
        or payload.get("toolOutput")
        or payload.get("toolResult")
        or payload.get("tool_result")
        or {}
    )
    if isinstance(raw_res, str):
        try:
            parsed = json.loads(raw_res)
            res_dict = dict(parsed) if isinstance(parsed, dict) else {"output": raw_res}
        except (json.JSONDecodeError, ValueError):
            res_dict = {"output": raw_res}
    else:
        res_dict = dict(raw_res) if isinstance(raw_res, dict) else {}

    if payload.get("error") and "error" not in res_dict:
        res_dict["error"] = payload["error"]
    return res_dict


def _handle_tool_call_event(
    payload: dict, conv_id: str, state_dir: Path | None, cwd: Path | str | None, turn_id: str | None,
    artifact_dir: Path | str | None = None,
) -> dict:
    """Processes PreToolUse / PostToolUse hook payloads."""
    tool_call = payload.get("toolCall") or {}
    tool_name = tool_call.get("name", "")
    tool_args = tool_call.get("args") or {}
    if cwd is None:
        cwd = tool_args.get("Cwd") or tool_args.get("cwd")
    eff_ad = resolve_artifact_dir(payload, artifact_dir=artifact_dir)

    is_post = _infer_is_post_tool_event(payload)
    turn_id = _sync_active_turn_state(payload, conv_id, state_dir, cwd, turn_id)

    if not is_post:
        pre_check = check_pre_tool_use(tool_name=tool_name, tool_args=tool_args, payload=payload, conv_id=conv_id, state_dir=state_dir, cwd=cwd)
        if pre_check.get("decision") == "deny":
            return pre_check

    if tool_name in CODE_MUTATION_TOOLS:
        target = _extract_mutation_target(tool_args)
        if target:
            should_record = (
                not _is_pre_tool_denied_by_guards(tool_name, tool_args, payload, cwd)
                if not is_post
                else not _post_tool_has_error(payload)
            )
            if should_record:
                record_edit(target, conv_id=conv_id, state_dir=state_dir, cwd=cwd, turn_id=turn_id, artifact_dir=eff_ad)
    elif tool_name in ("run_command", "execute_command", "bash"):
        cmd = tool_args.get("CommandLine") or tool_args.get("command") or ""
        if not is_post and cmd:
            deny = _handle_pre_tool_commit_gate(cmd, payload, conv_id, state_dir, cwd)
            if deny is not None:
                return deny
            if not _is_pre_tool_denied_by_guards(tool_name, tool_args, payload, cwd):
                check_shell_command_mutation(
                    cmd, cwd=cwd, conv_id=conv_id, state_dir=state_dir, turn_id=turn_id, artifact_dir=eff_ad
                )
        elif is_post:
            _handle_post_tool_run_command(
                tool_name, tool_args, payload, cmd, conv_id, state_dir, cwd, turn_id, artifact_dir=eff_ad
            )
    elif is_post and (payload.get("transcriptPath") or payload.get("transcript_path")):
        sync_transcript_test_evidence(conv_id=conv_id, state_dir=state_dir, cwd=cwd, payload=payload)

    if is_post:
        handle_post_tool_use(tool_name, tool_args, _parse_post_tool_result_dict(payload), conv_id=conv_id, state_dir=state_dir)
        return {}
    return {"decision": "allow"}


def main() -> None:
    """CLI / hook entry point consuming protojson from stdin and writing to stdout."""
    try:
        if hasattr(sys.stdin, "buffer"):
            raw_stdin = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        else:
            raw_stdin = sys.stdin.read()
        if not raw_stdin.strip():
            print(json.dumps(strip_wire_keys(evaluate_stop("default"), allowed_keys=STOP_WIRE_KEYS)))
            return
        payload = json.loads(raw_stdin)
        if not isinstance(payload, dict):
            print(json.dumps(strip_wire_keys(evaluate_stop("default"), allowed_keys=STOP_WIRE_KEYS)))
            return
    except (json.JSONDecodeError, OSError, UnicodeDecodeError, ValueError):
        print(json.dumps({"decision": "allow"}))
        return

    conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    action = payload.get("action")
    ws_paths = payload.get("workspacePaths") or []
    cwd = payload.get("cwd") or payload.get("workspace") or payload.get("working_directory") or (ws_paths[0] if ws_paths else None)
    raw_sd = payload.get("state_dir") if "state_dir" in payload else payload.get("stateDir")
    state_dir = Path(raw_sd) if raw_sd is not None else None
    brain_dir = payload.get("brain_dir") or payload.get("brainDirectory") or payload.get("brainPath")
    artifact_dir = resolve_artifact_dir(payload, brain_dir=brain_dir)
    turn_id = resolve_turn_id(
        payload,
        conv_id=conv_id,
        brain_dir=brain_dir,
        cwd=cwd,
        turn_id=payload.get("turnId") or payload.get("turn_id"),
    )

    if action in ("record_edit", "record_verification", "task_completed", "check_command_verification", "clear_spec_dirty", "reset", "evaluate_stop"):
        result = _handle_action(action, payload, conv_id, state_dir, cwd, turn_id, brain_dir, artifact_dir=artifact_dir)
    elif "toolCall" in payload:
        result = strip_wire_keys(
            _handle_tool_call_event(payload, conv_id, state_dir, cwd, turn_id, artifact_dir=artifact_dir),
            allowed_keys=PRE_TOOL_WIRE_KEYS,
        )
    elif "command" in payload or "CommandLine" in payload:
        cmd = payload.get("command") or payload.get("CommandLine") or ""
        extracted = extract_exit_code(payload)
        matched = check_command_verification(cmd, exit_code=(extracted if extracted is not None else 0), conv_id=conv_id, state_dir=state_dir, cwd=cwd)
        result = {"status": "ok", "matched": matched, "state": load_state(conv_id=conv_id, state_dir=state_dir), "decision": "allow"}
    else:
        result = strip_wire_keys(
            _evaluate_stop_with_evasion(
                conv_id=conv_id, state_dir=state_dir, cwd=cwd, turn_id=turn_id,
                brain_dir=brain_dir, payload=payload, artifact_dir=artifact_dir,
            ),
            allowed_keys=STOP_WIRE_KEYS,
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
