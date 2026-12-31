# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Persistent SQLite WAL Fleet Board Engine (`harness/fleet/board_db.py`).

Externalized schema (`harness/fleet/assets/board_schema.sql`) loaded via
`importlib.resources` (ADR-014). Provides fleets, channels, members, sequence
messages, plans, Gate 2 harvests, ETag/delta snapshots, Mobile-ready
`FLEET_LEDGER.md` generation, and WAL event polling.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.resources
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import uuid

from harness.delivery.git_hygiene import configure_git_exclude
from harness.fleet.board_mentions import MAIN_CHANNEL, collect_board_screenshots, parse_post, resolve_wake_targets
from harness.fleet.board_views import (
    MAX_LEDGER_BYTES, MAX_LEDGER_INSPECT_BYTES, _build_alerts, _hydrate_channel, _hydrate_member,
    _hydrate_message, _render_fleet_ledger, _resolve_direct_peer_targets, _safe_json_loads,
    deduplicate_harvests, extract_harvest_fail_reason, format_status_table,
)
from harness.fleet.board_telemetry import _FleetBoardTelemetryMixin
from harness.fleet.board_waiter import ClockFn, SleepFn, _FleetBoardWaiterMixin, wait_for_board_event
from harness.telemetry.config import get_data_dir
from harness.utils.sqlite import get_db_connection
from harness.utils.state import atomic_write_text, utc_now_iso

MAX_LIMIT = 200
VALID_FLEET_STATUSES = frozenset({"active", "done", "archived"})
VALID_MEMBER_STATES = frozenset({"starting", "working", "waiting", "stalled", "stopped", "done", "failed", "killed"})
VALID_MESSAGE_KINDS = frozenset({"brief", "post", "done", "stall", "blocker", "control", "screenshot", "error", "system"})


def load_board_schema_sql() -> str:
    """Load the externalized fleet board SQL schema via importlib.resources."""
    return importlib.resources.files("harness.fleet.assets").joinpath("board_schema.sql").read_text(encoding="utf-8")


