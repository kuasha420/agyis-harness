#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: Auditor Write-Block, Crosstalk Role & Shell-Mutation Guards.

Extracted from `drift_guards.py` for modular complexity and AFF compliance:
- File exemption predicates (`is_exempt_file`)
- Recursive shell mutation detection (`_is_mutating_shell_command`)
- Crosstalk role advisory guard (`check_crosstalk_role_guard`)
- Live role & lineage write-block guard (`check_auditor_write_block`)
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import _WRAPPER_AGENT_NAMES
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.utils.state import get_state_dir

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
    r"(?:(?<![A-Za-z0-9_=-])[012])?>(?![>=])&\s*(?:[012]\b|-)"
    r"|(?:(?<![A-Za-z0-9_=-])(?:[012]|&))?(?<![-=])>{1,2}(?![>=])\s*/dev/null(?=$|[\s;&|)}])"
    r"|(?:(?<![A-Za-z0-9_=-])0)?(?<![-=])<(?![<=])\s*/dev/null(?=$|[\s;&|)}])"
)
_QUOTED_LITERAL_RE = re.compile(r"\$'(?:\\.|[^'\\])*'|'[^']*'|\"(?:\\.|[^\"\\])*\"")
_CMD_START_MUTATION_RE = re.compile(
    r"(?:^|[;&|()]\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:rm|rmdir|mv|cp|touch|mkdir|chmod|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_CMD_START_MUTATION_NO_MKDIR_RE = re.compile(
    r"(?:^|[;&|()]\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:rm|rmdir|mv|cp|touch|chmod|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_MKDIR_CMD_RE = re.compile(r"\bmkdir\b", re.I)
_MKDIR_OPT_ARG_FLAGS = frozenset({"-m", "--mode", "--context"})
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
    r"(?:^|[;&|(\n{]\s*)(?:(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)*"
    r"(?:/[^\s]+/)?\b(?:bash|sh|zsh|dash)\b(?:\s+(?!-c\b)[^\s;|&]+)*\s+-[a-zA-Z]*c\b\s*"
    r"(?:\$'((?:\\.|[^'\\])*)'|'([^']*)'|\$?\"((?:\\.|[^\"\\])*)\")",
    re.I | re.DOTALL,
)
_FILE_REDIR_RE = re.compile(r"(?:(?<![A-Za-z0-9_=-])(?:[012]|&))?(?<![-=])>{1,2}(?![>=])\s*([^\s;&|&)}]+)")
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
    if p.suffix.lower() in (".md", ".markdown", ".txt", ".rst", ".adoc"):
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
    return any(exempt_dir in parts for exempt_dir in ("scratch", "tmp"))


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


def _strip_dot_slash(path_str: str) -> str:
    cur = path_str.replace("\\", "/").strip()
    while cur.startswith("./"):
        cur = cur[2:]
    return cur


def _is_under_scratch_roots(target_norm: str, scratch_roots: Optional[List[str]]) -> bool:
    if scratch_roots is None:
        return True
    if not scratch_roots:
        return False
    stripped = _strip_dot_slash(target_norm).rstrip("/")
    for root in scratch_roots:
        r_norm = _strip_dot_slash(root).rstrip("/")
        if not r_norm:
            continue
        if stripped == r_norm or stripped.startswith(r_norm + "/"):
            return True
    return False


def _is_exempt_redir_norm(
    target_norm: str,
    allow_scratch: bool,
    scratch_roots: Optional[List[str]] = None,
) -> bool:
    norm = _strip_dot_slash(target_norm)
    if not norm or ".." in Path(norm).parts:
        return False
    if norm == "/dev/null" or norm.startswith(("/dev/null", "/tmp/", ".agents/artifacts/")):
        return True
    if not allow_scratch:
        return False
    in_scratch = norm.startswith("scratch/") or "/scratch/" in norm
    return bool(in_scratch and _is_under_scratch_roots(norm, scratch_roots))


def _is_exempt_scratch_dir_norm(
    target_norm: str,
    scratch_roots: Optional[List[str]] = None,
) -> bool:
    norm = _strip_dot_slash(target_norm)
    if not norm or ".." in Path(norm).parts:
        return False
    stripped = norm.rstrip("/")
    in_scratch = (
        stripped == "scratch"
        or stripped.startswith("scratch/")
        or stripped.endswith("/scratch")
        or "/scratch/" in stripped
    )
    return bool(in_scratch and _is_under_scratch_roots(stripped, scratch_roots))


