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
import re
import sys
from typing import Dict, List, Optional, Tuple

from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import (
    _EPHEMERAL_CIDS,
    _WRAPPER_AGENT_NAMES,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
    save_sticky_role_state,
)
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.trajectory import ROLE_FLIGHT_DIRECTOR
from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id

_MUTATION_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "create_file",
    "insert_edit_into_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
})

_HARMLESS_REDIR_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])[12])?>&\s*(?:[12]\b|-)"
    r"|(?:(?<![A-Za-z0-9_])[12]|&)?>{1,2}\s*/dev/null(?=$|[\s;&|)])"
)
_QUOTED_LITERAL_RE = re.compile(r"'[^']*'|\"(?:\\.|[^\"])*\"")
_CMD_START_MUTATION_RE = re.compile(
    r"(?:^|[;&|()]\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:rm|rmdir|mv|cp|touch|mkdir|chmod|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_INPLACE_OR_GIT_MUTATION_RE = re.compile(
    r"\bsed\s+(?:-[a-zA-Z]*i|--in-place)\b"
    r"|\bperl\s+-[a-zA-Z]*i\b"
    r"|\bgit\s+(?:add|commit|push|reset|rebase|merge|cherry-pick|stash|clean|apply|restore|checkout\s+--|tag|branch\s+-[dDmM])\b",
    re.I,
)
_INLINE_FILE_WRITE_RE = re.compile(
    r"(?:\bpython3?(?:\.\d+)?\s+(?:-[^\s]+\s+)*-c\b.*?"
    r"(?:write_text|write_bytes|os\.remove|os\.unlink|os\.replace|os\.rename|os\.mkdir|os\.makedirs|os\.chmod|os\.chown"
    r"|\.unlink\s*\(|Path\([^)]*\)\.(?:rename|replace|mkdir|rmdir|touch|write_text|write_bytes)\s*\(|shutil\."
    r"|open\([^)]*(?:,\s*['\"][^'\"]*[wax+]|\bmode\s*=\s*['\"][^'\"]*[wax+]))"
    r"|\bnode\s+(?:-[^\s]+\s+)*-e\b.*?(?:fs\.writeFile(?:Sync)?|fs\.appendFile(?:Sync)?|fs\.rm(?:Sync)?|fs\.unlink(?:Sync)?|fs\.mkdir(?:Sync)?|fs\.rename(?:Sync)?))",
    re.I | re.DOTALL,
)
_NESTED_SHELL_C_RE = re.compile(
    r"(?:^|[;&|(\n]\s*)(?:(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)*"
    r"(?:/[^\s]+/)?\b(?:bash|sh|zsh|dash)\b(?:\s+(?!-c\b)[^\s;|&]+)*\s+-[a-zA-Z]*c\b\s*"
    r"(?:\$?'([^']*)'|\$?\"((?:\\.|[^\"\\])*)\")",
    re.I | re.DOTALL,
)
_FILE_REDIR_RE = re.compile(r"(?:(?<![A-Za-z0-9_])[12]|&)?>{1,2}\s*([^\s;&|&]+)")
_QUOTED_PLACEHOLDER_RE = re.compile(r"__Q(\d+)__")
_SHELL_ASSIGN_RE = re.compile(
    r"(?:^|[;&|\n(\s])(?:(?:export|local|declare(?:\s+-[a-zA-Z]+)*|readonly)\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)(\+?=)([^\s;|&)]*)"
)
_SHELL_UNSET_RE = re.compile(r"(?:^|[;&|\n(\s])unset\s+([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)")
_SHELL_READ_RE = re.compile(r"(?:^|[;&|\n(\s])read(?:\s+-[^\s]+)*\s+([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)")
_STRICT_VAR_RE = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})")
_BRANCHING_CF_RE = re.compile(r"\|\||\b(?:if|elif|else|case)\b")
_BAD_REDIR_CHARS_RE = re.compile(r"[$`*?\x00-\x1f\x7f\[]")

