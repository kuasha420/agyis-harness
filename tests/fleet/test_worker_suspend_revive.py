# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for Phase 3A Zero-RAM Worker Suspend/Revive, `switch_worker_model`,
minimal worker settings profile, idle sweep, and event-driven supervisor loop.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Sequence
import unittest
from unittest.mock import patch

import pytest

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import (
    FleetBoardDriver,
    apply_stream_event,
    build_stream_ssh_command,
    send_turn_to_worker,
    supervise_stream_worker,
)
from harness.fleet.board_revive import (
    AGYIS_FLEET_WORKER_SETTINGS_ENV,
    parse_control_directive,
    run_supervisor_loop,
    switch_worker_model_impl,
    wait_for_supervisor_tick,
)
from harness.fleet.board_server import _touch_board_wake_sentinel
from harness.fleet.manifest import FleetNode
from harness.fleet.mcp_tools_lifecycle import execute_fleet_revive
from harness.fleet.quota import clear_quota_cache
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner

pytestmark = pytest.mark.integration


class _CaptureStringIO(io.StringIO):
    """StringIO retaining written text even after `close()` is called by `stop_worker`."""

    def __init__(self) -> None:
        super().__init__()
        self._closed_snapshot = ""

    def close(self) -> None:
        if not self.closed:
            self._closed_snapshot = self.getvalue()
        super().close()

    def snapshot(self) -> str:
        return self._closed_snapshot if self.closed else self.getvalue()


class _FakePipeProc:
    """Hermetic duck-typed subprocess.Popen replacement with in-memory pipes."""

    def __init__(self, argv: List[str], *, stdout_lines: Optional[List[str]] = None) -> None:
        self.argv = list(argv)
        self.stdin = _CaptureStringIO()
        self.stdout = io.StringIO("".join(stdout_lines or []))
        self.stderr = io.StringIO()
        self._rc: Optional[int] = None
        self.terminated = False

    def poll(self) -> Optional[int]:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        self._rc = 0

    def kill(self) -> None:
        self.terminated = True
        self._rc = -9

    def wait(self, timeout: Optional[float] = None) -> int:
        if self._rc is None:
            self._rc = 0
        return self._rc


def _make_usage_runner(gemini_pct: float, third_party_pct: float):
    """Build a hermetic `agy usage --json` runner returning exact dual-pool remaining %."""
    payload = json.dumps({
        "groups": [
            {"label": "Gemini 4", "buckets": [{"remaining_pct": gemini_pct}]},
            {"label": "Claude / 3P", "buckets": [{"remaining_pct": third_party_pct}]},
        ]
    })

    def _runner(cmd: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(cmd), 0, stdout=payload, stderr="")

    return _runner


def _stdin_events(proc: _FakePipeProc) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in proc.stdin.snapshot().splitlines() if line.strip()]


class TestBuildStreamSshCommandResumeAndSettings(unittest.TestCase):
    """Verify `--resume` and `--settings` / `AGYIS_FLEET_WORKER_SETTINGS` flags."""

    def test_resume_cid_and_settings_flags_local_and_remote(self) -> None:
        local_node = FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)
        remote_node = FleetNode(alias="gpu", ssh_host="worker@gpu.example.test", ssh_port=2222, role="worker")
        with tempfile.TemporaryDirectory() as tmp:
            runner = RemoteRunner(socket_dir=Path(tmp) / "ssh")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop(AGYIS_FLEET_WORKER_SETTINGS_ENV, None)
                base_argv = build_stream_ssh_command(local_node, anchor_port=40625, resume_cid="   ")
                self.assertNotIn("--resume", base_argv)
                self.assertNotIn("--settings", base_argv)

                resumed_local = build_stream_ssh_command(
                    local_node,
                    anchor_port=40625,
                    model="gemini-4-neon",
                    resume_cid="cid-resume-42",
                    settings_json='{"mcpServers":{"agyis":{}}}',
                )
                self.assertIn("--resume", resumed_local)
                self.assertEqual(resumed_local[resumed_local.index("--resume") + 1], "cid-resume-42")
                self.assertIn("--settings", resumed_local)
                self.assertEqual(resumed_local[resumed_local.index("--settings") + 1], '{"mcpServers":{"agyis":{}}}')

                resumed_remote = build_stream_ssh_command(
                    remote_node,
                    anchor_port=40625,
                    runner=runner,
                    workspace_path="/srv/repo",
                    resume_cid="cid-ssh-99",
                    settings_json="/etc/agyis/lean-worker.json",
                )
                joined = " ".join(resumed_remote)
                self.assertIn("-R", resumed_remote)
                self.assertIn("--resume", joined)
                self.assertIn("cid-ssh-99", joined)
                self.assertIn("--settings", joined)
                self.assertIn("/etc/agyis/lean-worker.json", joined)

            with patch.dict(os.environ, {AGYIS_FLEET_WORKER_SETTINGS_ENV: "/tmp/lean-env.json"}):
                env_argv = build_stream_ssh_command(local_node, anchor_port=40625)
                self.assertIn("--settings", env_argv)
                self.assertEqual(env_argv[env_argv.index("--settings") + 1], "/tmp/lean-env.json")

                override_argv = build_stream_ssh_command(
                    local_node, anchor_port=40625, settings_json="/tmp/explicit.json"
                )
                self.assertEqual(override_argv[override_argv.index("--settings") + 1], "/tmp/explicit.json")


