# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Continuous Watch, Incremental Harvest & Sync Daemon (ADR-030).
Uses canonical schema.py/extractor.py upserts, bounded backoff, and atomic health status.
"""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import gc
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from harness.telemetry import config
from harness.telemetry.db import (
    compute_telemetry_lag,
    get_db_connection,
    iter_brain_transcripts,
    load_ignored_empty_transcripts,
    record_ignored_empty_transcripts_batch,
)
from harness.telemetry.extractor import ensure_telemetry_schema, extract_session, upsert_session_telemetry
from harness.telemetry.sync.pull import pull_remote_sessions as _pull_remote_sessions
from harness.telemetry.sync.push import push_local_sessions as _push_local_sessions
from harness.utils.state import get_state_dir

_ORIG_GET_STATE_DIR = get_state_dir
_SYNC_STATUS_FILENAME = "telemetry_sync_status.json"
_MAX_MTIME_CACHE = 10_000
_MAX_RECENT_ERRORS = 5
_MAX_SESSION_ERRORS = 20
DEFAULT_PULL_INTERVAL_SEC = 60.0


def _utc_now_iso() -> str:
    from harness.utils.state import utc_now_iso

    return utc_now_iso()


def _trim_process_memory() -> None:
    """Reclaims Python cyclic garbage and returns unused heap pages to OS on Linux."""
    gc.collect()
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass


def _seed_mtime_cache(
    conn: sqlite3.Connection,
    mtime_cache: Dict[str, Tuple[float, int]],
    db_path: Optional[Path] = None,
) -> None:
    """Pre-seeds mtime_cache from indexed sessions and ignored zero-step transcripts."""
    cur = conn.cursor()
    cur.execute(
        "SELECT transcript_path, file_size_bytes FROM sessions "
        "WHERE transcript_path IS NOT NULL AND file_size_bytes IS NOT NULL "
        "AND COALESCE(total_steps, 0) > 0 "
        "ORDER BY COALESCE(end_time, start_time) DESC LIMIT ?",
        (_MAX_MTIME_CACHE,),
    )
    rows = cur.fetchall()
    for tp_str, db_size in reversed(rows):
        if not tp_str or tp_str.startswith("$") or not isinstance(db_size, int) or db_size <= 0:
            continue
        try:
            st = os.stat(tp_str)
        except OSError:
            continue
        if st.st_size == db_size:
            mtime_cache.pop(tp_str, None)
            mtime_cache[tp_str] = (st.st_mtime, st.st_size)
            if len(mtime_cache) > _MAX_MTIME_CACHE:
                mtime_cache.pop(next(iter(mtime_cache)), None)

    if db_path is not None:
        for tp_str, (mtime, size) in load_ignored_empty_transcripts(db_path).items():
            try:
                st = os.stat(tp_str)
            except OSError:
                continue
            if st.st_mtime == mtime and st.st_size == size:
                mtime_cache.pop(tp_str, None)
                mtime_cache[tp_str] = (mtime, size)
                if len(mtime_cache) > _MAX_MTIME_CACHE:
                    mtime_cache.pop(next(iter(mtime_cache)), None)


def _default_fallback_state_dir() -> Path:
    """Returns the canonical /tmp state directory used when PLUGIN_DATA is unset."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(f"/tmp/agyis_harness_state_{uid}")


def _candidate_sync_status_dirs(state_dir: Optional[Union[str, Path]] = None) -> List[Path]:
    """Returns deduplicated state dirs to probe for telemetry_sync_status.json.

    When an explicit ``state_dir`` is passed, ``AGYIS_HARNESS_STATE_DIR`` is set,
    or ``get_state_dir`` is monkeypatched, only that single directory is returned
    to preserve strict hermetic test isolation. Otherwise (including when
    ``PLUGIN_DATA`` is set), both ``get_state_dir()`` and the fallback
    ``/tmp/agyis_harness_state_<uid>`` directory are probed.
    """
    if state_dir is not None:
        return [Path(state_dir)]
    if (os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip():
        return [Path(get_state_dir())]
    if get_state_dir is not _ORIG_GET_STATE_DIR:
        return [Path(get_state_dir())]

    candidates = [Path(get_state_dir()), _default_fallback_state_dir()]
    deduped: List[Path] = []
    seen: set[Path] = set()
    for cand in candidates:
        try:
            key = cand.resolve()
        except OSError:
            key = Path(os.path.abspath(str(cand)))
        if key not in seen:
            seen.add(key)
            deduped.append(cand)
    return deduped


def _parse_status_timestamp(data: Dict[str, Any]) -> Optional[float]:
    """Extracts the primary UTC epoch timestamp from a sync status payload, if present."""
    for key in ("updated_at", "last_harvest_at", "last_success_at", "started_at"):
        raw = data.get(key)
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if not text:
            continue
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


def _read_status_file(path: Path) -> Optional[Tuple[Tuple[float, int, float], Dict[str, Any]]]:
    """Reads and scores a single sync status JSON file, returning None if missing or invalid."""
    try:
        if not path.is_file():
            return None
        mtime = path.stat().st_mtime
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict) or not data:
        return None
    parsed_ts = _parse_status_timestamp(data)
    score = (parsed_ts, 1, mtime) if parsed_ts is not None else (mtime, 0, mtime)
    return score, data


