# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Fast hermetic (<1.0s) verification for Wave 15 fleet latency & caching optimizations."""

from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Any, Callable, Dict, List, Optional, Sequence

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_server import FleetBoardServer, NODES_REFRESH_TTL_S, _touch_board_wake_sentinel
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.peer_relay import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    IDLE_POLL_INTERVAL_SECONDS,
    PeerWakeupRelay,
    STAT_SKIP_MAX_AGE_SECONDS,
    _stat_db_signature,
)
from harness.fleet.quota import (
    DEFAULT_QUOTA_CACHE_TTL_S,
    MAX_QUOTA_CACHE_BYTES,
    clear_quota_cache,
    evaluate_quota_gate,
    poll_agy_usage,
    resolve_quota_cache_path,
)
from harness.fleet.status import (
    _build_gpu_probe_snippet,
    build_node_probe_command,
    collect_fleet_status,
    parse_node_probe_output,
)
from harness.policy.models import AgyisPolicy, FleetPolicy
from tests._ci_timing import ci_budget


def _make_usage_runner(
    payload: Dict[str, Any],
    *,
    counter: Optional[List[int]] = None,
    returncode: int = 0,
    delay_s: float = 0.0,
    on_call: Optional[Callable[[], None]] = None,
) -> Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]:
    def _run(cmd: Sequence[str], _timeout: float) -> subprocess.CompletedProcess[str]:
        if counter is not None:
            counter.append(1)
        if on_call is not None:
            on_call()
        if delay_s > 0.0:
            time.sleep(delay_s)
        return subprocess.CompletedProcess(args=list(cmd), returncode=returncode, stdout=json.dumps(payload), stderr="")

    return _run


