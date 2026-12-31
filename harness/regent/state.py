# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Atomic state, bounded [REGENT-V1] steering ledger, and quota cache persistence (ADR-037)."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional

from harness.utils.state import (
    atomic_write_json,
    get_state_dir,
    sanitize_conv_id,
    utc_now_iso,
)

REGENT_STATE_SUBDIR = "regent"
MAX_LEDGER_ENTRIES = 64
DEFAULT_QUOTA_CACHE_TTL_S = 180.0
MAX_WATCH_LIST = 16

_QUOTA_CACHE_FILE = "quota_cache.json"
_LEDGER_STATUS_COUNTERS = {
    "sent": "steers_sent",
    "acked": "steers_acked",
    "resolved": "steers_resolved",
    "ignored": "steers_ignored",
}


def resolve_regent_state_dir(state_dir: Optional[Path] = None) -> Path:
    """Return the Regent state directory (<state_dir>/regent), creating it if needed."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    target = base / REGENT_STATE_SUBDIR
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return target


def _default_metrics() -> Dict[str, Any]:
    return {
        "mode": None,
        "ticks_total": 0,
        "ticks_silent": 0,
        "steers_sent": 0,
        "steers_acked": 0,
        "steers_resolved": 0,
        "steers_ignored": 0,
        "false_stalls_disproved": 0,
        "regent_input_tokens": 0,
        "regent_cache_read_tokens": 0,
        "regent_output_tokens": 0,
        "self_successions": 0,
        "started_at": None,
        "retired_at": None,
    }


def _default_ledger(safe_cid: str) -> Dict[str, Any]:
    return {
        "schema_version": 1,
        "target_cid": safe_cid,
        "entries": [],
        "metrics": _default_metrics(),
    }


def _read_json_dict(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _state_path(target_cid: str, state_dir: Optional[Path]) -> Path:
    safe_cid = sanitize_conv_id(target_cid)
    return resolve_regent_state_dir(state_dir) / f"{safe_cid}.state.json"


def _ledger_path(target_cid: str, state_dir: Optional[Path]) -> Path:
    safe_cid = sanitize_conv_id(target_cid)
    return resolve_regent_state_dir(state_dir) / f"{safe_cid}.ledger.json"


def load_regent_state(
    target_cid: str,
    *,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Load persisted Regent governor state for target_cid, returning {} if missing/corrupt."""
    data = _read_json_dict(_state_path(target_cid, state_dir))
    return data if data is not None else {}


def save_regent_state(
    target_cid: str,
    state: Dict[str, Any],
    *,
    state_dir: Optional[Path] = None,
) -> Path:
    """Atomically persist Regent governor state for target_cid."""
    safe_cid = sanitize_conv_id(target_cid)
    path = _state_path(safe_cid, state_dir)
    payload = dict(state)
    payload.setdefault("target_cid", safe_cid)
    payload["updated_at"] = utc_now_iso()
    atomic_write_json(path, payload, indent=2, trailing_newline=True)
    return path


