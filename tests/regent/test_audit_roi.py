# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Regent A/B ROI audit, `agyis audit regent`, Wave 2 CLI verbs, and SKILL.md."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from harness.cli import build_parser
from harness.commands.audit import cmd_audit
from harness.commands.regent import cmd_regent
from harness.regent.roi import aggregate_regent_roi, format_regent_roi_table
from harness.regent.state import (
    append_ledger_entry,
    save_quota_cache,
    save_regent_state,
    update_ledger_metrics,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_PATH = REPO_ROOT / "harness" / "skills" / "regent" / "SKILL.md"


class TestRegentAuditRoiAndWave2Cli(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.brain = self.root / "brain"
        self.state_dir = self.root / "state"
        self.ws.mkdir(parents=True)
        self.brain.mkdir(parents=True)
        self.state_dir.mkdir(parents=True)

        self._old_env = {
            k: os.environ.get(k)
            for k in ("AGYIS_HARNESS_STATE_DIR", "AGYIS_FEATURE_REGENT_GOVERNOR")
        }
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)
        os.environ["AGYIS_FEATURE_REGENT_GOVERNOR"] = "1"
        save_quota_cache({"ok": True, "cached": True}, state_dir=self.state_dir)
        self.addCleanup(self._restore_env)
        self.parser = build_parser()

    def _restore_env(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _seed_watches(self) -> None:
        hot = "hot-1"
        save_regent_state(hot, {"mode": "hot_btw", "autonomy_override": "armed"}, state_dir=self.state_dir)
        update_ledger_metrics(
            hot, mode="hot_btw", tick_delta=10, silent_delta=8,
            input_tokens=2000, cache_read_tokens=8000, output_tokens=500,
            false_stalls_delta=1, self_succession_delta=1, retired=True,
            state_dir=self.state_dir,
        )
        append_ledger_entry(hot, {"steer_id": "s1", "status": "sent"}, state_dir=self.state_dir)
        append_ledger_entry(hot, {"steer_id": "s2", "status": "sent"}, state_dir=self.state_dir)
        append_ledger_entry(hot, {"steer_id": "s1", "status": "resolved"}, state_dir=self.state_dir)

        cold = "cold-1"
        save_regent_state(cold, {"mode": "cold_sovereign", "autonomy_override": "advisory"}, state_dir=self.state_dir)
        update_ledger_metrics(
            cold, mode="cold_sovereign", tick_delta=5, silent_delta=5,
            input_tokens=500, cache_read_tokens=1500, output_tokens=100,
            retired=False, state_dir=self.state_dir,
        )

    def test_aggregate_regent_roi_empty_and_math(self) -> None:
        empty = aggregate_regent_roi(state_dir=self.state_dir)
        self.assertEqual(empty["total"]["watches"], 0)
        self.assertEqual(empty["total"]["silent_ratio_pct"], 0.0)
        self.assertEqual(empty["total"]["cache_hit_pct"], 0.0)
        self.assertEqual(empty["total"]["tokens_per_tick"], 0.0)

        self._seed_watches()
        rep = aggregate_regent_roi(state_dir=self.state_dir)
        hot = rep["modes"]["hot_btw"]
        cold = rep["modes"]["cold_sovereign"]
        tot = rep["total"]

        self.assertEqual(hot["watches"], 1)
        self.assertEqual(hot["silent_ratio_pct"], 80.0)
        self.assertEqual(hot["cache_hit_pct"], 80.0)
        self.assertEqual(hot["resolution_rate_pct"], 50.0)
        self.assertEqual(hot["tokens_per_tick"], 1000.0)
        self.assertEqual(hot["self_successions"], 1)

        self.assertEqual(cold["watches"], 1)
        self.assertEqual(cold["silent_ratio_pct"], 100.0)
        self.assertEqual(cold["cache_hit_pct"], 75.0)
        self.assertEqual(cold["tokens_per_tick"], 400.0)

        self.assertEqual(tot["watches"], 2)
        self.assertEqual(tot["ticks_total"], 15)
        self.assertEqual(tot["ticks_silent"], 13)

        retired_only = aggregate_regent_roi(state_dir=self.state_dir, include_active=False)
        self.assertEqual(retired_only["total"]["watches"], 1)
        self.assertEqual(retired_only["modes"]["cold_sovereign"]["watches"], 0)

        table = format_regent_roi_table(rep)
        self.assertIn("Hot /btw", table)
        self.assertIn("Cold Sovereign", table)
        self.assertIn("Total", table)
        self.assertNotIn(str(self.state_dir), table)

    def test_audit_regent_cli_json_and_table(self) -> None:
        self._seed_watches()
        args_json = self.parser.parse_args(["audit", "regent", "--json", "--state-dir", str(self.state_dir)])
        buf_j = io.StringIO()
        with redirect_stdout(buf_j):
            rc_j = cmd_audit(args_json)
        self.assertEqual(rc_j, 0)
        data = json.loads(buf_j.getvalue())
        self.assertEqual(data["total"]["watches"], 2)

        args_txt = self.parser.parse_args(["audit", "regent", "--state-dir", str(self.state_dir)])
        buf_t = io.StringIO()
        with redirect_stdout(buf_t):
            rc_t = cmd_audit(args_txt)
        self.assertEqual(rc_t, 0)
        self.assertIn("Regent A/B ROI Audit", buf_t.getvalue())

    def test_wave2_regent_cli_actions_registered_and_run(self) -> None:
        sub_actions = [a for a in self.parser._actions if isinstance(a, argparse._SubParsersAction)]
        regent_p = sub_actions[0].choices["regent"]
        nested = [a for a in regent_p._actions if isinstance(a, argparse._SubParsersAction)]
        for act in ("succeed", "follow", "escalate"):
            self.assertIn(act, nested[0].choices)

        target = "w2-target-1"
        save_regent_state(target, {"mode": "cold_sovereign", "autonomy_override": "armed"}, state_dir=self.state_dir)

        for argv in (
            ["regent", "succeed", target, "--json", "--workspace", str(self.ws), "--brain-dir", str(self.brain), "--state-dir", str(self.state_dir)],
            ["regent", "follow", target, "--json", "--workspace", str(self.ws), "--state-dir", str(self.state_dir)],
            ["regent", "escalate", target, "--json", "--workspace", str(self.ws), "--brain-dir", str(self.brain), "--state-dir", str(self.state_dir)],
        ):
            args = self.parser.parse_args(argv)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cmd_regent(args)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])

    def test_skill_md_wave2_docs_and_line_limit(self) -> None:
        raw = SKILL_PATH.read_text(encoding="utf-8")
        self.assertLessEqual(len(raw.splitlines()), 130)
        self.assertLess(len(raw.encode("utf-8")), 24_000)
        for token in ("agyis regent succeed", "agyis regent follow", "agyis regent escalate", "agyis audit regent", "regent-watch"):
            self.assertIn(token, raw)


if __name__ == "__main__":
    unittest.main()
