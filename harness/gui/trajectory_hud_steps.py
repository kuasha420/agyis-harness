# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Trajectory HUD Step Enrichment, Cortex Mapping & Honest Token Breakdown Helpers.

Extracted from `harness.gui.trajectory_hud` to keep module complexity bounded.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.gui.trajectory_catalog import (
    _SYS_TAG_DEFS,
    _TC_TYPE_NEEDLES,
    _TOOL_CATEGORY_SPEC,
    estimate_tokens,
)
from harness.trajectory.health import (
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    TrajectoryMetrics,
    is_transcript_checkpoint_step,
)
from harness.trajectory.sqlite_reader import parse_step_timestamp


def _extract_cwm(step: Dict[str, Any]) -> Dict[str, Any]:
    """Returns contextWindowMetadata dict from top-level or nested step metadata."""
    meta = step.get("metadata") if isinstance(step.get("metadata"), dict) else {}
    for container in (
        step,
        step.get("chatStartMetadata"),
        meta,
        meta.get("chatStartMetadata"),
    ):
        if isinstance(container, dict) and isinstance(container.get("contextWindowMetadata"), dict):
            return container["contextWindowMetadata"]
    return {}


def _map_to_cortex_type(step: Dict[str, Any]) -> str:
    """Maps a transcript step to canonical Antigravity Cortex step types."""
    existing_type = step.get("type")
    tool_calls = step.get("tool_calls", [])
    source = str(step.get("source") or "").lower()
    role = str(step.get("role") or "").lower()
    step_case = str(step.get("case") or step.get("step", {}).get("case") or "").lower()

    if is_transcript_checkpoint_step(step):
        return "CHECKPOINT"

    if existing_type and existing_type in (
        "PLANNER_RESPONSE", "USER_INPUT", "RUN_COMMAND", "VIEW_FILE", "READ_FILE",
        "REPLACE_FILE_CONTENT", "EDIT_FILE", "WRITE_FILE", "GREP_SEARCH", "SEARCH_WEB", "FIND_FILES",
        "SEND_MESSAGE", "POST_MESSAGE", "READ_BOARD", "SWARM_WAIT", "SWARM",
        "RUN_WORKFLOW", "DEFINE_SUBAGENT", "MANAGE_SUBAGENTS", "MANAGE_TASK",
        "INVOKE_SUBAGENT", "UPDATE_FOCUS", "UPDATE_STEPS", "ENTER_PLAN_MODE", "EXIT_PLAN_MODE",
        "ASK_QUESTION", "SEARCH_MARKETPLACE", "LIST_PLUGIN_ACCOUNTS",
        "CALL_MCP_TOOL", "LIST_RESOURCES", "READ_RESOURCE",
        "MODEL_OUTPUT", "SYSTEM", "TOOL_CALL",
        "CHECKPOINT", "CODE_ACTION", "GENERIC",
    ):
        return existing_type

    for field_k, case_k, ctype in (
        ("runCommand", "runcommand", "RUN_COMMAND"),
        ("viewFile", "viewfile", "VIEW_FILE"),
        ("codeAction", "codeaction", "CODE_ACTION"),
        ("invokeSubagent", "invokesubagent", "INVOKE_SUBAGENT"),
        ("generic", "generic", "GENERIC"),
    ):
        if step.get(field_k) is not None or step_case == case_k:
            return ctype

    if source == "user" or role == "user":
        return "USER_INPUT"
    if source == "system" or role == "system":
        return "SYSTEM"

    if tool_calls:
        first_tc = str(tool_calls[0].get("name", "")).lower()
        return next((ctype for needle, ctype in _TC_TYPE_NEEDLES if needle in first_tc), "TOOL_CALL")

    if step.get("thinking"):
        return "PLANNER_RESPONSE"
    if source in ("model", "assistant") or role in ("model", "assistant"):
        return "MODEL_OUTPUT"
    return existing_type or "STEP"


