#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic CLI tests for `agyis flags [list|status|enable|disable|reset]`."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from harness.cli import build_parser, main as cli_main
from harness.cli_parsers_core import register_core_parsers
from harness.commands import cmd_flags as exported_cmd_flags


class _IsolatedCliEnv:
    """Isolate AGYIS_CONFIG_DIR and feature flag env vars for deterministic CLI tests."""

    def __init__(self, config_dir: Path, extra_env: dict[str, str] | None = None) -> None:
        self._config_dir = config_dir
        self._extra = extra_env or {}
        self._saved: dict[str, str | None] = {}

    def __enter__(self) -> _IsolatedCliEnv:
        keys = {
            "AGYIS_CONFIG_DIR",
            "AGYIS_HARNESS_STATE_DIR",
            "AGYIS_RELEASE_CHANNEL",
            "AGYIS_FEATURES",
            "NO_COLOR",
            *self._extra.keys(),
        }
        for k in list(os.environ):
            if k.startswith("AGYIS_FEATURE_"):
                keys.add(k)
        for k in keys:
            self._saved[k] = os.environ.get(k)
            os.environ.pop(k, None)
        os.environ["AGYIS_CONFIG_DIR"] = str(self._config_dir)
        os.environ["NO_COLOR"] = "1"
        for k, v in self._extra.items():
            os.environ[k] = v
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for k, orig in self._saved.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig


class TestFlagsCli(unittest.TestCase):
    """End-to-end hermetic CLI tests for `agyis flags`."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_dir = self.root / "global_cfg"
        self.ws_dir = self.root / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        (self.ws_dir / ".agyis").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = cli_main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_parser_pre_and_post_suppress_flag_forwarding(self) -> None:
        self.assertTrue(callable(exported_cmd_flags))
        raw_parser = argparse.ArgumentParser(prog="agyis")
        raw_subs = raw_parser.add_subparsers(dest="subcommand")
        register_core_parsers(raw_subs)
        self.assertIn("flags", getattr(raw_subs, "_name_parser_map", {}))

        parser = build_parser()

        # Shared flags BEFORE subcommand
        pre = parser.parse_args(["flags", "--json", "-w", str(self.ws_dir), "--channel", "rc", "list"])
        self.assertEqual(pre.subcommand, "flags")
        self.assertEqual(pre.flags_action, "list")
        self.assertTrue(pre.json)
        self.assertEqual(pre.workspace, self.ws_dir)
        self.assertEqual(pre.channel, "rc")

        # Shared flags AFTER subcommand
        post = parser.parse_args(
            ["flags", "enable", "watchtower_v2", "--scope", "workspace", "-w", str(self.ws_dir), "--channel", "dev", "--json"]
        )
        self.assertEqual(post.flags_action, "enable")
        self.assertEqual(post.flag, "watchtower_v2")
        self.assertEqual(post.scope, "workspace")
        self.assertEqual(post.workspace, self.ws_dir)
        self.assertEqual(post.channel, "dev")
        self.assertTrue(post.json)

        # Bare `agyis flags --json` defaults to list
        bare = parser.parse_args(["flags", "--json"])
        self.assertEqual(bare.subcommand, "flags")
        self.assertIsNone(bare.flags_action)
        self.assertTrue(bare.json)

    def test_list_and_status_text_and_json_modes(self) -> None:
        with _IsolatedCliEnv(self.cfg_dir):
            # Default action (no subcommand) lists all 5 flags; rc channel shows both [ON] and [OFF]
            rc, out, err = self._run_cli(["flags", "--channel", "rc", "-w", str(self.ws_dir)])
            self.assertEqual(rc, 0)
            self.assertEqual(err, "")
            self.assertIn("Agyis Feature Flags", out)
            self.assertIn("watchtower_v2", out)
            self.assertIn("cron_policy_automation", out)
            self.assertIn("[ON]", out)
            self.assertIn("[OFF]", out)

            # JSON list on rc channel
            rc_j, out_j, err_j = self._run_cli(["flags", "--json", "--channel", "rc", "list", "-w", str(self.ws_dir)])
            self.assertEqual(rc_j, 0)
            self.assertEqual(err_j, "")
            payload = json.loads(out_j)
            self.assertTrue(payload["success"])
            self.assertEqual(payload["action"], "list")
            self.assertEqual(payload["channel"], "rc")
            self.assertEqual(payload["count"], 5)
            by_name = {f["name"]: f for f in payload["flags"]}
            self.assertTrue(by_name["watchtower_v2"]["enabled"])
            self.assertFalse(by_name["swarm_task_graphs"]["enabled"])

            # Status for single flag (text + JSON)
            rc_s, out_s, _ = self._run_cli(["flags", "status", "watchtower_v2", "--channel", "rc", "-w", str(self.ws_dir)])
            self.assertEqual(rc_s, 0)
            self.assertIn("watchtower_v2 = ON", out_s)
            self.assertIn("default:rc", out_s)

            rc_sj, out_sj, _ = self._run_cli(
                ["flags", "status", "swarm_task_graphs", "--channel", "stable", "-w", str(self.ws_dir), "--json"]
            )
            self.assertEqual(rc_sj, 0)
            s_payload = json.loads(out_sj)
            self.assertTrue(s_payload["success"])
            self.assertEqual(s_payload["action"], "status")
            self.assertFalse(s_payload["flag"]["enabled"])

            # Status (all flags) with audit warning surfaced in text and JSON
            (self.ws_dir / ".agyis" / "config.json").write_text(
                json.dumps({"features": {"ghost_flag": True}}),
                encoding="utf-8",
            )
            rc_all, out_all, _ = self._run_cli(["flags", "status", "-w", str(self.ws_dir), "--channel", "stable"])
            self.assertEqual(rc_all, 0)
            self.assertIn("Audit Warning:", out_all)

            rc_all_j, out_all_j, _ = self._run_cli(
                ["flags", "--json", "status", "-w", str(self.ws_dir), "--channel", "stable"]
            )
            self.assertEqual(rc_all_j, 0)
            all_payload = json.loads(out_all_j)
            self.assertEqual(all_payload["audit"]["status"], "WARNING")
            self.assertEqual(all_payload["audit"]["unknown_flags"][0]["flag"], "ghost_flag")

    def test_enable_disable_reset_across_scopes_and_clean_error_exits(self) -> None:
        ws_cfg = self.ws_dir / ".agyis" / "config.json"
        ws_cfg.write_text(json.dumps({"stack": "python", "rea": False}), encoding="utf-8")

        with _IsolatedCliEnv(self.cfg_dir):
            # Enable in workspace scope (JSON)
            rc_en, out_en, err_en = self._run_cli(
                [
                    "flags",
                    "enable",
                    "watchtower_v2",
                    "--scope",
                    "workspace",
                    "-w",
                    str(self.ws_dir),
                    "--channel",
                    "stable",
                    "--json",
                ]
            )
            self.assertEqual(rc_en, 0)
            self.assertEqual(err_en, "")
            en_data = json.loads(out_en)
            self.assertTrue(en_data["success"])
            self.assertEqual(en_data["action"], "enable")
            self.assertEqual(en_data["scope"], "workspace")
            self.assertTrue(en_data["flag"]["enabled"])
            self.assertEqual(en_data["flag"]["source"], "workspace")
            self.assertEqual(Path(en_data["config_path"]), ws_cfg.resolve())

            # Disable in global scope (text)
            rc_dis, out_dis, err_dis = self._run_cli(
                ["flags", "disable", "opencode_audit_v2_ingestor", "--scope", "global", "--channel", "rc", "-w", str(self.ws_dir)]
            )
            self.assertEqual(rc_dis, 0)
            self.assertEqual(err_dis, "")
            self.assertIn("Disabled feature flag 'opencode_audit_v2_ingestor' (scope=global)", out_dis)
            self.assertIn("OFF (source=global", out_dis)

            # Reset in workspace scope (text)
            rc_rst, out_rst, err_rst = self._run_cli(
                ["flags", "reset", "watchtower_v2", "--scope", "workspace", "-w", str(self.ws_dir), "--channel", "stable"]
            )
            self.assertEqual(rc_rst, 0)
            self.assertEqual(err_rst, "")
            self.assertIn("Reset feature flag 'watchtower_v2' (scope=workspace)", out_rst)
            self.assertIn("OFF (source=default:stable", out_rst)
            self.assertEqual(json.loads(ws_cfg.read_text(encoding="utf-8")), {"stack": "python", "rea": False})

            # Unknown flag exits 1 cleanly (both text and JSON, zero raw traceback)
            rc_u1, out_u1, err_u1 = self._run_cli(["flags", "enable", "no_such_flag", "-w", str(self.ws_dir)])
            self.assertEqual(rc_u1, 1)
            self.assertEqual(out_u1, "")
            self.assertIn("Unknown feature flag 'no_such_flag'", err_u1)
            self.assertNotIn("Traceback", err_u1)

            rc_u2, out_u2, err_u2 = self._run_cli(["flags", "--json", "status", "no_such_flag", "-w", str(self.ws_dir)])
            self.assertEqual(rc_u2, 1)
            self.assertEqual(err_u2, "")
            u2_data = json.loads(out_u2)
            self.assertFalse(u2_data["success"])
            self.assertTrue(u2_data["error"].startswith("Unknown feature flag 'no_such_flag'"))

            # Invalid workspace directory exits 1 cleanly
            rc_bad_ws, out_bad_ws, err_bad_ws = self._run_cli(
                ["flags", "enable", "watchtower_v2", "--scope", "workspace", "-w", str(self.root / "missing_ws")]
            )
            self.assertEqual(rc_bad_ws, 1)
            self.assertEqual(out_bad_ws, "")
            self.assertIn("Workspace directory does not exist", err_bad_ws)

            # Malformed config.json exits 1 cleanly
            ws_cfg.write_text("{malformed", encoding="utf-8")
            rc_mal, out_mal, err_mal = self._run_cli(["flags", "--json", "list", "-w", str(self.ws_dir)])
            self.assertEqual(rc_mal, 1)
            self.assertEqual(err_mal, "")
            mal_data = json.loads(out_mal)
            self.assertFalse(mal_data["success"])
            self.assertIn("Malformed or unreadable config", mal_data["error"])

        # Pre-write validation: malformed AGYIS_RELEASE_CHANNEL, AGYIS_FEATURES, or sibling config
        # must fail closed with exit 1 WITHOUT mutating target config.json on disk.
        ws_orig_text = json.dumps({"stack": "python", "rea": False}, indent=2)
        ws_cfg.write_text(ws_orig_text, encoding="utf-8")
        with _IsolatedCliEnv(self.cfg_dir, {"AGYIS_RELEASE_CHANNEL": "bogus_chan"}):
            rc_bc, out_bc, err_bc = self._run_cli(
                ["flags", "enable", "watchtower_v2", "--scope", "workspace", "-w", str(self.ws_dir)]
            )
            self.assertEqual(rc_bc, 1)
            self.assertEqual(out_bc, "")
            self.assertIn("Unsupported AGYIS_RELEASE_CHANNEL", err_bc)
            self.assertEqual(ws_cfg.read_text(encoding="utf-8"), ws_orig_text)

        with _IsolatedCliEnv(self.cfg_dir, {"AGYIS_FEATURES": "+watchtower_v2=0"}):
            rc_bf, out_bf, err_bf = self._run_cli(
                ["flags", "--json", "enable", "watchtower_v2", "--scope", "workspace", "-w", str(self.ws_dir)]
            )
            self.assertEqual(rc_bf, 1)
            self.assertEqual(err_bf, "")
            self.assertFalse(json.loads(out_bf)["success"])
            self.assertEqual(ws_cfg.read_text(encoding="utf-8"), ws_orig_text)

        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg_dir / "config.json").write_text("{corrupt global", encoding="utf-8")
        with _IsolatedCliEnv(self.cfg_dir):
            rc_cg, out_cg, err_cg = self._run_cli(
                ["flags", "enable", "watchtower_v2", "--scope", "workspace", "-w", str(self.ws_dir)]
            )
            self.assertEqual(rc_cg, 1)
            self.assertEqual(out_cg, "")
            self.assertIn("Malformed or unreadable config", err_cg)
            self.assertEqual(ws_cfg.read_text(encoding="utf-8"), ws_orig_text)


if __name__ == "__main__":
    unittest.main()
