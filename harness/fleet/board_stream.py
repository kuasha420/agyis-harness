# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib stream-json event normalization and monotonic activity guards."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

TERMINAL_OR_IDLE_STATES = frozenset({"waiting", "stopped", "done", "failed", "killed"})
GENERIC_ACTIVITIES = frozenset({"", "working", "running", "in_progress", "started", "session initialized"})
_TOTAL_TOKEN_KEYS = ("tokens_used", "total_tokens", "totalTokenCount", "total_token_count")
_INPUT_TOKEN_KEYS = ("input_tokens", "prompt_tokens", "promptTokenCount", "prompt_token_count")
_OUTPUT_TOKEN_KEYS = ("output_tokens", "completion_tokens", "candidatesTokenCount", "candidates_token_count")
_CACHE_READ_KEYS = ("cache_read_input_tokens", "cache_read_tokens")
_CACHE_CREATE_KEYS = ("cache_creation_input_tokens",)
_USAGE_CONTAINER_KEYS = ("usage", "usageMetadata", "usage_metadata", "token_usage", "tokenUsage")


def _first_nonempty_str(*values: Any) -> str:
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), "")


def _first_nonneg_int(*values: Any) -> Optional[int]:
    return next((max(0, v) for v in values if isinstance(v, int) and not isinstance(v, bool)), None)


def _extract_error_text(raw_err: Any) -> str:
    if isinstance(raw_err, dict):
        return _first_nonempty_str(raw_err.get("message"), raw_err.get("error")) or str(raw_err).strip()
    return str(raw_err).strip() if raw_err else ""