_ROLE_EXTRACT_KEYS = (
    "subagent_role",
    "subagentRole",
    "agent_role",
    "agentRole",
    "agent_type",
    "agentType",
    "role",
    "agent_name",
    "agentName",
    "agent",
)
_ROLE_EXTRACT_ENV_KEYS = (
    "AGYIS_SUBAGENT_ROLE",
    "AGYIS_AGENT_ROLE",
    "AGYIS_ROLE",
    "AGYIS_AGENT_NAME",
    "ANTIGRAVITY_AGENT_ROLE",
)
_CROSSTALK_DRIFT_CMD_RE = re.compile(
    r"(?:"
    r"(?:(?:exa\.)?language_server_pb\.)?ConversationService/"
    r"(?:DeleteConversation|CreateConversation|UpdateConversation|GetConversation|ListConversations)"
    r"|(?:(?:exa\.)?language_server_pb\.)?LanguageServerService/SendUserCascadeMessage"
    r"|\bagentapi\s+(?:send-message|new-conversation)\b"
    r"|\b(?:agyis|psl)(?:\.py)?\s+crosstalk\s+(?:handoff|send|archive)\b"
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


def is_exempt_file(path_str: str) -> bool:
    """
    Determines if a target file is exempt from anti-drift enforcement.
    Exemptions include:
    - Markdown documents (.md, .markdown)
    - Documentation / text (.txt, .rst, .adoc)
    - Artifact files (.agents/artifacts/*, brain directories)
    - Temporary scratch files (scratch/*, tmp/*, /tmp/*)
    """
    if not path_str or not path_str.strip():
        return True

    p = Path(path_str)
    suffix = p.suffix.lower()
    if suffix in (".md", ".markdown", ".txt", ".rst", ".adoc"):
        return True

    normalized = path_str.replace("\\", "/").lower()

    exempt_patterns = (
        ".agents/artifacts/",
        "scratch/",
        "/scratch/",
        "tmp/",
        "/tmp/",
        ".system_generated/",
        "/brain/",
        ".gemini/antigravity/",
    )
    for pattern in exempt_patterns:
        if pattern in normalized or normalized.startswith(pattern.lstrip("/")):
            return True

    parts = [part.lower() for part in p.parts]
    for exempt_dir in ("scratch", "tmp"):
        if exempt_dir in parts:
            return True

    return False


def _expand_shell_expr(
    raw_expr: str,
    quoted_entries: List[Tuple[str, str]],
    env_map: Dict[str, Optional[str]],
    max_depth: int = 2,
) -> Optional[str]:
    """Unmask __Q(n)__ tokens (single quotes literal) and expand strict $VAR/${VAR}."""
    def _exp_seg(seg: str) -> Optional[str]:
        if "`" in seg or "$(" in seg or "<(" in seg or ">(" in seg:
            return None
        cur = seg
        for _ in range(max_depth):
            if "$" not in cur:
                break
            failed = False

            def _sub_var(vm: re.Match[str]) -> str:
                nonlocal failed
                val = env_map.get(vm.group(1) or vm.group(2))
                if val is None:
                    failed = True
                    return ""
                return val

            nxt = _STRICT_VAR_RE.sub(_sub_var, cur)
            if failed:
                return None
            if nxt == cur:
                break
            cur = nxt
        return None if "$" in cur else cur

    parts: List[str] = []
    for tok in re.split(r"(__Q\d+__)", raw_expr):
        if not tok:
            continue
        qm = _QUOTED_PLACEHOLDER_RE.fullmatch(tok)
        if qm:
            qchar, inner = quoted_entries[int(qm.group(1))]
            exp = inner if qchar == "'" else _exp_seg(inner)
        else:
            exp = _exp_seg(tok)
        if exp is None:
            return None
        parts.append(exp)
    return "".join(parts)


def _is_exempt_redir_norm(target_norm: str, allow_scratch: bool) -> bool:
    if not target_norm or ".." in Path(target_norm).parts:
        return False
    if target_norm == "/dev/null" or target_norm.startswith(("/dev/null", "/tmp/", ".agents/artifacts/")):
        return True
    return bool(allow_scratch and (target_norm.startswith("scratch/") or "/scratch/" in target_norm))


def _resolve_shell_redir_target(
    raw_target: str,
    match_start: int,
    unquoted: str,
    quoted_entries: List[Tuple[str, str]],
) -> Optional[str]:
    """Resolve variable-path redirect target using sequential pre-redirect assignments."""
    prefix = unquoted[:match_start]
    events: List[Tuple[int, str, str, str, str]] = (
        [(m.start(), "assign", m.group(1), m.group(2), m.group(3)) for m in _SHELL_ASSIGN_RE.finditer(prefix)]
        + [(m.start(), "taint", v, "", "") for m in _SHELL_UNSET_RE.finditer(prefix) for v in m.group(1).split()]
        + [(m.start(), "taint", v, "", "") for m in _SHELL_READ_RE.finditer(prefix) for v in m.group(1).split()]
    )
    events.sort(key=lambda e: e[0])
    env_map: Dict[str, Optional[str]] = {}
    history: Dict[str, List[Optional[str]]] = {}
    for _, kind, vname, op, rhs in events:
        val = None if (kind == "taint" or op == "+=") else _expand_shell_expr(rhs, quoted_entries, env_map)
        env_map[vname] = val
        history.setdefault(vname, []).append(val)
    if _BRANCHING_CF_RE.search(prefix):
        for vname, vals in history.items():
            if len(set(vals)) > 1 and not all(
                v is not None and _is_exempt_redir_norm(v.replace("\\", "/").strip(), allow_scratch=True)
                for v in vals
            ):
                env_map[vname] = None
    resolved = _expand_shell_expr(raw_target, quoted_entries, env_map)
    if resolved is None:
        return None
    target_norm = resolved.replace("\\", "/").strip()
    if not target_norm or _BAD_REDIR_CHARS_RE.search(target_norm) or ".." in Path(target_norm).parts:
        return None
    return target_norm


def _is_mutating_shell_command(cmd: str, allow_scratch: bool = False, _depth: int = 0) -> bool:
    """Returns True when a shell command performs filesystem or git mutations."""
    if not cmd or not cmd.strip():
        return False
    if _INLINE_FILE_WRITE_RE.search(cmd):
        return True
    if _depth < 3:
        for nested in _NESTED_SHELL_C_RE.finditer(cmd):
            single_body, double_body = nested.group(1), nested.group(2)
            inner_cmd = single_body if single_body is not None else (double_body or "").replace('\\"', '"').replace("\\\\", "\\")
            if inner_cmd and _is_mutating_shell_command(inner_cmd, allow_scratch=allow_scratch, _depth=_depth + 1):
                return True
    stripped = _HARMLESS_REDIR_RE.sub(" ", cmd)
    quoted_entries: List[Tuple[str, str]] = []

    def _mask_quote(match: re.Match[str]) -> str:
        idx = len(quoted_entries)
        raw_q = match.group(0)
        quoted_entries.append((raw_q[0], raw_q[1:-1]))
        return f"__Q{idx}__"

    unquoted = _QUOTED_LITERAL_RE.sub(_mask_quote, stripped)
    if _CMD_START_MUTATION_RE.search(unquoted) or _INPLACE_OR_GIT_MUTATION_RE.search(unquoted):
        return True
    for m in _FILE_REDIR_RE.finditer(unquoted):
        target_norm = _resolve_shell_redir_target(m.group(1), m.start(), unquoted, quoted_entries)
        if target_norm is None:
            return True
        if not _is_exempt_redir_norm(target_norm, allow_scratch=allow_scratch):
            return True
    return False


def _extract_target_file(payload: dict) -> str:
    """Extracts target file path from tool arguments or payload."""
    tool_call = payload.get("toolCall", {})
    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
    if not isinstance(tool_args, dict):
        tool_args = {}

    target = (
        tool_args.get("Path")
        or tool_args.get("TargetFile")
        or tool_args.get("target_file")
        or tool_args.get("FilePath")
        or tool_args.get("file_path")
        or tool_args.get("AbsolutePath")
        or tool_args.get("path")
        or payload.get("Path")
        or payload.get("TargetFile")
        or payload.get("target_file")
        or payload.get("FilePath")
        or payload.get("file_path")
        or payload.get("AbsolutePath")
        or payload.get("path")
        or ""
    )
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


def check_plan_mode_lock(payload: dict) -> Optional[dict]:
    """
    PSL Native Plan-Mode Lock (ADR-031).

    Blocks code file modifications when the active session is in Plan Mode (/plan).
    Exempts documentation, implementation_plan.md, and scratch/tmp files.
    """
    if not isinstance(payload, dict):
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
    """
    Advisory-only (Decision D6) role-boundary check for cross-thread shell patterns.

    Emits stderr diagnostics and queues a PreInvocation markdown/systemMessage
    advisory when a `subagents: false` or read-only/execution subagent role
    executes raw ConversationService/agentapi/crosstalk shell calls. Never denies.
    """
    if not isinstance(payload, dict):
        return None
    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name") or "" if isinstance(tool_call, dict) else ""
    if not tool_name:
        tool_name = payload.get("tool_name") or payload.get("action") or ""
    if tool_name.strip().lower() not in ("run_command", "execute_command", "bash"):
        return None

    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
    if not isinstance(tool_args, dict):
        tool_args = {}
    cmd = str(
        tool_args.get("CommandLine")
        or tool_args.get("command")
        or payload.get("CommandLine")
        or payload.get("command")
        or ""
    )
    if not cmd or not _CROSSTALK_DRIFT_CMD_RE.search(cmd):
        return None

    if conv_id is None:
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    if role is None:
        explicit_raw = explicit_raw or _extract_explicit_raw_role(payload)
        resolved_role, exact_agent = resolve_hook_role_and_agent(
            payload, role=explicit_raw or None, conv_id=conv_id, state_dir=get_state_dir(),
        )
        role = explicit_raw or exact_agent or resolved_role or ""

    r_lower = role.strip().lower().replace("-", "_")
    if "coordinator" in r_lower or "planner" in r_lower or "architect" in r_lower or "orchestrator" in r_lower or "flight_director" in r_lower:
        if not _has_explicit_subagents_false(payload):
            return None

    explicit_subagents_false = _has_explicit_subagents_false(payload)
    is_restricted_role = (
        r_lower in _SUBAGENTS_FALSE_ROLES
        or any(tok in r_lower for tok in ("auditor", "reviewer", "investigator", "custodian"))
        or ("builder" in r_lower and bool(exact_agent or explicit_raw))
    )
    if not (explicit_subagents_false or is_restricted_role):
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


def check_auditor_write_block(payload: dict) -> Optional[dict]:
    """
    PSL PreToolUse Write-Block Guard (ADR-024 / ADR-025).

    Blocks file modification tools (write_to_file, replace_file_content, edit_file)
    when the calling subagent role is an auditor, planner, coordinator, reviewer,
    investigator (non-exempt), custodian, or any agent declaring write: false.
    """
    if not isinstance(payload, dict):
        return None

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
    if eff_exact and (
        not eff_explicit
        or eff_explicit.strip().lower() in ("deep_execution", "forensic_auditor", "swarm_orchestrator", "flight_director")
    ):
        role = eff_exact
    else:
        role = eff_explicit or eff_exact or resolved_role or exact_agent or explicit_raw or ""
    r_lower = role.strip().lower().replace("-", "_")

    is_investigator = (
        r_lower in ("investigator", "agyis_investigator", "detective", "forensic")
        or "investigator" in r_lower
        or "detective" in r_lower
    )
    is_auditor = (
        r_lower in ("auditor", "harness_auditor", "agyis_auditor", "qa_verifier", "qa", "research")
        or "auditor" in r_lower
    )
    is_planner = (
        r_lower in ("planner", "agyis_planner", "designer", "researcher")
        or "planner" in r_lower
    )
    is_coordinator = (
        r_lower in ("coordinator", "agyis_coordinator", "orchestrator", "swarm_lead", "swarm_orchestrator")
        or "coordinator" in r_lower
    )
    is_reviewer = (
        r_lower in ("hammer", "reviewer", "inspector", "harness_reviewer", "agyis_reviewer")
        or "reviewer" in r_lower
    )
    is_custodian = (
        r_lower in ("custodian", "harness_custodian", "agyis_custodian", "git_custodian", "commit_gate")
        or "custodian" in r_lower
    )
    is_main = (
        r_lower in ("main", "psl_main", "lead", "architect", "agyis_architect")
        or "master" in r_lower
        or "agyis_architect" in r_lower
    )

    perms = payload.get("permissions")
    explicit_write_false = (
        payload.get("write") is False
        or payload.get("can_write") is False
        or (isinstance(perms, dict) and perms.get("write") is False)
    )

    is_builder = (
        r_lower in ("builder", "worker", "implementer", "harness_builder", "agyis_builder", "executioner", "deep_execution")
        or "builder" in r_lower
    )
    if (is_builder or is_main) and not explicit_write_false:
        if not is_main or _has_explicit_subagents_false(payload):
            crosstalk_adv = check_crosstalk_role_guard(
                payload,
                role=role,
                exact_agent=exact_agent,
                explicit_raw=explicit_raw,
                conv_id=conv_id,
            )
            if crosstalk_adv is not None:
                return crosstalk_adv
        return None

    should_block = (
        is_investigator
        or is_auditor
        or is_planner
        or is_coordinator
        or is_reviewer
        or is_custodian
        or explicit_write_false
    )
    if not should_block:
        return check_crosstalk_role_guard(
            payload,
            role=role,
            exact_agent=exact_agent,
            explicit_raw=explicit_raw,
            conv_id=conv_id,
        )

    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name") or "" if isinstance(tool_call, dict) else ""
    if not tool_name:
        tool_name = payload.get("tool_name") or payload.get("action") or ""

    tool_lower = tool_name.strip().lower()
    if tool_lower in _MUTATION_TOOL_NAMES:
        target_path = _extract_target_file(payload)
        if is_investigator:
            if target_path and is_exempt_file(target_path):
                return None
            return {
                "decision": "deny",
                "reason": "[AGYIS WRITE GUARD] Investigator Invariant: investigator is strictly read-only on product code and can only write to scratch or artifacts.",
            }
        elif is_planner or is_coordinator:
            if target_path and is_exempt_file(target_path):
                return None
            agent_type = "coordinator" if is_coordinator else "planner"
            return {
                "decision": "deny",
                "reason": f"[AGYIS WRITE GUARD] {role or agent_type} is artifact-only and cannot mutate code files directly.",
            }
        elif is_auditor:
            if target_path and is_exempt_file(target_path):
                return None
            reason = "[AGYIS WRITE GUARD] Auditor Invariant: auditor is strictly verification-only and cannot mutate files."
        elif is_custodian:
            reason = "[AGYIS WRITE GUARD] Custodian Invariant: custodian is strictly git commit gate / workspace hygiene and cannot mutate code files directly."
        else:
            reason = f"[AGYIS WRITE GUARD] agent '{role or 'agent'}' has write: false and cannot mutate files."

        return {
            "decision": "deny",
            "reason": reason,
        }

    if tool_lower in ("run_command", "execute_command", "bash"):
        if not is_custodian and (is_reviewer or is_planner or is_coordinator or is_auditor or is_investigator or explicit_write_false):
            tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
            if not isinstance(tool_args, dict):
                tool_args = {}
            cmd = tool_args.get("CommandLine") or tool_args.get("command") or payload.get("CommandLine") or payload.get("command") or ""
            allow_scratch = is_investigator and not (is_reviewer or is_planner or is_coordinator or is_auditor)
            if _is_mutating_shell_command(cmd, allow_scratch=allow_scratch):
                return {
                    "decision": "deny",
                    "reason": (
                        f"[AGYIS SHELL GUARD] Agent role '{role or 'agent'}' is restricted from executing "
                        "mutating shell commands (filesystem modifications, git write operations, or unexempted output redirections)."
                    ),
                }
        crosstalk_adv = check_crosstalk_role_guard(
            payload,
            role=role,
            exact_agent=exact_agent,
            explicit_raw=explicit_raw,
            conv_id=conv_id,
        )
        if crosstalk_adv is not None:
            return crosstalk_adv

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
