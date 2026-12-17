# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Read-Only Crosstalk Conversation Discovery & Selective Transcript Reader.

Queries Desktop (`antigravity`) and CLI (`antigravity-cli`) `conversation_summaries.db`
read-only (`?mode=ro` + `PRAGMA query_only = ON`), supports `conversations_fts` FTS5
and `conversation_parents`, and inspects `<appDataDir>/brain/<cid>/.system_generated/logs/transcript.jsonl`
with selective `transcript_full.jsonl` hydration ONLY for `truncated_fields` rows.
"""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from harness.crosstalk.crosstalk_summaries import (
    build_summaries_where as _build_summaries_where,
    query_single_summaries_db_impl,
)
from harness.delivery.projects import normalize_folder_uri, resolve_projects_config_dir
from harness.telemetry.redaction import sanitize_crosstalk_payload
from harness.utils.conversation_api import (
    _call_connect_rpc,
    call_conversation_service,
    call_ls_service,
    get_live_conversation_metadata,
    is_sandbox_refusal,
    resolve_ls_credentials,
)

_SURFACE_DIR_NAMES: tuple[str, ...] = (
    "antigravity",
    "antigravity-cli",
    "antigravity-ide",
)
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_.\-]+")


def infer_surface_name(app_dir: Path) -> str:
    """Infers Antigravity surface label ('desktop', 'cli', 'ide') from an appDataDir path."""
    name = app_dir.name.lower()
    if name.endswith("-cli"):
        return "cli"
    if name.endswith("-ide"):
        return "ide"
    return "desktop"


def resolve_app_data_roots(
    app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None,
) -> List[Path]:
    """
    Resolves ordered Antigravity appDataDir candidates without touching live host
    directories when explicit roots or test `config_dir` / `AGYIS_CONFIG_DIR` are supplied.
    """
    candidates: List[Path] = []
    if app_data_roots is not None:
        candidates = [Path(p).expanduser() for p in app_data_roots if str(p).strip()]
    elif config_dir is not None and str(config_dir).strip():
        base = resolve_projects_config_dir(config_dir).parent
        candidates = [base / name for name in _SURFACE_DIR_NAMES]
    elif os.environ.get("AGYIS_CONFIG_DIR"):
        base = resolve_projects_config_dir(None).parent
        candidates = [base / name for name in _SURFACE_DIR_NAMES]
    elif os.environ.get("ANTIGRAVITY_APP_DATA_DIR"):
        primary = Path(os.environ["ANTIGRAVITY_APP_DATA_DIR"].strip()).expanduser()
        candidates.append(primary)
        parent = primary.parent
        for name in _SURFACE_DIR_NAMES:
            sib = parent / name
            if sib.exists():
                candidates.append(sib)
    else:
        gemini_root = Path.home() / ".gemini"
        candidates = [gemini_root / name for name in _SURFACE_DIR_NAMES]

    deduped: List[Path] = []
    seen: Set[str] = set()
    for cand in candidates:
        try:
            key = str(cand.resolve())
        except OSError:
            key = str(cand)
        if key not in seen:
            seen.add(key)
            deduped.append(cand)
    return deduped


def _parse_workspace_uris(raw_val: Any) -> List[str]:
    """Parses `workspace_uris` column values (JSON array, CSV, or raw string) into normalized URIs."""
    if raw_val is None:
        return []
    raw_items: List[str] = []
    if isinstance(raw_val, list):
        raw_items = [str(x).strip() for x in raw_val if str(x).strip()]
    elif isinstance(raw_val, str):
        text = raw_val.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    raw_items = [str(x).strip() for x in parsed if str(x).strip()]
            except (json.JSONDecodeError, ValueError):
                raw_items = [text]
        elif "," in text:
            raw_items = [part.strip() for part in text.split(",") if part.strip()]
        else:
            raw_items = [text]

    normalized: List[str] = []
    seen: Set[str] = set()
    for item in raw_items:
        try:
            norm = normalize_folder_uri(item)
        except ValueError:
            norm = item
        if norm not in seen:
            seen.add(norm)
            normalized.append(norm)
    return normalized


def _build_fts5_query(raw_query: str) -> Optional[str]:
    """Builds a safe FTS5 prefix-token MATCH query string from user search terms."""
    tokens = _FTS_TOKEN_RE.findall(raw_query or "")
    if not tokens:
        return None
    escaped = [f'"{tok.replace(chr(34), chr(34) * 2)}"*' for tok in tokens[:12]]
    return " ".join(escaped)


def _query_single_summaries_db(
    db_path: Path,
    app_root: Path,
    surface_label: str,
    *,
    query: Optional[str],
    project_id: Optional[str],
    norm_ws_uri: Optional[str],
    parent_conversation_id: Optional[str],
    include_children: bool,
    limit: int,
    timeout: float,
) -> List[Dict[str, Any]]:
    """Queries a single conversation_summaries.db read-only and returns normalized records."""
    return query_single_summaries_db_impl(
        db_path, app_root, surface_label,
        query=query, project_id=project_id, norm_ws_uri=norm_ws_uri,
        parent_conversation_id=parent_conversation_id, include_children=include_children,
        limit=limit, timeout=timeout,
        parse_uris_fn=_parse_workspace_uris, build_fts5_fn=_build_fts5_query,
    )


def query_conversation_summaries(
    *,
    query: Optional[str] = None,
    project_id: Optional[str] = None,
    workspace_path: Optional[Union[str, Path]] = None,
    parent_conversation_id: Optional[str] = None,
    include_children: bool = False,
    surface: Optional[str] = None,
    limit: int = 50,
    app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None,
    timeout: float = 0.5,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Queries Desktop and CLI `conversation_summaries.db` read-only, deduplicating across surfaces.
    Returns (records, counts_by_surface).
    """
    roots = resolve_app_data_roots(app_data_roots=app_data_roots, config_dir=config_dir)
    norm_ws_uri: Optional[str] = None
    if workspace_path is not None and str(workspace_path).strip():
        try:
            norm_ws_uri = normalize_folder_uri(workspace_path)
        except ValueError:
            norm_ws_uri = str(workspace_path).strip()

    surf_filter = surface.strip().lower() if isinstance(surface, str) and surface.strip() else ""
    if surf_filter == "all":
        surf_filter = ""

    merged: Dict[str, Dict[str, Any]] = {}
    surface_counts: Dict[str, int] = {}

    for app_root in roots:
        surf = infer_surface_name(app_root)
        if surf_filter and surf != surf_filter:
            continue
        db_path = app_root / "conversation_summaries.db"
        rows = _query_single_summaries_db(
            db_path,
            app_root,
            surf,
            query=query,
            project_id=project_id,
            norm_ws_uri=norm_ws_uri,
            parent_conversation_id=parent_conversation_id,
            include_children=include_children,
            limit=max(1, limit),
            timeout=timeout,
        )
        surface_counts[surf] = surface_counts.get(surf, 0) + len(rows)
        for rec in rows:
            cid = rec["conversation_id"]
            existing = merged.get(cid)
            if existing is None:
                merged[cid] = rec
            else:
                if surf not in existing["surfaces"]:
                    existing["surfaces"].append(surf)
                if rec.get("fts_matched"):
                    existing["fts_matched"] = True
                if (rec.get("last_modified_time", "") > existing.get("last_modified_time", "")) or (
                    not existing.get("title") and rec.get("title")
                ):
                    merged_surfs = list(existing["surfaces"])
                    merged_fts = bool(existing.get("fts_matched") or rec.get("fts_matched"))
                    merged[cid] = rec
                    merged[cid]["surfaces"] = merged_surfs
                    merged[cid]["fts_matched"] = merged_fts

    records = sorted(
        merged.values(),
        key=lambda item: (item.get("last_modified_time") or "", item.get("conversation_id") or ""),
        reverse=True,
    )
    return records[: max(1, limit)], surface_counts


