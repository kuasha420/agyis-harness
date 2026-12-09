# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Cleanroom Telemetry Extractor & Transcript Parser (ADR-014, ADR-030).
Decoupled into harness package core to allow standalone daemon execution without pipeline dependency.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from harness.telemetry.config import infer_client_surface, resolve_machine_id
from harness.telemetry.extractor_steps import (
    _extract_step_model,
    _extract_step_usage_and_model,
    _project_transcript_step,
    extract_tool_call_from_step,
    read_projected_steps,
    resolve_session_model_and_tokens,
    update_richer_existing_metadata,
    upsert_child_rows,
)
from harness.telemetry.models import (
    calculate_duration,
    normalize_session_row_timestamps,
    normalize_utc_iso,
    parse_iso_ts,
)
from harness.telemetry.schema import SCHEMA_SQL, ensure_sync_columns
from harness.telemetry.sibling_db import find_sibling_conversation_db, read_sibling_gen_metadata


_INTERVENTION_RULES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("STEERING", ("stop", "don't", "dont", "wait", "no,", "no!", "wrong", "drifted", "cancel", "undo")),
    ("CONFIRMATION", ("lgtm", "looks good", "proceed", "approved", "go ahead", "yes, please", "sure", "approved this document")),
    ("CREDENTIALS", ("password", "token", "secret", "api_key", "credentials", "auth")),
    ("CONTINUATION", ("continue", "next", "keep going", "proceed with next")),
)


def classify_intervention(text: str, preceding_failed: bool) -> str:
    """Classifies user intervention prompt into behavioral category."""
    lower = text.lower().strip()
    if lower.startswith("/boost") or "/boost " in lower:
        return "BOOST_ORCHESTRATION"
    if lower.startswith("/plan") or "/plan " in lower:
        return "PLAN_INITIATION"
    if lower.startswith("/agent-builder") or "/agent-builder " in lower or "agent-builder" in lower:
        return "AGENT_BUILDER_INVOCATION"
    if preceding_failed:
        return "ERROR_RECOVERY"
    for label, keywords in _INTERVENTION_RULES:
        if any(k in lower for k in keywords):
            return label
    return "OPERATOR_GUIDANCE"


_COMMAND_SUBSTR_CATS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("test_runner", (
        "pytest", "unittest", "test_", "-m unittest", "pnpm test", "npm test", "yarn test",
        "cargo test", "go test", "jest", "vitest", "mocha", "playwright", "cypress",
        "harness.cli test", "python3 -m unittest", "python -m unittest",
    )),
)

_COMMAND_PREFIX_CATS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("git", ("git ", "gh ")),
    ("grep_search", ("grep ", "rg ", "ripgrep ", "ag ", "diff ")),
    ("file_search", ("find ", "fd ", "ls ", "tree ", "locate ")),
    ("package_manager", (
        "pnpm ", "npm ", "yarn ", "bun ", "pip ", "pip3 ", "uv ", "pacman ", "yay ",
        "apt ", "apt-get ", "cargo add", "cargo install",
    )),
    ("build_compile", ("tsc", "esbuild", "cargo build", "go build", "make", "gcc", "g++", "clang", "vite build", "webpack", "next build", "ninja")),
    ("python_exec", ("python ", "python3 ", "python3.12 ", "ipython ")),
    ("system_probe", ("which ", "command -v", "ps ", "top ", "htop ", "uname", "uptime", "whoami", "id ", "df ", "du ", "systemctl ", "journalctl ")),
    ("network", ("curl ", "wget ", "ping ", "ssh ", "scp ", "rsync ", "nc ")),
    ("file_system", ("cat ", "head ", "tail ", "mkdir ", "cp ", "mv ", "rm ", "touch ", "chmod ", "chown ", "sed ", "awk ")),
)


def classify_command(cmd_line: Optional[str]) -> Optional[str]:
    """Classifies a shell command into high-level operational categories."""
    if not cmd_line or not isinstance(cmd_line, str) or not cmd_line.strip():
        return None
    lower = cmd_line.strip().lower()
    for cat, kws in _COMMAND_SUBSTR_CATS:
        if any(k in lower for k in kws):
            return cat
    for cat, kws in _COMMAND_PREFIX_CATS:
        if any(lower.startswith(k) or f" {k}" in lower for k in kws):
            return cat
    return "other"