def _extract_compaction_summary(step: Dict[str, Any], is_checkpoint: Optional[bool] = None) -> Optional[str]:
    """Extracts compaction summary strictly from checkpoint steps or structured summary fields."""
    cp = step.get("checkpoint")
    if isinstance(cp, dict):
        s = cp.get("sessionSummary") or cp.get("userIntent") or cp.get("summary")
        if s:
            return str(s).strip()
    elif isinstance(cp, str):
        return cp.strip()

    for key in ("sessionSummary", "userIntent"):
        if step.get(key):
            return str(step[key]).strip()

    step_obj = step.get("step")
    if isinstance(step_obj, dict) and isinstance(step_obj.get("value"), dict):
        val = step_obj["value"]
        s = val.get("sessionSummary") or val.get("userIntent") or val.get("summary")
        if s:
            return str(s).strip()

    if is_checkpoint is None:
        is_checkpoint = is_transcript_checkpoint_step(step)
    if not is_checkpoint:
        return None
    for field in ("content", "thinking"):
        val = str(step.get(field) or "")
        m = re.search(r"<(?:CONTEXT_SUMMARY|summary)>([\s\S]*?)</(?:CONTEXT_SUMMARY|summary)>", val, re.I)
        if m:
            return m.group(1).strip()
    return None


def _populate_step_content_and_summary(s: Dict[str, Any], cortex_type: str) -> None:
    """Populates fallback step content and compaction summary in place."""
    if not s.get("content"):
        sys_cand = (
            s.get("systemMessage")
            or s.get("system_message")
            or s.get("message")
            or s.get("task_details")
            or s.get("error_details")
            or s.get("render_info")
        )
        if sys_cand:
            if isinstance(sys_cand, dict):
                s["content"] = (
                    sys_cand.get("content")
                    or sys_cand.get("message")
                    or sys_cand.get("text")
                    or json.dumps(sys_cand, indent=2)
                )
            else:
                s["content"] = str(sys_cand)

    comp_summary = _extract_compaction_summary(s, is_checkpoint=(cortex_type == "CHECKPOINT"))
    if comp_summary:
        s["compaction_summary"] = comp_summary


def _unpack_tool_call(s: Dict[str, Any], meta: Dict[str, Any]) -> None:
    """Unpacks legacy/Cortex singular toolCall payload into tool_calls list."""
    raw_tc = s.get("toolCall") or meta.get("toolCall")
    if isinstance(raw_tc, dict) and not s.get("tool_calls"):
        parsed_args = raw_tc.get("args") or raw_tc.get("arguments") or {}
        if raw_tc.get("argumentsJson"):
            try:
                parsed_args = json.loads(raw_tc["argumentsJson"])
            except (json.JSONDecodeError, ValueError):
                parsed_args = {"raw": raw_tc["argumentsJson"]}
        s["tool_calls"] = [{"id": raw_tc.get("id"), "name": raw_tc.get("name"), "args": parsed_args}]


def _unpack_cortex_fields(s: Dict[str, Any], meta: Dict[str, Any]) -> None:
    """Unpacks Cortex-specific structured step fields (runCommand, viewFile, codeAction, etc.)."""
    _unpack_tool_call(s, meta)
    if isinstance(s.get("runCommand"), dict):
        rc = s["runCommand"]
        comb = rc.get("combinedOutput")
        s.update({
            "command": rc.get("commandLine"),
            "exitCode": rc.get("exitCode"),
            "output": comb.get("full") if isinstance(comb, dict) else str(comb or ""),
            "cwd": rc.get("cwd"),
        })
    if isinstance(s.get("viewFile"), dict):
        vf = s["viewFile"]
        s.update({"filePath": vf.get("absolutePathUri"), "fileContent": vf.get("content"), "endLine": vf.get("endLine")})
    if isinstance(s.get("codeAction"), dict):
        ca = s["codeAction"]
        ediff = (ca.get("actionResult") or {}).get("edit", {}).get("diff", {}).get("unifiedDiff", {})
        spec = ca.get("actionSpec") or {}
        s["diffLines"] = ediff.get("lines", []) if isinstance(ediff, dict) else []
        s["filePath"] = (
            ((spec.get("createFile") or {}).get("path") or {}).get("absoluteUri")
            or ((spec.get("editFile") or {}).get("path") or {}).get("absoluteUri")
            or ""
        )
    if isinstance(s.get("invokeSubagent"), dict):
        subs = s["invokeSubagent"].get("subagents", [])
        s["subagent"] = subs[0] if (isinstance(subs, list) and subs) else None
    if isinstance(s.get("checkpoint"), dict):
        cp = s["checkpoint"]
        s["sessionSummary"] = cp.get("sessionSummary", "")
        if cp.get("checkpointIndex") is not None:
            s["checkpoint_index"] = cp.get("checkpointIndex")
        elif cp.get("checkpoint_index") is not None:
            s["checkpoint_index"] = cp.get("checkpoint_index")
        retries = meta.get("retryInfos", [])
        usage = retries[0].get("usage", {}) if (isinstance(retries, list) and retries and isinstance(retries[0], dict)) else {}
        s["cacheReadTokens"] = int(usage.get("cacheReadTokens", 0) or 0)
        s["checkpointInputTokens"] = int(usage.get("inputTokens", 0) or 0)


