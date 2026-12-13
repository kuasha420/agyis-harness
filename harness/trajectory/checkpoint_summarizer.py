# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ranged Streaming Checkpoint & Step Summarizer (ADR-035 / WS1).

Streams Antigravity conversation histories from SQLite (`<cid>.db`,
`conversation_summaries.db` read-only `?mode=ro` + `PRAGMA query_only = ON`),
`.pb` blobs, or `transcript.jsonl` with selective `transcript_full.jsonl`
hydration ONLY for rows carrying `truncated_fields`. Supports checkpoint
indexing, `"start..end"` step ranges, bounded memory iteration, `max_chars`
bounding, `"summary" | "timeline" | "brief"` formatting, optional redaction,
and `harness.ux`-ready view-model builders.
"""

from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from harness.utils.context import get_active_conversation_id, get_app_data_dir_candidates, get_config_dir
from harness.utils.sqlite import open_readonly_sqlite
from harness.trajectory.protobuf import (
    extract_compaction_summary_from_protobuf,
    extract_usage_from_protobuf,
    iter_pb_strings,
)
from harness.trajectory.sqlite_step_parser import is_sdk_injection_text
from harness.trajectory.summarizer_stream import (
    _hydrate_selected_transcript_steps,
    _ingest_normalized_step,
    _new_segment,
    _redact_text,
    _stream_sqlite_steps,
    _stream_transcript_steps,
)

VALID_FORMATS: Tuple[str, ...] = ("summary", "timeline", "brief")
DEFAULT_MAX_CHARS: int = 4000
_MIN_MAX_CHARS: int = 80
_MAX_CARD_ENTITIES: int = 8
_CONV_ID_SAFE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SURFACE_DIRS: Tuple[str, ...] = ("antigravity", "antigravity-cli", "antigravity-ide")


def parse_step_range(raw_range: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    """Parses `'start..end'`, `'start-end'`, `'start:end'`, or `'N'` into `(start, end)` bounds."""
    if raw_range is None or not str(raw_range).strip():
        return None, None
    text = str(raw_range).strip()
    if text.lower() == "all":
        return None, None
    if text.startswith("-"):
        raise ValueError(f"Step range bounds must be non-negative: {raw_range!r}")
    for sep in ("..", ":", "-"):
        if sep in text:
            parts = text.split(sep, 1)
            left, right = parts[0].strip(), parts[1].strip()
            start = int(left) if left else None
            end = int(right) if right else None
            if start is None and end is None:
                raise ValueError(f"Empty step range: {raw_range!r}")
            if (start is not None and start < 0) or (end is not None and end < 0):
                raise ValueError(f"Step range bounds must be non-negative: {raw_range!r}")
            if start is not None and end is not None and start > end:
                raise ValueError(f"Step range start ({start}) > end ({end}): {raw_range!r}")
            return start, end
    val = int(text)
    if val < 0:
        raise ValueError(f"Step index must be non-negative: {raw_range!r}")
    return val, val


def parse_checkpoint_selector(raw_checkpoint: Optional[Union[str, int]]) -> Union[str, int]:
    """Parses checkpoint selector into `'all'`, `'latest'`, or non-negative `int`."""
    if raw_checkpoint is None:
        return "all"
    if isinstance(raw_checkpoint, bool):
        raise ValueError(f"Invalid checkpoint selector: {raw_checkpoint!r}")
    if isinstance(raw_checkpoint, int):
        if raw_checkpoint == -1:
            return "latest"
        if raw_checkpoint < 0:
            raise ValueError(f"Checkpoint index must be >= 0 or 'latest'/'all': {raw_checkpoint!r}")
        return raw_checkpoint
    text = str(raw_checkpoint).strip().lower()
    if not text or text == "all":
        return "all"
    if text in ("latest", "last", "current", "-1"):
        return "latest"
    idx = int(text)
    if idx < 0:
        raise ValueError(f"Checkpoint index must be >= 0 or 'latest'/'all': {raw_checkpoint!r}")
    return idx


def _resolve_app_roots(app_data_roots: Optional[Sequence[Union[str, Path]]] = None, config_dir: Optional[Union[str, Path]] = None) -> List[Path]:
    """Resolves ordered Antigravity appDataDir candidates without mutating host state."""
    if app_data_roots is not None:
        candidates = [Path(p).expanduser() for p in app_data_roots if str(p).strip()]
    elif config_dir is not None and str(config_dir).strip():
        candidates = [Path(config_dir).expanduser().parent / name for name in _SURFACE_DIRS]
    elif os.environ.get("AGYIS_CONFIG_DIR"):
        candidates = [get_config_dir().parent / name for name in _SURFACE_DIRS]
    else:
        candidates = list(get_app_data_dir_candidates())
    out: List[Path] = []
    seen: Set[str] = set()
    for cand in candidates:
        key = str(cand.resolve()) if cand.exists() else str(cand)
        if key not in seen:
            seen.add(key)
            out.append(cand)
    return out


def _query_summaries_meta(cid: Optional[str], app_roots: Sequence[Path], *, timeout: float = 0.5) -> Optional[Dict[str, Any]]:
    """Queries `conversation_summaries.db` read-only (`?mode=ro` + `PRAGMA query_only = ON`)."""
    best: Optional[Dict[str, Any]] = None
    for root in app_roots:
        db_path = root / "conversation_summaries.db"
        if not db_path.is_file():
            continue
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_readonly_sqlite(db_path, timeout=min(max(timeout, 0.1), 2.0))
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "conversation_summaries" not in tables:
                continue
            cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
            if "conversation_id" not in cols:
                continue
            wanted = ("conversation_id", "title", "preview", "step_count", "last_modified_time", "workspace_uris", "status", "project_id")
            sel = ", ".join(c if c in cols else f"NULL AS {c}" for c in wanted)
            sql = f"SELECT {sel} FROM conversation_summaries " + ("WHERE conversation_id = ? LIMIT 1" if cid else ("ORDER BY last_modified_time DESC LIMIT 1" if "last_modified_time" in cols else "LIMIT 1"))
            row = conn.execute(sql, (cid,) if cid else ()).fetchone()
            if not row:
                continue
            surf = "cli" if root.name.lower().endswith("-cli") else ("ide" if root.name.lower().endswith("-ide") else "desktop")
            rec = {
                "conversation_id": str(row[0] or "").strip(), "title": str(row[1] or "").strip(),
                "preview": str(row[2] or "").strip(), "step_count": int(row[3] or 0),
                "last_modified_time": str(row[4] or "").strip(), "workspace_uris": row[5],
                "status": str(row[6] or "").strip(), "project_id": str(row[7] or "").strip(),
                "surface": surf, "app_data_dir": str(root),
            }
            if best is None or rec["last_modified_time"] > best.get("last_modified_time", ""):
                best = rec
        except (sqlite3.Error, OSError, ValueError):
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return best


def _scan_transcript_dir(
    root: Path, transcript_path: Optional[Path], full_path: Optional[Path],
) -> Tuple[Optional[Path], Optional[Path]]:
    """Checks `<root>/.system_generated/logs` and `<root>` for transcript JSONL files."""
    for sub in (root / ".system_generated" / "logs", root):
        if transcript_path is None and (sub / "transcript.jsonl").is_file():
            transcript_path = sub / "transcript.jsonl"
        if full_path is None and (sub / "transcript_full.jsonl").is_file():
            full_path = sub / "transcript_full.jsonl"
    return transcript_path, full_path


def _resolve_from_raw_arg(
    raw: str,
) -> Tuple[str, Optional[Path], Optional[Path], Optional[Path], Optional[Path], Optional[str]]:
    """Parses an explicit conversation ID or file/directory path into source hints."""
    db_path = transcript_path = full_path = pb_path = None
    cid = ""
    p = Path(raw).expanduser()
    if p.is_file():
        suf = p.suffix.lower()
        if suf == ".db":
            return p.stem, p, None, None, None, None
        if suf == ".pb":
            return p.stem, None, None, None, p, None
        if suf == ".jsonl":
            cid = p.parents[2].name if ".system_generated" in p.parts and len(p.parts) >= 4 else p.parent.name
            sib_t = p.with_name("transcript.jsonl")
            sib_f = p.with_name("transcript_full.jsonl")
            if p.name == "transcript_full.jsonl":
                full_path, transcript_path = p, (sib_t if sib_t.is_file() else None)
            else:
                transcript_path, full_path = p, (sib_f if sib_f.is_file() else None)
            return cid, None, transcript_path, full_path, None, None
    elif p.is_dir():
        transcript_path, full_path = _scan_transcript_dir(p, None, None)
        return p.name, None, transcript_path, full_path, None, None
    elif "/" in raw or "\\" in raw or ".." in raw:
        return "", None, None, None, None, f"Invalid conversation identifier or missing path: {raw}"
    else:
        cid = raw[:-3] if raw.endswith((".db", ".pb")) else (raw[:-6] if raw.endswith(".jsonl") else raw)
    return cid, db_path, transcript_path, full_path, pb_path, None


def _resolve_default_cid(
    app_roots: Sequence[Path], *, has_overrides: bool, db_dir: Optional[Union[str, Path]],
) -> str:
    """Resolves the default active or most-recent conversation ID."""
    cid = "" if has_overrides else (get_active_conversation_id(check_presence=True) or "")
    if not cid:
        cid = str((_query_summaries_meta(None, app_roots) or {}).get("conversation_id") or "")
    if not cid and db_dir is not None and Path(db_dir).expanduser().is_dir():
        cands = sorted(
            (f for f in Path(db_dir).expanduser().iterdir() if f.is_file() and f.suffix in (".db", ".pb")),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        cid = cands[0].stem if cands else ""
    return cid


def resolve_conversation_sources(
    cid_or_path: Optional[Union[str, Path]] = None, *, app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None, db_dir: Optional[Union[str, Path]] = None, brain_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Resolves SQLite DB, `.pb`, `transcript.jsonl`, `transcript_full.jsonl`, and summary metadata."""
    app_roots = _resolve_app_roots(app_data_roots=app_data_roots, config_dir=config_dir)
    raw = str(cid_or_path or "").strip()
    if raw:
        cid, db_path, transcript_path, full_path, pb_path, err = _resolve_from_raw_arg(raw)
        if err:
            return {"success": False, "error": err}
    else:
        db_path = transcript_path = full_path = pb_path = None
        has_overrides = any(x is not None for x in (app_data_roots, config_dir, db_dir, brain_dir))
        cid = _resolve_default_cid(app_roots, has_overrides=has_overrides, db_dir=db_dir)

    if not cid:
        return {"success": False, "error": "Unable to resolve a target conversation ID. Pass --cid <conversation_id>."}

    summary_meta = _query_summaries_meta(cid, app_roots)
    conv_dirs = ([Path(db_dir).expanduser()] if db_dir is not None else []) + [r / "conversations" for r in app_roots]
    for cdir in conv_dirs:
        if db_path is None and (cdir / f"{cid}.db").is_file():
            db_path = cdir / f"{cid}.db"
        if pb_path is None and (cdir / f"{cid}.pb").is_file():
            pb_path = cdir / f"{cid}.pb"

    b_list: List[Path] = []
    if brain_dir is not None:
        b_root = Path(brain_dir).expanduser()
        b_list.append(b_root / cid if (b_root / cid).is_dir() else b_root)
    b_list.extend(r / "brain" / cid for r in app_roots)
    for bdir in b_list:
        if bdir.is_dir():
            transcript_path, full_path = _scan_transcript_dir(bdir, transcript_path, full_path)

    return {"success": True, "conversation_id": cid, "db_path": db_path, "transcript_path": transcript_path, "full_transcript_path": full_path, "pb_path": pb_path, "summary_meta": summary_meta}


