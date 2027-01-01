# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Antigravity 2.35.2 `exa.hooks_pb` Wire Compatibility & Bounded Advisory Queue (Wave 1.2).

Enforces strict `PreToolHookResult` / `StopHookResult` protojson contracts while routing
operational diagnostics to `sys.stderr` and model-facing nudges through a bounded,
one-shot CID-scoped queue drained by `PreInvocation` into `injectSteps`.
"""

from __future__ import annotations

from collections import OrderedDict
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional

from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id

MAX_HOOK_PAYLOAD_BYTES: int = 10_485_760
MAX_PENDING_ADVISORIES: int = 8
PRE_TOOL_WIRE_KEYS: frozenset[str] = frozenset({
    "decision",
    "reason",
    "overwrite",
    "permissionOverrides",
    "allowTool",
    "denyReason",
})
STOP_WIRE_KEYS: frozenset[str] = frozenset({"decision", "reason"})
POST_INVOCATION_WIRE_KEYS: frozenset[str] = frozenset({"injectSteps", "terminationBehavior"})

REMOTE_AGENT_EVENT_ALIASES: Dict[str, str] = {
    "pre_tool_execution": "PreToolUse",
    "pre_tool_use": "PreToolUse",
    "pretooluse": "PreToolUse",
    "pre-tool-use": "PreToolUse",
    "post_tool_execution": "PostToolUse",
    "post_tool_use": "PostToolUse",
    "posttooluse": "PostToolUse",
    "post-tool-use": "PostToolUse",
    "pre_invocation": "PreInvocation",
    "preinvocation": "PreInvocation",
    "pre-invocation": "PreInvocation",
    "post_invocation": "PostInvocation",
    "postinvocation": "PostInvocation",
    "post-invocation": "PostInvocation",
    "session_start": "SessionStart",
    "sessionstart": "SessionStart",
    "session-start": "SessionStart",
    "stop": "Stop",
}

REMOTE_AGENT_TOOL_ALIASES: Dict[str, str] = {
    "code_execution": "run_command",
    "view_file": "read_file",
    "write_to_file": "write_file",
    "replace_file_content": "edit_file",
    "list_dir": "list_dir",
    "delete_file": "delete_file",
}

_SURFACE_4B_EVENTS: frozenset[str] = frozenset({"pre_tool_execution", "post_tool_execution"})
_CANONICAL_LOWER_EVENTS: frozenset[str] = frozenset({
    "pretooluse",
    "posttooluse",
    "preinvocation",
    "postinvocation",
    "sessionstart",
    "stop",
})
LEGACY_WIRE_EVENT_ALIASES: frozenset[str] = frozenset(
    k
    for k in REMOTE_AGENT_EVENT_ALIASES
    if k not in _SURFACE_4B_EVENTS and k not in _CANONICAL_LOWER_EVENTS
)
LEGACY_WIRE_TOOL_ALIASES: frozenset[str] = frozenset({
    "code_execution",
    "view_file",
    "write_to_file",
    "replace_file_content",
})
_MAX_LEGACY_ALIAS_KEYS: int = 64
_LEGACY_WIRE_ALIAS_HITS: "OrderedDict[str, int]" = OrderedDict()


def _record_legacy_wire_alias_hit(kind: str, alias: str) -> None:
    """Increment bounded LRU in-memory counter for legacy wire alias usage (zero disk I/O)."""
    key = f"{kind}:{alias}"
    if key in _LEGACY_WIRE_ALIAS_HITS:
        _LEGACY_WIRE_ALIAS_HITS[key] += 1
        _LEGACY_WIRE_ALIAS_HITS.move_to_end(key)
        return
    if len(_LEGACY_WIRE_ALIAS_HITS) >= _MAX_LEGACY_ALIAS_KEYS:
        _LEGACY_WIRE_ALIAS_HITS.popitem(last=False)
    _LEGACY_WIRE_ALIAS_HITS[key] = 1


def get_legacy_wire_alias_hits() -> Dict[str, int]:
    """Return a shallow snapshot of bounded legacy wire alias hit counts."""
    return dict(_LEGACY_WIRE_ALIAS_HITS)


def reset_legacy_wire_alias_hits() -> None:
    """Clear the in-memory legacy wire alias hit counter."""
    _LEGACY_WIRE_ALIAS_HITS.clear()


_SURFACE_4B_KEYS: frozenset[str] = frozenset({
    "tool_call",
    "tool_name",
    "tool_input",
    "tool_output",
    "environment_id",
})


def _pending_advisories_path(conv_id: str, state_dir: Optional[Path] = None) -> Path:
    """Returns CID-scoped path for queued one-shot PreInvocation advisories."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    safe_cid = sanitize_conv_id(conv_id or "default")
    return base / f"pending_advisories_{safe_cid}.json"


