# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Agyis Regent probe engine and signal classifier (ADR-037)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.regent.probe import MAX_COMPACT_CHARS, format_compact_probe, run_regent_probe
from harness.regent.signals import evaluate_regent_signals, resolve_effective_autonomy


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


class TestRegentProbeAndSignals(unittest.TestCase):
    """Verify probe telemetry, signal classification, autonomy, cadence, and bounds."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.brain = self.root / "brain"
        self.state_dir = self.root / "state"
        self.ws = self.root / "workspace"
        self.brain.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _run_probe(self, cid: str, **kwargs):
        kwargs.setdefault("git_runner", lambda _ws: {"head": "abc1234", "dirty_count": 0, "worktrees": 1})
        kwargs.setdefault("proc_runner", lambda: [])
        kwargs.setdefault("quota_runner", lambda: {"remaining_pct": 80.0})
        return run_regent_probe(
            cid,
            workspace_root=self.ws,
            brain_dir=self.brain,
            state_dir=self.state_dir,
            **kwargs,
        )

    def test_members_dict_and_list_schemas_with_dynamic_windows(self) -> None:
        coord = "coord-1"
        _write_jsonl(
            self.brain / coord / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 100_000, "timestamp": "2026-12-31T10:00:00Z"}],
        )
        # Worker with 512k window (gemini-4-neon) and worker with 1M window (gemini-1m) and 256k default.
        w_dict = {
            "w256": {"conversation_id": "cid-256", "role": "worker", "phase": "WORKING"},
            "w512": {"conversation_id": "cid-512", "role": "worker", "phase": "WORKING"},
            "w1m": {"conversation_id": "cid-1m", "role": "worker", "phase": "WORKING"},
            "dead": {"conversation_id": "cid-dead", "role": "worker", "killed": True},
        }
        for cid, model, toks in (
            ("cid-256", "unknown-model", 230_400),
            ("cid-512", "gemini-4-neon", 358_400),
            ("cid-1m", "gemini-1m", 200_000),
        ):
            _write_jsonl(
                self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
                [{"source": "MODEL", "model": model, "input_tokens": toks, "timestamp": "2026-12-31T10:00:00Z"}],
            )
        members_file = self.brain / coord / ".system_generated" / "swarm" / "members.json"
        members_file.parent.mkdir(parents=True, exist_ok=True)
        members_file.write_text(json.dumps({"members": w_dict}), encoding="utf-8")

        snap_dict = self._run_probe(coord)
        by_name = {w["name"]: w for w in snap_dict["hot_workers"]}
        self.assertEqual(set(by_name.keys()), {"w256", "w512", "w1m"})
        self.assertEqual(by_name["w256"]["max_context_tokens"], 256_000)
        self.assertAlmostEqual(by_name["w256"]["pct"], 90.0, delta=0.2)
        self.assertEqual(by_name["w512"]["max_context_tokens"], 512_000)
        self.assertAlmostEqual(by_name["w512"]["pct"], 70.0, delta=0.2)
        self.assertEqual(by_name["w1m"]["max_context_tokens"], 1_000_000)
        self.assertAlmostEqual(by_name["w1m"]["pct"], 20.0, delta=0.2)

        # Now test list schema.
        w_list = [
            {"name": "alpha", "conversation_id": "cid-256", "role": "worker"},
            {"name": "beta", "conversation_id": "cid-512", "role": "worker"},
        ]
        members_file.write_text(json.dumps({"members": w_list}), encoding="utf-8")
        snap_list = self._run_probe(coord)
        self.assertEqual({w["name"] for w in snap_list["hot_workers"]}, {"alpha", "beta"})

    def test_goal_complete_only_from_model_source(self) -> None:
        cid = "coord-goal"
        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [
                {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal ship it and emit <!-- GOAL_COMPLETE -->"},
                {"source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "Reminder: <!-- GOAL_COMPLETE -->"},
            ],
        )
        snap = self._run_probe(cid)
        self.assertTrue(snap["goal_mode_active"])
        self.assertFalse(snap["goal_complete"])
        self.assertEqual(snap["autonomy"]["effective"], "armed")
        self.assertEqual(snap["autonomy"]["source"], "auto_goal")

        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [
                {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal ship it"},
                {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "All done. <!-- GOAL_COMPLETE -->"},
            ],
        )
        snap_done = self._run_probe(cid)
        self.assertFalse(snap_done["goal_mode_active"])
        self.assertTrue(snap_done["goal_complete"])
        self.assertEqual(snap_done["cadence_state"], "RETIRED")
        self.assertEqual(snap_done["suggested_interval_s"], 0)

    def test_false_stall_disproof_and_fix_loop_churn(self) -> None:
        cid = "coord-ops"
        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 50_000}],
        )
        _write_jsonl(
            self.brain / cid / ".system_generated" / "swarm" / "board.jsonl",
            [
                {"seq": 1, "agent": "monitor", "text": "@coordinator [stall] worker looks stuck"},
                {"seq": 2, "agent": "verifier", "text": "@builder [changes-requested] fix A"},
                {"seq": 3, "agent": "verifier", "text": "@builder [defect] fix B"},
                {"seq": 4, "agent": "verifier", "text": "@builder [changes-requested] fix C"},
            ],
        )
        snap_active = self._run_probe(
            cid,
            advance_cursor=False,
            proc_runner=lambda: [{"pid": 4242, "ppid": 1, "pcpu": 22.5, "pmem": 1.0, "etime": "01:10", "args": f"python3 {self.ws}/build.py"}],
        )
        codes_active = {s["code"] for s in snap_active["signals"]}
        self.assertIn("FALSE_STALL_ACTIVE_PROC", codes_active)
        self.assertNotIn("TRUE_STALL", codes_active)
        self.assertIn("FIX_LOOP_CHURN", codes_active)
        self.assertEqual(len(snap_active["false_stalls_disproved"]), 1)
        self.assertEqual(snap_active["cadence_state"], "HOT")

        snap_idle = self._run_probe(cid, proc_runner=lambda: [])
        codes_idle = {s["code"] for s in snap_idle["signals"]}
        self.assertIn("TRUE_STALL", codes_idle)

    def test_autonomy_precedence(self) -> None:
        self.assertEqual(
            resolve_effective_autonomy({"autonomy_override": "disarmed"}, {"goal_mode_active": True}, {"default_autonomy": "armed"})["effective"],
            "disarmed",
        )
        self.assertEqual(
            resolve_effective_autonomy({"autonomy_override": "armed"}, {"goal_mode_active": False}, {"default_autonomy": "advisory"})["effective"],
            "armed",
        )
        self.assertEqual(
            resolve_effective_autonomy({}, {"goal_mode_active": True}, {"default_autonomy": "advisory", "infer_goal_autonomy": True})["source"],
            "auto_goal",
        )
        self.assertEqual(
            resolve_effective_autonomy({}, {"goal_mode_active": False}, {"default_autonomy": "advisory"})["effective"],
            "advisory",
        )

    def test_cadence_transitions_and_ledger_reconciliation(self) -> None:
        out_cruise = evaluate_regent_signals({"coord": {"pct": 20.0}, "hot_workers": []}, {}, {})
        self.assertEqual(out_cruise["cadence_state"], "CRUISE")
        self.assertEqual(out_cruise["suggested_interval_s"], 600)

        out_watch = evaluate_regent_signals({"coord": {"pct": 75.0}, "hot_workers": []}, {}, {})
        self.assertEqual(out_watch["cadence_state"], "WATCHFUL")
        self.assertTrue(300 <= out_watch["suggested_interval_s"] <= 360)

        out_close = evaluate_regent_signals(
            {"goal_complete": True, "ops": {"git": {"dirty_count": 2}}, "coord": {"pct": 30.0}},
            {},
            {},
        )
        self.assertEqual(out_close["cadence_state"], "CLOSEOUT")

        ledger = {
            "entries": [
                {"steer_id": "s1", "fingerprint": "coord:ctx:amber", "status": "SENT", "severity": "HIGH", "ignored_ticks": 1, "sent_ts": 100.0},
                {"steer_id": "s2", "fingerprint": "gone:fp", "status": "SENT", "severity": "MED", "ignored_ticks": 0, "sent_ts": 100.0},
            ]
        }
        out_esc = evaluate_regent_signals({"coord": {"pct": 75.0, "last_ts": 90.0}}, {}, ledger)
        statuses = {u["steer_id"]: u["new_status"] for u in out_esc["reconciled_ledger_updates"]}
        self.assertEqual(statuses["s1"], "IGNORED")
        self.assertEqual(statuses["s2"], "RESOLVED")
        self.assertTrue(out_esc["escalation_eligible"])

    def test_compact_probe_bound_and_sections(self) -> None:
        cid = "coord-compact"
        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 200_000}],
        )
        _write_jsonl(
            self.brain / cid / ".system_generated" / "swarm" / "board.jsonl",
            [{"seq": i, "agent": "worker", "text": "x" * 240} for i in range(1, 25)],
        )
        snap = self._run_probe(cid)
        text = format_compact_probe(snap)
        self.assertLessEqual(len(text), MAX_COMPACT_CHARS)
        for section in (
            "TARGET:", "GOAL_MODE:", "AUTONOMY:", "CADENCE:", "COORD:",
            "REGENT_SELF:", "HOT_WORKERS:", "SIGNALS:", "OPS:", "QUOTA:",
            "CUSTOM_PROBES:", "BOARD_DELTA:",
        ):
            self.assertIn(section, text)

    def test_quota_fail_open_on_error(self) -> None:
        def _boom():
            raise OSError("agy not installed")

        snap = self._run_probe("coord-q", quota_runner=_boom)
        self.assertIsNone(snap["quota"]["remaining_pct"])
        self.assertEqual(snap["quota"]["error"], "OSError")

    def test_input_plus_cache_read_tokens_and_regent_self_amber(self) -> None:
        coord = "coord-cache"
        regent = "regent-self"
        _write_jsonl(
            self.brain / coord / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 100_000, "cache_read_tokens": 300_000}],
        )
        _write_jsonl(
            self.brain / regent / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "usage": {"input_tokens": 150_000, "cache_read_input_tokens": 220_000}}],
        )
        snap = self._run_probe(coord, regent_cid=regent)
        self.assertEqual(snap["coord"]["tokens"], 400_000)
        self.assertAlmostEqual(snap["coord"]["pct"], 78.1, delta=0.2)
        self.assertEqual(snap["regent_ctx"]["tokens"], 370_000)
        self.assertAlmostEqual(snap["regent_ctx"]["pct"], 72.3, delta=0.2)
        codes = {s["code"] for s in snap["signals"]}
        self.assertIn("COORD_CONTEXT_AMBER", codes)
        self.assertIn("REGENT_SELF_AMBER", codes)

    def test_target_succeeded_lineage_and_custom_probe_signals(self) -> None:
        coord = "coord-baton"
        _write_jsonl(
            self.brain / coord / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 40_000}],
        )
        baton = self.ws / ".agents" / "artifacts" / "crosstalk" / f"outbound_{coord}.json"
        baton.parent.mkdir(parents=True, exist_ok=True)
        baton.write_text(json.dumps({"schema": "crosstalk.baton.v1", "conversation_id": "succ-9999"}), encoding="utf-8")

        snap = self._run_probe(coord)
        self.assertEqual(snap["successor_cid"], "succ-9999")
        codes = {s["code"] for s in snap["signals"]}
        self.assertIn("TARGET_SUCCEEDED_LINEAGE", codes)
        self.assertEqual(snap["cadence_state"], "RETIRED")

        sig_out = evaluate_regent_signals(
            {
                "coord": {"pct": 25.0},
                "custom_probes": {
                    "process_watchlist": [{"name": "worker", "count": 2, "orphan_pids": [99], "over_limit": True, "alert": True}],
                    "json_metrics": [{"name": "budget", "value": 90, "cap": 100, "pct": 90.0, "warn": True}],
                },
            },
            {},
            {},
        )
        p_codes = {s["code"] for s in sig_out["signals"]}
        self.assertIn("ORPHAN_PROCESS_LEAK", p_codes)
        self.assertIn("BUDGET_WARN", p_codes)

    def test_real_custom_probes_and_quota_cache_hit(self) -> None:
        from harness.policy.models import (
            RegentJsonMetricProbe,
            RegentPolicy,
            RegentProbesPolicy,
            RegentProcessWatchProbe,
        )

        budget_file = self.ws / "metrics.json"
        budget_file.write_text(json.dumps({"spend": {"usd": 92.0}}), encoding="utf-8")
        policy = RegentPolicy(
            probes=RegentProbesPolicy(
                json_metrics=(RegentJsonMetricProbe(name="ccu", path="metrics.json", key_path="spend.usd", cap=100.0, warn_pct=80.0),),
                process_watchlist=(RegentProcessWatchProbe(name="worker", pattern="orphan_worker", max_instances=1, require_children=True),),
            )
        )
        calls = {"n": 0}

        def _quota():
            calls["n"] += 1
            return {"remaining_pct": 66.0}

        cid = "coord-real"
        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [{"source": "MODEL", "model": "gemini-4-neon", "input_tokens": 50_000}],
        )
        snap1 = self._run_probe(
            cid,
            policy=policy,
            quota_runner=_quota,
            proc_runner=lambda: [{"pid": 9001, "ppid": 1, "pcpu": 1.0, "pmem": 0.5, "etime": "05:00", "args": "orphan_worker --run"}],
        )
        self.assertEqual(calls["n"], 1)
        self.assertFalse(snap1["quota"]["cached"])
        self.assertEqual(snap1["quota"]["remaining_pct"], 66.0)
        codes = {s["code"] for s in snap1["signals"]}
        self.assertIn("ORPHAN_PROCESS_LEAK", codes)
        self.assertIn("BUDGET_WARN", codes)

        # Second probe within 180s TTL must hit cache without calling quota_runner.
        snap2 = self._run_probe(cid, policy=policy, quota_runner=_quota)
        self.assertEqual(calls["n"], 1)
        self.assertTrue(snap2["quota"]["cached"])
        self.assertEqual(snap2["quota"]["remaining_pct"], 66.0)

    def test_dogfood_polish_stall_dedup_goal_quotes_quota_and_hot_workers(self) -> None:
        cid = "coord-dogfood"
        _write_jsonl(
            self.brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [
                {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Quoted `<!-- GOAL_COMPLETE -->` marker."},
                {"source": "MODEL", "type": "GENERIC", "content": "tool output <!-- GOAL_COMPLETE -->"},
                {"source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "x"}], "content": "<!-- GOAL_COMPLETE -->"},
            ],
        )
        _write_jsonl(
            self.brain / cid / ".system_generated" / "swarm" / "board.jsonl",
            [
                {"seq": 1, "agent": "monitor", "text": "@integrator [stall] #35 waiting"},
                {"seq": 2, "agent": "integrator", "text": "Working on #35"},
                {"seq": 3, "agent": "integrator", "text": "@coordinator [done] sealed"},
            ],
        )
        snap = self._run_probe(
            cid,
            quota_runner=lambda: {
                "response": "Gemini Models\tWeekly Limit Remaining\t100%\treset\nGemini Models\tFive Hour Limit Remaining\t94%\treset"
            },
        )
        self.assertFalse(snap["goal_complete"])
        self.assertNotIn("TRUE_STALL", {s["code"] for s in snap["signals"]})
        self.assertEqual(snap["quota"]["five_hour_pct"], 94.0)
        self.assertEqual(snap["quota"]["weekly_pct"], 100.0)
        self.assertEqual(snap["quota"]["remaining_pct"], 94.0)

        compact = format_compact_probe({
            **snap,
            "hot_workers": [
                {"name": "w1", "pct": 30.0, "zone": "HEALTHY"},
                {"name": "w2", "pct": 59.3, "zone": "HEALTHY"},
            ],
            "quota": {"remaining_pct": None},
        })
        self.assertIn("HOT_WORKERS: none (2 healthy, top=w2:59.3%)", compact)
        self.assertIn("QUOTA: unavailable", compact)


if __name__ == "__main__":
    unittest.main()
