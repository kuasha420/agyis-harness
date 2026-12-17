#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: PreToolUse Anti-Drift Verification Gate (ADR-024)

Enforces plan boundaries by intercepting file modifications (write_to_file,
replace_file_content, edit_file) and checking them against declared file targets
in the active implementation plan (e.g. implementation_plan.md).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, List, Optional, Tuple

from harness.hooks.anti_clobber import check_anti_clobber
from harness.hooks.drift_guards import (
    _MUTATION_TOOL_NAMES,
    _extract_target_file,
    _is_mutating_shell_command,
    check_auditor_write_block,
    check_flight_director_write_guard,
    check_plan_mode_lock,
    is_exempt_file,
    mark_role_state_delegated,
    reset_flight_director_edits,
)
from harness.hooks.drift_validators import (
    CLUSTER_TABLE_PATTERNS,
    check_ledger_cluster_tables,
    check_ledger_persona_truth,
    get_proof_file,
    has_cluster_status_table,
    has_telemetry_proof,
    record_telemetry_proof,
)
from harness.hooks.resource_semaphore import check_memory_guard
from harness.hooks.role_pinning import resolve_conv_and_brain
from harness.hooks.wire_compat import PRE_TOOL_WIRE_KEYS, strip_wire_keys
from harness.utils.plan_parser import (
    COMMON_FILE_EXTENSIONS,
    EXCLUDED_WORDS,
    SPECIAL_FILENAMES,
    _add_indexed_path,
    _is_candidate_filepath,
    extract_plan_files,
    find_active_plan,
    is_plan_completed,
    parse_plan_files,
)
from harness.utils.state import get_state_dir

# Pluggable modular domain validators (ADR-014 / ADR-031)
DRIFT_VALIDATORS: List[Callable[..., Optional[dict]]] = [
    check_ledger_cluster_tables,
    check_ledger_persona_truth,
]

__all__ = [
    "COMMON_FILE_EXTENSIONS",
    "SPECIAL_FILENAMES",
    "EXCLUDED_WORDS",
    "_is_candidate_filepath",
    "_add_indexed_path",
    "extract_plan_files",
    "parse_plan_files",
    "get_state_dir",
    "CLUSTER_TABLE_PATTERNS",
    "get_proof_file",
    "record_telemetry_proof",
    "has_telemetry_proof",
    "has_cluster_status_table",
    "check_ledger_cluster_tables",
    "check_ledger_persona_truth",
    "DRIFT_VALIDATORS",
    "is_exempt_file",
    "check_drift",
    "check_plan_mode_lock",
    "check_auditor_write_block",
    "check_flight_director_write_guard",
    "mark_role_state_delegated",
    "reset_flight_director_edits",
    "_is_mutating_shell_command",
    "_extract_target_file",
    "_MUTATION_TOOL_NAMES",
    "find_active_plan",
    "is_plan_completed",
    "main",
]


def check_drift(target_file: str, plan_files: set[str], strict: bool = False) -> dict:
    """
    Evaluates whether modifying target_file constitutes plan drift.

    Returns:
        {"decision": "allow"} when target_file is declared or exempt.
        {"decision": "ask", "reason": ...} when undeclared and strict mode is active.
        {"decision": "allow", "reason": ...} when undeclared under default non-strict mode.
    """
    if not target_file:
        return {"decision": "allow"}

    if is_exempt_file(target_file):
        return {"decision": "allow"}

    if not plan_files:
        return {"decision": "allow"}

    target_clean = target_file.replace("\\", "/").strip()
    target_name = Path(target_clean).name

    # 1. Exact match or basename match
    if target_clean in plan_files or target_clean.lstrip("/") in plan_files or target_name in plan_files:
        return {"decision": "allow"}

    # 2. Suffix / relative match
    for pf in plan_files:
        pf_clean = pf.replace("\\", "/").strip().lstrip("/")
        tgt_stripped = target_clean.lstrip("/")
        if tgt_stripped == pf_clean:
            return {"decision": "allow"}
        if tgt_stripped.endswith("/" + pf_clean):
            return {"decision": "allow"}
        if pf_clean.endswith("/" + tgt_stripped):
            return {"decision": "allow"}

    # Undeclared file detected
    is_strict = strict or (os.environ.get("AGYIS_STRICT_ANTI_DRIFT", "").strip().lower() in ("1", "true", "yes"))

    if is_strict:
        return {
            "decision": "ask",
            "reason": (
                f"[AGYIS ANTI-DRIFT] Gate: Target file '{target_file}' is not listed in implementation_plan.md. "
                "Please confirm intentional edit."
            ),
        }
    else:
        return {
            "decision": "allow",
            "reason": (
                f"[AGYIS ANTI-DRIFT] Notice: Target file '{target_file}' was not declared in implementation_plan.md; "
                "permitted under non-strict mode."
            ),
        }