def _read_pb_summary(pb_path: Path) -> Dict[str, Any]:
    """Extracts bounded summary prose and usage telemetry from a `.pb` conversation file."""
    try:
        raw = pb_path.read_bytes()
    except OSError as exc:
        return {"success": False, "error": f"Failed reading protobuf file '{pb_path}': {exc}"}
    usage = extract_usage_from_protobuf(raw)
    seg = _new_segment(0)
    seg["compaction_summary"] = extract_compaction_summary_from_protobuf(raw)
    seg["prompts"] = [" ".join(s.split())[:200] for s in iter_pb_strings(raw, min_len=8) if not is_sdk_injection_text(s)][:5]
    seg["peak_tokens"] = usage.total_prompt_tokens or usage.estimated_tokens
    seg["model"] = usage.model_name
    return {
        "success": True, "source_kind": "protobuf", "segments": [seg], "timeline": [],
        "total_steps": 0, "checkpoint_count": 0, "model": usage.model_name,
        "max_context_tokens": usage.max_context_tokens, "gen_tokens": seg["peak_tokens"],
        "hydrated_step_indices": [], "used_full_fallback": False,
    }


def _select_segments(segments: List[Dict[str, Any]], ckpt_sel: Union[str, int]) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    """Selects requested checkpoint segment(s) or returns an error string if out of bounds."""
    non_empty = [s for s in segments if s["step_count"] > 0 or s["compaction_summary"] or s["checkpoint_index"] == 0] or segments[:1]
    if ckpt_sel == "all":
        return non_empty, None
    if ckpt_sel == "latest":
        return [non_empty[-1]], None
    assert isinstance(ckpt_sel, int)
    for seg in non_empty:
        if seg["checkpoint_index"] == ckpt_sel:
            return [seg], None
    return None, f"Checkpoint {ckpt_sel} out of range (available: 0..{non_empty[-1]['checkpoint_index']})."


