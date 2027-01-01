# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit & contract tests for stale monitor cursor watchdog (#198)."""

from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import unittest

import pytest

pytestmark = pytest.mark.unit

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver, WorkerHandle, apply_stream_event
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.board_stream import execute_activity_post, prepare_activity_update
from harness.fleet.mcp_tools import FleetToolsContext, _handle_read
from harness.fleet.monitor_watchdog import (
    DEFAULT_STALE_CURSOR_HARD_STEPS,
    DEFAULT_STALE_CURSOR_HARD_TOKENS,
    DEFAULT_STALE_CURSOR_WARN_STEPS,
    DEFAULT_STALE_CURSOR_WARN_TOKENS,
    STALE_CURSOR_HALT_REASON,
    evaluate_monitor_cursor,
    is_monitor_member,
    record_member_read_cursor,
)


class _DummyServer:
    def __init__(self, ctx: FleetToolsContext) -> None:
        self._fleet_context = ctx
        self._allow_remote_http = False

    def _build_result(self, text: str, payload: dict) -> dict:
        return {"text": text, "data": payload}


class TestMonitorWatchdogPure(unittest.TestCase):
    def test_is_monitor_member(self) -> None:
        self.assertTrue(is_monitor_member("monitor", "watcher"))
        self.assertTrue(is_monitor_member("MONITOR", "x"))
        self.assertTrue(is_monitor_member("worker", "monitor"))
        self.assertTrue(is_monitor_member("worker", "fleet-monitor"))
        self.assertTrue(is_monitor_member("worker", "monitor-2"))
        self.assertTrue(is_monitor_member("worker", "fleet-monitor-12"))
        self.assertFalse(is_monitor_member("worker", "builder-1"))
        self.assertFalse(is_monitor_member("coordinator", "coordinator"))
        self.assertFalse(is_monitor_member("worker", "monitoring-app"))

    def test_evaluate_non_monitor_and_inactive_states(self) -> None:
        worker = {"name": "builder-1", "role": "worker", "state": "working", "last_read_seq": 0, "steps": 999, "tokens_used": 999_999}
        v_w = evaluate_monitor_cursor(worker, head_seq=10)
        self.assertFalse(v_w["is_monitor"])
        self.assertEqual(v_w["severity"], "ok")
        self.assertFalse(v_w["should_halt"])
        for st in ("stopped", "killed", "done"):
            mon = {"name": "monitor", "role": "monitor", "state": st, "last_read_seq": 0, "steps": 500, "tokens_used": 500_000}
            v_m = evaluate_monitor_cursor(mon, head_seq=10)
            self.assertTrue(v_m["is_monitor"])
            self.assertEqual(v_m["severity"], "ok")

    def test_evaluate_warn_dedup_halt_and_idle_burn_cap(self) -> None:
        mon = {
            "name": "monitor",
            "role": "monitor",
            "state": "working",
            "last_read_seq": 2,
            "steps": DEFAULT_STALE_CURSOR_WARN_STEPS,
            "tokens_used": 1000,
            "metadata": {},
        }
        v_warn = evaluate_monitor_cursor(mon, head_seq=5)
        self.assertEqual(v_warn["severity"], "warn")
        self.assertTrue(v_warn["should_post_warning"])
        self.assertFalse(v_warn["should_halt"])
        self.assertEqual(v_warn["cursor_lag"], 3)

        mon_warned = {**mon, "metadata": {"cursor_warned_at": "2026-01-01T00:00:00Z", "cursor_warned_read_seq": 2}}
        v_dedup = evaluate_monitor_cursor(mon_warned, head_seq=5)
        self.assertEqual(v_dedup["severity"], "warn")
        self.assertFalse(v_dedup["should_post_warning"])

        mon_halt = {**mon_warned, "tokens_used": DEFAULT_STALE_CURSOR_HARD_TOKENS}
        v_halt = evaluate_monitor_cursor(mon_halt, head_seq=5)
        self.assertEqual(v_halt["severity"], "halt")
        self.assertTrue(v_halt["should_halt"])

        mon_halted = {
            **mon_halt,
            "metadata": {
                **mon_warned["metadata"],
                "cursor_halted_at": "2026-01-01T00:01:00Z",
                "cursor_halted_read_seq": 2,
            },
        }
        self.assertFalse(evaluate_monitor_cursor(mon_halted, head_seq=5)["should_halt"])

        # Pure idle-loop runaway burn at 2x hard cap with zero cursor lag
        mon_idle = {
            "name": "monitor",
            "role": "monitor",
            "state": "working",
            "last_read_seq": 5,
            "steps": DEFAULT_STALE_CURSOR_HARD_STEPS * 2,
            "tokens_used": DEFAULT_STALE_CURSOR_WARN_TOKENS,
            "metadata": {},
        }
        v_idle = evaluate_monitor_cursor(mon_idle, head_seq=5)
        self.assertEqual(v_idle["severity"], "halt")
        self.assertTrue(v_idle["should_halt"])
        self.assertEqual(v_idle["cursor_lag"], 0)
        self.assertEqual(v_idle["reason"], "silent_burn_hard_cap")

    def test_prepare_activity_update_monotonic_last_read_seq(self) -> None:
        cur = {"state": "working", "steps": 10, "tokens_used": 1000, "last_read_seq": 7}
        kw, err = prepare_activity_update({"last_read_seq": 3}, cur)
        self.assertIsNone(err)
        assert kw is not None
        self.assertEqual(kw["last_read_seq"], 7)


class TestMonitorWatchdogIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.db = FleetBoardDB(self.tmp_dir / "board.db")
        self.fleet = self.db.create_fleet("Watchdog Test", fleet_id="fleet_wd")
        self.fid = self.fleet["fleet_id"]
        self.db.upsert_member(self.fid, "coordinator", role="coordinator", state="waiting")
        self.db.upsert_member(self.fid, "monitor", role="monitor", state="working", steps=0, tokens_used=0)
        self.db.post_message(self.fid, "coordinator", "msg 1")
        self.db.post_message(self.fid, "coordinator", "msg 2")
        self.db.post_message(self.fid, "coordinator", "msg 3")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_member_read_cursor_and_read_only_read_messages(self) -> None:
        # read_messages itself stays strictly read-only
        msgs = self.db.read_messages(self.fid, since=0)
        self.assertEqual(len(msgs), 3)
        self.assertEqual((self.db.get_member(self.fid, "monitor") or {})["last_read_seq"], 0)

        self.db.update_member_activity(
            self.fid, "monitor", steps=60, tokens_used=80_000,
            metadata_patch={"cursor_warned_at": "2026-01-01T00:00:00Z", "cursor_warned_read_seq": 0},
        )
        updated = record_member_read_cursor(self.db, self.fleet["fleet_id"], "monitor", max_returned_seq=2, since=0, head_seq=3)
        assert updated is not None
        self.assertEqual(updated["last_read_seq"], 2)
        self.assertEqual(updated["metadata"]["steps_at_last_read"], 60)
        self.assertEqual(updated["metadata"]["tokens_at_last_read"], 80_000)
        self.assertEqual(updated["metadata"]["cursor_warned_at"], "")
        self.assertIsNone(updated["metadata"]["cursor_warned_read_seq"])

        # Does not regress
        same = record_member_read_cursor(self.db, self.fid, "monitor", max_returned_seq=1, since=1, head_seq=3)
        assert same is not None
        self.assertEqual(same["last_read_seq"], 2)

        # Advances to min(since, head_seq) when since > cur_read_seq and no msgs returned
        adv = record_member_read_cursor(self.db, self.fid, "monitor", max_returned_seq=0, since=99, head_seq=3)
        assert adv is not None
        self.assertEqual(adv["last_read_seq"], 3)

        self.assertIsNone(record_member_read_cursor(self.db, self.fid, "nonexistent", max_returned_seq=3))
        self.assertIsNone(record_member_read_cursor(self.db, self.fid, "", max_returned_seq=3))

    def test_activity_post_warns_once_halts_and_surfaces_alerts(self) -> None:
        code, payload, _ = execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "steps": 55, "tokens_used": 1000},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(code, 200)
        self.assertEqual(payload["monitor_watchdog"]["severity"], "warn")
        stalls = [m for m in self.db.read_messages(self.fid, since=0) if m["kind"] == "stall"]
        self.assertEqual(len(stalls), 1)
        self.assertIn("@coordinator [stall]", stalls[0]["text"])

        # Second warn tick at same read_seq is deduped
        execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "steps": 60, "tokens_used": 2000},
            fallback_fleet_id=self.fid,
        )
        stalls = [m for m in self.db.read_messages(self.fid, since=0) if m["kind"] == "stall"]
        self.assertEqual(len(stalls), 1)

        # Board snapshot & status table surface stale cursor alert
        snap = self.db.build_board_snapshot(self.fid)
        self.assertTrue(any(a["kind"] == "monitor_stale_cursor" for a in snap["alerts"]))
        table = self.db.read_status_table(self.fid)
        mon_row = next(m for m in table["members"] if m["name"] == "monitor")
        self.assertTrue(mon_row["cursor_stale"])
        self.assertGreater(mon_row["cursor_lag"], 0)
        self.assertIn("[STALE #0/", table["markdown"])

        # Hard cap halts monitor cleanly
        code_h, payload_h, _ = execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "steps": 105, "tokens_used": 160_000},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(code_h, 200)
        self.assertEqual(payload_h["member"]["state"], "stopped")
        self.assertEqual(payload_h["member"]["metadata"]["halt_reason"], STALE_CURSOR_HALT_REASON)
        stalls = [m for m in self.db.read_messages(self.fid, since=0) if m["kind"] == "stall"]
        self.assertEqual(len(stalls), 2)

    def test_apply_stream_event_halt_and_non_deadlocking_driver_halt(self) -> None:
        halt_calls: list[tuple[str, str, str]] = []
        handle = WorkerHandle(fleet_id=self.fid, worker_name="monitor", node_alias="local", role="monitor", state="working")
        apply_stream_event(
            self.db, self.fid, "monitor",
            {"kind": "step_update", "state": "working", "steps": 55, "tokens_used": 10_000},
            handle=handle,
            on_cursor_halt=lambda f, w, r: halt_calls.append((f, w, r)),
        )
        self.assertEqual(len(halt_calls), 0)
        apply_stream_event(
            self.db, self.fid, "monitor",
            {"kind": "step_update", "state": "working", "steps": 120, "tokens_used": 160_000},
            handle=handle,
            on_cursor_halt=lambda f, w, r: halt_calls.append((f, w, r)),
        )
        self.assertEqual(halt_calls, [(self.fid, "monitor", STALE_CURSOR_HALT_REASON)])
        self.assertEqual(handle.state, "stopped")
        self.assertEqual((self.db.get_member(self.fid, "monitor") or {})["state"], "stopped")

        # Verify FleetBoardDriver._spawn_cursor_halt executes off-thread without deadlock
        driver = FleetBoardDriver(self.db, auto_start_broker=False, enable_peer_relay=False)
        done = threading.Event()
        orig_suspend = driver.suspend_worker

        def _fake_suspend(fid: str, w: str, *, reason: str = "") -> dict:
            try:
                return orig_suspend(fid, w, reason=reason)
            finally:
                done.set()

        driver.suspend_worker = _fake_suspend  # type: ignore[method-assign]
        driver._spawn_cursor_halt(self.fid, "monitor", STALE_CURSOR_HALT_REASON)
        self.assertTrue(done.wait(timeout=1.0))

    def test_server_read_and_mcp_read_advance_cursor(self) -> None:
        srv = FleetBoardServer(
            host="127.0.0.1", port=0, mode="ephemeral", db_path=self.db.db_path,
            broker_file=self.tmp_dir / "broker.json", token_file=self.tmp_dir / "tokens.json",
        )
        try:
            code, res = srv.handle_board_read({"fleet_id": [self.fid], "since": ["0"], "agent": ["monitor"]}, fallback_fleet_id=self.fid)
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(res["head_seq"], 3)
            self.assertEqual((self.db.get_member(self.fid, "monitor") or {})["last_read_seq"], 3)
        finally:
            srv.stop()

        # Verify fleet_read MCP tool schema declares status.default is False
        from harness.fleet.mcp_tools import build_fleet_tool_definitions
        defs = {
            d["name"]: d
            for d in build_fleet_tool_definitions(
                lambda name, desc, props, meta, **kw: {"name": name, "inputSchema": {"properties": props}}
            )
        }
        self.assertIs(defs["fleet_read"]["inputSchema"]["properties"]["status"]["default"], False)

        # Verify _collect_monitor_cursor_alerts emits error severity for halt and warning for warn
        from harness.fleet.board_views import _collect_monitor_cursor_alerts
        halt_alerts = _collect_monitor_cursor_alerts(
            [{"name": "monitor", "role": "monitor", "state": "working", "last_read_seq": 0, "steps": 120, "tokens_used": 160_000, "metadata": {}}],
            head_seq=5,
        )
        self.assertEqual(len(halt_alerts), 1)
        self.assertEqual(halt_alerts[0]["severity"], "error")

        # Post a new message and read via MCP _handle_read with agent="monitor"
        self.db.post_message(self.fid, "coordinator", "msg 4")
        ctx = FleetToolsContext(board_db=self.db, auto_launch=False)
        srv_dummy = _DummyServer(ctx)
        res_mcp = _handle_read(srv_dummy, {"fleet_id": self.fid, "since": 3, "agent": "monitor"}, lambda m: {"ok": False, "error": m})
        self.assertTrue(res_mcp["data"]["ok"])
        self.assertEqual((self.db.get_member(self.fid, "monitor") or {})["last_read_seq"], 4)

    def test_post_halt_events_do_not_resurrect_and_revive_clears_halt(self) -> None:
        # Halt monitor via stale cursor cap
        code_h, payload_h, _ = execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "steps": 105, "tokens_used": 160_000},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(code_h, 200)
        self.assertEqual(payload_h["member"]["state"], "stopped")

        # Late HTTP activity post without advancing last_read_seq keeps state="stopped"
        code_post, payload_post, _ = execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "activity": "late tick"},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(code_post, 200)
        self.assertTrue(payload_post["ok"])
        self.assertEqual(payload_post["member"]["state"], "stopped")

        # Late stream event keeps state="stopped" and does NOT fire on_cursor_halt again
        halt_calls: list[tuple[str, str, str]] = []
        apply_stream_event(
            self.db, self.fid, "monitor",
            {"kind": "step_update", "state": "working", "activity": "late pipe bytes"},
            on_cursor_halt=lambda f, w, r: halt_calls.append((f, w, r)),
        )
        self.assertEqual(halt_calls, [])
        self.assertEqual((self.db.get_member(self.fid, "monitor") or {})["state"], "stopped")

        # Explicit revive clears halt metadata & resets baselines
        from harness.fleet.mcp_tools_lifecycle import execute_fleet_revive
        rev = execute_fleet_revive(self.db, self.fid, "monitor", model="gemini-4-neon")
        self.assertTrue(rev["ok"])
        after_rev = self.db.get_member(self.fid, "monitor")
        assert after_rev is not None
        self.assertEqual(after_rev["state"], "waiting")
        self.assertEqual(after_rev["requested_model"], "gemini-4-neon")
        self.assertEqual(after_rev["effective_model"], "")
        self.assertEqual(after_rev["metadata"]["cursor_halted_at"], "")
        self.assertEqual(after_rev["metadata"]["cursor_halted_read_seq"], -1)

    def test_http_last_read_seq_advance_clears_warn_and_rearms_alert(self) -> None:
        # Trigger warning at seq 0
        execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "steps": 55, "tokens_used": 1000},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(len([m for m in self.db.read_messages(self.fid, since=0) if m["kind"] == "stall"]), 1)

        # Advance cursor via HTTP activity post to seq 2
        code_adv, payload_adv, _ = execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "last_read_seq": 2, "steps": 60, "tokens_used": 2000},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(code_adv, 200)
        self.assertTrue(payload_adv["ok"])
        self.assertEqual(payload_adv["member"]["metadata"]["steps_at_last_read"], 60)
        self.assertEqual(payload_adv["member"]["metadata"]["cursor_warned_at"], "")

        # Real stall after baseline reset warns again
        execute_activity_post(
            self.db, {"fleet_id": self.fid, "member": "monitor", "state": "working", "steps": 115, "tokens_used": 3000},
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(len([m for m in self.db.read_messages(self.fid, since=0) if m["kind"] == "stall"]), 2)

    def test_build_snapshot_alerts_with_empty_messages_page(self) -> None:
        # Advance cursor to 0 while head_seq is 3 and steps >= warn threshold
        self.db.update_member_activity(self.fid, "monitor", state="working", steps=60, tokens_used=1000)
        snap = self.db.build_board_snapshot(self.fid, since=999)
        self.assertEqual(snap["messages"], [])
        self.assertTrue(any(a["kind"] == "monitor_stale_cursor" for a in snap["alerts"]))

    def test_remote_board_read_serializes_agent_query_param(self) -> None:
        from harness.fleet.board_client import remote_board_read
        import unittest.mock as mock

        captured: list[dict] = []

        def _fake_http(board_url: str, token: str, method: str, endpoint: str, *, query: dict | None = None, **kwargs: object) -> dict:
            captured.append(dict(query or {}))
            return {"ok": True, "messages": []}

        with mock.patch("harness.fleet.board_client._request_board_json", side_effect=_fake_http):
            remote_board_read("http://127.0.0.1:40625", "tok", fleet_id=self.fid, since=0, agent="monitor")
            remote_board_read("http://127.0.0.1:40625", "tok", fleet_id=self.fid, since=0, agent="   ")
        self.assertEqual(captured[0].get("agent"), "monitor")
        self.assertNotIn("agent", captured[1])


if __name__ == "__main__":
    unittest.main()
