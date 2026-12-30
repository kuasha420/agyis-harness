# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib `<50ms` Server-Sent Events pub/sub hub (`harness/fleet/board_sse.py`).

Zero harness imports (strictly stdlib leaf). Provides `BoardEventHub` backed by
`threading.Condition`, monotonic version counters, bounded recent event history,
concurrent client cap (`max_clients=3`), and instant non-hanging shutdown via `close()`.
"""

from __future__ import annotations

from collections import OrderedDict, deque
import json
import threading
import time
from typing import Any, Dict, Mapping, Optional, Tuple

DEFAULT_MAX_CLIENTS = 3
DEFAULT_MAX_CLIENT_TTL_SECONDS = 75.0
DEFAULT_SSE_RETRY_MS = 1000
DEFAULT_HISTORY_SIZE = 64
DEFAULT_KEEPALIVE_SECONDS = 25.0
SSE_KEEPALIVE_BYTES = b": keepalive\n\n"
_HEARTBEAT_KINDS = frozenset({"tick", "activity", "sub_swarm", "nodes:refresh"})


def _is_urgent_sse_kind(kind: str) -> bool:
    low = str(kind or "").strip().lower()
    return low == "done" or low.startswith("action:")


def format_sse_event(
    event_name: str,
    data: Mapping[str, Any],
    *,
    event_id: Optional[int] = None,
) -> bytes:
    """Format a single Server-Sent Event frame as UTF-8 bytes."""
    clean_name = "".join(ch for ch in str(event_name or "message") if ch not in "\r\n")
    payload = json.dumps(dict(data), separators=(",", ":"))
    lines = []
    if event_id is not None:
        lines.append(f"id: {int(event_id)}")
    lines.append(f"event: {clean_name}")
    lines.append(f"data: {payload}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


class BoardEventHub:
    """Thread-safe Condition-backed SSE pub/sub hub with bounded history and instant close."""

    def __init__(
        self,
        *,
        max_clients: int = DEFAULT_MAX_CLIENTS,
        max_history: int = DEFAULT_HISTORY_SIZE,
        evict_oldest: bool = True,
    ) -> None:
        self._max_clients = max(1, int(max_clients))
        self._evict_oldest = bool(evict_oldest)
        self._cond = threading.Condition(threading.Lock())
        self._version = 0
        self._closed = False
        self._next_client_id = 1
        self._clients: OrderedDict[int, bool] = OrderedDict()
        self._legacy_clients = 0
        self._events: deque[Dict[str, Any]] = deque(maxlen=max(1, int(max_history)))

    @property
    def version(self) -> int:
        with self._cond:
            return self._version

    @property
    def closed(self) -> bool:
        with self._cond:
            return self._closed

    @property
    def active_clients(self) -> int:
        with self._cond:
            return len(self._clients) + self._legacy_clients

    @property
    def max_clients(self) -> int:
        return self._max_clients

    def _evict_if_needed_locked(self) -> bool:
        """Ensure room for one more client. Caller holds `self._cond`."""
        while len(self._clients) + self._legacy_clients >= self._max_clients:
            if not self._evict_oldest or not self._clients:
                return False
            self._clients.popitem(last=False)
            self._cond.notify_all()
        return True

    def register_client(self) -> Optional[int]:
        """Register an SSE client handle; evicts oldest client when `evict_oldest=True`."""
        with self._cond:
            if self._closed or not self._evict_if_needed_locked():
                return None
            cid = self._next_client_id
            self._next_client_id += 1
            self._clients[cid] = True
            return cid

    def client_enter(self) -> bool:
        """Reserve an SSE client slot; returns False when closed or at max_clients."""
        with self._cond:
            if self._closed or not self._evict_if_needed_locked():
                return False
            self._legacy_clients += 1
            return True

    def client_exit(self, client_id: Optional[int] = None) -> None:
        """Idempotently release a previously acquired SSE client slot."""
        with self._cond:
            if client_id is not None:
                self._clients.pop(client_id, None)
            elif self._legacy_clients > 0:
                self._legacy_clients -= 1

    def publish(
        self,
        fleet_id: str,
        etag: str = "",
        head_seq: int = 0,
        kind: str = "tick",
    ) -> int:
        """Record a board tick, bump monotonic version, and wake all waiting SSE clients."""
        with self._cond:
            if self._closed:
                return self._version
            self._version += 1
            event: Dict[str, Any] = {
                "version": self._version,
                "fleet_id": str(fleet_id or "").strip(),
                "etag": str(etag or "").strip(),
                "head_seq": max(0, int(head_seq or 0)),
                "kind": str(kind or "tick").strip() or "tick",
                "ts": round(time.time(), 3),
            }
            self._events.append(event)
            self._cond.notify_all()
            return self._version

    def wait_next(
        self,
        last_version: int,
        timeout: float = DEFAULT_KEEPALIVE_SECONDS,
        *,
        client_id: Optional[int] = None,
    ) -> Tuple[int, Optional[Dict[str, Any]], bool]:
        """Block until version > last_version, hub closes, client is evicted, or timeout elapses.

        Returns `(current_version, event_or_none, closed_or_evicted)`.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while (
                not self._closed
                and (client_id is None or client_id in self._clients)
                and self._version <= last_version
            ):
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return self._version, None, False
                self._cond.wait(timeout=remaining)
            if self._closed or (client_id is not None and client_id not in self._clients):
                return self._version, None, True
            latest = dict(self._events[-1]) if self._events else None
            if latest and str(latest.get("kind") or "").lower() in _HEARTBEAT_KINDS:
                for ev in reversed(self._events):
                    if int(ev.get("version") or 0) <= last_version:
                        break
                    ev_kind = str(ev.get("kind") or "")
                    if _is_urgent_sse_kind(ev_kind):
                        latest["kind"] = ev_kind
                        break
            return self._version, latest, False

    def close(self) -> None:
        """Mark hub closed and wake all waiting SSE threads immediately."""
        with self._cond:
            self._closed = True
            self._clients.clear()
            self._cond.notify_all()


__all__ = [
    "BoardEventHub",
    "DEFAULT_HISTORY_SIZE",
    "DEFAULT_KEEPALIVE_SECONDS",
    "DEFAULT_MAX_CLIENTS",
    "DEFAULT_MAX_CLIENT_TTL_SECONDS",
    "DEFAULT_SSE_RETRY_MS",
    "SSE_KEEPALIVE_BYTES",
    "format_sse_event",
]