def find_conversation_transcripts(
    conversation_id: str,
    *,
    app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[Path], Optional[Path], Optional[Path]]:
    """
    Locates `(app_data_root, transcript_jsonl, transcript_full_jsonl)` for `conversation_id`
    across Desktop and CLI appDataDirs without traversing outside brain/.
    """
    cid = (conversation_id or "").strip()
    if not cid or "/" in cid or "\\" in cid or ".." in cid:
        return None, None, None

    for app_root in resolve_app_data_roots(app_data_roots=app_data_roots, config_dir=config_dir):
        convo_dir = app_root / "brain" / cid
        if not convo_dir.is_dir():
            continue
        logs_dir = convo_dir / ".system_generated" / "logs"
        compact = logs_dir / "transcript.jsonl"
        if not compact.is_file():
            alt_compact = convo_dir / "transcript.jsonl"
            compact = alt_compact if alt_compact.is_file() else compact

        full = logs_dir / "transcript_full.jsonl"
        if not full.is_file():
            alt_full = convo_dir / "transcript_full.jsonl"
            full = alt_full if alt_full.is_file() else full

        has_compact = compact.is_file()
        has_full = full.is_file()
        if has_compact or has_full:
            return (
                app_root,
                compact if has_compact else None,
                full if has_full else None,
            )

    return None, None, None


