# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Regent D6-guarded [REGENT-V1] steering & escalation (ADR-037)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.policy.models import RegentPolicy
from harness.regent.signals import RegentSignal, evaluate_regent_signals
from harness.regent.state import append_ledger_entry, load_regent_ledger, save_regent_state
from harness.regent.steer import (
    dispatch_regent_steer,
    evaluate_steer_gates,
    format_regent_v1_envelope,
    set_regent_control,
)


class TestRegentSignalsAndSteer(unittest.TestCase):
    """Verify [REGENT-V1] formatting, gating, Tier B escalation, D6 guards, and control state."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_envelope_format_coordinator_and_tier_b(self) -> None:
        env_a = format_regent_v1_envelope("RUNWAY", "HIGH", "rs-1", "cid-abc", "HOT", "Compact soon")
        self.assertIn("[REGENT-V1 kind=RUNWAY severity=HIGH id=rs-1]", env_a)
        self.assertNotIn("tier=", env_a)
        env_b = format_regent_v1_envelope("OPS", "CRITICAL", "rs-2", "w-1", "HOT", "Wake", tier="direct_worker")
        self.assertIn("tier=ESCALATION_WORKER", env_b)
        env_f = format_regent_v1_envelope("OPS", "CRITICAL", "rs-3", "f-1", "HOT", "Board", tier="fleet_board")
        self.assertIn("tier=ESCALATION_FLEET", env_f)
        sig = RegentSignal(code="TRUE_STALL", kind="OPS", severity="HIGH", fingerprint="fp-1", summary="stalled")
        with self.assertRaises(FrozenInstanceError):
            sig.severity = "LOW"  # type: ignore[misc]

    def test_autonomy_pause_and_mid_turn_deferral(self) -> None:
        pol = RegentPolicy(default_autonomy="advisory")
        # Advisory -> ADVISORY_ONLY
        g_adv = evaluate_steer_gates("c1", kind="OPS", severity="HIGH", fingerprint="fp1", state={}, ledger={}, snapshot={}, policy=pol)
        self.assertFalse(g_adv["allowed"])
        self.assertEqual(g_adv["reason"], "ADVISORY_ONLY")
        self.assertTrue(g_adv["dry_run_only"])

        # Disarmed beats /goal
        g_dis = evaluate_steer_gates("c1", kind="OPS", severity="CRITICAL", fingerprint="fp1", state={"autonomy_override": "disarmed"}, ledger={}, snapshot={"goal_mode_active": True}, policy=pol)
        self.assertEqual(g_dis["reason"], "BLOCKED_DISARMED")

        # Paused beats armed
        g_p = evaluate_steer_gates("c1", kind="OPS", severity="HIGH", fingerprint="fp1", state={"autonomy_override": "armed", "paused": True}, ledger={}, snapshot={}, policy=pol)
        self.assertEqual(g_p["reason"], "BLOCKED_PAUSED")

        # MED deferred mid-turn, CRITICAL immediate
        snap_run = {"target_run_state": "RUN_STATE_RUNNING"}
        g_med = evaluate_steer_gates("c1", kind="OPS", severity="MED", fingerprint="fp1", state={"autonomy_override": "armed"}, ledger={}, snapshot=snap_run, policy=pol)
        self.assertEqual(g_med["reason"], "DEFERRED_MID_TURN")
        g_crit = evaluate_steer_gates("c1", kind="OPS", severity="CRITICAL", fingerprint="fp1", state={"autonomy_override": "armed"}, ledger={}, snapshot=snap_run, policy=pol)
        self.assertTrue(g_crit["allowed"])

    def test_cooldown_hourly_session_and_ignored_backoff_caps(self) -> None:
        now = 10_000.0
        pol = RegentPolicy(default_autonomy="armed", steer_cooldown_seconds=900, max_steers_per_hour=2, max_steers_per_session=3, ignored_backoff_limit=2)
        lg_cd = {"entries": [{"kind": "OPS", "fingerprint": "fp-a", "status": "SENT", "sent_ts": now - 100.0}]}
        self.assertEqual(
            evaluate_steer_gates("c1", kind="OPS", severity="HIGH", fingerprint="fp-a", ledger=lg_cd, policy=pol, now_ts=now)["reason"],
            "BLOCKED_COOLDOWN",
        )
        lg_hr = {
            "entries": [
                {"kind": "OPS", "fingerprint": "fp-1", "status": "SENT", "sent_ts": now - 200.0},
                {"kind": "OPS", "fingerprint": "fp-2", "status": "SENT", "sent_ts": now - 100.0},
            ]
        }
        self.assertEqual(
            evaluate_steer_gates("c1", kind="OPS", severity="HIGH", fingerprint="fp-3", ledger=lg_hr, policy=pol, now_ts=now)["reason"],
            "BLOCKED_HOURLY_CAP",
        )
        lg_sess = {
            "entries": [
                {"kind": "OPS", "fingerprint": f"fp-{i}", "status": "RESOLVED", "sent_ts": now - 7200.0 * (i + 1)}
                for i in range(3)
            ]
        }
        self.assertEqual(
            evaluate_steer_gates("c1", kind="OPS", severity="HIGH", fingerprint="fp-new", ledger=lg_sess, policy=pol, now_ts=now)["reason"],
            "BLOCKED_SESSION_CAP",
        )
        lg_ign = {
            "entries": [
                {"kind": "MACRO", "fingerprint": "fp-x", "status": "IGNORED", "sent_ts": now - 8000.0},
                {"kind": "MACRO", "fingerprint": "fp-y", "status": "IGNORED", "sent_ts": now - 4000.0},
            ]
        }
        self.assertEqual(
            evaluate_steer_gates("c1", kind="MACRO", severity="HIGH", fingerprint="fp-z", ledger=lg_ign, policy=pol, now_ts=now)["reason"],
            "BLOCKED_IGNORED_BACKOFF",
        )

    def test_tier_b_escalation_gate_and_live_dispatch(self) -> None:
        cid = "coord-esc"
        save_regent_state(cid, {"autonomy_override": "armed"}, state_dir=self.state_dir)
        pol = RegentPolicy(default_autonomy="armed", allow_tier_b_escalation=True, ignored_backoff_limit=2)

        # Denied when coordinator healthy
        denied = dispatch_regent_steer(
            cid, kind="OPS", severity="HIGH", message="Direct poke",
            tier="direct_worker", worker_cid="worker-1", dry_run=False,
            state_dir=self.state_dir, policy=pol, snapshot={"coord": {"pct": 30.0}},
            steer_runner=lambda _d, _m: {"success": True},
        )
        self.assertFalse(denied["success"])
        self.assertEqual(denied["reason"], "BLOCKED_TIER_B_PRECONDITION")

        # Allowed when coord >= 95% RED/OOC
        sent: list[tuple[str, str]] = []
        allowed = dispatch_regent_steer(
            cid, kind="OPS", severity="CRITICAL", message="Compact worker",
            tier="direct_worker", worker_cid="worker-1", dry_run=False,
            state_dir=self.state_dir, policy=pol, snapshot={"coord": {"pct": 96.0}},
            steer_runner=lambda d, m: (sent.append((d, m)), {"success": True})[1],
            now_ts=20_000.0,
        )
        self.assertTrue(allowed["success"])
        self.assertEqual(sent[0][0], "worker-1")
        self.assertIn("tier=ESCALATION_WORKER", sent[0][1])
        ledger = load_regent_ledger(cid, state_dir=self.state_dir)
        self.assertEqual(ledger["metrics"]["steers_sent"], 1)

        # Fleet board escalation returning {"ok": True} like remote_board_post()
        posted: list[str] = []
        f_res = dispatch_regent_steer(
            cid, kind="OPS", severity="CRITICAL", message="Fleet alert",
            tier="fleet_board", fleet_id="fleet-1", dry_run=False,
            state_dir=self.state_dir, policy=pol, snapshot={"coord": {"pct": 96.0}},
            fleet_poster=lambda fleet_id, text: (posted.append(text), {"ok": True})[1],
            now_ts=21_000.0,
        )
        self.assertTrue(f_res["success"])
        self.assertIn("tier=ESCALATION_FLEET", posted[0])
        self.assertEqual(load_regent_ledger(cid, state_dir=self.state_dir)["metrics"]["steers_sent"], 2)

    def test_d6_dirtyroom_and_self_target_blocked(self) -> None:
        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "self-cid"}):
            res_self = dispatch_regent_steer("self-cid", kind="OPS", severity="HIGH", message="hi", state_dir=self.state_dir)
            self.assertEqual(res_self["reason"], "BLOCKED_SELF_TARGET")
            res_worker_self = dispatch_regent_steer(
                "other-cid", kind="OPS", severity="HIGH", message="hi",
                tier="direct_worker", worker_cid="self-cid", state_dir=self.state_dir,
            )
            self.assertEqual(res_worker_self["reason"], "BLOCKED_SELF_TARGET")
        res_dr = dispatch_regent_steer(
            "other-cid", kind="OPS", severity="HIGH", message="see .dirtyroom/secret.bin",
            state_dir=self.state_dir,
        )
        self.assertEqual(res_dr["reason"], "BLOCKED_DIRTYROOM")

    def test_control_actions_and_closed_loop_reconciliation(self) -> None:
        cid = "coord-ctrl"
        r1 = set_regent_control(cid, "arm", note="walk", state_dir=self.state_dir, now_ts=100.0)
        self.assertEqual(r1["state"]["autonomy_override"], "armed")
        r2 = set_regent_control(cid, "pause", state_dir=self.state_dir, now_ts=110.0)
        self.assertTrue(r2["state"]["paused"])
        r3 = set_regent_control(cid, "resume", state_dir=self.state_dir, now_ts=120.0)
        self.assertFalse(r3["state"]["paused"])
        r4 = set_regent_control(cid, "retire", state_dir=self.state_dir, now_ts=130.0)
        self.assertTrue(r4["state"]["retired"])
        self.assertIsNotNone(load_regent_ledger(cid, state_dir=self.state_dir)["metrics"]["retired_at"])

        # Closed-loop SENT -> ACKNOWLEDGED -> RESOLVED / IGNORED
        append_ledger_entry(cid, {"steer_id": "s-ack", "fingerprint": "coord:ctx:amber", "status": "SENT", "severity": "HIGH", "sent_ts": 50.0}, state_dir=self.state_dir)
        append_ledger_entry(cid, {"steer_id": "s-res", "fingerprint": "old:fp", "status": "SENT", "severity": "MED", "sent_ts": 50.0}, state_dir=self.state_dir)
        out = evaluate_regent_signals({"coord": {"pct": 75.0, "last_ts": 80.0}}, {}, load_regent_ledger(cid, state_dir=self.state_dir))
        st_map = {u["steer_id"]: u["new_status"] for u in out["reconciled_ledger_updates"]}
        self.assertEqual(st_map["s-ack"], "ACKNOWLEDGED")
        self.assertEqual(st_map["s-res"], "RESOLVED")


if __name__ == "__main__":
    unittest.main()
