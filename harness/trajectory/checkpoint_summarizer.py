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

from collections import Counter, deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from harness.trajectory.health import is_checkpoint_step, is_transcript_checkpoint_step
from harness.trajectory.protobuf import (
    extract_compaction_summary_from_protobuf,
    extract_usage_from_protobuf,
    iter_pb_strings,
)
from harness.trajectory.sqlite_step_parser import (
    extract_prompt_from_step,
    extract_step_fields,
    extract_tool_from_step,
    is_sdk_injection_text,
    parse_step_timestamp,
    read_gen_metadata,
    strip_compaction_summary_text,
)
from harness.utils.context import get_active_conversation_id, get_app_data_dir_candidates

VALID_FORMATS: Tuple[str, ...] = ("summary", "timeline", "brief")
DEFAULT_MAX_CHARS: int = 4000
_MIN_MAX_CHARS: int = 80
_MAX_EVENTS_PER_SEG: int = 32
_MAX_PROMPTS_PER_SEG: int = 12
_MAX_ERRORS_PER_SEG: int = 10
_MAX_TIMELINE_ITEMS: int = 160
_MAX_CARD_ENTITIES: int = 8
_SQLITE_BATCH_SIZE: int = 200
_CONV_ID_SAFE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SURFACE_DIRS: Tuple[str, ...] = ("antigravity", "antigravity-cli", "antigravity-ide")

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
    elif os.environ.get("AGYIS_CONFIG_DIR") or os.environ.get("PSL_CONFIG_DIR"):
        cfg = os.environ.get("AGYIS_CONFIG_DIR") or os.environ.get("PSL_CONFIG_DIR") or ""
        candidates = [Path(cfg).expanduser().parent / name for name in _SURFACE_DIRS]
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
            conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=min(max(timeout, 0.1), 2.0))
            conn.execute("PRAGMA query_only = ON")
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