def load_regent_ledger(
    target_cid: str,
    *,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Load [REGENT-V1] steering ledger and A/B telemetry metrics for target_cid."""
    safe_cid = sanitize_conv_id(target_cid)
    data = _read_json_dict(_ledger_path(safe_cid, state_dir))
    if data is None:
        return _default_ledger(safe_cid)
    metrics = _default_metrics()
    if isinstance(data.get("metrics"), dict):
        metrics.update(data["metrics"])
    entries = data.get("entries")
    return {
        "schema_version": int(data.get("schema_version", 1)),
        "target_cid": str(data.get("target_cid", safe_cid)),
        "entries": list(entries) if isinstance(entries, list) else [],
        "metrics": metrics,
    }


def save_regent_ledger(
    target_cid: str,
    ledger: Dict[str, Any],
    *,
    state_dir: Optional[Path] = None,
) -> Path:
    """Atomically persist [REGENT-V1] steering ledger for target_cid."""
    safe_cid = sanitize_conv_id(target_cid)
    path = _ledger_path(safe_cid, state_dir)
    atomic_write_json(path, ledger, indent=2, trailing_newline=True)
    return path


def append_ledger_entry(
    target_cid: str,
    entry: Dict[str, Any],
    *,
    state_dir: Optional[Path] = None,
    max_entries: int = MAX_LEDGER_ENTRIES,
) -> Dict[str, Any]:
    """Append an entry to the bounded [REGENT-V1] steering ledger ring and persist it."""
    ledger = load_regent_ledger(target_cid, state_dir=state_dir)
    item = dict(entry)
    item.setdefault("timestamp", utc_now_iso())
    cap = max(1, int(max_entries))
    entries = list(ledger["entries"])
    entries.append(item)
    if len(entries) > cap:
        entries = entries[-cap:]
    ledger["entries"] = entries

    metrics = ledger["metrics"]
    if metrics.get("started_at") is None:
        metrics["started_at"] = item["timestamp"]
    status = str(item.get("status") or "").strip().lower()
    counter_key = _LEDGER_STATUS_COUNTERS.get(status)
    if counter_key:
        metrics[counter_key] = int(metrics.get(counter_key, 0)) + 1

    save_regent_ledger(target_cid, ledger, state_dir=state_dir)
    return ledger


def update_ledger_metrics(
    target_cid: str,
    *,
    mode: Optional[str] = None,
    tick_delta: int = 0,
    silent_delta: int = 0,
    false_stalls_delta: int = 0,
    input_tokens: int = 0,
    cache_read_tokens: int = 0,
    output_tokens: int = 0,
    self_succession_delta: int = 0,
    retired: bool = False,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Update A/B telemetry metrics on target_cid's Regent ledger and persist atomically."""
    ledger = load_regent_ledger(target_cid, state_dir=state_dir)
    metrics = ledger["metrics"]
    now_iso = utc_now_iso()
    if metrics.get("started_at") is None:
        metrics["started_at"] = now_iso
    if mode is not None:
        metrics["mode"] = mode
    metrics["ticks_total"] = int(metrics.get("ticks_total", 0)) + int(tick_delta)
    metrics["ticks_silent"] = int(metrics.get("ticks_silent", 0)) + int(silent_delta)
    metrics["false_stalls_disproved"] = int(metrics.get("false_stalls_disproved", 0)) + int(false_stalls_delta)
    metrics["regent_input_tokens"] = int(metrics.get("regent_input_tokens", 0)) + int(input_tokens)
    metrics["regent_cache_read_tokens"] = int(metrics.get("regent_cache_read_tokens", 0)) + int(cache_read_tokens)
    metrics["regent_output_tokens"] = int(metrics.get("regent_output_tokens", 0)) + int(output_tokens)
    metrics["self_successions"] = int(metrics.get("self_successions", 0)) + int(self_succession_delta)
    if retired:
        metrics["retired_at"] = now_iso
    save_regent_ledger(target_cid, ledger, state_dir=state_dir)
    return ledger


def list_regent_watches(
    *,
    state_dir: Optional[Path] = None,
    include_retired: bool = False,
    limit: int = MAX_WATCH_LIST,
) -> List[Dict[str, Any]]:
    """List persisted Regent watch states ordered newest-first, capped at limit."""
    regent_dir = resolve_regent_state_dir(state_dir)
    if not regent_dir.is_dir():
        return []
    watches: List[Dict[str, Any]] = []
    for path in regent_dir.glob("*.state.json"):
        state = _read_json_dict(path)
        if state is None:
            continue
        cid = str(state.get("target_cid") or path.name[: -len(".state.json")])
        ledger = load_regent_ledger(cid, state_dir=state_dir)
        metrics = ledger["metrics"]
        is_retired = bool(
            state.get("retired")
            or state.get("retired_at")
            or str(state.get("status") or "").lower() == "retired"
            or metrics.get("retired_at")
        )
        if is_retired and not include_retired:
            continue
        watches.append(
            {
                "target_cid": cid,
                "state": state,
                "metrics": metrics,
                "retired": is_retired,
                "updated_at": str(state.get("updated_at") or ""),
            }
        )
    watches.sort(key=lambda item: (item["updated_at"], item["target_cid"]), reverse=True)
    return watches[: max(0, int(limit))]


def load_quota_cache(
    *,
    state_dir: Optional[Path] = None,
    ttl_s: float = DEFAULT_QUOTA_CACHE_TTL_S,
    now_ts: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Load cached quota snapshot if present and strictly within ttl_s."""
    cache_path = resolve_regent_state_dir(state_dir) / _QUOTA_CACHE_FILE
    payload = _read_json_dict(cache_path)
    if payload is None:
        return None
    cached_at = payload.get("cached_at")
    data = payload.get("data")
    if isinstance(cached_at, bool) or not isinstance(cached_at, (int, float)):
        return None
    if not isinstance(data, dict):
        return None
    now = time.time() if now_ts is None else float(now_ts)
    if (now - float(cached_at)) > float(ttl_s):
        return None
    return dict(data)


def save_quota_cache(
    data: Dict[str, Any],
    *,
    state_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Path:
    """Atomically save a quota snapshot into the Regent state directory."""
    cache_path = resolve_regent_state_dir(state_dir) / _QUOTA_CACHE_FILE
    now = time.time() if now_ts is None else float(now_ts)
    atomic_write_json(
        cache_path,
        {"cached_at": now, "data": dict(data)},
        indent=2,
        trailing_newline=True,
    )
    return cache_path


__all__ = [
    "DEFAULT_QUOTA_CACHE_TTL_S",
    "MAX_LEDGER_ENTRIES",
    "MAX_WATCH_LIST",
    "REGENT_STATE_SUBDIR",
    "append_ledger_entry",
    "list_regent_watches",
    "load_quota_cache",
    "load_regent_ledger",
    "load_regent_state",
    "resolve_regent_state_dir",
    "save_quota_cache",
    "save_regent_ledger",
    "save_regent_state",
    "update_ledger_metrics",
]