def _collect_usage_dicts(*containers: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    found: List[Mapping[str, Any]] = []
    for box in containers:
        for key in _USAGE_CONTAINER_KEYS:
            val = box.get(key)
            if isinstance(val, Mapping) and val:
                found.append(val)
    return found


def _sum_usage_components(box: Mapping[str, Any]) -> Optional[int]:
    inp = _first_nonneg_int(*(box.get(k) for k in _INPUT_TOKEN_KEYS))
    out = _first_nonneg_int(*(box.get(k) for k in _OUTPUT_TOKEN_KEYS))
    cache_read = _first_nonneg_int(*(box.get(k) for k in _CACHE_READ_KEYS))
    cache_create = _first_nonneg_int(*(box.get(k) for k in _CACHE_CREATE_KEYS))
    if inp is None and out is None and cache_read is None and cache_create is None:
        return None
    return (inp or 0) + (out or 0) + (cache_read or 0) + (cache_create or 0)


def _extract_usage_tokens(obj: Mapping[str, Any], step_obj: Mapping[str, Any], nested: Mapping[str, Any]) -> Optional[int]:
    usage_dicts = _collect_usage_dicts(obj, step_obj, nested)
    for box in (obj, step_obj, nested, *usage_dicts):
        if (direct := _first_nonneg_int(*(box.get(k) for k in _TOTAL_TOKEN_KEYS))) is not None:
            return direct
    for box in (*usage_dicts, step_obj, obj, nested):
        if (comp := _sum_usage_components(box)) is not None:
            return comp
    inp = _first_nonneg_int(*(b.get(k) for b in (*usage_dicts, step_obj, obj, nested) for k in _INPUT_TOKEN_KEYS))
    out = _first_nonneg_int(*(b.get(k) for b in (*usage_dicts, step_obj, obj, nested) for k in _OUTPUT_TOKEN_KEYS))
    if inp is not None and out is not None:
        return inp + out
    return None


def _extract_step_activity(obj: Mapping[str, Any], step_obj: Mapping[str, Any]) -> Tuple[str, bool]:
    tool_call = next(
        (v for v in (obj.get("tool_call"), obj.get("toolCall"), step_obj.get("tool_call"), step_obj.get("toolCall")) if isinstance(v, Mapping)),
        {},
    )
    tool_name = _first_nonempty_str(
        obj.get("tool"), obj.get("tool_name"), obj.get("toolName"),
        step_obj.get("tool"), step_obj.get("tool_name"), step_obj.get("toolName"),
        tool_call.get("name"), tool_call.get("tool_name"),
    )
    step_type = _first_nonempty_str(step_obj.get("type"), step_obj.get("step_type"), step_obj.get("kind"), obj.get("step_type"))
    explicit_text = _first_nonempty_str(
        obj.get("activity"), obj.get("summary"), step_obj.get("activity"), step_obj.get("summary"),
        obj.get("status"), step_obj.get("status"),
    )
    if explicit_text and explicit_text.lower() not in GENERIC_ACTIVITIES:
        return explicit_text[:240], True
    if tool_name:
        return f"tool: {tool_name}"[:240], True
    if step_type:
        return step_type[:240], True
    if explicit_text:
        return explicit_text[:240], False
    return "working", False


def parse_stream_json_event(raw_line: Union[str, bytes]) -> Optional[Dict[str, Any]]:
    """Parse one NDJSON line from `agy --output-format stream-json` into a normalized event dict."""
    text = (raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, (bytes, bytearray)) else str(raw_line or "")).strip()
    if not text or not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    raw_kind = str(obj.get("event") or obj.get("type") or "").strip().lower()
    step_obj = obj["step"] if isinstance(obj.get("step"), dict) else {}
    nested = obj["result"] if isinstance(obj.get("result"), dict) else {}
    tokens_used = _extract_usage_tokens(obj, step_obj, nested)
    steps = _first_nonneg_int(
        obj.get("steps"), obj.get("step"), obj.get("step_index"),
        step_obj.get("index"), step_obj.get("step_index"), step_obj.get("idx"),
        nested.get("steps"), nested.get("step"), nested.get("step_index"),
    )
    base = {
        "conversation_id": _first_nonempty_str(
            obj.get("conversation_id"), obj.get("session_id"), step_obj.get("conversation_id"),
            nested.get("conversation_id"), nested.get("session_id"),
        ),
        "model": _first_nonempty_str(obj.get("model"), step_obj.get("model"), nested.get("model")),
        "steps": steps, "tokens_used": tokens_used, "raw": obj,
    }
    if raw_kind in {"init", "session_init", "system"}:
        return {"kind": "init", "state": "working", "activity": (_first_nonempty_str(obj.get("activity")) or "session initialized")[:240], **base}
    if raw_kind in {"step_update", "step", "progress", "tool_use", "assistant"}:
        summary, explicit = _extract_step_activity(obj, step_obj)
        return {"kind": "step_update", "state": "working", "activity": summary, "activity_explicit": explicit, **base}
    if raw_kind in {"result", "turn_complete", "done"}:
        err_val = _extract_error_text(obj.get("error") or nested.get("error"))
        status_val = _first_nonempty_str(nested.get("status"), obj.get("status")).lower()
        is_err = bool(obj.get("is_error") or nested.get("is_error") or err_val or status_val in {"error", "failed", "failure"})
        raw_str_result = obj.get("result") if isinstance(obj.get("result"), str) else ""
        summary = _first_nonempty_str(nested.get("response"), nested.get("summary"), nested.get("text"), raw_str_result, obj.get("summary"), obj.get("text"), err_val)
        return {
            "kind": "result", "state": "stopped" if is_err else "waiting", "is_error": is_err,
            "activity": (summary or ("turn failed" if is_err else "turn complete; waiting"))[:240],
            **({"error": err_val[:400]} if is_err and err_val else {}), **base,
        }
    if raw_kind in {"error", "fatal", "exception"}:
        err_msg = _extract_error_text(obj.get("error") or obj.get("message")) or "stream error"
        return {"kind": "error", "state": "stopped", "is_error": True, "activity": f"error: {err_msg}"[:240], "error": err_msg[:400], **base}
    return None


def prepare_activity_update(
    body: Mapping[str, Any], current_member: Mapping[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, str]]]:
    """Build monotonic, terminal-safe kwargs for `board_db.update_member_activity`."""
    kwargs: Dict[str, Any] = {k: str(body[k]) for k in ("state", "activity", "conversation_id", "model") if body.get(k) is not None}
    for ik in ("steps", "tokens_used", "last_read_seq", "last_post_seq"):
        if body.get(ik) is not None:
            try:
                val = int(body[ik])
            except (TypeError, ValueError):
                return None, (400, f"Field {ik!r} must be an integer")
            if ik in {"steps", "tokens_used"}:
                val = max(int(current_member.get(ik) or 0), max(0, val))
            kwargs[ik] = val
    cur_state = str(current_member.get("state") or "").strip().lower()
    is_watcher = bool(body.get("preserve_terminal")) or str(body.get("source") or "").strip().lower() == "watcher"
    if cur_state == "killed":
        kwargs.pop("state", None)
        kwargs.pop("activity", None)
    elif is_watcher and cur_state in TERMINAL_OR_IDLE_STATES:
        kwargs.pop("state", None)
        kwargs.pop("activity", None)
    elif is_watcher and "activity" in kwargs:
        inc_act = str(kwargs["activity"]).strip().lower()
        cur_act = str(current_member.get("activity") or "").strip().lower()
        if inc_act in GENERIC_ACTIVITIES and cur_act not in GENERIC_ACTIVITIES:
            kwargs.pop("activity", None)
    meta_patch = body.get("metadata_patch")
    if isinstance(meta_patch, dict):
        kwargs["metadata_patch"] = meta_patch
    return kwargs, None


