# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Step/turn/intervention projection and upsert helpers for telemetry extraction (ADR-014, ADR-030).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

from harness.telemetry.integrity_dedup import compute_canonical_args_hash
from harness.telemetry.lineage_repair import is_parent_timestamp_inverted, propagate_workspace_to_descendants, resolve_parent_workspace_path
from harness.telemetry.models import calculate_duration, clean_error_snippet, normalize_child_rows, normalize_model, normalize_utc_iso
from harness.telemetry.sibling_db import sanitize_model_display_name
from harness.trajectory.health import is_transcript_checkpoint_step
from harness.trajectory.protobuf import extract_context_window_from_json


_MODEL_ID_PATTERN = re.compile(
    r"\b(gemini-(?:4-)?(?:neon|hydrogen|helium|argon|carbon|1m)(?:-[a-z0-9._-]+)?|"
    r"gemini-pro-(?:orchestrator|coordinator)(?:-[a-z0-9._-]+)?|"
    r"gemini-3\.8-flash(?:-[a-z0-9._-]+)?|"
    r"gemini-[234](?:\.\d+)?-(?:pro|flash|ultra)(?:-[a-z0-9._-]+)?|"
    r"claude-(?:sonnet|opus|haiku)-[0-9a-z._-]+|"
    r"claude-[0-9._-]+-(?:sonnet|opus|haiku)(?:-[a-z0-9._-]+)?|"
    r"gpt-oss-120b(?:-[a-z0-9._-]+)?|"
    r"gpt-[45](?:\.\d+)?(?:-[a-z0-9._-]+)?)\b",
    re.IGNORECASE,
)

_WORKSPACE_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"Active Workspaces:\s*\n\s*-\s*((?:/|[A-Za-z]:[\\/])[^\n\r]+)"),
    re.compile(r"Command Working Directory:\s*((?:/|[A-Za-z]:[\\/])[^\n\r]+)"),
    re.compile(r"(/(?:home|Users|root|workspace|var|opt|srv)(?:/[a-zA-Z0-9_.\-]+)*/Dev/[a-zA-Z0-9_.\-]*[a-zA-Z0-9_\-])"),
)
_WORKSPACE_TRAILING_PUNCT = ".,;:)"

_RE_MODEL_SELECTION = re.compile(r"Model Selection` from .*? to ([^\n\r`]+)")
_RE_CLEAN_PROMPT = re.compile(
    r"<USER_REQUEST>|\</USER_REQUEST\>|<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>"
)
_RE_CREATED_AT = re.compile(r"Created At:\s*([^\n\r]+)")
_RE_COMPLETED_AT = re.compile(r"Completed At:\s*([^\n\r]+)")
_RE_EXIT_CODE = re.compile(r"(?:failed with exit code:|exited with code)\s*(\d+)", re.IGNORECASE)
_PATH_ARG_KEYS = ("Path", "TargetFile", "AbsolutePath", "FilePath", "file_path", "path", "SearchPath", "DirectoryPath", "SearchDirectory", "Target")
_READ_TOOL_NAMES = frozenset({"read_file", "view_file", "view_file_outline", "view_code_item"})
_EDIT_TOOL_NAMES = frozenset({"edit_file", "replace_file_content", "multi_replace_file_content", "write_file", "write_to_file"})
_EDIT_PAYLOAD_KEYS = ("StartLine", "start_line", "EndLine", "end_line", "Target", "TargetContent", "Replacement", "ReplacementContent", "Edits", "ReplacementChunks", "CodeContent", "Content", "Overwrite", "Append", "AllowMultiple")


