# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Ring 3 /fleet deep adapter & Hybrid Neon Strategist escalation (ADR-037)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.policy.models import RegentPolicy
from harness.regent.escalation import build_strategist_prompt, should_escalate_to_strategist
from harness.regent.probe import run_regent_probe
from harness.regent.signals import evaluate_regent_signals
from harness.regent.state import save_regent_state
from harness.regent.steer import dispatch_regent_steer


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


class TestRing3AndEscalation(unittest.TestCase):
    """Verify Ring 3 fleet signals, Tier B board_db fallback, and Neon Strategist escalation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.brain = self.root / "brain"
        self.state_dir = self.root / "state"
        self.ws = self.root / "ws"
        self.brain.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_ring3_fleet_nodes_ttl_monitor_and_scope_park(self) -> None:
        cid = "coord-r3"
        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 50_000}],
        )
        _write_jsonl(
            self.brain / cid / ".system_generated" / "swarm" / "board.jsonl",
            [
                {"seq": 1, "agent": "worker", "text": "Task A skipped pending missing pcap capture"},
            ],
        )
        (self.state_dir / "fleet_nodes.json").write_text(
            json.dumps({
                "nodes": [
                    {"alias": "imani", "host": "10.0.0.2", "reachable": False, "status": "offline"},
                    {"alias": "desktop", "host": "10.0.0.1", "reachable": True, "status": "online"},
                ],
                "third_party_sessions": [{"session_id": "3p-claude-1", "remaining_s": 42}],
            }),
            encoding="utf-8",
        )
        mon_file = self.state_dir / "fleet" / "monitors.json"
        mon_file.parent.mkdir(parents=True, exist_ok=True)
        mon_file.write_text(
            json.dumps({
                "fleet_id": "fl-1",
                "head_seq": 50,
                "members": [{
                    "name": "monitor",
                    "role": "monitor",
                    "state": "working",
                    "last_read_seq": 10,
                    "steps": 120,
                    "tokens_used": 90_000,
                    "metadata": {"steps_at_last_read": 0, "tokens_at_last_read": 0},
                }],
            }),
            encoding="utf-8",
        )

        snap = run_regent_probe(
            cid,
            workspace_root=self.ws,
            brain_dir=self.brain,
            state_dir=self.state_dir,
            git_runner=lambda _ws: {"head": "abc", "dirty_count": 0, "worktrees": 1},
            proc_runner=lambda: [],
            quota_runner=lambda: {"remaining_pct": 80.0},
        )
        codes = {s["code"] for s in snap["signals"]}
        self.assertIn("FLEET_NODE_UNREACHABLE", codes)
        self.assertIn("FLEET_3P_TTL_EXPIRING", codes)
        self.assertIn("STALE_MONITOR_CURSOR", codes)
        self.assertIn("SCOPE_PARK_DETECTED", codes)
        self.assertEqual(snap["fleet"]["fleet_id"], "fl-1")

    def test_should_escalate_to_strategist_and_cooldown(self) -> None:
        pol = RegentPolicy(strategist_model="Gemini Neon (High)")
        calm = [{"code": "WORKER_CONTEXT_AMBER", "kind": "RUNWAY", "severity": "MED", "summary": "ok"}]
        res_calm = should_escalate_to_strategist(calm, {"ticks_total": 5}, pol)
        self.assertFalse(res_calm["escalate"])
        self.assertEqual(res_calm["model"], "gemini-4-neon")

        custom_pol = RegentPolicy(strategist_model="Gemini Helium (Medium)")
        res_custom = should_escalate_to_strategist(calm, {"ticks_total": 5}, custom_pol)
        self.assertEqual(res_custom["model"], "gemini-4-helium")

        churn = [{"code": "FIX_LOOP_CHURN", "kind": "MACRO", "severity": "HIGH", "summary": "3 defects"}]
        res_hot = should_escalate_to_strategist(churn, {"ticks_total": 5, "last_strategist_tick": 2}, pol)
        self.assertTrue(res_hot["escalate"])
        self.assertIn("FIX_LOOP_CHURN", res_hot["trigger_signals"])

        res_cool = should_escalate_to_strategist(churn, {"ticks_total": 5, "last_strategist_tick": 4}, pol)
        self.assertFalse(res_cool["escalate"])
        self.assertEqual(res_cool["reason"], "COOLDOWN_TICK_GAP")

        stall_macro = [
            {"code": "TRUE_STALL", "kind": "OPS", "severity": "HIGH", "summary": "stalled on blocker"},
        ]
        self.assertTrue(should_escalate_to_strategist(stall_macro, {"ticks_total": 3}, pol)["escalate"])

        park = [{"code": "SCOPE_PARK_DETECTED", "kind": "MACRO", "severity": "HIGH", "summary": "parked"}]
        self.assertTrue(should_escalate_to_strategist(park, {"ticks_total": 3}, pol)["escalate"])

    def test_build_strategist_prompt_scrubbed_and_bounded(self) -> None:
        snap = {
            "cadence_state": "HOT",
            "coord": {"pct": 72.0, "zone": "AMBER"},
            "board_delta": [
                {"seq": i, "agent": "worker", "text": f"token=sk-1234567890abcdef1234567890 {self.ws}/secret.py " + ("x" * 120)}
                for i in range(1, 10)
            ],
        }
        sigs = [{"code": "SCOPE_PARK_DETECTED", "severity": "HIGH", "summary": "parked due to missing pcap"}]
        out = build_strategist_prompt("cid-99", snap, sigs, workspace_root=self.ws, max_bytes=1200)
        self.assertLessEqual(out["bytes"], 1200)
        self.assertNotIn("sk-1234567890abcdef1234567890", out["prompt"])
        self.assertNotIn(str(self.ws), out["prompt"])
        spec = out["invoke_subagent"]
        self.assertEqual(spec["TypeName"], "research")
        self.assertEqual(spec["Role"], "Regent Macro Strategist")
        self.assertIn("READ-ONLY", out["prompt"])

    def test_tier_b_fleet_board_uses_valid_kind_and_fail_open_mock(self) -> None:
        cid = "coord-fb"
        save_regent_state(cid, {"autonomy_override": "armed"}, state_dir=self.state_dir)
        pol = RegentPolicy(default_autonomy="armed", allow_tier_b_escalation=True)
        captured: list[dict] = []
        res = dispatch_regent_steer(
            cid, kind="OPS", severity="CRITICAL", message="Ring 3 wake",
            tier="fleet_board", fleet_id="fl-9", dry_run=False,
            state_dir=self.state_dir, policy=pol, snapshot={"coord": {"pct": 97.0}},
            fleet_poster=lambda fleet_id, text: (captured.append({"fleet_id": fleet_id, "text": text}), {"ok": True})[1],
            now_ts=50_000.0,
        )
        self.assertTrue(res["success"])
        self.assertEqual(captured[0]["fleet_id"], "fl-9")
        self.assertIn("tier=ESCALATION_FLEET", captured[0]["text"])

        # Without broker or fleet_poster, fails open cleanly.
        with patch("harness.regent.steer.resolve_remote_board_env", return_value=None), \
             patch("harness.regent.steer.discover_active_broker", return_value=None):
            res_fail = dispatch_regent_steer(
                cid, kind="OPS", severity="CRITICAL", message="No broker",
                tier="fleet_board", dry_run=False,
                state_dir=self.state_dir, policy=pol, snapshot={"coord": {"pct": 97.0}},
                now_ts=51_000.0,
            )
        self.assertFalse(res_fail["success"])
        self.assertEqual(res_fail["status"], "error")


if __name__ == "__main__":
    unittest.main()