def ensure_volume_columns(conn: sqlite3.Connection) -> None:
    """Non-destructively ensures volume & character distribution columns exist."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_calls'")
    if not cur.fetchone():
        return
    cur.execute("PRAGMA table_info(tool_calls)")
    existing_cols = {row[1] for row in cur.fetchall()}

    new_cols = [
        ("output_length_chars", "INTEGER"),
        ("output_lines", "INTEGER"),
        ("arguments_length_chars", "INTEGER"),
        ("command_category", "TEXT"),
        ("is_truncated", "INTEGER DEFAULT 0"),
    ]
    for col_name, col_type in new_cols:
        if col_name not in existing_cols:
            try:
                cur.execute(f"ALTER TABLE tool_calls ADD COLUMN {col_name} {col_type}")
            except sqlite3.OperationalError:
                pass

    cur.execute("CREATE INDEX IF NOT EXISTS idx_tools_category ON tool_calls(command_category)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_tools_output_len ON tool_calls(output_length_chars)")
    conn.commit()


def ensure_telemetry_schema(conn: sqlite3.Connection) -> None:
    """Ensures all canonical telemetry tables, columns, and unique indexes exist."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'")
    if cur.fetchone():
        ensure_sync_columns(conn)
        ensure_volume_columns(conn)
    conn.cursor().executescript(SCHEMA_SQL)
    ensure_volume_columns(conn)
    ensure_sync_columns(conn)


_SOURCE_KIND_RANK: Dict[str, int] = {
    "sqlite_db": 1,
    "transcript": 2,
    "transcript_full": 3,
}


def _infer_source_kind_rank(source_kind: Optional[str], transcript_path: Optional[str]) -> int:
    if source_kind and source_kind in _SOURCE_KIND_RANK:
        return _SOURCE_KIND_RANK[source_kind]
    if transcript_path:
        low = str(transcript_path).lower()
        if low.endswith("transcript_full.jsonl"):
            return 3
        if low.endswith(".jsonl"):
            return 2
        if low.endswith(".db"):
            return 1
    return 0


def _apply_existing_session_merge(
    cur: sqlite3.Cursor,
    conn: sqlite3.Connection,
    s_id: str,
    s_row: Dict[str, Any],
    commit: bool,
) -> bool:
    """Checks existing session row; returns True if an early-exit metadata-only update was performed."""
    cur.execute(
        "SELECT remote_synced_at, origin_developer, total_steps, source_kind, "
        "transcript_path, file_size_bytes, end_time, tool_call_count, local_dirty "
        "FROM sessions WHERE session_id = ?",
        (s_id,),
    )
    existing = cur.fetchone()
    if not existing:
        return False

    (
        existing_synced_at, existing_origin, existing_steps, existing_sk,
        existing_tp, existing_file_size, existing_end_time,
        existing_tool_calls, existing_local_dirty,
    ) = existing
    existing_rank = _infer_source_kind_rank(existing_sk, existing_tp)
    incoming_rank = _infer_source_kind_rank(s_row.get("source_kind"), s_row.get("transcript_path"))
    if incoming_rank < existing_rank:
        update_richer_existing_metadata(cur, conn, s_id, s_row, commit)
        return True

    inc_steps = s_row.get("total_steps")
    inc_size = s_row.get("file_size_bytes")
    inc_tool_calls = s_row.get("tool_call_count")
    inc_end_time = s_row.get("end_time")
    norm_existing_end = normalize_utc_iso(existing_end_time) if existing_end_time else None

    grew_or_mutated = (
        (inc_steps is not None and (existing_steps is None or inc_steps > existing_steps))
        or (inc_size is not None and (existing_file_size is None or inc_size > existing_file_size))
        or (inc_tool_calls is not None and (existing_tool_calls is None or inc_tool_calls > existing_tool_calls))
        or (inc_end_time is not None and (norm_existing_end is None or inc_end_time > norm_existing_end))
    )
    if grew_or_mutated:
        s_row["remote_synced_at"] = None
        s_row["local_dirty"] = 1
    elif existing_synced_at and not s_row.get("remote_synced_at"):
        s_row["remote_synced_at"] = existing_synced_at
        if existing_local_dirty is not None:
            s_row["local_dirty"] = existing_local_dirty
    elif existing_local_dirty is not None:
        s_row["local_dirty"] = existing_local_dirty

    if existing_origin and existing_origin != "local":
        s_row["origin_developer"] = existing_origin
    return False


_SESSION_COLS = (
    "session_id", "start_time", "end_time", "duration_seconds", "total_steps",
    "model", "workspace_path", "transcript_path", "file_size_bytes", "has_errors",
    "tool_call_count", "tool_error_count", "intervention_count",
    "origin_developer", "remote_synced_at",
    "origin_machine", "client_surface", "source_kind",
    "model_slug", "model_display_name", "max_context_tokens",
    "total_input_tokens", "total_cache_read_tokens", "total_output_tokens",
    "total_thought_tokens", "peak_context_tokens", "server_seq", "local_dirty",
)
_SESSION_DEFAULTS = {
    "has_errors": 0, "tool_call_count": 0, "tool_error_count": 0,
    "intervention_count": 0, "origin_developer": "local", "local_dirty": 1,
}
_COALESCE_COLS = {
    "origin_machine", "client_surface", "source_kind",
    "model_slug", "model_display_name", "max_context_tokens",
    "total_input_tokens", "total_cache_read_tokens", "total_output_tokens",
    "total_thought_tokens", "peak_context_tokens", "server_seq",
}