def _hydrate_truncated_steps(
    tail_steps: List[Dict[str, Any]],
    full_path: Path,
) -> List[int]:
    """
    Hydrates ONLY specific `step_index` rows carrying non-empty `truncated_fields`
    by streaming `transcript_full.jsonl` with early exit once all needed indices are matched.
    """
    need_by_idx: Dict[int, List[int]] = {}
    for pos, step in enumerate(tail_steps):
        trunc = step.get("truncated_fields")
        s_idx = step.get("step_index")
        if isinstance(trunc, list) and trunc and isinstance(s_idx, int):
            need_by_idx.setdefault(s_idx, []).append(pos)

    if not need_by_idx or not full_path.is_file():
        return []

    hydrated_indices: List[int] = []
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
                for pos in need_by_idx[s_idx]:
                    target_step = tail_steps[pos]
                    trunc_fields = target_step.get("truncated_fields") or []
                    for field_name in trunc_fields:
                        if field_name in full_obj:
                            target_step[field_name] = full_obj[field_name]
                    if "content" in full_obj and "content" not in trunc_fields and not target_step.get("content"):
                        target_step["content"] = full_obj["content"]
                    target_step["hydrated_from_full"] = True
                hydrated_indices.append(s_idx)
                remaining.discard(s_idx)
                if not remaining:
                    break
    except OSError:
        return hydrated_indices

    return sorted(hydrated_indices)


def _sanitize_step_for_crosstalk(
    step: Dict[str, Any],
    *,
    sanitize: bool,
    source_ws: Optional[Union[str, Path]],
    target_ws: Optional[Union[str, Path]],
    strict: bool,
    max_chars: int,
    totals: Dict[str, int],
) -> Dict[str, Any]:
    """Projects a raw transcript step into a compact, cross-boundary-sanitized dict."""
    def _clean_text(val: Any) -> str:
        raw = str(val or "")
        if max_chars > 0 and len(raw) > max_chars:
            raw = raw[:max_chars] + "...[truncated]"
        if not sanitize or not raw:
            return raw
        cleaned, report = sanitize_crosstalk_payload(
            raw,
            source_ws=source_ws,
            target_ws=target_ws,
            strict=strict,
        )
        totals["secrets_redacted"] += int(report.get("secrets_redacted", 0))
        totals["paths_anonymized"] += int(report.get("paths_anonymized", 0))
        totals["blocked_refs"] += int(report.get("blocked_refs", 0))
        return cleaned

    out: Dict[str, Any] = {
        "step_index": step.get("step_index"),
        "type": step.get("type") or "",
        "status": step.get("status") or "",
        "timestamp": step.get("created_at") or step.get("timestamp") or "",
        "hydrated_from_full": bool(step.get("hydrated_from_full", False)),
    }
    if step.get("truncated_fields"):
        out["truncated_fields"] = list(step["truncated_fields"])

    for key in ("content", "prompt", "thinking", "error"):
        val = step.get(key)
        if val is not None and str(val).strip():
            out[key] = _clean_text(val)

    raw_tcs = step.get("tool_calls") or step.get("toolCalls")
    if isinstance(raw_tcs, list) and raw_tcs:
        clean_tcs: List[Dict[str, Any]] = []
        for tc in raw_tcs[:10]:
            if not isinstance(tc, dict):
                continue
            tc_entry: Dict[str, Any] = {"name": str(tc.get("name") or "")}
            args_val = tc.get("args") if tc.get("args") is not None else tc.get("arguments")
            if args_val is not None:
                args_str = json.dumps(args_val) if isinstance(args_val, (dict, list)) else str(args_val)
                tc_entry["args_preview"] = _clean_text(args_str)
            res_val = tc.get("result") if tc.get("result") is not None else tc.get("output")
            if res_val is not None:
                res_str = json.dumps(res_val) if isinstance(res_val, (dict, list)) else str(res_val)
                tc_entry["result_preview"] = _clean_text(res_str)
            clean_tcs.append(tc_entry)
        if clean_tcs:
            out["tool_calls"] = clean_tcs

    return out


