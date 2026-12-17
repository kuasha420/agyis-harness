# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Streaming SQLite & JSONL transcript ingestion, selective hydration, redaction,
and segment accumulation helpers for `checkpoint_summarizer` (ADR-035 / WS1).
"""

from __future__ import annotations

from collections import Counter, deque
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.trajectory.health import is_transcript_checkpoint_step
from harness.trajectory.protobuf import extract_compaction_summary_from_protobuf
from harness.trajectory.sqlite_step_parser import (
    extract_prompt_from_step,
    extract_step_fields,
    extract_tool_from_step,
    is_sdk_injection_text,
    parse_step_timestamp,
    read_gen_metadata,
    strip_compaction_summary_text,
)
from harness.utils.sqlite import open_readonly_sqlite

_MAX_EVENTS_PER_SEG: int = 32
_MAX_PROMPTS_PER_SEG: int = 12
_MAX_ERRORS_PER_SEG: int = 10
_MAX_TIMELINE_ITEMS: int = 160
_SQLITE_BATCH_SIZE: int = 200

try:
    from harness.telemetry.redaction import sanitize_crosstalk_payload as _sanitize_payload
except ImportError:  # pragma: no cover - standalone fallback
    _sanitize_payload = None

_FALLBACK_SECRET_RES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9_ -]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9_ -]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9_\-.=~+/]+", re.IGNORECASE), "Bearer [REDACTED_SECRET]"),
    (re.compile(r"(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{16,}"), "[REDACTED_SECRET]"),
    (re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}"), "[REDACTED_SECRET]"),
    (re.compile(r"sk-(?:proj-|admin-)?[A-Za-z0-9_\-]{20,}"), "[REDACTED_SECRET]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "[REDACTED_SECRET]"),
    (re.compile(r"\b((?:api[_-]?key|password|passwd|token|csrf[_-]?token|secret[_-]?key)\s*[:=]\s*)([^\s\"']+)"), r"\1[REDACTED_SECRET]"),
)
_FALLBACK_HOME_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9_.\-]+")


def _redact_text(text: str, *, redact: bool, strict: bool, workspace_root: Optional[Union[str, Path]], totals: Dict[str, int]) -> str:
    """Applies secret and workspace/home path redaction using `harness.telemetry.redaction` with fallback."""
    if not redact or not text:
        return text
    if _sanitize_payload is not None:
        cleaned, report = _sanitize_payload(text, source_ws=workspace_root, strict=strict)
        totals["secrets_redacted"] += int(report.get("secrets_redacted", 0))
        totals["paths_anonymized"] += int(report.get("paths_anonymized", 0))
        totals["blocked_refs"] += int(report.get("blocked_refs", 0))
        return cleaned
    cleaned = text
    for pat, repl in _FALLBACK_SECRET_RES:
        cleaned, n = pat.subn(repl, cleaned)
        totals["secrets_redacted"] += n
    if workspace_root:
        ws_str = str(Path(workspace_root).expanduser().resolve()).rstrip("/")
        if ws_str and ws_str != "/" and ws_str in cleaned:
            totals["paths_anonymized"] += cleaned.count(ws_str)
            cleaned = cleaned.replace(ws_str, "[WORKSPACE_ROOT]")
    cleaned, n_home = _FALLBACK_HOME_RE.subn("[USER_HOME]", cleaned)
    totals["paths_anonymized"] += n_home
    return cleaned


def _new_segment(ckpt_idx: int) -> Dict[str, Any]:
    """Creates a bounded checkpoint segment accumulator."""
    return {
        "checkpoint_index": ckpt_idx, "start_step": None, "end_step": None, "step_count": 0, "matched_step_count": 0,
        "is_closed": False, "compaction_summary": "", "prompts": [], "tools": Counter(), "errors": [], "events": [],
        "peak_tokens": 0, "model": "", "start_ts": None, "end_ts": None,
    }


def _ingest_normalized_step(
    seg: Dict[str, Any], *, step_idx: int, step_type: str, prompt_text: str, response_text: str,
    tool_pair: Optional[Tuple[str, str]], error_text: str, tokens: int, model: str,
    ts: Optional[float], timeline: List[Dict[str, Any]], in_range: bool,
    update_totals: bool = True, record_events: bool = True,
) -> None:
    """Updates bounded segment statistics and optional timeline records for a single step."""
    if update_totals:
        seg["step_count"] += 1
        seg["start_step"] = step_idx if seg["start_step"] is None or step_idx < seg["start_step"] else seg["start_step"]
        seg["end_step"] = step_idx if seg["end_step"] is None or step_idx > seg["end_step"] else seg["end_step"]
        if ts is not None:
            seg["start_ts"] = ts if seg["start_ts"] is None or ts < seg["start_ts"] else seg["start_ts"]
            seg["end_ts"] = ts if seg["end_ts"] is None or ts > seg["end_ts"] else seg["end_ts"]
        seg["peak_tokens"] = max(seg["peak_tokens"], tokens)
        seg["model"] = seg["model"] or model
    if not in_range:
        return
    if update_totals:
        seg["matched_step_count"] += 1
        if tool_pair and tool_pair[0]:
            seg["tools"][tool_pair[0]] += 1

    clean_prompt = strip_compaction_summary_text(prompt_text) if prompt_text else ""
    if clean_prompt and not is_sdk_injection_text(clean_prompt):
        one_line = " ".join(clean_prompt.split())[:220]
        if one_line and len(seg["prompts"]) < _MAX_PROMPTS_PER_SEG and one_line not in seg["prompts"]:
            seg["prompts"].append(one_line)
    if error_text and len(seg["errors"]) < _MAX_ERRORS_PER_SEG:
        err_line = " ".join(error_text.split())[:200]
        if err_line not in seg["errors"]:
            seg["errors"].append(err_line)

    if not record_events:
        return

    detail = ""
    if tool_pair and tool_pair[0]:
        args_short = " ".join(str(tool_pair[1] or "").split())[:100]
        detail = f"{tool_pair[0]}({args_short})" if args_short else tool_pair[0]
    elif error_text:
        detail = f"ERROR: {' '.join(error_text.split())[:140]}"
    elif clean_prompt and not is_sdk_injection_text(clean_prompt):
        detail = " ".join(clean_prompt.split())[:160]
    elif response_text:
        detail = " ".join(response_text.split())[:160]

    if detail:
        if len(seg["events"]) < _MAX_EVENTS_PER_SEG:
            seg["events"].append({"step": step_idx, "type": step_type, "detail": detail})
        if len(timeline) < _MAX_TIMELINE_ITEMS:
            timeline.append({"checkpoint": seg["checkpoint_index"], "step": step_idx, "type": step_type, "detail": detail, "ts": ts})


def _handle_sqlite_checkpoint(
    cur_seg: Dict[str, Any], parsed: Dict[str, Any], *, s_idx: int, ckpt_idx: int,
    in_range: bool, timeline: List[Dict[str, Any]],
) -> None:
    """Closes the current SQLite segment on a checkpoint row and appends a timeline marker."""
    cp_raw = parsed.get("payload_raw")
    if isinstance(cp_raw, (bytes, bytearray)):
        comp = extract_compaction_summary_from_protobuf(bytes(cp_raw))
    elif isinstance(cp_raw, str):
        comp = cp_raw.strip()
    else:
        comp = ""
    if not comp and isinstance(parsed.get("data"), dict):
        comp = str(parsed["data"].get("summary") or parsed["data"].get("content") or "").strip()
    cur_seg["is_closed"] = True
    cur_seg["compaction_summary"] = comp
    if cur_seg["end_step"] is None or s_idx > cur_seg["end_step"]:
        cur_seg["end_step"] = s_idx
    if parsed.get("ts") is not None:
        cur_seg["end_ts"] = parsed["ts"]
    if in_range and len(timeline) < _MAX_TIMELINE_ITEMS:
        detail = " ".join(comp.split())[:160] if comp else f"Compaction checkpoint #{ckpt_idx}"
        timeline.append({"checkpoint": ckpt_idx, "step": s_idx, "type": "CHECKPOINT", "detail": detail, "ts": parsed.get("ts")})


def _stream_sqlite_steps(db_path: Path, *, start_step: Optional[int], end_step: Optional[int], ckpt_sel: Union[str, int]) -> Dict[str, Any]:
    """Streams SQLite `steps` read-only using `sqlite_step_parser` helpers."""
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=0.5)
        cursor = conn.cursor()
        tables = {r[0] for r in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        gen_est, gen_mct, gen_usage, _, gen_model, _ = read_gen_metadata(cursor, tables)
        if "steps" not in tables:
            return {"success": False, "error": f"SQLite DB has no 'steps' table: {db_path}"}

        step_cols = {r[1] for r in cursor.execute("PRAGMA table_info(steps)").fetchall()}
        order_col = next((c for c in ("idx", "step_index", "id") if c in step_cols), "rowid")
        extra_cols = [c for c in ("step_type", "created_at", "timestamp", "time", "ts", "token_count", "tokens", "num_tokens", "numTokens", "step_data", "step_payload", "metadata") if c in step_cols and c != order_col]
        select_cols = [order_col] + extra_cols
        col_map = {c: i for i, c in enumerate(select_cols)}
        cursor.execute(f"SELECT {', '.join(select_cols)} FROM steps ORDER BY {order_col} ASC")

        segments: List[Dict[str, Any]] = [_new_segment(0)]
        timeline: List[Dict[str, Any]] = []
        total_steps = ckpt_idx = 0
        max_ctx, model_name = gen_mct, gen_model

        while True:
            batch = cursor.fetchmany(_SQLITE_BATCH_SIZE)
            if not batch:
                break
            for row in batch:
                parsed = extract_step_fields(row, col_map)
                total_steps += 1
                s_idx = int(parsed["idx"])
                max_ctx = max_ctx or int(parsed.get("max_ctx") or 0)
                model_name = model_name or str(parsed.get("model") or "")
                in_range = (start_step is None or s_idx >= start_step) and (end_step is None or s_idx <= end_step)
                cur_seg = segments[-1]

                if parsed.get("is_checkpoint"):
                    _handle_sqlite_checkpoint(cur_seg, parsed, s_idx=s_idx, ckpt_idx=ckpt_idx, in_range=in_range, timeline=timeline)
                    if isinstance(ckpt_sel, int) and ckpt_idx == ckpt_sel:
                        return {"success": True, "source_kind": "sqlite", "segments": segments, "timeline": timeline, "total_steps": total_steps, "checkpoint_count": ckpt_idx + 1, "model": model_name, "max_context_tokens": max_ctx, "gen_tokens": max(gen_usage, gen_est), "hydrated_step_indices": [], "used_full_fallback": False}
                    ckpt_idx += 1
                    segments.append(_new_segment(ckpt_idx))
                    continue

                data_d = parsed.get("data") if isinstance(parsed.get("data"), dict) else {}
                _ingest_normalized_step(
                    cur_seg, step_idx=s_idx, step_type=str(parsed.get("step_type") or "STEP"),
                    prompt_text=extract_prompt_from_step(parsed), response_text=str(data_d.get("response") or data_d.get("content") or ""),
                    tool_pair=extract_tool_from_step(parsed), error_text=str(data_d.get("error") or ""),
                    tokens=int(parsed.get("auth_tokens") or 0), model=str(parsed.get("model") or ""), ts=parsed.get("ts"), timeline=timeline, in_range=in_range,
                )

        return {"success": True, "source_kind": "sqlite", "segments": segments, "timeline": timeline, "total_steps": total_steps, "checkpoint_count": ckpt_idx, "model": model_name, "max_context_tokens": max_ctx, "gen_tokens": max(gen_usage, gen_est), "hydrated_step_indices": [], "used_full_fallback": False}
    except (sqlite3.Error, OSError, ValueError) as exc:
        return {"success": False, "error": f"Failed reading SQLite DB '{db_path}': {exc}"}
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _hydrate_selected_transcript_steps(
    selected_steps: List[Tuple[int, Dict[str, Any]]],
    full_path: Path,
) -> List[int]:
    """Hydrates ONLY selected transcript rows carrying non-empty `truncated_fields` from `transcript_full.jsonl`."""
    need_by_idx: Dict[int, List[Dict[str, Any]]] = {}
    for _, step in selected_steps:
        trunc = step.get("truncated_fields")
        s_idx = step.get("step_index")
        if isinstance(trunc, list) and trunc and isinstance(s_idx, int):
            need_by_idx.setdefault(s_idx, []).append(step)

    if not need_by_idx or not full_path.is_file():
        return []

    hydrated: List[int] = []
    remaining = set(need_by_idx.keys())
    try:
        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    full_obj = json.loads(stripped)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(full_obj, dict):
                    continue
                s_idx = full_obj.get("step_index")
                if not isinstance(s_idx, int) or s_idx not in remaining:
                    continue
                for target in need_by_idx[s_idx]:
                    for field_name in target.get("truncated_fields") or []:
                        if field_name in full_obj:
                            target[field_name] = full_obj[field_name]
                    if "content" in full_obj and not target.get("content"):
                        target["content"] = full_obj["content"]
                    target["hydrated_from_full"] = True
                hydrated.append(s_idx)
                remaining.discard(s_idx)
                if not remaining:
                    break
    except OSError:
        return sorted(hydrated)
    return sorted(hydrated)


def _handle_transcript_checkpoint(
    cur_seg: Dict[str, Any], obj: Dict[str, Any], *, s_idx: int, ts_val: Optional[float],
    ckpt_idx: int, in_range: bool, ckpt_sel: Union[str, int],
    selected_steps: deque[Tuple[int, Dict[str, Any]]],
) -> bool:
    """Closes a transcript segment on a checkpoint row; returns True if scan should stop early."""
    comp = str(obj.get("summary") or obj.get("content") or obj.get("sessionSummary") or "").strip()
    cur_seg["is_closed"] = True
    cur_seg["compaction_summary"] = comp
    if cur_seg["end_step"] is None or s_idx > cur_seg["end_step"]:
        cur_seg["end_step"] = s_idx
    if ts_val is not None:
        cur_seg["end_ts"] = ts_val
    if in_range:
        selected_steps.append((ckpt_idx, obj))
    return isinstance(ckpt_sel, int) and ckpt_idx == ckpt_sel


def _scan_compact_transcript(
    compact_path: Path, *, start_step: Optional[int], end_step: Optional[int], ckpt_sel: Union[str, int],
) -> Tuple[List[Dict[str, Any]], List[Tuple[int, Dict[str, Any]]], int, int]:
    """Scans `transcript.jsonl` to build checkpoint segments and select bounded in-range rows."""
    segments: List[Dict[str, Any]] = [_new_segment(0)]
    selected_steps: deque[Tuple[int, Dict[str, Any]]] = deque(maxlen=400)
    total_steps = ckpt_idx = 0

    with open(compact_path, "r", encoding="utf-8", errors="replace") as f:
        for line_idx, raw_line in enumerate(f):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(obj, dict):
                continue
            total_steps += 1
            s_idx = obj.get("step_index") if isinstance(obj.get("step_index"), int) else line_idx
            obj["step_index"] = s_idx
            in_range = (start_step is None or s_idx >= start_step) and (end_step is None or s_idx <= end_step)
            ts_val = parse_step_timestamp(obj.get("created_at") or obj.get("timestamp"))

            if is_transcript_checkpoint_step(obj):
                if _handle_transcript_checkpoint(
                    segments[-1], obj, s_idx=s_idx, ts_val=ts_val, ckpt_idx=ckpt_idx,
                    in_range=in_range, ckpt_sel=ckpt_sel, selected_steps=selected_steps,
                ):
                    break
                ckpt_idx += 1
                segments.append(_new_segment(ckpt_idx))
                if ckpt_sel == "latest":
                    selected_steps = deque(((c, st) for c, st in selected_steps if c >= ckpt_idx - 1), maxlen=400)
                continue

            stype = str(obj.get("type") or "STEP")
            has_trunc = bool(obj.get("truncated_fields"))
            prompt_txt = "" if has_trunc else str(obj.get("prompt") or obj.get("user_input") or (obj.get("content") if stype.upper() in ("USER_INPUT", "USER") else "") or "")
            _ingest_normalized_step(
                segments[-1], step_idx=s_idx, step_type=stype, prompt_text=prompt_txt, response_text="",
                tool_pair=None, error_text=("" if has_trunc else str(obj.get("error") or "")),
                tokens=int(obj.get("token_count") or obj.get("tokens") or 0), model=str(obj.get("model") or ""),
                ts=ts_val, timeline=[], in_range=in_range, update_totals=True, record_events=False,
            )
            if in_range:
                for tc in (obj.get("tool_calls") or obj.get("toolCalls") or []):
                    if isinstance(tc, dict) and tc.get("name"):
                        segments[-1]["tools"][str(tc["name"])] += 1
            if in_range and (ckpt_sel in ("all", "latest") or (isinstance(ckpt_sel, int) and ckpt_idx == ckpt_sel)):
                if ckpt_sel == "latest":
                    selected_steps = deque(((c, st) for c, st in selected_steps if c == ckpt_idx), maxlen=400)
                selected_steps.append((ckpt_idx, obj))

    return segments, list(selected_steps), total_steps, ckpt_idx


def _extract_first_tool_call(obj: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """Extracts the first `(tool_name, args_str)` pair from a transcript row."""
    tcs = obj.get("tool_calls") or obj.get("toolCalls") or []
    if not isinstance(tcs, list):
        return None
    for tc in tcs:
        if isinstance(tc, dict) and tc.get("name"):
            args_val = tc.get("args") if tc.get("args") is not None else tc.get("arguments")
            args_s = json.dumps(args_val) if isinstance(args_val, (dict, list)) else str(args_val or "")
            return str(tc["name"]), args_s
    return None


def _build_transcript_timeline(segments: List[Dict[str, Any]], selected_list: List[Tuple[int, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Builds timeline events and populates hydrated prompt/error/event details on selected segments."""
    timeline: List[Dict[str, Any]] = []
    seg_by_idx = {s["checkpoint_index"]: s for s in segments}
    for c_idx, obj in selected_list:
        seg = seg_by_idx.get(c_idx)
        if seg is None:
            continue
        s_idx = int(obj["step_index"])
        ts_val = parse_step_timestamp(obj.get("created_at") or obj.get("timestamp"))
        if is_transcript_checkpoint_step(obj):
            comp = str(obj.get("summary") or obj.get("content") or obj.get("sessionSummary") or "").strip()
            seg["compaction_summary"] = seg["compaction_summary"] or comp
            if len(timeline) < _MAX_TIMELINE_ITEMS:
                detail = " ".join(comp.split())[:160] if comp else f"Compaction checkpoint #{c_idx}"
                timeline.append({"checkpoint": c_idx, "step": s_idx, "type": "CHECKPOINT", "detail": detail, "ts": ts_val})
            continue
        stype = str(obj.get("type") or "STEP")
        is_user = stype.upper() in ("USER_INPUT", "USER")
        prompt_txt = str(obj.get("prompt") or obj.get("user_input") or (obj.get("content") if is_user else "") or "")
        resp_txt = str(obj.get("content") or "") if not is_user else ""
        _ingest_normalized_step(
            seg, step_idx=s_idx, step_type=stype, prompt_text=prompt_txt, response_text=resp_txt,
            tool_pair=_extract_first_tool_call(obj), error_text=str(obj.get("error") or ""),
            tokens=int(obj.get("token_count") or obj.get("tokens") or 0), model=str(obj.get("model") or ""),
            ts=ts_val, timeline=timeline, in_range=True, update_totals=False, record_events=True,
        )
    return timeline