def upsert_session_telemetry(
    conn: sqlite3.Connection,
    session_row: Dict[str, Any],
    step_rows: List[Dict[str, Any]],
    tool_rows: List[Dict[str, Any]],
    interv_rows: List[Dict[str, Any]],
    commit: bool = True,
) -> None:
    """Atomically upserts session, steps, tool_calls, and user_interventions via schema.py."""
    cur = conn.cursor()
    s_row = normalize_session_row_timestamps(session_row)
    s_id = s_row["session_id"]

    cur.execute("PRAGMA table_info(sessions)")
    existing_cols = {r[1] for r in cur.fetchall()}
    if "local_dirty" not in existing_cols:
        ensure_sync_columns(conn)

    if _apply_existing_session_merge(cur, conn, s_id, s_row, commit):
        return

    for tbl in ("tool_calls", "user_interventions", "steps"):
        cur.execute(f"DELETE FROM {tbl} WHERE session_id = ?", (s_id,))

    sess_vals = tuple(s_row.get(c, _SESSION_DEFAULTS.get(c)) for c in _SESSION_COLS)
    update_parts = []
    for c in _SESSION_COLS[1:]:
        if c == "model":
            update_parts.append(
                "model=CASE WHEN excluded.model IS NOT NULL AND excluded.model != 'Unknown' "
                "THEN excluded.model ELSE COALESCE(sessions.model, excluded.model) END"
            )
        elif c in _COALESCE_COLS:
            update_parts.append(f"{c}=COALESCE(excluded.{c}, sessions.{c})")
        else:
            update_parts.append(f"{c}=excluded.{c}")
    cur.execute(
        f"INSERT INTO sessions ({', '.join(_SESSION_COLS)}) VALUES ({', '.join(['?'] * len(_SESSION_COLS))}) "
        f"ON CONFLICT(session_id) DO UPDATE SET {', '.join(update_parts)}",
        sess_vals,
    )

    upsert_child_rows(cur, step_rows, tool_rows, interv_rows)
    if commit:
        conn.commit()


def _collect_steps_telemetry(
    session_id: str,
    steps: List[Dict[str, Any]],
) -> Tuple[
    str, Optional[str], Optional[str],
    int, int, int, int, int, int, int,
    str, List[Dict[str, Any]], List[Dict[str, Any]], bool, int,
]:
    """Iterates projected steps to accumulate model, token, tool_call, and intervention records."""
    model_detected = "Unknown"
    model_slug: Optional[str] = None
    model_display_name: Optional[str] = None
    step_in_tot = step_cache_tot = step_out_tot = step_thought_tot = step_max_ctx = step_peak_ctx = cp_peak_ctx = 0
    workspace_detected = ""
    tool_calls_extracted: List[Dict[str, Any]] = []
    interventions_extracted: List[Dict[str, Any]] = []
    has_errors, tool_error_count = False, 0
    res_by_idx = {
        s["int_idx"]: s["res_meta"]
        for s in steps
        if s["int_idx"] is not None and s["res_meta"] is not None
    }
    recent_tool_failed, recent_tool_name, recent_error_snippet = False, "", ""
    last_tool_sig, repeated_tool_count = None, 0

    for i, s in enumerate(steps):
        raw_idx = s["int_idx"]
        s_idx = raw_idx if raw_idx is not None else i
        s_type, source = s["type"], s["source"]

        s_slug, s_disp, s_in, s_cache, s_out, s_thought, s_est, s_mct = s["usage"]
        model_slug = s_slug or model_slug
        model_display_name = s_disp or model_display_name
        step_in_tot += s_in
        step_cache_tot += s_cache
        step_out_tot += s_out
        step_thought_tot += s_thought
        step_max_ctx = max(step_max_ctx, s_mct)
        step_ctx_val = (s_in + s_cache) or s_est
        if s["is_cp_step"]:
            cp_peak_ctx = max(cp_peak_ctx, step_ctx_val)
        else:
            step_peak_ctx = max(step_peak_ctx, step_ctx_val)

        if s["s_model"]:
            model_detected = s["s_model"]
        elif model_detected == "Unknown" and s["s_content_model"]:
            model_detected = s["s_content_model"]

        if not workspace_detected and s["s_workspace"]:
            workspace_detected = s["s_workspace"]

        if s_idx > 0 and (s_type == "USER_INPUT" or source == "USER_EXPLICIT") and s["clean_prompt"]:
            clean_prompt = s["clean_prompt"]
            interventions_extracted.append({
                "session_id": session_id, "step_index": s_idx,
                "created_at": s["created_at_iso"],
                "prompt_text": clean_prompt, "prompt_length": len(clean_prompt),
                "preceding_tool_failed": 1 if recent_tool_failed else 0,
                "preceding_tool_name": recent_tool_name,
                "preceding_error_snippet": recent_error_snippet[:500],
                "intervention_type": classify_intervention(clean_prompt, recent_tool_failed),
            })

        for tool_offset, tool_tuple in enumerate(s["tools"] or ()):
            row, last_tool_sig, repeated_tool_count, had_err, recent_tool_failed, recent_tool_name, recent_error_snippet = (
                extract_tool_call_from_step(
                    session_id, s_idx, tool_offset, tool_tuple, res_by_idx,
                    last_tool_sig, repeated_tool_count, classify_command,
                )
            )
            if had_err:
                has_errors = True
                tool_error_count += 1
            tool_calls_extracted.append(row)

    return (
        model_detected, model_slug, model_display_name,
        step_in_tot, step_cache_tot, step_out_tot, step_thought_tot,
        step_max_ctx, step_peak_ctx, cp_peak_ctx,
        workspace_detected, tool_calls_extracted, interventions_extracted,
        has_errors, tool_error_count,
    )


