#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: Auditor Write-Block, Crosstalk Role & Shell-Mutation Guards.

Extracted from `drift_guards.py` for modular complexity and AFF compliance:
- File exemption predicates (`is_exempt_file`)
- Re-exported recursive shell mutation detection (`_is_mutating_shell_command`)
- Crosstalk role advisory guard (`check_crosstalk_role_guard`)
- Live role & lineage write-block guard (`check_auditor_write_block`)
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Dict, Optional, Tuple

from harness.hooks.drift_shell_guard import (  # noqa: F401 - re-exported for backwards compatibility
    _BAD_REDIR_CHARS_RE,
    _BRANCHING_CF_RE,
    _CMD_START_MUTATION_HARD_RE,
    _CMD_START_MUTATION_RE,
    _FILE_REDIR_RE,
    _HARMLESS_REDIR_RE,
    _INLINE_FILE_WRITE_RE,
    _INPLACE_OR_GIT_MUTATION_RE,
    _NESTED_SHELL_C_RE,
    _QUOTED_LITERAL_RE,
    _QUOTED_PLACEHOLDER_RE,
    _SCRATCH_FILE_OP_BINS,
    _SCRATCH_FILE_OP_RE,
    _SHELL_ASSIGN_RE,
    _SHELL_READ_RE,
    _SHELL_UNSET_RE,
    _STRICT_VAR_RE,
    _are_mkdir_segments_exempt,
    _are_scratch_file_op_segments_exempt,
    _expand_shell_expr,
    _extract_scratch_roots,
    _is_exempt_redir_norm,
    _is_exempt_scratch_dir_norm,
    _is_exempt_scratch_target_norm,
    _is_mutating_shell_command,
    _is_under_scratch_roots,
    _mask_shell_quotes,
    _norm_posix_path,
    _resolve_shell_redir_target,
    _strip_dot_slash,
)
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import _WRAPPER_AGENT_NAMES
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.utils.state import get_state_dir

_MUTATION_TOOL_NAMES = frozenset({
    "write_file", "edit_file", "create_file", "insert_edit_into_file",
    "write_to_file", "replace_file_content", "multi_replace_file_content",
})
_ROLE_EXTRACT_KEYS = (
    "subagent_role", "subagentRole", "agent_role", "agentRole",
    "agent_type", "agentType", "role", "agent_name", "agentName", "agent",
)
_ROLE_EXTRACT_ENV_KEYS = (
    "AGYIS_SUBAGENT_ROLE", "AGYIS_AGENT_ROLE", "AGYIS_ROLE", "AGYIS_AGENT_NAME", "ANTIGRAVITY_AGENT_ROLE",
)
_CROSSTALK_DRIFT_CMD_RE = re.compile(
    r"(?:"
    r"(?:(?:exa\.)?language_server_pb\.)?ConversationService/"
    r"(?:DeleteConversation|CreateConversation|UpdateConversation|GetConversation|ListConversations)"
    r"|(?:(?:exa\.)?language_server_pb\.)?LanguageServerService/SendUserCascadeMessage"
    r"|\bagentapi\s+(?:send-message|new-conversation)\b"
    r"|\bagyis(?:\.py)?\s+crosstalk\s+(?:handoff|send|archive)\b"
    r")",
    re.I,
)
_SUBAGENTS_FALSE_ROLES = frozenset({
    "auditor", "harness_auditor", "agyis_auditor", "forensic_auditor", "qa", "qa_verifier",
    "reviewer", "harness_reviewer", "agyis_reviewer", "inspector", "hammer",
    "investigator", "agyis_investigator", "detective", "forensic",
    "custodian", "harness_custodian", "agyis_custodian", "git_custodian", "commit_gate",
    "builder", "worker", "implementer", "harness_builder", "agyis_builder", "executioner",
})

