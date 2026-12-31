# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic CLI tests for `agyis regent` (#35, ADR-037)."""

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
from harness.cli_parsers_regent import register_regent_parser
from harness.commands.regent import cmd_regent
from harness.regent.state import save_quota_cache, save_regent_state, update_ledger_metrics


class TestRegentCli(unittest.TestCase):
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

    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        args = self.parser.parse_args(argv)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_regent(args)
        return rc, buf.getvalue()

    def test_regent_subparser_registered(self) -> None:
        sub_actions = [a for a in self.parser._actions if isinstance(a, argparse._SubParsersAction)]
        self.assertTrue(sub_actions)
        self.assertIn("regent", sub_actions[0].choices)
        regent_p = sub_actions[0].choices["regent"]
        nested = [a for a in regent_p._actions if isinstance(a, argparse._SubParsersAction)]
        self.assertTrue(nested)
        for act in ("probe", "attach", "watch", "steer", "status", "arm", "disarm", "pause", "resume", "retire", "succeed", "follow", "escalate"):
            self.assertIn(act, nested[0].choices)
        standalone = argparse.ArgumentParser(prog="agyis")
        register_regent_parser(standalone.add_subparsers(dest="command"))
        parsed = standalone.parse_args(["regent", "status", "--all"])
        self.assertEqual(parsed.regent_action, "status")
        self.assertTrue(parsed.all)
        status_p = nested[0].choices["status"]
        status_opts = {opt for act in status_p._actions for opt in act.option_strings}
        self.assertNotIn("--workspace", status_opts)
        with self.assertRaises(SystemExit) as ctx:
            self.parser.parse_args(["regent", "status", "--workspace", str(self.ws)])
        self.assertEqual(ctx.exception.code, 2)

    def test_feature_flag_gate_blocks_when_disabled(self) -> None:
        os.environ["AGYIS_FEATURE_REGENT_GOVERNOR"] = "0"
        rc, out = self._run_cli(["regent", "status", "--json", "--state-dir", str(self.state_dir)])
        self.assertEqual(rc, 2)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["flag"], "regent_governor")
        self.assertIn("agyis flags enable regent_governor", data["hint"])

        rc_force, out_force = self._run_cli(
            ["regent", "status", "--json", "--force", "--state-dir", str(self.state_dir)]
        )
        self.assertEqual(rc_force, 0)
        self.assertTrue(json.loads(out_force)["ok"])

    def test_probe_attach_watch_status_roundtrip(self) -> None:
        target = "cli-target-01"
        tdir = self.brain / target
        tdir.mkdir(parents=True)
        (tdir / "implementation_plan.md").write_text("# Plan\nship regent\n", encoding="utf-8")

        rc_att, out_att = self._run_cli([
            "regent", "attach", target, "--arm", "--json",
            "--workspace", str(self.ws), "--brain-dir", str(self.brain), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_att, 0)
        att_data = json.loads(out_att)
        self.assertEqual(att_data["mode"], "hot_btw")
        self.assertEqual(att_data["autonomy_override"], "armed")

        rc_prb, out_prb = self._run_cli([
            "regent", "probe", target, "--json",
            "--workspace", str(self.ws), "--brain-dir", str(self.brain), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_prb, 0)
        self.assertEqual(json.loads(out_prb)["target_cid"], target)

        rc_cmp, out_cmp = self._run_cli([
            "regent", "probe", target, "--compact",
            "--workspace", str(self.ws), "--brain-dir", str(self.brain), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_cmp, 0)
        self.assertTrue(out_cmp.strip())

        rc_w, out_w = self._run_cli([
            "regent", "watch", target, "--json",
            "--workspace", str(self.ws), "--brain-dir", str(self.brain), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_w, 0)
        w_data = json.loads(out_w)
        self.assertTrue(w_data["dry_run"])
        self.assertEqual(w_data["model_canonical"], "gemini-4-helium")
        self.assertIsInstance(w_data["payload"]["prompt"], list)

    def test_status_ab_roi_table_and_controls(self) -> None:
        t_hot = "roi-hot-1"
        t_cold = "roi-cold-1"
        save_regent_state(t_hot, {"mode": "hot_btw", "autonomy_override": "armed"}, state_dir=self.state_dir)
        update_ledger_metrics(t_hot, mode="hot_btw", tick_delta=4, silent_delta=3, input_tokens=1000, state_dir=self.state_dir)
        save_regent_state(t_cold, {"mode": "cold_sovereign", "autonomy_override": "advisory"}, state_dir=self.state_dir)
        update_ledger_metrics(t_cold, mode="cold_sovereign", tick_delta=2, silent_delta=2, input_tokens=400, state_dir=self.state_dir)

        rc_st, out_st = self._run_cli(["regent", "status", "--all", "--state-dir", str(self.state_dir)])
        self.assertEqual(rc_st, 0)
        self.assertIn("A/B ROI BY MODE:", out_st)
        self.assertIn("hot_btw", out_st)
        self.assertIn("cold_sovereign", out_st)
        self.assertIn("armed", out_st)

        rc_stj, out_stj = self._run_cli(["regent", "status", "--all", "--json", "--state-dir", str(self.state_dir)])
        self.assertEqual(rc_stj, 0)
        by_cid = {row["target_cid"]: row for row in json.loads(out_stj)["watches"]}
        self.assertEqual(by_cid[t_hot]["mode"], "hot_btw")
        self.assertEqual(by_cid[t_hot]["autonomy_override"], "armed")
        self.assertNotIn("state", by_cid[t_hot]["state"])
        self.assertEqual(by_cid[t_cold]["mode"], "cold_sovereign")
        self.assertEqual(by_cid[t_cold]["autonomy_override"], "advisory")

        for action in ("disarm", "pause", "resume", "arm"):
            rc_c, out_c = self._run_cli(["regent", action, t_hot, "--note", f"op:{action}", "--json", "--state-dir", str(self.state_dir)])
            self.assertEqual(rc_c, 0)
            self.assertTrue(json.loads(out_c)["ok"])

        summary_path = self.root / "artifacts" / "regent_summary.md"
        rc_ret, out_ret = self._run_cli([
            "regent", "retire", t_hot, "--write-summary", str(summary_path), "--json", "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_ret, 0)
        self.assertTrue(summary_path.is_file())
        self.assertIn(t_hot, summary_path.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(out_ret)["summary_path"], str(summary_path))

    def test_steer_dry_run_default_and_d6_block_exit_nonzero(self) -> None:
        target = "steer-target-1"
        save_regent_state(target, {"mode": "cold_sovereign", "autonomy_override": "armed"}, state_dir=self.state_dir)
        rc, out = self._run_cli([
            "regent", "steer", target,
            "--kind", "MACRO", "--severity", "HIGH",
            "--message", "Check board delta",
            "--json", "--workspace", str(self.ws), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertTrue(data.get("dry_run", True))
        self.assertTrue(data["ok"])

        rc_blk, out_blk = self._run_cli([
            "regent", "steer", target,
            "--kind", "OPS", "--severity", "HIGH",
            "--message", "Leak .dirtyroom/secrets.txt",
            "--json", "--workspace", str(self.ws), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_blk, 1)
        blk_data = json.loads(out_blk)
        self.assertFalse(blk_data["ok"])

        policy_dir = self.ws / ".agyis"
        policy_dir.mkdir(parents=True, exist_ok=True)
        (policy_dir / "policy.toml").write_text(
            "schema_version = 2\n[regent]\ndefault_autonomy = \"disarmed\"\n",
            encoding="utf-8",
        )
        t_pol = "steer-policy-1"
        save_regent_state(t_pol, {"mode": "cold_sovereign"}, state_dir=self.state_dir)
        rc_pol, out_pol = self._run_cli([
            "regent", "steer", t_pol,
            "--kind", "MACRO", "--severity", "HIGH",
            "--message", "Check policy",
            "--json", "--workspace", str(self.ws), "--state-dir", str(self.state_dir),
        ])
        self.assertEqual(rc_pol, 0)
        self.assertEqual(json.loads(out_pol)["reason"], "BLOCKED_DISARMED")


if __name__ == "__main__":
    unittest.main()
