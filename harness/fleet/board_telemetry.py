# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Relay telemetry persistence mixin for `FleetBoardDB` (`harness/fleet/board_telemetry.py`).

Extracted sibling mixin matching `board_waiter.py` so `board_db.py` stays well
below its 700-line budget and `FleetBoardDB` stays within the AFF method cap.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Sequence

from harness.fleet.board_mentions import parse_post
from harness.fleet.board_views import _hydrate_message, _safe_json_loads
from harness.utils.sqlite import get_db_connection
from harness.utils.state import utc_now_iso


def _connect_rw(db_path: Path) -> sqlite3.Connection:
    return get_db_connection(db_path, wal_mode=True)


def _safe_float_or_none(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class _FleetBoardTelemetryMixin:
    """Relay telemetry persistence mixin for `fleet_messages`."""

    db_path: Path

    def record_relay_telemetry(
        self,
        fleet_id: str,
        seq: int,
        *,
        latency_ms: float,
        delivered_at: Optional[str] = None,
        targets: Sequence[str] = (),
        direct_peer: Optional[bool] = None,
        relay_channel: str = "",
        connect_fn: Optional[Callable[[Path], sqlite3.Connection]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Persist delivery timestamp and relay latency (ms) on `fleet_messages` columns and `mentions_json`."""
        clean_latency = round(max(0.0, float(latency_ms)), 1)
        eff_delivered_at = (delivered_at or "").strip() or utc_now_iso()
        clean_channel = (relay_channel or "").strip()
        opener = connect_fn or _connect_rw
        with contextlib.closing(opener(self.db_path)) as conn:
            with conn:
                row = conn.execute("SELECT * FROM fleet_messages WHERE fleet_id = ? AND seq = ?", (fleet_id, int(seq))).fetchone()
                if row is None:
                    return None
                row_keys = set(row.keys())
                existing_delivered_at = str(row["delivered_at"] or "").strip() if "delivered_at" in row_keys else ""
                existing_latency = _safe_float_or_none(row["relay_latency_ms"]) if "relay_latency_ms" in row_keys else None
                parsed = _safe_json_loads(row["mentions_json"], None)
                if not isinstance(parsed, dict):
                    parsed = parse_post(str(row["text"] or ""), kind=row["kind"])
                final_delivered_at = existing_delivered_at or str(parsed.get("delivered_at") or "").strip() or eff_delivered_at
                parsed_latency = _safe_float_or_none(parsed.get("relay_latency_ms"))
                final_latency = (
                    existing_latency
                    if existing_latency is not None
                    else (parsed_latency if parsed_latency is not None else clean_latency)
                )
                parsed["delivered_at"] = final_delivered_at
                parsed["relay_latency_ms"] = final_latency
                if clean_channel and not parsed.get("relay_channel"):
                    parsed["relay_channel"] = clean_channel
                if direct_peer is True:
                    merged: List[str] = []
                    seen: set[str] = set()
                    for item in (*(parsed.get("peer_targets") or ()), *targets):
                        if (clean := str(item or "").strip()) and clean.lower() not in seen:
                            seen.add(clean.lower())
                            merged.append(clean)
                    parsed["direct_peer"] = True
                    parsed["peer_targets"] = merged
                conn.execute(
                    "UPDATE fleet_messages SET mentions_json = ?, delivered_at = ?, relay_latency_ms = ? WHERE fleet_id = ? AND seq = ?",
                    (json.dumps(parsed, sort_keys=True), final_delivered_at, final_latency, fleet_id, int(seq)),
                )
            updated = conn.execute("SELECT * FROM fleet_messages WHERE fleet_id = ? AND seq = ?", (fleet_id, int(seq))).fetchone()
        return _hydrate_message(updated) if updated is not None else None

    def record_peer_relay_telemetry(
        self, fleet_id: str, seq: int, *, targets: Sequence[str], latency_ms: float
    ) -> Optional[Dict[str, Any]]:
        """Record delivered peer targets and relay latency (ms) in `fleet_messages` columns and `mentions_json`."""
        return self.record_relay_telemetry(
            fleet_id, seq, latency_ms=latency_ms, targets=targets, direct_peer=True, relay_channel="direct_peer"
        )


__all__ = ["_FleetBoardTelemetryMixin"]
