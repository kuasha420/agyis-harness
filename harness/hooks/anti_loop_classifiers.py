# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Stateless tool-call classifiers and signature compaction helpers for anti_loop_hook."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from harness.runtime.tool_checks_cua import CUA_OBSERVATION_LOOP_TOOLS, CUA_SERVER_NAMES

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
SPEC_DIR_PREFIXES = ("/docs/specs/", "docs/specs/", "/.agents/ledger/", ".agents/ledger/")

SWARM_OBSERVATION_TOOLS: frozenset[str] = frozenset({
    "read_board",
    "swarm_wait",
})

SWARM_READONLY_ACTIONS: frozenset[str] = frozenset({
    "status",
    "models",
})

MCP_READONLY_EXACT_TOOLS: frozenset[str] = frozenset({
    "fleet_status",
    "fleet_read",
    "get_watchtower_state",
    "verify_state",
})

MCP_READONLY_PREFIXES: tuple[str, ...] = (
    "get_",
    "list_",
    "inspect_",
    "read_",
    "search_",
    "query_",
    "query-",
    "resolve-",
    "check_",
    "health_",
)

_MCP_MUTATING_VERBS: frozenset[str] = frozenset({
    "abort", "add", "append", "apply", "approve", "autoheal", "bash", "cancel",
    "chmod", "clear", "click", "close", "commit", "copy", "create", "delete",
    "deny", "deploy", "destroy", "disable", "dispatch", "download", "drag",
    "drop", "edit", "enable", "eval", "evaluate", "exec", "execute", "fill",
    "focus", "fork", "grant", "heal", "hover", "init", "insert", "invoke",
    "kill", "land", "launch", "merge", "mkdir", "modify", "move", "mutate",
    "navigate", "open", "patch", "plan", "post", "press", "publish", "purge",
    "push", "put", "reject", "remove", "rename", "replace", "reset", "restart",
    "revoke", "rm", "run", "scroll", "select", "send", "set", "shell", "spawn",
    "start", "stop", "submit", "sudo", "terminate", "toggle", "touch",
    "trigger", "truncate", "type", "unlink", "update", "upload", "upsert",
    "wipe", "write",
})

_MCP_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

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

_TASK_LOG_ID_RE = re.compile(r"(?:^|[/\s'\"])(task-[a-zA-Z0-9_-]+)\.log\b")
_SYSTEM_LOG_FILE_RE = re.compile(r"\.system_generated/(?:tasks|logs)/([^/\s'\"]+\.log)\b")
_CMD_CHAIN_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;)\s*")
_CMD_WRAPPER_BINS: frozenset[str] = frozenset({"sudo", "env", "time", "command", "nohup", "nice"})
_TARGETED_EXTRACT_BINS: frozenset[str] = frozenset({"grep", "egrep", "fgrep", "rg", "sed", "awk"})
_PASSIVE_CHAIN_BINS: frozenset[str] = frozenset({
    "sleep", "echo", "printf", "true", "false", "date", "pwd", "clear", "cd", "ls", "stat",
})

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

_CROSSTALK_POLL_RE = re.compile(
    r"\b(?:ConversationService/(?:GetConversation|ListConversations)"
    r"|LanguageServerService/(?:GetAllCascadeTrajectories|GetCascadeTrajectory)"
    r"|agentapi\s+get-conversation-metadata"
    r"|(?:agyis|psl)\s+crosstalk\s+(?:status|list|inspect))\b"
)