def inspect_conversation_steps(
    conversation_id: str,
    *,
    tail: int = 20,
    app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None,
    sanitize: bool = True,
    source_ws: Optional[Union[str, Path]] = None,
    target_ws: Optional[Union[str, Path]] = None,
    strict: bool = False,
    max_chars_per_step: int = 2000,
) -> Dict[str, Any]:
    """
    Reads the tail of a conversation's `transcript.jsonl`, hydrating ONLY specific
    `step_index` rows carrying `truncated_fields` from `transcript_full.jsonl`,
    and applies cross-project sanitization before returning bounded step summaries.
    """
    cid = (conversation_id or "").strip()
    app_root, compact_path, full_path = find_conversation_transcripts(
        cid,
        app_data_roots=app_data_roots,
        config_dir=config_dir,
    )
    primary_path = compact_path or full_path
    base_err: Dict[str, Any] = {
        "success": False,
        "conversation_id": cid,
        "app_data_dir": str(app_root) if app_root else None,
        "surface": infer_surface_name(app_root) if app_root else None,
        "transcript_path": str(primary_path) if primary_path else None,
        "full_transcript_path": str(full_path) if full_path else None,
        "used_full_fallback": False,
        "hydrated_step_indices": [],
        "step_count": 0,
        "steps": [],
        "redaction": {"secrets_redacted": 0, "paths_anonymized": 0, "blocked_refs": 0},
    }
    if primary_path is None:
        return {**base_err, "error": f"No transcript found for conversation '{cid}'."}

    tail_limit = max(1, min(int(tail), 200))
    tail_buf: deque[Dict[str, Any]] = deque(maxlen=tail_limit)
    try:
        with open(primary_path, "r", encoding="utf-8", errors="replace") as f:
            for idx, raw_line in enumerate(f):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(obj, dict):
                    continue
                if "step_index" not in obj or not isinstance(obj.get("step_index"), int):
                    obj["step_index"] = idx
                tail_buf.append(obj)
    except OSError as exc:
        return {**base_err, "error": f"Failed reading transcript '{primary_path}': {exc}"}

    raw_steps = list(tail_buf)
    hydrated_indices: List[int] = []
    if compact_path is not None and full_path is not None and full_path != compact_path:
        hydrated_indices = _hydrate_truncated_steps(raw_steps, full_path)

    redaction_totals = {"secrets_redacted": 0, "paths_anonymized": 0, "blocked_refs": 0}
    steps_out = [
        _sanitize_step_for_crosstalk(
            step,
            sanitize=sanitize,
            source_ws=source_ws,
            target_ws=target_ws,
            strict=strict,
            max_chars=max_chars_per_step,
            totals=redaction_totals,
        )
        for step in raw_steps
    ]

    return {
        "success": True,
        "conversation_id": cid,
        "app_data_dir": str(app_root) if app_root else None,
        "surface": infer_surface_name(app_root) if app_root else None,
        "transcript_path": str(primary_path),
        "full_transcript_path": str(full_path) if full_path else None,
        "used_full_fallback": bool(hydrated_indices) or (compact_path is None and full_path is not None),
        "hydrated_step_indices": hydrated_indices,
        "step_count": len(steps_out),
        "steps": steps_out,
        "redaction": redaction_totals,
    }


__all__ = [
    "_call_connect_rpc",
    "call_conversation_service",
    "call_ls_service",
    "find_conversation_transcripts",
    "get_live_conversation_metadata",
    "infer_surface_name",
    "inspect_conversation_steps",
    "is_sandbox_refusal",
    "query_conversation_summaries",
    "resolve_app_data_roots",
    "resolve_ls_credentials",
]