_EXACT_ROLE_BUCKETS: Dict[str, frozenset[str]] = {
    "investigator": frozenset({"investigator", "agyis_investigator", "detective", "forensic"}),
    "regent": frozenset({"regent", "regent_governor", "agyis_regent"}),
    "auditor": frozenset({"auditor", "harness_auditor", "agyis_auditor", "qa_verifier", "qa", "research"}),
    "planner": frozenset({"planner", "agyis_planner", "designer", "researcher"}),
    "coordinator": frozenset({"coordinator", "agyis_coordinator", "orchestrator", "swarm_lead", "swarm_orchestrator"}),
    "reviewer": frozenset({"hammer", "reviewer", "inspector", "harness_reviewer", "agyis_reviewer"}),
    "custodian": frozenset({"custodian", "harness_custodian", "agyis_custodian", "git_custodian", "commit_gate"}),
    "main": frozenset({"main", "lead", "architect", "agyis_architect"}),
    "builder": frozenset({"builder", "worker", "implementer", "harness_builder", "agyis_builder", "executioner", "deep_execution"}),
}
_SUBSTR_ROLE_TOKENS: Dict[str, Tuple[str, ...]] = {
    "investigator": ("investigator", "detective"),
    "regent": ("regent_governor", "agyis_regent"),
    "auditor": ("auditor",),
    "planner": ("planner",),
    "coordinator": ("coordinator",),
    "reviewer": ("reviewer",),
    "custodian": ("custodian",),
    "main": ("master", "agyis_architect"),
    "builder": ("builder",),
}
_OVERRIDE_EXPLICIT_ROLES = frozenset({"deep_execution", "forensic_auditor", "swarm_orchestrator", "flight_director"})


def is_exempt_file(path_str: str) -> bool:
    """Returns True for markdown/docs, artifact dirs, brain dirs, and temporary scratch/tmp paths."""
    if not path_str or not path_str.strip():
        return True
    p = Path(path_str)
    if p.suffix.lower() in (".md", ".markdown", ".txt", ".rst", ".adoc"):
        return True
    norm = path_str.replace("\\", "/").lower()
    exempt_patterns = (
        ".agents/artifacts/", "scratch/", "/scratch/", "tmp/", "/tmp/",
        ".system_generated/", "/brain/", ".gemini/antigravity/",
    )
    if any(pat in norm or norm.startswith(pat.lstrip("/")) for pat in exempt_patterns):
        return True
    return any(part.lower() in ("scratch", "tmp") for part in p.parts)


def _extract_target_file(payload: dict) -> str:
    """Extracts target file path from tool arguments or payload."""
    tool_call = payload.get("toolCall", {})
    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
    if not isinstance(tool_args, dict):
        tool_args = {}
    keys = ("Path", "TargetFile", "target_file", "FilePath", "file_path", "AbsolutePath", "path")
    target = next((v for src in (tool_args, payload) for k in keys if (v := src.get(k))), "")
    return str(target).strip()


def _extract_explicit_raw_role(payload: dict) -> str:
    """Extracts raw non-wrapper role/agent string from payload keys or environment variables."""
    for key in _ROLE_EXTRACT_KEYS:
        val = payload.get(key)
        if isinstance(val, str) and val.strip() and val.strip().lower() not in _WRAPPER_AGENT_NAMES:
            return val.strip()
    for env_key in _ROLE_EXTRACT_ENV_KEYS:
        val = os.environ.get(env_key)
        if isinstance(val, str) and val.strip() and val.strip().lower() not in _WRAPPER_AGENT_NAMES:
            return val.strip()
    return ""


def _has_explicit_subagents_false(payload: dict) -> bool:
    """Returns True when payload explicitly marks subagents delegation disabled."""
    if payload.get("subagents") is False:
        return True
    for key in ("permissions", "agent_meta", "agentMeta", "subagent", "agent"):
        nested = payload.get(key)
        if isinstance(nested, dict) and nested.get("subagents") is False:
            return True
    return False