def _format_summary_text(
    *, cid: str, title: str, fmt: str, ckpt_sel: Union[str, int], start_step: Optional[int],
    end_step: Optional[int], selected: List[Dict[str, Any]], timeline: List[Dict[str, Any]],
    total_steps: int, max_chars: int,
) -> Tuple[str, bool]:
    """Formats selected checkpoint segments into `summary`, `timeline`, or `brief` bounded by `max_chars`."""
    range_lbl = f"{start_step if start_step is not None else 0}..{end_step if end_step is not None else 'end'}" if (start_step is not None or end_step is not None) else "all"
    lines: List[str] = [f"Conversation: {title or cid} ({cid}) | checkpoint={ckpt_sel} | range={range_lbl} | steps={total_steps}"]

    if fmt == "brief":
        prompts = [p for s in selected for p in s["prompts"]][:2]
        tools = Counter()
        for s in selected:
            tools.update(s["tools"])
        top_tools = ", ".join(f"{k}x{v}" for k, v in tools.most_common(4)) or "none"
        lines.append(f"Segments: {len(selected)} | Tools: {top_tools} | Errors: {sum(len(s['errors']) for s in selected)}")
        if prompts:
            lines.append(f"Intent: {prompts[0][:220]}")
        for s in selected[-2:]:
            if s["compaction_summary"]:
                lines.append(f"Checkpoint {s['checkpoint_index']} summary: {' '.join(s['compaction_summary'].split())[:260]}")
    elif fmt == "timeline":
        cur_c = None
        for item in timeline:
            if item["checkpoint"] != cur_c:
                cur_c = item["checkpoint"]
                lines.append(f"── Checkpoint {cur_c} ──")
            lines.append(f"[{item['step']}] ({item['type']}) {item['detail']}")
        if len(lines) == 1:
            lines.append("(no timeline events matched the selected range)")
    else:
        for seg in selected:
            s_lo = seg["start_step"] if seg["start_step"] is not None else 0
            s_hi = seg["end_step"] if seg["end_step"] is not None else s_lo
            tools_txt = ", ".join(f"{k}({v})" for k, v in seg["tools"].most_common(5)) or "none"
            lines.append(f"## Checkpoint {seg['checkpoint_index']} (steps {s_lo}..{s_hi}, matched={seg['matched_step_count']}, tools={tools_txt})")
            if seg["prompts"]:
                lines.append(f"  Prompt: {seg['prompts'][0][:220]}")
            if seg["compaction_summary"]:
                lines.append(f"  Compaction: {' '.join(seg['compaction_summary'].split())[:360]}")
            lines.extend(f"  - [{ev['step']}] ({ev['type']}) {ev['detail']}" for ev in seg["events"][:5])
            lines.extend(f"  ! Error: {err}" for err in seg["errors"][:3])

    text = "\n".join(lines)
    eff_max = max(_MIN_MAX_CHARS, int(max_chars or DEFAULT_MAX_CHARS))
    if len(text) <= eff_max:
        return text, False
    suffix = f"\n... [truncated to {eff_max} chars]"
    return text[: max(0, eff_max - len(suffix))].rstrip() + suffix, True


