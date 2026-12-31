# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit & integration tests for Direct Sidecar -> MCP Peer-to-Peer
`@worker` Wakeup Relay (`harness.fleet.peer_relay`, `FleetBoardDriver`, and
`fleet_post` MCP deduplication).
"""

from __future__ import annotations

import gc
import inspect
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import unittest
from unittest.mock import patch

import harness.fleet.board_driver as board_driver_mod
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver, WakeupCoalescer, WorkerHandle
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.mcp_tools import FleetToolsContext
from harness.fleet.peer_relay import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_RELAY_POLL_INTERVAL_S,
    IDLE_BACKOFF_AFTER_SECONDS,
    IDLE_POLL_INTERVAL_SECONDS,
    MAX_RELAY_DEDUP,
    MAX_RELAY_LATENCY_MS,
    PeerWakeupRelay,
    _compute_relay_latency_ms,
    format_peer_followup,
)
from harness.gui.mcp_app import MCPAppServer
from tests._ci_timing import ci_budget


class _FakeAliveProc:
    """Hermetic duck-typed live subprocess handle with in-memory StringIO stdin."""

    def __init__(self) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.terminated = False

    def poll(self) -> Optional[int]:
        return 0 if self.terminated else None

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.terminated = True

    def wait(self, timeout: Optional[float] = None) -> int:
        self.terminated = True
        return 0


def _read_stdin_events(proc: _FakeAliveProc) -> List[Dict[str, Any]]:
    """Return all parsed NDJSON events written so far to a fake worker's stdin."""
    events: List[Dict[str, Any]] = []
    for raw in proc.stdin.getvalue().splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def _read_user_turns(proc: _FakeAliveProc) -> List[Dict[str, Any]]:
    """Return only `event == 'user'` NDJSON turns from a fake worker's stdin."""
    return [ev for ev in _read_stdin_events(proc) if ev.get("event") == "user"]