def check_crosstalk_role_guard(
    payload: dict,
    *,
    role: Optional[str] = None,
    exact_agent: Optional[str] = None,
    explicit_raw: str = "",
    conv_id: Optional[str] = None,
) -> Optional[dict]:
    """Advisory-only (D6) role-boundary check for cross-thread shell patterns; never denies."""
    if not isinstance(payload, dict):
        return None
    tool_call = payload.get("toolCall", {})
    tool_name = (tool_call.get("name") or "" if isinstance(tool_call, dict) else "") or payload.get("tool_name") or payload.get("action") or ""
    if tool_name.strip().lower() not in ("run_command", "execute_command", "bash"):
        return None
    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) and isinstance(tool_call.get("args"), dict) else {}
    cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or payload.get("CommandLine") or payload.get("command") or "")
    if not cmd or not _CROSSTALK_DRIFT_CMD_RE.search(cmd):
        return None
    if conv_id is None:
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    if role is None:
        explicit_raw = explicit_raw or _extract_explicit_raw_role(payload)
        resolved_role, exact_agent = resolve_hook_role_and_agent(payload, role=explicit_raw or None, conv_id=conv_id, state_dir=get_state_dir())
        role = explicit_raw or exact_agent or resolved_role or ""
    r_lower = role.strip().lower().replace("-", "_")
    explicit_subagents_false = _has_explicit_subagents_false(payload)
    is_regent_role = r_lower in _EXACT_ROLE_BUCKETS["regent"] or any(
        tok in r_lower for tok in _SUBSTR_ROLE_TOKENS["regent"]
    )
    if (
        is_regent_role
        or any(tok in r_lower for tok in ("coordinator", "planner", "architect", "orchestrator", "flight_director"))
    ) and not explicit_subagents_false:
        return None
    is_restricted = (
        r_lower in _SUBAGENTS_FALSE_ROLES
        or any(tok in r_lower for tok in ("auditor", "reviewer", "investigator", "custodian"))
        or ("builder" in r_lower and bool(exact_agent or explicit_raw))
    )
    if not (explicit_subagents_false or is_restricted):
        return None
    display_role = role or "subagents:false"
    reason = (
        f"[AGYIS CROSSTALK ROLE ADVISORY] Restricted/non-spawning role '{display_role}' "
        "invoked cross-thread control in a shell command. Return findings to your coordinator "
        "or let an orchestrator drive `agyis crosstalk` rather than raw ConversationService/agentapi RPCs (advisory-only, D6)."
    )
    user_md = (
        f"**[Agyis Crosstalk Role Advisory]** Role `{display_role}` (`subagents: false`) "
        "invoked cross-thread RPC/CLI via shell — allowed (D6 advisory-only)."
    )
    emit_stderr_diagnostic(reason)
    enqueue_pending_advisory(conv_id, reason, state_dir=get_state_dir(), user_markdown=user_md)
    return {"decision": "allow", "reason": reason}


def _resolve_effective_role(payload: dict) -> Tuple[str, str, str, str]:
    """Resolves (effective_role, exact_agent, explicit_raw, conv_id) for write-block checks."""
    explicit_raw = _extract_explicit_raw_role(payload)
    conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    resolved_role, exact_agent = resolve_hook_role_and_agent(
        payload,
        role=explicit_raw or None,
        conv_id=conv_id,
        state_dir=get_state_dir(),
    )
    eff_exact = exact_agent if (exact_agent and exact_agent.strip().lower() not in _WRAPPER_AGENT_NAMES) else ""
    eff_explicit = explicit_raw if (explicit_raw and explicit_raw.strip().lower() not in _WRAPPER_AGENT_NAMES) else ""
    if eff_exact and (not eff_explicit or eff_explicit.strip().lower() in _OVERRIDE_EXPLICIT_ROLES):
        role = eff_exact
    else:
        role = eff_explicit or eff_exact or resolved_role or exact_agent or explicit_raw or ""
    return role, exact_agent, explicit_raw, conv_id


def _classify_role_flags(role: str, payload: dict) -> Dict[str, bool]:
    """Classifies normalized role string and explicit write permissions into guard flags."""
    r_lower = role.strip().lower().replace("-", "_")
    flags: Dict[str, bool] = {}
    for bucket, exact_set in _EXACT_ROLE_BUCKETS.items():
        substrs = _SUBSTR_ROLE_TOKENS[bucket]
        flags[bucket] = r_lower in exact_set or any(tok in r_lower for tok in substrs)
    perms = payload.get("permissions")
    flags["explicit_write_false"] = (
        payload.get("write") is False
        or payload.get("can_write") is False
        or (isinstance(perms, dict) and perms.get("write") is False)
    )
    return flags


