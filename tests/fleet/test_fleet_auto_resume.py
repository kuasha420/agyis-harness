# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Fleet Auto-Resume Nudge Controller & Zero-Post Stall Recovery (<1.0s)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

from harness.fleet.auto_resume import (
    AutoResumeTracker,
    DEFAULT_AUTO_NUDGE_COOLDOWN_S,
    DEFAULT_MAX_AUTO_NUDGES,
    ENV_AUTO_NUDGE_COOLDOWN_S,
    ENV_MAX_AUTO_NUDGES,
    clamp_auto_nudge_cooldown_s,
    clamp_max_auto_nudges,
    format_auto_resume_nudge,
    format_stall_escalation,
    is_exempt_worker,
    is_terminal_worker_post,
    resolve_auto_resume_config,
)
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import (
    FleetBoardDriver,
    WorkerHandle,
    apply_stream_event,
    send_turn_to_worker,
    supervise_stream_worker,
)
from harness.fleet.board_mentions import parse_post
from harness.fleet.manifest import FleetNode
from harness.remote.runner import RemoteRunner


class _FakePipeProc:
    """Hermetic duck-typed subprocess.Popen replacement with in-memory pipes."""

    def __init__(self, argv: List[str]) -> None:
        self.argv = list(argv)
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self._rc: Optional[int] = None

    def poll(self) -> Optional[int]:
        return self._rc

    def terminate(self) -> None:
        self._rc = 0

    def wait(self, timeout: Optional[float] = None) -> int:
        self._rc = 0
        return 0


def _read_user_turns(proc: _FakePipeProc) -> List[str]:
    turns: List[str] = []
    for raw in proc.stdin.getvalue().splitlines():
        if not raw.strip():
            continue
        obj = json.loads(raw)
        if obj.get("event") == "user":
            turns.append(str((obj.get("message") or {}).get("content") or ""))
    return turns