def resolve_conversation_sources(
    cid_or_path: Optional[Union[str, Path]] = None, *, app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None, db_dir: Optional[Union[str, Path]] = None, brain_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Resolves SQLite DB, `.pb`, `transcript.jsonl`, `transcript_full.jsonl`, and summary metadata."""
    app_roots = _resolve_app_roots(app_data_roots=app_data_roots, config_dir=config_dir)
    raw = str(cid_or_path or "").strip()
    db_path = transcript_path = full_path = pb_path = None
    cid = ""

    if raw:
        p = Path(raw).expanduser()
        if p.is_file():
            suf = p.suffix.lower()
            if suf == ".db":
                db_path, cid = p, p.stem
            elif suf == ".pb":
                pb_path, cid = p, p.stem
            elif suf == ".jsonl":
                cid = p.parents[2].name if ".system_generated" in p.parts and len(p.parts) >= 4 else p.parent.name
                full_path, transcript_path = (p, p.with_name("transcript.jsonl") if p.with_name("transcript.jsonl").is_file() else None) if p.name == "transcript_full.jsonl" else (p.with_name("transcript_full.jsonl") if p.with_name("transcript_full.jsonl").is_file() else None, p)
        elif p.is_dir():
            cid = p.name
            for sub in (p / ".system_generated" / "logs", p):
                transcript_path = transcript_path or (sub / "transcript.jsonl" if (sub / "transcript.jsonl").is_file() else None)
                full_path = full_path or (sub / "transcript_full.jsonl" if (sub / "transcript_full.jsonl").is_file() else None)
        elif "/" in raw or "\\" in raw or ".." in raw:
            return {"success": False, "error": f"Invalid conversation identifier or missing path: {raw}"}
        else:
            cid = raw[:-3] if raw.endswith((".db", ".pb")) else (raw[:-6] if raw.endswith(".jsonl") else raw)
    else:
        if all(x is None for x in (app_data_roots, config_dir, db_dir, brain_dir)):
            cid = get_active_conversation_id(check_presence=True) or ""
        if not cid:
            cid = str((_query_summaries_meta(None, app_roots) or {}).get("conversation_id") or "")
        if not cid and db_dir is not None and Path(db_dir).expanduser().is_dir():
            cands = sorted((f for f in Path(db_dir).expanduser().iterdir() if f.is_file() and f.suffix in (".db", ".pb")), key=lambda f: f.stat().st_mtime, reverse=True)
            cid = cands[0].stem if cands else ""

    if not cid:
        return {"success": False, "error": "Unable to resolve a target conversation ID. Pass --cid <conversation_id>."}

    summary_meta = _query_summaries_meta(cid, app_roots)
    for cdir in ([Path(db_dir).expanduser()] if db_dir is not None else []) + [r / "conversations" for r in app_roots]:
        db_path = db_path or (cdir / f"{cid}.db" if (cdir / f"{cid}.db").is_file() else None)
        pb_path = pb_path or (cdir / f"{cid}.pb" if (cdir / f"{cid}.pb").is_file() else None)

    b_list = ([Path(brain_dir).expanduser() / cid if (Path(brain_dir).expanduser() / cid).is_dir() else Path(brain_dir).expanduser()] if brain_dir is not None else []) + [r / "brain" / cid for r in app_roots]
    for bdir in b_list:
        if bdir.is_dir():
            for sub in (bdir / ".system_generated" / "logs", bdir):
                transcript_path = transcript_path or (sub / "transcript.jsonl" if (sub / "transcript.jsonl").is_file() else None)
                full_path = full_path or (sub / "transcript_full.jsonl" if (sub / "transcript_full.jsonl").is_file() else None)

    return {"success": True, "conversation_id": cid, "db_path": db_path, "transcript_path": transcript_path, "full_transcript_path": full_path, "pb_path": pb_path, "summary_meta": summary_meta}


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


def _stream_sqlite_steps(db_path: Path, *, start_step: Optional[int], end_step: Optional[int], ckpt_sel: Union[str, int]) -> Dict[str, Any]:
    """Streams SQLite `steps` read-only using `sqlite_step_parser` helpers."""
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=0.5)
        conn.execute("PRAGMA query_only = ON")
        cursor = conn.cursor()
        tables = {r[0] for r in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        gen_est, gen_mct, gen_usage, _, gen_model, _ = read_gen_metadata(cursor, tables)
        if "steps" not in tables:
            return {"success": False, "error": f"SQLite DB has no 'steps' table: {db_path}"}

        cursor.execute("PRAGMA table_info(steps)")
        step_cols = {r[1] for r in cursor.fetchall()}
        order_col = "idx" if "idx" in step_cols else ("step_index" if "step_index" in step_cols else ("id" if "id" in step_cols else "rowid"))
        select_cols = [order_col] + [c for c in ("step_type", "created_at", "timestamp", "time", "ts", "token_count", "tokens", "num_tokens", "numTokens", "step_data", "step_payload", "metadata") if c in step_cols and c != order_col]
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
                    cp_raw = parsed.get("payload_raw")
                    comp = extract_compaction_summary_from_protobuf(bytes(cp_raw)) if isinstance(cp_raw, (bytes, bytearray)) else (cp_raw.strip() if isinstance(cp_raw, str) else "")
                    if not comp and isinstance(parsed.get("data"), dict):
                        comp = str(parsed["data"].get("summary") or parsed["data"].get("content") or "").strip()
                    cur_seg["is_closed"] = True
                    cur_seg["compaction_summary"] = comp
                    if cur_seg["end_step"] is None or s_idx > cur_seg["end_step"]:
                        cur_seg["end_step"] = s_idx
                    if parsed.get("ts") is not None:
                        cur_seg["end_ts"] = parsed["ts"]
                    if in_range and len(timeline) < _MAX_TIMELINE_ITEMS:
                        timeline.append({"checkpoint": ckpt_idx, "step": s_idx, "type": "CHECKPOINT", "detail": (" ".join(comp.split())[:160] if comp else f"Compaction checkpoint #{ckpt_idx}"), "ts": parsed.get("ts")})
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


def _stream_transcript_steps(compact_path: Path, full_path: Optional[Path], *, start_step: Optional[int], end_step: Optional[int], ckpt_sel: Union[str, int]) -> Dict[str, Any]:
    """Streams `transcript.jsonl` and selectively hydrates ONLY `truncated_fields` rows in range."""
    segments: List[Dict[str, Any]] = [_new_segment(0)]
    selected_steps: deque[Tuple[int, Dict[str, Any]]] = deque(maxlen=400)
    total_steps = ckpt_idx = 0

    try:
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
                cur_seg = segments[-1]
                ts_val = parse_step_timestamp(obj.get("created_at") or obj.get("timestamp"))

                if is_transcript_checkpoint_step(obj):
                    comp = str(obj.get("summary") or obj.get("content") or obj.get("sessionSummary") or "").strip()
                    cur_seg["is_closed"] = True
                    cur_seg["compaction_summary"] = comp
                    if cur_seg["end_step"] is None or s_idx > cur_seg["end_step"]:
                        cur_seg["end_step"] = s_idx
                    if ts_val is not None:
                        cur_seg["end_ts"] = ts_val
                    if in_range:
                        selected_steps.append((ckpt_idx, obj))
                    if isinstance(ckpt_sel, int) and ckpt_idx == ckpt_sel:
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
                    cur_seg, step_idx=s_idx, step_type=stype, prompt_text=prompt_txt, response_text="",
                    tool_pair=None, error_text=("" if has_trunc else str(obj.get("error") or "")),
                    tokens=int(obj.get("token_count") or obj.get("tokens") or 0), model=str(obj.get("model") or ""),
                    ts=ts_val, timeline=[], in_range=in_range, update_totals=True, record_events=False,
                )
                if in_range:
                    for tc in (obj.get("tool_calls") or obj.get("toolCalls") or []):
                        if isinstance(tc, dict) and tc.get("name"):
                            cur_seg["tools"][str(tc["name"])] += 1

                keep_step = in_range and (ckpt_sel == "all" or ckpt_sel == "latest" or (isinstance(ckpt_sel, int) and ckpt_idx == ckpt_sel))
                if keep_step:
                    if ckpt_sel == "latest":
                        selected_steps = deque(((c, st) for c, st in selected_steps if c == ckpt_idx), maxlen=400)
                    selected_steps.append((ckpt_idx, obj))
    except OSError as exc:
        return {"success": False, "error": f"Failed reading transcript '{compact_path}': {exc}"}

    selected_list = list(selected_steps)
    truncated_needed = any(bool(st.get("truncated_fields")) for _, st in selected_list)
    hydrated_indices = _hydrate_selected_transcript_steps(selected_list, full_path) if (truncated_needed and full_path is not None and full_path != compact_path and full_path.is_file()) else []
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
                timeline.append({"checkpoint": c_idx, "step": s_idx, "type": "CHECKPOINT", "detail": (" ".join(comp.split())[:160] if comp else f"Compaction checkpoint #{c_idx}"), "ts": ts_val})
            continue
        stype = str(obj.get("type") or "STEP")
        prompt_txt = str(obj.get("prompt") or obj.get("user_input") or (obj.get("content") if stype.upper() in ("USER_INPUT", "USER") else "") or "")
        resp_txt = str(obj.get("content") or "") if stype.upper() not in ("USER_INPUT", "USER") else ""
        tcs = obj.get("tool_calls") or obj.get("toolCalls") or []
        first_tool: Optional[Tuple[str, str]] = None
        if isinstance(tcs, list):
            for tc in tcs:
                if isinstance(tc, dict) and tc.get("name"):
                    args_val = tc.get("args") if tc.get("args") is not None else tc.get("arguments")
                    args_s = json.dumps(args_val) if isinstance(args_val, (dict, list)) else str(args_val or "")
                    first_tool = (str(tc["name"]), args_s)
                    break
        _ingest_normalized_step(
            seg, step_idx=s_idx, step_type=stype, prompt_text=prompt_txt, response_text=resp_txt,
            tool_pair=first_tool, error_text=str(obj.get("error") or ""),
            tokens=int(obj.get("token_count") or obj.get("tokens") or 0), model=str(obj.get("model") or ""),
            ts=ts_val, timeline=timeline, in_range=True, update_totals=False, record_events=True,
        )

    return {"success": True, "source_kind": "transcript", "segments": segments, "timeline": timeline, "total_steps": total_steps, "checkpoint_count": ckpt_idx, "model": "", "max_context_tokens": 0, "gen_tokens": 0, "hydrated_step_indices": hydrated_indices, "used_full_fallback": bool(hydrated_indices) or (full_path is not None and compact_path == full_path)}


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


def summarize_conversation(
    cid_or_path: Optional[Union[str, Path]] = None, *, step_range: Optional[str] = None,
    checkpoint: Optional[Union[str, int]] = None, fmt: str = "summary",
    max_chars: int = DEFAULT_MAX_CHARS, redact: bool = False, strict_redact: bool = False,
    workspace_root: Optional[Union[str, Path]] = None, app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    config_dir: Optional[Union[str, Path]] = None, db_dir: Optional[Union[str, Path]] = None,
    brain_dir: Optional[Union[str, Path]] = None,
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
    summary_meta = sources.get("summary_meta") or {}
    db_path, transcript_path, full_path, pb_path = sources.get("db_path"), sources.get("transcript_path"), sources.get("full_transcript_path"), sources.get("pb_path")

    raw_res: Optional[Dict[str, Any]] = None
    if transcript_path is not None:
        raw_res = _stream_transcript_steps(transcript_path, full_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    elif full_path is not None:
        raw_res = _stream_transcript_steps(full_path, full_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    elif db_path is not None:
        raw_res = _stream_sqlite_steps(db_path, start_step=start_step, end_step=end_step, ckpt_sel=ckpt_sel)
    elif pb_path is not None:
        raw_res = _read_pb_summary(pb_path)
    elif summary_meta:
        seg = _new_segment(0)
        seg["prompts"] = [summary_meta.get("preview") or summary_meta.get("title") or ""]
        raw_res = {"success": True, "source_kind": "summaries_db", "segments": [seg], "timeline": [], "total_steps": int(summary_meta.get("step_count") or 0), "checkpoint_count": 0, "model": "", "max_context_tokens": 0, "gen_tokens": 0, "hydrated_step_indices": [], "used_full_fallback": False}

    if raw_res is None or not raw_res.get("success"):
        return {"success": False, "status": "not_found", "conversation_id": cid, "error": (raw_res or {}).get("error") or f"No SQLite DB, transcript, or .pb found for conversation '{cid}'."}

    selected, sel_err = _select_segments(raw_res["segments"], ckpt_sel)
    if sel_err or selected is None:
        return {"success": False, "status": "invalid_range", "conversation_id": cid, "error": sel_err or "Invalid checkpoint."}

    red_tot = {"secrets_redacted": 0, "paths_anonymized": 0, "blocked_refs": 0}
    raw_title = str(summary_meta.get("title") or (selected[0]["prompts"][0] if selected and selected[0]["prompts"] else cid))
    title = _redact_text(raw_title, redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot)[:120]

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
    timeline_clean = [{**item, "detail": _redact_text(item["detail"], redact=redact, strict=strict_redact, workspace_root=workspace_root, totals=red_tot)} for item in raw_res["timeline"] if item["checkpoint"] in allowed]
    summary_text, truncated = _format_summary_text(
        cid=cid, title=title, fmt=norm_fmt, ckpt_sel=ckpt_sel, start_step=start_step, end_step=end_step,
        selected=selected_out, timeline=timeline_clean, total_steps=int(raw_res.get("total_steps") or 0), max_chars=max_chars,
    )

    return {
        "success": True, "status": "ok", "conversation_id": cid, "title": title,
        "surface": str(summary_meta.get("surface") or "desktop"), "project_id": str(summary_meta.get("project_id") or ""),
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

    return {
        "version": "1.0", "mode": "constellation",
        "goal": {"title": f"Summary: {title[:72]}", "line": f"ckpt={result.get('checkpoint_selector', 'all')} · steps {r_start}..{r_end} · {result.get('format', 'summary')} · {result.get('total_steps', 0)} total", "status": "active"},
        "entities": entities, "attention": attention,
        "links": ([{"kind": "conversation", "id": safe_cid, "label": title[:80], "cli_command": f"agy --conversation {safe_cid}"}] if safe_cid else []),
    }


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