def _wait_until(
    predicate: Callable[[], bool],
    *,
    timeout: float = 0.8,
    interval: float = 0.005,
) -> bool:
    """Tightly poll `predicate()` until truthy or bounded `timeout` expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _cleanup_temp_dir(tmp: tempfile.TemporaryDirectory[str]) -> None:
    """Clean up temp dir with bounded GC + retry for delayed Win32 SQLite handle release."""
    if sys.platform != "win32":
        tmp.cleanup()
        return
    last_exc: Optional[PermissionError] = None
    for attempt in range(10):
        gc.collect()
        try:
            tmp.cleanup()
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt < 9:
                time.sleep(0.05)
    if last_exc is not None:
        raise last_exc


class _FleetRelayTestBase(unittest.TestCase):
    """Shared hermetic temp directory + isolated environment fixture."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(_cleanup_temp_dir, self._tmp)
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.cfg_dir = self.root / "cfg"
        self.data_dir = self.root / "data"
        self.brain_dir = self.root / "brain"
        self.ws = self.root / "repo"
        for directory in (self.state_dir, self.cfg_dir, self.data_dir, self.brain_dir, self.ws):
            directory.mkdir(parents=True, exist_ok=True)
        self.board_db = FleetBoardDB(self.root / "board.db")
        self.token_file = self.root / "tokens.json"
        self.broker_file = self.root / "broker.json"

        self._env = patch.dict(
            os.environ,
            {
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DATA_DIR": str(self.data_dir),
                "AGYIS_FLEET_BOARD_DB": str(self.board_db.db_path),
                "AGYIS_FLEET_BOARD_URL": "",
                "AGYIS_FLEET_TOKEN": "",
                "AGYIS_FLEET_ID": "",
                "AGYIS_FLEET_WORKER": "",
                "AGYIS_FLEET_BROKER_FILE": str(self.broker_file),
                "AGYIS_FLEET_TOKEN_FILE": str(self.token_file),
                "AGYIS_FLEET_NODES_FILE": "",
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FEATURES": "",
                "AGYIS_FLEET_BOARD_V1": "",
                "AGYIS_FEATURE_FLEET_BOARD_V1": "",
                "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "",
            },
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def _make_driver(
        self,
        *,
        enable_peer_relay: bool = True,
        peer_relay_poll_interval: float = 0.02,
        popen_factory: Optional[Callable[..., Any]] = None,
    ) -> FleetBoardDriver:
        driver = FleetBoardDriver(
            self.board_db,
            anchor_port=40912,
            broker_file=self.broker_file,
            token_file=self.token_file,
            popen_factory=popen_factory,
            enable_peer_relay=enable_peer_relay,
            peer_relay_poll_interval=peer_relay_poll_interval,
        )
        self.addCleanup(driver.close)
        return driver

    def _register_stream_worker(
        self,
        driver: FleetBoardDriver,
        fleet_id: str,
        worker_name: str,
        *,
        channels: Optional[Sequence[str]] = None,
        node_alias: str = "gpu-node",
        role: str = "worker",
    ) -> Tuple[WorkerHandle, _FakeAliveProc]:
        self.board_db.upsert_member(
            fleet_id,
            worker_name,
            node_alias=node_alias,
            role=role,
            transport="headless_stream",
            state="waiting",
            channels=channels,
        )
        proc = _FakeAliveProc()
        handle = WorkerHandle(
            fleet_id=fleet_id,
            worker_name=worker_name,
            node_alias=node_alias,
            transport="headless_stream",
            proc=proc,
            stdin=proc.stdin,
            stdout=proc.stdout,
            stderr=proc.stderr,
            state="waiting",
        )
        driver.registry.register(handle)
        return handle, proc


class TestPeerWakeupRelayUnit(_FleetRelayTestBase):
    """Direct unit tests for `harness.fleet.peer_relay` constants, dedup, cursors, and idle-skip."""

    def test_constants_and_format_peer_followup(self) -> None:
        self.assertEqual(MAX_RELAY_DEDUP, 1024)
        self.assertEqual(DEFAULT_POLL_INTERVAL_SECONDS, 0.04)
        self.assertEqual(DEFAULT_RELAY_POLL_INTERVAL_S, 0.04)
        self.assertEqual(IDLE_POLL_INTERVAL_SECONDS, 0.20)
        self.assertEqual(IDLE_BACKOFF_AFTER_SECONDS, 10.0)
        self.assertEqual(MAX_RELAY_LATENCY_MS, 60000.0)

        self.assertEqual(
            format_peer_followup({"seq": 7, "agent": "alice", "channel": "backend", "text": "@bob check"}),
            "[FLEET-BOARD #7 alice #backend] @bob check",
        )
        self.assertEqual(
            format_peer_followup({"seq": 8, "agent": "alice", "channel": "", "text": "@bob hi"}),
            "[FLEET-BOARD #8 alice #main] @bob hi",
        )
        self.assertEqual(
            format_peer_followup({"seq": 9, "agent": "alice", "channel": None, "text": "@bob yo"}),
            "[FLEET-BOARD #9 alice #main] @bob yo",
        )
        self.assertEqual(
            format_peer_followup({"seq": 10, "agent": "alice", "text": "@bob default"}),
            "[FLEET-BOARD #10 alice #main] @bob default",
        )

    def test_max_relay_dedup_bounded_eviction(self) -> None:
        # 1) Small explicit max_dedup=4 verifies strict LRU eviction order
        small = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: {},
            deliver_fn=lambda *_a, **_kw: {"ok": True},
            poll_interval_s=0.02,
            max_dedup=4,
        )
        for seq in (1, 2, 3, 4):
            self.assertTrue(small.mark_delivered("flt_dedup", "bob", seq))
            self.assertTrue(small.is_delivered("flt_dedup", "Bob", seq))

        # Re-marking existing seq=1 returns False and refreshes its recency (so seq=2 is now oldest)
        self.assertFalse(small.mark_delivered("flt_dedup", "BOB", 1))
        self.assertTrue(small.mark_delivered("flt_dedup", "bob", 5))

        self.assertFalse(small.is_delivered("flt_dedup", "bob", 2))
        self.assertTrue(small.is_delivered("flt_dedup", "bob", 1))
        self.assertTrue(small.is_delivered("flt_dedup", "bob", 3))
        self.assertTrue(small.is_delivered("flt_dedup", "bob", 4))
        self.assertTrue(small.is_delivered("flt_dedup", "bob", 5))

        # 2) Default relay (MAX_RELAY_DEDUP == 1024): inserting >1024 entries evicts oldest, keeps newest
        default_relay = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: {},
            deliver_fn=lambda *_a, **_kw: {"ok": True},
            poll_interval_s=0.02,
        )
        overflow = 25
        total = MAX_RELAY_DEDUP + overflow
        for seq in range(1, total + 1):
            self.assertTrue(default_relay.mark_delivered("flt_cap", "bob", seq))

        # Oldest 25 entries evicted; newest 1024 entries remain delivered
        self.assertFalse(default_relay.is_delivered("flt_cap", "bob", 1))
        self.assertFalse(default_relay.is_delivered("flt_cap", "bob", overflow))
        self.assertTrue(default_relay.is_delivered("flt_cap", "bob", overflow + 1))
        self.assertTrue(default_relay.is_delivered("flt_cap", "bob", total))
        # Evicted key can be marked delivered again
        self.assertTrue(default_relay.mark_delivered("flt_cap", "bob", 1))

    def test_idle_skipping_when_active_targets_empty(self) -> None:
        fid = "flt_idle"
        self.board_db.create_fleet("Idle Skip", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.upsert_member(fid, "bob", transport="headless_stream", state="waiting")
        self.board_db.post_message(fid, "alice", "@bob should not be queried")

        targets_state: Dict[str, List[str]] = {}
        delivered: List[Tuple[str, str, str, Optional[int]]] = []
        relay = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: targets_state,
            deliver_fn=lambda f, w, txt, seq=None: (delivered.append((f, w, txt, seq)) or {"ok": True}),
            poll_interval_s=0.02,
        )

        with patch.object(self.board_db, "read_messages", wraps=self.board_db.read_messages) as spy_read:
            self.assertEqual(relay.poll_once(), 0)
            targets_state[fid] = []
            self.assertEqual(relay.poll_once(), 0)
            self.assertEqual(spy_read.call_count, 0)

        self.assertEqual(relay.stats()["polls"], 0)
        self.assertEqual(relay.stats()["relayed_count"], 0)
        self.assertEqual(delivered, [])

        # Idempotent start() / stop() lifecycle and explicit cursor seeding
        self.assertEqual(relay.seed_fleet_cursor("flt_explicit", cursor=42), 42)
        self.assertEqual(relay.seed_fleet_cursor("flt_explicit", cursor=99), 42)
        self.assertFalse(relay.is_running())
        self.assertTrue(relay.start())
        self.assertFalse(relay.start())
        self.assertTrue(relay.is_running())
        relay.stop(timeout=0.5)
        self.assertFalse(relay.is_running())
        relay.stop(timeout=0.5)

    def test_seed_cursor_mark_delivered_skip_and_error_accounting(self) -> None:
        fid = "flt_unit"
        self.board_db.create_fleet("Unit Relay", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.upsert_member(fid, "alice", transport="headless_stream", state="waiting")
        self.board_db.upsert_member(fid, "bob", transport="headless_stream", state="waiting")

        pre_msg = self.board_db.post_message(fid, "alice", "@bob pre-registration message")
        delivered: List[Tuple[str, str, str, Optional[int]]] = []
        fail_next = {"mode": "ok"}

        def _deliver(f: str, w: str, txt: str, seq: Optional[int] = None) -> Dict[str, Any]:
            if fail_next["mode"] == "false":
                return {"ok": False, "error": "pipe closed"}
            if fail_next["mode"] == "raise":
                raise RuntimeError("boom")
            delivered.append((f, w, txt, seq))
            return {"ok": True}

        relay = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: {fid: ["bob"]},
            deliver_fn=_deliver,
            poll_interval_s=0.02,
        )
        seeded = relay.seed_fleet_cursor(fid)
        self.assertEqual(seeded, pre_msg["seq"])

        # Pre-registration message is skipped because cursor started at pre_msg["seq"]
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(delivered, [])

        # Pre-marked (bob, seq) increments dedup_skips and is not delivered again
        dedup_msg = self.board_db.post_message(fid, "alice", "@bob already delivered locally")
        self.assertTrue(relay.mark_delivered(fid, "bob", dedup_msg["seq"]))
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(delivered, [])
        self.assertGreaterEqual(relay.stats()["dedup_skips"], 1)

        # Fresh message delivers cleanly and increments relayed_count
        live_msg = self.board_db.post_message(fid, "alice", "@bob fresh turn")
        self.assertEqual(relay.poll_once(), 1)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0], (fid, "bob", format_peer_followup(live_msg), live_msg["seq"]))
        self.assertEqual(relay.stats()["relayed_count"], 1)

        # Delivery failures (ok=False and raised exception) count in errors without crashing
        fail_next["mode"] = "false"
        self.board_db.post_message(fid, "alice", "@bob trigger ok false")
        self.assertEqual(relay.poll_once(), 0)
        fail_next["mode"] = "raise"
        self.board_db.post_message(fid, "alice", "@bob trigger exception")
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(relay.stats()["errors"], 2)