def get_sync_status_path(state_dir: Optional[Union[str, Path]] = None) -> Path:
    """Returns path to the atomic daemon health status JSON file."""
    return (Path(state_dir) if state_dir is not None else get_state_dir()) / _SYNC_STATUS_FILENAME


def read_sync_status(state_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Reads latest daemon health status JSON, returning empty dict if unavailable."""
    best_score: Optional[Tuple[float, int, float]] = None
    best_data: Dict[str, Any] = {}
    for candidate_dir in _candidate_sync_status_dirs(state_dir=state_dir):
        loaded = _read_status_file(candidate_dir / _SYNC_STATUS_FILENAME)
        if loaded is None:
            continue
        score, data = loaded
        if best_score is None or score > best_score:
            best_score = score
            best_data = data
    return best_data


def _write_sync_status(payload: Dict[str, Any], state_dir: Optional[Path] = None) -> None:
    import harness

    path = get_sync_status_path(state_dir=state_dir)
    enriched = dict(payload)
    enriched.setdefault("daemon_version", getattr(harness, "__version__", "unknown"))
    enriched.setdefault("pid", os.getpid())
    enriched.setdefault("started_at", enriched.get("updated_at") or _utc_now_iso())
    try:
        from harness.utils.state import atomic_write_json

        atomic_write_json(path, enriched, indent=2)
    except OSError as exc:
        sys.stderr.write(f"[agyis-sync] Failed writing sync status {path}: {exc}\n")

def harvest_local_transcripts(
    db_path: Path, mtime_cache: Dict[str, Tuple[float, int]],
    brain_dir: Optional[Path] = None, error_sink: Optional[List[str]] = None,
) -> int:
    """Incrementally ingests local transcripts into SQLite using canonical schema upserts."""
    modified = sorted(
        ((p, str(p), m, s) for _, p, m, s in iter_brain_transcripts(brain_dir) if mtime_cache.get(str(p)) != (m, s)),
        key=lambda item: item[2],
    )
    if not modified:
        return 0
    conn, stored = get_db_connection(db_path, row_factory=False), 0
    ignored_to_record: Dict[str, Tuple[float, int]] = {}
    ignored_to_clear: List[str] = []
    try:
        ensure_telemetry_schema(conn)
        for p, p_str, mtime, size in modified:
            try:
                res = extract_session(p)
                if not res:
                    if p.is_file():
                        mtime_cache.pop(p_str, None)
                        mtime_cache[p_str] = (mtime, size)
                        if len(mtime_cache) > _MAX_MTIME_CACHE:
                            mtime_cache.pop(next(iter(mtime_cache)), None)
                        ignored_to_record[p_str] = (mtime, size)
                    continue
                upsert_session_telemetry(conn, *res, commit=True)
                del res
                ignored_to_clear.append(p_str)
                mtime_cache.pop(p_str, None)
                mtime_cache[p_str] = (mtime, size)
                if len(mtime_cache) > _MAX_MTIME_CACHE:
                    mtime_cache.pop(next(iter(mtime_cache)), None)
                stored += 1
            except FileNotFoundError:
                mtime_cache.pop(p_str, None)
                continue
            except Exception as exc:
                conn.rollback()
                sys.stderr.write(f"[agyis-sync] Harvest failed for {p}: {exc}\n")
                if error_sink is not None:
                    cid_lbl = p.parts[-4] if len(p.parts) >= 4 else p.parent.name
                    error_sink.append(f"{cid_lbl}: {exc}")
    finally:
        if ignored_to_record or ignored_to_clear:
            record_ignored_empty_transcripts_batch(
                db_path,
                updates=ignored_to_record,
                removals=ignored_to_clear,
            )
        conn.close()
        if stored > 0 or len(modified) >= 5:
            _trim_process_memory()
    return stored

def _format_sync_error(prefix: str, exc: BaseException) -> str:
    """Formats network/sync exceptions into a clean single-line error message."""
    reason = getattr(exc, "reason", None)
    raw = " ".join(str(exc).split())
    lower = raw.lower()
    is_dns = (
        isinstance(exc, socket.gaierror)
        or isinstance(reason, socket.gaierror)
        or "temporary failure in name resolution" in lower
        or "name or service not known" in lower
        or "nodename nor servname" in lower
    )
    if is_dns:
        detail_obj = reason if isinstance(reason, socket.gaierror) else exc
        detail = " ".join(str(detail_obj).split()) or "DNS lookup failed"
        return f"{prefix}: DNS resolution error ({detail})"
    return f"{prefix}: {raw}"


def _record_config_error(exc: BaseException, error_sink: Optional[List[str]]) -> None:
    msg = f"Config parse error: {exc}"
    sys.stderr.write(f"[agyis-sync] {msg}\n")
    if error_sink is not None and msg not in error_sink:
        error_sink.append(msg)


def _resolve_iteration_config(
    pull_in_watch: bool,
    endpoint: Optional[str],
    token: Optional[str],
    error_sink: Optional[List[str]] = None,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Reloads telemetry config per iteration when caller omitted endpoint/token/pull."""
    iter_pull = bool(pull_in_watch)
    iter_endpoint = endpoint
    iter_token = token
    try:
        iter_cfg = config.load_config()
        if not iter_pull:
            iter_pull = bool(iter_cfg.get("sync_pull_in_watch", False))
    except (ValueError, OSError) as exc:
        _record_config_error(exc, error_sink)
    if iter_endpoint is None:
        try:
            iter_endpoint = config.get_sync_endpoint()
        except (ValueError, OSError) as exc:
            _record_config_error(exc, error_sink)
            iter_endpoint = None
    if iter_token is None:
        try:
            iter_token = config.get_auth_token()
        except (ValueError, OSError) as exc:
            _record_config_error(exc, error_sink)
            iter_token = None
    return iter_pull, iter_endpoint, iter_token


def _compute_pull_every_n(interval_sec: float, pull_interval_sec: float) -> int:
    """Computes watch tick cadence between periodic pulls (at least 1)."""
    base_iv = max(0.0, float(interval_sec))
    pull_iv = max(0.0, float(pull_interval_sec))
    if base_iv <= 0.0 or pull_iv <= 0.0:
        return 1
    return max(1, round(pull_iv / base_iv))


def watch_and_sync(
    interval_sec: float = 5.0, db_path: Optional[Union[str, Path]] = None,
    endpoint: Optional[str] = None, token: Optional[str] = None,
    run_once: bool = False, max_iterations: Optional[int] = None,
    stop_event: Optional[threading.Event] = None,
    on_iteration: Optional[Callable[[int, Dict[str, Any]], None]] = None,
    brain_dir: Optional[Path] = None, max_backoff_sec: float = 300.0, state_dir: Optional[Path] = None,
    pull_in_watch: bool = False, include_self: bool = False,
    developer: Optional[str] = None, machine: Optional[str] = None,
    pull_interval_sec: float = DEFAULT_PULL_INTERVAL_SEC,
) -> Dict[str, Any]:
    """Continuously harvests local transcripts and pushes (and optionally pulls) deltas with backoff."""
    target_db = config.resolve_db_path(db_path, must_exist=False)
    pull_every_n = _compute_pull_every_n(interval_sec, pull_interval_sec)
    last_pull_iteration: Optional[int] = None

    mtime_cache: Dict[str, Tuple[float, int]] = {}
    errors: List[str] = []
    iterations = total_pushed = total_pulled = total_harvested = consecutive_failures = 0
    started_at = _utc_now_iso()
    last_success_at = last_harvest_at = last_error = None
    try:
        conn = get_db_connection(target_db, row_factory=False)
        try:
            ensure_telemetry_schema(conn)
            _seed_mtime_cache(conn, mtime_cache, db_path=target_db)
        finally:
            conn.close()
    except Exception as init_exc:
        last_error = f"Schema init failed: {init_exc}"
        sys.stderr.write(f"[agyis-sync] {last_error}\n")
        errors.append(last_error)

    try:
        while True:
            iterations += 1
            iter_errors: List[str] = []
            harvested = pushed = pulled = 0
            push_unconfigured = False
            effective_pull, iter_endpoint, iter_token = _resolve_iteration_config(
                pull_in_watch, endpoint, token, error_sink=iter_errors
            )
            try:
                harvested = harvest_local_transcripts(target_db, mtime_cache, brain_dir=brain_dir, error_sink=iter_errors)
                total_harvested += harvested
                if harvested > 0:
                    last_harvest_at = _utc_now_iso()
            except Exception as h_exc:
                msg = _format_sync_error(f"Harvest iteration {iterations} error", h_exc)
                sys.stderr.write(f"[agyis-sync] {msg}\n")
                iter_errors.append(msg)
            try:
                sync_pkg = sys.modules.get("harness.telemetry.sync")
                push_fn = getattr(sync_pkg, "push_local_sessions", _push_local_sessions)
                push_res = push_fn(endpoint=iter_endpoint, token=iter_token, db_path=target_db)
                if isinstance(push_res, dict):
                    pushed = int(push_res.get("sessions_pushed") or 0)
                    total_pushed += pushed
            except ValueError:
                push_unconfigured = True
            except Exception as p_exc:
                msg = _format_sync_error(f"Push iteration {iterations} error", p_exc)
                sys.stderr.write(f"[agyis-sync] {msg}\n")
                iter_errors.append(msg)

            should_pull = effective_pull and (
                last_pull_iteration is None
                or (iterations - last_pull_iteration) >= pull_every_n
            )
            if should_pull:
                last_pull_iteration = iterations
                try:
                    sync_pkg = sys.modules.get("harness.telemetry.sync")
                    pull_fn = getattr(sync_pkg, "pull_remote_sessions", _pull_remote_sessions)
                    pull_res = pull_fn(
                        endpoint=iter_endpoint, token=iter_token, db_path=target_db,
                        include_self=include_self, developer=developer, machine=machine,
                    )
                    if isinstance(pull_res, dict):
                        pulled = int(pull_res.get("sessions_pulled") or 0)
                        total_pulled += pulled
                except ValueError:
                    push_unconfigured = True
                except Exception as pl_exc:
                    msg = _format_sync_error(f"Pull iteration {iterations} error", pl_exc)
                    sys.stderr.write(f"[agyis-sync] {msg}\n")
                    iter_errors.append(msg)

            now_iso, base_iv = _utc_now_iso(), max(0.0, float(interval_sec))
            if iter_errors:
                consecutive_failures += 1
                last_error, errors = iter_errors[-1], (errors + iter_errors)[-_MAX_SESSION_ERRORS:]
                sleep_sec = min(max_backoff_sec, max(base_iv, 0.5) * (2 ** min(consecutive_failures, 6)))
                status_str = "error" if (harvested == 0 and not push_unconfigured) else "degraded"
            else:
                consecutive_failures, last_success_at, sleep_sec, status_str = 0, now_iso, base_iv, "ok"

            backoff_val = sleep_sec if consecutive_failures > 0 else 0.0
            payload = {
                "iteration": iterations, "sessions_harvested": harvested, "sessions_pushed": pushed,
                "sessions_pulled": pulled,
                "harvest_errors": len(iter_errors), "push_unconfigured": push_unconfigured,
                "consecutive_failures": consecutive_failures, "backoff_sec": backoff_val,
            }
            _write_sync_status({
                "status": status_str, "started_at": started_at, "updated_at": now_iso,
                "last_success_at": last_success_at,
                "last_harvest_at": last_harvest_at or last_success_at, "last_harvested_sessions": harvested,
                "sessions_pulled": pulled,
                "harvest_errors": len(iter_errors), "consecutive_failures": consecutive_failures,
                "backoff_sec": backoff_val, "last_error": last_error, "recent_errors": errors[-_MAX_RECENT_ERRORS:],
            }, state_dir=state_dir)
            if on_iteration is not None:
                on_iteration(iterations, payload)
            if run_once or (max_iterations is not None and iterations >= max_iterations):
                break
            if stop_event is not None:
                if stop_event.is_set() or stop_event.wait(timeout=sleep_sec):
                    break
            elif sleep_sec > 0:
                time.sleep(sleep_sec)
    except KeyboardInterrupt:
        pass
    return {
        "status": "completed", "iterations": iterations, "total_sessions_pushed": total_pushed,
        "total_sessions_pulled": total_pulled, "total_sessions_harvested": total_harvested,
        "consecutive_failures": consecutive_failures, "errors": errors,
    }


__all__ = [
    "compute_telemetry_lag", "get_sync_status_path", "harvest_local_transcripts",
    "read_sync_status", "watch_and_sync",
]
