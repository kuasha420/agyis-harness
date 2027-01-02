# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for #200 relay latency telemetry and `--fleet`/`--fleet-id` CLI parity."""

from __future__ import annotations

import argparse
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pytest

from harness.commands.fleet import register_fleet_parser
from harness.commands.fleet_board import handle_board_read_land_commands, handle_board_write_commands
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_waiter import wait_for_board_event
from harness.fleet.board_wakeups import WakeupCoalescer

pytestmark = pytest.mark.unit


def _build_cli_parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="agyis")
    sub = root.add_subparsers(dest="command", required=True)
    register_fleet_parser(sub)
    return root


class TestFleetRelayTelemetryAndMigration(unittest.TestCase):
    """Verify `delivered_at` + `relay_latency_ms` schema migration and wakeup paths."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "board.db"
        self.db = FleetBoardDB(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_legacy_db_migration_adds_columns_idempotently(self) -> None:
        legacy_path = Path(self._tmp.name) / "legacy.db"
        with closing(sqlite3.connect(legacy_path)) as conn:
            with conn:
                conn.execute(
                    "CREATE TABLE fleets (fleet_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
                    "coordinator_cid TEXT NOT NULL DEFAULT '', repo_root TEXT NOT NULL DEFAULT '', "
                    "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active')"
                )
                conn.execute(
                    "CREATE TABLE fleet_messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, fleet_id TEXT NOT NULL, "
                    "agent TEXT NOT NULL, channel TEXT NOT NULL DEFAULT 'main', kind TEXT NOT NULL DEFAULT 'post', "
                    "text TEXT NOT NULL, mentions_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT INTO fleets VALUES ('flt_leg', 'Legacy', 'cid_1', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 'active')"
                )
                conn.execute(
                    "INSERT INTO fleet_messages (fleet_id, agent, channel, kind, text, mentions_json, created_at) "
                    "VALUES ('flt_leg', 'worker-a', 'main', 'post', 'hello', '{}', '2026-01-01T00:00:00Z')"
                )

        db = FleetBoardDB(legacy_path)
        db.init_schema()  # second call must be a clean no-op
        with closing(sqlite3.connect(legacy_path)) as conn:
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(fleet_messages)").fetchall()}
        self.assertIn("delivered_at", cols)
        self.assertIn("relay_latency_ms", cols)

        msg = db.read_messages("flt_leg")[0]
        self.assertIsNone(msg["delivered_at"])
        self.assertIsNone(msg["relay_latency_ms"])

    def test_record_relay_telemetry_preserves_first_delivery_and_direct_peer_guard(self) -> None:
        fid = "flt_tel_guard"
        self.db.create_fleet("Telemetry Guard", fleet_id=fid)
        self.db.upsert_member(fid, "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member(fid, "worker-a", role="worker", state="working")
        msg = self.db.post_message(fid, "coordinator", "@worker-a ping")

        first = self.db.record_relay_telemetry(
            fid,
            msg["seq"],
            latency_ms=12.34,
            delivered_at="2026-12-31T10:00:00.123456Z",
            direct_peer=False,
            relay_channel="board_wakeup",
        )
        assert first is not None
        self.assertFalse(first["direct_peer"])
        self.assertEqual(first["peer_targets"], [])
        self.assertEqual(first["relay_latency_ms"], 12.3)
        self.assertEqual(first["delivered_at"], "2026-12-31T10:00:00.123456Z")

        # Subsequent retry must NOT overwrite first recorded delivered_at / relay_latency_ms
        second = self.db.record_relay_telemetry(
            fid,
            msg["seq"],
            latency_ms=999.9,
            delivered_at="2026-12-31T10:05:00.000000Z",
            direct_peer=False,
            relay_channel="retry_channel",
        )
        assert second is not None
        self.assertFalse(second["direct_peer"])
        self.assertEqual(second["relay_latency_ms"], 12.3)
        self.assertEqual(second["delivered_at"], "2026-12-31T10:00:00.123456Z")

        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT delivered_at, relay_latency_ms, mentions_json FROM fleet_messages WHERE seq = ?",
                (msg["seq"],),
            ).fetchone()
        self.assertEqual(row[0], "2026-12-31T10:00:00.123456Z")
        self.assertEqual(row[1], 12.3)
        parsed = json.loads(row[2])
        self.assertEqual(parsed["relay_channel"], "board_wakeup")
        self.assertFalse(parsed.get("direct_peer", False))

    def test_record_peer_relay_telemetry_merges_targets_and_sets_direct_peer(self) -> None:
        fid = "flt_peer_merge"
        self.db.create_fleet("Peer Merge", fleet_id=fid)
        self.db.upsert_member(fid, "worker-a", role="worker", state="working")
        self.db.upsert_member(fid, "worker-b", role="worker", state="waiting")
        self.db.upsert_member(fid, "worker-c", role="worker", state="waiting")
        msg = self.db.post_message(fid, "worker-a", "@worker-b @worker-c sync")

        res1 = self.db.record_peer_relay_telemetry(fid, msg["seq"], targets=["worker-b"], latency_ms=5.2)
        res2 = self.db.record_peer_relay_telemetry(fid, msg["seq"], targets=["worker-c", "worker-b"], latency_ms=88.0)
        assert res1 is not None and res2 is not None
        self.assertTrue(res2["direct_peer"])
        self.assertEqual(res2["peer_targets"], ["worker-b", "worker-c"])
        self.assertEqual(res2["relay_latency_ms"], 5.2)
        self.assertEqual(res2["delivered_at"], res1["delivered_at"])

    def test_wakeup_coalescer_desktop_ls_and_cli_wait_event_persist_telemetry(self) -> None:
        fid = "flt_wake_tel"
        self.db.create_fleet("Wake Telemetry", fleet_id=fid, coordinator_cid="cid_coord")
        self.db.upsert_member(fid, "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member(fid, "worker-a", role="worker", state="working")

        old_ts = (datetime.now(timezone.utc) - timedelta(milliseconds=250)).isoformat().replace("+00:00", "Z")
        m1 = self.db.post_message(fid, "worker-a", "@coordinator [done] task 1")
        m1["created_at"] = old_ts

        # 1) desktop_ls path
        ls_coalescer = WakeupCoalescer(
            board_db=self.db,
            enable_timer=False,
            ls_sender=lambda _cid, _txt, _meta: {"success": True, "transport_used": "agentapi"},
        )
        res_ls = ls_coalescer.enqueue(fid, m1, coordinator_cid="cid_coord", force_flush=True)
        self.assertEqual(res_ls["mode"], "desktop_ls")
        h1 = self.db.read_messages(fid, seqs=[m1["seq"]])[0]
        self.assertFalse(h1["direct_peer"])
        self.assertIsNotNone(h1["delivered_at"])
        self.assertIsNotNone(h1["relay_latency_ms"])
        self.assertGreaterEqual(h1["relay_latency_ms"], 100.0)
        coord_meta_ls = self.db.get_member(fid, "coordinator")["metadata"]
        self.assertEqual(coord_meta_ls["last_wake_mode"], "desktop_ls")
        self.assertEqual(coord_meta_ls["last_wake_latency_ms"], h1["relay_latency_ms"])

        # 2) cli_wait_event fallback path
        m2 = self.db.post_message(fid, "worker-a", "@coordinator [stall] blocked")
        cli_coalescer = WakeupCoalescer(
            board_db=self.db,
            enable_timer=False,
            ls_sender=lambda _cid, _txt, _meta: {"success": False, "error": "no_ls"},
        )
        res_cli = cli_coalescer.enqueue(fid, m2, coordinator_cid="cid_coord", force_flush=True)
        self.assertEqual(res_cli["mode"], "cli_wait_event")
        h2 = self.db.read_messages(fid, seqs=[m2["seq"]])[0]
        self.assertFalse(h2["direct_peer"])
        self.assertIsNotNone(h2["delivered_at"])
        self.assertIsNotNone(h2["relay_latency_ms"])
        coord_meta_cli = self.db.get_member(fid, "coordinator")["metadata"]
        self.assertEqual(coord_meta_cli["last_wake_mode"], "cli_wait_event")
        self.assertIn("last_wake_latency_ms", coord_meta_cli)


class TestFleetCliFlagParityAndStatusHint(unittest.TestCase):
    """Verify `--fleet`/`--fleet-id` parity on all 13 board subcommands and `fleet status` hint."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "board.db"
        self.parser = _build_cli_parser()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_start_and_all_board_subcommands_accept_fleet_and_fleet_id(self) -> None:
        # start accepts both --fleet-id and --fleet
        ns1 = self.parser.parse_args(["fleet", "start", "--fleet-id", "flt_a", "--db", str(self.db_path), "--json"])
        ns2 = self.parser.parse_args(["fleet", "start", "--fleet", "flt_b", "--db", str(self.db_path), "--json"])
        self.assertEqual(ns1.fleet_id, "flt_a")
        self.assertEqual(ns2.fleet_id, "flt_b")

        sample_args_by_sub = {
            "add": ["worker-a", "--brief", "hi"],
            "post": ["hello world"],
            "read": ["--agent", "monitor"],
            "board-status": [],
            "plan": [],
            "land": ["worker-a"],
            "kill": ["worker-a"],
            "close": [],
            "model": ["worker-a", "--model", "gemini-4-neon"],
            "suspend": ["worker-a"],
            "revive": ["worker-a"],
            "wait-event": ["--timeout", "1"],
        }
        for sub, extra in sample_args_by_sub.items():
            for flag in ("--fleet", "--fleet-id"):
                with self.subTest(sub=sub, flag=flag):
                    ns = self.parser.parse_args(["fleet", sub, *extra, flag, "flt_xyz"])
                    self.assertEqual(ns.fleet, "flt_xyz")

        # close positional fleet_id still works alongside --fleet / --fleet-id
        ns_pos = self.parser.parse_args(["fleet", "close", "flt_pos"])
        self.assertEqual(ns_pos.fleet_id, "flt_pos")
        self.assertIsNone(ns_pos.fleet)

        # read --agent resolves cleanly
        ns_rd = self.parser.parse_args(["fleet", "read", "--agent", "monitor", "--fleet", "flt_xyz"])
        self.assertEqual(ns_rd.agent, "monitor")

    def test_start_with_fleet_alias_and_read_roundtrip(self) -> None:
        ns_st = self.parser.parse_args(["fleet", "start", "--fleet", "flt_cli_1", "--repo", self._tmp.name, "--db", str(self.db_path), "--json"])
        out_st = io.StringIO()
        with redirect_stdout(out_st), redirect_stderr(io.StringIO()):
            rc = handle_board_write_commands("start", ns_st)
        self.assertEqual(rc, 0)
        st_payload = json.loads(out_st.getvalue())
        self.assertTrue(st_payload["ok"])
        self.assertEqual(st_payload["fleet"]["fleet_id"], "flt_cli_1")

        # Post a message and verify read --agent --since <head> advances cursor even on empty page
        db = FleetBoardDB(self.db_path)
        db.upsert_member("flt_cli_1", "monitor", role="monitor", state="working")
        m1 = db.post_message("flt_cli_1", "coordinator", "hello")
        ns_rd = self.parser.parse_args([
            "fleet", "read", "--fleet-id", "flt_cli_1", "--agent", "monitor",
            "--since", str(m1["seq"]), "--db", str(self.db_path), "--json",
        ])
        out_rd = io.StringIO()
        with redirect_stdout(out_rd):
            rc_rd = handle_board_read_land_commands("read", ns_rd)
        self.assertEqual(rc_rd, 0)
        rd_payload = json.loads(out_rd.getvalue())
        self.assertTrue(rd_payload["ok"])
        self.assertEqual(rd_payload["fleet_id"], "flt_cli_1")
        self.assertEqual(rd_payload["messages"], [])
        self.assertEqual((db.get_member("flt_cli_1", "monitor") or {})["last_read_seq"], m1["seq"])

    def test_fleet_status_negative_cases_emit_no_hint(self) -> None:
        for argv in (["fleet", "status"], ["fleet", "status", "--bogus"]):
            with self.subTest(argv=argv):
                err = io.StringIO()
                try:
                    with redirect_stderr(err):
                        self.parser.parse_args(argv)
                except SystemExit:
                    pass
                self.assertNotIn("board-status --fleet", err.getvalue())

    def test_fleet_status_with_fleet_flag_prints_hint_and_exits_2(self) -> None:
        for argv, expected_hint in (
            (["fleet", "status", "--fleet", "flt_123"], "agyis fleet board-status --fleet flt_123"),
            (["fleet", "status", "--fleet-id=flt_456"], "agyis fleet board-status --fleet flt_456"),
            (["fleet", "status", "--fleet"], "agyis fleet board-status"),
        ):
            with self.subTest(argv=argv):
                err = io.StringIO()
                with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
                    self.parser.parse_args(argv)
                self.assertEqual(ctx.exception.code, 2)
                self.assertIn(expected_hint, err.getvalue())

    def test_zero_ms_latency_preserved_and_edge_cases(self) -> None:
        from harness.fleet.board_wakeups import _event_relay_latency_ms
        from harness.fleet.board_views import _hydrate_message

        # 0.0 ms latency preserved on retry
        db = FleetBoardDB(self.db_path)
        flt = db.create_fleet("Zero MS", fleet_id="flt_z0")
        msg = db.post_message(flt["fleet_id"], "coordinator", "ping")
        rec1 = db.record_relay_telemetry(flt["fleet_id"], msg["seq"], latency_ms=0.0, delivered_at="2026-01-01T00:00:00Z")
        rec2 = db.record_relay_telemetry(flt["fleet_id"], msg["seq"], latency_ms=42.5, delivered_at="2026-01-01T00:01:00Z")
        assert rec1 is not None and rec2 is not None
        self.assertEqual(rec1["relay_latency_ms"], 0.0)
        self.assertEqual(rec2["relay_latency_ms"], 0.0)
        self.assertEqual(rec2["delivered_at"], "2026-01-01T00:00:00Z")

        # Malformed relay_latency_ms in legacy mentions_json does not crash hydration
        hyd = _hydrate_message({"seq": 1, "text": "x", "kind": "post", "mentions_json": '{"relay_latency_ms": "bad"}'})
        self.assertIsNone(hyd["relay_latency_ms"])

        # _event_relay_latency_ms edge cases
        now_dt = datetime(2026, 6, 1, 12, 0, 10, tzinfo=timezone.utc)
        now_ep = now_dt.timestamp()
        self.assertEqual(_event_relay_latency_ms(None, now_ep), 0.0)
        self.assertEqual(_event_relay_latency_ms("   ", now_ep), 0.0)
        self.assertEqual(_event_relay_latency_ms("2026-06-01T12:00:05+00:00", now_ep), 5000.0)
        self.assertEqual(_event_relay_latency_ms("2026-06-01T12:00:08", now_ep), 2000.0)
        self.assertEqual(_event_relay_latency_ms("2026-06-01T12:00:20Z", now_ep), 0.0)
        self.assertEqual(_event_relay_latency_ms("not-a-timestamp", now_ep), 0.0)
        self.assertEqual(_event_relay_latency_ms("2026-06-01T11:50:00Z", now_ep), 60_000.0)