def build_system_message_step(
    system_message: str = "",
    *,
    user_markdown: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Builds a PreInvocation/SessionStart systemMessage step supporting optional metadata.user_markdown."""
    meta: Dict[str, Any] = dict(metadata) if isinstance(metadata, dict) else {}
    if isinstance(user_markdown, str) and user_markdown.strip():
        meta["user_markdown"] = user_markdown.strip()
    return {
        "systemMessage": {
            "systemMessage": str(system_message or ""),
            "metadata": meta,
        }
    }


def build_user_only_strip_step(
    user_markdown: str,
    *,
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Builds a zero-token UI-only injectStep (systemMessage='') with metadata.user_markdown."""
    cleaned = str(user_markdown or "").strip()
    if not cleaned:
        return None
    return build_system_message_step("", user_markdown=cleaned, metadata=metadata)


def format_regent_status_strip(
    *,
    mcp_saved_bytes: int = 0,
    mcp_saved_pct: float = 0.0,
    spills_prevented: int = 0,
    re_named_count: int = 0,
    re_open_unknowns: int = 0,
    automation_id: Optional[str] = None,
    surface: Optional[str] = None,
) -> str:
    """Formats a concise zero-token Markdown status strip with Desktop pills and CLI fallback."""
    from harness.ux.pills import customization_pill, is_desktop_surface

    parts: List[str] = []
    if mcp_saved_bytes > 0:
        kb = mcp_saved_bytes / 1024.0
        spill_txt = f" · `{spills_prevented}` spill(s) prevented" if spills_prevented > 0 else ""
        parts.append(f"MCP pruned **`{kb:.1f} KiB`** (`-{mcp_saved_pct:.0f}%`){spill_txt}")
    if re_named_count > 0 or re_open_unknowns > 0:
        parts.append(f"RE Overlay: `{re_named_count}` named · `{re_open_unknowns}` open unknown(s)")
    if not parts:
        return ""
    cockpit_pill = customization_pill("agyis-harness", "Regent Cockpit", surface=surface)
    strip = "> **Agyis Regent** · " + " · ".join(parts) + f" · {cockpit_pill}"
    if automation_id and is_desktop_surface(surface):
        safe_id = "".join(ch for ch in str(automation_id) if ch.isalnum() or ch in ("-", "_"))
        if safe_id:
            strip += f'\n\n<automation-card sidecar-id="{safe_id}"></automation-card>'
    return strip


def read_mcp_pruner_totals(state_dir: Optional[Path] = None, *, max_bytes: int = 262_144) -> tuple[int, int, int]:
    """Reads cumulative (saved_chars, orig_chars, spills_avoided) from mcp_pruner_metrics.jsonl."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    metrics_path = base / "mcp_pruner_metrics.jsonl"
    if not metrics_path.is_file():
        return (0, 0, 0)
    try:
        size = metrics_path.stat().st_size
        if size <= 0:
            return (0, 0, 0)
        with metrics_path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                fh.readline()
            raw_lines = fh.read().decode("utf-8", errors="ignore").splitlines()
    except OSError:
        return (0, 0, 0)
    saved_total = orig_total = spills_total = 0
    for line in raw_lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
        if not isinstance(rec, dict):
            continue
        try:
            saved = int(rec.get("saved_chars") or 0)
            orig = int(rec.get("orig_chars") or 0)
        except (ValueError, TypeError):
            continue
        if saved > 0:
            saved_total += saved
        if orig > 0:
            orig_total += orig
        if rec.get("spill_avoided"):
            spills_total += 1
    return (saved_total, orig_total, spills_total)


def _parse_pending_entry(raw: Any) -> Optional[tuple[str, str]]:
    if isinstance(raw, str):
        text = raw.strip()
        return (text, "") if text else None
    if isinstance(raw, dict):
        sys_msg = str(raw.get("systemMessage") or raw.get("msg") or "").strip()
        umd = str(raw.get("user_markdown") or "").strip()
        if sys_msg or umd:
            return (sys_msg, umd)
    return None


def _read_pending_entries(target: Path) -> List[tuple[str, str]]:
    entries: List[tuple[str, str]] = []
    try:
        if target.is_file() and 0 < target.stat().st_size <= 65_536:
            parsed = json.loads(target.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(parsed, list):
                for raw in parsed:
                    item = _parse_pending_entry(raw)
                    if item is not None:
                        entries.append(item)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return []
    return entries


def enqueue_pending_advisory(
    conv_id: str,
    msg: str = "",
    state_dir: Optional[Path] = None,
    *,
    user_markdown: Optional[str] = None,
    max_items: int = MAX_PENDING_ADVISORIES,
) -> None:
    """Appends a bounded, deduplicated advisory (plus optional user_markdown) to the CID one-shot queue."""
    text = str(msg or "").strip()
    umd = str(user_markdown or "").strip() if isinstance(user_markdown, str) else ""
    if not text and not umd:
        return
    target = _pending_advisories_path(conv_id, state_dir=state_dir)
    cap = max(1, int(max_items))
    entries = _read_pending_entries(target)

    if "[CHECKPOINT HORIZON:" in text:
        entries = [(s, u) for s, u in entries if "[CHECKPOINT HORIZON:" not in s]
    elif text.startswith("[AGYIS:COALESCE "):
        prefix = " ".join(text.split()[:2])
        entries = [(s, u) for s, u in entries if not s.startswith(prefix)]
    elif text.startswith("[AGYIS:EDIT_HINT "):
        prefix = " ".join(text.split()[:2])
        entries = [(s, u) for s, u in entries if not s.startswith(prefix)]
    else:
        entries = [(s, u) for s, u in entries if (s, u) != (text, umd)]
    entries.append((text, umd))
    if len(entries) > cap:
        entries = entries[-cap:]

    serialized: List[Any] = [
        {"systemMessage": s, "user_markdown": u} if u else s for s, u in entries
    ]
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(target, serialized)
    except OSError:
        pass


def _consume_pending_entries(
    conv_id: str,
    state_dir: Optional[Path] = None,
) -> List[tuple[str, str]]:
    target = _pending_advisories_path(conv_id, state_dir=state_dir)
    if not target.is_file():
        return []
    entries = _read_pending_entries(target)
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass
    return entries


def drain_pending_advisories(
    conv_id: str,
    state_dir: Optional[Path] = None,
) -> List[str]:
    """Atomically reads and clears all queued one-shot advisories for conv_id as plain strings."""
    return [s or u for s, u in _consume_pending_entries(conv_id, state_dir=state_dir)]


def drain_pending_advisory_steps(
    conv_id: str,
    state_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Atomically drains queued one-shot advisories as injectSteps systemMessage envelopes."""
    return [
        build_system_message_step(s, user_markdown=u or None)
        for s, u in _consume_pending_entries(conv_id, state_dir=state_dir)
    ]


def emit_stderr_diagnostic(msg: str) -> None:
    """Writes a hook operational diagnostic line safely to sys.stderr."""
    text = str(msg or "").strip()
    if not text:
        return
    try:
        sys.stderr.write(text + "\n")
        sys.stderr.flush()
    except OSError:
        pass


def strip_wire_keys(
    result: Dict[str, Any],
    *,
    allowed_keys: frozenset[str] = PRE_TOOL_WIRE_KEYS,
) -> Dict[str, Any]:
    """Filters a hook return dict strictly to protojson-accepted wire fields."""
    if not isinstance(result, dict):
        return {}
    return {k: v for k, v in result.items() if k in allowed_keys}


def read_hook_stdin(
    max_bytes: int = MAX_HOOK_PAYLOAD_BYTES,
    *,
    stream: Optional[Any] = None,
    label: str = "AGYIS HOOK",
) -> str:
    """Safely reads bounded UTF-8 hook stdin (handles isatty, .buffer, and OSError fail-open)."""
    src = stream if stream is not None else sys.stdin
    try:
        if hasattr(src, "isatty") and src.isatty():
            return ""
        if hasattr(src, "buffer"):
            raw = src.buffer.read(max_bytes)
            if isinstance(raw, (bytes, bytearray)):
                return bytes(raw[:max_bytes]).decode("utf-8", errors="replace")
            return str(raw)[:max_bytes] if raw else ""
        text = src.read(max_bytes)
        if isinstance(text, (bytes, bytearray)):
            return bytes(text[:max_bytes]).decode("utf-8", errors="replace")
        return text[:max_bytes] if isinstance(text, str) else ""
    except (OSError, ValueError) as exc:
        emit_stderr_diagnostic(f"[{label}] Failed reading stdin: {exc}")
        return ""


def parse_hook_payload(
    payload: Any,
    *,
    max_bytes: int = MAX_HOOK_PAYLOAD_BYTES,
) -> Dict[str, Any]:
    """Parses dict / bytes / str hook payload within max_bytes, returning {} on invalid JSON."""
    try:
        if isinstance(payload, dict):
            return payload
        if isinstance(payload, (bytes, bytearray)):
            text = bytes(payload[:max_bytes]).decode("utf-8", errors="replace")
        elif isinstance(payload, str):
            text = payload[:max_bytes]
        else:
            return {}
        parsed = json.loads(text) if text and text.strip() else {}
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, ValueError, TypeError):
        return {}