def _compute_step_durations(s: Dict[str, Any], meta: Dict[str, Any]) -> None:
    """Computes thinking_duration_ms, streaming_duration_ms, and total_duration_ms in place."""
    t_ms: Optional[float] = s.get("thinking_duration_ms") or meta.get("thinking_duration_ms") or meta.get("ttft_ms")
    if t_ms is None and isinstance(s.get("thinkingDuration"), dict):
        td = s["thinkingDuration"]
        t_ms = (float(td.get("seconds") or 0) * 1000.0) + (float(td.get("nanos") or 0) / 1e6)
    c_ts = parse_step_timestamp(s.get("created_at") or s.get("createdAt") or s.get("timestamp") or meta.get("createdAt"))
    v_ts = parse_step_timestamp(s.get("viewable_at") or s.get("viewableAt") or meta.get("viewableAt"))
    st_ts = parse_step_timestamp(s.get("started_at") or s.get("startedAt") or meta.get("startedAt"))
    comp_ts = parse_step_timestamp(s.get("completed_at") or s.get("completedAt") or s.get("finishedGeneratingAt") or meta.get("completedAt"))
    if t_ms is None and c_ts is not None and v_ts is not None and v_ts >= c_ts:
        t_ms = (v_ts - c_ts) * 1000.0

    s_ms: Optional[float] = s.get("streaming_duration_ms") or meta.get("streaming_duration_ms")
    if s_ms is None and isinstance(s.get("streamingDuration"), dict):
        sd = s["streamingDuration"]
        s_ms = (float(sd.get("seconds") or 0) * 1000.0) + (float(sd.get("nanos") or 0) / 1e6)
    stream_start = v_ts if v_ts is not None else (st_ts if st_ts is not None else c_ts)
    if s_ms is None and stream_start is not None and comp_ts is not None and comp_ts >= stream_start:
        s_ms = (comp_ts - stream_start) * 1000.0

    s["thinking_duration_ms"] = int(round(float(t_ms))) if t_ms is not None else 0
    s["streaming_duration_ms"] = int(round(float(s_ms))) if s_ms is not None else 0
    s["total_duration_ms"] = s["thinking_duration_ms"] + s["streaming_duration_ms"]


def _first_present(sources: Tuple[Tuple[Dict[str, Any], Tuple[str, ...]], ...]) -> Any:
    """Returns the first non-None value from ordered (mapping, keys) pairs."""
    for mapping, keys in sources:
        for key in keys:
            val = mapping.get(key)
            if val is not None:
                return val
    return None


def _resolve_step_io_tokens(
    s: Dict[str, Any],
    meta: Dict[str, Any],
    model_usage: Dict[str, Any],
    pos: int,
    explicit_in_positions: Set[int],
) -> Tuple[int, int, int]:
    """Extracts (in_tok, out_tok, cache_tok) and records explicit input token positions."""
    raw_in = _first_present((
        (s, ("input_tokens",)),
        (model_usage, ("inputTokens", "promptTokenCount", "inputTokenCount")),
        (meta, ("input_tokens", "promptTokenCount")),
        (s, ("checkpointInputTokens",)),
    ))
    in_tok = int(raw_in or 0)
    if raw_in is not None and in_tok > 0:
        explicit_in_positions.add(pos)

    raw_out = _first_present((
        (s, ("output_tokens",)),
        (model_usage, ("outputTokens", "candidatesTokenCount", "responseOutputTokens")),
        (meta, ("toolCallOutputTokens", "output_tokens")),
    ))
    out_tok = int(raw_out or 0)

    raw_cache = _first_present((
        (s, ("cache_read_tokens", "cacheReadTokens")),
        (model_usage, ("cacheReadTokens", "cachedContentTokenCount")),
        (meta, ("cache_read_tokens", "cachedContentTokenCount")),
    ))
    cache_tok = int(raw_cache or 0)
    return in_tok, out_tok, cache_tok


