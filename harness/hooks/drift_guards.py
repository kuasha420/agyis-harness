#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: PreToolUse Anti-Drift Role, Plan-Mode & Flight-Director Guards (Task 1.2A.3 / 1.2B.3).

Extracted modular guards for `anti_drift_hook.py`:
- File exemption predicates (`is_exempt_file`)
- Recursive shell mutation detection (`_is_mutating_shell_command`)
- Native Plan-Mode lock (`check_plan_mode_lock`)
- Live role & lineage write-block guard (`check_auditor_write_block`)
- Root Cockpit Flight Director anti-thrash guard (`check_flight_director_write_guard`, `reset_flight_director_edits`)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Optional

from harness.hooks.drift_auditor import (  # noqa: F401 - re-exported for backwards compatibility
    _BAD_REDIR_CHARS_RE,
    _BRANCHING_CF_RE,
    _CMD_START_MUTATION_RE,
    _CROSSTALK_DRIFT_CMD_RE,
    _FILE_REDIR_RE,
    _HARMLESS_REDIR_RE,
    _INLINE_FILE_WRITE_RE,
    _INPLACE_OR_GIT_MUTATION_RE,
    _MUTATION_TOOL_NAMES,
    _NESTED_SHELL_C_RE,
    _QUOTED_LITERAL_RE,
    _QUOTED_PLACEHOLDER_RE,
    _ROLE_EXTRACT_ENV_KEYS,
    _ROLE_EXTRACT_KEYS,
    _SHELL_ASSIGN_RE,
    _SHELL_READ_RE,
    _SHELL_UNSET_RE,
    _STRICT_VAR_RE,
    _SUBAGENTS_FALSE_ROLES,
    _expand_shell_expr,
    _extract_explicit_raw_role,
    _extract_target_file,
    _has_explicit_subagents_false,
    _is_exempt_redir_norm,
    _is_mutating_shell_command,
    _resolve_shell_redir_target,
    check_auditor_write_block,
    check_crosstalk_role_guard,
    is_exempt_file,
)
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import (
    _EPHEMERAL_CIDS,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
    save_sticky_role_state,
)
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.trajectory import ROLE_FLIGHT_DIRECTOR
from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id


def _resolve_client_surface(payload: dict) -> str:
    """Resolves explicit client_surface ('ide' / 'cli' / '') from payload, env, or Antigravity path."""
    for holder in (
        payload,
        *(pd for pk in ("metadata", "context") if isinstance((pd := payload.get(pk)), dict)),
    ):
        for key in ("client_surface", "clientSurface"):
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
    for env_key in ("ANTIGRAVITY_CLIENT_SURFACE", "AGYIS_CLIENT_SURFACE"):
        val = (os.environ.get(env_key) or "").strip().lower()
        if val:
            return val
    for path_key in ("transcriptPath", "transcript_path", "artifactDirectoryPath", "artifact_directory_path"):
        raw = payload.get(path_key)
        if isinstance(raw, str) and raw.strip():
            norm = raw.replace("\\", "/").lower()
            if "antigravity-cli" in norm:
                return "cli"
            if "/.gemini/antigravity/" in norm:
                return "ide"
    return ""


def check_plan_mode_lock(payload: dict) -> Optional[dict]:
    """
    PSL Native Plan-Mode Lock (ADR-031).

    Blocks code file modifications when the active CLI session is in Plan Mode (/plan).
    Exempts IDE sessions (`client_surface == 'ide'`) which do not use `exit_plan_mode`,
    as well as documentation, implementation_plan.md, and scratch/tmp files.
    """
    if not isinstance(payload, dict):
        return None

    if _resolve_client_surface(payload) == "ide":
        return None

    is_plan_mode = (
        payload.get("mode") == "plan"
        or payload.get("agent_mode") == "plan"
        or payload.get("agentMode") == "plan"
        or os.environ.get("ANTIGRAVITY_MODE") == "plan"
        or os.environ.get("AGY_MODE") == "plan"
        or os.environ.get("AGYIS_MODE") == "plan"
    )
    if not is_plan_mode:
        return None

    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name") or "" if isinstance(tool_call, dict) else ""
    if not tool_name:
        tool_name = payload.get("tool_name") or payload.get("action") or ""

    tool_lower = tool_name.strip().lower()
    if tool_lower in _MUTATION_TOOL_NAMES:
        target_path = _extract_target_file(payload)
        if target_path and is_exempt_file(target_path):
            return None
        return {
            "decision": "deny",
            "reason": (
                "[AGYIS PLAN LOCK] (ADR-031): Session is in Plan Mode (/plan). "
                "Code modifications are locked until plan approval."
            ),
        }

    if tool_lower in ("run_command", "execute_command", "bash"):
        tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        if not isinstance(tool_args, dict):
            tool_args = {}
        cmd = (
            tool_args.get("CommandLine")
            or tool_args.get("command")
            or payload.get("CommandLine")
            or payload.get("command")
            or ""
        )
        if _is_mutating_shell_command(str(cmd), allow_scratch=True):
            return {
                "decision": "deny",
                "reason": (
                    "[AGYIS PLAN LOCK] (ADR-031): Session is in Plan Mode (/plan). "
                    "Mutating shell commands are locked until plan approval."
                ),
            }

    return None