class TestSuspendReviveAndAutoRevive(unittest.TestCase):
    """Verify Zero-RAM suspend, explicit revive via `--resume`, and transparent followup auto-revive."""

    def _setup_driver(self, root: Path, *, usage_runner: Any = None, policy: Optional[AgyisPolicy] = None):
        db = FleetBoardDB(root / "board.db")
        db.create_fleet("Phase 3A Test", fleet_id="flt_p3a", coordinator_cid="cid-coord", repo_root=str(root))
        db.upsert_member("flt_p3a", "coordinator", role="coordinator", state="waiting")
        launched: List[_FakePipeProc] = []

        def _fake_popen(argv: List[str], **_kw: Any) -> _FakePipeProc:
            proc = _FakePipeProc(argv)
            launched.append(proc)
            return proc

        driver = FleetBoardDriver(
            db,
            anchor_port=40950,
            popen_factory=_fake_popen,
            broker_file=root / "broker.json",
            token_file=root / "tokens.json",
            enable_peer_relay=False,
            usage_runner=usage_runner,
            policy=policy,
        )
        return db, driver, launched

    def test_suspend_preserves_cid_and_worktree_and_revive_uses_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worktree = root / "wt-alpha"
            worktree.mkdir()
            (worktree / "dirty.txt").write_text("keep me", encoding="utf-8")

            db, driver, launched = self._setup_driver(root)
            try:
                db.upsert_member(
                    "flt_p3a",
                    "alpha",
                    node_alias="local",
                    role="worker",
                    transport="headless_stream",
                    workspace_mode="share",
                    workspace_path=str(worktree),
                    branch_name="fleet/flt_p3a/alpha",
                    model="gemini-4-neon",
                    state="starting",
                )
                handle = driver.spawn_headless_stream_worker(
                    "flt_p3a",
                    "alpha",
                    "local",
                    brief="Initial task",
                    workspace_path=str(worktree),
                    branch_name="fleet/flt_p3a/alpha",
                    model="gemini-4-neon",
                )
                apply_stream_event(
                    db,
                    "flt_p3a",
                    "alpha",
                    json.dumps({
                        "event": "result",
                        "result": {"conversation_id": "cid-alpha-777", "status": "success", "response": "done step 1"},
                    }),
                    handle=handle,
                )
                self.assertNotIn(".", handle.last_event_at)

                sus = driver.suspend_worker("flt_p3a", "alpha", reason="idle_timeout")
                self.assertTrue(sus["ok"])
                self.assertTrue(sus["suspended"])
                self.assertEqual(sus["conversation_id"], "cid-alpha-777")
                self.assertEqual(sus["reason"], "idle_timeout")
                self.assertTrue(launched[0].terminated)
                self.assertIsNone(driver.registry.get("flt_p3a", "alpha"))
                self.assertTrue((worktree / "dirty.txt").is_file())

                mem = db.get_member("flt_p3a", "alpha")
                assert mem is not None
                self.assertEqual(mem["state"], "stopped")
                self.assertEqual(mem["conversation_id"], "cid-alpha-777")
                self.assertEqual(mem["workspace_path"], str(worktree))
                self.assertEqual(mem["branch_name"], "fleet/flt_p3a/alpha")
                self.assertEqual(mem["model"], "gemini-4-neon")
                self.assertIn("Suspended (idle_timeout); revivable via --resume", mem["activity"])

                rev = driver.revive_worker("flt_p3a", "alpha", message="Continue with step 2", seq=12)
                self.assertTrue(rev["ok"])
                self.assertTrue(rev["revived"])
                self.assertEqual(rev["resumed_cid"], "cid-alpha-777")
                self.assertEqual(rev["model"], "gemini-4-neon")
                self.assertEqual(len(launched), 2)
                self.assertIn("--resume", launched[1].argv)
                self.assertEqual(launched[1].argv[launched[1].argv.index("--resume") + 1], "cid-alpha-777")
                self.assertIn("gemini-4-neon", launched[1].argv)

                turns = [e for e in _stdin_events(launched[1]) if e.get("event") == "user"]
                self.assertEqual(len(turns), 1)
                self.assertEqual(turns[0]["message"]["content"], "Continue with step 2")

                # Already running without model change delivers directly without spawning a 3rd proc
                again = driver.revive_worker("flt_p3a", "alpha", message="Quick follow-up", seq=13)
                self.assertTrue(again["ok"])
                self.assertFalse(again["revived"])
                self.assertTrue(again["already_running"])
                self.assertNotIn(".", again["handle"]["last_event_at"])
                self.assertEqual(len(launched), 2)
                turns2 = [e for e in _stdin_events(launched[1]) if e.get("event") == "user"]
                self.assertEqual(len(turns2), 2)
                self.assertEqual(turns2[1]["message"]["content"], "Quick follow-up")

                # Killed member refuses both suspend and revive
                db.mark_member_killed("flt_p3a", "alpha", reason="done")
                driver.stop_worker("flt_p3a", "alpha")
                self.assertFalse(driver.suspend_worker("flt_p3a", "alpha")["ok"])
                self.assertFalse(driver.revive_worker("flt_p3a", "alpha", message="nope")["ok"])
                self.assertFalse(driver.suspend_worker("flt_p3a", "ghost")["ok"])
                self.assertFalse(driver.revive_worker("flt_p3a", "ghost")["ok"])
            finally:
                driver.close()

    def test_deliver_followup_transparently_auto_revives_stopped_and_waiting_workers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db, driver, launched = self._setup_driver(root)
            try:
                # 1) Suspended worker (`state="stopped"`) auto-revives via --resume on deliver_followup
                db.upsert_member(
                    "flt_p3a",
                    "beta",
                    node_alias="local",
                    role="worker",
                    transport="headless_stream",
                    model="gemini-4-neon",
                    conversation_id="cid-beta-101",
                    state="stopped",
                )
                res_stopped = driver.deliver_followup("flt_p3a", "beta", "@beta resume work", seq=21)
                self.assertTrue(res_stopped["ok"])
                self.assertTrue(res_stopped["revived"])
                self.assertEqual(res_stopped["resumed_cid"], "cid-beta-101")
                self.assertEqual(len(launched), 1)
                self.assertIn("--resume", launched[0].argv)
                self.assertEqual(launched[0].argv[launched[0].argv.index("--resume") + 1], "cid-beta-101")

                # 2) Post-MCP-restart worker (`state="waiting"`, empty registry) also auto-revives cleanly
                db.upsert_member(
                    "flt_p3a",
                    "gamma",
                    node_alias="local",
                    role="worker",
                    transport="headless_stream",
                    model="gemini-4-helium",
                    conversation_id="cid-gamma-202",
                    state="waiting",
                )
                res_waiting = driver.deliver_followup("flt_p3a", "gamma", "@gamma wake after restart", seq=22)
                self.assertTrue(res_waiting["ok"])
                self.assertTrue(res_waiting["revived"])
                self.assertEqual(res_waiting["resumed_cid"], "cid-gamma-202")
                self.assertEqual(len(launched), 2)
                self.assertIn("cid-gamma-202", launched[1].argv)

                # 3) Killed and non-headless_stream workers are NEVER auto-revived
                db.upsert_member(
                    "flt_p3a", "dead-w", node_alias="local", transport="headless_stream", state="killed", conversation_id="cid-dead"
                )
                db.upsert_member(
                    "flt_p3a", "vis-w", node_alias="local", transport="visible", state="waiting", conversation_id="cid-vis"
                )
                res_killed = driver.deliver_followup("flt_p3a", "dead-w", "hello")
                self.assertFalse(res_killed["ok"])
                self.assertEqual(res_killed["reason"], "not_running")
                res_vis = driver.deliver_followup("flt_p3a", "vis-w", "hello")
                self.assertFalse(res_vis["ok"])
                self.assertEqual(res_vis["reason"], "not_running")
                self.assertEqual(len(launched), 2)
            finally:
                driver.close()