def _estimate_step_token_count(
    s: Dict[str, Any],
    cortex_type: str,
    in_tok: int,
    out_tok: int,
) -> Tuple[int, int]:
    """Resolves or estimates total tokens for a step and backfills USER_INPUT in_tok."""
    explicit_tok = int(s.get("tokens") or 0)
    if explicit_tok > 0:
        return explicit_tok, in_tok
    if cortex_type in ("PLANNER_RESPONSE", "MODEL_OUTPUT"):
        step_tok = out_tok if out_tok > 0 else estimate_tokens(len(str(s.get("content") or "")) + len(str(s.get("thinking") or "")))
        return step_tok, in_tok
    if cortex_type == "USER_INPUT":
        step_tok = in_tok or out_tok or estimate_tokens(len(str(s.get("content") or "")))
        return step_tok, (in_tok or step_tok)
    if cortex_type == "CHECKPOINT":
        step_tok = out_tok or in_tok or estimate_tokens(len(str(s.get("compaction_summary") or s.get("content") or "")))
        return step_tok, in_tok

    tool_chars = sum(
        len(str(tc.get("name") or "")) + len(json.dumps(tc.get("args") or "") if tc.get("args") else "") + len(str(tc.get("output") or ""))
        for tc in s.get("tool_calls", [])
    )
    extra_chars = (
        len(str(s.get("command") or ""))
        + len(str(s.get("output") or ""))
        + len(str(s.get("fileContent") or ""))
        + len("\n".join(str(x) for x in s.get("diffLines") or []))
    )
    step_tok = out_tok or in_tok or estimate_tokens(tool_chars + extra_chars or len(str(s.get("content") or "")))
    return step_tok, in_tok


def _compute_step_tokens(
    s: Dict[str, Any],
    meta: Dict[str, Any],
    model_usage: Dict[str, Any],
    cortex_type: str,
    session_model: str,
    pos: int,
    explicit_in_positions: Set[int],
) -> int:
    """Computes response_model, input/output/cache tokens, and returns step_tok."""
    step_model = _first_present((
        (s, ("response_model", "model", "responseModel")),
        (meta, ("responseModel", "model")),
        (model_usage, ("model",)),
    ))
    if isinstance(step_model, str) and step_model.strip():
        s["response_model"] = step_model.strip()
    else:
        s["response_model"] = session_model if cortex_type in ("PLANNER_RESPONSE", "MODEL_OUTPUT") else ""

    in_tok, out_tok, cache_tok = _resolve_step_io_tokens(s, meta, model_usage, pos, explicit_in_positions)
    step_tok, in_tok = _estimate_step_token_count(s, cortex_type, in_tok, out_tok)
    s.update({"input_tokens": in_tok, "output_tokens": out_tok, "cache_read_tokens": cache_tok, "tokens": step_tok})
    return step_tok


def _enrich_and_sort_steps(
    raw_steps: List[Dict[str, Any]],
    raw_line_sizes: List[int],
    session_model: str,
) -> Tuple[List[Dict[str, Any]], Set[int]]:
    """Sorts steps chronologically by step_index, unpacks Cortex structures, and resets cumulative context per checkpoint."""
    paired = sorted(
        (
            (raw, raw_line_sizes[i] if i < len(raw_line_sizes) else 0, int(raw.get("step_index", i) if isinstance(raw.get("step_index"), (int, float)) else i), i)
            for i, raw in enumerate(raw_steps)
        ),
        key=lambda item: (item[2], item[3]),
    )

    steps: List[Dict[str, Any]] = []
    explicit_in_positions: Set[int] = set()
    cumulative_ctx = 0

    for pos, (raw, line_size, norm_step_idx, _) in enumerate(paired):
        s = dict(raw)
        s["step_index"] = raw.get("step_index", norm_step_idx)
        s["exec_index"] = s.get("exec_index", 1)
        s["inv_index"] = s.get("inv_index", 1)
        cortex_type = _map_to_cortex_type(s)
        s["type"] = cortex_type

        _populate_step_content_and_summary(s, cortex_type)
        s["size_bytes"] = line_size if line_size > 0 else len(json.dumps(s, default=str).encode("utf-8"))
        meta = s.get("metadata") if isinstance(s.get("metadata"), dict) else {}
        model_usage = meta.get("modelUsage") if isinstance(meta.get("modelUsage"), dict) else {}

        _unpack_cortex_fields(s, meta)
        _compute_step_durations(s, meta)
        step_tok = _compute_step_tokens(s, meta, model_usage, cortex_type, session_model, pos, explicit_in_positions)

        if cortex_type == "CHECKPOINT":
            cumulative_ctx = step_tok
        elif step_tok > 0:
            cumulative_ctx += step_tok

        s["cumulative_tokens"] = cumulative_ctx
        steps.append(s)

    return steps, explicit_in_positions