class _CountingBoardDB(FleetBoardDB):
    """Real SQLite FleetBoardDB subclass that counts SQLite read_messages / list_members calls."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self.read_messages_calls = 0
        self.fail_next_list_members = False

    def read_messages(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        self.read_messages_calls += 1
        return super().read_messages(*args, **kwargs)

    def list_members(self, fleet_id: str) -> List[Dict[str, Any]]:
        if self.fail_next_list_members:
            self.fail_next_list_members = False
            raise RuntimeError("transient sqlite busy")
        return super().list_members(fleet_id)


class _BarrierRemoteRunner:
    """Hermetic RemoteRunner stand-in proving parallel execution via barrier + timing."""

    def __init__(self, handler: Callable[[str], subprocess.CompletedProcess[str]]) -> None:
        self._handler = handler

    def run(
        self,
        target: str,
        remote_cmd: Optional[str] = None,
        **_kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        return self._handler(target)


class TestQuotaTTLCache(unittest.TestCase):
    """60s TTL quota cache: warm hits, expiry, refresh, fail-open, isolation, and symlink/corrupt hygiene."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cache_file = self.root / "fleet_quota_cache.json"
        clear_quota_cache()
        self.addCleanup(clear_quota_cache)

    def test_warm_cache_hit_dynamic_policy_and_disk_reload(self) -> None:
        self.assertEqual(DEFAULT_QUOTA_CACHE_TTL_S, 60.0)
        calls: List[int] = []
        now = [1_700_000_000.0]
        payload = {
            "pools": [
                {"name": "gemini-5h", "remaining_fraction": 0.14, "reset_time": "2026-12-26T18:00:00Z"},
                {"name": "3p-5h", "remaining_fraction": 0.60},
            ]
        }
        runner = _make_usage_runner(payload, counter=calls)
        policy_strict = AgyisPolicy(fleet=FleetPolicy(quota_soft_warn_pct=20.0, quota_hard_floor_pct=5.0))
        policy_loose = AgyisPolicy(fleet=FleetPolicy(quota_soft_warn_pct=10.0, quota_hard_floor_pct=2.0))
        policy_hard = AgyisPolicy(fleet=FleetPolicy(quota_soft_warn_pct=30.0, quota_hard_floor_pct=15.0))

        # Cold call populates 0600 disk cache + memory cache
        res1 = evaluate_quota_gate(
            policy=policy_strict,
            requested_effort="xhigh",
            runner=runner,
            use_cache=True,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(res1.decision, "soft_warn")
        self.assertEqual(res1.recommended_effort, "medium")
        self.assertTrue(self.cache_file.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.cache_file.stat().st_mode), 0o600)
        on_disk = json.loads(self.cache_file.read_text(encoding="utf-8"))
        self.assertTrue(on_disk["raw_ok"])
        self.assertEqual(on_disk["cached_at_epoch"], now[0])
        self.assertEqual(len(on_disk["pools"]), 2)

        # Warm memory hit (<5ms, zero extra runner calls) dynamically evaluates new policy / filter / force
        now[0] += 10.0
        t0 = time.perf_counter()
        res_loose = evaluate_quota_gate(
            policy=policy_loose,
            requested_effort="xhigh",
            runner=runner,
            use_cache=True,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, ci_budget(5.0), f"Warm quota cache hit took {elapsed_ms:.2f}ms (expected <5ms)")
        self.assertEqual(len(calls), 1)
        self.assertEqual(res_loose.decision, "allow")
        self.assertEqual(res_loose.recommended_effort, "xhigh")

        # Same warm cache dynamically reconstructs block vs allow_forced & pool_filter
        res_block = evaluate_quota_gate(
            policy=policy_hard,
            requested_effort="high",
            force=False,
            runner=runner,
            use_cache=True,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        res_force = evaluate_quota_gate(
            policy=policy_hard,
            requested_effort="high",
            force=True,
            runner=runner,
            use_cache=True,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        res_3p = evaluate_quota_gate(
            policy=policy_strict,
            pool_filter="3p",
            runner=runner,
            use_cache=True,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(res_block.decision, "block")
        self.assertFalse(res_block.allowed)
        self.assertEqual(res_force.decision, "allow_forced")
        self.assertTrue(res_force.forced)
        self.assertEqual(res_3p.decision, "allow")
        self.assertEqual(res_3p.remaining_pct, 60.0)

        # Simulate separate process (empty memory cache): reloads from disk cache without calling runner
        clear_quota_cache()
        snap_disk = poll_agy_usage(
            runner=runner,
            use_cache=True,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertTrue(snap_disk["available"])
        self.assertTrue(snap_disk["cached"])
        self.assertEqual(len(calls), 1)

    def test_ttl_expiry_env_override_and_refresh_bypass(self) -> None:
        calls: List[int] = []
        now = [1_700_000_000.0]
        current_frac = [0.75]

        def _dynamic_runner(cmd: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            calls.append(1)
            return subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0,
                stdout=json.dumps({"gemini": {"remaining_fraction": current_frac[0]}}),
                stderr="",
            )

        res1 = evaluate_quota_gate(
            runner=_dynamic_runner,
            use_cache=True,
            cache_ttl_s=30.0,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertEqual(res1.remaining_pct, 75.0)
        self.assertEqual(len(calls), 1)

        # Within TTL: refresh=True bypasses warm cache and refreshes disk cache
        current_frac[0] = 0.42
        now[0] += 5.0
        res_ref = evaluate_quota_gate(
            runner=_dynamic_runner,
            use_cache=True,
            refresh=True,
            cache_ttl_s=30.0,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertEqual(res_ref.remaining_pct, 42.0)
        self.assertEqual(len(calls), 2)

        # Subsequent warm call sees refreshed 42% value without calling runner
        now[0] += 5.0
        res_warm = evaluate_quota_gate(
            runner=_dynamic_runner,
            use_cache=True,
            cache_ttl_s=30.0,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertEqual(res_warm.remaining_pct, 42.0)
        self.assertEqual(len(calls), 2)

        # Advance past TTL -> cache expires and invokes runner
        current_frac[0] = 0.88
        now[0] += 31.0
        res_exp = evaluate_quota_gate(
            runner=_dynamic_runner,
            use_cache=True,
            cache_ttl_s=30.0,
            cache_path=self.cache_file,
            now_fn=lambda: now[0],
        )
        self.assertEqual(res_exp.remaining_pct, 88.0)
        self.assertEqual(len(calls), 3)

        # AGYIS_QUOTA_CACHE_TTL_S=0 disables caching cleanly
        orig_ttl = os.environ.get("AGYIS_QUOTA_CACHE_TTL_S")
        os.environ["AGYIS_QUOTA_CACHE_TTL_S"] = "0"
        try:
            current_frac[0] = 0.51
            res_zero = evaluate_quota_gate(
                runner=_dynamic_runner,
                use_cache=True,
                cache_path=self.cache_file,
                now_fn=lambda: now[0],
            )
            self.assertEqual(res_zero.remaining_pct, 51.0)
            self.assertEqual(len(calls), 4)
        finally:
            if orig_ttl is None:
                os.environ.pop("AGYIS_QUOTA_CACHE_TTL_S", None)
            else:
                os.environ["AGYIS_QUOTA_CACHE_TTL_S"] = orig_ttl

    def test_fail_open_not_cached_and_custom_runner_isolated(self) -> None:
        # 1) Fail-open error MUST NOT be cached
        fail_calls: List[int] = []

        def _failing_runner(cmd: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            fail_calls.append(1)
            return subprocess.CompletedProcess(args=list(cmd), returncode=1, stdout="", stderr="network error")

        g1 = evaluate_quota_gate(runner=_failing_runner, use_cache=True, cache_path=self.cache_file)
        g2 = evaluate_quota_gate(runner=_failing_runner, use_cache=True, cache_path=self.cache_file)
        self.assertTrue(g1.fail_open)
        self.assertTrue(g2.fail_open)
        self.assertEqual(len(fail_calls), 2)
        self.assertFalse(self.cache_file.exists())

        # 2) Custom runner WITHOUT use_cache=True bypasses cache read & write (zero cross-test pollution)
        orig_nodes = os.environ.get("AGYIS_FLEET_NODES_FILE")
        os.environ["AGYIS_FLEET_NODES_FILE"] = str(self.root / "fleet_nodes.json")
        try:
            default_cache = resolve_quota_cache_path(None)
            self.assertEqual(default_cache, (self.root / "fleet_quota_cache.json").resolve())
            calls_a: List[int] = []
            calls_b: List[int] = []
            r_a = evaluate_quota_gate(
                runner=_make_usage_runner({"gemini": {"remaining_fraction": 0.90}}, counter=calls_a)
            )
            r_b = evaluate_quota_gate(
                runner=_make_usage_runner({"gemini": {"remaining_fraction": 0.12}}, counter=calls_b)
            )
            self.assertEqual(r_a.remaining_pct, 90.0)
            self.assertEqual(r_b.remaining_pct, 12.0)
            self.assertEqual(len(calls_a), 1)
            self.assertEqual(len(calls_b), 1)
            self.assertFalse(default_cache.exists())
        finally:
            if orig_nodes is None:
                os.environ.pop("AGYIS_FLEET_NODES_FILE", None)
            else:
                os.environ["AGYIS_FLEET_NODES_FILE"] = orig_nodes

    def test_corrupt_oversized_and_symlink_cache_ignored_safely(self) -> None:
        calls: List[int] = []
        runner = _make_usage_runner({"gemini": {"remaining_fraction": 0.77}}, counter=calls)

        # 1) Corrupt JSON cache file -> ignored safely, runner invoked, overwritten cleanly
        self.cache_file.write_text("{corrupt json", encoding="utf-8")
        res_corrupt = evaluate_quota_gate(runner=runner, use_cache=True, cache_path=self.cache_file)
        self.assertEqual(res_corrupt.remaining_pct, 77.0)
        self.assertEqual(len(calls), 1)

        # 2) Oversized (>64 KiB) file -> ignored safely
        clear_quota_cache()
        self.cache_file.write_text(" " * (MAX_QUOTA_CACHE_BYTES + 128), encoding="utf-8")
        res_big = evaluate_quota_gate(runner=runner, use_cache=True, cache_path=self.cache_file)
        self.assertEqual(res_big.remaining_pct, 77.0)
        self.assertEqual(len(calls), 2)

        # 3) Symlink cache file -> ignored on read AND target never overwritten on write
        clear_quota_cache()
        victim = self.root / "victim.json"
        victim_payload = json.dumps({
            "cached_at_epoch": time.time(),
            "pools": [{"pool": "poison", "remaining_pct": 99.0, "reset_time": None}],
            "raw_ok": True,
        })
        victim.write_text(victim_payload, encoding="utf-8")
        symlink_cache = self.root / "symlink_quota_cache.json"
        symlink_cache.symlink_to(victim)

        res_sym = evaluate_quota_gate(runner=runner, use_cache=True, cache_path=symlink_cache)
        self.assertEqual(res_sym.remaining_pct, 77.0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(victim.read_text(encoding="utf-8"), victim_payload)
        self.assertTrue(symlink_cache.is_symlink())


class TestConcurrentStatusAndProbe(unittest.TestCase):
    """Verify concurrent quota + node probing and faster GPU/host probe snippet."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_collect_fleet_status_runs_quota_concurrently_with_nodes(self) -> None:
        manifest = FleetManifest(
            anchor="anchor-1",
            nodes=[
                FleetNode(alias="anchor-1", ssh_host="localhost", role="anchor", is_local=True),
                FleetNode(alias="remote-1", ssh_host="dev@remote.test", role="worker"),
            ],
        )
        # Barrier of 3 proves local probe, remote probe, AND quota gate ALL execute concurrently!
        barrier = threading.Barrier(3, timeout=ci_budget(0.6))
        sleep_s = 0.08

        def _local_probe(_cmd: str, _t: float) -> subprocess.CompletedProcess[str]:
            barrier.wait()
            time.sleep(sleep_s)
            return subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout="HOST=anchor-1\nCPU_CORES=8\nLOADAVG=0.10\nMEM=1000/8192\nDISK=10G/100G (10%)\nGPU=none\nRC_DAEMON=active\nLS_COUNT=1\n",
                stderr="",
            )

        def _ssh_probe(_target: str) -> subprocess.CompletedProcess[str]:
            barrier.wait()
            time.sleep(sleep_s)
            return subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout="HOST=remote-1\nCPU_CORES=16\nLOADAVG=0.30\nMEM=2000/32768\nDISK=20G/500G (4%)\nGPU=RTX 4090\nRC_DAEMON=active\nLS_COUNT=2\n",
                stderr="",
            )

        quota_runner = _make_usage_runner(
            {"gemini": {"remaining_fraction": 0.85}},
            delay_s=sleep_s,
            on_call=barrier.wait,
        )

        t0 = time.perf_counter()
        snap = collect_fleet_status(
            manifest=manifest,
            runner=_BarrierRemoteRunner(_ssh_probe),  # type: ignore[arg-type]
            local_runner=_local_probe,
            usage_runner=quota_runner,
            write_snapshot=True,
            snapshot_path=self.root / "fleet_nodes.json",
            refresh_quota=False,
        )
        elapsed = time.perf_counter() - t0
        # Sequential would take >= 3 * 0.08 = 0.24s (and barrier would deadlock); concurrent takes ~0.08s
        self.assertLess(elapsed, ci_budget(0.22), f"Expected concurrent wall time ~{sleep_s}s, got {elapsed:.3f}s")
        self.assertEqual(snap["summary"]["reachable_nodes"], 2)
        self.assertEqual(snap["quota"]["remaining_pct"], 85.0)

    def test_gpu_probe_lspci_0_6s_and_local_sh_output_contract(self) -> None:
        gpu_snippet = _build_gpu_probe_snippet()
        self.assertIn("timeout 0.6s lspci", gpu_snippet)
        self.assertIn("timeout 0.4s nvidia-smi", gpu_snippet)
        self.assertIn("[ -c /dev/nvidia0 ]", gpu_snippet)

        probe_cmd = build_node_probe_command()
        proc = subprocess.run(["sh", "-c", probe_cmd], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        parsed = parse_node_probe_output(proc.stdout)
        self.assertTrue(parsed["hostname"])
        self.assertGreater(parsed["cpu_cores"], 0)
        self.assertTrue(parsed["cpu_load"])
        self.assertNotEqual(parsed["disk_root"], "")

    def test_collect_fleet_status_isolates_quota_exceptions(self) -> None:
        manifest = FleetManifest(
            anchor="anchor-1",
            nodes=[FleetNode(alias="anchor-1", ssh_host="localhost", role="anchor", is_local=True)],
        )

        def _boom_usage(_cmd: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            raise RuntimeError("unexpected usage runner crash")

        def _local_ok(_cmd: str, _t: float) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout="HOST=anchor-1\nCPU_CORES=4\nLOADAVG=0.05\nMEM=512/4096\nDISK=5G/50G (10%)\nGPU=none\nRC_DAEMON=active\nLS_COUNT=1\n",
                stderr="",
            )

        snap = collect_fleet_status(
            manifest=manifest,
            local_runner=_local_ok,
            usage_runner=_boom_usage,
            write_snapshot=False,
        )
        self.assertEqual(snap["summary"]["reachable_nodes"], 1)
        self.assertEqual(snap["nodes"][0]["hostname"], "anchor-1")
        self.assertTrue(snap["quota"]["allowed"])
        self.assertTrue(snap["quota"]["fail_open"])
        self.assertEqual(snap["quota"]["decision"], "allow")
        self.assertIn("unexpected usage runner crash", snap["quota"]["reason"])

        # Empty-nodes branch also fails open cleanly on unexpected quota exception
        empty_snap = collect_fleet_status(
            manifest=FleetManifest(anchor="anchor-1", nodes=[]),
            usage_runner=_boom_usage,
            write_snapshot=False,
        )
        self.assertTrue(empty_snap["quota"]["allowed"])
        self.assertTrue(empty_snap["quota"]["fail_open"])


class TestPeerRelayStatFastSkip(unittest.TestCase):
    """Verify WAL/DB stat fast-skip, bypass invariants, wake sentinel, and <80ms relay delivery."""

    @staticmethod
    def _cleanup_temp_dir(tmp: tempfile.TemporaryDirectory[str]) -> None:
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

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup_temp_dir, self._tmp)
        self.root = Path(self._tmp.name)
        self.db = _CountingBoardDB(self.root / "board.db")
        self.fid = "flt_fast_skip"
        self.db.create_fleet("Fast Skip", fleet_id=self.fid, repo_root=str(self.root))
        self.db.upsert_member(self.fid, "alice", transport="headless_stream", state="working")
        self.db.upsert_member(self.fid, "bob", transport="headless_stream", state="waiting")
        self.db.upsert_member(self.fid, "carol", transport="headless_stream", state="waiting")

    def test_stat_fast_skip_avoids_sqlite_and_bypasses_on_write_notify_register_or_error(self) -> None:
        self.assertEqual(DEFAULT_POLL_INTERVAL_SECONDS, 0.04)
        self.assertEqual(IDLE_POLL_INTERVAL_SECONDS, 0.20)
        targets: Dict[str, List[str]] = {self.fid: ["bob"]}
        delivered: List[tuple[str, str, int]] = []
        relay = PeerWakeupRelay(
            self.db,
            active_targets_fn=lambda: targets,
            deliver_fn=lambda f, w, _txt, seq=0: delivered.append((f, w, int(seq))) or {"ok": True},
        )

        # 1) First poll queries SQLite and records clean DB signature
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(self.db.read_messages_calls, 1)
        self.assertEqual(relay.stats()["stat_skips"], 0)

        # 2) Repeated idle polls fast-skip SQLite completely (<0.5ms per tick)
        t0 = time.perf_counter()
        for _ in range(50):
            self.assertEqual(relay.poll_once(), 0)
        idle_per_tick_ms = ((time.perf_counter() - t0) * 1000.0) / 50.0
        self.assertEqual(self.db.read_messages_calls, 1)
        self.assertEqual(relay.stats()["stat_skips"], 50)
        self.assertLess(idle_per_tick_ms, ci_budget(0.5), f"Stat fast-skip took {idle_per_tick_ms:.3f}ms/tick")

        # 3) Explicit notify() bypasses stat fast-skip even with no DB write
        relay.notify()
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(self.db.read_messages_calls, 2)

        # 4) Registering a new active worker bypasses stat fast-skip
        targets[self.fid] = ["bob", "carol"]
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(self.db.read_messages_calls, 3)

        # Next idle poll skips again cleanly
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(self.db.read_messages_calls, 3)

        # 5) Transient DB metadata error MUST bypass fast-skip on retry so message is never dropped
        m_err = self.db.post_message(self.fid, "alice", "@bob survive transient error")
        self.db.fail_next_list_members = True
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(relay.stats()["errors"], 1)
        self.assertEqual(delivered, [])

        # Retry immediately with ZERO new DB writes -> fast-skip MUST be bypassed!
        self.assertEqual(relay.poll_once(), 1)
        self.assertEqual(delivered, [(self.fid, "bob", m_err["seq"])])

    def test_default_40ms_daemon_delivers_in_under_80ms_with_wake_sentinel(self) -> None:
        delivered_ev = threading.Event()
        delivered_seqs: List[int] = []
        relay = PeerWakeupRelay(
            self.db,
            active_targets_fn=lambda: {self.fid: ["bob"]},
            deliver_fn=lambda _f, _w, _txt, seq=0: (
                delivered_seqs.append(int(seq)),
                delivered_ev.set(),
                {"ok": True},
            )[-1],
        )
        self.addCleanup(relay.stop, timeout=ci_budget(2.0, win_multiplier=2.0))
        self.assertTrue(relay.start())

        # Wait for initial baseline poll so daemon is in steady-state stat-skip loop
        deadline = time.monotonic() + ci_budget(0.4)
        while relay.stats()["polls"] < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreaterEqual(relay.stats()["polls"], 1)

        # Simulate sidecar HTTP post (writes board.db + 0600 board_wake.seq) WITHOUT calling relay.notify()
        srv = FleetBoardServer(
            port=0,
            mode="sidecar",
            board_db=self.db,
            brain_root=self.root / "brain",
            broker_file=self.root / "broker.json",
            token_file=self.root / "tokens.json",
            nodes_file=self.root / "fleet_nodes.json",
            ui_token="ui-tok",
            fleet_token="",
        )
        self.addCleanup(srv.stop)
        t0 = time.monotonic()
        status_code, body = srv.handle_board_post(
            {"fleet_id": self.fid, "agent": "alice", "text": "@bob fast wake"},
            auth_kind="ui",
            fallback_fleet_id=self.fid,
        )
        self.assertEqual(status_code, 201)
        sentinel = self.db.db_path.parent / "board_wake.seq"
        self.assertTrue(sentinel.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(sentinel.stat().st_mode), 0o600)

        self.assertTrue(delivered_ev.wait(timeout=ci_budget(0.3)), "Relay failed to deliver peer post")
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        budget_ms = ci_budget(80.0)
        self.assertLess(elapsed_ms, budget_ms, f"Peer relay delivery took {elapsed_ms:.1f}ms (expected <{budget_ms:.0f}ms)")
        self.assertEqual(delivered_seqs, [body["seq"]])

    def test_same_mtime_same_size_direct_write_safety_net_memory_guard_and_drain_cap(self) -> None:
        self.assertGreater(STAT_SKIP_MAX_AGE_SECONDS, 0.0)
        self.assertLessEqual(STAT_SKIP_MAX_AGE_SECONDS, 1.0)
        delivered: List[int] = []
        skip_window = ci_budget(
            0.05,
            ci_multiplier=10.0,
            macos_multiplier=6.0,
            win_multiplier=10.0,
            xdist_multiplier=4.0,
        )
        relay = PeerWakeupRelay(
            self.db,
            active_targets_fn=lambda: {self.fid: ["bob"]},
            deliver_fn=lambda _f, _w, _txt, seq=0: delivered.append(int(seq)) or {"ok": True},
            stat_skip_max_age_s=skip_window,
        )
        self.assertEqual(relay.poll_once(), 0)
        sig_before = _stat_db_signature(self.db.db_path)
        assert sig_before is not None
        orig_st = os.stat(self.db.db_path)

        # Simulate coarse-mtime FS: direct DB write with identical st_size & exact same mtime_ns!
        msg = self.db.post_message(self.fid, "alice", "@bob coarse mtime write")
        os.utime(self.db.db_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        self.assertEqual(os.stat(self.db.db_path).st_size, orig_st.st_size)
        self.assertEqual(_stat_db_signature(self.db.db_path), sig_before)

        # Within safety window it fast-skips, then once window elapses safety-net MUST deliver (never dropped!)
        self.assertEqual(relay.poll_once(), 0)
        self.assertEqual(delivered, [])
        relay._last_full_poll_mono -= skip_window + 0.1
        self.assertEqual(relay.poll_once(), 1)
        self.assertEqual(delivered, [msg["seq"]])

        # Symlinked board_wake.seq is ignored safely (O_NOFOLLOW/lstat) and :memory: writes no stray file
        victim = self.root / "outside_wake.txt"
        victim.write_text("flt:999\n", encoding="utf-8")
        sym_wake = self.db.db_path.parent / "board_wake.seq"
        sym_wake.symlink_to(victim)
        sig_sym = _stat_db_signature(self.db.db_path)
        assert sig_sym is not None
        self.assertEqual(sig_sym[-1], b"")
        _touch_board_wake_sentinel(":memory:", self.fid, 1)
        self.assertFalse((Path.cwd() / "board_wake.seq").exists())
        sym_wake.unlink()

        # Capped drain keeps _bypass_stat_skip=True so remaining unread messages are NOT stranded
        m2 = self.db.post_message(self.fid, "alice", "@bob batch 1")
        m3 = self.db.post_message(self.fid, "alice", "@bob batch 2")
        orig_drain = relay._drain_fleet_messages
        drain_calls = [0]

        def _capped_once(fid: str, since: int):
            drain_calls[0] += 1
            if drain_calls[0] == 1:
                return [m2], int(m2["seq"]), True
            return orig_drain(fid, since)

        relay._drain_fleet_messages = _capped_once  # type: ignore[method-assign]
        self.assertEqual(relay.poll_once(), 1)
        self.assertEqual(delivered, [msg["seq"], m2["seq"]])
        # Even with unchanged DB stats & fresh safety window, next poll drains m3 immediately!
        self.assertEqual(relay.poll_once(), 1)
        self.assertEqual(delivered, [msg["seq"], m2["seq"], m3["seq"]])


class TestSidecarBgNodeRefresh(unittest.TestCase):
    """Verify non-blocking single-flight background `fleet_nodes.json` refresher in FleetBoardServer."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.db = FleetBoardDB(self.root / "board.db")
        self.nodes_file = self.root / "fleet_nodes.json"
        self.brain_dir = self.root / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)

    def _make_server(self, **kwargs: Any) -> FleetBoardServer:
        cfg: Dict[str, Any] = {
            "port": 0,
            "mode": "sidecar",
            "board_db": self.db,
            "brain_root": self.brain_dir,
            "broker_file": self.root / "broker.json",
            "token_file": self.root / "tokens.json",
            "nodes_file": self.nodes_file,
            "ui_token": "ui-secret",
            "fleet_token": "",
        }
        cfg.update(kwargs)
        srv = FleetBoardServer(**cfg)
        self.addCleanup(srv.stop)
        return srv

    def test_disabled_by_default_and_in_ephemeral_mode(self) -> None:
        self.assertEqual(NODES_REFRESH_TTL_S, 120.0)
        calls: List[int] = []
        srv_default = self._make_server(nodes_refresh_fn=lambda: calls.append(1))
        self.assertFalse(srv_default.maybe_refresh_nodes_async())
        self.assertEqual(calls, [])

        srv_eph = self._make_server(
            mode="ephemeral",
            enable_bg_node_refresh=True,
            nodes_refresh_fn=lambda: calls.append(1),
        )
        self.assertFalse(srv_eph.maybe_refresh_nodes_async())
        self.assertEqual(calls, [])

    def test_single_flight_rate_limit_fresh_skip_and_sse_tick(self) -> None:
        started_ev = threading.Event()
        release_ev = threading.Event()
        done_ev = threading.Event()
        calls: List[int] = []

        def _fake_refresh() -> None:
            calls.append(1)
            started_ev.set()
            release_ev.wait(timeout=ci_budget(1.0))
            done_ev.set()

        srv = self._make_server(
            enable_bg_node_refresh=True,
            nodes_refresh_ttl_s=120.0,
            nodes_refresh_fn=_fake_refresh,
        )
        ver_before = srv._event_hub.version

        # Burst of 10 calls while nodes_file is absent -> ONLY 1 background thread spawned, non-blocking!
        t0 = time.perf_counter()
        results = [srv.maybe_refresh_nodes_async() for _ in range(10)]
        self.assertLess((time.perf_counter() - t0) * 1000.0, ci_budget(20.0))
        self.assertEqual(results.count(True), 1)
        self.assertTrue(started_ev.wait(timeout=ci_budget(0.5)))

        # Release background refresher and verify SSE `nodes:refresh` tick emitted
        release_ev.set()
        self.assertTrue(done_ev.wait(timeout=ci_budget(0.5)))
        ver_after, ev_data, closed = srv._event_hub.wait_next(ver_before, timeout=ci_budget(0.5))
        self.assertFalse(closed)
        self.assertGreater(ver_after, ver_before)
        assert ev_data is not None
        self.assertEqual(ev_data["kind"], "nodes:refresh")
        self.assertEqual(len(calls), 1)

        # Within 120s TTL: subsequent trigger is strictly rate-limited even though nodes_file is still missing
        self.assertFalse(srv.maybe_refresh_nodes_async())
        self.assertEqual(len(calls), 1)

        # Fresh nodes_file on a new server skips refresh completely without running refresher
        self.nodes_file.write_text(json.dumps({"nodes": [], "quota": {}}), encoding="utf-8")
        fresh_calls: List[int] = []
        srv_fresh = self._make_server(
            enable_bg_node_refresh=True,
            nodes_refresh_ttl_s=120.0,
            nodes_refresh_fn=lambda: fresh_calls.append(1),
        )
        self.assertFalse(srv_fresh.maybe_refresh_nodes_async())
        self.assertEqual(fresh_calls, [])

        # Stale nodes_file (mtime older than 120s TTL) triggers exactly one background refresh
        stale_ts = time.time() - 240.0
        os.utime(self.nodes_file, (stale_ts, stale_ts))
        stale_ev = threading.Event()
        stale_calls: List[int] = []
        srv_stale = self._make_server(
            enable_bg_node_refresh=True,
            nodes_refresh_ttl_s=120.0,
            nodes_refresh_fn=lambda: (stale_calls.append(1), stale_ev.set()),
        )
        ver_stale = srv_stale._event_hub.version
        self.assertTrue(srv_stale.maybe_refresh_nodes_async())
        self.assertTrue(stale_ev.wait(timeout=0.5))
        ver_stale_after, stale_sse, _ = srv_stale._event_hub.wait_next(ver_stale, timeout=0.5)
        self.assertGreater(ver_stale_after, ver_stale)
        assert stale_sse is not None
        self.assertEqual(stale_sse["kind"], "nodes:refresh")
        self.assertEqual(len(stale_calls), 1)


if __name__ == "__main__":
    unittest.main()