class TestAutoResumeConfigAndTagMatching(unittest.TestCase):
    """Verify defaults, bounds clamping, precedence, and terminal post tag detection."""

    def test_defaults_clamping_and_precedence(self) -> None:
        self.assertEqual(DEFAULT_MAX_AUTO_NUDGES, 3)
        self.assertEqual(DEFAULT_AUTO_NUDGE_COOLDOWN_S, 25.0)

        # Clamping bounds: max_auto_nudges in 0..5, cooldown_s in 0.0..300.0
        self.assertEqual(clamp_max_auto_nudges(-5), 0)
        self.assertEqual(clamp_max_auto_nudges(0), 0)
        self.assertEqual(clamp_max_auto_nudges(5), 5)
        self.assertEqual(clamp_max_auto_nudges(99), 5)
        self.assertEqual(clamp_max_auto_nudges("bad"), 3)
        self.assertEqual(clamp_max_auto_nudges(True), 3)

        self.assertEqual(clamp_auto_nudge_cooldown_s(-10.0), 0.0)
        self.assertEqual(clamp_auto_nudge_cooldown_s(0.0), 0.0)
        self.assertEqual(clamp_auto_nudge_cooldown_s(500.0), 300.0)
        self.assertEqual(clamp_auto_nudge_cooldown_s("nan"), 25.0)
        self.assertEqual(clamp_auto_nudge_cooldown_s("inf"), 25.0)
        self.assertEqual(clamp_auto_nudge_cooldown_s(True), 25.0)

        # Precedence: explicit > spec > env > defaults
        env = {ENV_MAX_AUTO_NUDGES: "4", ENV_AUTO_NUDGE_COOLDOWN_S: "40.5"}
        self.assertEqual(resolve_auto_resume_config(env={}), (3, 25.0))
        self.assertEqual(resolve_auto_resume_config(env=env), (4, 40.5))
        self.assertEqual(
            resolve_auto_resume_config(spec={"max_auto_nudges": 2, "auto_nudge_cooldown_s": 12.0}, env=env),
            (2, 12.0),
        )
        self.assertEqual(
            resolve_auto_resume_config(
                max_auto_nudges=0,
                auto_nudge_cooldown_s=5.0,
                spec={"max_auto_nudges": 2, "auto_nudge_cooldown_s": 12.0},
                env=env,
            ),
            (0, 5.0),
        )

    def test_terminal_worker_post_detection_ignores_briefs_and_code_spans(self) -> None:
        self.assertTrue(is_terminal_worker_post({"kind": "done", "text": "completed"}))
        self.assertTrue(is_terminal_worker_post({"kind": "blocker", "text": "waiting on human approval"}))
        self.assertTrue(is_terminal_worker_post({"kind": "post", "is_done": True, "text": "ok"}))
        self.assertTrue(is_terminal_worker_post({"kind": "post", "is_blocker": True, "text": "blocked"}))
        self.assertTrue(is_terminal_worker_post({"kind": "post", "text": "@coordinator [DONE] landed"}))
        self.assertTrue(is_terminal_worker_post({"kind": "post", "text": "@coordinator [blocker] missing token"}))
        self.assertTrue(is_terminal_worker_post({"kind": "post", "text": "@coordinator [need-human] confirm push"}))
        self.assertFalse(is_terminal_worker_post({"kind": "brief", "is_blocker": True, "text": "post [done] or [blocker]"}))
        self.assertFalse(is_terminal_worker_post({"kind": "post", "text": "still running; will post `[done]` later"}))
        self.assertFalse(is_terminal_worker_post({"kind": "post", "text": "```\n[blocker]\n```\nworking on tests"}))
        self.assertFalse(is_terminal_worker_post({"kind": "post", "text": "build at 50%"}))

        # Stall escalation text MUST parse strictly as is_stall=True, is_done=False (even if activity mentions tags!)
        stall_plain = format_stall_escalation("pod-a", 3, steps=4, activity="still running")
        self.assertIn("without posting `[done]` or `[blocker]`", stall_plain)
        parsed_plain = parse_post(stall_plain)
        self.assertTrue(parsed_plain["is_stall"])
        self.assertFalse(parsed_plain["is_done"])
        self.assertEqual(parsed_plain["tags"], ["stall"])

        stall_dirty_act = format_stall_escalation("pod-a", 3, steps=4, activity="echoed [done] and [blocker] and `code`")
        parsed_dirty = parse_post(stall_dirty_act)
        self.assertTrue(parsed_dirty["is_stall"])
        self.assertFalse(parsed_dirty["is_done"])
        self.assertEqual(parsed_dirty["tags"], ["stall"])

        # Exempt worker name matching even when role defaults to "worker"
        for name in ("monitor", "monitor-1", "fleet-monitor", "fleet-monitor-2", "narrator", "Narrator-3", "coordinator"):
            self.assertTrue(is_exempt_worker("worker", name), name)
        for name in ("pod-a", "pod-monitor-exporter", "worker-1", "verifier"):
            self.assertFalse(is_exempt_worker("worker", name), name)