def _are_mkdir_segments_exempt(
    unquoted: str,
    quoted_entries: List[Tuple[str, str]],
    scratch_roots: Optional[List[str]] = None,
) -> bool:
    """Allows `mkdir` only when every resolved target path is strictly under scratch/."""
    for seg_m in re.finditer(r"[^;&|()\n]+", unquoted):
        seg = seg_m.group(0)
        tokens = list(re.finditer(r"\S+", seg))
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx].group(0)
            if "=" in tok and not tok.startswith("-"):
                idx += 1
                continue
            if tok.lower() in (
                "sudo", "env", "xargs", "nohup", "exec", "time", "command",
                "if", "while", "until", "then", "do", "else", "elif", "!",
            ):
                idx += 1
                while idx < len(tokens) and tokens[idx].group(0).startswith("-"):
                    idx += 1
                continue
            break
        if idx >= len(tokens):
            continue
        if tokens[idx].group(0).rsplit("/", 1)[-1].lower() != "mkdir":
            continue
        j = idx + 1
        targets: List[Tuple[str, int]] = []
        after_dd = False
        while j < len(tokens):
            mt = tokens[j]
            tok = mt.group(0)
            if tok in (">", ">>", "1>", "1>>", "2>", "2>>", "&>", "&>>"):
                j += 2
                continue
            if not after_dd and tok == "--":
                after_dd = True
                j += 1
                continue
            if not after_dd and tok.startswith("-") and tok != "-":
                j += 2 if tok in _MKDIR_OPT_ARG_FLAGS else 1
                continue
            targets.append((tok, seg_m.start() + mt.start()))
            j += 1
        if not targets:
            return False
        for raw_target, abs_pos in targets:
            resolved = _resolve_shell_redir_target(raw_target, abs_pos, unquoted, quoted_entries)
            if resolved is None or not _is_exempt_scratch_dir_norm(resolved, scratch_roots=scratch_roots):
                return False
    return True