class TestIssue202WaitEventRelayTelemetry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "board.db"
        self.db = FleetBoardDB(self.db_path)
        self.fid = "flt_wait_tel_202"
        self.db.create_fleet("Wait Event Telemetry", fleet_id=self.fid)
        self.db.upsert_member(self.fid, "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member(self.fid, "worker-a", role="worker", state="working")

    def test_wait_for_board_event_records_cli_wait_event_telemetry(self) -> None:
        old_ts = (datetime.now(timezone.utc) - timedelta(milliseconds=120)).isoformat().replace("+00:00", "Z")
        msg = self.db.post_message(self.fid, "worker-a", "@coordinator [done] finished slice")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE fleet_messages SET created_at = ? WHERE seq = ?", (old_ts, msg["seq"]))
            conn.commit()
        finally:
            conn.close()

        res = wait_for_board_event(
            self.db,
            self.fid,
            since=0,
            target="coordinator",
            timeout=1.0,
            clock=lambda: 100.0,
            sleeper=lambda _s: None,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["events"]), 1)
        ev = res["events"][0]
        self.assertIsNotNone(ev.get("delivered_at"))
        self.assertGreaterEqual(float(ev.get("relay_latency_ms") or 0.0), 0.0)

        persisted = self.db.read_messages(self.fid, seqs=[msg["seq"]])[0]
        self.assertFalse(persisted["direct_peer"])
        self.assertIsNotNone(persisted["delivered_at"])
        self.assertGreaterEqual(float(persisted["relay_latency_ms"]), 0.0)

    def test_wait_for_board_event_survives_telemetry_sqlite_error(self) -> None:
        msg = self.db.post_message(self.fid, "worker-a", "@coordinator [done] resilient wake")
        orig_record = self.db.record_relay_telemetry

        def _boom(*_args: object, **_kwargs: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        self.db.record_relay_telemetry = _boom  # type: ignore[method-assign]
        try:
            res = wait_for_board_event(
                self.db,
                self.fid,
                since=0,
                target="coordinator",
                timeout=1.0,
                clock=lambda: 100.0,
                sleeper=lambda _s: None,
            )
        finally:
            self.db.record_relay_telemetry = orig_record  # type: ignore[method-assign]
        self.assertTrue(res["ok"])
        self.assertEqual(res["events"][0]["seq"], msg["seq"])


if __name__ == "__main__":
    unittest.main()