def check_flight_director_write_guard(payload: dict) -> Optional[dict]:
    """
    Flight Director Anti-Thrash Guard (Issue #92 / PSL-SPEC-2026-COCKPIT-DIRECTOR-001 Pillar 1).

    When the active role resolves to Flight Director / Cockpit Director, tracks
    continuous direct product code file modifications. If >3 product files are
    modified without delegation, logs stderr diagnostics and enqueues a bounded
    one-shot PreInvocation nudge (or denies when AGYIS_STRICT_FLIGHT_DIRECTOR=1).
    """
    if not isinstance(payload, dict):
        return None

    explicit_raw = _extract_explicit_raw_role(payload)
    conv_id = sanitize_conv_id(resolve_conv_and_brain(payload)[0])
    resolved_role, exact_agent = resolve_hook_role_and_agent(
        payload,
        role=explicit_raw or None,
        conv_id=conv_id,
        state_dir=get_state_dir(),
    )
    role = exact_agent or explicit_raw or resolved_role or ""
    r_lower = role.strip().lower().replace("-", "_")
    is_flight_director = (
        resolved_role == ROLE_FLIGHT_DIRECTOR
        or r_lower in ("flight_director", "cockpit_director", "cockpit", "role_flight_director")
        or "flight_director" in r_lower
        or "cockpit_director" in r_lower
    )
    if not is_flight_director:
        return None

    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name") if isinstance(tool_call, dict) else ""
    if not tool_name:
        tool_name = payload.get("tool_name") or payload.get("action") or ""
    tool_lower = tool_name.strip().lower()

    if tool_lower not in _MUTATION_TOOL_NAMES:
        return None

    target_path = _extract_target_file(payload)
    if not target_path or is_exempt_file(target_path):
        return None

    state_dir = get_state_dir()
    edits_file = state_dir / f"cockpit_direct_edits_{conv_id}.json"

    files_modified = set()
    if edits_file.exists():
        try:
            data = json.loads(edits_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                files_modified = set(data.get("files", []))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            sys.stderr.write(f"[AGYIS ANTI-DRIFT] Failed reading cockpit edits state: {exc}\n")
            files_modified = set()

    files_modified.add(target_path)
    try:
        atomic_write_json(edits_file, {"files": sorted(list(files_modified))})
    except OSError as exc:
        sys.stderr.write(f"[AGYIS ANTI-DRIFT] Failed writing cockpit edits state: {exc}\n")

    count = len(files_modified)
    if count > 3:
        strict = os.environ.get("AGYIS_STRICT_FLIGHT_DIRECTOR", "").strip().lower() in ("1", "true", "yes")
        reason = (
            f"[AGYIS FLIGHT DIRECTOR] Advisory: Root cockpit has modified {count} product code files "
            f"directly without delegating to a builder or specialist subagent. "
            f"The root cockpit is an Air Traffic Control Tower, not a construction site. "
            f"Delegate execution downstream to subagent-router to prevent context thrash."
        )
        emit_stderr_diagnostic(reason)
        if strict:
            return {
                "decision": "deny",
                "reason": reason,
            }
        enqueue_pending_advisory(conv_id, reason, state_dir=state_dir)
        return {"decision": "allow"}

    return None


def reset_flight_director_edits(conv_id: str = "default") -> None:
    """Resets the direct edit counter for a given conversation when subagent delegation occurs."""
    safe_conv = sanitize_conv_id(conv_id)
    state_dir = get_state_dir()
    edits_file = state_dir / f"cockpit_direct_edits_{safe_conv}.json"
    if edits_file.exists():
        try:
            edits_file.unlink()
        except OSError as exc:
            sys.stderr.write(f"[AGYIS ANTI-DRIFT] Failed resetting cockpit edits state: {exc}\n")


def mark_role_state_delegated(
    conv_id: str = "",
    *,
    payload: Optional[dict] = None,
    workspace_dir: Optional[Path] = None,
    brain_path: Optional[Path] = None,
) -> bool:
    """Atomically sets `has_delegated: True` in `role_state_<cid>.json` without clobbering pinned role fields."""
    eff_payload = payload if isinstance(payload, dict) else {}
    eff_cid, resolved_brain = resolve_conv_and_brain(eff_payload, conv_id)
    if not eff_cid or eff_cid in _EPHEMERAL_CIDS:
        return False

    ws_dir = workspace_dir
    if ws_dir is None:
        ws_paths = eff_payload.get("workspacePaths") or eff_payload.get("activeWorkspaces") or []
        raw_ws = ws_paths[0] if isinstance(ws_paths, (list, tuple)) and ws_paths else (
            eff_payload.get("workspace") or eff_payload.get("workspacePath") or eff_payload.get("cwd")
        )
        ws_str = raw_ws.get("path") if isinstance(raw_ws, dict) else raw_ws
        if isinstance(ws_str, str) and ws_str.strip():
            ws_dir = Path(os.path.expanduser(ws_str.strip()))

    eff_brain = brain_path or resolved_brain
    state_dir = resolve_cid_state_dir(eff_cid, workspace_dir=ws_dir, payload=eff_payload) or (
        eff_brain / ".agyis" if eff_brain is not None else None
    )
    fallback_dir = get_state_dir() / "checkpoints" / eff_cid
    if state_dir is None:
        state_dir = fallback_dir

    target_dir = state_dir
    existing = load_sticky_role_state(state_dir, eff_cid)
    if existing is None and fallback_dir != state_dir:
        fb_existing = load_sticky_role_state(fallback_dir, eff_cid)
        if isinstance(fb_existing, dict):
            target_dir = fallback_dir
            existing = fb_existing

    if isinstance(existing, dict):
        if existing.get("has_delegated") is True:
            return True
        updated = dict(existing)
        updated["has_delegated"] = True
    else:
        updated = {"conversation_id": eff_cid, "has_delegated": True}
    save_sticky_role_state(target_dir, updated)
    return True