def _extract_step_model(step: Dict[str, Any]) -> Optional[str]:
    """Extracts explicit model identifier from step fields or nested metadata (incl. Gemini 4 Neon/Hydrogen)."""
    for key in ("model", "response_model", "responseModel", "model_id", "modelId"):
        val = step.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    meta = step.get("metadata")
    if isinstance(meta, dict):
        for sub_key in ("modelUsage", "model_usage", "generatorMetadata", "generator_metadata"):
            sub = meta.get(sub_key)
            if isinstance(sub, dict):
                for m_key in ("model", "responseModel", "response_model", "modelId"):
                    val = sub.get(m_key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        for m_key in ("model", "responseModel", "response_model"):
            val = meta.get(m_key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _pos_int(val: Any) -> int:
    return int(val) if isinstance(val, (int, float)) and int(val) > 0 else 0


def normalize_cli_json_usage(
    usage: Dict[str, Any],
    *,
    output_includes_thinking: bool = True,
) -> Dict[str, int]:
    """Normalizes `agy --output-format json` usage so thinking tokens are never double-counted."""
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0, "thought_tokens": 0}
    in_tok = _pos_int(usage.get("input_tokens") or usage.get("inputTokens") or usage.get("promptTokenCount"))
    cache_tok = _pos_int(usage.get("cache_read_tokens") or usage.get("cacheReadTokens") or usage.get("cachedContentTokenCount"))
    raw_out = _pos_int(usage.get("output_tokens") or usage.get("outputTokens") or usage.get("candidatesTokenCount"))
    think_tok = _pos_int(
        usage.get("thinking_tokens")
        or usage.get("thinkingTokens")
        or usage.get("thought_tokens")
        or usage.get("thoughtTokens")
        or usage.get("thoughtsTokenCount")
    )
    has_separate_candidates = usage.get("candidatesTokenCount") is not None
    if output_includes_thinking and think_tok > 0 and not has_separate_candidates and raw_out >= think_tok:
        out_tok = raw_out - think_tok
    else:
        out_tok = raw_out
    return {
        "input_tokens": in_tok,
        "cache_read_tokens": cache_tok,
        "output_tokens": out_tok,
        "thought_tokens": think_tok,
    }


def _extract_step_usage_and_model(
    step: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str], int, int, int, int, int, int]:
    """Extracts (model_slug, model_display_name, in_tok, cache_tok, out_tok, thought_tok, est_tok, max_ctx)."""
    meta = step.get("metadata") if isinstance(step.get("metadata"), dict) else {}
    usage = meta.get("modelUsage") or meta.get("model_usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    slug = step.get("model_slug") or step.get("modelSlug") or meta.get("modelSlug") or meta.get("model_slug") or usage.get("modelSlug")
    disp = step.get("model_display_name") or step.get("modelDisplayName") or meta.get("modelDisplayName") or meta.get("model_display_name")
    slug_s = slug.strip() if isinstance(slug, str) and slug.strip() else None
    disp_s = sanitize_model_display_name(disp)

    in_tok = _pos_int(step.get("input_tokens") or step.get("inputTokens") or usage.get("inputTokens") or usage.get("input_tokens") or usage.get("promptTokenCount"))
    cache_tok = _pos_int(step.get("cache_read_tokens") or step.get("cacheReadTokens") or usage.get("cacheReadTokens") or usage.get("cache_read_tokens") or usage.get("cachedContentTokenCount"))
    out_tok = _pos_int(step.get("output_tokens") or step.get("outputTokens") or usage.get("outputTokens") or usage.get("output_tokens") or usage.get("candidatesTokenCount"))
    thought_tok = _pos_int(step.get("thought_tokens") or step.get("thoughtTokens") or usage.get("thoughtTokens") or usage.get("thought_tokens") or usage.get("thoughtsTokenCount"))
    if (
        bool(step.get("output_includes_thinking") or step.get("outputIncludesThinking") or usage.get("output_includes_thinking"))
        and thought_tok > 0
        and out_tok >= thought_tok
    ):
        out_tok -= thought_tok
    est_tok, max_ctx = extract_context_window_from_json(step)
    return slug_s, disp_s, in_tok, cache_tok, out_tok, thought_tok, est_tok, max_ctx


def _detect_content_model(s_type: str, content_str: str) -> Optional[str]:
    """Extracts model identifier from system/user/planner step text when explicit metadata is absent."""
    if s_type not in ("SYSTEM_MESSAGE", "USER_INPUT", "PLANNER_RESPONSE"):
        return None
    if "Model Selection" in content_str:
        m_sel = _RE_MODEL_SELECTION.search(content_str)
        if m_sel:
            cleaned = sanitize_model_display_name(m_sel.group(1))
            if cleaned:
                return cleaned
    m_id = _MODEL_ID_PATTERN.search(content_str)
    return m_id.group(1).strip() if m_id else None


def _build_tool_args_signature(
    t_name: str,
    t_args: Any,
    target_path: Optional[Any],
    cmd_line: Optional[Any],
) -> str:
    """Builds a distinguishing argument signature so paginated reads and multi-hunk edits are distinct."""
    if not isinstance(t_args, dict):
        return str(target_path or cmd_line or t_args)
    if t_name in _READ_TOOL_NAMES:
        start = t_args.get("StartLine", t_args.get("start_line"))
        end = t_args.get("EndLine", t_args.get("end_line"))
        offset = t_args.get("ByteOffset", t_args.get("byte_offset", t_args.get("ItemOffset")))
        node = t_args.get("NodePaths", t_args.get("ItemPath"))
        sig = f"{target_path}|L{start}:{end}|B{offset}"
        return f"{sig}|N{node}" if node is not None else sig
    if t_name in _EDIT_TOOL_NAMES:
        edit_payload = {k: t_args[k] for k in _EDIT_PAYLOAD_KEYS if k in t_args}
        if edit_payload:
            canonical = json.dumps(edit_payload, sort_keys=True, default=str)
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
            return f"{target_path}|H{digest}"
        return str(target_path or json.dumps(t_args, sort_keys=True, default=str))
    if cmd_line is not None:
        cwd = t_args.get("Cwd") or t_args.get("cwd")
        return f"{cmd_line}|CWD={cwd}" if cwd else str(cmd_line)
    canonical = json.dumps(t_args, sort_keys=True, default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"{target_path}|H{digest}" if target_path else f"H{digest}"


def _project_step_tools(raw_tools: Any) -> Tuple[int, Optional[List[Tuple[Any, ...]]]]:
    """Projects raw tool_calls list into compact tuples for downstream extraction."""
    if not isinstance(raw_tools, list):
        return 0, None
    tool_count = len(raw_tools)
    if not raw_tools:
        return 0, None
    projected_tools: List[Tuple[Any, ...]] = []
    for tc in raw_tools:
        if not isinstance(tc, dict):
            continue
        t_name = tc.get("name", "unknown")
        t_args = tc.get("modified_args") or tc.get("modifiedArgs") or tc.get("args", {})
        if isinstance(t_args, str):
            try:
                parsed_args = json.loads(t_args)
                if isinstance(parsed_args, dict):
                    t_args = parsed_args
            except (json.JSONDecodeError, ValueError):
                pass
        is_dict_args = isinstance(t_args, dict)
        target_path = next((t_args.get(k) for k in _PATH_ARG_KEYS if t_args.get(k)), None) if is_dict_args else None
        cmd_line = t_args.get("CommandLine") if is_dict_args else None
        args_json = json.dumps(t_args) if is_dict_args else str(t_args)
        sig_val = _build_tool_args_signature(t_name, t_args, target_path, cmd_line)
        projected_tools.append((t_name, target_path, cmd_line, sig_val, args_json, str(t_args)[:250]))
    return tool_count, projected_tools


def _extract_step_res_meta(
    s: Dict[str, Any], content_str: str, content_length: int, status: str
) -> Tuple[Any, ...]:
    """Extracts execution timing, exit code, and error preview metadata from a result step."""
    step_err = s.get("error")
    step_err_bool = bool(step_err)
    step_err_800 = str(step_err)[:800] if step_err else ""
    res_started_at = res_completed_at = res_duration = res_exit_code = None
    res_has_exec_err = res_has_trunc_tag = False
    res_output_lines, res_err_preview = 0, ""
    if content_str:
        res_output_lines = content_str.count("\n") + 1
        m_created, m_completed = _RE_CREATED_AT.search(content_str), _RE_COMPLETED_AT.search(content_str)
        if m_created and m_completed:
            res_started_at = normalize_utc_iso(m_created.group(1).strip())
            res_completed_at = normalize_utc_iso(m_completed.group(1).strip())
            res_duration = calculate_duration(res_started_at, res_completed_at)
        m_exit = _RE_EXIT_CODE.search(content_str)
        if m_exit:
            res_exit_code = int(m_exit.group(1))
        res_has_exec_err = "Encountered error in tool execution:" in content_str
        res_has_trunc_tag = "<truncated" in content_str
        if (res_exit_code is not None and res_exit_code != 0) or (
            res_exit_code is None and (step_err_bool or res_has_exec_err or status == "ERROR")
        ):
            res_err_preview = clean_error_snippet(content_str, max_chars=200)
    trunc_fields = s.get("truncated_fields")
    return (
        status, content_length, res_output_lines, res_started_at, res_completed_at, res_duration,
        res_exit_code, step_err_bool, step_err_800, res_has_exec_err, res_has_trunc_tag,
        bool(trunc_fields and "content" in trunc_fields), res_err_preview,
    )


def _normalize_workspace_path(raw: Optional[str]) -> Optional[str]:
    """Strips surrounding whitespace, trailing prose punctuation, and trailing slash."""
    if not raw:
        return None
    cleaned = raw.strip().rstrip(_WORKSPACE_TRAILING_PUNCT).strip()
    return (cleaned.rstrip("/") if len(cleaned) > 1 else cleaned) or None


def _is_partial_prefix(short: str, long: str) -> bool:
    """True when `short` is a truncated basename prefix of `long` in the same parent dir."""
    return len(long) > len(short) and long.startswith(short) and "/" not in long[len(short):]


def _select_best_workspace(candidates: List[Tuple[str, bool]]) -> Optional[str]:
    """Selects best workspace path, skipping truncated prefixes when a longer path or real dir exists."""
    if not candidates:
        return None
    seen: Dict[str, bool] = {}
    for path, is_explicit in candidates:
        seen[path] = seen.get(path, False) or is_explicit
    paths = list(seen.keys())
    isdir_map: Dict[str, bool] = {}
    for p in paths:
        try:
            isdir_map[p] = Path(p).is_dir()
        except OSError:
            isdir_map[p] = False
    pool = [p for p in paths if isdir_map[p] or not any(_is_partial_prefix(p, o) for o in paths)]
    return min(pool, key=lambda p: (0 if seen[p] else 1, 0 if isdir_map[p] else 1))


def _project_transcript_step(
    s: Dict[str, Any], ws_out: Optional[List[Tuple[str, bool]]] = None,
) -> Dict[str, Any]:
    """Projects a raw JSONL transcript step to bounded fields, discarding multi-MB blobs."""
    raw_idx = s.get("step_index")
    has_int_idx = isinstance(raw_idx, int) and not isinstance(raw_idx, bool)
    raw_step_index = raw_idx if "step_index" in s else 0
    s_type, source, status = s.get("type", "UNKNOWN"), s.get("source", "UNKNOWN"), s.get("status", "DONE")
    created_at_iso = normalize_utc_iso(s.get("created_at"))

    raw_content = s.get("content", "")
    content_str = str(raw_content)
    err_parts = [
        val.get("message") or val.get("error") or json.dumps(val) if isinstance(val, dict) else str(val)
        for val in (s.get("error"), s.get("error_message"), s.get("errorMessage"))
        if val
    ]
    s_error_text = "\n".join(p.strip() for p in err_parts if str(p).strip())
    content_length = len(content_str)
    content_snippet = content_str[:200] if content_str.strip() else (s_error_text[:200] if s_error_text else None)

    s_model = _extract_step_model(s)
    s_content_model = None if s_model else _detect_content_model(s_type, content_str)

    ws_cands: List[Tuple[str, bool]] = []
    if content_str:
        for idx_p, ws_pat in enumerate(_WORKSPACE_PATTERNS):
            for m_ws in ws_pat.finditer(content_str):
                norm = _normalize_workspace_path(m_ws.group(1))
                if norm:
                    ws_cands.append((norm, idx_p < 2))
    if ws_out is not None:
        ws_out.extend(ws_cands)
    s_workspace = _select_best_workspace(ws_cands)

    clean_prompt: Optional[str] = None
    if raw_idx != 0 and (s_type == "USER_INPUT" or source == "USER_EXPLICIT"):
        clean_prompt = _RE_CLEAN_PROMPT.sub("", content_str).strip() or None

    tool_count, projected_tools = _project_step_tools(s.get("tool_calls", []))
    res_meta = _extract_step_res_meta(s, content_str, content_length, status) if has_int_idx else None

    is_cp_step = (
        s_type in ("CHECKPOINT", "CORTEX_STEP_TYPE_CHECKPOINT")
        or isinstance(s.get("checkpoint"), dict)
        or is_transcript_checkpoint_step(s)
    )
    return {
        "int_idx": raw_idx if has_int_idx else None, "raw_step_index": raw_step_index,
        "sort_key": raw_idx if has_int_idx else 0, "type": s_type, "source": source,
        "status": status, "created_at_iso": created_at_iso, "content_length": content_length,
        "content_snippet": content_snippet, "s_error_text": s_error_text,
        "has_thinking": 1 if s.get("thinking") else 0,
        "thinking_length": len(str(s.get("thinking", ""))), "tool_count": tool_count,
        "usage": _extract_step_usage_and_model(s), "is_cp_step": is_cp_step,
        "s_model": s_model, "s_content_model": s_content_model, "s_workspace": s_workspace,
        "clean_prompt": clean_prompt, "tools": projected_tools, "res_meta": res_meta,
    }


def read_projected_steps(transcript_path: Path) -> Optional[List[Dict[str, Any]]]:
    """Reads and projects JSONL transcript steps sorted by sort_key.

    Deduplicates append-only rewound integer step_index rows (latest row wins)
    so rewound turns are never double-counted in token or tool-call aggregates.
    """
    by_idx: Dict[int, Tuple[Dict[str, Any], List[Tuple[str, bool]]]] = {}
    unindexed: List[Tuple[Dict[str, Any], List[Tuple[str, bool]]]] = []
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip():
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            ws_cands: List[Tuple[str, bool]] = []
                            proj = _project_transcript_step(obj, ws_out=ws_cands)
                            int_idx = proj["int_idx"]
                            if int_idx is not None:
                                by_idx[int_idx] = (proj, ws_cands)
                            else:
                                unindexed.append((proj, ws_cands))
                    except (json.JSONDecodeError, ValueError):
                        continue
    except (FileNotFoundError, OSError):
        return None
    pairs = list(by_idx.values()) + unindexed
    if not pairs:
        return None
    pairs.sort(key=lambda item: item[0]["sort_key"])
    steps = [item[0] for item in pairs]
    session_cands = [c for _, cands in pairs for c in cands]
    if session_cands:
        base_paths = [p for p, _ in session_cands]
        for s in steps:
            for _tn, tp, cmd, *_ in s["tools"] or ():
                for val in (tp, cmd):
                    if isinstance(val, str) and val:
                        for m_ws in _WORKSPACE_PATTERNS[2].finditer(val):
                            norm = _normalize_workspace_path(m_ws.group(1))
                            if norm and any(_is_partial_prefix(bp, norm) for bp in base_paths):
                                session_cands.append((norm, False))
        best_ws = _select_best_workspace(session_cands)
        if best_ws:
            first_set = False
            for s in steps:
                ws = s["s_workspace"]
                if not ws:
                    continue
                if not first_set or (_is_partial_prefix(ws, best_ws) and not Path(ws).is_dir()):
                    s["s_workspace"] = best_ws
                    first_set = True
    return steps


def _resolve_tool_result_meta(
    res_meta: Optional[Tuple[Any, ...]],
) -> Tuple[str, int, str, Optional[str], Optional[str], Optional[float], int, int, int, bool]:
    """Unpacks result step metadata into (t_status, exit_code, err_snippet, started, completed, dur, len, lines, is_trunc, had_err)."""
    t_status, exit_code, err_snippet = "SUCCESS", 0, ""
    started_at = completed_at = tool_duration = None
    res_content_len = res_output_lines = is_trunc = 0
    had_error = False
    if res_meta is None:
        return t_status, exit_code, err_snippet, started_at, completed_at, tool_duration, res_content_len, res_output_lines, is_trunc, had_error

    (
        res_status, res_content_len, res_output_lines,
        res_started_at, res_completed_at, res_duration,
        res_exit_code, step_err_bool, step_err_800,
        res_has_exec_err, res_has_trunc_tag, res_trunc_field, res_err_preview,
    ) = res_meta
    if res_content_len > 0:
        started_at, completed_at, tool_duration = res_started_at, res_completed_at, res_duration
        if res_exit_code is not None:
            exit_code = res_exit_code
            if exit_code != 0:
                t_status, had_error, err_snippet = "FAILED", True, res_err_preview
        elif step_err_bool or res_has_exec_err or res_status == "ERROR":
            t_status, exit_code, had_error = "ERROR", -1, True
            err_snippet = step_err_800 if step_err_bool else res_err_preview
        is_trunc = 1 if (res_has_trunc_tag or res_trunc_field) else 0
    else:
        res_output_lines = 0
        if step_err_bool or res_status == "ERROR":
            t_status, exit_code, had_error = "ERROR", -1, True
            err_snippet = step_err_800 if step_err_bool else "ERROR"
    return t_status, exit_code, err_snippet, started_at, completed_at, tool_duration, res_content_len, res_output_lines, is_trunc, had_error


def extract_tool_call_from_step(
    session_id: str,
    s_idx: Any,
    tool_offset: int,
    tool_tuple: Tuple[Any, ...],
    res_by_idx: Dict[int, Tuple[Any, ...]],
    last_tool_sig: Optional[Tuple[Any, Any]],
    repeated_tool_count: int,
    classify_cmd_fn: Callable[[Optional[str]], Optional[str]],
    fail_tracker: Optional[Dict[Tuple[Any, Any], int]] = None,
) -> Tuple[Dict[str, Any], Tuple[Any, Any], int, bool, bool, str, str]:
    """Builds a tool_call row and updates loop/error tracking state."""
    t_name, target_path, cmd_line, sig_val, args_json, args_snippet = tool_tuple
    res_idx = (s_idx + 1 + tool_offset) if isinstance(s_idx, int) else None
    res_meta = res_by_idx.get(res_idx) if res_idx is not None else None
    (
        t_status, exit_code, err_snippet, started_at, completed_at,
        tool_duration, res_content_len, res_output_lines, is_trunc, had_error,
    ) = _resolve_tool_result_meta(res_meta)

    tool_sig = (t_name, sig_val)
    is_loop = 0
    if tool_sig == last_tool_sig:
        repeated_tool_count += 1
        is_loop = 1 if repeated_tool_count >= 2 else 0
    else:
        last_tool_sig, repeated_tool_count = tool_sig, 1

    if fail_tracker is not None:
        fail_res = (t_name, target_path or cmd_line or sig_val)
        if t_status != "SUCCESS":
            if len(fail_tracker) >= 64 and fail_res not in fail_tracker:
                fail_tracker.pop(next(iter(fail_tracker)))
            fail_tracker[fail_res] = fail_tracker.get(fail_res, 0) + 1
            if fail_tracker[fail_res] >= 2:
                is_loop = 1
        else:
            fail_tracker.pop(fail_res, None)

    if t_status in ("FAILED", "ERROR"):
        recent_failed, recent_name, recent_err = True, t_name, err_snippet
    else:
        recent_failed, recent_name, recent_err = False, "", ""

    row = {
        "session_id": session_id, "step_index": s_idx, "result_step_index": res_idx if res_meta is not None else None,
        "tool_name": t_name, "arguments_json": args_json, "arguments_snippet": args_snippet,
        "target_path": str(target_path) if target_path else None, "command_line": str(cmd_line) if cmd_line else None,
        "started_at": started_at, "completed_at": completed_at, "duration_seconds": tool_duration,
        "status": t_status, "exit_code": exit_code, "error_snippet": clean_error_snippet(err_snippet, max_chars=200),
        "is_loop_candidate": is_loop, "output_length_chars": res_content_len, "output_lines": res_output_lines,
        "arguments_length_chars": len(args_json), "command_category": classify_cmd_fn(cmd_line) if cmd_line else None,
        "is_truncated": is_trunc, "canonical_args_hash": compute_canonical_args_hash(args_json, args_snippet),
    }
    return row, last_tool_sig, repeated_tool_count, had_error, recent_failed, recent_name, recent_err


_AUTHORITATIVE_GEN_TOKEN_KEYS = ("total_input_tokens", "total_cache_read_tokens", "total_output_tokens", "total_thought_tokens")


def resolve_session_model_and_tokens(
    model_detected: str,
    model_slug: Optional[str],
    model_display_name: Optional[str],
    gen_meta: Dict[str, Any],
    step_in_tot: int,
    step_cache_tot: int,
    step_out_tot: int,
    step_thought_tot: int,
    step_max_ctx: int,
    step_peak_ctx: int,
    cp_peak_ctx: int,
) -> Tuple[str, Optional[str], Optional[str], int, Optional[int], Optional[int], Optional[int], Optional[int], Optional[int]]:
    """Merges step-level and sibling-DB model/token telemetry.

    When sibling gen_metadata contains authoritative token usage, gen_metadata is treated as
    the authoritative disjoint source: total_output_tokens records visible output tokens ONLY
    and is disjoint from total_thought_tokens (avoiding max()-inflation from transcript sums
    that conflate output + thinking).
    """
    model_slug = model_slug or gen_meta.get("model_slug")
    model_display_name = sanitize_model_display_name(model_display_name or gen_meta.get("model_display_name"))
    if model_detected == "Unknown":
        model_detected = model_slug or model_display_name or "Unknown"

    norm_model = normalize_model(model_detected, model_slug=model_slug, model_display_name=model_display_name)
    if not model_slug and norm_model.attribution_status == "attributed":
        if " " not in model_detected and "(" not in model_detected:
            model_slug = model_detected
        else:
            model_slug = norm_model.canonical_model
    if not model_display_name and model_detected != "Unknown" and (" " in model_detected or "(" in model_detected):
        model_display_name = sanitize_model_display_name(model_detected)

    resolved_max_ctx = step_max_ctx or gen_meta.get("max_context_tokens") or norm_model.context_window_tokens
    has_authoritative_gen = any((gen_meta.get(k) or 0) > 0 for k in _AUTHORITATIVE_GEN_TOKEN_KEYS)
    if has_authoritative_gen:
        total_in = int(gen_meta.get("total_input_tokens") or 0)
        total_cache = int(gen_meta.get("total_cache_read_tokens") or 0)
        total_out = int(gen_meta.get("total_output_tokens") or 0)
        total_thought = int(gen_meta.get("total_thought_tokens") or 0)
    else:
        total_in = step_in_tot or None
        total_cache = step_cache_tot or None
        total_out = step_out_tot or None
        total_thought = step_thought_tot or None
    effective_step_peak = (
        step_peak_ctx
        if step_peak_ctx > 0
        else (min(resolved_max_ctx, cp_peak_ctx) if resolved_max_ctx > 0 else cp_peak_ctx)
    )
    peak_ctx = max(effective_step_peak, gen_meta.get("peak_context_tokens") or 0) or None
    return (
        model_detected, model_slug, model_display_name, resolved_max_ctx,
        total_in, total_cache, total_out, total_thought, peak_ctx,
    )


def is_corrupted_parent(
    cur: sqlite3.Cursor,
    session_id: str,
    existing_parent: Optional[str],
    max_hops: int = 16,
    child_start_time: Optional[str] = None,
) -> bool:
    """Returns True if existing_parent is blank, self-referential, timestamp-inverted, or cyclic."""
    if existing_parent is None:
        return False
    curr = str(existing_parent).strip()
    if not curr or curr == session_id:
        return True
    eff_child_ts = child_start_time
    if eff_child_ts is None:
        c_row = cur.execute("SELECT start_time FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        eff_child_ts = c_row[0] if c_row else None
    seen: set[str] = set()
    for _ in range(max_hops):
        if curr == session_id:
            return True
        if curr in seen:
            return False
        seen.add(curr)  # agyis: no-mutant equivalent cycle short-circuit (returns False at max_hops anyway)
        row = cur.execute(
            "SELECT parent_conversation_id, start_time FROM sessions WHERE session_id = ?",
            (curr,),
        ).fetchone()
        if not row:
            return False
        if eff_child_ts and row[1] and is_parent_timestamp_inverted(eff_child_ts, row[1]):
            return True
        if not row[0]:
            return False
        curr = str(row[0]).strip()
        if not curr:
            return False
    return False


def resolve_incoming_parent_edge(
    cur: sqlite3.Cursor,
    session_id: str,
    raw_inc_parent: Any,
    child_start_time: Optional[str] = None,
) -> Optional[str]:
    """Validates incoming parent_conversation_id against self-ref, cycles, and inverted pointers.

    If a reverse 2-cycle collision occurs where existing parent row is strictly older than
    child_start_time, clears the inverted reverse edge on the parent so the valid edge wins.
    """
    inc_parent = str(raw_inc_parent).strip() if raw_inc_parent is not None and str(raw_inc_parent).strip() else None
    if inc_parent is None or inc_parent == session_id:
        return None
    if not is_corrupted_parent(cur, session_id, inc_parent, child_start_time=child_start_time):
        return inc_parent
    p_row = cur.execute(
        "SELECT parent_conversation_id, start_time FROM sessions WHERE session_id = ?",
        (inc_parent,),
    ).fetchone()
    if (
        p_row
        and str(p_row[0] or "").strip() == session_id
        and child_start_time
        and p_row[1]
        and is_parent_timestamp_inverted(p_row[1], child_start_time)
        and not is_parent_timestamp_inverted(child_start_time, p_row[1])
    ):
        cur.execute(
            "UPDATE sessions SET parent_conversation_id = NULL, is_subagent = 0, "
            "nesting_depth = 0, local_dirty = 1 WHERE session_id = ?",
            (inc_parent,),
        )
        return inc_parent
    return None


def _compute_richer_token_change(
    allow_overwrite: bool,
    pairs: Tuple[Tuple[Any, Any], ...],
    ex_pk: Any,
    inc_pk: Any,
) -> bool:
    for ex_v, inc_v in pairs:
        if inc_v is None:
            continue
        if allow_overwrite:
            if inc_v != ex_v:
                return True
        elif ex_v is None or inc_v > ex_v:
            return True
    return inc_pk is not None and (ex_pk is None or inc_pk > ex_pk)


def _resolve_richer_lineage_update(
    cur: sqlite3.Cursor,
    s_id: str,
    s_row: Dict[str, Any],
    ex_parent: Optional[str],
    ex_sub: Any,
    ex_depth: Any,
    eff_start: Optional[str],
) -> Tuple[Optional[str], int, int, bool]:
    raw_inc_parent = s_row.get("parent_conversation_id")
    inc_parent = resolve_incoming_parent_edge(cur, s_id, raw_inc_parent, child_start_time=eff_start)
    rejected = bool(raw_inc_parent is not None and str(raw_inc_parent).strip() and inc_parent is None)
    inc_sub = 0 if rejected else int(s_row.get("is_subagent") or 0)
    inc_depth = 0 if rejected else int(s_row.get("nesting_depth") or 0)
    locally_invalid = ex_parent is not None and str(ex_parent).strip() in ("", s_id)
    parent_corrupted = locally_invalid or is_corrupted_parent(cur, s_id, ex_parent, child_start_time=eff_start)
    can_repair = locally_invalid or (
        parent_corrupted and inc_parent is not None and not is_corrupted_parent(cur, s_id, inc_parent, child_start_time=eff_start)
    )
    if can_repair:
        next_parent, next_sub, next_depth = inc_parent, inc_sub, inc_depth
        changed = (ex_parent != next_parent) or (int(ex_sub or 0) != next_sub) or (int(ex_depth or 0) != next_depth)
        return next_parent, next_sub, next_depth, changed
    next_parent = ex_parent if ex_parent is not None else inc_parent
    next_sub = max(int(ex_sub or 0), inc_sub)
    next_depth = max(int(ex_depth or 0), inc_depth)
    changed = (ex_parent is None and inc_parent is not None) or (inc_sub > int(ex_sub or 0)) or (inc_depth > int(ex_depth or 0))
    return next_parent, next_sub, next_depth, changed


def update_richer_existing_metadata(
    cur: sqlite3.Cursor,
    conn: sqlite3.Connection,
    s_id: str,
    s_row: Dict[str, Any],
    commit: bool,
) -> None:
    """Enriches missing/superior metadata when an incoming source has lower rank than existing.

    Authoritative gen_metadata token sources (e.g. sqlite_db) may overwrite inflated
    total_output_tokens downward (since total_output_tokens is visible output ONLY, disjoint
    from total_thought_tokens), while never clobbering existing counts with None.
    """
    inc_model = s_row.get("model")
    if inc_model in (None, "", "Unknown", "Gemini 3.5/Flash/Pro (Default)"):
        inc_model = None
    cur.execute(
        "SELECT origin_machine, client_surface, model, model_slug, model_display_name, "
        "max_context_tokens, total_input_tokens, total_cache_read_tokens, "
        "total_output_tokens, total_thought_tokens, peak_context_tokens, "
        "parent_conversation_id, is_subagent, nesting_depth, workspace_path, start_time "
        "FROM sessions WHERE session_id = ?",
        (s_id,),
    )
    (
        ex_m, ex_s, ex_mod, ex_sl, ex_dn, ex_mc, ex_in, ex_ca,
        ex_ou, ex_th, ex_pk, ex_parent, ex_sub, ex_depth, ex_ws, ex_st,
    ) = cur.fetchone()
    eff_start = s_row.get("start_time") or ex_st
    next_parent, next_sub, next_depth, lineage_changed = _resolve_richer_lineage_update(
        cur, s_id, s_row, ex_parent, ex_sub, ex_depth, eff_start
    )

    ex_ws_clean = str(ex_ws or "").strip() or None
    inc_ws_clean = _normalize_workspace_path(str(s_row.get("workspace_path") or ""))
    next_ws = ex_ws_clean or inc_ws_clean or resolve_parent_workspace_path(cur, next_parent, child_id=s_id)
    allow_overwrite = (
        s_row.get("source_kind") == "sqlite_db"
        or (s_row.get("source_kind") is None and str(s_row.get("transcript_path") or "").lower().endswith(".db"))
    )
    token_pairs = (
        (ex_in, s_row.get("total_input_tokens")),
        (ex_ca, s_row.get("total_cache_read_tokens")),
        (ex_ou, s_row.get("total_output_tokens")),
        (ex_th, s_row.get("total_thought_tokens")),
    )
    meta_changed = (
        any(ex_v is None and inc_v is not None for ex_v, inc_v in (
            (ex_m, s_row.get("origin_machine")), (ex_s, s_row.get("client_surface")),
            (ex_sl, s_row.get("model_slug")), (ex_dn, s_row.get("model_display_name")),
            (ex_mc, s_row.get("max_context_tokens")), (ex_ws_clean, next_ws),
        ))
        or (ex_mod in (None, "", "Unknown", "Gemini 3.5/Flash/Pro (Default)") and inc_model is not None)
        or lineage_changed
        or _compute_richer_token_change(allow_overwrite, token_pairs, ex_pk, s_row.get("peak_context_tokens"))
    )
    ov_flag = 1 if allow_overwrite else 0
    cur.execute(
        """
        UPDATE sessions
        SET origin_machine = COALESCE(origin_machine, ?),
            client_surface = COALESCE(client_surface, ?),
            model = CASE WHEN model IS NULL OR model IN ('', 'Unknown', 'Gemini 3.5/Flash/Pro (Default)') THEN COALESCE(?, model) ELSE model END,
            model_slug = COALESCE(model_slug, ?),
            model_display_name = COALESCE(model_display_name, ?),
            max_context_tokens = COALESCE(max_context_tokens, ?),
            workspace_path = COALESCE(NULLIF(TRIM(workspace_path), ''), ?),
            parent_conversation_id = ?, is_subagent = ?, nesting_depth = ?,
            total_input_tokens = CASE WHEN ? IS NOT NULL AND (total_input_tokens IS NULL OR ? = 1 OR ? > total_input_tokens) THEN ? ELSE total_input_tokens END,
            total_cache_read_tokens = CASE WHEN ? IS NOT NULL AND (total_cache_read_tokens IS NULL OR ? = 1 OR ? > total_cache_read_tokens) THEN ? ELSE total_cache_read_tokens END,
            total_output_tokens = CASE WHEN ? IS NOT NULL AND (total_output_tokens IS NULL OR ? = 1 OR ? > total_output_tokens) THEN ? ELSE total_output_tokens END,
            total_thought_tokens = CASE WHEN ? IS NOT NULL AND (total_thought_tokens IS NULL OR ? = 1 OR ? > total_thought_tokens) THEN ? ELSE total_thought_tokens END,
            peak_context_tokens = CASE WHEN ? IS NOT NULL AND (peak_context_tokens IS NULL OR ? > peak_context_tokens) THEN ? ELSE peak_context_tokens END,
            local_dirty = COALESCE(?, local_dirty)
        WHERE session_id = ?
        """,
        (
            s_row.get("origin_machine"), s_row.get("client_surface"), inc_model,
            s_row.get("model_slug"), s_row.get("model_display_name"), s_row.get("max_context_tokens"),
            next_ws, next_parent, next_sub, next_depth,
            s_row.get("total_input_tokens"), ov_flag, s_row.get("total_input_tokens"), s_row.get("total_input_tokens"),
            s_row.get("total_cache_read_tokens"), ov_flag, s_row.get("total_cache_read_tokens"), s_row.get("total_cache_read_tokens"),
            s_row.get("total_output_tokens"), ov_flag, s_row.get("total_output_tokens"), s_row.get("total_output_tokens"),
            s_row.get("total_thought_tokens"), ov_flag, s_row.get("total_thought_tokens"), s_row.get("total_thought_tokens"),
            s_row.get("peak_context_tokens"), s_row.get("peak_context_tokens"), s_row.get("peak_context_tokens"),
            1 if meta_changed else None, s_id,
        ),
    )
    if next_ws and ex_ws_clean is None:
        propagate_workspace_to_descendants(cur, s_id, next_ws)
    if commit:
        conn.commit()


def upsert_child_rows(
    cur: sqlite3.Cursor,
    step_rows: List[Dict[str, Any]],
    tool_rows: List[Dict[str, Any]],
    interv_rows: List[Dict[str, Any]],
) -> None:
    """Normalizes and inserts child rows for steps, tool_calls, and user_interventions."""
    from harness.telemetry.schema import upsert_tool_call_rows

    norm_steps, norm_tools, norm_intervs = normalize_child_rows(step_rows, tool_rows, interv_rows)
    for r in norm_tools:
        if not r.get("canonical_args_hash"):
            r["canonical_args_hash"] = compute_canonical_args_hash(r.get("arguments_json"), r.get("arguments_snippet"))
    if norm_steps:
        step_cols = ("session_id", "step_index", "step_type", "source", "status", "created_at", "content_length", "content_snippet", "has_thinking", "thinking_length", "tool_count")
        cur.executemany(
            f"INSERT OR IGNORE INTO steps ({', '.join(step_cols)}) VALUES ({', '.join(['?'] * len(step_cols))})",
            [tuple(r.get(c) for c in step_cols) for r in norm_steps],
        )
    if norm_tools:
        upsert_tool_call_rows(cur, norm_tools)
    if norm_intervs:
        interv_cols = ("session_id", "step_index", "created_at", "prompt_text", "prompt_length", "preceding_tool_failed", "preceding_tool_name", "preceding_error_snippet", "intervention_type")
        interv_defaults = {"prompt_length": 0, "preceding_tool_failed": 0, "preceding_tool_name": "", "preceding_error_snippet": ""}
        cur.executemany(
            f"INSERT OR IGNORE INTO user_interventions ({', '.join(interv_cols)}) VALUES ({', '.join(['?'] * len(interv_cols))})",
            [tuple(r.get(c, interv_defaults.get(c)) for c in interv_cols) for r in norm_intervs],
        )