def extract_session(
    transcript_path: Path,
) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """Extracts session, steps, tool calls, and user interventions from transcript JSONL."""
    session_id = transcript_path.parts[-4] if len(transcript_path.parts) >= 4 else transcript_path.parent.name
    try:
        raw_size = transcript_path.stat().st_size
    except OSError:
        return None

    steps = read_projected_steps(transcript_path)
    if not steps:
        return None

    start_time = steps[0]["created_at_iso"]
    end_time = steps[-1]["created_at_iso"]
    duration_s = calculate_duration(start_time, end_time)

    (
        model_detected, model_slug, model_display_name,
        step_in_tot, step_cache_tot, step_out_tot, step_thought_tot,
        step_max_ctx, step_peak_ctx, cp_peak_ctx,
        workspace_detected, tool_calls_extracted, interventions_extracted,
        has_errors, tool_error_count,
    ) = _collect_steps_telemetry(session_id, steps)

    gen_meta = read_sibling_gen_metadata(find_sibling_conversation_db(transcript_path, session_id))
    (
        model_detected, model_slug, model_display_name, resolved_max_ctx,
        total_in, total_cache, total_out, total_thought, peak_ctx,
    ) = resolve_session_model_and_tokens(
        model_detected, model_slug, model_display_name, gen_meta,
        step_in_tot, step_cache_tot, step_out_tot, step_thought_tot,
        step_max_ctx, step_peak_ctx, cp_peak_ctx,
    )

    step_rows = [
        {
            "session_id": session_id, "step_index": s["raw_step_index"], "step_type": s["type"],
            "source": s["source"], "status": s["status"],
            "created_at": s["created_at_iso"],
            "content_length": s["content_length"],
            "content_snippet": s["content_snippet"],
            "has_thinking": s["has_thinking"], "thinking_length": s["thinking_length"],
            "tool_count": s["tool_count"],
        }
        for s in steps
    ]

    source_kind = "transcript_full" if transcript_path.name == "transcript_full.jsonl" else "transcript"
    session_row = {
        "session_id": session_id, "start_time": start_time, "end_time": end_time,
        "duration_seconds": duration_s, "total_steps": len(steps), "model": model_detected,
        "workspace_path": workspace_detected, "transcript_path": str(transcript_path),
        "file_size_bytes": raw_size, "has_errors": 1 if has_errors else 0,
        "tool_call_count": len(tool_calls_extracted), "tool_error_count": tool_error_count,
        "intervention_count": len(interventions_extracted), "origin_developer": "local", "remote_synced_at": None,
        "origin_machine": resolve_machine_id(workspace_detected or None),
        "client_surface": infer_client_surface(transcript_path),
        "source_kind": source_kind,
        "model_slug": model_slug,
        "model_display_name": model_display_name,
        "max_context_tokens": resolved_max_ctx,
        "total_input_tokens": total_in,
        "total_cache_read_tokens": total_cache,
        "total_output_tokens": total_out,
        "total_thought_tokens": total_thought,
        "peak_context_tokens": peak_ctx,
        "local_dirty": 1,
    }
    return session_row, step_rows, tool_calls_extracted, interventions_extracted


__all__ = [
    "SCHEMA_SQL", "calculate_duration", "classify_command", "classify_intervention",
    "ensure_sync_columns", "ensure_telemetry_schema", "ensure_volume_columns",
    "extract_session", "parse_iso_ts", "upsert_session_telemetry",
]
