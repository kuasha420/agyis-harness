#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and contract tests for harness.runtime.feature_flags."""

from __future__ import annotations

import contextlib
from dataclasses import FrozenInstanceError
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from harness.runtime.feature_flags import (
    FEATURE_REGISTRY,
    VALID_CHANNELS,
    VALID_STAGES,
    audit_feature_flags,
    evaluate_feature_flag,
    get_feature_spec,
    is_feature_enabled,
    list_feature_flags,
    resolve_feature_channel,
    set_feature_flag,
)


class _IsolatedFeatureEnv:
    """Context manager isolating AGYIS_CONFIG_DIR and feature/channel env vars."""

    def __init__(self, config_dir: Path, extra_env: dict[str, str] | None = None) -> None:
        self._config_dir = config_dir
        self._extra = extra_env or {}
        self._saved: dict[str, str | None] = {}

    def __enter__(self) -> _IsolatedFeatureEnv:
        keys = {
            "AGYIS_CONFIG_DIR",
            "AGYIS_HARNESS_STATE_DIR",
            "AGYIS_RELEASE_CHANNEL",
            "AGYIS_FEATURES",
            *self._extra.keys(),
        }
        for k in list(os.environ):
            if k.startswith("AGYIS_FEATURE_"):
                keys.add(k)
        for k in keys:
            self._saved[k] = os.environ.get(k)
            os.environ.pop(k, None)
        os.environ["AGYIS_CONFIG_DIR"] = str(self._config_dir)
        for k, v in self._extra.items():
            os.environ[k] = v
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for k, orig in self._saved.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig


class TestFeatureFlagsRegistryAndChannels(unittest.TestCase):
    """Verify seeded registry invariants and channel resolution precedence."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_dir = self.root / "global_cfg"
        self.ws_dir = self.root / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        (self.ws_dir / ".agyis").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_seeded_registry_exact_five_tracks_and_defaults(self) -> None:
        expected = {
            "watchtower_v2": ("rc", "#132", False, True, True),
            "opencode_audit_v2_ingestor": ("rc", "#133", False, True, True),
            "interactive_cockpit_mcp": ("rc", "#132", False, True, True),
            "swarm_task_graphs": ("experimental", "#91", False, False, False),
            "cron_policy_automation": ("experimental", "#134", False, False, False),
        }
        self.assertEqual(set(FEATURE_REGISTRY.keys()), set(expected.keys()))
        for name, (stage, issue, d_ga, d_rc, d_dev) in expected.items():
            spec = get_feature_spec(name)
            self.assertIn(spec.stage, VALID_STAGES)
            self.assertEqual(spec.stage, stage)
            self.assertEqual(spec.owner_issue, issue)
            self.assertTrue(spec.description)
            self.assertIs(spec.default_for_channel("stable"), d_ga)
            self.assertIs(spec.default_for_channel("rc"), d_rc)
            self.assertIs(spec.default_for_channel("dev"), d_dev)
            with self.assertRaises(ValueError):
                spec.default_for_channel("nightly")

        with self.assertRaises(KeyError):
            get_feature_spec("does_not_exist")

        spec = get_feature_spec("watchtower_v2")
        with self.assertRaises(FrozenInstanceError):
            spec.stage = "ga"  # type: ignore[misc]

    def test_channel_resolution_precedence_and_validation(self) -> None:
        self.assertEqual(VALID_CHANNELS, ("stable", "rc", "dev"))
        # Explicit channel overrides AGYIS_RELEASE_CHANNEL and installed_version
        self.assertEqual(
            resolve_feature_channel(
                channel="stable",
                installed_version="2.0.0-rc1",
                env={"AGYIS_RELEASE_CHANNEL": "dev"},
            ),
            "stable",
        )
        # channel="auto" falls through to AGYIS_RELEASE_CHANNEL
        self.assertEqual(
            resolve_feature_channel(
                channel="auto",
                installed_version="2.0.0",
                env={"AGYIS_RELEASE_CHANNEL": "rc"},
            ),
            "rc",
        )
        # AGYIS_RELEASE_CHANNEL="auto" or empty falls through to installed_version
        self.assertEqual(
            resolve_feature_channel(installed_version="2.0.0", env={"AGYIS_RELEASE_CHANNEL": ""}),
            "stable",
        )
        self.assertEqual(
            resolve_feature_channel(installed_version="2.0.0-rc2", env={"AGYIS_RELEASE_CHANNEL": "auto"}),
            "rc",
        )
        self.assertEqual(
            resolve_feature_channel(installed_version="2.1.0-dev.3", env={}),
            "dev",
        )
        # Invalid explicit or env channels fail closed with ValueError
        with self.assertRaises(ValueError):
            resolve_feature_channel(channel="nightly", env={})
        with self.assertRaises(ValueError):
            resolve_feature_channel(channel="", env={})
        with self.assertRaises(ValueError):
            resolve_feature_channel(channel=None, env={"AGYIS_RELEASE_CHANNEL": "canary"})


class TestFeatureFlagsPrecedenceAndPersistence(unittest.TestCase):
    """Verify full 5-tier precedence, single-scope atomic writes, and doctor auditing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_dir = self.root / "global_cfg"
        self.ws_dir = self.root / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        (self.ws_dir / ".agyis").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_five_tier_precedence_and_token_syntaxes(self) -> None:
        with _IsolatedFeatureEnv(self.cfg_dir):
            # Tier 5: Channel defaults (stable vs rc vs dev)
            res_stable = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable")
            self.assertFalse(res_stable["enabled"])
            self.assertEqual(res_stable["source"], "default:stable")
            self.assertFalse(res_stable["default"])

            res_rc = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="rc")
            self.assertTrue(res_rc["enabled"])
            self.assertEqual(res_rc["source"], "default:rc")
            self.assertTrue(res_rc["default"])

            res_exp_dev = evaluate_feature_flag("swarm_task_graphs", workspace_root=self.ws_dir, channel="dev")
            self.assertFalse(res_exp_dev["enabled"])
            self.assertEqual(res_exp_dev["source"], "default:dev")

            # Tier 4: Global config beats channel default
            set_feature_flag("watchtower_v2", True, scope="global")
            res_global = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable")
            self.assertTrue(res_global["enabled"])
            self.assertEqual(res_global["source"], "global")

            # Tier 3: Workspace config beats global config
            set_feature_flag("watchtower_v2", False, scope="workspace", workspace_root=self.ws_dir)
            res_ws = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable")
            self.assertFalse(res_ws["enabled"])
            self.assertEqual(res_ws["source"], "workspace")

            # Tier 2: AGYIS_FEATURES list beats workspace config (all token forms)
            env_list = {
                "AGYIS_FEATURES": (
                    "watchtower_v2, +swarm_task_graphs, -opencode_audit_v2_ingestor, "
                    "!interactive_cockpit_mcp, cron_policy_automation=true"
                )
            }
            res_list = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable", env=env_list)
            self.assertTrue(res_list["enabled"])
            self.assertEqual(res_list["source"], "env:AGYIS_FEATURES")
            self.assertTrue(is_feature_enabled("swarm_task_graphs", workspace_root=self.ws_dir, channel="stable", env=env_list))
            self.assertFalse(is_feature_enabled("opencode_audit_v2_ingestor", workspace_root=self.ws_dir, channel="rc", env=env_list))
            self.assertFalse(is_feature_enabled("interactive_cockpit_mcp", workspace_root=self.ws_dir, channel="rc", env=env_list))
            self.assertTrue(is_feature_enabled("cron_policy_automation", workspace_root=self.ws_dir, channel="stable", env=env_list))

            # Explicit =0 / =false / =1 forms, duplicate last-write-wins, and unknown flag tokens in AGYIS_FEATURES
            env_eq = {
                "AGYIS_FEATURES": (
                    "watchtower_v2=0, swarm_task_graphs=1, cron_policy_automation=false, "
                    "-opencode_audit_v2_ingestor, +opencode_audit_v2_ingestor, unknown_env_flag"
                )
            }
            self.assertFalse(is_feature_enabled("watchtower_v2", workspace_root=self.ws_dir, channel="rc", env=env_eq))
            self.assertTrue(is_feature_enabled("swarm_task_graphs", workspace_root=self.ws_dir, channel="stable", env=env_eq))
            self.assertFalse(is_feature_enabled("cron_policy_automation", workspace_root=self.ws_dir, channel="stable", env=env_eq))
            self.assertTrue(is_feature_enabled("opencode_audit_v2_ingestor", workspace_root=self.ws_dir, channel="stable", env=env_eq))

            # Malformed AGYIS_FEATURES tokens (empty keys & mixed prefix + '=') fail closed
            for bad_list in ("=1", "=bad", "+", "-", "!", "+watchtower_v2=0", "-watchtower_v2=1", "!watchtower_v2=1"):
                with self.subTest(bad_list=bad_list), self.assertRaises(ValueError):
                    evaluate_feature_flag(
                        "watchtower_v2",
                        workspace_root=self.ws_dir,
                        channel="stable",
                        env={"AGYIS_FEATURES": bad_list},
                    )

            # Blank string workspace_root="" is treated consistently as None
            blank_res = evaluate_feature_flag("watchtower_v2", workspace_root="", channel="rc", env={})
            self.assertTrue(blank_res["enabled"])
            self.assertEqual(blank_res["channel"], "rc")

            # Tier 1: AGYIS_FEATURE_<UPPER_NAME> beats AGYIS_FEATURES
            for truthy in ("1", "true", "YES", "on"):
                env_one = {"AGYIS_FEATURES": "-watchtower_v2", "AGYIS_FEATURE_WATCHTOWER_V2": truthy}
                res_one = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable", env=env_one)
                self.assertTrue(res_one["enabled"])
                self.assertEqual(res_one["source"], "env:AGYIS_FEATURE_WATCHTOWER_V2")

            for falsy in ("0", "false", "NO", "off"):
                env_zero = {"AGYIS_FEATURES": "+watchtower_v2", "AGYIS_FEATURE_WATCHTOWER_V2": falsy}
                res_zero = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="rc", env=env_zero)
                self.assertFalse(res_zero["enabled"])
                self.assertEqual(res_zero["source"], "env:AGYIS_FEATURE_WATCHTOWER_V2")

            # Invalid boolean env tokens fail closed
            with self.assertRaises(ValueError):
                evaluate_feature_flag(
                    "watchtower_v2",
                    workspace_root=self.ws_dir,
                    channel="stable",
                    env={"AGYIS_FEATURE_WATCHTOWER_V2": "maybe"},
                )
            with self.assertRaises(ValueError):
                evaluate_feature_flag(
                    "watchtower_v2",
                    workspace_root=self.ws_dir,
                    channel="stable",
                    env={"AGYIS_FEATURES": "watchtower_v2=sometimes"},
                )

            # list_feature_flags returns all 5 in registry order
            listed = list_feature_flags(workspace_root=self.ws_dir, channel="rc")
            self.assertEqual([item["name"] for item in listed], list(FEATURE_REGISTRY.keys()))

    def test_single_scope_persistence_preserves_unrelated_keys_with_zero_cross_scope_leakage(self) -> None:
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        global_cfg = self.cfg_dir / "config.json"
        ws_cfg = self.ws_dir / ".agyis" / "config.json"

        global_orig = {
            "endpoint": "https://telemetry.example.test",
            "denylist": ["/tmp/secret"],
            "mode": "opt-in",
        }
        ws_orig = {
            "stack": "python",
            "role": "backend",
            "rea": False,
        }
        global_cfg.write_text(json.dumps(global_orig, indent=2), encoding="utf-8")
        ws_cfg.write_text(json.dumps(ws_orig, indent=2), encoding="utf-8")

        with _IsolatedFeatureEnv(self.cfg_dir):
            # Mutate workspace scope ONLY
            written_ws = set_feature_flag("watchtower_v2", True, scope="workspace", workspace_root=self.ws_dir)
            self.assertEqual(written_ws, ws_cfg.resolve())

            ws_after = json.loads(ws_cfg.read_text(encoding="utf-8"))
            self.assertEqual(ws_after["stack"], "python")
            self.assertEqual(ws_after["role"], "backend")
            self.assertIs(ws_after["rea"], False)
            self.assertEqual(ws_after["features"], {"watchtower_v2": True})
            # Zero leakage of global keys into workspace config!
            self.assertNotIn("endpoint", ws_after)
            self.assertNotIn("denylist", ws_after)
            self.assertNotIn("mode", ws_after)
            # Global config untouched
            self.assertEqual(json.loads(global_cfg.read_text(encoding="utf-8")), global_orig)

            # Mutate global scope ONLY
            written_gl = set_feature_flag("swarm_task_graphs", True, scope="global")
            self.assertEqual(written_gl, global_cfg.resolve())
            gl_after = json.loads(global_cfg.read_text(encoding="utf-8"))
            self.assertEqual(gl_after["endpoint"], "https://telemetry.example.test")
            self.assertEqual(gl_after["denylist"], ["/tmp/secret"])
            self.assertEqual(gl_after["mode"], "opt-in")
            self.assertEqual(gl_after["features"], {"swarm_task_graphs": True})
            # Zero leakage of workspace keys into global config!
            self.assertNotIn("stack", gl_after)
            self.assertNotIn("role", gl_after)
            self.assertNotIn("rea", gl_after)

            # Reset removes flag and cleans up empty "features" key while preserving unrelated keys
            set_feature_flag("watchtower_v2", None, scope="workspace", workspace_root=self.ws_dir)
            ws_reset = json.loads(ws_cfg.read_text(encoding="utf-8"))
            self.assertNotIn("features", ws_reset)
            self.assertEqual(ws_reset, ws_orig)

            # Reset when multiple flags exist keeps remaining flags
            set_feature_flag("cron_policy_automation", False, scope="global")
            set_feature_flag("swarm_task_graphs", None, scope="global")
            gl_partial = json.loads(global_cfg.read_text(encoding="utf-8"))
            self.assertEqual(gl_partial["features"], {"cron_policy_automation": False})

    def test_fail_closed_validation_on_bad_flag_scope_workspace_and_malformed_json(self) -> None:
        with _IsolatedFeatureEnv(self.cfg_dir):
            with self.assertRaises(KeyError):
                set_feature_flag("not_a_flag", True, scope="global")
            with self.assertRaises(ValueError):
                set_feature_flag("watchtower_v2", "true", scope="global")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                set_feature_flag("watchtower_v2", True, scope="invalid_scope")
            with self.assertRaises(ValueError):
                set_feature_flag(
                    "watchtower_v2",
                    True,
                    scope="workspace",
                    workspace_root=self.root / "nonexistent_dir_xyz",
                )
            # Regular file as workspace_root must fail closed
            reg_file = self.root / "not_a_dir.txt"
            reg_file.write_text("hello", encoding="utf-8")
            with self.assertRaises(ValueError):
                set_feature_flag("watchtower_v2", True, scope="workspace", workspace_root=reg_file)

            # Blank string workspace_root="" falls back to auto-discovery and fails closed outside any repo
            orig_cwd = os.getcwd()
            try:
                os.chdir(self.root)
                with self.assertRaises(ValueError):
                    set_feature_flag("watchtower_v2", True, scope="workspace", workspace_root="")
            finally:
                os.chdir(orig_cwd)

            # Malformed JSON fails closed on both evaluate and set
            ws_cfg = self.ws_dir / ".agyis" / "config.json"
            ws_cfg.write_text("{broken json", encoding="utf-8")
            with self.assertRaises(ValueError):
                evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable")
            with self.assertRaises(ValueError):
                set_feature_flag("watchtower_v2", True, scope="workspace", workspace_root=self.ws_dir)

            # Non-object JSON root fails closed
            ws_cfg.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable")

            # Non-object "features" section fails closed on set_feature_flag
            ws_cfg.write_text(json.dumps({"features": ["watchtower_v2"]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                set_feature_flag("watchtower_v2", True, scope="workspace", workspace_root=self.ws_dir)

            # Strict bool: non-bool in config['features'][name] warns and fails closed (not coerced to True)
            ws_cfg.write_text(json.dumps({"features": {"watchtower_v2": "false", "interactive_cockpit_mcp": "true", "opencode_audit_v2_ingestor": 1}}), encoding="utf-8")
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                res = evaluate_feature_flag("watchtower_v2", workspace_root=self.ws_dir, channel="stable")
                res_str_true = evaluate_feature_flag("interactive_cockpit_mcp", workspace_root=self.ws_dir, channel="stable")
                res_int_one = evaluate_feature_flag("opencode_audit_v2_ingestor", workspace_root=self.ws_dir, channel="stable")
            self.assertFalse(res["enabled"])
            self.assertEqual(res["source"], "default:stable")
            self.assertFalse(res_str_true["enabled"])
            self.assertEqual(res_str_true["source"], "default:stable")
            self.assertFalse(res_int_one["enabled"])
            self.assertEqual(res_int_one["source"], "default:stable")
            stderr_out = err_buf.getvalue()
            self.assertIn("watchtower_v2", stderr_out)
            self.assertIn("interactive_cockpit_mcp", stderr_out)
            self.assertIn("opencode_audit_v2_ingestor", stderr_out)

    def test_audit_feature_flags_ok_vs_warnings(self) -> None:
        ws_cfg = self.ws_dir / ".agyis" / "config.json"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        gl_cfg = self.cfg_dir / "config.json"

        with _IsolatedFeatureEnv(self.cfg_dir):
            # Unrelated keys in global & workspace must yield OK
            gl_cfg.write_text(
                json.dumps({"endpoint": "http://localhost:8000", "denylist": [], "mode": "opt-in"}),
                encoding="utf-8",
            )
            ws_cfg.write_text(
                json.dumps({"rea": False, "stack": "python", "role": "cli"}),
                encoding="utf-8",
            )
            ok_rep = audit_feature_flags(workspace_root=self.ws_dir, channel="stable")
            self.assertEqual(ok_rep["status"], "OK")
            self.assertEqual(ok_rep["channel"], "stable")
            self.assertEqual(ok_rep["enabled_count"], 0)
            self.assertEqual(ok_rep["total_flags"], 5)
            self.assertEqual(ok_rep["unknown_flags"], [])
            self.assertEqual(ok_rep["invalid_values"], [])
            self.assertIsNone(ok_rep["remediation"])

            # Unknown flag key + non-bool value trigger WARNING
            ws_cfg.write_text(
                json.dumps(
                    {
                        "rea": False,
                        "features": {
                            "watchtower_v2": "yes",
                            "bogus_flag": True,
                        },
                    }
                ),
                encoding="utf-8",
            )
            warn_rep = audit_feature_flags(workspace_root=self.ws_dir, channel="rc")
            self.assertEqual(warn_rep["status"], "WARNING")
            self.assertEqual(warn_rep["channel"], "rc")
            self.assertEqual(warn_rep["enabled_count"], 3)
            self.assertEqual(len(warn_rep["unknown_flags"]), 1)
            self.assertEqual(warn_rep["unknown_flags"][0]["flag"], "bogus_flag")
            self.assertEqual(warn_rep["unknown_flags"][0]["scope"], "workspace")
            self.assertEqual(len(warn_rep["invalid_values"]), 1)
            self.assertEqual(warn_rep["invalid_values"][0]["flag"], "watchtower_v2")
            self.assertIsNotNone(warn_rep["remediation"])

            # Non-dict 'features' and malformed JSON produce WARNING without crashing
            ws_cfg.write_text(json.dumps({"features": ["bad"]}), encoding="utf-8")
            bad_feat = audit_feature_flags(workspace_root=self.ws_dir, channel="stable")
            self.assertEqual(bad_feat["status"], "WARNING")
            self.assertEqual(len(bad_feat["invalid_values"]), 1)

            ws_cfg.write_text("{bad json", encoding="utf-8")
            bad_json = audit_feature_flags(workspace_root=self.ws_dir, channel="stable")
            self.assertEqual(bad_json["status"], "WARNING")
            self.assertEqual(len(bad_json["invalid_values"]), 1)

            # Non-bool int (1 and 0) in config['features'] must be flagged as invalid_values
            ws_cfg.write_text(
                json.dumps({"features": {"watchtower_v2": 1, "swarm_task_graphs": 0}}),
                encoding="utf-8",
            )
            int_rep = audit_feature_flags(workspace_root=self.ws_dir, channel="stable")
            self.assertEqual(int_rep["status"], "WARNING")
            self.assertEqual({iv["flag"] for iv in int_rep["invalid_values"]}, {"watchtower_v2", "swarm_task_graphs"})

            # Malformed AGYIS_FEATURES tokens trigger audit_feature_flags WARNING
            ws_cfg.write_text(json.dumps({"rea": False}), encoding="utf-8")
            for bad_list in ("=1", "=bad", "+", "-", "!", "+watchtower_v2=0", "-watchtower_v2=1", "!watchtower_v2=1"):
                with self.subTest(audit_bad_list=bad_list):
                    mal_env = audit_feature_flags(
                        workspace_root=self.ws_dir,
                        channel="stable",
                        env={"AGYIS_FEATURES": bad_list},
                    )
                    self.assertEqual(mal_env["status"], "WARNING")
                    self.assertEqual(len(mal_env["invalid_values"]), 1)

            # Invalid env channel or AGYIS_FEATURES / AGYIS_FEATURE_* produces WARNING safely
            bad_env = audit_feature_flags(
                workspace_root=self.ws_dir,
                env={
                    "AGYIS_RELEASE_CHANNEL": "invalid_chan",
                    "AGYIS_FEATURES": "watchtower_v2=badbool",
                    "AGYIS_FEATURE_SWARM_TASK_GRAPHS": "nope",
                },
            )
            self.assertEqual(bad_env["status"], "WARNING")
            self.assertGreaterEqual(len(bad_env["invalid_values"]), 3)


if __name__ == "__main__":
    unittest.main()
