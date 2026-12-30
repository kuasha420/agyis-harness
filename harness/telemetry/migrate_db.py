# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Lossless, idempotent SQLite telemetry database unification & split-brain discovery.

Consolidates divergent legacy/plugin/repo-local `telemetry.db` files into the
single canonical XDG database (`~/.local/share/agyis/telemetry.db`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from harness.telemetry.config import REPO_ROOT, resolve_db_path
from harness.telemetry.integrity import deduplicate_telemetry_db, repair_database_integrity
from harness.telemetry.integrity_dedup import compute_canonical_args_hash
from harness.telemetry.models import normalize_utc_iso
from harness.telemetry.schema import init_db

_SESSION_TS_COLS = ("start_time", "end_time", "remote_synced_at")
_STEP_TS_COLS = ("created_at",)
_TOOL_CALL_TS_COLS = ("started_at", "completed_at")

_MAX_NUMERIC_SESSION_COLS = frozenset({
    "total_steps", "tool_call_count", "tool_error_count", "intervention_count",
    "quota_429_count", "file_size_bytes", "duration_seconds", "max_context_tokens",
    "total_input_tokens", "total_cache_read_tokens", "total_output_tokens",
    "total_thought_tokens", "peak_context_tokens", "has_errors",
    "is_subagent", "nesting_depth", "server_seq",
})

_METADATA_SESSION_COLS = frozenset({
    "model", "workspace_path", "workspace_slug", "transcript_path", "origin_machine",
    "client_surface", "source_kind", "model_slug", "model_display_name",
    "parent_conversation_id",
})


def _is_same_file(a: Path, b: Path) -> bool:
    """Returns True if both paths refer to the same resolved file or inode."""
    try:
        if a.resolve() == b.resolve():
            return True
    except OSError:
        pass
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return False


def discover_split_brain_dbs(
    canonical_path: Optional[Union[str, Path]] = None,
    repo_roots: Optional[Sequence[Union[str, Path]]] = None,
) -> List[Path]:
    """Finds divergent non-symlink telemetry.db files alongside the canonical XDG DB.

    Checks:
    - ~/.gemini/config/plugins/agyis-harness/data/telemetry.db
    - ~/Dev/agyis-harness/data/telemetry.db
    - REPO_ROOT / 'data' / 'telemetry.db'
    - Any additional repo_roots supplied by the caller.
    """
    canonical = (
        Path(canonical_path).expanduser().resolve()
        if canonical_path is not None
        else resolve_db_path(must_exist=False)
    )
    home = Path.home()
    candidates: List[Path] = [
        home / ".gemini" / "config" / "plugins" / "agyis-harness" / "data" / "telemetry.db",
        home / "Dev" / "agyis-harness" / "data" / "telemetry.db",
        REPO_ROOT / "data" / "telemetry.db",
    ]
    if repo_roots:
        for root in repo_roots:
            candidates.append(Path(root).expanduser() / "data" / "telemetry.db")

    found: List[Path] = []
    seen_resolved: List[Path] = []

    for cand in candidates:
        try:
            if not cand.exists() or not cand.is_file():
                continue
        except OSError:
            continue

        # Symlinks that point directly to the canonical DB are unified, not split-brain.
        if _is_same_file(cand, canonical):
            continue

        # Deduplicate duplicate references to the exact same physical file.
        if any(_is_same_file(cand, prev) for prev in seen_resolved):
            continue

        seen_resolved.append(cand.resolve())
        found.append(cand.resolve())

    return sorted(found, key=str)


def _open_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000;")
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _backup_sqlite_db(target: Path) -> Path:
    """Creates a WAL-safe online SQLite backup of target next to target."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = target.with_name(f"{target.name}.bak.{ts}")
    counter = 1
    while backup_path.exists():
        backup_path = target.with_name(f"{target.name}.bak.{ts}.{counter}")
        counter += 1

    src = sqlite3.connect(str(target), timeout=30.0)
    dst = sqlite3.connect(str(backup_path), timeout=30.0)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return backup_path


def _normalize_row_timestamps(row: Dict[str, Any], ts_cols: Sequence[str]) -> Dict[str, Any]:
    """Returns a copy of row with non-null timestamp columns normalized to UTC ISO-8601."""
    out = dict(row)
    for col in ts_cols:
        if col in out and out[col] is not None:
            out[col] = normalize_utc_iso(out[col])
    return out


def _merge_session_row(
    existing: Dict[str, Any],
    incoming: Dict[str, Any],
    common_cols: Sequence[str],
) -> Tuple[Dict[str, Any], bool]:
    """Computes a lossless merged session row dict and whether any field changed."""
    merged = dict(existing)
    changed = False
    counts_increased = False

    for col in common_cols:
        if col == "session_id" or col == "local_dirty":
            continue
        ev = existing.get(col)
        iv = incoming.get(col)

        if col in _MAX_NUMERIC_SESSION_COLS:
            if iv is not None:
                if ev is None or iv > ev:
                    merged[col] = iv
                    changed = True
                    if col in ("total_steps", "tool_call_count", "tool_error_count", "intervention_count"):
                        counts_increased = True
        elif col in _SESSION_TS_COLS:
            ev_norm = normalize_utc_iso(ev) if ev is not None else None
            iv_norm = normalize_utc_iso(iv) if iv is not None else None
            if ev is not None and ev_norm != ev:
                merged[col] = ev_norm
                changed = True
            prefer_incoming = (
                (str(iv_norm) < str(ev_norm)) if col == "start_time" else (str(iv_norm) > str(ev_norm))
            ) if (iv_norm and ev_norm) else bool(iv_norm)
            if prefer_incoming:
                merged[col] = iv_norm
                changed = True
        elif col == "origin_developer":
            # Preserve 'local' ownership so local sessions stay eligible for push/backfill.
            if iv and (not ev or (isinstance(ev, str) and not ev.strip())):
                merged[col] = iv
                changed = True
            elif ev == "remote" and iv == "local":
                merged[col] = "local"
                changed = True
        elif col in _METADATA_SESSION_COLS:
            if (ev is None or (isinstance(ev, str) and not ev.strip())) and iv is not None:
                if not (isinstance(iv, str) and not iv.strip()):
                    merged[col] = iv
                    changed = True
        else:
            if ev is None and iv is not None:
                merged[col] = iv
                changed = True

    if "local_dirty" in common_cols:
        ev_dirty = int(existing.get("local_dirty") or 0)
        iv_dirty = int(incoming.get("local_dirty") or 0)
        new_dirty = 1 if (ev_dirty == 1 or iv_dirty == 1 or counts_increased) else 0
        if new_dirty != ev_dirty:
            merged["local_dirty"] = new_dirty
            changed = True

    return merged, changed


def _merge_sessions_table(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    *,
    dry_run: bool,
) -> Tuple[int, int]:
    if not _table_exists(src, "sessions"):
        return 0, 0

    src_cols = _table_columns(src, "sessions")
    tgt_cols = _table_columns(tgt, "sessions")
    common_cols = [c for c in src_cols if c in tgt_cols]
    if "session_id" not in common_cols:
        return 0, 0

    tgt_map: Dict[str, Dict[str, Any]] = {}
    if _table_exists(tgt, "sessions"):
        col_sql = ", ".join(common_cols)
        for row in tgt.execute(f"SELECT {col_sql} FROM sessions"):
            tgt_map[str(row[0])] = dict(zip(common_cols, row))

    inserted = 0
    updated = 0
    col_sql = ", ".join(common_cols)
    placeholders = ", ".join("?" for _ in common_cols)
    update_cols = [c for c in common_cols if c != "session_id"]
    update_sql = (
        f"UPDATE sessions SET {', '.join(f'{c} = ?' for c in update_cols)} WHERE session_id = ?"
        if update_cols
        else None
    )

    for srow in src.execute(f"SELECT {col_sql} FROM sessions"):
        incoming = _normalize_row_timestamps(dict(zip(common_cols, srow)), _SESSION_TS_COLS)
        sid = str(incoming["session_id"])
        existing = tgt_map.get(sid)
        if existing is None:
            inserted += 1
            tgt_map[sid] = incoming
            if not dry_run:
                tgt.execute(
                    f"INSERT OR IGNORE INTO sessions ({col_sql}) VALUES ({placeholders})",
                    [incoming[c] for c in common_cols],
                )
        else:
            merged, changed = _merge_session_row(existing, incoming, common_cols)
            if changed:
                updated += 1
                tgt_map[sid] = merged
                if not dry_run and update_sql:
                    tgt.execute(update_sql, [merged[c] for c in update_cols] + [sid])

    return inserted, updated


def _merge_steps_or_interventions(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    table: str,
    *,
    dry_run: bool,
) -> int:
    if not _table_exists(src, table):
        return 0
    src_cols = [c for c in _table_columns(src, table) if c != "id"]
    tgt_cols = [c for c in _table_columns(tgt, table) if c != "id"]
    common_cols = [c for c in src_cols if c in tgt_cols]
    if "session_id" not in common_cols or "step_index" not in common_cols:
        return 0

    col_sql = ", ".join(common_cols)
    if dry_run:
        existing_keys = set()
        if _table_exists(tgt, table):
            for r in tgt.execute(f"SELECT session_id, step_index FROM {table}"):
                existing_keys.add((r[0], r[1]))
        sid_idx = common_cols.index("session_id")
        step_idx = common_cols.index("step_index")
        count = 0
        for row in src.execute(f"SELECT {col_sql} FROM {table}"):
            key = (row[sid_idx], row[step_idx])
            if key not in existing_keys:
                existing_keys.add(key)
                count += 1
        return count

    placeholders = ", ".join("?" for _ in common_cols)
    sql = f"INSERT OR IGNORE INTO {table} ({col_sql}) VALUES ({placeholders})"
    ts_indices = [common_cols.index(c) for c in _STEP_TS_COLS if c in common_cols]
    inserted = 0
    cur = tgt.cursor()
    for row in src.execute(f"SELECT {col_sql} FROM {table}"):
        if ts_indices:
            vals = list(row)
            for idx in ts_indices:
                if vals[idx] is not None:
                    vals[idx] = normalize_utc_iso(vals[idx])
            cur.execute(sql, tuple(vals))
        else:
            cur.execute(sql, tuple(row))
        if cur.rowcount == 1:
            inserted += 1
    return inserted


def _merge_tool_calls(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    *,
    dry_run: bool,
) -> int:
    if not _table_exists(src, "tool_calls"):
        return 0

    src_cols = [c for c in _table_columns(src, "tool_calls") if c != "id"]
    tgt_cols = [c for c in _table_columns(tgt, "tool_calls") if c != "id"]
    common_cols = [c for c in src_cols if c in tgt_cols]
    has_hash_in_src = "canonical_args_hash" in src_cols
    has_hash_in_tgt = "canonical_args_hash" in tgt_cols
    if not {"session_id", "step_index", "tool_name"}.issubset(common_cols):
        return 0

    insert_cols = list(common_cols)
    if has_hash_in_tgt and "canonical_args_hash" not in insert_cols:
        insert_cols.append("canonical_args_hash")

    src_select_cols = list(common_cols)
    for extra in ("arguments_json", "arguments_snippet"):
        if extra in src_cols and extra not in src_select_cols:
            src_select_cols.append(extra)

    sel_sql = ", ".join(src_select_cols)
    if dry_run:
        existing_keys = set()
        if _table_exists(tgt, "tool_calls"):
            tgt_hash_expr = "COALESCE(canonical_args_hash, '')" if has_hash_in_tgt else "''"
            tgt_ajson = "arguments_json" if "arguments_json" in tgt_cols else "NULL"
            tgt_asnip = "arguments_snippet" if "arguments_snippet" in tgt_cols else "NULL"
            for r in tgt.execute(
                f"SELECT session_id, step_index, tool_name, COALESCE(result_step_index, -1), "
                f"{tgt_hash_expr}, {tgt_ajson}, {tgt_asnip} FROM tool_calls"
            ):
                th = r[4] or compute_canonical_args_hash(r[5], r[6])
                existing_keys.add((r[0], r[1], r[2], r[3], th))
        count = 0
        for row in src.execute(f"SELECT {sel_sql} FROM tool_calls"):
            d = dict(zip(src_select_cols, row))
            h = d.get("canonical_args_hash") or ""
            if not h:
                h = compute_canonical_args_hash(d.get("arguments_json"), d.get("arguments_snippet"))
            rs = d.get("result_step_index")
            key = (d.get("session_id"), d.get("step_index"), d.get("tool_name"), -1 if rs is None else rs, h)
            if key not in existing_keys:
                existing_keys.add(key)
                count += 1
        return count

    col_sql = ", ".join(insert_cols)
    placeholders = ", ".join("?" for _ in insert_cols)
    sql = f"INSERT OR IGNORE INTO tool_calls ({col_sql}) VALUES ({placeholders})"
    inserted = 0
    cur = tgt.cursor()
    for row in src.execute(f"SELECT {sel_sql} FROM tool_calls"):
        d = _normalize_row_timestamps(dict(zip(src_select_cols, row)), _TOOL_CALL_TS_COLS)
        if has_hash_in_tgt:
            h = d.get("canonical_args_hash") if has_hash_in_src else ""
            if not h:
                h = compute_canonical_args_hash(d.get("arguments_json"), d.get("arguments_snippet"))
            d["canonical_args_hash"] = h
        cur.execute(sql, [d.get(c) for c in insert_cols])
        if cur.rowcount == 1:
            inserted += 1
    return inserted


def _merge_sync_watermarks(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    *,
    dry_run: bool,
) -> int:
    """Conservatively merges sync_watermarks (MIN seq/synced_at) so no deltas are skipped."""
    if not _table_exists(src, "sync_watermarks"):
        return 0

    tgt_map: Dict[str, Tuple[Optional[str], int, Optional[str]]] = {}
    if _table_exists(tgt, "sync_watermarks"):
        for r in tgt.execute(
            "SELECT scope_key, last_synced_at, COALESCE(last_server_seq, 0), updated_at FROM sync_watermarks"
        ):
            tgt_map[str(r[0])] = (r[1], int(r[2] or 0), r[3])

    merged_count = 0
    for r in src.execute(
        "SELECT scope_key, last_synced_at, COALESCE(last_server_seq, 0), updated_at FROM sync_watermarks"
    ):
        scope_key = str(r[0])
        s_synced = normalize_utc_iso(r[1]) if r[1] is not None else None
        s_seq = int(r[2] or 0)
        s_updated = normalize_utc_iso(r[3]) if r[3] is not None else None

        if scope_key not in tgt_map:
            merged_count += 1
            tgt_map[scope_key] = (s_synced, s_seq, s_updated)
            if not dry_run:
                tgt.execute(
                    "INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (scope_key, s_synced, s_seq, s_updated),
                )
        else:
            t_synced, t_seq, t_updated = tgt_map[scope_key]
            t_synced_norm = normalize_utc_iso(t_synced) if t_synced is not None else None
            t_updated_norm = normalize_utc_iso(t_updated) if t_updated is not None else None
            # Conservative merge: take MIN watermark so deltas are never skipped.
            new_seq = min(t_seq, s_seq)
            if t_synced_norm and s_synced:
                new_synced = min(str(t_synced_norm), str(s_synced))
            else:
                new_synced = None
            if t_updated_norm and s_updated:
                new_updated = max(str(t_updated_norm), str(s_updated))
            else:
                new_updated = t_updated_norm or s_updated

            if (new_seq, new_synced, new_updated) != (t_seq, t_synced, t_updated):
                merged_count += 1
                tgt_map[scope_key] = (new_synced, new_seq, new_updated)
                if not dry_run:
                    tgt.execute(
                        "UPDATE sync_watermarks SET last_synced_at = ?, last_server_seq = ?, updated_at = ? "
                        "WHERE scope_key = ?",
                        (new_synced, new_seq, new_updated, scope_key),
                    )
    return merged_count


def _run_post_merge_repair(target: Path) -> Dict[str, Any]:
    """Runs post-merge tool_calls deduplication and full integrity reconciliation."""
    dedup = deduplicate_telemetry_db(target, dry_run=False)
    repair = repair_database_integrity(target, dry_run=False)
    dedup_rec = dedup.get("reconcile") or {}
    actions = repair.get("actions") or {}
    ts_norm = actions.get("timestamps_normalized") or {}
    audit_after = repair.get("audit_after") or {}
    dup_after = audit_after.get("duplicate_tool_calls") or {}
    non_utc_after = audit_after.get("non_utc_timestamps") or {}
    mismatches_after = audit_after.get("counter_mismatches") or {}
    counter_mismatch_total = sum(
        int(mismatches_after.get(k, 0) or 0)
        for k in ("tool_call_count", "tool_error_count", "intervention_count", "total_steps", "has_errors")
    )
    healthy = bool(audit_after.get("healthy", False))
    return {
        "executed": True,
        "status": "HEALTHY" if healthy else "NEEDS_REPAIR",
        "healthy": healthy,
        "tool_calls_deduplicated": int(dedup.get("rows_dropped", 0) or 0),
        "error_snippets_cleaned": int(dedup.get("error_snippets_cleaned", 0) or 0),
        "timestamps_normalized": sum(int(v or 0) for v in ts_norm.values()),
        "sessions_reconciled": max(
            int(dedup_rec.get("sessions_counters_updated", 0) or 0),
            int(actions.get("sessions_counters_updated", 0) or 0),
        ),
        "sessions_metadata_enriched": max(
            int(dedup_rec.get("sessions_metadata_enriched", 0) or 0),
            int(actions.get("sessions_metadata_enriched", 0) or 0),
        ),
        "remaining_duplicates": int(dup_after.get("total", 0) or 0),
        "remaining_counter_mismatches": counter_mismatch_total,
        "remaining_non_utc_timestamps": int(non_utc_after.get("total", 0) or 0),
    }


def _merge_source_into_target(
    src_path: Path,
    tgt: sqlite3.Connection,
    report: Dict[str, Any],
    *,
    dry_run: bool,
) -> None:
    """Merges one read-only source DB into tgt and accumulates row deltas into report."""
    src = _open_readonly(src_path)
    try:
        s_ins, s_upd = _merge_sessions_table(src, tgt, dry_run=dry_run)
        report["sessions_inserted"] += s_ins
        report["sessions_updated"] += s_upd
        report["steps_inserted"] += _merge_steps_or_interventions(src, tgt, "steps", dry_run=dry_run)
        report["tool_calls_inserted"] += _merge_tool_calls(src, tgt, dry_run=dry_run)
        report["interventions_inserted"] += _merge_steps_or_interventions(
            src, tgt, "user_interventions", dry_run=dry_run
        )
        report["watermarks_merged"] += _merge_sync_watermarks(src, tgt, dry_run=dry_run)
        if not dry_run:
            tgt.commit()
    finally:
        src.close()


def merge_telemetry_dbs(
    source_paths: Sequence[Union[str, Path]],
    target_path: Optional[Union[str, Path]] = None,
    *,
    dry_run: bool = False,
    backup: bool = True,
    delete_sources: bool = False,
    auto_repair: bool = True,
) -> Dict[str, Any]:
    """Performs a lossless, idempotent merge of source SQLite telemetry DBs into target_path."""
    target = (
        Path(target_path).expanduser().resolve()
        if target_path is not None
        else resolve_db_path(must_exist=False)
    )

    valid_sources: List[Path] = []
    seen: List[Path] = []
    for raw in source_paths:
        p = Path(raw).expanduser().resolve()
        if not p.is_file() or _is_same_file(p, target) or any(_is_same_file(p, prev) for prev in seen):
            continue
        seen.append(p)
        valid_sources.append(p)

    report: Dict[str, Any] = {
        "target": str(target),
        "sources": [str(p) for p in valid_sources],
        "dry_run": dry_run,
        "auto_repair": bool(auto_repair),
        "backup_path": None,
        "sessions_inserted": 0,
        "sessions_updated": 0,
        "steps_inserted": 0,
        "tool_calls_inserted": 0,
        "interventions_inserted": 0,
        "watermarks_merged": 0,
        "deleted_sources": [],
        "repair": None,
    }

    if not valid_sources:
        return report

    if dry_run:
        tgt = _open_readonly(target) if target.is_file() else sqlite3.connect(":memory:")
        tgt.row_factory = sqlite3.Row
        try:
            for src_path in valid_sources:
                _merge_source_into_target(src_path, tgt, report, dry_run=True)
        finally:
            tgt.close()
        return report

    target.parent.mkdir(parents=True, exist_ok=True)
    if backup and target.is_file():
        report["backup_path"] = str(_backup_sqlite_db(target))

    tgt = sqlite3.connect(str(target), timeout=30.0)
    try:
        tgt.execute("PRAGMA journal_mode=WAL;")
        tgt.execute("PRAGMA busy_timeout=30000;")
        init_db(tgt)
        for src_path in valid_sources:
            _merge_source_into_target(src_path, tgt, report, dry_run=False)
    finally:
        tgt.close()

    if auto_repair and target.is_file():
        report["repair"] = _run_post_merge_repair(target)

    if delete_sources:
        for src_path in valid_sources:
            for sidecar in (src_path, Path(f"{src_path}-wal"), Path(f"{src_path}-shm")):
                try:
                    if sidecar.exists():
                        sidecar.unlink()
                        if sidecar == src_path:
                            report["deleted_sources"].append(str(src_path))
                except OSError:
                    pass

    return report


migrate_telemetry_dbs = merge_telemetry_dbs


def check_telemetry_db_split_brain(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Detects divergent non-symlink telemetry.db copies alongside the canonical XDG DB."""
    canonical = resolve_db_path(must_exist=False)
    roots = [workspace_root] if workspace_root else None
    divergent = discover_split_brain_dbs(canonical_path=canonical, repo_roots=roots)
    if divergent:
        paths_str = ", ".join(str(p) for p in divergent)
        return {
            "status": "WARNING",
            "canonical_path": str(canonical),
            "divergent_dbs": [str(p) for p in divergent],
            "details": f"{len(divergent)} divergent telemetry.db copy(ies) found: {paths_str}",
            "remediation": "Run 'python3 -m harness.telemetry.migrate_db' to merge into canonical XDG DB.",
        }
    return {
        "status": "OK",
        "canonical_path": str(canonical),
        "divergent_dbs": [],
        "details": f"Single canonical DB ({canonical})",
    }


def check_telemetry_hub_capabilities(
    endpoint: Optional[str] = None,
    timeout: float = 2.0,
    *,
    allow_network: bool = True,
) -> Dict[str, Any]:
    """Optional fast check that configured remote telemetry hub exposes schema_version >= 2 and server_seq_cursor."""
    if not allow_network and endpoint is None:
        return {"status": "SKIPPED", "details": "Skipped network probe in doctor fast path"}

    import urllib.error
    import urllib.request

    from harness.telemetry.config import DEFAULT_CONFIG, get_auth_token, get_sync_endpoint
    from harness.telemetry.sync.client import get_darwin_ssl_context

    if endpoint is None:
        env_ep = os.environ.get("AGYIS_SYNC_ENDPOINT", "").strip()
        if os.environ.get("AGYIS_HARNESS_STATE_DIR") and not env_ep:
            return {"status": "SKIPPED", "details": "Skipped in hermetic state dir without explicit endpoint"}
        try:
            eff_ep = get_sync_endpoint()
        except ValueError as exc:
            return {"status": "INFO", "details": f"Invalid telemetry config: {exc}"}
        default_ep = str(DEFAULT_CONFIG.get("endpoint", "http://localhost:8000")).rstrip("/")
        if eff_ep.rstrip("/") == default_ep and not env_ep and not get_auth_token():
            return {"status": "SKIPPED", "details": "No remote telemetry hub configured"}
    else:
        eff_ep = endpoint.strip()

    health_url = f"{eff_ep.rstrip('/')}/api/v1/health"
    req = urllib.request.Request(health_url, headers={"Accept": "application/json"})
    ctx = get_darwin_ssl_context()
    urlopen_kwargs: Dict[str, Any] = {"timeout": timeout}
    if ctx is not None:
        urlopen_kwargs["context"] = ctx
    try:
        with urllib.request.urlopen(req, **urlopen_kwargs) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        return {
            "status": "INFO",
            "endpoint": eff_ep,
            "details": f"Hub health unreachable ({eff_ep}): {exc}",
        }

    if not isinstance(payload, dict):
        return {
            "status": "WARNING",
            "endpoint": eff_ep,
            "details": f"Hub /api/v1/health returned non-object payload ({eff_ep})",
            "remediation": "Upgrade telemetry hub to schema_version >= 2 with server_seq_cursor support.",
        }

    raw_caps = payload.get("capabilities")
    if isinstance(raw_caps, dict):
        caps_has_cursor = bool(raw_caps.get("server_seq_cursor"))
    elif isinstance(raw_caps, (list, tuple, set)):
        caps_has_cursor = "server_seq_cursor" in raw_caps
    else:
        caps_has_cursor = False
    raw_ver = payload.get("schema_version")
    try:
        schema_ver = int(raw_ver) if raw_ver is not None else 0
    except (TypeError, ValueError):
        schema_ver = 0
    has_cursor = bool(payload.get("server_seq_cursor") or caps_has_cursor)

    missing: List[str] = []
    if schema_ver < 2:
        missing.append(f"schema_version>=2 (got {raw_ver!r})")
    if not has_cursor:
        missing.append("server_seq_cursor")

    if missing:
        return {
            "status": "WARNING",
            "endpoint": eff_ep,
            "schema_version": schema_ver,
            "server_seq_cursor": has_cursor,
            "details": f"Hub {eff_ep} missing capability(ies): {', '.join(missing)}",
            "remediation": "Upgrade telemetry hub server to support schema_version >= 2 and server_seq_cursor.",
        }

    return {
        "status": "OK",
        "endpoint": eff_ep,
        "schema_version": schema_ver,
        "server_seq_cursor": True,
        "details": f"Hub {eff_ep} ready (schema_version={schema_ver}, server_seq_cursor=true)",
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Merge divergent split-brain telemetry.db files into the canonical XDG DB."
    )
    parser.add_argument("--target", type=Path, default=None, help="Canonical target telemetry.db path.")
    parser.add_argument("--source", action="append", type=Path, default=None, help="Explicit source DB path (repeatable).")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying target or creating backups.")
    parser.add_argument("--no-backup", action="store_true", help="Skip creating a pre-merge SQLite backup of target.")
    parser.add_argument("--delete-sources", action="store_true", help="Delete merged source DB files after commit.")
    parser.add_argument("--no-repair", action="store_true", help="Skip post-merge deduplication and integrity reconciliation.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    args = parser.parse_args(argv)

    target = Path(args.target).expanduser().resolve() if args.target else resolve_db_path(must_exist=False)
    sources = list(args.source) if args.source else discover_split_brain_dbs(canonical_path=target)

    report = merge_telemetry_dbs(
        sources,
        target,
        dry_run=bool(args.dry_run),
        backup=not bool(args.no_backup),
        delete_sources=bool(args.delete_sources),
        auto_repair=not bool(args.no_repair),
    )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        mode = "DRY-RUN" if report["dry_run"] else "MERGED"
        print(f"[{mode}] target={report['target']}")
        if not report["sources"]:
            print("  No split-brain telemetry.db files found.")
        else:
            print(f"  sources: {', '.join(report['sources'])}")
            if report["backup_path"]:
                print(f"  backup:  {report['backup_path']}")
            print(
                f"  sessions: +{report['sessions_inserted']} / ~{report['sessions_updated']} | "
                f"steps: +{report['steps_inserted']} | "
                f"tool_calls: +{report['tool_calls_inserted']} | "
                f"interventions: +{report['interventions_inserted']} | "
                f"watermarks: {report['watermarks_merged']}"
            )
            repair = report.get("repair")
            if isinstance(repair, dict) and repair.get("executed"):
                print(
                    f"  integrity: {repair['status']} | "
                    f"dedup: -{repair['tool_calls_deduplicated']} | "
                    f"ts_norm: {repair['timestamps_normalized']} | "
                    f"reconciled: {repair['sessions_reconciled']}"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
