# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for swarm coalescing templates and `agyis subagents barrier`."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import pytest

from harness.cli import build_parser
from harness.commands.subagents import (
    cmd_subagents,
    parse_duration_seconds,
    render_barrier_cli,
    wait_for_subagent_barrier,
)
from harness.subagents.prompt_templates import (
    GEMINI_PARALLEL_BATCHING_RULE,
    ONE_SHOT_FINAL_REPORT_RULE,
    SWARM_EFFICIENCY_GUIDANCE,
    build_role_subagent_prompt,
    list_role_playbooks,
)

pytestmark = pytest.mark.unit


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, dt: float) -> None:
        step = max(0.0, float(dt))
        self.sleeps.append(step)
        self.now += step


class TestSwarmTemplatesAndBarrier(unittest.TestCase):
    """Verifies One-Shot Final Reports, Gemini 4 2,050-tok batching, and zero-sleep barrier state machine."""

    def test_prompt_templates_include_one_shot_and_batching_guidance(self) -> None:
        self.assertEqual(len(SWARM_EFFICIENCY_GUIDANCE), 2)
        self.assertIn("One-Shot Final Reports", ONE_SHOT_FINAL_REPORT_RULE)
        self.assertIn("short_gap_swarm_message", ONE_SHOT_FINAL_REPORT_RULE)
        self.assertIn("2,050-tok", GEMINI_PARALLEL_BATCHING_RULE)
        self.assertIn("parallel", GEMINI_PARALLEL_BATCHING_RULE.lower())

        for pb in list_role_playbooks():
            prompt = build_role_subagent_prompt(pb.role, task="Complete slice")
            self.assertIn("Execution & Reporting Efficiency", prompt)
            self.assertIn(ONE_SHOT_FINAL_REPORT_RULE, prompt)
            self.assertIn(GEMINI_PARALLEL_BATCHING_RULE, prompt)

        opt_out = build_role_subagent_prompt("builder", task="Minimal", include_efficiency_guidance=False)
        self.assertNotIn("Execution & Reporting Efficiency", opt_out)

    def test_parse_duration_seconds_supports_numbers_and_suffixes(self) -> None:
        self.assertEqual(parse_duration_seconds(15), 15.0)
        self.assertEqual(parse_duration_seconds("15"), 15.0)
        self.assertEqual(parse_duration_seconds("15s"), 15.0)
        self.assertEqual(parse_duration_seconds("1.5s"), 1.5)
        self.assertEqual(parse_duration_seconds("2m"), 120.0)
        self.assertEqual(parse_duration_seconds("500ms"), 0.5)
        self.assertEqual(parse_duration_seconds("1h"), 3600.0)
        with self.assertRaises(ValueError):
            parse_duration_seconds("bad-unit")
        with self.assertRaises(ValueError):
            parse_duration_seconds(-5)

    def test_barrier_waits_for_terminal_and_full_quiet_window(self) -> None:
        clock = _FakeClock(start=100.0)

        def reader(cids: list[str]) -> dict[str, dict[str, object]]:
            # cid-1 finishes at t=100, cid-2 finishes at t=105
            cid2_state = "ACTIVE" if clock.now < 105.0 else "COMPLETED"
            return {
                "cid-1": {"role": "builder", "state": "PARKED", "last_heartbeat_iso": "2026-12-25T00:00:00Z"},
                "cid-2": {"role": "reviewer", "state": cid2_state, "last_heartbeat_iso": "2026-12-25T00:00:05Z"},
            }

        res = wait_for_subagent_barrier(
            ["cid-1,cid-2"],
            quiet_window_s=15.0,
            timeout_s=100.0,
            poll_interval_s=5.0,
            clock=clock.time,
            sleeper=clock.sleep,
            state_reader=reader,
        )
        self.assertTrue(res["released"])
        self.assertEqual(res["status"], "released")
        self.assertEqual(res["pending_cids"], [])
        self.assertEqual(res["quiet_elapsed_s"], 15.0)
        self.assertEqual(res["elapsed_s"], 20.0)
        self.assertEqual(res["counts"]["completed"], 1)
        self.assertEqual(res["counts"]["waiting"], 1)
        self.assertIn("Barrier released: 2/2", res["summary"])
        self.assertIn("cid-1", render_barrier_cli(res))

    def test_barrier_resets_quiet_window_on_new_activity(self) -> None:
        clock = _FakeClock(start=0.0)

        def reader(cids: list[str]) -> dict[str, dict[str, object]]:
            # Both waiting from t=0, but cid-1 updates heartbeat at t=10 -> must wait until t=25
            hb1 = "t0" if clock.now < 10.0 else "t10"
            return {
                "cid-1": {"role": "w1", "state": "WAITING", "last_heartbeat_iso": hb1},
                "cid-2": {"role": "w2", "state": "COMPLETED", "last_heartbeat_iso": "t0"},
            }

        res = wait_for_subagent_barrier(
            ["cid-1", "cid-2"],
            quiet_window_s=15.0,
            timeout_s=60.0,
            poll_interval_s=5.0,
            clock=clock.time,
            sleeper=clock.sleep,
            state_reader=reader,
        )
        self.assertTrue(res["released"])
        self.assertEqual(res["elapsed_s"], 25.0)
        self.assertEqual(res["quiet_elapsed_s"], 15.0)

    def test_barrier_timeout_and_empty_cids(self) -> None:
        clock = _FakeClock(start=0.0)

        def reader(cids: list[str]) -> dict[str, dict[str, object]]:
            return {
                "cid-done": {"role": "w1", "state": "COMPLETED", "last_heartbeat_iso": "t0"},
                "cid-busy": {"role": "w2", "state": "ACTIVE", "last_heartbeat_iso": "t0"},
            }

        res = wait_for_subagent_barrier(
            ["cid-done", "cid-busy"],
            quiet_window_s=15.0,
            timeout_s=20.0,
            poll_interval_s=5.0,
            clock=clock.time,
            sleeper=clock.sleep,
            state_reader=reader,
        )
        self.assertFalse(res["released"])
        self.assertEqual(res["status"], "timeout")
        self.assertEqual(res["pending_cids"], ["cid-busy"])
        self.assertEqual(res["elapsed_s"], 20.0)

        empty_res = wait_for_subagent_barrier([], clock=clock.time, sleeper=clock.sleep)
        self.assertFalse(empty_res["released"])
        self.assertEqual(empty_res["status"], "error")

    def test_cli_barrier_end_to_end_with_temp_brain_dir_and_backward_compat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cid = "11111111-2222-4333-8444-555555555555"
            log_dir = brain / cid / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            (log_dir / "transcript.jsonl").write_text(
                json.dumps({"type": "USER_INPUT", "content": "[AGYIS-ROLE: builder] do work"}) + "\n"
                + json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "content": "Finished."}) + "\n",
                encoding="utf-8",
            )

            parser = build_parser()
            args = parser.parse_args([
                "subagents", "barrier",
                "--cids", cid,
                "--quiet-window", "0s",
                "--timeout", "5s",
                "--brain-dir", str(brain),
                "-w", str(root),
                "--json",
            ])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cmd_subagents(args)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["released"])
            self.assertEqual(payload["counts"]["completed"], 1)

            # Backward compatibility: `agyis subagents --liveness --json` still parses & runs.
            legacy_args = parser.parse_args([
                "subagents", "--liveness", "--all", "--brain-dir", str(brain), "-w", str(root), "--json",
            ])
            self.assertEqual(legacy_args.action, "list")
            self.assertTrue(legacy_args.liveness)
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = cmd_subagents(legacy_args)
            self.assertEqual(rc2, 0)
            rows = json.loads(buf2.getvalue())
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["conversation_id"], cid)


if __name__ == "__main__":
    unittest.main()