_REGENT_READONLY_CMD_RE = re.compile(
    r"^(?:(?:export\s+[^;\n]+;\s*)|(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+))*"
    r"(?:\./)?(?:agyis|python3?(?:\.\d+)?\s+-m\s+harness(?:\.cli)?)\s+"
    r"(?:--[a-z0-9-]+(?:=[^\s]+)?\s+)*"
    r"regent\s+(?:probe|status|ledger|brief)\b",
    re.I,
)
_REGENT_MUTATING_CMD_RE = re.compile(
    r"\bregent\s+(?:steer|watch|arm|disarm|retire)\b",
    re.I,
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
    m_tid = _TASK_LOG_ID_RE.search(text)
    if m_tid:
        markers.append(f"{m_tid.group(1)}.log")
    elif (m_sys := _SYSTEM_LOG_FILE_RE.search(text)):
        markers.append(m_sys.group(1))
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


def _swarm_signature_key(tool_name: str, tool_args: Any) -> tuple[str, str, str] | None:
    """Keys `swarm` tool calls by (tool, action, name) rather than bare 'swarm'."""
    norm = (tool_name or "").strip().lower()
    if norm != "swarm" or not isinstance(tool_args, dict):
        return None
    action = str(tool_args.get("action") or tool_args.get("Action") or "").strip().lower()
    name = str(tool_args.get("name") or tool_args.get("Name") or "").strip().lower()
    return (norm, action, name)


def _mcp_signature_key(tool_name: str, tool_args: Any) -> tuple[str, str, Any] | None:
    """Keys `call_mcp_tool` calls by (server, tool, normalized_args) to avoid cross-tool collisions."""
    norm = (tool_name or "").strip().lower()
    if norm != "call_mcp_tool" or not isinstance(tool_args, dict):
        return None
    srv = str(tool_args.get("ServerName") or tool_args.get("server_name") or "").strip().lower()
    sub = str(tool_args.get("ToolName") or tool_args.get("tool_name") or tool_args.get("tool") or "").strip().lower()
    skip_keys = _NON_FUNCTIONAL_METADATA_KEYS | {
        "ServerName", "server_name", "ToolName", "tool_name", "tool",
    }
    rest = {k: v for k, v in tool_args.items() if k not in skip_keys}
    return (srv, sub, rest)


def _format_tool_label(tool_name: str, tool_args: Any = None) -> str:
    """Formats a human-readable diagnostic label; expands call_mcp_tool to call_mcp_tool(<server>:<tool>)."""
    norm = (tool_name or "").strip().lower()
    if norm == "call_mcp_tool" and isinstance(tool_args, dict):
        srv = str(tool_args.get("ServerName") or tool_args.get("server_name") or "").strip()
        sub = str(tool_args.get("ToolName") or tool_args.get("tool_name") or tool_args.get("tool") or "").strip()
        if srv and sub:
            return f"call_mcp_tool({srv}:{sub})"
        if srv or sub:
            return f"call_mcp_tool({srv or sub})"
    return tool_name or "unknown"


def _signatures_match(sig1: dict, sig2: dict) -> bool:
    """Helper to check if two tool call signatures are identical after stripping metadata."""
    n1_name = sig1.get("name")
    n2_name = sig2.get("name")
    if n1_name != n2_name:
        return False
    mcp1 = _mcp_signature_key(str(n1_name or ""), sig1.get("args"))
    mcp2 = _mcp_signature_key(str(n2_name or ""), sig2.get("args"))
    if mcp1 is not None and mcp2 is not None:
        return mcp1 == mcp2
    sw1 = _swarm_signature_key(str(n1_name or ""), sig1.get("args"))
    sw2 = _swarm_signature_key(str(n2_name or ""), sig2.get("args"))
    # Key only named add/kill lifecycle calls by (tool, action, name) so distinct workers
    # never collide while post/read/model/title/unnamed calls keep full arg comparison.
    if (
        sw1 is not None
        and sw2 is not None
        and sw1[1] in ("add", "kill")
        and sw2[1] in ("add", "kill")
        and sw1[2]
        and sw2[2]
    ):
        return sw1 == sw2
    a1, a2 = sig1.get("args"), sig2.get("args")
    n1 = {k: v for k, v in a1.items() if k not in _NON_FUNCTIONAL_METADATA_KEYS} if isinstance(a1, dict) else a1
    n2 = {k: v for k, v in a2.items() if k not in _NON_FUNCTIONAL_METADATA_KEYS} if isinstance(a2, dict) else a2
    return n1 == n2


def _is_peer_heartbeat(tool_name: str, tool_args: dict) -> bool:
    """Exempts read-only inspections of peer heartbeat and coordination files."""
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


def _is_swarm_readonly_observation(tool_name: str, tool_args: dict) -> bool:
    """Return True if tool_name/tool_args targets a read-only native /swarm coordination tool."""
    norm = (tool_name or "").strip().lower()
    if norm in SWARM_OBSERVATION_TOOLS:
        return True
    if norm == "swarm" and isinstance(tool_args, dict):
        action = str(tool_args.get("action") or tool_args.get("Action") or "").strip().lower()
        return action in SWARM_READONLY_ACTIONS
    return False


def _is_readonly_mcp_subtool(subtool: str) -> bool:
    """Return True when a normalized lowercase MCP subtool name is read-only observation."""
    if not subtool:
        return False
    tokens = [tok for tok in _MCP_TOKEN_SPLIT_RE.split(subtool) if tok]
    if any(tok in _MCP_MUTATING_VERBS for tok in tokens):
        return False
    if subtool in MCP_READONLY_EXACT_TOOLS:
        return True
    return any(
        subtool.startswith(prefix) and len(subtool) > len(prefix)
        for prefix in MCP_READONLY_PREFIXES
    )


def _is_mcp_readonly_observation(tool_name: str, tool_args: dict) -> bool:
    """Return True if tool_name/tool_args targets a read-only MCP observation tool."""
    norm = (tool_name or "").strip().lower()
    if norm == "call_mcp_tool":
        if not isinstance(tool_args, dict):
            return False
        sub = str(
            tool_args.get("ToolName")
            or tool_args.get("tool_name")
            or tool_args.get("tool")
            or ""
        ).strip().lower()
        return _is_readonly_mcp_subtool(sub)
    if norm.startswith("mcp_") and len(norm) > 4:
        rest = norm[4:]
        if rest in MCP_READONLY_EXACT_TOOLS:
            return True
        parts = rest.split("_")
        if len(parts) < 2:
            return False
        for idx in range(1, min(len(parts), 4)):
            suffix = "_".join(parts[idx:])
            if _is_readonly_mcp_subtool(suffix):
                return True
            if any(tok in _MCP_MUTATING_VERBS for tok in _MCP_TOKEN_SPLIT_RE.split(parts[idx])):
                return False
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
    """Helper to detect idempotent read-only inspection commands ('git status', 'git branch', 'stat', 'pwd')."""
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


def _is_regent_readonly_observation(tool_name: str, tool_args: dict) -> bool:
    """Return True ONLY for read-only Regent supervision commands (probe/status/ledger/brief)."""
    norm = (tool_name or "").strip().lower()
    if norm not in ("run_command", "execute_command", "bash") or not isinstance(tool_args, dict):
        return False
    cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or "").strip()
    if not cmd or _REGENT_MUTATING_CMD_RE.search(cmd):
        return False
    segments = [seg.strip() for seg in _CMD_CHAIN_SPLIT_RE.split(cmd) if seg.strip()]
    return bool(segments) and all(_REGENT_READONLY_CMD_RE.match(seg) for seg in segments)