def resolve_board_db_path(db_path: Optional[Union[str, Path]] = None) -> Path:
    """Resolve persistent WAL board.db path: explicit > AGYIS_FLEET_BOARD_DB > data_dir/fleet/board.db."""
    if db_path is not None and str(db_path).strip():
        return Path(str(db_path).strip()).expanduser().resolve()
    env_db = (os.environ.get("AGYIS_FLEET_BOARD_DB") or "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve()
    return (get_data_dir() / "fleet" / "board.db").resolve()


def generate_fleet_id(prefix: str = "fleet") -> str:
    """Generate a compact unique fleet identifier."""
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _bound_limit(limit: int, *, default: int = 50) -> int:
    try:
        val = int(limit)
    except (TypeError, ValueError):
        val = default
    return max(1, min(val, MAX_LIMIT))


def _connect_db(db_path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    return get_db_connection(db_path, timeout=15.0, row_factory=True, read_only=read_only, wal_mode=not read_only)


def _query_head_seq(conn: sqlite3.Connection, fleet_id: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS head FROM fleet_messages WHERE fleet_id = ?", (fleet_id,)).fetchone()
    return int(row["head"]) if row is not None else 0


def _query_plan_row(conn: sqlite3.Connection, fleet_id: str) -> Tuple[Optional[Dict[str, Any]], str]:
    row = conn.execute("SELECT plan_json, updated_at FROM fleet_plans WHERE fleet_id = ?", (fleet_id,)).fetchone()
    if row is None:
        return None, ""
    parsed = _safe_json_loads(row["plan_json"], {})
    return (parsed if isinstance(parsed, dict) else {}), str(row["updated_at"] or "")


class _FleetBoardCloseoutMixin:
    """Abandoned/explicit fleet closeout mixin keeping `FleetBoardDB` within AFF method cap."""

    db_path: Path

    def close_fleet(
        self, fleet_id: str, reason: str = "", *, post_done: bool = True, agent: str = "coordinator", driver: Optional[Any] = None
    ) -> Dict[str, Any]:
        """Close an active or abandoned fleet idempotently: mark status='done', stop non-killed members."""
        fid = (fleet_id or "").strip()
        fleet = self.get_fleet(fid) if fid else None  # type: ignore[attr-defined]
        if fleet is None:
            raise ValueError(f"Unknown fleet_id: {fleet_id!r}")
        clean_reason, already_closed = (reason or "").strip(), str(fleet.get("status") or "").strip().lower() == "done"
        sender, now, msg_now = (agent or "coordinator").strip() or "coordinator", utc_now_iso(strip_microseconds=True), utc_now_iso()
        posted_seq: Optional[int] = None
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            active_rows = conn.execute(
                "SELECT name FROM fleet_members WHERE fleet_id = ? AND state NOT IN ('killed', 'failed', 'stopped') ORDER BY name ASC", (fid,)
            ).fetchall()
            stopped_members = [str(r["name"]) for r in active_rows]
            with conn:
                if not already_closed:
                    conn.execute("UPDATE fleets SET status = 'done', updated_at = ? WHERE fleet_id = ?", (now, fid))
                if stopped_members:
                    conn.execute(
                        "UPDATE fleet_members SET state = 'stopped', last_seen = ? WHERE fleet_id = ? AND state NOT IN ('killed', 'failed', 'stopped')",
                        (now, fid),
                    )
                if not already_closed and post_done:
                    close_text = f"[done] Fleet closed: {clean_reason}" if clean_reason else "[done] Fleet closed."
                    cur = conn.execute(
                        "INSERT INTO fleet_messages (fleet_id, agent, channel, kind, text, mentions_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (fid, sender, MAIN_CHANNEL, "done", close_text, json.dumps(parse_post(close_text, kind="done"), sort_keys=True), msg_now),
                    )
                    posted_seq = int(cur.lastrowid or 0)
                    conn.execute("UPDATE fleet_members SET last_post_seq = ?, last_seen = ? WHERE fleet_id = ? AND name = ?", (posted_seq, now, fid, sender))
            updated_row = conn.execute("SELECT * FROM fleets WHERE fleet_id = ?", (fid,)).fetchone()
            msg_row = conn.execute("SELECT * FROM fleet_messages WHERE seq = ?", (posted_seq,)).fetchone() if posted_seq else None
        out: Dict[str, Any] = {
            "ok": True, "fleet_id": fid, "already_closed": already_closed, "reason": clean_reason,
            "fleet": dict(updated_row) if updated_row is not None else fleet, "stopped_members": stopped_members,
            "message": _hydrate_message(msg_row) if msg_row is not None else None,
        }
        if driver is not None and callable(getattr(driver, "stop_fleet", None)):
            stop_res = driver.stop_fleet(fid)
            out.update({"driver_stop": stop_res, "stopped_count": int(stop_res.get("stopped_count") or 0), "stopped_workers": list(stop_res.get("stopped_workers") or [])})
        return out


class FleetBoardDB(_FleetBoardCloseoutMixin, _FleetBoardTelemetryMixin, _FleetBoardWaiterMixin):
    """WAL-mode SQLite store for multi-device Fleet Boards, members, plans, and harvests."""

    def __init__(self, db_path: Optional[Union[str, Path]] = None) -> None:
        self.db_path = resolve_board_db_path(db_path)
        self.init_schema()

    def init_schema(self) -> None:
        """Create WAL database tables and indexes idempotently from externalized SQL asset + migrations."""
        schema_sql = load_board_schema_sql()
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                conn.executescript(schema_sql)
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS coordinator_waiters ("
                    "fleet_id TEXT NOT NULL, waiter_id TEXT NOT NULL, pid INTEGER NOT NULL DEFAULT 0, "
                    "since_seq INTEGER NOT NULL DEFAULT 0, expires_at REAL NOT NULL, updated_at TEXT NOT NULL, "
                    "PRIMARY KEY(fleet_id, waiter_id), FOREIGN KEY (fleet_id) REFERENCES fleets (fleet_id) ON DELETE CASCADE)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_coordinator_waiters_fleet_expires "
                    "ON coordinator_waiters (fleet_id, expires_at)"
                )
                fleet_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(fleets)").fetchall()}
                if "last_woken_seq" not in fleet_cols:
                    conn.execute("ALTER TABLE fleets ADD COLUMN last_woken_seq INTEGER NOT NULL DEFAULT 0")
                member_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(fleet_members)").fetchall()}
                for col_name in ("requested_model", "effective_model"):
                    if col_name not in member_cols:
                        conn.execute(f"ALTER TABLE fleet_members ADD COLUMN {col_name} TEXT NOT NULL DEFAULT ''")
                msg_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(fleet_messages)").fetchall()}
                if "delivered_at" not in msg_cols:
                    conn.execute("ALTER TABLE fleet_messages ADD COLUMN delivered_at TEXT NOT NULL DEFAULT ''")
                if "relay_latency_ms" not in msg_cols:
                    conn.execute("ALTER TABLE fleet_messages ADD COLUMN relay_latency_ms REAL")

    def create_fleet(
        self,
        title: str = "",
        *,
        fleet_id: Optional[str] = None,
        coordinator_cid: str = "",
        repo_root: str = "",
        status: str = "active",
    ) -> Dict[str, Any]:
        """Create a fleet and its default #main channel."""
        norm_status = (status or "active").strip().lower()
        if norm_status not in VALID_FLEET_STATUSES:
            raise ValueError(f"Invalid fleet status {status!r}; expected {sorted(VALID_FLEET_STATUSES)}")
        fid = (fleet_id or "").strip() or generate_fleet_id()
        now = utc_now_iso(strip_microseconds=True)
        ins_fleet = (
            "INSERT INTO fleets (fleet_id, title, coordinator_cid, repo_root, created_at, updated_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(fleet_id) DO UPDATE SET title=excluded.title, "
            "coordinator_cid=excluded.coordinator_cid, repo_root=excluded.repo_root, "
            "updated_at=excluded.updated_at, status=excluded.status"
        )
        ins_main = "INSERT OR IGNORE INTO fleet_channels (fleet_id, name, topic, creator, archived, created_at) VALUES (?, ?, ?, ?, 0, ?)"
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                conn.execute(ins_fleet, (fid, title.strip(), coordinator_cid.strip(), str(repo_root or "").strip(), now, now, norm_status))
                conn.execute(ins_main, (fid, MAIN_CHANNEL, "Primary fleet channel", "coordinator", now))
            row = conn.execute("SELECT * FROM fleets WHERE fleet_id = ?", (fid,)).fetchone()
        return dict(row) if row is not None else {}

    def list_fleets(
        self,
        *,
        status: Optional[str] = None,
        coordinator_cid: Optional[str] = None,
        repo_root: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """List fleets ordered newest-updated first (bounded to MAX_LIMIT), optionally scoped."""
        bounded = _bound_limit(limit, default=50)
        clauses: List[str] = []
        params: List[Any] = []
        if status and status.strip():
            clauses.append("status = ?")
            params.append(status.strip().lower())
        norm_cid = (coordinator_cid or "").strip()
        if norm_cid:
            clauses.append("coordinator_cid = ?")
            params.append(norm_cid)
        norm_root = (repo_root or "").strip().rstrip("/\\")
        if norm_root:
            clauses.append("RTRIM(RTRIM(repo_root, '/'), '\\') = ?")
            params.append(norm_root)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(bounded)
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            rows = conn.execute(
                f"SELECT * FROM fleets{where_sql} ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def get_fleet(self, fleet_id: str) -> Optional[Dict[str, Any]]:
        """Return a single fleet row by fleet_id, or None."""
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            row = conn.execute("SELECT * FROM fleets WHERE fleet_id = ?", (fleet_id,)).fetchone()
        return dict(row) if row is not None else None

    def create_channel(self, fleet_id: str, name: str, *, topic: str = "", creator: str = "coordinator") -> Dict[str, Any]:
        """Create or update a channel within a fleet."""
        ch_name = (name or "").strip().lower().lstrip("#")
        if not ch_name:
            raise ValueError("Channel name must not be empty.")
        now = utc_now_iso(strip_microseconds=True)
        sql = (
            "INSERT INTO fleet_channels (fleet_id, name, topic, creator, archived, created_at) "
            "VALUES (?, ?, ?, ?, 0, ?) ON CONFLICT(fleet_id, name) DO UPDATE SET topic=excluded.topic, archived=0"
        )
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                conn.execute(sql, (fleet_id, ch_name, topic.strip(), creator.strip() or "coordinator", now))
                conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
            row = conn.execute("SELECT * FROM fleet_channels WHERE fleet_id = ? AND name = ?", (fleet_id, ch_name)).fetchone()
        return _hydrate_channel(row) if row is not None else {}

    def list_channels(self, fleet_id: str, *, include_archived: bool = True) -> List[Dict[str, Any]]:
        """List channels for a fleet (bounded to MAX_LIMIT)."""
        clause = "" if include_archived else " AND archived = 0"
        sql = f"SELECT * FROM fleet_channels WHERE fleet_id = ?{clause} ORDER BY (name != 'main'), name ASC LIMIT ?"
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            rows = conn.execute(sql, (fleet_id, MAX_LIMIT)).fetchall()
        return [_hydrate_channel(r) for r in rows]

    def archive_channel(self, fleet_id: str, name: str, *, archived: bool = True) -> Optional[Dict[str, Any]]:
        """Archive or unarchive a fleet channel (cannot archive #main)."""
        ch_name = (name or "").strip().lower().lstrip("#")
        if ch_name == MAIN_CHANNEL and archived:
            raise ValueError("Cannot archive the #main channel.")
        now = utc_now_iso(strip_microseconds=True)
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                conn.execute("UPDATE fleet_channels SET archived = ? WHERE fleet_id = ? AND name = ?", (1 if archived else 0, fleet_id, ch_name))
                conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
            row = conn.execute("SELECT * FROM fleet_channels WHERE fleet_id = ? AND name = ?", (fleet_id, ch_name)).fetchone()
        return _hydrate_channel(row) if row is not None else None

    def upsert_member(
        self, fleet_id: str, name: str, *, node_alias: str = "", host_label: str = "",
        role: str = "worker", transport: str = "headless_stream", workspace_mode: str = "inherit",
        workspace_path: str = "", branch_name: str = "", model: str = "",
        requested_model: Optional[str] = None, effective_model: Optional[str] = None,
        state: str = "waiting", local: bool = False, conversation_id: str = "", activity: str = "",
        steps: int = 0, tokens_used: int = 0, last_read_seq: int = 0, last_post_seq: int = 0,
        last_seen: Optional[str] = None, channels: Optional[Sequence[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Insert or update a fleet member row."""
        member_name = (name or "").strip()
        if not member_name:
            raise ValueError("Member name must not be empty.")
        norm_state = (state or "waiting").strip().lower()
        if norm_state not in VALID_MEMBER_STATES:
            raise ValueError(f"Invalid member state {state!r}; expected {sorted(VALID_MEMBER_STATES)}")
        now, eff_seen = utc_now_iso(strip_microseconds=True), (last_seen or "").strip() or utc_now_iso(strip_microseconds=True)
        ch_json = json.dumps([str(c).strip().lower().lstrip("#") for c in (channels or ()) if str(c).strip()])
        meta_json = json.dumps(metadata if isinstance(metadata, dict) else {}, sort_keys=True)
        raw_model = model.strip()
        req_model = raw_model if requested_model is None else str(requested_model).strip()
        eff_model = "" if effective_model is None else str(effective_model).strip()
        mutable_cols = (
            "node_alias", "host_label", "role", "transport", "workspace_mode", "workspace_path",
            "branch_name", "model", "requested_model", "effective_model", "state", "local",
            "conversation_id", "activity", "steps", "tokens_used", "last_read_seq", "last_post_seq",
            "last_seen", "channels_json", "metadata_json",
        )
        updates = ", ".join(
            "requested_model=CASE WHEN fleet_members.requested_model != '' THEN fleet_members.requested_model ELSE excluded.requested_model END"
            if (c == "requested_model" and requested_model is None)
            else ("effective_model=fleet_members.effective_model" if (c == "effective_model" and effective_model is None) else f"{c}=excluded.{c}")
            for c in mutable_cols
        )
        sql = f"INSERT INTO fleet_members (fleet_id, name, {', '.join(mutable_cols)}) VALUES ({', '.join('?' for _ in range(23))}) ON CONFLICT(fleet_id, name) DO UPDATE SET {updates}"
        params = (
            fleet_id, member_name, node_alias.strip(), host_label.strip() or node_alias.strip(),
            role.strip().lower() or "worker", transport.strip() or "headless_stream",
            workspace_mode.strip() or "inherit", str(workspace_path or "").strip(), branch_name.strip(),
            eff_model or req_model or raw_model, req_model, eff_model, norm_state, 1 if local else 0,
            conversation_id.strip(), activity.strip(), int(steps or 0), int(tokens_used or 0),
            int(last_read_seq or 0), int(last_post_seq or 0), eff_seen, ch_json, meta_json,
        )
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                conn.execute(sql, params)
                conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
            row = conn.execute("SELECT * FROM fleet_members WHERE fleet_id = ? AND name = ?", (fleet_id, member_name)).fetchone()
        return _hydrate_member(row) if row is not None else {}

    def get_member(self, fleet_id: str, name: str) -> Optional[Dict[str, Any]]:
        """Fetch a single fleet member row by (fleet_id, name)."""
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            row = conn.execute("SELECT * FROM fleet_members WHERE fleet_id = ? AND name = ?", (fleet_id, name)).fetchone()
        return _hydrate_member(row) if row is not None else None

    def list_members(
        self, fleet_id: str, *, state: Optional[str] = None, include_killed: bool = True, limit: int = MAX_LIMIT
    ) -> List[Dict[str, Any]]:
        """List fleet members ordered coordinator-first, then name ascending."""
        clauses, params = ["fleet_id = ?"], [fleet_id]
        if state is not None:
            clauses.append("state = ?")
            params.append(state.strip().lower())
        elif not include_killed:
            clauses.append("state != 'killed'")
        params.append(_bound_limit(limit, default=MAX_LIMIT))
        sql = f"SELECT * FROM fleet_members WHERE {' AND '.join(clauses)} ORDER BY (role != 'coordinator'), name ASC LIMIT ?"
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_hydrate_member(r) for r in rows]

    def update_member_activity(
        self, fleet_id: str, name: str, *, state: Optional[str] = None, activity: Optional[str] = None,
        steps: Optional[int] = None, tokens_used: Optional[int] = None, last_read_seq: Optional[int] = None,
        last_post_seq: Optional[int] = None, conversation_id: Optional[str] = None, model: Optional[str] = None,
        requested_model: Optional[str] = None, effective_model: Optional[str] = None,
        metadata_patch: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Incrementally update live activity, counters, or state on an existing fleet member."""
        now = utc_now_iso(strip_microseconds=True)
        sets, params = ["last_seen = ?"], [now]
        if state is not None:
            norm_state = state.strip().lower()
            if norm_state not in VALID_MEMBER_STATES:
                raise ValueError(f"Invalid member state {state!r}")
            sets.append("state = ?")
            params.append(norm_state)
        for col, val in (
            ("activity", activity.strip()[:400] if activity is not None else None),
            ("steps", int(steps) if steps is not None else None),
            ("tokens_used", int(tokens_used) if tokens_used is not None else None),
            ("last_read_seq", int(last_read_seq) if last_read_seq is not None else None),
            ("last_post_seq", int(last_post_seq) if last_post_seq is not None else None),
            ("conversation_id", conversation_id.strip() if conversation_id is not None else None),
        ):
            if val is not None:
                sets.append(f"{col} = ?")
                params.append(val)
        if requested_model is not None:
            clean_req = str(requested_model).strip()
            sets.append("requested_model = ?")
            params.append(clean_req)
            if effective_model is None:
                sets.extend(["effective_model = ?", "model = ?"])
                params.extend(["", clean_req])
        if effective_model is not None:
            clean_eff = str(effective_model).strip()
            sets.append("effective_model = ?")
            params.append(clean_eff)
            if clean_eff or requested_model is not None:
                sets.append("model = ?")
                params.append(clean_eff or str(requested_model or "").strip())
        elif requested_model is None and model is not None:
            sets.append("model = ?")
            params.append(model.strip())

        with contextlib.closing(_connect_db(self.db_path)) as conn:
            if metadata_patch is not None:
                cur = conn.execute("SELECT metadata_json FROM fleet_members WHERE fleet_id = ? AND name = ?", (fleet_id, name)).fetchone()
                if cur is None:
                    return None
                merged = _safe_json_loads(cur["metadata_json"], {})
                merged = {**(merged if isinstance(merged, dict) else {}), **metadata_patch}
                sets.append("metadata_json = ?")
                params.append(json.dumps(merged, sort_keys=True))
            params.extend([fleet_id, name])
            with conn:
                conn.execute(f"UPDATE fleet_members SET {', '.join(sets)} WHERE fleet_id = ? AND name = ?", params)
                conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
            row = conn.execute("SELECT * FROM fleet_members WHERE fleet_id = ? AND name = ?", (fleet_id, name)).fetchone()
        return _hydrate_member(row) if row is not None else None

    def mark_member_killed(self, fleet_id: str, name: str, *, reason: str = "") -> Optional[Dict[str, Any]]:
        """Mark a member permanently killed so it will never be woken again."""
        return self.update_member_activity(fleet_id, name, state="killed", activity=reason.strip() or "killed")

    def post_message(
        self, fleet_id: str, agent: str, text: str, *, channel: str = MAIN_CHANNEL, kind: Optional[str] = None
    ) -> Dict[str, Any]:
        """Append a message to the board, auto-parsing mentions, tags, and screenshots."""
        sender = (agent or "").strip()
        if not sender:
            raise ValueError("Message agent must not be empty.")
        ch = (channel or MAIN_CHANNEL).strip().lower().lstrip("#") or MAIN_CHANNEL
        parsed = parse_post(text, kind=kind)
        if kind is None:
            eff_kind = "blocker" if parsed["is_blocker"] else ("done" if parsed["is_done"] else ("stall" if parsed["is_stall"] else "post"))
        else:
            eff_kind = kind.strip().lower()
        if eff_kind not in VALID_MESSAGE_KINDS:
            raise ValueError(f"Invalid message kind {kind!r}; expected {sorted(VALID_MESSAGE_KINDS)}")

        coord_done = (
            sender.lower() == "coordinator"
            and eff_kind != "brief"
            and bool(parsed["is_done"])
            and not parsed["mentions"]
            and not parsed["channel_mentions"]
            and not parsed["broadcast"]
        )
        now = utc_now_iso(strip_microseconds=True)
        msg_now = utc_now_iso()
        ins_msg = "INSERT INTO fleet_messages (fleet_id, agent, channel, kind, text, mentions_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            members = [_hydrate_member(r) for r in conn.execute("SELECT * FROM fleet_members WHERE fleet_id = ?", (fleet_id,)).fetchall()]
            channels = [_hydrate_channel(r) for r in conn.execute("SELECT * FROM fleet_channels WHERE fleet_id = ?", (fleet_id,)).fetchall()]
            wake_targets = resolve_wake_targets({"agent": sender, "kind": eff_kind, **parsed}, members, channels)
            if peer_targets := _resolve_direct_peer_targets(sender, eff_kind, parsed, wake_targets, members, channels):
                parsed["direct_peer"] = True
                parsed["peer_targets"] = peer_targets
            with conn:
                cur = conn.execute(ins_msg, (fleet_id, sender, ch, eff_kind, str(text), json.dumps(parsed, sort_keys=True), msg_now))
                seq = int(cur.lastrowid or 0)
                if coord_done:
                    conn.execute("UPDATE fleets SET status = 'done', updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
                    conn.execute(
                        "UPDATE fleet_members SET state = 'stopped', last_post_seq = ?, last_seen = ? WHERE fleet_id = ? AND name = ?",
                        (seq, now, fleet_id, sender),
                    )
                    conn.execute(
                        "UPDATE fleet_members SET state = 'stopped', last_seen = ? "
                        "WHERE fleet_id = ? AND name != ? AND state NOT IN ('killed', 'failed', 'stopped')",
                        (now, fleet_id, sender),
                    )
                else:
                    conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
                    conn.execute("UPDATE fleet_members SET last_post_seq = ?, last_seen = ? WHERE fleet_id = ? AND name = ?", (seq, now, fleet_id, sender))
            row = conn.execute("SELECT * FROM fleet_messages WHERE seq = ?", (seq,)).fetchone()
        msg = _hydrate_message(row) if row is not None else {}
        msg["wake_targets"] = wake_targets
        return msg

    def read_messages(
        self, fleet_id: str, *, since: Optional[int] = None, seqs: Optional[Sequence[int]] = None, channel: Optional[str] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Read board messages oldest-first: since=None returns newest tail; since>=0 pages oldest after seq."""
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            if seqs is not None:
                clean_seqs = [int(s) for s in seqs if int(s) > 0][:MAX_LIMIT]
                if not clean_seqs:
                    return []
                ph = ",".join("?" for _ in clean_seqs)
                rows = conn.execute(
                    f"SELECT * FROM fleet_messages WHERE fleet_id = ? AND seq IN ({ph}) ORDER BY seq ASC", [fleet_id, *clean_seqs]
                ).fetchall()
                return [_hydrate_message(r) for r in rows]

            bounded = _bound_limit(limit, default=50)
            clauses, params = ["fleet_id = ?"], [fleet_id]
            if channel:
                clauses.append("channel = ?")
                params.append(channel.strip().lower().lstrip("#"))
            if since is not None:
                clauses.append("seq > ?")
                params.extend([max(0, int(since)), bounded])
                rows = conn.execute(f"SELECT * FROM fleet_messages WHERE {' AND '.join(clauses)} ORDER BY seq ASC LIMIT ?", params).fetchall()
                return [_hydrate_message(r) for r in rows]
            params.append(bounded)
            rows = conn.execute(f"SELECT * FROM fleet_messages WHERE {' AND '.join(clauses)} ORDER BY seq DESC LIMIT ?", params).fetchall()
            return [_hydrate_message(r) for r in reversed(rows)]

    def set_plan(self, fleet_id: str, plan_dict: Dict[str, Any]) -> Dict[str, Any]:
        """Persist or replace a fleet's plan.json payload."""
        if not isinstance(plan_dict, dict):
            raise ValueError("plan_dict must be a JSON object.")
        now = utc_now_iso(strip_microseconds=True)
        sql = (
            "INSERT INTO fleet_plans (fleet_id, plan_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(fleet_id) DO UPDATE SET plan_json=excluded.plan_json, updated_at=excluded.updated_at"
        )
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                conn.execute(sql, (fleet_id, json.dumps(plan_dict, sort_keys=True), now))
                conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
        return {"fleet_id": fleet_id, "plan": dict(plan_dict), "updated_at": now}

    def get_plan(self, fleet_id: str) -> Optional[Dict[str, Any]]:
        """Return the fleet's plan dict, or None if not set."""
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            plan, _ = _query_plan_row(conn, fleet_id)
        return plan

    def record_harvest(
        self, fleet_id: str, worker_name: str, *, branch_name: str = "", status: str = "pending", gate2_verdict: str = "", ledger_path: str = ""
    ) -> Dict[str, Any]:
        """Record a Gate 2 harvest event for a fleet worker."""
        now = utc_now_iso(strip_microseconds=True)
        sql = "INSERT INTO fleet_harvests (fleet_id, worker_name, branch_name, status, gate2_verdict, ledger_path, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        with contextlib.closing(_connect_db(self.db_path)) as conn:
            with conn:
                cur = conn.execute(
                    sql,
                    (fleet_id, worker_name.strip(), branch_name.strip(), status.strip().lower() or "pending",
                     gate2_verdict.strip().upper(), str(ledger_path or "").strip(), now, now),
                )
                hid = int(cur.lastrowid or 0)
                conn.execute("UPDATE fleets SET updated_at = ? WHERE fleet_id = ?", (now, fleet_id))
            row = conn.execute("SELECT * FROM fleet_harvests WHERE id = ?", (hid,)).fetchone()
        return dict(row) if row is not None else {}

    def list_harvests(self, fleet_id: str, *, limit: int = 50) -> List[Dict[str, Any]]:
        """List recorded Gate 2 harvests for a fleet ordered newest-first."""
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            rows = conn.execute(
                "SELECT * FROM fleet_harvests WHERE fleet_id = ? ORDER BY id DESC LIMIT ?",
                (fleet_id, _bound_limit(limit, default=50)),
            ).fetchall()
        return [dict(r) for r in rows]

    def compute_etag(self, fleet_id: str) -> str:
        """Compute deterministic 32-char SHA-256 ETag over (head_seq, member_states, plan_updated_at, harvest_count)."""
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            head_seq = _query_head_seq(conn, fleet_id)
            m_rows = conn.execute(
                "SELECT name, state, activity, model, requested_model, effective_model, steps, tokens_used, last_read_seq, last_post_seq, last_seen FROM fleet_members WHERE fleet_id = ? ORDER BY name ASC",
                (fleet_id,),
            ).fetchall()
            _, plan_updated_at = _query_plan_row(conn, fleet_id)
            h_row = conn.execute("SELECT COUNT(*) AS cnt, COALESCE(MAX(updated_at), '') AS last_upd FROM fleet_harvests WHERE fleet_id = ?", (fleet_id,)).fetchone()
            ch_rows = conn.execute("SELECT name, archived, topic FROM fleet_channels WHERE fleet_id = ? ORDER BY name ASC", (fleet_id,)).fetchall()
            f_row = conn.execute("SELECT status, title FROM fleets WHERE fleet_id = ?", (fleet_id,)).fetchone()

        payload = {
            "fleet_id": fleet_id,
            "fleet": [f_row["status"], f_row["title"]] if f_row is not None else None,
            "head_seq": head_seq,
            "member_states": [[r["name"], r["state"], r["activity"], r["model"], r["requested_model"], r["effective_model"], int(r["steps"] or 0), int(r["tokens_used"] or 0), int(r["last_read_seq"] or 0), int(r["last_post_seq"] or 0), r["last_seen"]] for r in m_rows],
            "plan_updated_at": plan_updated_at,
            "harvest_count": int(h_row["cnt"]) if h_row is not None else 0,
            "harvest_updated_at": str(h_row["last_upd"]) if h_row is not None else "",
            "channels": [[r["name"], int(r["archived"] or 0), r["topic"]] for r in ch_rows],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]

    def read_status_table(self, fleet_id: str) -> Dict[str, Any]:
        """Return compact member roster table matching read_board(status=True) ergonomics."""
        fleet = self.get_fleet(fleet_id)
        if fleet is None:
            raise ValueError(f"Unknown fleet_id: {fleet_id!r}")
        members = self.list_members(fleet_id)
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            head_seq = _query_head_seq(conn, fleet_id)
        return format_status_table(fleet, members, head_seq=head_seq, etag=self.compute_etag(fleet_id))

    def resolve_active_fleet_id(
        self,
        fleet_id: Optional[str] = None,
        *,
        coordinator_cid: Optional[str] = None,
        repo_root: Optional[str] = None,
    ) -> Optional[str]:
        """Resolve an explicit fleet_id (verified against coordinator_cid when set), or active/latest matching fleet."""
        cid = (coordinator_cid or "").strip() or None
        root = (repo_root or "").strip().rstrip("/\\") or None
        fid = str(fleet_id).strip() if fleet_id is not None and str(fleet_id).strip() else None
        if fid:
            if not cid:
                return fid
            row = self.get_fleet(fid)
            if row is not None and str(row.get("coordinator_cid") or "").strip() == cid:
                return fid
        active = self.list_fleets(status="active", coordinator_cid=cid, repo_root=root, limit=1)
        if active:
            return str(active[0]["fleet_id"])
        any_fleets = self.list_fleets(coordinator_cid=cid, repo_root=root, limit=1)
        return str(any_fleets[0]["fleet_id"]) if any_fleets else None

    def build_board_snapshot(
        self,
        fleet_id: Optional[str] = None,
        *,
        etag: Optional[str] = None,
        since: Optional[int] = None,
        tail: int = MAX_LIMIT,
        coordinator_cid: Optional[str] = None,
        repo_root: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build the exact /api/fleet JSON snapshot supporting ETag unchanged, delta, and conversation scoping."""
        fleets = self.list_fleets(coordinator_cid=coordinator_cid, repo_root=repo_root, limit=50)
        eff_id = self.resolve_active_fleet_id(fleet_id, coordinator_cid=coordinator_cid, repo_root=repo_root)
        fleet = self.get_fleet(eff_id) if eff_id else None
        base_empty: Dict[str, Any] = {
            "unchanged": False, "delta": False, "etag": "", "fleets": fleets, "fleet": fleet,
            "plan": None, "channels": [], "members": [], "messages": [], "screenshots": [], "harvests": [], "alerts": [],
        }
        if fleet is None or not eff_id:
            return base_empty
        current_etag = self.compute_etag(eff_id)
        if etag is not None and str(etag).strip() == current_etag:
            base_empty.update({"unchanged": True, "etag": current_etag})
            return base_empty

        bounded_tail = _bound_limit(tail, default=MAX_LIMIT)
        plan, channels, members = self.get_plan(eff_id), self.list_channels(eff_id), self.list_members(eff_id)
        harvests = deduplicate_harvests(self.list_harvests(eff_id, limit=MAX_LIMIT))
        is_delta = since is not None and int(since) > 0
        messages = self.read_messages(eff_id, since=int(since) if is_delta else None, limit=bounded_tail)
        recent = self.read_messages(eff_id, since=None, limit=MAX_LIMIT) if is_delta else messages
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            head_seq = _query_head_seq(conn, eff_id)
        return {
            "unchanged": False, "delta": is_delta, "etag": current_etag, "fleets": fleets, "fleet": fleet,
            "plan": plan, "channels": channels, "members": members, "messages": messages,
            "screenshots": collect_board_screenshots(recent, members), "harvests": harvests,
            "alerts": _build_alerts(members, recent, harvests, fleet=fleet, head_seq=head_seq),
        }

    def write_fleet_ledger(self, fleet_id: str, repo_root: Union[str, Path]) -> Path:
        """Atomically render and write Mobile-ready .agents/artifacts/fleet/FLEET_LEDGER.md."""
        fleet = self.get_fleet(fleet_id)
        if fleet is None:
            raise ValueError(f"Unknown fleet_id: {fleet_id!r}")
        root = Path(repo_root).resolve()
        ledger_path = root / ".agents" / "artifacts" / "fleet" / "FLEET_LEDGER.md"
        try:
            configure_git_exclude(root)
        except (OSError, ValueError):
            pass
        plan, members = self.get_plan(fleet_id), self.list_members(fleet_id)
        messages = self.read_messages(fleet_id, since=None, limit=50)
        harvests = deduplicate_harvests(self.list_harvests(fleet_id, limit=MAX_LIMIT))
        with contextlib.closing(_connect_db(self.db_path, read_only=True)) as conn:
            head_seq = _query_head_seq(conn, fleet_id)
        alerts = _build_alerts(members, messages, harvests, fleet=fleet, head_seq=head_seq)
        atomic_write_text(ledger_path, _render_fleet_ledger(fleet, plan, members, messages, harvests, alerts, head_seq))
        return ledger_path


__all__ = [
    "ClockFn", "FleetBoardDB", "MAX_LEDGER_BYTES", "MAX_LEDGER_INSPECT_BYTES", "MAX_LIMIT", "SleepFn",
    "VALID_FLEET_STATUSES", "VALID_MEMBER_STATES", "VALID_MESSAGE_KINDS",
    "_build_alerts", "_render_fleet_ledger", "deduplicate_harvests", "extract_harvest_fail_reason",
    "generate_fleet_id", "load_board_schema_sql", "resolve_board_db_path", "wait_for_board_event",
]