def _extract_scratch_roots(payload: dict) -> List[str]:
    """Extracts explicit `<artifactDir>/scratch` and `<repo>/scratch` roots from payload."""
    roots: List[str] = []
    for key in ("artifactDirectoryPath", "artifact_directory_path", "artifactDirectory", "artifact_dir"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            roots.append(str(Path(os.path.expanduser(raw.strip())) / "scratch"))
    ws_raw = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    if isinstance(ws_raw, (list, tuple)):
        for item in ws_raw:
            ws_str = item.get("path") if isinstance(item, dict) else item
            if isinstance(ws_str, str) and ws_str.strip():
                roots.append(str(Path(os.path.expanduser(ws_str.strip())) / "scratch"))
    for key in ("workspacePath", "workspace", "cwd"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            roots.append(str(Path(os.path.expanduser(raw.strip())) / "scratch"))
    roots.append("scratch")
    return list(dict.fromkeys(roots))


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


def _is_mutating_shell_command(
    cmd: str,
    allow_scratch: bool = False,
    _depth: int = 0,
    *,
    scratch_roots: Optional[List[str]] = None,
) -> bool:
    """Returns True when a shell command performs filesystem or git mutations."""
    if not cmd or not cmd.strip():
        return False
    if _INLINE_FILE_WRITE_RE.search(cmd):
        return True
    if _depth < 3:
        for nested in _NESTED_SHELL_C_RE.finditer(cmd):
            single_ansi, single_body, double_body = nested.group(1), nested.group(2), nested.group(3)
            if single_ansi is not None:
                inner_cmd = single_ansi.replace("\\'", "'").replace("\\\\", "\\")
            elif single_body is not None:
                inner_cmd = single_body
            else:
                inner_cmd = (double_body or "").replace('\\"', '"').replace("\\\\", "\\")
            if inner_cmd and _is_mutating_shell_command(
                inner_cmd, allow_scratch=allow_scratch, _depth=_depth + 1, scratch_roots=scratch_roots
            ):
                return True
    quoted_entries: List[Tuple[str, str]] = []

    def _mask_quote(match: re.Match[str]) -> str:
        idx = len(quoted_entries)
        raw_q = match.group(0)
        if raw_q.startswith("$'"):
            quoted_entries.append(("'", raw_q[2:-1]))
        else:
            quoted_entries.append((raw_q[0], raw_q[1:-1]))
        return f"__Q{idx}__"

    masked = _QUOTED_LITERAL_RE.sub(_mask_quote, cmd)
    unquoted = _HARMLESS_REDIR_RE.sub(" ", masked)
    mut_re = _CMD_START_MUTATION_NO_MKDIR_RE if allow_scratch else _CMD_START_MUTATION_RE
    if mut_re.search(unquoted) or _INPLACE_OR_GIT_MUTATION_RE.search(unquoted):
        return True
    if allow_scratch and _MKDIR_CMD_RE.search(unquoted):
        if not _are_mkdir_segments_exempt(unquoted, quoted_entries, scratch_roots=scratch_roots):
            return True
    for m in _FILE_REDIR_RE.finditer(unquoted):
        target_norm = _resolve_shell_redir_target(m.group(1), m.start(), unquoted, quoted_entries)
        if target_norm is None or not _is_exempt_redir_norm(
            target_norm, allow_scratch=allow_scratch, scratch_roots=scratch_roots
        ):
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
    if any(tok in r_lower for tok in ("coordinator", "planner", "architect", "orchestrator", "flight_director")):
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
    payload: dict,
    tool_call: object,
    role: str,
    flags: Dict[str, bool],
    exact_agent: str,
    explicit_raw: str,
    conv_id: str,
) -> Optional[dict]:
    """Evaluates mutating shell commands and crosstalk role advisories for restricted roles."""
    shell_restricted = (
        flags["reviewer"]
        or flags["planner"]
        or flags["coordinator"]
        or flags["auditor"]
        or flags["investigator"]
        or flags["explicit_write_false"]
    )
    if not flags["custodian"] and shell_restricted:
        tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        if not isinstance(tool_args, dict):
            tool_args = {}
        cmd = tool_args.get("CommandLine") or tool_args.get("command") or payload.get("CommandLine") or payload.get("command") or ""
        allow_scratch = flags["investigator"] and not (
            flags["reviewer"] or flags["planner"] or flags["coordinator"] or flags["auditor"]
        )
        scratch_roots = _extract_scratch_roots(payload) if allow_scratch else None
        if _is_mutating_shell_command(cmd, allow_scratch=allow_scratch, scratch_roots=scratch_roots):
            return {
                "decision": "deny",
                "reason": (
                    f"[AGYIS SHELL GUARD] Agent role '{role or 'agent'}' is restricted from executing "
                    "mutating shell commands (filesystem modifications, git write operations, or unexempted output redirections)."
                ),
            }
    return check_crosstalk_role_guard(
        payload,
        role=role,
        exact_agent=exact_agent,
        explicit_raw=explicit_raw,
        conv_id=conv_id,
    )


def check_auditor_write_block(payload: dict) -> Optional[dict]:
    """
    PSL PreToolUse Write-Block Guard (ADR-024 / ADR-025).

    Blocks file modification tools (write_to_file, replace_file_content, edit_file)
    when the calling subagent role is an auditor, planner, coordinator, reviewer,
    investigator (non-exempt), custodian, or any agent declaring write: false.
    """
    if not isinstance(payload, dict):
        return None

    role, exact_agent, explicit_raw, conv_id = _resolve_effective_role(payload)
    flags = _classify_role_flags(role, payload)

    if (flags["builder"] or flags["main"]) and not flags["explicit_write_false"]:
        if not flags["main"] or _has_explicit_subagents_false(payload):
            crosstalk_adv = check_crosstalk_role_guard(
                payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id,
            )
            if crosstalk_adv is not None:
                return crosstalk_adv
        return None

    should_block = any(
        flags[k] for k in ("investigator", "auditor", "planner", "coordinator", "reviewer", "custodian", "explicit_write_false")
    )
    if not should_block:
        return check_crosstalk_role_guard(
            payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id,
        )

    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name") or "" if isinstance(tool_call, dict) else ""
    if not tool_name:
        tool_name = payload.get("tool_name") or payload.get("action") or ""
    tool_lower = tool_name.strip().lower()

    if tool_lower in _MUTATION_TOOL_NAMES:
        return _evaluate_mutation_tool_block(payload, role, flags)
    if tool_lower in ("run_command", "execute_command", "bash"):
        return _evaluate_shell_tool_block(payload, tool_call, role, flags, exact_agent, explicit_raw, conv_id)
    return None