def _is_readonly_observation_item(sig: dict) -> bool:
    """Returns True for idempotent status, read-only swarm, CUA, MCP, or Regent observation calls."""
    if _is_idempotent_status_command(sig):
        return True
    name = str(sig.get("name") or "")
    args = sig.get("args")
    if not isinstance(args, dict):
        args = {}
    return (
        _is_regent_readonly_observation(name, args)
        or _is_swarm_readonly_observation(name, args)
        or _is_cua_readonly_observation(name, args)
        or _is_mcp_readonly_observation(name, args)
    )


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


def _extract_segment_bin(segment: str) -> str:
    """Extracts the primary command basename from a shell segment, skipping env vars and wrappers."""
    for tok in segment.strip().split():
        if "=" in tok and not tok.startswith("-"):
            continue
        base = tok.split("/")[-1].strip("'\"")
        if base in _CMD_WRAPPER_BINS or tok.startswith("-"):
            continue
        return base.lower()
    return ""


def _extract_task_log_id(sig: dict) -> str | None:
    """Extracts a task/log identifier from task log inspection or manage_task(status) calls."""
    if not isinstance(sig, dict):
        return None
    name = sig.get("name", "")
    args = sig.get("args")
    if not isinstance(args, dict):
        return None
    if _is_manage_task_status(sig):
        tid = str(args.get("TaskId") or args.get("task_id") or args.get("taskId") or "").strip()
        return tid or None
    text = ""
    if name in ("view_file", "read_file"):
        for key in PATH_KEYS:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                text = val.strip()
                break
    elif name == "grep_search":
        text = str(args.get("SearchPath") or "")
    elif name == "run_command":
        text = str(args.get("CommandLine") or "")
    if not text:
        return None
    m_tid = _TASK_LOG_ID_RE.search(text)
    if m_tid:
        return m_tid.group(1)
    m_sys = _SYSTEM_LOG_FILE_RE.search(text)
    if m_sys:
        return m_sys.group(1)
    return None