def _stream_transcript_steps(compact_path: Path, full_path: Optional[Path], *, start_step: Optional[int], end_step: Optional[int], ckpt_sel: Union[str, int]) -> Dict[str, Any]:
    """Streams `transcript.jsonl` and selectively hydrates ONLY `truncated_fields` rows in range."""
    try:
        segments, selected_list, total_steps, ckpt_idx = _scan_compact_transcript(
            compact_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel,
        )
    except OSError as exc:
        return {"success": False, "error": f"Failed reading transcript '{compact_path}': {exc}"}

    truncated_needed = any(bool(st.get("truncated_fields")) for _, st in selected_list)
    can_hydrate = truncated_needed and full_path is not None and full_path != compact_path and full_path.is_file()
    hydrated_indices = _hydrate_selected_transcript_steps(selected_list, full_path) if can_hydrate else []
    timeline = _build_transcript_timeline(segments, selected_list)

    return {
        "success": True, "source_kind": "transcript", "segments": segments, "timeline": timeline,
        "total_steps": total_steps, "checkpoint_count": ckpt_idx, "model": "", "max_context_tokens": 0,
        "gen_tokens": 0, "hydrated_step_indices": hydrated_indices,
        "used_full_fallback": bool(hydrated_indices) or (full_path is not None and compact_path == full_path),
    }
