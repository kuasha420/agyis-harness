#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Portable JSONL transcript extraction & volume backfill runner (ADR-014).

Graduated from `extract_transcripts` with zero research-lab coupling
so `agyis audit extract` operates cleanly in wheel installs.
"""

from __future__ import annotations

from datetime import timezone
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from harness.telemetry.db import get_db_connection, iter_brain_transcripts
from harness.telemetry.extractor import (
    _infer_source_kind_rank,
    classify_command,
    ensure_telemetry_schema,
    extract_session,
    upsert_session_telemetry,
)
from harness.telemetry.models import parse_iso_ts


def _canon_args_key(ajson: Optional[str], asnip: Optional[str], cmd_line: Optional[str]) -> str:
    raw = ajson or asnip or cmd_line or ""
    if not raw:
        return ""
    try:
        d = json.loads(raw)
        if isinstance(d, dict):
            cleaned = {k: v for k, v in d.items() if k not in ("toolAction", "toolSummary")}
            return json.dumps(cleaned, sort_keys=True, ensure_ascii=False)[:160]
    except (json.JSONDecodeError, ValueError, TypeError):
        pass
    return re.sub(r"\s+", "", str(raw))[:120]


def _match_extracted_pending_rows(
    pending_rows: List[Tuple[Any, ...]],
    extracted_tools: List[Dict[str, Any]],
) -> Dict[int, Dict[str, Any]]:
    """Matches pending DB rows to extracted tools by running strict tiers in the outer loop."""
    prep_pending = [(row, _canon_args_key(row[4], row[5], row[6])) for row in pending_rows]
    prep_ext = [
        (idx, t, _canon_args_key(t.get("arguments_json"), t.get("arguments_snippet"), t.get("command_line")))
        for idx, t in enumerate(extracted_tools)
    ]
    matched_by_id: Dict[int, Dict[str, Any]] = {}
    used_indices: set[int] = set()
    tiers = (
        lambda sidx, ridx, tname, db_c, t, t_c: t.get("step_index") == sidx and ridx is not None and t.get("result_step_index") == ridx and t.get("tool_name") == tname and bool(db_c) and t_c == db_c,
        lambda sidx, ridx, tname, db_c, t, t_c: t.get("step_index") == sidx and ridx is not None and t.get("result_step_index") == ridx and t.get("tool_name") == tname,
        lambda sidx, ridx, tname, db_c, t, t_c: t.get("step_index") == sidx and t.get("tool_name") == tname and bool(db_c) and t_c == db_c,
        lambda sidx, ridx, tname, db_c, t, t_c: t.get("step_index") == sidx and t.get("tool_name") == tname,
    )
    for pred in tiers:
        for db_row, db_canon in prep_pending:
            row_id, sidx, ridx, tname = db_row[0], db_row[1], db_row[2], db_row[3]
            if row_id in matched_by_id:
                continue
            for idx, t, t_canon in prep_ext:
                if idx in used_indices:
                    continue
                if pred(sidx, ridx, tname, db_canon, t, t_canon):
                    used_indices.add(idx)
                    matched_by_id[row_id] = t
                    break
    return matched_by_id


def backfill_tool_volumes(
    db_path: Path,
    verbose: bool = True,
    *,
    extra_extractor: Optional[Callable[[Path], Any]] = None,
) -> Dict[str, int]:
    """Backfills output_length_chars, output_lines, arguments_length_chars, command_category,
    and is_truncated for all existing rows in tool_calls that lack volume data without clobbering parallel calls.
    """
    conn = get_db_connection(db_path, row_factory=False)
    ensure_telemetry_schema(conn)
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM tool_calls WHERE output_length_chars IS NULL")
    unpopulated_count = cur.fetchone()[0]
    if unpopulated_count == 0:
        if verbose:
            print("[✓] All tool calls already have volume metrics populated.")
        conn.close()
        return {"updated_tool_calls": 0, "sessions_processed": 0}

    cur.execute("""
        SELECT DISTINCT s.session_id, s.transcript_path
        FROM sessions s
        JOIN tool_calls t ON s.session_id = t.session_id
        WHERE t.output_length_chars IS NULL
    """)
    target_sessions = cur.fetchall()

    if verbose:
        print(f"[*] Backfilling volume metrics for {unpopulated_count} tool calls across {len(target_sessions)} sessions...")

    total_updated = 0
    sessions_processed = 0
    user_home = str(Path.home())

    for s_id, t_path_str in target_sessions:
        cur.execute(
            """
            SELECT id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, command_line
            FROM tool_calls
            WHERE session_id = ? AND output_length_chars IS NULL
            ORDER BY step_index, id
            """,
            (s_id,),
        )
        pending_rows = cur.fetchall()
        if not pending_rows:
            continue

        extracted_tools: Optional[List[Dict[str, Any]]] = None
        if t_path_str:
            t_path = Path(str(t_path_str).replace("[USER_HOME]", user_home))
            if t_path.is_file():
                if t_path.suffix == ".db":
                    res = extra_extractor(t_path) if extra_extractor is not None else None
                else:
                    res = extract_session(t_path)
                if res:
                    extracted_tools = res[2]

        updates = []
        if extracted_tools is not None:
            matched_map = _match_extracted_pending_rows(pending_rows, extracted_tools)
            for db_row in pending_rows:
                matched = matched_map.get(db_row[0])
                if matched is not None:
                    updates.append((
                        matched.get("output_length_chars", 0),
                        matched.get("output_lines", 0),
                        matched.get("arguments_length_chars", 0),
                        matched.get("command_category"),
                        matched.get("is_truncated", 0),
                        db_row[0],
                    ))
                else:
                    updates.append((0, 0, 0, classify_command(db_row[6]), 0, db_row[0]))
        else:
            for db_row in pending_rows:
                updates.append((0, 0, 0, classify_command(db_row[6]), 0, db_row[0]))

        if updates:
            cur.executemany(
                """
                UPDATE tool_calls
                SET output_length_chars=?, output_lines=?, arguments_length_chars=?, command_category=?, is_truncated=?
                WHERE id=?
                """,
                updates,
            )
            total_updated += len(updates)
            sessions_processed += 1

        if verbose and (sessions_processed % 50 == 0 or sessions_processed == len(target_sessions)):
            conn.commit()
            print(f"  ... processed {sessions_processed}/{len(target_sessions)} sessions ({total_updated} tool calls updated)")

    conn.commit()
    conn.close()
    if verbose:
        print(f"[✓] Backfill complete: updated {total_updated} tool calls across {sessions_processed} sessions.")
    return {"updated_tool_calls": total_updated, "sessions_processed": sessions_processed}


def _preload_existing_sessions(
    conn: Any,
) -> Dict[str, Tuple[Optional[int], int, Optional[float]]]:
    """Preload `{session_id: (file_size_bytes, source_kind_rank, end_time_epoch)}` once."""
    existing: Dict[str, Tuple[Optional[int], int, Optional[float]]] = {}
    cur = conn.cursor()
    for sid, fsize, sk, tp, end_ts in cur.execute(
        "SELECT session_id, file_size_bytes, source_kind, transcript_path, end_time FROM sessions"
    ).fetchall():
        parsed_end = parse_iso_ts(end_ts) if end_ts else None
        if parsed_end is not None and parsed_end.tzinfo is None:
            parsed_end = parsed_end.replace(tzinfo=timezone.utc)
        end_epoch = parsed_end.timestamp() if parsed_end is not None else None
        existing[str(sid)] = (
            int(fsize) if fsize is not None else None,
            _infer_source_kind_rank(sk, tp),
            end_epoch,
        )
    return existing


def _should_skip_unchanged(
    transcript_path: Path,
    existing_sessions: Dict[str, Tuple[Optional[int], int, Optional[float]]],
) -> bool:
    """Return True when transcript matches already-ingested size, rank, and end_time."""
    if not existing_sessions:
        return False
    session_id = transcript_path.parts[-4] if len(transcript_path.parts) >= 4 else transcript_path.parent.name
    entry = existing_sessions.get(session_id)
    if entry is None:
        return False
    ex_size, ex_rank, ex_end_epoch = entry
    if ex_size is None or ex_end_epoch is None:
        return False
    inc_rank = _infer_source_kind_rank(None, str(transcript_path))
    if inc_rank > ex_rank:
        return False
    try:
        st = transcript_path.stat()
    except OSError:
        return False
    return st.st_size == ex_size and st.st_mtime <= ex_end_epoch


def run_jsonl_extract(
    db_path: Path,
    *,
    limit: Optional[int] = None,
    reset: bool = False,
    force: bool = False,
    backfill_volumes: bool = False,
    brain_dir: Optional[Path] = None,
    verbose: bool = True,
) -> int:
    """Extracts JSONL transcripts into `db_path` (or backfills volume metrics) without pipeline coupling."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if reset and db_path.exists():
        db_path.unlink()

    conn = get_db_connection(db_path, row_factory=False)
    ensure_telemetry_schema(conn)
    conn.commit()

    if backfill_volumes:
        conn.close()
        backfill_tool_volumes(db_path, verbose=verbose)
        return 0

    existing_sessions = _preload_existing_sessions(conn) if (not reset and not force) else {}

    transcript_paths = [
        p
        for _, p, _, _ in sorted(iter_brain_transcripts(brain_dir=brain_dir), key=lambda item: item[2], reverse=True)
    ]

    if limit:
        transcript_paths = transcript_paths[:limit]

    if verbose:
        print(f"[*] Found {len(transcript_paths)} session transcripts to harvest.")
    t0 = time.time()

    total_sessions = 0
    skipped_unchanged = 0
    total_steps = 0
    total_tools = 0
    total_interventions = 0
    total_tool_errors = 0

    try:
        for i, p in enumerate(transcript_paths, 1):
            if existing_sessions and _should_skip_unchanged(p, existing_sessions):
                skipped_unchanged += 1
                continue
            res = extract_session(p)
            if not res:
                continue
            session_row, step_rows, tool_rows, interv_rows = res
            upsert_session_telemetry(conn, session_row, step_rows, tool_rows, interv_rows, commit=False)

            total_sessions += 1
            total_steps += len(step_rows)
            total_tools += len(tool_rows)
            total_interventions += len(interv_rows)
            total_tool_errors += session_row["tool_error_count"]

            if verbose and (i % 50 == 0 or i == len(transcript_paths)):
                conn.commit()
                print(
                    f"  [{i}/{len(transcript_paths)}] Ingested {total_sessions} sessions, "
                    f"{total_steps} steps, {total_tools} tool calls..."
                )

        conn.commit()
    finally:
        conn.close()

    if verbose:
        dt = time.time() - t0
        print("=" * 70)
        print(" 🚀 JSONL HARVEST COMPLETE")
        print("=" * 70)
        print(f"Database:             {db_path}")
        print(f"Ingestion Duration:   {dt:.2f}s")
        print(f"Sessions Harvested:   {total_sessions}")
        if skipped_unchanged:
            print(f"Sessions Skipped:     {skipped_unchanged} (unchanged)")
        print(f"Steps Stored:         {total_steps}")
        print(f"Tool Calls Stored:    {total_tools}")
        print(f"Tool Errors Flagged:  {total_tool_errors}")
        print(f"Interventions Mined:  {total_interventions}")
        print("=" * 70)
    return 0