class TestSwitchWorkerModelAndIdleSweep(unittest.TestCase):
    """Verify single/shard/all model switching, D8 dual-pool quota gate, and idle sweep."""

    def setUp(self) -> None:
        clear_quota_cache()

    def tearDown(self) -> None:
        clear_quota_cache()

    def _build_env(self, root: Path, *, gemini_pct: float = 85.0, third_party_pct: float = 5.0):
        db = FleetBoardDB(root / "board.db")
        db.create_fleet("Model Switch Test", fleet_id="flt_mod", repo_root=str(root))
        db.upsert_member("flt_mod", "coordinator", role="coordinator", state="waiting")
        launched: List[_FakePipeProc] = []

        def _fake_popen(argv: List[str], **_kw: Any) -> _FakePipeProc:
            proc = _FakePipeProc(argv)
            launched.append(proc)
            return proc

        policy = AgyisPolicy()
        driver = FleetBoardDriver(
            db,
            anchor_port=40960,
            popen_factory=_fake_popen,
            broker_file=root / "broker.json",
            token_file=root / "tokens.json",
            enable_peer_relay=False,
            usage_runner=_make_usage_runner(gemini_pct, third_party_pct),
            policy=policy,
        )
        return db, driver, launched

    def test_switch_model_single_shard_all_and_d8_quota_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db, driver, launched = self._build_env(root, gemini_pct=88.0, third_party_pct=6.0)
            try:
                for name, cid, st in (
                    ("worker-1", "cid-w1", "waiting"),
                    ("worker-2", "cid-w2", "stopped"),
                    ("worker-3", "cid-w3", "killed"),
                    ("reviewer", "cid-rev", "waiting"),
                ):
                    db.upsert_member(
                        "flt_mod",
                        name,
                        node_alias="local",
                        role="worker",
                        transport="headless_stream",
                        model="gemini-4-neon",
                        conversation_id=cid,
                        state=st,
                    )

                # Spawn worker-1 live so we verify old proc is terminated before switch
                h1 = driver.spawn_headless_stream_worker("flt_mod", "worker-1", "local", model="gemini-4-neon", resume_cid="cid-w1")
                self.assertEqual(len(launched), 1)
                self.assertTrue(h1.is_alive())

                # 1) D8 3P quota block: 3P pool at 6% (< 15% hard floor) blocks claude switch without force!
                blocked = driver.switch_worker_model("flt_mod", "worker-1", "claude-sonnet-4-6", reason="try 3p")
                self.assertFalse(blocked["ok"])
                self.assertTrue(blocked["blocked"])
                self.assertEqual(blocked["quota"]["decision"], "block")
                self.assertEqual(blocked["quota"]["target_pool"], "3p")
                self.assertFalse(launched[0].terminated)
                self.assertEqual(db.get_member("flt_mod", "worker-1")["model"], "gemini-4-neon")  # type: ignore[index]

                # 2) Same 3P model succeeds when force=True (quota decision == allow_forced)
                forced = driver.switch_worker_model(
                    "flt_mod", "worker-1", "claude-sonnet-4-6", effort="medium", reason="operator override", force=True
                )
                self.assertTrue(forced["ok"])
                self.assertEqual(forced["quota"]["decision"], "allow_forced")
                self.assertTrue(launched[0].terminated)
                self.assertEqual(len(launched), 2)
                self.assertIn("claude-sonnet-4-6", launched[1].argv)
                self.assertIn("--resume", launched[1].argv)
                self.assertIn("cid-w1", launched[1].argv)
                turns = [e for e in _stdin_events(launched[1]) if e.get("event") == "user"]
                self.assertIn("[FLEET-MODEL-SWITCH]", turns[0]["message"]["content"])

                # 3) Shard prefix (`worker`) targets worker-1 & worker-2, skipping killed worker-3 and reviewer
                shard_res = driver.switch_worker_model("flt_mod", "worker", "gemini-4-helium", reason="gemini pool healthy")
                self.assertTrue(shard_res["ok"])
                self.assertEqual([s["worker_name"] for s in shard_res["switched"]], ["worker-1", "worker-2"])
                self.assertTrue(all(s["revived"] for s in shard_res["switched"]))
                self.assertEqual(db.get_member("flt_mod", "worker-1")["model"], "gemini-4-helium")  # type: ignore[index]
                self.assertEqual(db.get_member("flt_mod", "worker-2")["model"], "gemini-4-helium")  # type: ignore[index]
                self.assertEqual(db.get_member("flt_mod", "worker-3")["model"], "gemini-4-neon")  # type: ignore[index]
                self.assertEqual(db.get_member("flt_mod", "reviewer")["model"], "gemini-4-neon")  # type: ignore[index]

                # 4) `"all"` switches all non-killed, non-coordinator workers; revive=False skips spawning
                before_procs = len(launched)
                all_res = driver.switch_worker_model("flt_mod", "all", "gemini-4-hydrogen", reason="bulk persist", revive=False)
                self.assertTrue(all_res["ok"])
                switched_names = sorted(s["worker_name"] for s in all_res["switched"])
                self.assertEqual(switched_names, ["reviewer", "worker-1", "worker-2"])
                self.assertEqual(len(launched), before_procs)
                self.assertEqual(db.get_member("flt_mod", "reviewer")["model"], "gemini-4-hydrogen")  # type: ignore[index]
                self.assertEqual(db.get_member("flt_mod", "coordinator")["model"], "")  # type: ignore[index]
            finally:
                driver.close()

    def test_suspend_idle_workers_skips_monitor_coordinator_and_working(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db, driver, _launched = self._build_env(root)
            try:
                now_ts = 1_800_000_000.0
                for name, role, cid in (
                    ("idle-w", "worker", "cid-idle"),
                    ("fresh-w", "worker", "cid-fresh"),
                    ("busy-w", "worker", "cid-busy"),
                    ("monitor", "monitor", "cid-mon"),
                    ("coord-h", "coordinator", "cid-coord-h"),
                ):
                    db.upsert_member("flt_mod", name, node_alias="local", role=role, transport="headless_stream", conversation_id=cid, state="waiting")
                    h = driver.spawn_headless_stream_worker("flt_mod", name, "local", role=role, resume_cid=cid)
                    h.state = "working" if name == "busy-w" else "waiting"
                    h.last_activity_at = (now_ts - 60.0) if name == "fresh-w" else (now_ts - 500.0)

                sweep = driver.suspend_idle_workers("flt_mod", idle_seconds=300.0, now=now_ts)
                self.assertTrue(sweep["ok"])
                self.assertEqual(sweep["suspended"], ["idle-w"])
                self.assertEqual(sweep["suspended_count"], 1)

                self.assertIsNone(driver.registry.get("flt_mod", "idle-w"))
                self.assertEqual(db.get_member("flt_mod", "idle-w")["state"], "stopped")  # type: ignore[index]
                self.assertEqual(db.get_member("flt_mod", "idle-w")["conversation_id"], "cid-idle")  # type: ignore[index]
                for alive_name in ("fresh-w", "busy-w", "monitor", "coord-h"):
                    h_alive = driver.registry.get("flt_mod", alive_name)
                    self.assertIsNotNone(h_alive, f"{alive_name} should remain running")
                    assert h_alive is not None
                    self.assertTrue(h_alive.is_alive())

                # Also verify DB `last_seen` fallback when `handle.last_activity_at` is unset (None)
                db.upsert_member(
                    "flt_mod",
                    "db-stale-w",
                    node_alias="local",
                    role="worker",
                    transport="headless_stream",
                    conversation_id="cid-db-stale",
                    state="waiting",
                    last_seen="2020-01-01T00:00:00Z",
                )
                h_db = driver.spawn_headless_stream_worker("flt_mod", "db-stale-w", "local", resume_cid="cid-db-stale")
                h_db.state = "waiting"
                h_db.last_activity_at = None  # type: ignore[assignment]
                sweep2 = driver.suspend_idle_workers("flt_mod", idle_seconds=300.0, now=now_ts)
                self.assertEqual(sweep2["suspended"], ["db-stale-w"])
            finally:
                driver.close()


class TestEventDrivenSupervisorLoop(unittest.TestCase):
    """Verify sentinel-driven supervisor wakeup, reduced SQLite polling, and control directives."""

    def test_wait_for_supervisor_tick_wakes_on_sentinel_and_bounds_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "board.db"
            stop_ev = threading.Event()
            touch_ready = threading.Event()

            # Trigger sentinel update from another thread once signaled — should wake cleanly on sentinel
            def _touch() -> None:
                touch_ready.wait(timeout=5.0)
                _touch_board_wake_sentinel(db_path, "flt_s", 1)

            th = threading.Thread(target=_touch, daemon=True)
            th.start()
            orig_wait_sleep = stop_ev.wait

            def _trigger_after_first_check(timeout: float | None = None) -> bool:
                touch_ready.set()
                return orig_wait_sleep(timeout)

            with patch.object(stop_ev, "wait", side_effect=_trigger_after_first_check):
                sig, reason = wait_for_supervisor_tick(
                    db_path, stop_ev, None, fallback_interval_s=5.0, sentinel_poll_s=0.01
                )
            th.join(timeout=5.0)
            self.assertEqual(reason, "sentinel")
            self.assertIsNotNone(sig)

            # Without sentinel change, waits bounded fallback interval cleanly
            _sig2, reason2 = wait_for_supervisor_tick(
                db_path, stop_ev, sig, fallback_interval_s=0.03, sentinel_poll_s=0.01
            )
            self.assertEqual(reason2, "fallback")

    def test_parse_control_directives(self) -> None:
        members = [{"name": "worker-1", "role": "worker", "state": "waiting"}]
        d_kill = parse_control_directive({"text": "[control:kill] @worker-1 (manual stop)", "agent": "operator"}, "worker-1", members=members)
        self.assertEqual(d_kill, {"action": "kill", "model": "", "effort": "", "reason": "manual stop", "force": False})

        d_sus = parse_control_directive({"text": "[control:suspend] @worker (idle)", "agent": "coordinator"}, "worker-1", members=members)
        self.assertEqual(d_sus, {"action": "suspend", "model": "", "effort": "", "reason": "idle", "force": False})

        d_mod = parse_control_directive(
            {"text": "[control:model] @worker-1 gemini-4-helium effort=medium --force (quota shift)", "agent": "coordinator"},
            "worker-1",
            members=members,
        )
        self.assertEqual(
            d_mod,
            {"action": "model", "model": "gemini-4-helium", "effort": "medium", "reason": "quota shift", "force": True},
        )

        # Unrelated target returns None
        self.assertIsNone(parse_control_directive({"text": "[control:suspend] @other (idle)", "agent": "operator"}, "worker-1", members=members))

    def test_supervisor_loop_reduces_sqlite_polls_and_handles_suspend_model_and_kill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "sup.db"
            db = FleetBoardDB(db_path)
            db.create_fleet("Sup Loop", fleet_id="flt_sup", repo_root=str(root))
            db.upsert_member("flt_sup", "coordinator", role="coordinator", state="waiting")
            db.upsert_member(
                "flt_sup",
                "w1",
                node_alias="local",
                role="worker",
                transport="headless_stream",
                model="gemini-4-neon",
                conversation_id="cid-sup-1",
                state="working",
            )
            launched: List[_FakePipeProc] = []
            relaunch_ev = threading.Event()

            def _fake_popen(argv: List[str], **_kw: Any) -> _FakePipeProc:
                proc = _FakePipeProc(argv)
                launched.append(proc)
                if len(launched) >= 2:
                    relaunch_ev.set()
                return proc

            driver = FleetBoardDriver(
                db,
                anchor_port=40970,
                popen_factory=_fake_popen,
                broker_file=root / "broker.json",
                token_file=root / "tokens.json",
                enable_peer_relay=False,
                usage_runner=_make_usage_runner(90.0, 90.0),
                policy=AgyisPolicy(),
            )
            try:
                # 1) Measure idle SQLite poll reduction + [control:model] + [control:suspend]
                h1 = driver.spawn_headless_stream_worker("flt_sup", "w1", "local", model="gemini-4-neon", resume_cid="cid-sup-1")
                read_count = 0
                orig_get_member = db.get_member
                idle_polled = threading.Event()

                def _counted_get_member(fid: str, name: str) -> Optional[Dict[str, Any]]:
                    nonlocal read_count
                    read_count += 1
                    idle_polled.set()
                    return orig_get_member(fid, name)

                stop_ev = threading.Event()
                final_handle_box: List[Any] = []
                db.get_member = _counted_get_member  # type: ignore[method-assign]
                try:
                    t = threading.Thread(
                        target=lambda: final_handle_box.append(
                            run_supervisor_loop(
                                driver,
                                db,
                                "flt_sup",
                                "w1",
                                h1,
                                stop_ev,
                                send_turn_fn=send_turn_to_worker,
                                fallback_interval_s=0.25,
                                sentinel_poll_s=0.02,
                            )
                        ),
                        daemon=True,
                    )
                    t.start()
                    self.assertTrue(idle_polled.wait(timeout=5.0))
                    # With 0.25s fallback (instead of 50Hz), idle get_member polls stay tiny (<=4)!
                    idle_reads = read_count
                    self.assertLessEqual(idle_reads, 5)

                    # Send [control:model] and touch wake sentinel for fast wakeup
                    m_mod = db.post_message("flt_sup", "operator", "[control:model] @w1 gemini-4-helium (upgrade)", kind="control")
                    _touch_board_wake_sentinel(db_path, "flt_sup", int(m_mod["seq"]))

                    self.assertTrue(relaunch_ev.wait(timeout=5.0))
                    self.assertEqual(len(launched), 2)
                    self.assertTrue(launched[0].terminated)
                    self.assertIn("gemini-helium-medium", launched[1].argv)
                    self.assertIn("cid-sup-1", launched[1].argv)

                    # Send [control:suspend] and verify clean zero-RAM exit without forwarding control text
                    m_sus = db.post_message("flt_sup", "operator", "[control:suspend] @w1 (idle budget)", kind="control")
                    _touch_board_wake_sentinel(db_path, "flt_sup", int(m_sus["seq"]))
                    t.join(timeout=5.0)
                    self.assertFalse(t.is_alive())
                finally:
                    db.get_member = orig_get_member  # type: ignore[method-assign]

                self.assertTrue(launched[1].terminated)
                mem = db.get_member("flt_sup", "w1")
                assert mem is not None
                self.assertEqual(mem["state"], "stopped")
                self.assertEqual(mem["conversation_id"], "cid-sup-1")
                self.assertIn("Suspended (idle budget)", mem["activity"])
                # Control directives were never forwarded as regular chat turns
                w1_turns = [e["message"]["content"] for e in _stdin_events(launched[1]) if e.get("event") == "user"]
                self.assertFalse(any("[control:suspend]" in txt for txt in w1_turns))

                # 2) Verify [control:kill] stops worker & exits supervisor cleanly
                h2 = driver.spawn_headless_stream_worker("flt_sup", "w1", "local", model="gemini-4-helium", resume_cid="cid-sup-1")
                stop_ev2 = threading.Event()
                loop2_ready = threading.Event()
                orig_wait_tick = wait_for_supervisor_tick

                def _signaling_wait_tick(*a: Any, **kw: Any) -> Any:
                    loop2_ready.set()
                    return orig_wait_tick(*a, **kw)

                with patch("harness.fleet.board_revive.wait_for_supervisor_tick", side_effect=_signaling_wait_tick):
                    t2 = threading.Thread(
                        target=lambda: run_supervisor_loop(
                            driver,
                            db,
                            "flt_sup",
                            "w1",
                            h2,
                            stop_ev2,
                            send_turn_fn=send_turn_to_worker,
                            fallback_interval_s=0.25,
                            sentinel_poll_s=0.02,
                        ),
                        daemon=True,
                    )
                    t2.start()
                    self.assertTrue(loop2_ready.wait(timeout=5.0))
                    m_kill = db.post_message("flt_sup", "operator", "[control:kill] @w1 (finished)", kind="control")
                    _touch_board_wake_sentinel(db_path, "flt_sup", int(m_kill["seq"]))
                    t2.join(timeout=5.0)
                self.assertFalse(t2.is_alive())
                self.assertTrue(launched[2].terminated)
                k_turns = [e["message"]["content"] for e in _stdin_events(launched[2]) if e.get("event") == "user"]
                self.assertFalse(any("[control:kill]" in txt for txt in k_turns))
            finally:
                driver.close()

    def test_supervise_stream_worker_forwards_resume_cid_and_settings_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "sup_fwd.db"
            db = FleetBoardDB(db_path)
            db.create_fleet("Sup Fwd", fleet_id="flt_fwd", repo_root=str(root), status="done")
            db.upsert_member("flt_fwd", "w-fwd", node_alias="local", role="worker", transport="headless_stream", state="starting")
            launched: List[_FakePipeProc] = []

            def _fake_popen(argv: List[str], **_kw: Any) -> _FakePipeProc:
                proc = _FakePipeProc(argv)
                launched.append(proc)
                return proc

            spec = {
                "db_path": str(db_path),
                "fleet_id": "flt_fwd",
                "worker_name": "w-fwd",
                "node": "local",
                "resume_cid": "cid-sup-resume-88",
                "settings_json": "/tmp/lean-sup.json",
                "fallback_interval_s": 0.05,
                "sentinel_poll_s": 0.01,
            }
            ready_buf = io.StringIO()
            with (
                patch("harness.fleet.board_driver.subprocess.Popen", side_effect=_fake_popen),
                patch("harness.fleet.board_driver._redirect_fd_devnull"),
                patch.object(FleetBoardDriver, "ensure_broker", return_value={"port": 40971, "mode": "test"}),
                patch.dict(os.environ, {"AGYIS_FLEET_TOKEN_FILE": str(root / "sup_fwd_tokens.json")}),
                contextlib.redirect_stdout(ready_buf),
            ):
                rc = supervise_stream_worker(spec)

            self.assertEqual(rc, 0)
            self.assertEqual(len(launched), 1)
            self.assertIn("--resume", launched[0].argv)
            self.assertEqual(launched[0].argv[launched[0].argv.index("--resume") + 1], "cid-sup-resume-88")
            self.assertIn("--settings", launched[0].argv)
            self.assertEqual(launched[0].argv[launched[0].argv.index("--settings") + 1], "/tmp/lean-sup.json")
            ready_obj = json.loads(ready_buf.getvalue().splitlines()[0])
            self.assertTrue(ready_obj["ok"])
            self.assertEqual(ready_obj["handle"]["remote_conversation_id"], "cid-sup-resume-88")


class _FakeReviveRegistry:
    def __init__(self) -> None:
        self._handles: dict[tuple[str, str], object] = {}

    def get(self, fleet_id: str, worker_name: str) -> object | None:
        return self._handles.get((fleet_id, worker_name))


class _FakeReviveDriver:
    def __init__(self, board_db: FleetBoardDB) -> None:
        self.board_db = board_db
        self.registry = _FakeReviveRegistry()
        self.revive_calls: list[dict[str, object]] = []
        self._usage_runner = _make_usage_runner(90.0, 90.0)
        self._policy = None

    def stop_worker(self, _fleet_id: str, _worker_name: str) -> dict[str, object]:
        return {"ok": True}

    def revive_worker(
        self,
        fleet_id: str,
        worker_name: str,
        *,
        model: str = "",
        effort: str = "",
        message: str = "",
    ) -> dict[str, object]:
        self.revive_calls.append(
            {
                "fleet_id": fleet_id,
                "worker_name": worker_name,
                "model": model,
                "effort": effort,
                "message": message,
            }
        )
        return {"ok": True, "revived": True, "model": model, "effort": effort}


class TestIssue204Turn0StoppedRevive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "board.db"
        self.db = FleetBoardDB(self.db_path)
        self.fid = "flt_revive_204"
        self.db.create_fleet("Turn-0 Revive", fleet_id=self.fid)

    def test_switch_worker_model_relaunches_turn0_stopped_worker_without_cid(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-turn0",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
            conversation_id="",
            metadata={"brief": "Fix issue #204 cleanly"},
        )
        driver = _FakeReviveDriver(self.db)
        res = switch_worker_model_impl(
            driver,
            self.fid,
            "w-turn0",
            "gemini-helium-medium",
            reason="recover from invalid model id",
            usage_runner=_make_usage_runner(90.0, 90.0),
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["switched"][0]["revived"])
        self.assertEqual(len(driver.revive_calls), 1)
        call = driver.revive_calls[0]
        self.assertEqual(call["model"], "gemini-helium-medium")
        self.assertIn("Fix issue #204 cleanly", str(call["message"]))

    def test_switch_worker_model_recovers_brief_from_board_message_when_metadata_empty(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-board-brief",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
            conversation_id="",
        )
        self.db.post_message(self.fid, "coordinator", "@w-board-brief Real posted brief from board", kind="brief")
        driver = _FakeReviveDriver(self.db)
        res = switch_worker_model_impl(
            driver,
            self.fid,
            "w-board-brief",
            "gemini-helium-medium",
            reason="recover turn-0 exit",
            usage_runner=_make_usage_runner(90.0, 90.0),
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["switched"][0]["revived"])
        self.assertEqual(len(driver.revive_calls), 1)
        self.assertIn("Real posted brief from board", str(driver.revive_calls[0]["message"]))

    def test_switch_worker_model_does_not_relaunch_intentionally_suspended_worker_without_cid(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-susp",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
            conversation_id="",
            metadata={"suspended": True},
        )
        driver = _FakeReviveDriver(self.db)
        res = switch_worker_model_impl(
            driver,
            self.fid,
            "w-susp",
            "gemini-helium-medium",
            usage_runner=_make_usage_runner(90.0, 90.0),
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["switched"][0]["revived"])
        self.assertEqual(driver.revive_calls, [])

    def test_execute_fleet_revive_db_only_reports_no_live_driver(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-cli",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
        )
        res = execute_fleet_revive(self.db, self.fid, "w-cli", driver=None, model="gemini-helium-medium")
        self.assertTrue(res["ok"])
        self.assertFalse(res["delegated"])
        self.assertFalse(res["driver_attached"])
        self.assertTrue(res["db_only"])
        self.assertIn("no live FleetBoardDriver attached", res["note"])


if __name__ == "__main__":
    unittest.main()