class TestFleetBoardDriverPeerRelay(_FleetRelayTestBase):
    """Integration tests for `FleetBoardDriver`'s lazy `PeerWakeupRelay` and NDJSON stdin delivery."""

    def test_remote_post_delivers_followup_ndjson_and_ignores_brief(self) -> None:
        fid = "flt_remote"
        self.board_db.create_fleet("Remote Relay", fleet_id=fid, repo_root=str(self.ws))
        driver = self._make_driver(enable_peer_relay=True, peer_relay_poll_interval=0.02)
        assert driver.peer_relay is not None
        self.assertFalse(driver.peer_relay.is_running())

        _h_alice, alice_proc = self._register_stream_worker(driver, fid, "alice")
        _h_bob, bob_proc = self._register_stream_worker(driver, fid, "bob")
        self.assertTrue(driver.peer_relay.is_running())

        # kind="brief" must be ignored by PeerWakeupRelay
        self.board_db.post_message(fid, "coordinator", "@bob initial assignment brief", kind="brief")
        # Remote peer post written directly to SQLite board_db (as FleetBoardServer does)
        msg = self.board_db.post_message(fid, "alice", "@bob check the diff")

        self.assertTrue(
            _wait_until(lambda: len(_read_user_turns(bob_proc)) >= 1, timeout=0.8),
            "Timed out waiting for PeerWakeupRelay to deliver @bob turn",
        )
        # Ensure one extra poll never delivers the brief or duplicates msg
        driver.peer_relay.poll_once()

        bob_turns = _read_user_turns(bob_proc)
        self.assertEqual(len(bob_turns), 1)
        self.assertEqual(
            bob_turns[0],
            {
                "event": "user",
                "message": {"content": f"[FLEET-BOARD #{msg['seq']} alice #main] @bob check the diff"},
            },
        )
        self.assertEqual(_read_user_turns(alice_proc), [])

    def test_spawn_headless_stream_worker_lazily_starts_relay(self) -> None:
        fid = "flt_spawn"
        self.board_db.create_fleet("Spawn Lazy Relay", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.upsert_member(fid, "alice", transport="headless_stream", state="waiting")
        self.board_db.upsert_member(fid, "bob", transport="headless_stream", state="waiting")
        launched: List[_FakeAliveProc] = []

        def _fake_popen(_argv: List[str], **_kwargs: Any) -> _FakeAliveProc:
            proc = _FakeAliveProc()
            launched.append(proc)
            return proc

        driver = self._make_driver(
            enable_peer_relay=True,
            peer_relay_poll_interval=0.02,
            popen_factory=_fake_popen,
        )
        assert driver.peer_relay is not None
        self.assertFalse(driver.peer_relay.is_running())

        local_node = FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)
        driver.spawn_headless_stream_worker(fid, "bob", local_node, brief="initial brief")
        self.assertTrue(driver.peer_relay.is_running())
        self.assertEqual(len(launched), 1)
        self.assertEqual(len(_read_user_turns(launched[0])), 1)

        msg = self.board_db.post_message(fid, "alice", "@bob review tests")
        self.assertTrue(
            _wait_until(lambda: len(_read_user_turns(launched[0])) >= 2, timeout=0.8),
            "Timed out waiting for PeerWakeupRelay delivery after spawn_headless_stream_worker",
        )
        turns = _read_user_turns(launched[0])
        self.assertEqual(len(turns), 2)
        self.assertEqual(
            turns[1]["message"]["content"],
            f"[FLEET-BOARD #{msg['seq']} alice #main] @bob review tests",
        )

    def test_prefix_and_channel_targeting(self) -> None:
        fid = "flt_targets"
        self.board_db.create_fleet("Targeting", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.create_channel(fid, "backend", topic="API & DB")
        self.board_db.create_channel(fid, "frontend", topic="UI")

        driver = self._make_driver(enable_peer_relay=True, peer_relay_poll_interval=0.02)
        assert driver.peer_relay is not None

        _, alice_proc = self._register_stream_worker(driver, fid, "alice")
        _, w1_proc = self._register_stream_worker(driver, fid, "worker-1")
        _, w2_proc = self._register_stream_worker(driver, fid, "worker-2")
        _, backend_proc = self._register_stream_worker(driver, fid, "backend-dev", channels=["backend"])
        _, frontend_proc = self._register_stream_worker(driver, fid, "frontend-dev", channels=["frontend"])

        # 1) @prefix wakes numbered workers worker-1 and worker-2 only
        m_prefix = self.board_db.post_message(fid, "alice", "@worker sync your worktrees")
        self.assertTrue(
            _wait_until(
                lambda: len(_read_user_turns(w1_proc)) == 1 and len(_read_user_turns(w2_proc)) == 1,
                timeout=0.8,
            ),
            "Timed out waiting for @worker prefix wakeup on worker-1 and worker-2",
        )
        expected_prefix = f"[FLEET-BOARD #{m_prefix['seq']} alice #main] @worker sync your worktrees"
        self.assertEqual(_read_user_turns(w1_proc)[0]["message"]["content"], expected_prefix)
        self.assertEqual(_read_user_turns(w2_proc)[0]["message"]["content"], expected_prefix)
        self.assertEqual(_read_user_turns(backend_proc), [])
        self.assertEqual(_read_user_turns(frontend_proc), [])
        self.assertEqual(_read_user_turns(alice_proc), [])

        # 2) @#channel wakes subscribed #backend worker and does NOT wake #frontend or #main workers
        m_chan = self.board_db.post_message(fid, "alice", "@#backend schema ready", channel="backend")
        self.assertTrue(
            _wait_until(lambda: len(_read_user_turns(backend_proc)) == 1, timeout=0.8),
            "Timed out waiting for @#backend channel wakeup",
        )
        driver.peer_relay.poll_once()

        self.assertEqual(
            _read_user_turns(backend_proc)[0]["message"]["content"],
            f"[FLEET-BOARD #{m_chan['seq']} alice #backend] @#backend schema ready",
        )
        self.assertEqual(_read_user_turns(frontend_proc), [])
        self.assertEqual(len(_read_user_turns(w1_proc)), 1)
        self.assertEqual(len(_read_user_turns(w2_proc)), 1)
        self.assertEqual(_read_user_turns(alice_proc), [])

    def test_self_mention_and_all_broadcast_suppression(self) -> None:
        fid = "flt_self"
        self.board_db.create_fleet("Self Mention", fleet_id=fid, repo_root=str(self.ws))
        driver = self._make_driver(enable_peer_relay=True, peer_relay_poll_interval=0.02)
        assert driver.peer_relay is not None

        _, alice_proc = self._register_stream_worker(driver, fid, "alice")
        _, bob_proc = self._register_stream_worker(driver, fid, "bob")

        self.board_db.post_message(fid, "alice", "@alice self")
        m_all = self.board_db.post_message(fid, "alice", "@all ping")

        self.assertTrue(
            _wait_until(lambda: len(_read_user_turns(bob_proc)) == 1, timeout=0.8),
            "Timed out waiting for @all broadcast delivery to bob",
        )
        driver.peer_relay.poll_once()

        # Sender alice must NEVER receive her own @alice or @all message
        self.assertEqual(_read_user_turns(alice_proc), [])
        bob_turns = _read_user_turns(bob_proc)
        self.assertEqual(len(bob_turns), 1)
        self.assertEqual(
            bob_turns[0]["message"]["content"],
            f"[FLEET-BOARD #{m_all['seq']} alice #main] @all ping",
        )

    def test_driver_close_stops_relay_cleanly_and_disable_flag(self) -> None:
        fid = "flt_lifecycle"
        self.board_db.create_fleet("Lifecycle", fleet_id=fid, repo_root=str(self.ws))

        # 1) Enabled relay starts lazily and driver.close() stops it cleanly within <1.0s
        default_stop_timeout = inspect.signature(PeerWakeupRelay.stop).parameters["timeout"].default
        self.assertGreaterEqual(default_stop_timeout, 2.0)
        driver = self._make_driver(enable_peer_relay=True, peer_relay_poll_interval=0.02)
        assert driver.peer_relay is not None
        self._register_stream_worker(driver, fid, "bob")
        self.assertTrue(driver.peer_relay.is_running())

        t0 = time.monotonic()
        driver.close()
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, ci_budget(1.0))
        self.assertFalse(driver.peer_relay.is_running())
        # Second close() is idempotent
        driver.close()
        self.assertFalse(driver.peer_relay.is_running())

        # 2) enable_peer_relay=False disables relay cleanly while deliver_followup still works
        disabled_driver = self._make_driver(enable_peer_relay=False)
        self.assertIsNone(disabled_driver.peer_relay)
        _, bob_disabled_proc = self._register_stream_worker(disabled_driver, fid, "bob-disabled")
        self.assertIsNone(disabled_driver.peer_relay)

        res = disabled_driver.deliver_followup(fid, "bob-disabled", "direct turn", seq=1)
        self.assertTrue(res["ok"])
        self.assertEqual(len(_read_user_turns(bob_disabled_proc)), 1)
        disabled_driver.close()