def _read_stdin_payload() -> Optional[dict]:
    """Reads and validates protojson dict from stdin, returning None on allow-fast cases."""
    try:
        raw_stdin = sys.stdin.read()
        if not raw_stdin.strip():
            return None
        payload = json.loads(raw_stdin)
        return payload if isinstance(payload, dict) else None
    except Exception as exc:
        print(f"[AGYIS ANTI-DRIFT] Error parsing stdin: {exc}", file=sys.stderr)
        return None


def _dispatch_ipc_action(action: str, payload: dict) -> Optional[dict]:
    """Handles direct IPC/testing action overrides and returns serialized decision payload."""
    if action == "check_auditor_write_block":
        result = check_auditor_write_block(payload)
        return strip_wire_keys(result or {"decision": "allow"}, allowed_keys=PRE_TOOL_WIRE_KEYS)
    if action == "check_flight_director_write_guard":
        result = check_flight_director_write_guard(payload)
        return strip_wire_keys(result or {"decision": "allow"}, allowed_keys=PRE_TOOL_WIRE_KEYS)
    if action == "reset_flight_director_edits":
        reset_flight_director_edits(conv_id=resolve_conv_and_brain(payload)[0])
        return {"status": "ok", "reset": True}
    if action == "check_drift":
        target = payload.get("target_file", "")
        plan_files = set(payload.get("plan_files", []))
        strict = bool(payload.get("strict", False))
        return check_drift(target, plan_files, strict=strict)
    if action == "record_telemetry_proof":
        command = payload.get("command") or payload.get("CommandLine") or ""
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
        return {"status": "ok", "recorded": record_telemetry_proof(command, conv_id=conv_id)}
    if action == "has_telemetry_proof":
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
        return {"status": "ok", "verified": has_telemetry_proof(conv_id=conv_id, payload=payload)}
    if action in ("check_ledger", "check_ledger_cluster_tables"):
        target = payload.get("target_file", "")
        content = payload.get("content", "")
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
        return check_ledger_cluster_tables(target, content, conv_id=conv_id, payload=payload) or {"decision": "allow"}
    return None


def _run_pre_tool_guards(
    payload: dict,
    workspace_root: Optional[str],
) -> Tuple[Optional[dict], Optional[dict]]:
    """Runs Phase 0-0.7 pre-tool guards; returns (early_decision, fd_guard)."""
    plan_mode_block = check_plan_mode_lock(payload)
    if plan_mode_block:
        return plan_mode_block, None

    write_block = check_auditor_write_block(payload)
    if write_block:
        return write_block, None

    fd_guard = check_flight_director_write_guard(payload)
    if fd_guard and fd_guard.get("decision") == "deny":
        return fd_guard, None

    clobber_block = check_anti_clobber(payload, workspace_dir=workspace_root)
    if clobber_block and clobber_block.get("decision") == "deny":
        return strip_wire_keys(clobber_block, allowed_keys=PRE_TOOL_WIRE_KEYS), None

    return None, fd_guard