def _is_task_log_inspection(sig: dict) -> bool:
    """Helper to detect if a tool call is polling background task or session logs."""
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
        def _is_task_log_ref_text(text: str) -> bool:
            return (
                ".system_generated/tasks" in text
                or ".system_generated/logs" in text
                or "/tasks/task-" in text
            ) and ".log" in text

        cmd = str(args.get("CommandLine") or "")
        if not _is_task_log_ref_text(cmd):
            return False
        segments = [seg.strip() for seg in _CMD_CHAIN_SPLIT_RE.split(cmd) if seg.strip()]
        if not segments:
            return False
        # Exempt chained commands that also perform non-log work (e.g. `grep ... task.log && git add`).
        for seg in segments:
            if not _is_task_log_ref_text(seg):
                seg_bin = _extract_segment_bin(seg)
                seg_toks = seg.split()
                is_git_readonly = (
                    seg_bin == "git" and len(seg_toks) >= 2 and seg_toks[1] in ("status", "branch")
                )
                if seg_bin and seg_bin not in _PASSIVE_CHAIN_BINS and not is_git_readonly:
                    return False
        # Exempt targeted one-shot extractions (grep/rg/sed/awk); identical repeats are still caught.
        log_segments = [seg for seg in segments if _is_task_log_ref_text(seg)]
        if log_segments and all(_extract_segment_bin(seg) in _TARGETED_EXTRACT_BINS for seg in log_segments):
            return False
        return True
    return False


_CROSSTALK_SUBCMD_RE = re.compile(
    r"\b(?:agyis|psl)\s+crosstalk\s+(status|list|inspect)\b([^;&|\n]*)"
)


def _extract_crosstalk_poll_key(sig: dict) -> tuple[str, str] | None:
    """Returns normalized (subcommand_or_rpc, args) key for crosstalk/LS status poll commands."""
    if sig.get("name") not in ("run_command", "execute_command", "bash"):
        return None
    args = sig.get("args")
    if not isinstance(args, dict):
        return None
    cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
    if not cmd or not _CROSSTALK_POLL_RE.search(cmd):
        return None
    m_sub = _CROSSTALK_SUBCMD_RE.search(cmd)
    if m_sub:
        subcmd = m_sub.group(1).lower()
        tail_args = " ".join((m_sub.group(2) or "").split())
        return (f"crosstalk:{subcmd}", tail_args)
    m_rpc = _CROSSTALK_POLL_RE.search(cmd)
    rpc_tok = " ".join((m_rpc.group(0) if m_rpc else "").split()).lower()
    return (f"rpc:{rpc_tok}", "")


def _is_crosstalk_poll(sig: dict) -> bool:
    """Detects cross-thread ConversationService/LS/crosstalk status polling shell commands."""
    return _extract_crosstalk_poll_key(sig) is not None


def _is_background_poll(sig: dict) -> bool:
    """Returns True for background task log inspections, manage_task status, or crosstalk status polls."""
    return _is_task_log_inspection(sig) or _is_manage_task_status(sig) or _is_crosstalk_poll(sig)


__all__ = [
    "CODE_EDIT_TOOLS",
    "COORDINATION_BASENAMES",
    "COORDINATION_DIRS",
    "EXPLORATORY_SWEEP_TOOLS",
    "MCP_READONLY_EXACT_TOOLS",
    "MCP_READONLY_PREFIXES",
    "PATH_KEYS",
    "SPEC_DIR_PREFIXES",
    "SWARM_OBSERVATION_TOOLS",
    "SWARM_READONLY_ACTIONS",
    "TEST_VERIFICATION_PATTERNS",
    "_COMPACT_PRESERVE_MARKERS",
    "_CROSSTALK_POLL_RE",
    "_EXPLORATORY_SHELL_BINS",
    "_NON_FUNCTIONAL_METADATA_KEYS",
    "_compact_history_args",
    "_extract_crosstalk_poll_key",
    "_extract_preserved_classification_markers",
    "_extract_task_log_id",
    "_format_tool_label",
    "_is_background_poll",
    "_is_code_edit",
    "_is_crosstalk_poll",
    "_is_cua_readonly_observation",
    "_is_exploratory_sweep",
    "_is_idempotent_status_command",
    "_is_manage_task_status",
    "_is_mcp_readonly_observation",
    "_is_peer_heartbeat",
    "_is_readonly_observation_item",
    "_is_regent_readonly_observation",
    "_is_spec_file",
    "_is_swarm_readonly_observation",
    "_is_task_log_inspection",
    "_is_test_verification_command",
    "_mcp_signature_key",
    "_signatures_match",
    "_swarm_signature_key",
]