class TestMcpFleetPostRelayDedup(_FleetRelayTestBase):
    """Verify local MCP `fleet_post` + `PeerWakeupRelay` never double-deliver `(worker, seq)`."""

    def test_local_mcp_fleet_post_and_peer_relay_deduplicate_strictly(self) -> None:
        fid = "flt_mcp_dedup"
        self.board_db.create_fleet("MCP Dedup", fleet_id=fid, coordinator_cid="cid-coord", repo_root=str(self.ws))
        jobs_db = FleetJobsDB(self.root / "jobs.db")

        # Use 0.25s poll interval so local fleet_post delivers first deterministically,
        # then invoke relay.poll_once() synchronously to verify dedup_skips >= 1.
        coalescer = WakeupCoalescer(
            window_seconds=0.0,
            ls_sender=lambda _cid, _msg, _c: {"success": True, "transport_used": "agentapi"},
            board_db=self.board_db,
        )
        driver = FleetBoardDriver(
            self.board_db,
            anchor_port=40912,
            broker_file=self.broker_file,
            token_file=self.token_file,
            wakeup_coalescer=coalescer,
            enable_peer_relay=True,
            peer_relay_poll_interval=0.25,
        )
        self.addCleanup(driver.close)
        assert driver.peer_relay is not None

        # Verify the relay daemon starts on worker registration, then pause the background
        # thread before posting so local fleet_post deterministically delivers first instead
        # of racing the daemon between post_message() and deliver_followup() on slow CI.
        _, alice_proc = self._register_stream_worker(driver, fid, "alice")
        _, bob_proc = self._register_stream_worker(driver, fid, "bob")
        self.assertTrue(driver.peer_relay.is_running())
        driver.peer_relay.stop()

        ctx = FleetToolsContext(
            board_db=self.board_db,
            jobs_db=jobs_db,
            driver=driver,
            state_dir=self.state_dir,
            manifest=FleetManifest(
                anchor="anchor",
                nodes=[
                    FleetNode(alias="anchor", ssh_host="localhost", role="anchor", repo_roots=(str(self.ws),), is_local=True),
                    FleetNode(alias="gpu-node", ssh_host="gpu.example.test", role="worker", repo_roots=(str(self.ws),), is_local=True),
                ],
            ),
        )
        srv = MCPAppServer(
            brain_dir=self.brain_dir,
            workspace_root=self.ws,
            state_dir=self.state_dir,
            fleet_context=ctx,
        )

        resp = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "fleet_post",
                "arguments": {
                    "fleet_id": fid,
                    "agent": "alice",
                    "text": "@bob review the patch",
                    "channel": "main",
                },
            },
        })
        assert resp is not None
        result = resp["result"]
        self.assertNotIn("isError", result)
        seq = int(result["structuredContent"]["seq"])
        self.assertEqual(result["structuredContent"]["wake_targets"], ["bob"])

        # Local MCP fleet_post already delivered and marked (fid, "bob", seq)
        self.assertTrue(driver.peer_relay.is_delivered(fid, "bob", seq))
        self.assertEqual(len(_read_user_turns(bob_proc)), 1)

        # Running PeerWakeupRelay poll_once() MUST skip already-delivered (bob, seq)
        relayed = driver.peer_relay.poll_once()
        self.assertEqual(relayed, 0)
        self.assertGreaterEqual(driver.peer_relay.stats()["dedup_skips"], 1)

        # Even a direct follow-up call with the same seq is deduplicated
        dup_res = driver.deliver_followup(fid, "bob", f"[FLEET-BOARD #{seq} alice #main] @bob review the patch", seq=seq)
        self.assertTrue(dup_res.get("ok"))
        self.assertTrue(dup_res.get("deduplicated"))

        # Verify bob received EXACTLY ONE NDJSON turn and alice received 0
        bob_turns = _read_user_turns(bob_proc)
        self.assertEqual(len(bob_turns), 1)
        self.assertEqual(
            bob_turns[0]["message"]["content"],
            f"[FLEET-BOARD #{seq} alice #main] @bob review the patch",
        )
        self.assertEqual(_read_user_turns(alice_proc), [])