def _partition_checkpoints(steps: List[Dict[str, Any]], cp_indices: List[int]) -> List[Dict[str, Any]]:
    """Partitions steps into disjoint checkpoint windows delimited by compaction CHECKPOINT steps."""
    if not steps:
        return []
    if not cp_indices:
        return [{
            "checkpoint_index": 0,
            "start_index": 0,
            "end_index": len(steps) - 1,
            "step_count": len(steps),
            "has_checkpoint": False,
            "summary": "Initial Trajectory",
        }]

    checkpoints: List[Dict[str, Any]] = []
    c0 = cp_indices[0]
    if c0 > 0:
        checkpoints.append({
            "checkpoint_index": 0,
            "start_index": 0,
            "end_index": c0 - 1,
            "step_count": c0,
            "has_checkpoint": False,
            "summary": "Initial Trajectory",
        })
    for k, cur_cp in enumerate(cp_indices):
        end_idx = (cp_indices[k + 1] - 1) if k + 1 < len(cp_indices) else (len(steps) - 1)
        if end_idx >= cur_cp:
            checkpoints.append({
                "checkpoint_index": len(checkpoints),
                "start_index": cur_cp,
                "end_index": end_idx,
                "step_count": end_idx - cur_cp + 1,
                "has_checkpoint": True,
                "summary": steps[cur_cp].get("compaction_summary") or f"Checkpoint #{cur_cp}",
            })
    return checkpoints


def _collect_prompt_and_tools(raw_steps: List[Dict[str, Any]]) -> Tuple[str, List[Any], List[Any]]:
    """Collects raw system prompt, tool definitions, and prompt sections from raw steps."""
    raw_sys = ""
    raw_tools: List[Any] = []
    prompt_sections: List[Any] = []
    for raw in raw_steps:
        meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        chat_model = raw.get("chatModel") or meta.get("chatModel")
        if isinstance(chat_model, dict):
            raw_sys = raw_sys or str(chat_model.get("systemPrompt") or "")
            if not raw_tools and isinstance(chat_model.get("tools"), list):
                raw_tools = chat_model["tools"]
            if not prompt_sections and isinstance(chat_model.get("promptSections"), list):
                prompt_sections = chat_model["promptSections"]
        if not prompt_sections:
            dmc = raw.get("declarativeMixinConfig") or (meta.get("plannerConfig") or {}).get("declarativeMixinConfig") or {}
            if isinstance(dmc, dict) and isinstance(dmc.get("promptSections"), list):
                prompt_sections = dmc["promptSections"]
    return raw_sys, raw_tools, prompt_sections


def _build_sys_slices(raw_sys: str, prompt_sections: List[Any]) -> List[Dict[str, Any]]:
    """Builds measured system prompt token slices from raw system prompt or prompt sections."""
    sys_slices: List[Dict[str, Any]] = []
    if raw_sys:
        for tag, name, color in _SYS_TAG_DEFS:
            m = re.search(rf"<{tag}>([\s\S]*?)</{tag}>", raw_sys, re.I)
            if m and m.group(1):
                sys_slices.append({"name": name, "tag": tag, "tokens": max(1, estimate_tokens(len(m.group(1)))), "color": color})
        if not sys_slices:
            sys_slices.append({"name": "System Prompt", "tokens": max(1, estimate_tokens(len(raw_sys))), "color": "#5C8AFF"})
    elif prompt_sections:
        palette = [c for _, _, c in _SYS_TAG_DEFS]
        for idx, sec in enumerate(prompt_sections):
            if isinstance(sec, dict) and (sec.get("content") or sec.get("text")):
                content_s = str(sec.get("content") or sec.get("text") or "")
                sys_slices.append({
                    "name": str(sec.get("name") or sec.get("title") or f"Section #{idx + 1}"),
                    "tokens": max(1, estimate_tokens(len(content_s))),
                    "color": palette[idx % len(palette)],
                })
    return sys_slices