def _evaluate_mutation_tool_block(payload: dict, role: str, flags: Dict[str, bool]) -> Optional[dict]:
    """Evaluates file-mutation tool blocks for read-only / artifact-only roles."""
    target_path = _extract_target_file(payload)
    if flags["regent"]:
        if target_path and is_exempt_file(target_path):
            return None
        return {
            "decision": "deny",
            "reason": "[AGYIS WRITE GUARD] Regent Invariant: regent is strictly zero-mutation on repository files and can only write to artifacts or scratch.",
        }
    if flags["investigator"]:
        if target_path and is_exempt_file(target_path):
            return None
        return {
            "decision": "deny",
            "reason": "[AGYIS WRITE GUARD] Investigator Invariant: investigator is strictly read-only on product code and can only write to scratch or artifacts.",
        }
    if flags["planner"] or flags["coordinator"]:
        if target_path and is_exempt_file(target_path):
            return None
        agent_type = "coordinator" if flags["coordinator"] else "planner"
        return {
            "decision": "deny",
            "reason": f"[AGYIS WRITE GUARD] {role or agent_type} is artifact-only and cannot mutate code files directly.",
        }
    if flags["auditor"]:
        if target_path and is_exempt_file(target_path):
            return None
        reason = "[AGYIS WRITE GUARD] Auditor Invariant: auditor is strictly verification-only and cannot mutate files."
    elif flags["custodian"]:
        reason = "[AGYIS WRITE GUARD] Custodian Invariant: custodian is strictly git commit gate / workspace hygiene and cannot mutate code files directly."
    else:
        reason = f"[AGYIS WRITE GUARD] agent '{role or 'agent'}' has write: false and cannot mutate files."
    return {"decision": "deny", "reason": reason}


def _evaluate_shell_tool_block(
    payload: dict, tool_call: object, role: str, flags: Dict[str, bool], exact_agent: str, explicit_raw: str, conv_id: str,
) -> Optional[dict]:
    """Evaluates mutating shell commands and crosstalk role advisories for restricted roles."""
    shell_restricted = any(flags[k] for k in ("reviewer", "planner", "coordinator", "auditor", "investigator", "regent", "explicit_write_false"))
    if not flags["custodian"] and shell_restricted:
        tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) and isinstance(tool_call.get("args"), dict) else {}
        cmd = tool_args.get("CommandLine") or tool_args.get("command") or payload.get("CommandLine") or payload.get("command") or ""
        allow_scratch = (flags["investigator"] or flags["coordinator"] or flags["regent"]) and not (
            flags["reviewer"] or flags["planner"] or flags["auditor"] or flags["explicit_write_false"]
        )
        scratch_roots = _extract_scratch_roots(payload) if allow_scratch else None
        ws_raw = payload.get("workspacePaths") or payload.get("workspace_paths") or []
        raw_denied = [
            Path(os.path.expanduser(s.strip()))
            for s in (
                *(item.get("path") if isinstance(item, dict) else item for item in (ws_raw if isinstance(ws_raw, (list, tuple)) else ())),
                *(payload.get(k) for k in ("workspacePath", "workspace", "cwd")),
            )
            if isinstance(s, str) and s.strip()
        ]
        denied_list = []
        for p in raw_denied:
            denied_list.append(str(p))
            try:
                denied_list.append(str(p.resolve()))
            except OSError:
                pass
        denied_roots = list(dict.fromkeys(denied_list)) or None
        if _is_mutating_shell_command(cmd, allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots):
            return {
                "decision": "deny",
                "reason": (
                    f"[AGYIS SHELL GUARD] Agent role '{role or 'agent'}' is restricted from executing "
                    "mutating shell commands (filesystem modifications, git write operations, or unexempted output redirections)."
                ),
            }
    return check_crosstalk_role_guard(payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id)


def check_auditor_write_block(payload: dict) -> Optional[dict]:
    """PSL PreToolUse Write-Block Guard (ADR-024 / ADR-025) for read-only and artifact-only roles."""
    if not isinstance(payload, dict):
        return None
    role, exact_agent, explicit_raw, conv_id = _resolve_effective_role(payload)
    flags = _classify_role_flags(role, payload)
    if (flags["builder"] or flags["main"]) and not flags["explicit_write_false"]:
        if not flags["main"] or _has_explicit_subagents_false(payload):
            return check_crosstalk_role_guard(payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id)
        return None
    should_block = any(flags[k] for k in ("investigator", "regent", "auditor", "planner", "coordinator", "reviewer", "custodian", "explicit_write_false"))
    if not should_block:
        return check_crosstalk_role_guard(payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id)
    tool_call = payload.get("toolCall", {})
    tool_name = (tool_call.get("name") or "" if isinstance(tool_call, dict) else "") or payload.get("tool_name") or payload.get("action") or ""
    tool_lower = tool_name.strip().lower()
    if tool_lower in _MUTATION_TOOL_NAMES:
        return _evaluate_mutation_tool_block(payload, role, flags)
    if tool_lower in ("run_command", "execute_command", "bash"):
        return _evaluate_shell_tool_block(payload, tool_call, role, flags, exact_agent, explicit_raw, conv_id)
    return None