def _handle_delegation_and_shell(
    payload: dict,
    workspace_root: Optional[str],
    conv_id: Any,
) -> Tuple[dict, Optional[dict]]:
    """Tracks delegation state resets and checks shell command telemetry/memory guards."""
    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name", "") if isinstance(tool_call, dict) else ""
    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
    if not isinstance(tool_args, dict):
        tool_args = {}

    tool_lower = str(tool_name).strip().lower()
    tool_action = str(tool_args.get("action") or tool_args.get("Action") or "").strip().lower()
    if (
        tool_lower in ("invoke_subagent", "run_workflow")
        or (tool_lower in ("swarm", "swarm_manage") and tool_action in ("add", ""))
        or (tool_lower == "manage_subagents" and tool_action in ("spawn", "create", "start", "add", "launch", ""))
    ):
        delegated_cid, delegated_brain = resolve_conv_and_brain(payload)
        reset_flight_director_edits(conv_id=delegated_cid)
        ws_dir = Path(os.path.expanduser(workspace_root.strip())) if isinstance(workspace_root, str) and workspace_root.strip() else None
        mark_role_state_delegated(
            conv_id=delegated_cid,
            payload=payload,
            workspace_dir=ws_dir,
            brain_path=delegated_brain,
        )

    if tool_lower in ("run_command", "execute_command", "bash"):
        cmd = tool_args.get("CommandLine") or tool_args.get("command") or ""
        if cmd:
            record_telemetry_proof(cmd, conv_id=str(conv_id or "default"))
            mem_block = check_memory_guard(cmd, workspace_dir=workspace_root)
            if mem_block and mem_block.get("decision") == "deny":
                return tool_args, strip_wire_keys(mem_block, allowed_keys=PRE_TOOL_WIRE_KEYS)

    return tool_args, None


def _extract_edit_content(tool_args: dict, payload: dict) -> str:
    """Extracts candidate written/edited content from tool arguments or top-level payload."""
    for src in (tool_args, payload):
        for key in ("Content", "Replacement", "CodeContent", "ReplacementContent", "content"):
            val = src.get(key)
            if val:
                return val
    return ""


def _evaluate_plan_drift_decision(
    target_file: str,
    content: str,
    conv_id: Any,
    workspace_root: Optional[str],
    artifact_dir: Any,
    payload: dict,
    fd_guard: Optional[dict],
) -> dict:
    """Evaluates domain drift validators and implementation_plan.md boundaries."""
    for validator in DRIFT_VALIDATORS:
        block = validator(
            target_file,
            content,
            conv_id=str(conv_id or "default"),
            workspace=workspace_root,
            payload=payload,
        )
        if block:
            return block

    fallback = strip_wire_keys(fd_guard or {"decision": "allow"}, allowed_keys=PRE_TOOL_WIRE_KEYS)
    plan_path = find_active_plan(conv_id=conv_id, workspace_root=workspace_root, brain_dir=artifact_dir)
    if not plan_path or not plan_path.is_file():
        return fallback

    try:
        plan_content = plan_path.read_text(encoding="utf-8")
    except OSError:
        return fallback

    try:
        plan_files = parse_plan_files(plan_content)
    except Exception as exc:
        print(f"[AGYIS ANTI-DRIFT] Error parsing plan files: {exc}", file=sys.stderr)
        return fallback

    strict = os.environ.get("AGYIS_STRICT_ANTI_DRIFT", "").strip().lower() in ("1", "true", "yes")
    result = check_drift(target_file, plan_files, strict=strict)
    return strip_wire_keys(result, allowed_keys=PRE_TOOL_WIRE_KEYS)


def main() -> None:
    """PreToolUse anti-drift entry point consuming protojson from stdin."""
    payload = _read_stdin_payload()
    if payload is None:
        print(json.dumps({"decision": "allow"}))
        return

    action = payload.get("action")
    if isinstance(action, str):
        ipc_result = _dispatch_ipc_action(action, payload)
        if ipc_result is not None:
            print(json.dumps(ipc_result))
            return

    conv_id = payload.get("conversationId") or payload.get("conversation_id")
    workspace_paths = payload.get("workspacePaths") or []
    workspace_root = workspace_paths[0] if workspace_paths else None
    artifact_dir = payload.get("artifactDirectoryPath")

    early_block, fd_guard = _run_pre_tool_guards(payload, workspace_root)
    if early_block is not None:
        print(json.dumps(early_block))
        return

    tool_args, mem_block = _handle_delegation_and_shell(payload, workspace_root, conv_id)
    if mem_block is not None:
        print(json.dumps(mem_block))
        return

    target_file = _extract_target_file(payload)
    if not target_file:
        print(json.dumps({"decision": "allow"}))
        return

    content = _extract_edit_content(tool_args, payload)
    decision = _evaluate_plan_drift_decision(
        target_file, content, conv_id, workspace_root, artifact_dir, payload, fd_guard
    )
    print(json.dumps(decision))


if __name__ == "__main__":
    main()