def _load_raw_conversation_summary(
    sources: Mapping[str, Any], summary_meta: Mapping[str, Any],
    *, start_step: Optional[int], end_step: Optional[int], ckpt_sel: Union[str, int],
) -> Optional[Dict[str, Any]]:
    """Dispatches to transcript, SQLite, protobuf, or `conversation_summaries.db` fallback."""
    db_path = sources.get("db_path")
    transcript_path = sources.get("transcript_path")
    full_path = sources.get("full_transcript_path")
    pb_path = sources.get("pb_path")
    if transcript_path is not None:
        return _stream_transcript_steps(transcript_path, full_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    if full_path is not None:
        return _stream_transcript_steps(full_path, full_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    if db_path is not None:
        return _stream_sqlite_steps(db_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    if pb_path is not None:
        return _read_pb_summary(pb_path)
    if summary_meta:
        seg = _new_segment(0)
        seg["prompts"] = [summary_meta.get("preview") or summary_meta.get("title") or ""]
        return {
            "success": True, "source_kind": "summaries_db", "segments": [seg], "timeline": [],
            "total_steps": int(summary_meta.get("step_count") or 0), "checkpoint_count": 0,
            "model": "", "max_context_tokens": 0, "gen_tokens": 0,
            "hydrated_step_indices": [], "used_full_fallback": False,
        }
    return None


def _redact_segments_and_timeline(
    selected: List[Dict[str, Any]], timeline: List[Dict[str, Any]], *,
    redact: bool, strict_redact: bool, workspace_root: Optional[Union[str, Path]], red_tot: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Applies optional redaction across selected segments and matching timeline events."""
    selected_out: List[Dict[str, Any]] = []
    for seg in selected:
        selected_out.append({
            **seg,
            "prompts": [_redact_text(p, redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot) for p in seg["prompts"]],
            "compaction_summary": _redact_text(seg["compaction_summary"], redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot),
            "errors": [_redact_text(e, redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot) for e in seg["errors"]],
            "events": [{"step": ev["step"], "type": ev["type"], "detail": _redact_text(ev["detail"], redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot)} for ev in seg["events"]],
            "tools": Counter(seg["tools"]),
        })
    allowed = {s["checkpoint_index"] for s in selected_out}
    timeline_clean = [
        {**item, "detail": _redact_text(item["detail"], redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot)}
        for item in timeline if item["checkpoint"] in allowed
    ]
    return selected_out, timeline_clean


def _attach_fleet_tokens(
    out: Dict[str, Any],
    cid: str,
    *,
    db_dir: Optional[Union[str, Path]],
    app_data_roots: Optional[Sequence[Union[str, Path]]],
    brain_dir: Optional[Union[str, Path]],
    sources: Mapping[str, Any],
) -> None:
    """Safely attaches fleet token-ROI telemetry or error to a summarize result."""
    try:
        from harness.trajectory.fleet_tokens import analyze_fleet_tokens

        src_db = sources.get("db_path")
        eff_db_dir = Path(db_dir).expanduser() if db_dir is not None else (src_db.parent if src_db is not None else None)
        eff_app_dir = Path(app_data_roots[0]).expanduser() if app_data_roots else None
        eff_brain_dir = Path(brain_dir).expanduser() if brain_dir is not None else None
        tok_report = analyze_fleet_tokens(
            cid, db_dir=eff_db_dir, app_data_dir=eff_app_dir, brain_dir=eff_brain_dir,
        )
        if tok_report.get("success"):
            out["fleet_tokens"] = tok_report
        else:
            out["fleet_tokens_error"] = str(tok_report.get("error") or "Fleet token audit unavailable.")
    except (OSError, sqlite3.Error, ValueError) as exc:
        out["fleet_tokens_error"] = str(exc)


def summarize_conversation(
    cid_or_path: Optional[Union[str, Path]] = None, *, step_range: Optional[str] = None,
    checkpoint: Optional[Union[str, int]] = None, fmt: str = "summary",
    max_chars: int = DEFAULT_MAX_CHARS, redact: bool = False, strict_redact: bool = False,
    workspace_root: Optional[Union[str, Path]] = None, app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None, db_dir: Optional[Union[str, Path]] = None,
    brain_dir: Optional[Union[str, Path]] = None, use_rpc: Optional[bool] = None,
    include_tokens: bool = False,
) -> Dict[str, Any]:
    """Streams and summarizes a conversation's checkpoints and step ranges safely."""
    norm_fmt = str(fmt or "summary").strip().lower()
    if norm_fmt not in VALID_FORMATS:
        return {"success": False, "status": "invalid_format", "error": f"Unsupported format {fmt!r}; choose from {VALID_FORMATS}."}
    try:
        start_step, end_step = parse_step_range(step_range)
        ckpt_sel = parse_checkpoint_selector(checkpoint)
    except ValueError as exc:
        return {"success": False, "status": "invalid_range", "error": str(exc)}

    sources = resolve_conversation_sources(cid_or_path, app_data_roots=app_data_roots, config_dir=config_dir, db_dir=db_dir, brain_dir=brain_dir)
    if not sources.get("success"):
        return {"success": False, "status": "not_found", "error": sources.get("error") or "Conversation not found."}

    cid = str(sources["conversation_id"])
    summary_meta = dict(sources.get("summary_meta") or {})
    live_meta: Optional[Dict[str, Any]] = None
    isolated_paths = any(p is not None for p in (app_data_roots, config_dir, db_dir, brain_dir))
    if use_rpc is True or (use_rpc is None and not isolated_paths):
        from harness.utils.conversation_api import get_live_conversation_metadata, resolve_ls_credentials

        addr, tok = resolve_ls_credentials()
        if addr and tok:
            live_meta = get_live_conversation_metadata(cid, ls_address=addr, csrf_token=tok)

    raw_res = _load_raw_conversation_summary(sources, summary_meta, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    if raw_res is None or not raw_res.get("success"):
        return {"success": False, "status": "not_found", "conversation_id": cid, "error": (raw_res or {}).get("error") or f"No SQLite DB, transcript, or .pb found for conversation '{cid}'."}

    selected, sel_err = _select_segments(raw_res["segments"], ckpt_sel)
    if sel_err or selected is None:
        return {"success": False, "status": "invalid_range", "conversation_id": cid, "error": sel_err or "Invalid checkpoint."}

    red_tot = {"secrets_redacted": 0, "paths_anonymized": 0, "blocked_refs": 0}
    live_title = str(live_meta.get("title") or "").strip() if live_meta else ""
    raw_title = str(live_title or summary_meta.get("title") or (selected[0]["prompts"][0] if selected and selected[0]["prompts"] else cid))
    title = _redact_text(raw_title, redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot)[:120]

    selected_out, timeline_clean = _redact_segments_and_timeline(
        selected, raw_res["timeline"], redact=redact, strict_redact=strict_redact, workspace_root=workspace_root, red_tot=red_tot,
    )
    summary_text, truncated = _format_summary_text(
        cid=cid, title=title, fmt=norm_fmt, ckpt_sel=ckpt_sel, start_step=start_step, end_step=end_step,
        selected=selected_out, timeline=timeline_clean, total_steps=int(raw_res.get("total_steps") or 0), max_chars=max_chars,
    )

    out: Dict[str, Any] = {
        "success": True, "status": "ok", "conversation_id": cid, "title": title,
        "surface": str(summary_meta.get("surface") or "desktop"), "project_id": str(summary_meta.get("project_id") or ""),
        "run_state": str(live_meta.get("run_state") or "") if live_meta else str(summary_meta.get("run_state") or ""),
        "tags": list(live_meta.get("tags") or []) if live_meta else list(summary_meta.get("tags") or []),
        "parent_conversation_id": str(live_meta.get("parent_conversation_id") or "") if live_meta else str(summary_meta.get("parent_conversation_id") or ""),
        "live_rpc_enriched": bool(live_meta),
        "source_kind": raw_res["source_kind"], "format": norm_fmt, "checkpoint_selector": ckpt_sel,
        "step_range": {"start": start_step, "end": end_step}, "total_steps": int(raw_res.get("total_steps") or 0),
        "checkpoint_count": int(raw_res.get("checkpoint_count") or 0), "model": raw_res.get("model") or "",
        "max_context_tokens": int(raw_res.get("max_context_tokens") or 0),
        "hydrated_step_indices": raw_res.get("hydrated_step_indices") or [],
        "used_full_fallback": bool(raw_res.get("used_full_fallback", False)),
        "redacted": bool(redact), "redaction": red_tot, "truncated": truncated,
        "max_chars": max(_MIN_MAX_CHARS, int(max_chars or DEFAULT_MAX_CHARS)),
        "checkpoints": [{**s, "tools": dict(s["tools"])} for s in selected_out],
        "timeline": timeline_clean, "summary_text": summary_text,
    }
    if include_tokens:
        _attach_fleet_tokens(
            out, cid, db_dir=db_dir, app_data_roots=app_data_roots, brain_dir=brain_dir, sources=sources,
        )
    return out


def build_summarize_view_data(result: Mapping[str, Any], *, surface: Optional[str] = None) -> Dict[str, Any]:
    """Builds a `harness.ux.render_crosstalk_widget(..., mode='constellation')` view-model dict."""
    cid = str(result.get("conversation_id") or "")
    safe_cid = cid if _CONV_ID_SAFE_RE.fullmatch(cid) and ".." not in cid else ""
    title = str(result.get("title") or cid or "Checkpoint Summary")
    sr = result.get("step_range") if isinstance(result.get("step_range"), Mapping) else {}
    r_start = sr.get("start") if sr.get("start") is not None else 0
    r_end = sr.get("end") if sr.get("end") is not None else "end"

    entities: List[Dict[str, Any]] = []
    attention: List[Dict[str, Any]] = []
    for seg in list(result.get("checkpoints") or [])[-_MAX_CARD_ENTITIES:]:
        c_idx = seg.get("checkpoint_index", 0)
        s_lo = seg.get("start_step") if seg.get("start_step") is not None else 0
        s_hi = seg.get("end_step") if seg.get("end_step") is not None else s_lo
        errs, prompts = seg.get("errors") or [], seg.get("prompts") or []
        comp = str(seg.get("compaction_summary") or "").strip()
        ref_lbl = f"#{s_lo}..{s_hi}"
        entities.append({
            "id": safe_cid, "title": f"Checkpoint {c_idx} ({ref_lbl})",
            "outcome": "blocked" if errs else ("done" if seg.get("is_closed") else "active"),
            "run_state": "FAILED" if errs else ("COMPLETED" if seg.get("is_closed") else "RUNNING"),
            "surface": surface or result.get("surface") or "desktop",
            "project": str(result.get("project_id") or result.get("source_kind") or "trajectory"),
            "activity": comp[:160] if comp else (prompts[0][:160] if prompts else f"{seg.get('matched_step_count', 0)} steps"),
            "refs": [{"kind": "seq", "label": ref_lbl, "target": ref_lbl}],
            "cli_command": f"agy --conversation {safe_cid}" if safe_cid else "",
        })
        for err in errs[:2]:
            attention.append({"kind": "failure", "title": f"Checkpoint {c_idx} error", "line": str(err)[:160], "refs": [{"kind": "seq", "label": ref_lbl, "target": ref_lbl}]})

    view: Dict[str, Any] = {
        "version": "1.0", "mode": "constellation",
        "goal": {"title": f"Summary: {title[:72]}", "line": f"ckpt={result.get('checkpoint_selector', 'all')} · steps {r_start}..{r_end} · {result.get('format', 'summary')} · {result.get('total_steps', 0)} total", "status": "active"},
        "entities": entities, "attention": attention,
        "links": ([{"kind": "conversation", "id": safe_cid, "label": title[:80], "cli_command": f"agy --conversation {safe_cid}"}] if safe_cid else []),
    }
    ft = result.get("fleet_tokens")
    if isinstance(ft, Mapping) and ft.get("success"):
        view["fleet_tokens"] = {
            "root_cid": ft.get("root_cid", ""),
            "totals": ft.get("totals") or {},
            "flags": list(ft.get("flags") or []),
            "flagged_agents": ft.get("flagged_agents") or {},
            "top_agents": [
                {
                    "conversation_id": str(a.get("conversation_id") or "")[:12],
                    "role": str(a.get("role") or "subagent")[:24],
                    "calls": int(a.get("calls", 0)),
                    "non_cached_total": int(a.get("non_cached_total", 0)),
                    "cache_hit_pct": float(a.get("cache_hit_pct", 0.0)),
                    "cold_cache_zero_pct": float(a.get("cold_cache_zero_pct", 0.0)),
                    "fixed_overhead_pct": float(a.get("fixed_overhead_pct", 0.0)),
                    "flags": list(a.get("flags") or []),
                }
                for a in list(ft.get("agents") or [])[:_MAX_CARD_ENTITIES]
            ],
        }
    return view


def render_summarize_cli(result: Mapping[str, Any], *, surface: Optional[str] = None) -> str:
    """Renders crisp plain-Unicode CLI output with `agy --conversation <id>` or Desktop pill."""
    from harness.ux.pills import conversation_pill, is_desktop_surface

    cid = str(result.get("conversation_id") or "")
    title = str(result.get("title") or cid or "Summary")
    desktop = is_desktop_surface(surface)
    ref_line = conversation_pill(cid, title, surface="desktop" if desktop else "cli", include_cli_hint=not desktop) if (cid and _CONV_ID_SAFE_RE.fullmatch(cid) and ".." not in cid) else title
    lines = [f"── Checkpoint Summary ({result.get('source_kind', 'trajectory')}) ──", f"Thread: {ref_line}"]
    if result.get("hydrated_step_indices"):
        lines.append(f"Hydrated full steps: {result['hydrated_step_indices']}")
    if result.get("redacted"):
        red = result.get("redaction") or {}
        lines.append(f"Redaction: {red.get('secrets_redacted', 0)} secrets · {red.get('paths_anonymized', 0)} paths")
    lines.append(str(result.get("summary_text") or ""))
    ft = result.get("fleet_tokens")
    if isinstance(ft, Mapping) and ft.get("success"):
        from harness.trajectory.fleet_tokens import render_fleet_tokens_cli

        lines.append("")
        lines.append(render_fleet_tokens_cli(dict(ft), max_agents=10))
    elif result.get("fleet_tokens_error"):
        lines.append(f"\nFleet Token-ROI: unavailable ({result['fleet_tokens_error']})")
    return "\n".join(lines)


__all__ = [
    "DEFAULT_MAX_CHARS",
    "VALID_FORMATS",
    "build_summarize_view_data",
    "parse_checkpoint_selector",
    "parse_step_range",
    "render_summarize_cli",
    "resolve_conversation_sources",
    "summarize_conversation",
]
