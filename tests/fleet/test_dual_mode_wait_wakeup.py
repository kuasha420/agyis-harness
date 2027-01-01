#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Phase 1 Dual-Mode Zero-Token Liveness & Wakeup Overhaul."""

from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.commands.fleet_board import handle_board_read_land_commands, register_board_fleet_subparsers
from harness.crosstalk.crosstalk import steer_conversation
from harness.fleet.auto_resume import AutoResumeTracker
from harness.fleet.board_client import remote_board_post
from harness.fleet.board_db import FleetBoardDB, wait_for_board_event
from harness.fleet.board_driver import FleetBoardDriver, WorkerHandle
from harness.fleet.board_server import _touch_board_wake_sentinel
from harness.fleet.board_wakeups import WakeupCoalescer
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.mcp_tools import FleetToolsContext
from harness.gui.mcp_app import MCPAppServer
from harness.utils.conversation_api import call_ls_service
from tests._ci_timing import ci_budget


class _FakeAliveProc:
    def __init__(self) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self._rc: int | None = None

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        self._rc = 0

    def kill(self) -> None:
        self._rc = -9

    def wait(self, timeout: float | None = None) -> int:
        self._rc = 0 if self._rc is None else self._rc
        return self._rc


class TestDualModeWaitAndWakeup(unittest.TestCase):
    """Verify waiter leases, atomic CAS cursor, coalesced wait-event, timer coalescer, and hygiene."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.db = FleetBoardDB(self.root / "board.db")

    def test_waiter_lease_lifecycle_and_schema_migration(self) -> None:
        # Verify idempotent migration on an older DB missing last_woken_seq and coordinator_waiters
        legacy_path = self.root / "legacy.db"
        with contextlib.closing(sqlite3.connect(legacy_path)) as conn:
            with conn:
                conn.execute(
                    "CREATE TABLE fleets (fleet_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
                    "coordinator_cid TEXT NOT NULL DEFAULT '', repo_root TEXT NOT NULL DEFAULT '', "
                    "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active')"
                )
                conn.execute(
                    "INSERT INTO fleets VALUES ('flt_leg', 'Legacy', 'cid-leg', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 'active')"
                )
        leg_db = FleetBoardDB(legacy_path)
        leg_fleet = leg_db.get_fleet("flt_leg")
        self.assertIsNotNone(leg_fleet)
        self.assertEqual(leg_fleet["last_woken_seq"], 0)

        self.db.create_fleet("Lease Fleet", fleet_id="flt_lease", coordinator_cid="cid-lease")
        self.assertFalse(self.db.has_active_waiter("flt_lease", now=1000.0))

        row = self.db.register_waiter_lease("flt_lease", "w-1", pid=4242, since_seq=7, ttl_seconds=15.0, now=1000.0)
        self.assertEqual(row["waiter_id"], "w-1")
        self.assertEqual(row["pid"], 4242)
        self.assertEqual(row["since_seq"], 7)
        self.assertAlmostEqual(row["expires_at"], 1015.0, places=3)
        self.assertTrue(self.db.has_active_waiter("flt_lease", now=1010.0))

        self.assertTrue(self.db.refresh_waiter_lease("flt_lease", "w-1", since_seq=12, ttl_seconds=15.0, now=1010.0))
        self.assertFalse(self.db.refresh_waiter_lease("flt_lease", "nonexistent", ttl_seconds=15.0, now=1010.0))
        self.assertTrue(self.db.has_active_waiter("flt_lease", now=1024.5))

        # Expiry prunes stale leases cleanly
        self.assertFalse(self.db.has_active_waiter("flt_lease", now=1026.0))

        # Explicit release removes active lease idempotently
        self.db.register_waiter_lease("flt_lease", "w-2", pid=111, since_seq=12, ttl_seconds=15.0, now=2000.0)
        self.assertTrue(self.db.has_active_waiter("flt_lease", now=2001.0))
        self.assertTrue(self.db.release_waiter_lease("flt_lease", "w-2"))
        self.assertFalse(self.db.release_waiter_lease("flt_lease", "w-2"))
        self.assertFalse(self.db.has_active_waiter("flt_lease", now=2001.0))

    def test_claim_wake_cursor_atomic_race_single_winner(self) -> None:
        self.db.create_fleet("Race Fleet", fleet_id="flt_race", coordinator_cid="cid-race")
        n_threads = 10
        barrier = threading.Barrier(n_threads)
        wins: list[bool] = []
        lock = threading.Lock()

        def _racer() -> None:
            barrier.wait(timeout=2.0)
            won = self.db.claim_wake_cursor("flt_race", 42)
            with lock:
                wins.append(won)

        threads = [threading.Thread(target=_racer) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=3.0)

        self.assertEqual(len(wins), n_threads)
        self.assertEqual(sum(1 for w in wins if w), 1, f"Expected exactly 1 CAS winner, got {wins}")
        fleet = self.db.get_fleet("flt_race")
        assert fleet is not None
        self.assertEqual(fleet["last_woken_seq"], 42)
        self.assertFalse(self.db.claim_wake_cursor("flt_race", 42))
        self.assertFalse(self.db.claim_wake_cursor("flt_race", 41))
        self.assertTrue(self.db.claim_wake_cursor("flt_race", 43))

    def test_wakeup_coalescer_suppresses_while_waiter_active_and_falls_back_after_expiry(self) -> None:
        self.db.create_fleet("Gate Fleet", fleet_id="flt_gate", coordinator_cid="cid-coord-gate")
        self.db.upsert_member("flt_gate", "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member("flt_gate", "worker-a", role="worker", state="working")

        sent_calls: list[dict] = []

        def _fake_steer(target_cid: str, message: str, **kwargs: object) -> dict:
            sent_calls.append({"target_cid": target_cid, "message": message, **kwargs})
            return {"success": True, "transport_used": "agentapi"}

        coalescer = WakeupCoalescer(window_seconds=0.0, board_db=self.db)
        self.addCleanup(coalescer.close)
        m1 = self.db.post_message("flt_gate", "worker-a", "@coordinator [done] slice 1")

        # 1) Active waiter lease suppresses external push cleanly (zero double-wakeups!)
        self.db.register_waiter_lease("flt_gate", "waiter-live", pid=os.getpid(), since_seq=0, ttl_seconds=15.0)
        with patch("harness.fleet.board_wakeups.steer_conversation", side_effect=_fake_steer):
            sup = coalescer.enqueue("flt_gate", m1, force_flush=True)
        self.assertTrue(sup["ok"])
        self.assertTrue(sup["suppressed"])
        self.assertEqual(sup["mode"], "background_wait_event")
        self.assertEqual(len(sent_calls), 0)

        # 2) Once lease expires/releases, fallback claims cursor and pushes via SendAgentMessage (--title="Fleet update")
        self.db.release_waiter_lease("flt_gate", "waiter-live")
        with patch("harness.fleet.board_wakeups.steer_conversation", side_effect=_fake_steer):
            fb = coalescer.enqueue("flt_gate", m1, force_flush=True)
        self.assertTrue(fb["ok"])
        self.assertTrue(fb["flushed"])
        self.assertEqual(fb["mode"], "desktop_ls")
        self.assertEqual(len(sent_calls), 1)
        self.assertEqual(sent_calls[0]["target_cid"], "cid-coord-gate")
        self.assertEqual(sent_calls[0]["title"], "Fleet update")
        self.assertEqual(sent_calls[0]["intent"], "fleet_wake")

        # 3) Second coalescer instance seeing same seq is blocked by atomic claim_wake_cursor CAS
        coalescer2 = WakeupCoalescer(window_seconds=0.0, board_db=self.db)
        self.addCleanup(coalescer2.close)
        with patch("harness.fleet.board_wakeups.steer_conversation", side_effect=_fake_steer):
            dup = coalescer2.enqueue("flt_gate", m1, force_flush=True)
        self.assertFalse(dup["flushed"])
        self.assertTrue(dup["skipped"])
        self.assertEqual(dup["reason"], "already_claimed")
        self.assertEqual(len(sent_calls), 1)

    def test_real_daemon_timer_coalescing_without_force_flush(self) -> None:
        self.db.create_fleet("Timer Fleet", fleet_id="flt_timer", coordinator_cid="cid-timer")
        self.db.upsert_member("flt_timer", "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member("flt_timer", "w1", role="worker", state="working")
        self.db.upsert_member("flt_timer", "w2", role="worker", state="working")

        delivered_ev = threading.Event()
        delivered: list[tuple[str, str, dict]] = []

        def _fake_ls(cid: str, text: str, ctx: dict) -> dict:
            delivered.append((cid, text, ctx))
            delivered_ev.set()
            return {"success": True, "transport_used": "agentapi"}

        # Real daemon timer (no custom clock, no force_flush=True!)
        coalescer = WakeupCoalescer(
            window_seconds=0.25, fast_window_seconds=0.06, ls_sender=_fake_ls, board_db=self.db
        )
        self.addCleanup(coalescer.close)
        m1 = self.db.post_message("flt_timer", "w1", "@coordinator [done] part 1")
        m2 = self.db.post_message("flt_timer", "w2", "@coordinator [done] part 2")

        r1 = coalescer.enqueue("flt_timer", m1)
        r2 = coalescer.enqueue("flt_timer", m2)
        self.assertTrue(r1["queued"])
        self.assertFalse(r1["flushed"])
        self.assertTrue(r2["queued"])
        self.assertEqual(r2["pending_count"], 2)
        self.assertEqual(len(delivered), 0)

        self.assertTrue(delivered_ev.wait(timeout=ci_budget(1.0, win_multiplier=4.0)), "Daemon coalescing timer failed to fire")
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0][0], "cid-timer")
        self.assertEqual(delivered[0][2]["title"], "Fleet update")
        self.assertIn(f"seqs={m1['seq']},{m2['seq']}", delivered[0][1])

    def test_wait_for_board_event_sentinel_coalescing_lease_and_cli_flags(self) -> None:
        self.db.create_fleet("Waiter Fleet", fleet_id="flt_wait_real", coordinator_cid="cid-wait")
        self.db.upsert_member("flt_wait_real", "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member("flt_wait_real", "w1", role="worker", state="working")
        self.db.upsert_member("flt_wait_real", "w2", role="worker", state="working")
        base = self.db.post_message("flt_wait_real", "coordinator", "@w1 @w2 go", kind="brief")

        result_box: dict = {}
        lease_seen_active = threading.Event()

        coalesce_urgent = 0.35 if os.environ.get("CI") else 0.08
        coalesce_normal = 0.5 if os.environ.get("CI") else 0.2

        def _run_waiter() -> None:
            result_box["res"] = wait_for_board_event(
                self.db, "flt_wait_real", since=base["seq"], target="coordinator",
                timeout=2.0, poll_interval=0.15, sentinel_interval=0.015,
                coalesce_urgent=coalesce_urgent, coalesce_normal=coalesce_normal,
            )

        t = threading.Thread(target=_run_waiter, daemon=True)
        t.start()
        deadline = time.monotonic() + ci_budget(0.5, win_multiplier=4.0)
        while time.monotonic() < deadline:
            if self.db.has_active_waiter("flt_wait_real"):
                lease_seen_active.set()
                break
            time.sleep(0.01)
        self.assertTrue(lease_seen_active.is_set(), "wait_for_board_event did not register coordinator_waiters lease")

        # Post two rapid worker [done] events + touch board_wake.seq -> coalesced into ONE exit!
        m1 = self.db.post_message("flt_wait_real", "w1", "@coordinator [done] alpha")
        _touch_board_wake_sentinel(self.db.db_path, "flt_wait_real", m1["seq"])
        time.sleep(0.025)
        m2 = self.db.post_message("flt_wait_real", "w2", "@coordinator [done] beta")
        _touch_board_wake_sentinel(self.db.db_path, "flt_wait_real", m2["seq"])

        t.join(timeout=ci_budget(2.0, win_multiplier=3.0))
        res = result_box["res"]
        self.assertTrue(res["ok"])
        self.assertTrue(res["cursor_claimed"])
        self.assertEqual([ev["seq"] for ev in res["events"]], [m1["seq"], m2["seq"]])
        # Lease is cleanly released in finally on exit
        self.assertFalse(self.db.has_active_waiter("flt_wait_real"))
        fleet_after = self.db.get_fleet("flt_wait_real")
        assert fleet_after is not None
        self.assertEqual(fleet_after["last_woken_seq"], m2["seq"])

        # CLI wait-event --no-lease --coalesce-urgent 0.0 --json returns instant compact summary
        m3 = self.db.post_message("flt_wait_real", "w1", "@coordinator [done] gamma")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main([
                "fleet", "wait-event", "--fleet", "flt_wait_real", "--since", str(m2["seq"]),
                "--no-lease", "--coalesce-urgent", "0.0", "--coalesce-normal", "0.0",
                "--timeout", "0.2", "--db", str(self.db.db_path), "--json",
            ])
        self.assertEqual(rc, 0)
        cli_out = json.loads(buf.getvalue().strip())
        self.assertTrue(cli_out["ok"])
        self.assertEqual(cli_out["coalesced_count"], 1)
        self.assertEqual(cli_out["events"][0]["seq"], m3["seq"])
        self.assertFalse(self.db.has_active_waiter("flt_wait_real"))
        self.assertTrue(callable(register_board_fleet_subparsers) and callable(handle_board_read_land_commands))

    def test_mcp_init_session_auto_detects_coordinator_cid_from_env(self) -> None:
        ws = self.root / "ws"
        ws.mkdir()
        brain = self.root / "brain"
        brain.mkdir()
        state = self.root / "state"
        state.mkdir()
        ctx = FleetToolsContext(board_db=self.db, jobs_db=FleetJobsDB(self.root / "jobs.db"), state_dir=state)
        srv = MCPAppServer(brain_dir=brain, workspace_root=ws, state_dir=state, fleet_context=ctx)

        with patch.dict(os.environ, {"AGYIS_CONVERSATION_ID": "cid-from-agyis", "ANTIGRAVITY_CONVERSATION_ID": "cid-from-ag"}):
            resp = srv.handle_message({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "fleet_init_session", "arguments": {"title": "Env CID", "workspace_root": str(ws)}},
            })
        assert resp is not None
        sc = resp["result"]["structuredContent"]
        self.assertEqual(sc["fleet"]["coordinator_cid"], "cid-from-agyis")
        coord_mem = self.db.get_member(sc["fleet_id"], "coordinator")
        assert coord_mem is not None
        self.assertEqual(coord_mem["conversation_id"], "cid-from-agyis")

        # Fallback to ANTIGRAVITY_CONVERSATION_ID when AGYIS_CONVERSATION_ID is empty
        with patch.dict(os.environ, {"AGYIS_CONVERSATION_ID": "", "ANTIGRAVITY_CONVERSATION_ID": "cid-from-ag"}):
            resp2 = srv.handle_message({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "fleet_init_session", "arguments": {"title": "AG CID", "workspace_root": str(ws), "resume": False}},
            })
        assert resp2 is not None
        self.assertEqual(resp2["result"]["structuredContent"]["fleet"]["coordinator_cid"], "cid-from-ag")

        # Local fleet_post without LS env or active broker cleanly falls back without crashing
        fid_nb = resp2["result"]["structuredContent"]["fleet_id"]
        self.db.upsert_member(fid_nb, "w-nb", role="worker", state="working")
        no_broker_driver = FleetBoardDriver(
            self.db, broker_file=self.root / "missing_broker.json", token_file=self.root / "missing_tok.json",
            wakeup_coalescer=WakeupCoalescer(window_seconds=0.0, board_db=self.db), enable_peer_relay=False,
        )
        self.addCleanup(no_broker_driver.close)
        nb_srv = MCPAppServer(
            brain_dir=brain, workspace_root=ws, state_dir=state,
            fleet_context=FleetToolsContext(
                board_db=self.db, jobs_db=FleetJobsDB(self.root / "jobs.db"),
                driver=no_broker_driver, state_dir=state, allow_remote_http=False,
            ),
        )
        with patch.dict(os.environ, {"ANTIGRAVITY_AGENTAPI_EXE": "", "ANTIGRAVITY_LS_ADDRESS": "", "ANTIGRAVITY_CSRF_TOKEN": ""}):
            p_nb = nb_srv.handle_message({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "fleet_post", "arguments": {"fleet_id": fid_nb, "agent": "w-nb", "text": "@coordinator [done] no broker"}},
            })
        assert p_nb is not None
        self.assertNotIn("isError", p_nb["result"])
        self.assertEqual(p_nb["result"]["structuredContent"]["wakeup_dispatches"][0]["mode"], "cli_wait_event")
        no_broker_driver.close()
        self.assertTrue(no_broker_driver.wakeup._closed)

    def test_ephemeral_broker_and_auto_resume_stall_trigger_wakeup_and_sse(self) -> None:
        self.db.create_fleet("Stall Fleet", fleet_id="flt_stall", coordinator_cid="cid-stall")
        self.db.upsert_member("flt_stall", "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member("flt_stall", "w-stuck", role="worker", transport="headless_stream", state="waiting")

        wakes: list[tuple[str, str]] = []
        coalescer = WakeupCoalescer(
            window_seconds=0.0,
            ls_sender=lambda cid, text, _ctx: (wakes.append((cid, text)) or {"success": True, "transport_used": "agentapi"}),
            board_db=self.db,
        )
        now = [100.0]
        driver = FleetBoardDriver(
            self.db, auto_start_broker=True, broker_file=self.root / "ephem_broker.json",
            token_file=self.root / "ephem_tokens.json", wakeup_coalescer=coalescer,
            enable_peer_relay=False, max_auto_nudges=1, auto_nudge_cooldown_s=1.0, clock=lambda: now[0],
        )
        self.addCleanup(driver.close)
        info = driver.ensure_broker()
        self.assertEqual(info["mode"], "ephemeral")
        assert driver._ephemeral_broker is not None
        hub = driver._ephemeral_broker._event_hub
        v0 = hub.version

        # 1) Ephemeral broker POST with @coordinator [done] wakes coordinator (never dropped!)
        tok = driver.get_or_create_token("flt_stall")
        post_res = remote_board_post(info["url"], tok, fleet_id="flt_stall", agent="w-stuck", text="@coordinator [done] ephem ok")
        self.assertTrue(post_res["ok"])
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][0], "cid-stall")
        v1, ev1, closed1 = hub.wait_next(v0, timeout=0.3)
        self.assertFalse(closed1)
        self.assertIsNotNone(ev1)
        self.assertGreater(v1, v0)

        # 2) AutoResumeTracker._trigger_escalation posts [stall], publishes SSE tick, and wakes coordinator!
        proc = _FakeAliveProc()
        handle = WorkerHandle(
            fleet_id="flt_stall", worker_name="w-stuck", node_alias="local", transport="headless_stream",
            proc=proc, stdin=proc.stdin, state="waiting", turns_sent=1, auto_nudges_sent=1,
            last_dispatch_seq=int(post_res["seq"]), waiting_since_mono=90.0, _waiting_clock=driver._clock,
        )
        driver.registry.register(handle)
        actions = driver.check_auto_resume("flt_stall")
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"], "escalate")
        self.assertEqual(len(wakes), 2)
        self.assertIn("[stall]", wakes[1][1])
        v2, ev2, closed2 = hub.wait_next(v1, timeout=0.3)
        self.assertFalse(closed2)
        self.assertIsNotNone(ev2)
        assert ev2 is not None
        self.assertGreater(v2, v1)
        self.assertEqual(ev2["kind"], "stall")

        # 3) Direct AutoResumeTracker on_escalation callback invocation & driver.close() closes wakeup timer
        direct_calls: list[tuple[str, int]] = []
        tracker = AutoResumeTracker(
            self.db, lambda _h, _t, **_kw: {"ok": True}, max_auto_nudges=1, cooldown_s=0.0,
            clock=lambda: 200.0, on_escalation=lambda fid, m: direct_calls.append((fid, int(m["seq"]))),
        )
        self.db.upsert_member("flt_stall", "w-direct", role="worker", transport="headless_stream", state="waiting")
        h_direct = WorkerHandle(
            fleet_id="flt_stall", worker_name="w-direct", node_alias="local", transport="headless_stream",
            proc=_FakeAliveProc(), stdin=io.StringIO(), state="waiting", turns_sent=1, auto_nudges_sent=1,
            last_dispatch_seq=int(post_res["seq"]), waiting_since_mono=190.0, _waiting_clock=tracker._clock,
        )
        esc_direct = tracker.check_handle(h_direct)
        self.assertEqual(esc_direct["action"], "escalate")
        self.assertEqual(len(direct_calls), 1)
        self.assertEqual(direct_calls[0][0], "flt_stall")

        driver.close()
        self.assertTrue(driver.wakeup._closed)

    def test_fleet_wake_dirtyroom_exemption_and_codeium_csrf_header(self) -> None:
        # 1) intent="fleet_wake" allows .dirtyroom/ metadata summaries while still redacting secrets
        wake_dry = steer_conversation(
            "cid-target",
            "[FLEET-WAKE fleet=flt_1 seqs=9]\n- #9 w1 [done]: Verified .dirtyroom/ quarantine with token ghp_1234567890abcdefghijklmnop",
            title="Fleet update",
            caller_cid="fleet:flt_1",
            intent="fleet_wake",
            agentapi_exe="/usr/bin/agentapi",
            dry_run=True,
        )
        self.assertTrue(wake_dry["success"])
        self.assertFalse(wake_dry["blocked"])
        self.assertNotIn("ghp_1234567890", wake_dry["message_preview"])
        self.assertEqual(wake_dry["command"][:3], ["/usr/bin/agentapi", "send-message", "--title=Fleet update"])
        self.assertNotIn("--as-user", wake_dry["command"])

        # Non-wake steer MUST stay strictly blocked by D6 .dirtyroom/ guard
        steer_blocked = steer_conversation(
            "cid-target", "Please inspect .dirtyroom/secret.bin", intent="steer", dry_run=True
        )
        self.assertFalse(steer_blocked["success"])
        self.assertTrue(steer_blocked["blocked"])
        self.assertEqual(steer_blocked["reason"], "dirtyroom_leakage")

        # 2) call_ls_service sends x-codeium-csrf-token alongside x-antigravity-csrf-token
        captured_headers: dict[str, str] = {}

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                for k, v in self.headers.items():
                    captured_headers[k.lower()] = v
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = HTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        t.start()
        try:
            res = call_ls_service(
                "SendUserCascadeMessage",
                {"cascadeId": "cid-1", "items": [{"text": "hi"}]},
                ls_address=f"127.0.0.1:{httpd.server_address[1]}",
                csrf_token="csrf-tok-xyz",
                timeout=2.0,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(captured_headers.get("x-antigravity-csrf-token"), "csrf-tok-xyz")
            self.assertEqual(captured_headers.get("x-codeium-csrf-token"), "csrf-tok-xyz")
        finally:
            httpd.shutdown()
            httpd.server_close()
            t.join(timeout=1.0)


if __name__ == "__main__":
    unittest.main()
