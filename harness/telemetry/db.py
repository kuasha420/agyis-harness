# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Centralized SQLite database connection factory for PSL Telemetry (ADR-014, ADR-030).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

_logger = logging.getLogger(__name__)


from harness.utils.sqlite import get_db_connection
from harness.utils.state import atomic_write_json

MAX_IGNORED_EMPTY_TRANSCRIPTS = 10_000


def prune_historical_tool_arguments(
    db_target: Union[str, Path, sqlite3.Connection],
    days: int = 90,
    dry_run: bool = False,
    reference_time: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compacts historical telemetry by pruning raw argument strings for old sessions (Issue #56).

    Prunes verbose arguments_json and arguments_snippet for tool calls belonging to sessions
    completed older than <days> ago, preserving session totals, tool names, error statuses,
    execution timestamps, and aggregate character counters. Executes VACUUM post-pruning
    to reclaim physical disk space.

    Parameters:
        db_target: Path to SQLite database file or active sqlite3.Connection
        days: Historical days retention threshold (default: 90)
        dry_run: If True, previews row and byte counts without modifying DB
        reference_time: Optional anchor datetime for deterministic time comparisons (default: now UTC)

    Returns:
        Dictionary summarizing pruning and disk compaction statistics.
    """
    if reference_time is None:
        reference_time = datetime.now(timezone.utc)
    elif reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=timezone.utc)

    cutoff_dt = reference_time - timedelta(days=days)
    cutoff_iso = cutoff_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    is_conn = isinstance(db_target, sqlite3.Connection)
    is_memory = False
    size_before_bytes = 0
    path_str = ""

    if is_conn:
        conn = db_target
    else:
        path_str = str(db_target)
        is_memory = path_str == ":memory:"
        if not is_memory and Path(path_str).exists():
            size_before_bytes = os.path.getsize(path_str)
        conn = get_db_connection(db_target, row_factory=False)

    try:
        cur = conn.cursor()

        # Check for sessions and tool_calls tables
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('sessions', 'tool_calls')")
        existing_tables = {row[0] for row in cur.fetchall()}
        if "sessions" not in existing_tables or "tool_calls" not in existing_tables:
            return {
                "dry_run": dry_run,
                "days": days,
                "cutoff_iso": cutoff_iso,
                "sessions_affected": 0,
                "rows_affected": 0,
                "bytes_pruned": 0,
                "size_before_bytes": size_before_bytes,
                "size_after_bytes": size_before_bytes,
                "disk_bytes_reclaimed": 0,
                "vacuum_executed": False,
            }

        cur.execute("PRAGMA table_info(tool_calls)")
        tc_cols = {row[1] for row in cur.fetchall()}
        has_args_json = "arguments_json" in tc_cols
        has_args_snippet = "arguments_snippet" in tc_cols

        if not has_args_json and not has_args_snippet:
            return {
                "dry_run": dry_run,
                "days": days,
                "cutoff_iso": cutoff_iso,
                "sessions_affected": 0,
                "rows_affected": 0,
                "bytes_pruned": 0,
                "size_before_bytes": size_before_bytes,
                "size_after_bytes": size_before_bytes,
                "disk_bytes_reclaimed": 0,
                "vacuum_executed": False,
            }

        # Build column clauses dynamically
        clause_parts = []
        len_parts = []
        update_clause_parts = []
        if has_args_json:
            clause_parts.append("tc.arguments_json IS NOT NULL")
            update_clause_parts.append("arguments_json IS NOT NULL")
            len_parts.append("LENGTH(COALESCE(tc.arguments_json, ''))")
        if has_args_snippet:
            clause_parts.append("tc.arguments_snippet IS NOT NULL")
            update_clause_parts.append("arguments_snippet IS NOT NULL")
            len_parts.append("LENGTH(COALESCE(tc.arguments_snippet, ''))")

        where_cond = " OR ".join(clause_parts)
        update_where_cond = " OR ".join(update_clause_parts)
        sum_expr = " + ".join(len_parts)

        stats_sql = f"""
            SELECT
                COUNT(DISTINCT tc.session_id) AS sessions_count,
                COUNT(tc.id) AS rows_count,
                COALESCE(SUM({sum_expr}), 0) AS bytes_pruned
            FROM tool_calls tc
            JOIN sessions s ON tc.session_id = s.session_id
            WHERE datetime(COALESCE(s.end_time, s.start_time)) < datetime(?)
              AND ({where_cond})
        """
        cur.execute(stats_sql, (cutoff_iso,))
        stats = cur.fetchone()
        sessions_affected = stats[0] or 0
        rows_affected = stats[1] or 0
        bytes_pruned = stats[2] or 0

        vacuum_executed = False
        if not dry_run and rows_affected > 0:
            set_parts = []
            if has_args_json:
                set_parts.append("arguments_json = NULL")
            if has_args_snippet:
                set_parts.append("arguments_snippet = NULL")
            set_sql = ", ".join(set_parts)

            update_sql = f"""
                UPDATE tool_calls
                SET {set_sql}
                WHERE ({update_where_cond})
                  AND session_id IN (
                      SELECT session_id FROM sessions
                      WHERE datetime(COALESCE(end_time, start_time)) < datetime(?)
                  )
            """
            cur.execute(update_sql, (cutoff_iso,))
            conn.commit()


            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            vacuum_executed = True

    finally:
        if not is_conn:
            conn.close()

    size_after_bytes = size_before_bytes
    if not is_conn and not is_memory and Path(path_str).exists():
        size_after_bytes = os.path.getsize(path_str)

    disk_bytes_reclaimed = max(0, size_before_bytes - size_after_bytes) if not dry_run else 0

    return {
        "dry_run": dry_run,
        "days": days,
        "cutoff_iso": cutoff_iso,
        "sessions_affected": sessions_affected,
        "rows_affected": rows_affected,
        "bytes_pruned": bytes_pruned,
        "size_before_bytes": size_before_bytes,
        "size_after_bytes": size_after_bytes,
        "disk_bytes_reclaimed": disk_bytes_reclaimed,
        "vacuum_executed": vacuum_executed,
    }


def iter_brain_transcripts(brain_dir: Optional[Path] = None) -> List[Tuple[str, Path, float, int]]:
    """Returns non-empty (session_id, transcript_path, mtime, size) tuples from brain storage."""
    from harness.utils.context import get_brain_dir_candidates

    targets: List[Path] = get_brain_dir_candidates(brain_dir)
    found_by_id: Dict[str, Tuple[str, Path, float, int]] = {}
    for target in targets:
        if not target.is_dir():
            continue
        for entry in target.iterdir():
            if not entry.is_dir():
                continue
            t_full = entry / ".system_generated" / "logs" / "transcript_full.jsonl"
            t_compact = entry / ".system_generated" / "logs" / "transcript.jsonl"
            t_path = t_full if t_full.is_file() else t_compact
            try:
                st = t_path.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            prev = found_by_id.get(entry.name)
            if prev is None:
                found_by_id[entry.name] = (entry.name, t_path, st.st_mtime, st.st_size)
            else:
                prev_full = prev[1].name == "transcript_full.jsonl"
                curr_full = t_path.name == "transcript_full.jsonl"
                if (curr_full and not prev_full) or (curr_full == prev_full and st.st_size > prev[3]):
                    found_by_id[entry.name] = (entry.name, t_path, st.st_mtime, st.st_size)
    return list(found_by_id.values())


def get_sync_watermark(
    conn: sqlite3.Connection,
    scope_key: str,
) -> Optional[Tuple[Optional[str], int]]:
    """Reads (last_synced_at, last_server_seq) for scope_key from sync_watermarks."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_watermarks'")
    if not cur.fetchone():
        return None
    cur.execute(
        "SELECT last_synced_at, COALESCE(last_server_seq, 0) FROM sync_watermarks WHERE scope_key = ?",
        (scope_key,),
    )
    row = cur.fetchone()
    if not row:
        return None
    return row[0], int(row[1] or 0)


def set_sync_watermark(
    conn: sqlite3.Connection,
    scope_key: str,
    last_synced_at: Optional[str],
    last_server_seq: int = 0,
    updated_at: Optional[str] = None,
    commit: bool = True,
) -> None:
    """Atomically and monotonically upserts a per-scope sync watermark entry."""
    from harness.telemetry.models import normalize_utc_iso

    norm_synced = normalize_utc_iso(last_synced_at)
    ts_now = normalize_utc_iso(updated_at) or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(scope_key) DO UPDATE SET
            last_synced_at = CASE
                WHEN excluded.last_synced_at IS NOT NULL
                     AND (sync_watermarks.last_synced_at IS NULL OR excluded.last_synced_at > sync_watermarks.last_synced_at)
                THEN excluded.last_synced_at
                ELSE sync_watermarks.last_synced_at
            END,
            last_server_seq = CASE
                WHEN excluded.last_server_seq > COALESCE(sync_watermarks.last_server_seq, 0)
                THEN excluded.last_server_seq
                ELSE COALESCE(sync_watermarks.last_server_seq, 0)
            END,
            updated_at = excluded.updated_at
        """,
        (scope_key, norm_synced, int(last_server_seq or 0), ts_now),
    )
    if commit:
        conn.commit()


def get_ignored_empty_transcripts_path(db_path: Path) -> Path:
    """Returns path to the bounded cache of non-0-byte transcripts with zero projected steps."""
    return Path(db_path).parent / ".ignored_empty_transcripts"


def load_ignored_empty_transcripts(db_path: Path) -> Dict[str, Tuple[float, int]]:
    """Loads bounded cache of (mtime, size) signatures for zero-step transcripts."""
    cache_path = get_ignored_empty_transcripts_path(db_path)
    if not cache_path.is_file():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Tuple[float, int]] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, (list, tuple)) and len(v) == 2:
            try:
                out[k] = (float(v[0]), int(v[1]))
            except (TypeError, ValueError):
                continue
        if len(out) >= MAX_IGNORED_EMPTY_TRANSCRIPTS:
            break
    return out


def _read_ignored_empty_entries(cache_path: Path) -> Dict[str, List[Any]]:
    """Reads raw .ignored_empty_transcripts JSON entries, logging OSError on disk failures."""
    if not cache_path.is_file():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
    except OSError as exc:
        _logger.warning("Failed reading ignored-empty cache %s: %s", cache_path, exc)
        return {}
    except (json.JSONDecodeError, ValueError, TypeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    entries: Dict[str, List[Any]] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, (list, tuple)) and len(v) == 2:
            try:
                entries[k] = [float(v[0]), int(v[1])]
            except (TypeError, ValueError):
                continue
    return entries


def record_ignored_empty_transcripts_batch(
    db_path: Path,
    updates: Optional[Dict[Union[str, Path], Tuple[float, int]]] = None,
    removals: Optional[Iterable[Union[str, Path]]] = None,
) -> bool:
    """Atomically applies batched updates/removals to .ignored_empty_transcripts with OSError logging."""
    upd_items = [(str(k), [float(v[0]), int(v[1])]) for k, v in (updates or {}).items()]
    rem_keys = [str(r) for r in (removals or ())]
    if not upd_items and not rem_keys:
        return False

    cache_path = get_ignored_empty_transcripts_path(db_path)
    if not upd_items and not cache_path.is_file():
        return False

    entries = _read_ignored_empty_entries(cache_path)
    changed = False
    for rk in rem_keys:
        if rk in entries:
            entries.pop(rk, None)
            changed = True
    for key, val in upd_items:
        if entries.get(key) != val:
            changed = True
        entries.pop(key, None)
        entries[key] = val

    if not changed:
        return False

    while len(entries) > MAX_IGNORED_EMPTY_TRANSCRIPTS:
        entries.pop(next(iter(entries)), None)
    try:
        atomic_write_json(cache_path, entries, indent=2)
        return True
    except OSError as exc:
        _logger.warning("Failed writing ignored-empty cache %s: %s", cache_path, exc)
        return False


def record_ignored_empty_transcript(
    db_path: Path,
    transcript_path: Union[str, Path],
    mtime: float,
    size: int,
) -> None:
    """Records a non-0-byte transcript yielding 0 projected steps with bounded eviction."""
    record_ignored_empty_transcripts_batch(
        db_path,
        updates={str(transcript_path): (float(mtime), int(size))},
    )


def clear_ignored_empty_transcript(db_path: Path, transcript_path: Union[str, Path]) -> None:
    """Removes a transcript from the zero-step ignored cache once it yields steps."""
    record_ignored_empty_transcripts_batch(db_path, removals=(str(transcript_path),))


def compute_telemetry_lag(
    db_path: Optional[Union[str, Path]] = None,
    brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Computes fast O(N) lag between on-disk transcripts and indexed telemetry sessions."""
    from harness.telemetry import config

    transcripts = iter_brain_transcripts(brain_dir)
    res: Dict[str, Any] = {
        "total_transcripts": len(transcripts),
        "indexed_sessions": 0,
        "unsynced_local": 0,
        "stale_local": 0,
        "latest_transcript_mtime": max((t[2] for t in transcripts), default=None),
        "last_db_end_time": None,
    }
    target_db = config.resolve_db_path(db_path, must_exist=False)
    if not transcripts:
        return res
    ignored_empty = load_ignored_empty_transcripts(target_db)
    if not target_db.is_file():
        res["unsynced_local"] = sum(
            1 for _, t_path, mtime, size in transcripts
            if ignored_empty.get(str(t_path)) != (mtime, size)
        )
        return res
    try:
        conn = get_db_connection(target_db, timeout=2.0, row_factory=False, read_only=True)
        try:
            cur = conn.cursor()
            cur.execute("SELECT session_id, COALESCE(file_size_bytes, 0) FROM sessions")
            recorded = {r[0]: int(r[1]) for r in cur.fetchall() if r[0]}
            cur.execute("SELECT MAX(end_time) FROM sessions")
            row = cur.fetchone()
            res["last_db_end_time"] = row[0] if row else None
            res["indexed_sessions"] = len(recorded)
        finally:
            conn.close()
    except sqlite3.Error:
        return res
    for s_id, t_path, mtime, size in transcripts:
        rec = recorded.get(s_id)
        if rec is None:
            if ignored_empty.get(str(t_path)) == (mtime, size):
                continue
            res["unsynced_local"] += 1
        elif size > rec:
            res["stale_local"] += 1
    return res