def build_activity_lookup_response(fleet_id: str, member: Mapping[str, Any]) -> Dict[str, Any]:
    """Build compact read-only member identity/telemetry payload for `GET /api/board/activity`."""
    return {
        "ok": True,
        "fleet_id": fleet_id,
        "member": str(member.get("name") or ""),
        "conversation_id": str(member.get("conversation_id") or ""),
        "state": str(member.get("state") or ""),
        "workspace_path": str(member.get("workspace_path") or ""),
        "steps": int(member.get("steps") or 0),
        "tokens_used": int(member.get("tokens_used") or 0),
    }


def execute_activity_get(
    board_db: Any, query: Mapping[str, List[str]], *, fallback_fleet_id: str,
) -> Tuple[int, Dict[str, Any]]:
    """Handle `GET /api/board/activity` read-only member identity/counter lookup."""
    req_fleet = (query.get("fleet_id") or [""])[0].strip() or fallback_fleet_id or None
    eff_id = board_db.resolve_active_fleet_id(req_fleet)
    if not eff_id or board_db.get_fleet(eff_id) is None:
        return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
    member_name = ((query.get("member") or query.get("name") or query.get("agent") or [""])[0]).strip()
    if not member_name:
        return 400, {"ok": False, "error": "Query parameter 'member' (or 'name'/'agent') is required"}
    mem = board_db.get_member(eff_id, member_name)
    return (200, build_activity_lookup_response(eff_id, mem)) if mem is not None else (404, {"ok": False, "error": f"Member {member_name!r} not found"})


def execute_activity_post(
    board_db: Any, body: Mapping[str, Any], *, fallback_fleet_id: str,
) -> Tuple[int, Dict[str, Any], Optional[Tuple[str, str]]]:
    """Handle `POST /api/board/activity` with monotonic counters & terminal-state preservation."""
    req_fleet = str(body.get("fleet_id") or "").strip() or fallback_fleet_id or None
    eff_id = board_db.resolve_active_fleet_id(req_fleet)
    if not eff_id or board_db.get_fleet(eff_id) is None:
        return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}, None
    member_name = str(body.get("member") or body.get("name") or body.get("agent") or "").strip()
    if not member_name:
        return 400, {"ok": False, "error": "Field 'member' (or 'name'/'agent') is required"}, None
    cur = board_db.get_member(eff_id, member_name)
    if cur is None:
        return 404, {"ok": False, "error": f"Member {member_name!r} not found"}, None
    kwargs, err = prepare_activity_update(body, cur)
    if err is not None or kwargs is None:
        code, msg = err or (400, "Invalid activity payload")
        return code, {"ok": False, "error": msg}, None
    try:
        updated = board_db.update_member_activity(eff_id, member_name, **kwargs)
    except ValueError as exc:
        return 400, {"ok": False, "error": str(exc)}, None
    if updated is None:
        return 404, {"ok": False, "error": f"Member {member_name!r} not found"}, None
    tick_kind = "sub_swarm" if (isinstance(kwargs.get("metadata_patch"), dict) and "sub_swarm" in kwargs["metadata_patch"]) else "activity"
    return 200, {"ok": True, "fleet_id": eff_id, "member": updated}, (eff_id, tick_kind)


__all__ = [
    "GENERIC_ACTIVITIES",
    "TERMINAL_OR_IDLE_STATES",
    "build_activity_lookup_response",
    "execute_activity_get",
    "execute_activity_post",
    "parse_stream_json_event",
    "prepare_activity_update",
]