class TestPeerRelayConcurrencyRegressions(_FleetRelayTestBase):
    """Focused regression tests for P1-1 (cursor-seed/Turn-1 ordering) and P1-2 (cursor durability)."""

    def test_multi_fleet_seeds_cursor_before_visible_and_turn1_precedes_relay(self) -> None:
        fid_a, fid_b = "flt_race_a", "flt_race_b"
        self.board_db.create_fleet("Fleet A", fleet_id=fid_a, repo_root=str(self.ws))
        self.board_db.create_fleet("Fleet B", fleet_id=fid_b, repo_root=str(self.ws))
        self.board_db.upsert_member(fid_b, "alice", node_alias="node-a", transport="headless_stream", state="working")
        self.board_db.upsert_member(fid_b, "bob", node_alias="node-b", transport="headless_stream", state="working")
        # Historical post on Fleet B before bob spawns MUST NOT be replayed.
        hist = self.board_db.post_message(fid_b, "alice", "@bob historical before join")

        spawned_procs: List[_FakeAliveProc] = []
        observed_registered_during_brief: List[bool] = []
        observed_cursor_at_insert: List[Optional[int]] = []

        def _fake_popen(*_args: Any, **_kwargs: Any) -> _FakeAliveProc:
            proc = _FakeAliveProc()
            spawned_procs.append(proc)
            return proc

        driver = self._make_driver(peer_relay_poll_interval=0.02, popen_factory=_fake_popen)
        assert driver.peer_relay is not None

        # 1) Start relay via Fleet A so daemon thread is ALREADY running when Fleet B joins.
        self._register_stream_worker(driver, fid_a, "worker-a")
        self.assertTrue(driver.peer_relay.is_running())

        # Spy on register insertion point + Turn-1 send ordering.
        orig_on_register = driver.registry._on_register

        def _check_after_insert(h: WorkerHandle) -> None:
            if h.fleet_id == fid_b:
                observed_cursor_at_insert.append(driver.peer_relay._cursors.get(fid_b))  # type: ignore[union-attr]
            if orig_on_register is not None:
                orig_on_register(h)

        driver.registry._on_register = _check_after_insert
        orig_send = board_driver_mod.send_turn_to_worker

        def _spy_send(handle: WorkerHandle, content: str, **kwargs: Any) -> Dict[str, Any]:
            if handle.fleet_id == fid_b and content == "Turn-1 brief":
                observed_registered_during_brief.append(driver.registry.get(fid_b, "bob") is not None)
            return orig_send(handle, content, **kwargs)

        with patch.object(board_driver_mod, "send_turn_to_worker", side_effect=_spy_send):
            local_node = FleetNode(alias="local", ssh_host="localhost", role="worker", is_local=True)
            driver.spawn_headless_stream_worker(
                fid_b, "bob", local_node, brief="Turn-1 brief", workspace_path=str(self.ws),
            )

        self.assertEqual(observed_registered_during_brief, [False])
        self.assertEqual(observed_cursor_at_insert, [int(hist["seq"])])

        # Trigger synchronous poll: historical post MUST NOT be replayed.
        driver.peer_relay.poll_once()
        bob_proc = spawned_procs[0]
        turns = _read_user_turns(bob_proc)
        self.assertEqual([t["message"]["content"] for t in turns], ["Turn-1 brief"])

        # Live post after spawn arrives STRICTLY AFTER Turn-1 brief.
        live = self.board_db.post_message(fid_b, "alice", "@bob live followup")
        self.assertTrue(_wait_until(lambda: len(_read_user_turns(bob_proc)) >= 2, timeout=0.8))
        final_turns = [t["message"]["content"] for t in _read_user_turns(bob_proc)]
        self.assertEqual(
            final_turns,
            ["Turn-1 brief", f"[FLEET-BOARD #{live['seq']} alice #main] @bob live followup"],
        )

    def test_poll_fleet_retains_cursor_on_metadata_error_and_recovers(self) -> None:
        fid = "flt_meta_retry"
        self.board_db.create_fleet("Meta Retry", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.upsert_member(fid, "alice", node_alias="node-a", transport="headless_stream", state="working")
        self.board_db.upsert_member(fid, "bob", node_alias="node-b", transport="headless_stream", state="working")
        brief_msg = self.board_db.post_message(fid, "coordinator", "@bob initial brief", kind="brief")

        delivered: List[Tuple[str, str, str, int]] = []
        relay = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: {fid: ["bob"]},
            deliver_fn=lambda f, t, txt, seq=0: delivered.append((f, t, txt, int(seq))) or {"ok": True},
        )
        # Brief-only batch advances cursor past the brief without delivering.
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(relay._cursors.get(fid), int(brief_msg["seq"]))
        self.assertEqual(delivered, [])

        msg = self.board_db.post_message(fid, "alice", "@bob survive transient lock")

        orig_list_members = self.board_db.list_members
        calls = {"n": 0}

        def _flaky_list_members(fleet_id: str) -> List[Dict[str, Any]]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient sqlite lock")
            return orig_list_members(fleet_id)

        with patch.object(self.board_db, "list_members", side_effect=_flaky_list_members):
            self.assertEqual(relay.poll_once(), 0)
            self.assertEqual(relay.stats()["errors"], 1)
            self.assertEqual(relay._cursors.get(fid), int(brief_msg["seq"]))
            self.assertEqual(delivered, [])

            # Second poll recovers and delivers the wakeup, then advances cursor.
            self.assertEqual(relay.poll_once(), 1)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0][3], int(msg["seq"]))
            self.assertEqual(relay._cursors.get(fid), int(msg["seq"]))

            # Third poll is idempotent.
            self.assertEqual(relay.poll_once(), 0)
            self.assertEqual(len(delivered), 1)

    def test_seed_fleet_cursor_transient_error_does_not_poison_cursor(self) -> None:
        fid = "flt_seed_retry"
        self.board_db.create_fleet("Seed Retry", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.post_message(fid, "alice", "history 1")
        m2 = self.board_db.post_message(fid, "alice", "history 2")

        relay = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: {},
            deliver_fn=lambda *_a, **_kw: {"ok": True},
        )
        orig_read = self.board_db.read_messages
        calls = {"n": 0}

        def _flaky_read(*args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient sqlite busy")
            return orig_read(*args, **kwargs)

        with patch.object(self.board_db, "read_messages", side_effect=_flaky_read):
            self.assertEqual(relay.seed_fleet_cursor(fid), 0)
            self.assertEqual(relay.stats()["errors"], 1)
            self.assertNotIn(fid, relay._cursors)

            # Subsequent retry seeds properly to m2["seq"] instead of staying poisoned at 0.
            self.assertEqual(relay.seed_fleet_cursor(fid), int(m2["seq"]))
            self.assertEqual(relay._cursors[fid], int(m2["seq"]))

    def test_direct_peer_hydration_and_record_peer_relay_telemetry(self) -> None:
        fid = "flt_direct_obs"
        self.board_db.create_fleet("Direct Peer Obs", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.create_channel(fid, "backend", topic="API")
        self.board_db.create_channel(fid, "coord-only", topic="Coordinator only")
        self.board_db.upsert_member(fid, "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        self.board_db.upsert_member(fid, "worker-a", role="worker", state="working", channels=["main"])
        self.board_db.upsert_member(fid, "worker-b", role="worker", state="waiting", channels=["main"])
        self.board_db.upsert_member(fid, "backend-dev", role="worker", state="waiting", channels=["main", "backend"])

        # 1) worker-a -> @worker-b hydrates direct_peer=True and peer_targets=["worker-b"]
        m_peer = self.board_db.post_message(fid, "worker-a", "@worker-b check parser diff")
        self.assertTrue(m_peer["direct_peer"])
        self.assertEqual(m_peer["peer_targets"], ["worker-b"])
        self.assertIsNone(m_peer["relay_latency_ms"])
        reread_peer = self.board_db.read_messages(fid, seqs=[m_peer["seq"]])[0]
        self.assertTrue(reread_peer["direct_peer"])
        self.assertEqual(reread_peer["peer_targets"], ["worker-b"])
        self.assertIsNone(reread_peer["relay_latency_ms"])

        # 2) worker-a -> @#backend with non-coordinator subscriber hydrates direct_peer=True
        m_ch = self.board_db.post_message(fid, "worker-a", "@#backend schema updated", channel="backend")
        self.assertTrue(m_ch["direct_peer"])
        self.assertEqual(m_ch["peer_targets"], ["backend-dev"])

        # 3) worker-a -> @#coord-only (no non-coordinator subscribers) hydrates direct_peer=False
        m_ch_coord = self.board_db.post_message(fid, "worker-a", "@#coord-only fyi")
        self.assertFalse(m_ch_coord["direct_peer"])
        self.assertEqual(m_ch_coord["peer_targets"], [])

        # 4) coordinator posts (both brief and regular post) -> direct_peer=False
        m_coord_brief = self.board_db.post_message(fid, "coordinator", "@worker-b initial brief", kind="brief")
        m_coord_post = self.board_db.post_message(fid, "coordinator", "@worker-b follow-up instruction")
        self.assertFalse(m_coord_brief["direct_peer"])
        self.assertEqual(m_coord_brief["peer_targets"], [])
        self.assertFalse(m_coord_post["direct_peer"])
        self.assertEqual(m_coord_post["peer_targets"], [])

        # 5) worker-a tagging only @coordinator or self -> direct_peer=False
        m_to_coord = self.board_db.post_message(fid, "worker-a", "@coordinator [done] all tests pass")
        m_self = self.board_db.post_message(fid, "worker-a", "@worker-a note to self")
        self.assertFalse(m_to_coord["direct_peer"])
        self.assertEqual(m_to_coord["peer_targets"], [])
        self.assertFalse(m_self["direct_peer"])
        self.assertEqual(m_self["peer_targets"], [])

        # 6) record_peer_relay_telemetry merges targets, rounds latency, and returns None for missing seq
        updated = self.board_db.record_peer_relay_telemetry(
            fid, m_peer["seq"], targets=["worker-b", "backend-dev"], latency_ms=14.37,
        )
        assert updated is not None
        self.assertTrue(updated["direct_peer"])
        self.assertEqual(updated["peer_targets"], ["worker-b", "backend-dev"])
        self.assertEqual(updated["relay_latency_ms"], 14.4)
        self.assertIsNone(self.board_db.record_peer_relay_telemetry(fid, 999999, targets=["worker-b"], latency_ms=5.0))

    def test_worker_all_broadcast_is_not_direct_peer_and_relay_preserves_flag(self) -> None:
        fid = "flt_all_not_direct"
        self.board_db.create_fleet("Broadcast Guard", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.create_channel(fid, "backend", topic="API")
        self.board_db.upsert_member(fid, "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        driver = self._make_driver(enable_peer_relay=True, peer_relay_poll_interval=0.02)
        assert driver.peer_relay is not None

        self._register_stream_worker(driver, fid, "worker-a")
        _, b_proc = self._register_stream_worker(driver, fid, "worker-b", channels=["main", "backend"])
        _, c_proc = self._register_stream_worker(driver, fid, "worker-c", channels=["main"])

        # 1) Pure worker @all broadcast -> direct_peer=False, peer_targets=[] even after relay delivers to b and c
        m_all = self.board_db.post_message(fid, "worker-a", "@all pause edits for rebase")
        self.assertTrue(m_all["broadcast"])
        self.assertFalse(m_all["direct_peer"])
        self.assertEqual(m_all["peer_targets"], [])
        driver.notify_peer_relay()
        self.assertTrue(
            _wait_until(
                lambda: len(_read_user_turns(b_proc)) >= 1
                and len(_read_user_turns(c_proc)) >= 1
                and self.board_db.read_messages(fid, seqs=[m_all["seq"]])[0].get("relay_latency_ms") is not None,
                timeout=ci_budget(0.5, win_multiplier=4.0),
            ),
            "Timed out waiting for @all relay delivery",
        )
        driver.peer_relay.poll_once()
        re_all = self.board_db.read_messages(fid, seqs=[m_all["seq"]])[0]
        self.assertFalse(re_all["direct_peer"])
        self.assertEqual(re_all["peer_targets"], [])
        self.assertIsNotNone(re_all["relay_latency_ms"])
        self.assertGreaterEqual(re_all["relay_latency_ms"], 0.0)
        self.assertTrue(re_all["delivered_at"])

        # 2) Mixed @all + explicit @worker-b -> direct_peer=True with ONLY ["worker-b"] (excludes broadcast-only worker-c)
        from unittest.mock import patch
        m_mix = self.board_db.post_message(fid, "worker-a", "@all @worker-b lead the rebase")
        self.assertTrue(m_mix["broadcast"])
        self.assertTrue(m_mix["direct_peer"])
        self.assertEqual(m_mix["peer_targets"], ["worker-b"])
        with patch.object(self.board_db, "record_peer_relay_telemetry", wraps=self.board_db.record_peer_relay_telemetry) as spy_peer:
            driver.notify_peer_relay()
            self.assertTrue(
                _wait_until(
                    lambda: len(_read_user_turns(b_proc)) >= 2
                    and len(_read_user_turns(c_proc)) >= 2
                    and self.board_db.read_messages(fid, seqs=[m_mix["seq"]])[0].get("relay_latency_ms") is not None,
                    timeout=ci_budget(0.5, win_multiplier=4.0),
                ),
                "Timed out waiting for mixed @all @worker-b relay telemetry",
            )
            self.assertTrue(any(c.args[1] == m_mix["seq"] for c in spy_peer.call_args_list))
        re_mix = self.board_db.read_messages(fid, seqs=[m_mix["seq"]])[0]
        self.assertTrue(re_mix["direct_peer"])
        self.assertEqual(re_mix["peer_targets"], ["worker-b"])
        self.assertIsNotNone(re_mix["relay_latency_ms"])

        # 3) Mixed @all + @#backend -> direct_peer=True with ONLY backend subscriber ["worker-b"]
        m_mix_ch = self.board_db.post_message(fid, "worker-a", "@all @#backend check migration")
        self.assertTrue(m_mix_ch["direct_peer"])
        self.assertEqual(m_mix_ch["peer_targets"], ["worker-b"])

    def test_notify_sub_100ms_delivery_records_latency_and_idle_backoff(self) -> None:
        fid = "flt_notify_fast"
        self.board_db.create_fleet("Fast Notify", fleet_id=fid, repo_root=str(self.ws))
        self.board_db.upsert_member(fid, "coordinator", role="coordinator", state="waiting", local=True)
        # Deliberately huge poll interval (5.0s) so ONLY notify() can deliver in <100ms!
        driver = self._make_driver(enable_peer_relay=True, peer_relay_poll_interval=5.0)
        assert driver.peer_relay is not None

        self._register_stream_worker(driver, fid, "worker-a")
        _, bob_proc = self._register_stream_worker(driver, fid, "worker-b")
        self.assertTrue(
            _wait_until(
                lambda: driver.peer_relay.stats()["polls"] >= 1,
                timeout=ci_budget(0.5, win_multiplier=4.0),
            )
        )

        # Verify coordinator post delivered by relay NEVER flips direct_peer to True
        coord_msg = self.board_db.post_message(fid, "coordinator", "@worker-b coordinator ping")
        driver.notify_peer_relay()
        self.assertTrue(
            _wait_until(
                lambda: len(_read_user_turns(bob_proc)) >= 1
                and self.board_db.read_messages(fid, seqs=[coord_msg["seq"]])[0].get("relay_latency_ms") is not None,
                timeout=ci_budget(0.5, win_multiplier=4.0),
            ),
            "Timed out waiting for coordinator relay telemetry",
        )
        coord_hydrated = self.board_db.read_messages(fid, seqs=[coord_msg["seq"]])[0]
        self.assertFalse(coord_hydrated["direct_peer"])
        self.assertEqual(coord_hydrated["peer_targets"], [])
        self.assertIsNotNone(coord_hydrated["relay_latency_ms"])
        self.assertGreaterEqual(coord_hydrated["relay_latency_ms"], 0.0)
        self.assertTrue(coord_hydrated["delivered_at"])

        # Direct peer post + notify() MUST deliver in <100ms and persist relay_latency_ms into board.db
        peer_msg = self.board_db.post_message(fid, "worker-a", "@worker-b immediate peer wakeup")
        t0 = time.monotonic()
        driver.peer_relay.notify()
        self.assertTrue(
            _wait_until(lambda: len(_read_user_turns(bob_proc)) >= 2, timeout=ci_budget(0.2), interval=0.002),
            "PeerWakeupRelay.notify() failed to wake within 200ms",
        )
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertLess(elapsed_ms, ci_budget(100.0), f"notify() delivery took {elapsed_ms:.1f}ms (expected <100ms)")

        # Wait briefly for telemetry write right after deliver_fn returns
        self.assertTrue(
            _wait_until(
                lambda: self.board_db.read_messages(fid, seqs=[peer_msg["seq"]])[0].get("relay_latency_ms") is not None,
                timeout=ci_budget(0.5, win_multiplier=4.0),
                interval=0.002,
            ),
            "Timed out waiting for relay_latency_ms persistence in board.db",
        )
        hydrated = self.board_db.read_messages(fid, seqs=[peer_msg["seq"]])[0]
        self.assertTrue(hydrated["direct_peer"])
        self.assertEqual(hydrated["peer_targets"], ["worker-b"])
        self.assertIsInstance(hydrated["relay_latency_ms"], (int, float))
        self.assertGreaterEqual(hydrated["relay_latency_ms"], 0.0)
        self.assertLessEqual(hydrated["relay_latency_ms"], ci_budget(MAX_RELAY_LATENCY_MS))

        stats = driver.peer_relay.stats()
        self.assertIsNotNone(stats["last_latency_ms"])
        self.assertIsNotNone(stats["avg_latency_ms"])
        self.assertGreaterEqual(stats["avg_latency_ms"], 0.0)

        # Adaptive idle backoff & notify() reset (zero sleep)
        adaptive = PeerWakeupRelay(
            self.board_db,
            active_targets_fn=lambda: {},
            deliver_fn=lambda *_a, **_kw: {"ok": True},
        )
        self.assertEqual(adaptive._current_wait_interval(), DEFAULT_POLL_INTERVAL_SECONDS)
        adaptive._last_activity_mono -= IDLE_BACKOFF_AFTER_SECONDS + 1.0
        self.assertEqual(adaptive._current_wait_interval(), IDLE_POLL_INTERVAL_SECONDS)
        adaptive.notify()
        self.assertEqual(adaptive._current_wait_interval(), DEFAULT_POLL_INTERVAL_SECONDS)

        # Latency clamping and fallback when created_at is absent/invalid
        self.assertEqual(_compute_relay_latency_ms({}, 12.34), 12.3)
        self.assertEqual(_compute_relay_latency_ms({"created_at": "not-a-date"}, 7.89), 7.9)
        self.assertEqual(_compute_relay_latency_ms({"created_at": "2000-01-01T00:00:00Z"}, 5.0), MAX_RELAY_LATENCY_MS)
        self.assertEqual(_compute_relay_latency_ms({"created_at": "2099-01-01T00:00:00Z"}, 5.0), 0.0)


if __name__ == "__main__":
    unittest.main()