def extract_hook_event_name(payload: Mapping[str, Any]) -> str:
    """Extracts normalized lowercase event name across hookEventName / hookEvent / hook_event / event."""
    if not isinstance(payload, Mapping):
        return ""
    for key in ("hookEventName", "hookEvent", "hook_event", "hook_event_name", "event"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            ev = val.strip().lower()
            if ev in LEGACY_WIRE_EVENT_ALIASES:
                _record_legacy_wire_alias_hit("event", ev)
            return ev
    return ""


def normalize_tool_name(tool_name: Any) -> str:
    """Maps Surface 4B container tool aliases to canonical Antigravity names (100% pass-through otherwise)."""
    if not isinstance(tool_name, str):
        return ""
    stripped = tool_name.strip()
    if not stripped:
        return ""
    low = stripped.lower()
    if low in LEGACY_WIRE_TOOL_ALIASES:
        _record_legacy_wire_alias_hit("tool", low)
    return REMOTE_AGENT_TOOL_ALIASES.get(low, stripped)


def is_remote_agent_4b_payload(payload: Mapping[str, Any]) -> bool:
    """Returns True when payload uses Surface 4B Remote Agent snake_case wire conventions."""
    if not isinstance(payload, Mapping):
        return False
    if extract_hook_event_name(payload) in _SURFACE_4B_EVENTS:
        return True
    if "environment_id" in payload or "tool_call" in payload:
        return True
    return "toolCall" not in payload and any(k in payload for k in _SURFACE_4B_KEYS)


def _extract_raw_tool_and_args(
    payload: Mapping[str, Any],
) -> tuple[str, Dict[str, Any], Dict[str, Any]]:
    """Extracts (raw_tool_name, args_dict, raw_tool_call_dict) across camelCase and snake_case layouts."""
    raw_tc: Dict[str, Any] = {}
    for tc_key in ("toolCall", "tool_call"):
        cand = payload.get(tc_key)
        if isinstance(cand, Mapping):
            raw_tc = dict(cand)
            break

    raw_name = ""
    for cand_name in (raw_tc.get("name"), payload.get("toolName"), payload.get("tool_name")):
        if isinstance(cand_name, str) and cand_name.strip():
            raw_name = cand_name.strip()
            break

    args_dict: Dict[str, Any] = {}
    for cand_args in (
        raw_tc.get("args"),
        raw_tc.get("arguments"),
        raw_tc.get("input"),
        payload.get("toolInput"),
        payload.get("tool_input"),
        payload.get("tool_args"),
    ):
        if isinstance(cand_args, Mapping):
            args_dict = dict(cand_args)
            break
        if isinstance(cand_args, str) and cand_args.lstrip().startswith("{"):
            try:
                parsed_args = json.loads(cand_args)
                if isinstance(parsed_args, dict):
                    args_dict = parsed_args
                    break
            except (json.JSONDecodeError, ValueError):
                pass

    return raw_name, args_dict, raw_tc


def normalize_hook_payload(
    raw_payload: Any,
    *,
    alias_tools: bool = True,
) -> Dict[str, Any]:
    """Normalizes Antigravity camelCase and Surface 4B snake_case hook payloads into canonical camelCase."""
    if isinstance(raw_payload, Mapping):
        out: Dict[str, Any] = dict(raw_payload)
    else:
        out = parse_hook_payload(raw_payload)
    if not out:
        return {}

    raw_event = extract_hook_event_name(out)
    canonical_event = REMOTE_AGENT_EVENT_ALIASES.get(raw_event, "")
    if canonical_event:
        out["hookEventName"] = canonical_event

    raw_name, args_dict, raw_tc = _extract_raw_tool_and_args(out)
    canonical_name = normalize_tool_name(raw_name) if (alias_tools and raw_name) else raw_name
    if canonical_name:
        normalized_tc = dict(raw_tc)
        normalized_tc["name"] = canonical_name
        normalized_tc["args"] = dict(args_dict)
        out["toolCall"] = normalized_tc
        out["toolName"] = canonical_name
        out["toolInput"] = dict(args_dict)
        if raw_name and canonical_name != raw_name:
            out["rawToolName"] = raw_name
    elif args_dict and "toolInput" not in out:
        out["toolInput"] = dict(args_dict)

    if "toolResponse" not in out:
        for resp_key in ("tool_response", "tool_output", "tool_result"):
            if resp_key in out and out[resp_key] is not None:
                out["toolResponse"] = out[resp_key]
                break
    if "toolOutput" not in out:
        if "tool_output" in out and out["tool_output"] is not None:
            out["toolOutput"] = out["tool_output"]
        elif isinstance(out.get("toolResponse"), str):
            out["toolOutput"] = out["toolResponse"]
    if "error" not in out and "tool_error" in out and out["tool_error"] is not None:
        out["error"] = out["tool_error"]
    if "exitCode" not in out and "exit_code" in out and out["exit_code"] is not None:
        out["exitCode"] = out["exit_code"]

    if not out.get("conversationId"):
        for cid_key in ("conversation_id", "environment_id", "session_id"):
            cid_val = out.get(cid_key)
            if isinstance(cid_val, str) and cid_val.strip():
                out["conversationId"] = cid_val.strip()
                break
    if "stepIdx" not in out:
        for step_key in ("step_idx", "step_index"):
            if step_key in out and out[step_key] is not None:
                out["stepIdx"] = out[step_key]
                break
    if "workspacePaths" not in out and isinstance(out.get("workspace_paths"), list):
        out["workspacePaths"] = list(out["workspace_paths"])

    return out


__all__ = [
    "LEGACY_WIRE_EVENT_ALIASES",
    "LEGACY_WIRE_TOOL_ALIASES",
    "MAX_HOOK_PAYLOAD_BYTES",
    "MAX_PENDING_ADVISORIES",
    "POST_INVOCATION_WIRE_KEYS",
    "PRE_TOOL_WIRE_KEYS",
    "REMOTE_AGENT_EVENT_ALIASES",
    "REMOTE_AGENT_TOOL_ALIASES",
    "STOP_WIRE_KEYS",
    "build_system_message_step",
    "build_user_only_strip_step",
    "drain_pending_advisories",
    "drain_pending_advisory_steps",
    "emit_stderr_diagnostic",
    "enqueue_pending_advisory",
    "extract_hook_event_name",
    "format_regent_status_strip",
    "get_legacy_wire_alias_hits",
    "is_remote_agent_4b_payload",
    "normalize_hook_payload",
    "normalize_tool_name",
    "parse_hook_payload",
    "read_hook_stdin",
    "read_mcp_pruner_totals",
    "reset_legacy_wire_alias_hits",
    "strip_wire_keys",
]