class TestAutoResumeControllerLifecycle(unittest.TestCase):
    """Verify deterministic cooldown, nudging, stopping conditions, Turn-2 reset, and single escalation."""

    def _setup_fleet(
        self,
        root: Path,
        *,
        max_auto_nudges: int = 3,
        cooldown_s: float = 25.0,
        enable_peer_relay: bool = False,
    ) -> tuple[FleetBoardDB, FleetBoardDriver, List[float], List[_FakePipeProc], FleetNode]:
        db = FleetBoardDB(root / "board.db")
        db.create_fleet("Overnight Flight", fleet_id="flt_ar", coordinator_cid="cid-coord", repo_root=str(root))
        db.upsert_member("flt_ar", "coordinator", node_alias="anchor", role="coordinator", transport="local", state="waiting")
        now = [100.0]
        launched: List[_FakePipeProc] = []
        node = FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)
        driver = FleetBoardDriver(
            db,
            anchor_port=40912,
            popen_factory=lambda argv, **_kw: (launched.append(p := _FakePipeProc(argv)) or p),
            ssh_runner=RemoteRunner(socket_dir=root / "ssh"),
            broker_file=root / "broker.json",
            token_file=root / "tokens.json",
            enable_peer_relay=enable_peer_relay,
            max_auto_nudges=max_auto_nudges,
            auto_nudge_cooldown_s=cooldown_s,
            clock=lambda: now[0],
        )
        self.addCleanup(driver.close)
        return db, driver, now, launched, node

    def _spawn(
        self,
        db: FleetBoardDB,
        driver: FleetBoardDriver,
        node: FleetNode,
        worker: str,
        *,
        role: str = "worker",
        brief: str = "Build and test module, then post [done] or [blocker].",
    ) -> WorkerHandle:
        db.upsert_member("flt_ar", worker, node_alias="local", role=role, transport="headless_stream", state="starting")
        if brief:
            db.post_message("flt_ar", "coordinator", f"@{worker} {brief}", kind="brief")
        return driver.spawn_headless_stream_worker("flt_ar", worker, node, brief=brief, role=role)

    def _emit_waiting_result(
        self, driver: FleetBoardDriver, handle: WorkerHandle, *, summary: str = "turn complete; waiting", steps: int = 4
    ) -> None:
        line = json.dumps({"event": "result", "summary": summary, "steps": steps, "tokens_used": 1200}) + "\n"
        driver.consume_worker_stream(handle, [line])

    def test_zero_post_waiting_cooldown_nudge_then_done_stops_nudging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, driver, now, launched, node = self._setup_fleet(Path(tmp), max_auto_nudges=3, cooldown_s=25.0)
            handle = self._spawn(db, driver, node, "pod-a")
            proc = launched[0]

            # Worker finishes Turn 1 without posting [done]/[blocker] -> enters waiting at t=100.0
            self._emit_waiting_result(driver, handle, summary="launched bg build")
            self.assertEqual(handle.state, "waiting")
            self.assertEqual(handle.waiting_since_mono, 100.0)

            # Before cooldown elapses: zero nudges
            now[0] = 124.9
            self.assertEqual(driver.check_auto_resume(), [])
            self.assertEqual(handle.auto_nudges_sent, 0)
            self.assertEqual(len(_read_user_turns(proc)), 1)

            # Cooldown elapses at t=125.0 -> Nudge 1/3 fires and persists metadata
            now[0] = 125.0
            actions = driver.check_auto_resume()
            self.assertEqual(len(actions), 1)
            self.assertEqual(actions[0]["action"], "nudge")
            self.assertEqual(actions[0]["nudge"], 1)
            self.assertEqual(handle.auto_nudges_sent, 1)
            self.assertEqual(handle.state, "working")
            self.assertIsNone(handle.waiting_since_mono)
            mem = db.get_member("flt_ar", "pod-a")
            assert mem is not None
            self.assertEqual(mem["metadata"].get("auto_nudges_sent"), 1)
            turns = _read_user_turns(proc)
            self.assertEqual(len(turns), 2)
            self.assertEqual(turns[1], format_auto_resume_nudge(1, 3))

            # Worker wakes up, posts [done], and returns to waiting
            db.post_message("flt_ar", "pod-a", "@coordinator [done] commit abc123 all tests green")
            now[0] = 135.0
            self._emit_waiting_result(driver, handle, summary="posted done")
            now[0] = 250.0
            self.assertEqual(driver.check_auto_resume(), [])
            self.assertEqual(driver.check_auto_resume(), [])
            self.assertEqual(handle.auto_nudges_sent, 1)
            self.assertEqual(len(_read_user_turns(proc)), 2)

    def test_blocker_and_need_human_and_non_main_channel_stop_nudging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, driver, now, launched, node = self._setup_fleet(Path(tmp), max_auto_nudges=3, cooldown_s=10.0)
            db.create_channel("flt_ar", "backend", topic="backend")

            h_blk = self._spawn(db, driver, node, "pod-blk")
            h_hum = self._spawn(db, driver, node, "pod-hum")
            h_ch = self._spawn(db, driver, node, "pod-ch")

            db.post_message("flt_ar", "pod-blk", "@coordinator [blocker] missing SSH key")
            db.post_message("flt_ar", "pod-hum", "@coordinator [need-human] approve migration")
            db.post_message("flt_ar", "pod-ch", "@coordinator [done] api green", channel="backend")

            for h in (h_blk, h_hum, h_ch):
                self._emit_waiting_result(driver, h)

            now[0] = 200.0
            self.assertEqual(driver.check_auto_resume(), [])
            for idx, h in enumerate((h_blk, h_hum, h_ch)):
                self.assertEqual(h.auto_nudges_sent, 0)
                self.assertEqual(len(_read_user_turns(launched[idx])), 1)

            # Verify kind="blocker" / is_blocker=True posts without literal "[blocker]" text also stop nudging
            h_kblk = self._spawn(db, driver, node, "pod-kblk")
            self._emit_waiting_result(driver, h_kblk)
            orig_read = db.read_messages
            with patch.object(
                db,
                "read_messages",
                side_effect=lambda fid, **kw: [
                    *orig_read(fid, **kw),
                    {"seq": h_kblk.last_dispatch_seq + 100, "agent": "pod-kblk", "kind": "blocker", "is_blocker": True, "text": "waiting on human approval"},
                ],
            ):
                now[0] = 300.0
                self.assertEqual(driver.check_auto_resume(), [])
                self.assertEqual(h_kblk.auto_nudges_sent, 0)

    def test_exempt_roles_inactive_fleet_disabled_and_invalid_states_never_nudged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db, driver, now, launched, node = self._setup_fleet(root, max_auto_nudges=3, cooldown_s=5.0)

            # Monitor role (via handle, via DB role, AND via canonical name with default role="worker")
            h_mon = self._spawn(db, driver, node, "fleet-mon", role="monitor")
            h_mon_db = self._spawn(db, driver, node, "mon-db", role="worker")
            db.upsert_member("flt_ar", "mon-db", node_alias="local", role="monitor", transport="headless_stream", state="waiting")
            h_mon_name = self._spawn(db, driver, node, "fleet-monitor", role="worker")
            h_narr_name = self._spawn(db, driver, node, "narrator-1", role="worker")
            h_coord = self._spawn(db, driver, node, "coord-alias", role="coordinator")
            h_no_turn = self._spawn(db, driver, node, "no-brief", brief="")
            h_no_turn.state = "waiting"
            h_working = self._spawn(db, driver, node, "busy-w")
            h_visible = WorkerHandle(
                fleet_id="flt_ar", worker_name="vis-w", node_alias="local",
                transport="visible", state="waiting", turns_sent=1, waiting_since_mono=100.0,
            )
            driver.registry.register(h_visible)

            for h in (h_mon, h_mon_db, h_mon_name, h_narr_name, h_coord):
                self._emit_waiting_result(driver, h)

            now[0] = 200.0
            self.assertEqual(driver.check_auto_resume(), [])
            self.assertEqual(h_mon.auto_nudges_sent, 0)
            self.assertEqual(h_mon_db.auto_nudges_sent, 0)
            self.assertEqual(h_mon_name.auto_nudges_sent, 0)
            self.assertEqual(h_narr_name.auto_nudges_sent, 0)
            self.assertEqual(h_coord.auto_nudges_sent, 0)
            self.assertEqual(h_working.auto_nudges_sent, 0)

            # Fleet status done / archived stops nudging even for an eligible worker
            h_elig = self._spawn(db, driver, node, "pod-elig")
            self._emit_waiting_result(driver, h_elig)
            db.create_fleet("Overnight Flight", fleet_id="flt_ar", status="done")
            now[0] = 300.0
            self.assertEqual(driver.check_auto_resume(), [])
            db.create_fleet("Overnight Flight", fleet_id="flt_ar", status="archived")
            now[0] = 400.0
            self.assertEqual(driver.check_auto_resume(), [])
            self.assertEqual(h_elig.auto_nudges_sent, 0)

            # max_auto_nudges=0 completely disables nudging AND escalation
            db.create_fleet("Overnight Flight", fleet_id="flt_ar", status="active")
            disabled_tracker = AutoResumeTracker(
                db, send_turn_to_worker, max_auto_nudges=0, cooldown_s=0.0, clock=lambda: now[0]
            )
            res = disabled_tracker.check_handle(h_elig)
            self.assertEqual(res["action"], "noop")
            self.assertEqual(res["reason"], "disabled")
            self.assertEqual(h_elig.auto_nudges_sent, 0)
            self.assertFalse(h_elig.auto_resume_escalated)

    def test_turn2_followup_advances_dispatch_seq_and_resets_nudge_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, driver, now, launched, node = self._setup_fleet(Path(tmp), max_auto_nudges=2, cooldown_s=10.0)
            handle = self._spawn(db, driver, node, "pod-b")
            proc = launched[0]

            # Turn 1 stalls -> Nudge 1/2 fires
            self._emit_waiting_result(driver, handle, summary="bg test running")
            now[0] += 10.0
            a1 = driver.check_auto_resume()
            self.assertEqual([(a["action"], a["nudge"]) for a in a1], [("nudge", 1)])
            self.assertEqual(handle.auto_nudges_sent, 1)

            # Worker posts [done] for Turn 1 -> stops nudging
            done1 = db.post_message("flt_ar", "pod-b", "@coordinator [done] turn 1 complete")
            self._emit_waiting_result(driver, handle, summary="turn 1 done")
            now[0] += 30.0
            self.assertEqual(driver.check_auto_resume(), [])

            # Coordinator sends Turn 2 follow-up -> advances last_dispatch_seq & resets auto_nudges_sent to 0
            fu = db.post_message("flt_ar", "coordinator", "@pod-b please also fix lint")
            d_res = driver.deliver_followup("flt_ar", "pod-b", fu["text"], seq=int(fu["seq"]))
            self.assertTrue(d_res["ok"])
            self.assertGreaterEqual(handle.last_dispatch_seq, int(fu["seq"]))
            self.assertGreater(handle.last_dispatch_seq, int(done1["seq"]))
            self.assertEqual(handle.auto_nudges_sent, 0)
            self.assertFalse(handle.auto_resume_escalated)
            mem_reset = db.get_member("flt_ar", "pod-b")
            assert mem_reset is not None
            self.assertEqual(mem_reset["metadata"].get("auto_nudges_sent"), 0)

            # Turn 2 enters waiting without a NEW [done]/[blocker] -> gets a fresh Nudge 1/2 (NOT blocked by Turn 1 [done]!)
            self._emit_waiting_result(driver, handle, summary="lint running in bg")
            now[0] += 10.0
            a2 = driver.check_auto_resume()
            self.assertEqual([(a["action"], a["nudge"]) for a in a2], [("nudge", 1)])
            self.assertEqual(handle.auto_nudges_sent, 1)
            self.assertIn("[FLEET-AUTO-RESUME nudge=1/2]", _read_user_turns(proc)[-1])

    def test_exhaustion_escalates_once_without_spam_and_allows_coordinator_revival(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, driver, now, launched, node = self._setup_fleet(Path(tmp), max_auto_nudges=2, cooldown_s=10.0)
            handle = self._spawn(db, driver, node, "pod-imani")
            proc = launched[0]

            # Waiting #1 -> Nudge 1/2
            self._emit_waiting_result(driver, handle, summary="waiting after cargo build", steps=5)
            now[0] += 10.0
            self.assertEqual([(a["action"], a["nudge"]) for a in driver.check_auto_resume()], [("nudge", 1)])

            # Waiting #2 -> Nudge 2/2
            self._emit_waiting_result(driver, handle, summary="still waiting", steps=6)
            now[0] += 10.0
            self.assertEqual([(a["action"], a["nudge"]) for a in driver.check_auto_resume()], [("nudge", 2)])

            # Waiting #3 -> budget exhausted -> ONE [stall] escalation + state="stalled"
            self._emit_waiting_result(driver, handle, summary="parked without posting", steps=7)
            now[0] += 10.0
            esc = driver.check_auto_resume()
            self.assertEqual(len(esc), 1)
            self.assertEqual(esc[0]["action"], "escalate")
            self.assertTrue(handle.auto_resume_escalated)
            self.assertEqual(handle.state, "stalled")

            mem = db.get_member("flt_ar", "pod-imani")
            assert mem is not None
            self.assertEqual(mem["state"], "stalled")
            self.assertEqual(mem["metadata"].get("auto_nudges_sent"), 2)
            self.assertTrue(mem["metadata"].get("auto_resume_escalated"))

            expected_text = format_stall_escalation("pod-imani", 2, steps=7, activity="parked without posting")
            stall_msgs = [m for m in db.read_messages("flt_ar", since=0, limit=50) if m.get("kind") == "stall"]
            self.assertEqual(len(stall_msgs), 1)
            self.assertEqual(stall_msgs[0]["text"], expected_text)
            self.assertTrue(stall_msgs[0]["is_stall"])
            self.assertFalse(stall_msgs[0]["is_done"])
            self.assertEqual(stall_msgs[0]["tags"], ["stall"])
            self.assertIn("coordinator", stall_msgs[0]["mentions"])

            # Subsequent ticks NEVER spam extra nudges or extra [stall] messages
            for _ in range(5):
                now[0] += 60.0
                self.assertEqual(driver.check_auto_resume(), [])
            self.assertEqual(len(_read_user_turns(proc)), 3)  # Turn 1 + Nudge 1 + Nudge 2
            self.assertEqual(len([m for m in db.read_messages("flt_ar", since=0, limit=50) if m.get("kind") == "stall"]), 1)

            # Coordinator follow-up revives stalled worker cleanly with fresh nudge budget
            revive = db.post_message("flt_ar", "coordinator", "@pod-imani check build log and report")
            r_res = driver.deliver_followup("flt_ar", "pod-imani", revive["text"], seq=int(revive["seq"]))
            self.assertTrue(r_res["ok"])
            self.assertEqual(handle.state, "working")
            self.assertEqual(handle.auto_nudges_sent, 0)
            self.assertFalse(handle.auto_resume_escalated)


class TestAutoResumeWiringIntegration(unittest.TestCase):
    """Verify PeerWakeupRelay tick wiring in FleetBoardDriver and CLI supervise_stream_worker."""

    def test_peer_relay_tick_delivers_pending_mention_before_auto_resume_and_nudges_when_idle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Relay Wiring", fleet_id="flt_rel", repo_root=str(root))
            db.upsert_member("flt_rel", "coordinator", role="coordinator", state="waiting")
            db.upsert_member("flt_rel", "pod-r", node_alias="local", role="worker", transport="headless_stream", state="starting")
            now = [500.0]
            launched: List[_FakePipeProc] = []
            driver = FleetBoardDriver(
                db,
                anchor_port=40912,
                popen_factory=lambda argv, **_kw: (launched.append(p := _FakePipeProc(argv)) or p),
                ssh_runner=RemoteRunner(socket_dir=root / "ssh"),
                broker_file=root / "broker.json",
                token_file=root / "tokens.json",
                enable_peer_relay=True,
                peer_relay_poll_interval=0.5,
                max_auto_nudges=2,
                auto_nudge_cooldown_s=10.0,
                clock=lambda: now[0],
            )
            assert driver.peer_relay is not None

            node = FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)
            handle = driver.spawn_headless_stream_worker("flt_rel", "pod-r", node, brief="Run task")
            try:
                self.assertTrue(driver.peer_relay.is_running())
                driver.peer_relay.stop()
                proc = launched[0]
                apply_stream_event(db, "flt_rel", "pod-r", json.dumps({"event": "result", "summary": "turn 1 parked"}), handle=handle, clock=lambda: now[0])

                # 1) Pending coordinator @mention posted at cooldown expiry MUST be delivered FIRST (no spurious nudge!)
                db.post_message("flt_rel", "coordinator", "@pod-r follow-up before nudge")
                now[0] = 515.0
                driver.peer_relay.poll_once()
                turns_after_mention = _read_user_turns(proc)
                self.assertEqual(len(turns_after_mention), 2)
                self.assertIn("follow-up before nudge", turns_after_mention[1])
                self.assertEqual(handle.auto_nudges_sent, 0)

                # 2) When worker parks again with NO pending mention, poll_once() fires auto-resume Nudge 1/2
                apply_stream_event(db, "flt_rel", "pod-r", json.dumps({"event": "result", "summary": "turn 2 parked"}), handle=handle, clock=lambda: now[0])
                now[0] = 530.0
                driver.peer_relay.poll_once()
                self.assertEqual(handle.auto_nudges_sent, 1)
                self.assertIn("[FLEET-AUTO-RESUME nudge=1/2]", _read_user_turns(proc)[-1])
            finally:
                for t in (handle._stdout_thread, handle._stderr_thread):
                    if t is not None and t.is_alive():
                        t.join(timeout=2.0)
                driver.close()

    def test_supervise_stream_worker_auto_nudges_escalates_and_respects_env_disable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_file = root / "sup_ar.db"
            db = FleetBoardDB(db_file)
            db.create_fleet("Supervisor Auto-Resume", fleet_id="flt_sup_ar", repo_root=str(root))
            db.upsert_member("flt_sup_ar", "coordinator", role="coordinator", state="waiting")
            db.upsert_member("flt_sup_ar", "pod-stall", node_alias="local", role="worker", transport="headless_stream", state="starting")
            db.post_message("flt_sup_ar", "coordinator", "@pod-stall Run overnight task", kind="brief")

            # Live OS-pipe fake process simulating Flight 051: emits `result` without posting [done]/[blocker]
            out_r, out_w = os.pipe()
            out_rf, out_wf = os.fdopen(out_r, "r", encoding="utf-8"), os.fdopen(out_w, "w", encoding="utf-8")
            captured_turns: List[str] = []

            class _LiveStallStdin:
                def write(self, data: str) -> int:
                    for raw in data.splitlines():
                        if not raw.strip():
                            continue
                        obj = json.loads(raw)
                        if obj.get("event") == "user":
                            captured_turns.append(str((obj.get("message") or {}).get("content") or ""))
                            step_num = 3 + len(captured_turns)
                            resp = "bg build started" if len(captured_turns) == 1 else "still no post"
                            out_wf.write(
                                json.dumps({
                                    "event": "result",
                                    "result": {"conversation_id": "cid-ar-1", "status": "success", "response": resp, "steps": step_num},
                                })
                                + "\n"
                            )
                            out_wf.flush()
                    return len(data)

                def flush(self) -> None:
                    pass

                def close(self) -> None:
                    with contextlib.suppress(OSError):
                        out_wf.close()

            class _LiveStallProc:
                def __init__(self, _argv: List[str], **_kw: Any) -> None:
                    self.stdin = _LiveStallStdin()
                    self.stdout = out_rf
                    self.stderr = io.StringIO()
                    self._rc: Optional[int] = None

                def poll(self) -> Optional[int]:
                    return self._rc

                def terminate(self) -> None:
                    self._rc = 0
                    self.stdin.close()

                def wait(self, timeout: Optional[float] = None) -> int:
                    self._rc = 0
                    return 0

            spec = {
                "db_path": str(db_file),
                "fleet_id": "flt_sup_ar",
                "worker_name": "pod-stall",
                "node": "local",
                "brief": "@pod-stall Run overnight task",
                "role": "worker",
                "max_auto_nudges": 1,
                "auto_nudge_cooldown_s": 0.03,
            }
            rc_holder: List[int] = []
            ready_buf = io.StringIO()

            def _run_sup() -> None:
                with contextlib.redirect_stdout(ready_buf):
                    rc_holder.append(supervise_stream_worker(spec))

            with (
                patch("harness.fleet.board_driver.subprocess.Popen", side_effect=_LiveStallProc),
                patch("harness.fleet.board_driver._redirect_fd_devnull"),
                patch.object(FleetBoardDriver, "ensure_broker", return_value={"port": 40912, "mode": "test"}),
                patch.dict(os.environ, {"AGYIS_FLEET_TOKEN_FILE": str(root / "sup_tokens.json")}),
            ):
                t = threading.Thread(target=_run_sup, daemon=True)
                t.start()
                stall_ev = threading.Event()
                deadline = time.monotonic() + 5.0
                stall_msgs: List[Dict[str, Any]] = []
                while time.monotonic() < deadline:
                    stall_msgs = [m for m in db.read_messages("flt_sup_ar", since=0, limit=50) if m.get("kind") == "stall"]
                    mem = db.get_member("flt_sup_ar", "pod-stall") or {}
                    if stall_msgs and mem.get("state") == "stalled":
                        break
                    stall_ev.wait(0.01)

                db.create_fleet("Supervisor Auto-Resume", fleet_id="flt_sup_ar", status="done")
                t.join(timeout=5.0)

            with contextlib.suppress(OSError):
                out_rf.close()

            self.assertEqual(rc_holder, [0])
            self.assertEqual(len(stall_msgs), 1)
            self.assertIn("@coordinator [stall] Worker 'pod-stall' entered waiting 1x", stall_msgs[0]["text"])
            self.assertIn("steps=5", stall_msgs[0]["text"])
            self.assertIn("last activity: still no post", stall_msgs[0]["text"])
            mem_final = db.get_member("flt_sup_ar", "pod-stall")
            assert mem_final is not None
            self.assertEqual(mem_final["state"], "stalled")
            self.assertEqual(mem_final["metadata"].get("auto_nudges_sent"), 1)
            self.assertTrue(mem_final["metadata"].get("auto_resume_escalated"))
            self.assertEqual(len(captured_turns), 2)
            self.assertEqual(captured_turns[1], format_auto_resume_nudge(1, 1))

            # Verify AGYIS_FLEET_MAX_AUTO_NUDGES=0 disables nudging via env & failed pipe write never increments nudges
            with patch.dict(os.environ, {ENV_MAX_AUTO_NUDGES: "0", ENV_AUTO_NUDGE_COOLDOWN_S: "0"}):
                d_off = FleetBoardDriver(db, anchor_port=40912, token_file=root / "t_off.json", enable_peer_relay=False)
                self.addCleanup(d_off.close)
                self.assertEqual(d_off.auto_resume.max_auto_nudges, 0)
                self.assertEqual(d_off.auto_resume.cooldown_s, 0.0)

            class _BrokenStdin:
                def write(self, _s: str) -> int:
                    raise BrokenPipeError("pipe closed")

                def flush(self) -> None:
                    pass

            db.create_fleet("Supervisor Auto-Resume", fleet_id="flt_sup_ar", status="active")
            db.upsert_member("flt_sup_ar", "pod-bp", node_alias="local", role="worker", transport="headless_stream", state="waiting")
            h_bp = WorkerHandle(
                fleet_id="flt_sup_ar", worker_name="pod-bp", node_alias="local",
                stdin=_BrokenStdin(), state="waiting", turns_sent=1, waiting_since_mono=1.0,  # type: ignore[arg-type]
            )
            tracker = AutoResumeTracker(db, send_turn_to_worker, max_auto_nudges=2, cooldown_s=0.0, clock=lambda: 10.0)
            err_res = tracker.check_handle(h_bp)
            self.assertEqual(err_res["action"], "error")
            self.assertEqual(h_bp.auto_nudges_sent, 0)
            self.assertEqual(h_bp.state, "stopped")


if __name__ == "__main__":
    unittest.main()