def _build_tool_slices(raw_tools: List[Any]) -> List[Dict[str, Any]]:
    """Builds categorized tool schema token slices from measured tool definitions."""
    if not raw_tools:
        return []
    buckets: Dict[str, int] = {name: 0 for name, _, _ in _TOOL_CATEGORY_SPEC} | {"Automation & Tasks": 0}
    colors = {name: col for name, col, _ in _TOOL_CATEGORY_SPEC} | {"Automation & Tasks": "#2AD089"}
    for tool in raw_tools:
        tname = str((tool.get("name") if isinstance(tool, dict) else "") or "").lower()
        matched = next((cname for cname, _, kws in _TOOL_CATEGORY_SPEC if any(k in tname for k in kws)), "Automation & Tasks")
        buckets[matched] += max(15, estimate_tokens(len(json.dumps(tool))))
    return [{"name": cname, "tokens": tok, "color": colors[cname]} for cname, tok in buckets.items() if tok > 0]


def _extract_measured_slices(raw_steps: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extracts ONLY genuine measured systemPrompt and tool schema slices when explicitly present."""
    raw_sys, raw_tools, prompt_sections = _collect_prompt_and_tools(raw_steps)
    return _build_sys_slices(raw_sys, prompt_sections), _build_tool_slices(raw_tools)


def _extract_slice_usage_bounds(
    win_steps: List[Dict[str, Any]],
    win_start: int,
    explicit_in_positions: Set[int],
    is_last: bool,
    db_metrics: TrajectoryMetrics,
) -> Tuple[int, int, int]:
    """Extracts cache_tokens, explicit_usage, and explicit_est from a checkpoint window."""
    cache_tokens = explicit_usage = explicit_est = 0
    for rev_pos in range(len(win_steps) - 1, -1, -1):
        s = win_steps[rev_pos]
        if s.get("type") == "CHECKPOINT":
            continue
        if cache_tokens == 0 and s.get("cache_read_tokens"):
            cache_tokens = int(s["cache_read_tokens"] or 0)
        in_val, ca_val = int(s.get("input_tokens") or 0), int(s.get("cache_read_tokens") or 0)
        is_exp = (win_start + rev_pos) in explicit_in_positions
        if explicit_usage == 0 and (s.get("type") != "USER_INPUT" or is_exp or ca_val > 0) and (in_val + ca_val > 0):
            explicit_usage = in_val + ca_val
        meta = s.get("metadata") if isinstance(s.get("metadata"), dict) else {}
        model_usage = meta.get("modelUsage") if isinstance(meta.get("modelUsage"), dict) else {}
        cwm = _extract_cwm(s)
        if cwm:
            etu = cwm.get("estimatedTokensUsed") or cwm.get("estimated_tokens_used")
            if isinstance(etu, (int, float)) and int(etu) > explicit_est:
                explicit_est = int(etu)
        cum = meta.get("cumulative_context_tokens") or meta.get("cumulative_tokens") or meta.get("contextTokens") or model_usage.get("totalTokens")
        if isinstance(cum, (int, float)) and int(cum) > explicit_est:
            explicit_est = int(cum)
    if is_last:
        if cache_tokens == 0 and db_metrics.cache_read_tokens > 0:
            cache_tokens = int(db_metrics.cache_read_tokens)
        if explicit_usage == 0 and db_metrics.tokens > 0 and not db_metrics.is_provisional:
            explicit_usage = int(db_metrics.tokens)
        if explicit_est == 0 and db_metrics.tokens > 0:
            explicit_est = int(db_metrics.tokens)
    return cache_tokens, explicit_usage, explicit_est


def _accumulate_slice_categories(win_steps: List[Dict[str, Any]]) -> Tuple[int, int, int, int, int, int]:
    """Accumulates per-category token counts across a window's steps."""
    user_t = model_t = thought_t = tool_t = cp_t = sys_t = 0
    for s in win_steps:
        stype, tok = s.get("type", ""), int(s.get("tokens") or 0)
        if stype == "USER_INPUT":
            user_t += tok
        elif stype == "CHECKPOINT":
            cp_t += tok
        elif stype == "SYSTEM":
            sys_t += tok
        elif stype in ("PLANNER_RESPONSE", "MODEL_OUTPUT"):
            raw_think = estimate_tokens(len(str(s.get("thinking") or ""))) if s.get("thinking") else 0
            raw_content = estimate_tokens(len(str(s.get("content") or "")))
            t_part = min(tok, round(tok * raw_think / (raw_think + raw_content))) if (raw_think > 0 and raw_content > 0 and tok > 0) else min(tok, raw_think)
            thought_t += t_part
            model_t += max(0, tok - t_part)
        else:
            tool_t += tok
    return cp_t, user_t, model_t, thought_t, tool_t, sys_t


def _score_slice(
    steps: List[Dict[str, Any]],
    win_start: int,
    win_end: int,
    is_last: bool,
    explicit_in_positions: Set[int],
    db_metrics: TrajectoryMetrics,
    sys_prompt_tok: int,
    tool_defs_tok: int,
) -> Tuple[int, int, bool, Dict[str, int]]:
    """Scores a single checkpoint window into total, cache, provisional flag, and breakdown."""
    win_steps = steps[win_start:win_end + 1] if win_end >= win_start else []
    cache_tokens, explicit_usage, explicit_est = _extract_slice_usage_bounds(
        win_steps, win_start, explicit_in_positions, is_last, db_metrics
    )
    cp_t, user_t, model_t, thought_t, tool_t, sys_t = _accumulate_slice_categories(win_steps)
    measured = sys_prompt_tok + tool_defs_tok + cp_t + user_t + model_t + thought_t + tool_t + sys_t
    total_tokens = explicit_usage if explicit_usage > 0 else (max(explicit_est, measured) if explicit_est > 0 else measured)
    is_provisional = (explicit_usage == 0) and (total_tokens > 0)
    unattributed = max(0, total_tokens - measured)
    bd = {
        "system_prompt": sys_prompt_tok,
        "tool_defs": tool_defs_tok,
        "checkpoint": cp_t,
        "user": user_t,
        "model": model_t,
        "thought": thought_t,
        "tool": tool_t,
        "system": sys_t,
        "unattributed": unattributed,
    }
    return total_tokens, cache_tokens, is_provisional, bd


def _compute_honest_breakdown(
    steps: List[Dict[str, Any]],
    cp_indices: List[int],
    explicit_in_positions: Set[int],
    raw_steps: List[Dict[str, Any]],
    db_metrics: TrajectoryMetrics,
    checkpoints: Optional[List[Dict[str, Any]]] = None,
    max_context_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS,
) -> Tuple[int, int, bool, Dict[str, int], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Computes per-checkpoint honest breakdowns (`unattributed` gap, zero synthetic 40/60 or `model += diff`)."""
    sys_slices, tool_slices = _extract_measured_slices(raw_steps)
    sys_prompt_tok = sum(sl["tokens"] for sl in sys_slices)
    tool_defs_tok = sum(sl["tokens"] for sl in tool_slices)

    target_windows = checkpoints if checkpoints else [{"start_index": cp_indices[-1] if cp_indices else 0, "end_index": len(steps) - 1}]
    last_res: Tuple[int, int, bool, Dict[str, int]] = (
        0,
        0,
        False,
        {"system_prompt": sys_prompt_tok, "tool_defs": tool_defs_tok, "checkpoint": 0, "user": 0, "model": 0, "thought": 0, "tool": 0, "system": 0, "unattributed": 0},
    )
    for idx, win in enumerate(target_windows):
        win_res = _score_slice(
            steps,
            int(win.get("start_index", 0)),
            int(win.get("end_index", -1)),
            idx == len(target_windows) - 1,
            explicit_in_positions,
            db_metrics,
            sys_prompt_tok,
            tool_defs_tok,
        )
        if checkpoints is not None:
            win["total_tokens"], win["cache_tokens"], win["is_provisional"], win["token_breakdown"] = win_res
            win["unattributed"] = win_res[3]["unattributed"]
            win["utilization_pct"] = round(min(100.0, (win["total_tokens"] / max_context_tokens) * 100.0), 1) if max_context_tokens > 0 else 0.0
        last_res = win_res
    return last_res[0], last_res[1], last_res[2], last_res[3], sys_slices, tool_slices
