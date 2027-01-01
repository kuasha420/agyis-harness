# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Regent feature flag, policy schema, and declarative probes (ADR-037)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from harness.policy import (
    AgyisPolicy,
    PolicyValidationError,
    load_policy,
    render_default_policy_toml,
)
from harness.policy.models import (
    VALID_REGENT_AUTONOMY_MODES,
    RegentJsonMetricProbe,
    RegentPolicy,
    RegentProbesPolicy,
    RegentProcessWatchProbe,
)
from harness.regent.custom_probes import MAX_JSON_METRIC_BYTES, evaluate_custom_probes
from harness.runtime.feature_flags import (
    evaluate_feature_flag,
    get_feature_spec,
)


class TestRegentFeatureFlagAndPolicy(unittest.TestCase):
    """Covers regent_governor flag defaults and [regent] / [regent.probes] policy parsing."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg_dir = self.root / "global_cfg"
        self.cfg_dir.mkdir(parents=True)
        self.ws = self.root / "workspace"
        (self.ws / ".agyis").mkdir(parents=True)
        self._env = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.cfg_dir),
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_POLICY_PATH": "",
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _write_toml(self, rel_path: str, content: str) -> Path:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_feature_flag_registration_and_channel_defaults(self) -> None:
        spec = get_feature_spec("regent_governor")
        self.assertEqual(spec.stage, "dev")
        self.assertEqual(spec.owner_issue, "ADR-037")
        self.assertFalse(spec.default_ga)
        self.assertFalse(spec.default_rc)
        self.assertTrue(spec.default_dev)

        self.assertFalse(evaluate_feature_flag("regent_governor", workspace_root=self.ws, channel="stable", env={})["enabled"])
        self.assertFalse(evaluate_feature_flag("regent_governor", workspace_root=self.ws, channel="rc", env={})["enabled"])
        self.assertTrue(evaluate_feature_flag("regent_governor", workspace_root=self.ws, channel="dev", env={})["enabled"])
        self.assertTrue(
            evaluate_feature_flag(
                "regent_governor",
                workspace_root=self.ws,
                channel="stable",
                env={"AGYIS_FEATURE_REGENT_GOVERNOR": "1"},
            )["enabled"]
        )

    def test_regent_policy_defaults_and_round_trip(self) -> None:
        self.assertEqual(VALID_REGENT_AUTONOMY_MODES, frozenset({"advisory", "armed", "disarmed"}))
        pol = load_policy(workspace_root=self.ws)
        self.assertEqual(pol.regent, RegentPolicy())
        self.assertEqual(pol.regent.default_autonomy, "advisory")
        self.assertEqual(pol.regent.min_interval_seconds, 180)
        self.assertEqual(pol.regent.max_interval_seconds, 600)
        self.assertEqual(pol.regent.probes, RegentProbesPolicy())

        with self.assertRaises(FrozenInstanceError):
            pol.regent.default_autonomy = "armed"  # type: ignore[misc]

        rendered = render_default_policy_toml()
        parsed = tomllib.loads(rendered)
        self.assertIn("regent", parsed)
        self.assertIn("probes", parsed["regent"])
        rt_path = self._write_toml("rt.toml", rendered)
        self.assertEqual(load_policy(policy_path=rt_path), AgyisPolicy())

    def test_regent_nested_probes_parsing_and_to_dict(self) -> None:
        path = self._write_toml(
            "custom_regent.toml",
            """
            schema_version = 2

            [regent]
            enabled = true
            default_autonomy = "armed"
            min_interval_seconds = 60
            max_interval_seconds = 300
            worker_amber_pct = 60.0
            worker_red_pct = 80.0

            [regent.probes]
            mount_paths = ["/"]
            check_netns = true
            allow_custom_command = false

            [[regent.probes.json_metrics]]
            name = "gpu_mem"
            path = "metrics/gpu.json"
            key_path = "devices.0.used_mb"
            cap = 16000.0
            warn_pct = 75.0

            [[regent.probes.process_watchlist]]
            name = "train_worker"
            pattern = "python.*train"
            max_instances = 2
            require_children = true
            protect_pids = [101, 202]
            """,
        )
        pol = load_policy(policy_path=path)
        self.assertEqual(pol.regent.default_autonomy, "armed")
        self.assertEqual(pol.regent.probes.mount_paths, ("/",))
        self.assertTrue(pol.regent.probes.check_netns)
        self.assertEqual(len(pol.regent.probes.json_metrics), 1)
        m = pol.regent.probes.json_metrics[0]
        self.assertEqual(m.name, "gpu_mem")
        self.assertEqual(m.cap, 16000.0)
        with self.assertRaises(FrozenInstanceError):
            m.cap = 1.0  # type: ignore[misc]
        self.assertEqual(len(pol.regent.probes.process_watchlist), 1)
        pw = pol.regent.probes.process_watchlist[0]
        self.assertEqual(pw.protect_pids, (101, 202))
        self.assertTrue(pw.require_children)

        as_dict = pol.to_dict()
        self.assertIsInstance(as_dict["regent"]["probes"]["mount_paths"], list)
        self.assertIsInstance(as_dict["regent"]["probes"]["json_metrics"], list)
        self.assertIsInstance(as_dict["regent"]["probes"]["process_watchlist"], list)
        self.assertIsInstance(as_dict["regent"]["probes"]["process_watchlist"][0]["protect_pids"], list)

    def test_regent_validation_rejects_invalid_values(self) -> None:
        cases = [
            ("bad_autonomy", '[regent]\ndefault_autonomy = "yolo"\n'),
            ("min_iv_too_low", "[regent]\nmin_interval_seconds = 10\n"),
            ("iv_inverted", "[regent]\nmin_interval_seconds = 500\nmax_interval_seconds = 200\n"),
            ("amber_ge_red", "[regent]\nworker_amber_pct = 85.0\nworker_red_pct = 85.0\n"),
            ("bad_regex", '[regent.probes]\n[[regent.probes.process_watchlist]]\nname = "bad"\npattern = "[unclosed"\n'),
            ("neg_cap", '[regent.probes]\n[[regent.probes.json_metrics]]\nname = "m"\npath = "a.json"\nkey_path = "x"\ncap = -1.0\n'),
            ("warn_pct_gt_100", '[regent.probes]\n[[regent.probes.json_metrics]]\nname = "m"\npath = "a.json"\nkey_path = "x"\nwarn_pct = 101.0\n'),
            ("bad_protect_pid", '[regent.probes]\n[[regent.probes.process_watchlist]]\nname = "w"\npattern = "foo"\nprotect_pids = [0]\n'),
            ("unknown_probe_key", "[regent.probes]\nbogus = true\n"),
            ("unknown_regent_key", "[regent]\nbogus = 1\n"),
        ]
        for label, content in cases:
            with self.subTest(case=label):
                p = self._write_toml(f"bad_{label}.toml", content)
                with self.assertRaises(PolicyValidationError):
                    load_policy(policy_path=p)


class TestRegentCustomProbes(unittest.TestCase):
    """Covers declarative json_metrics confinement, mount_paths, process_watchlist, and netns."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True)
        self.outside = self.root / "secret.json"
        self.outside.write_text(json.dumps({"v": 99}), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_json_metrics_traversal_confinement_and_size_limit(self) -> None:
        metric_file = self.ws / "metrics.json"
        metric_file.write_text(json.dumps({"pool": [{"used": 85}]}), encoding="utf-8")

        big_file = self.ws / "big.json"
        big_file.write_text("x" * (MAX_JSON_METRIC_BYTES + 1), encoding="utf-8")

        link_path = self.ws / "escape.json"
        link_path.symlink_to(self.outside)

        policy = RegentProbesPolicy(
            json_metrics=(
                RegentJsonMetricProbe(name="pool_used", path="metrics.json", key_path="pool.0.used", cap=100.0, warn_pct=80.0),
                RegentJsonMetricProbe(name="escape_rel", path="../secret.json", key_path="v", cap=100.0),
                RegentJsonMetricProbe(name="escape_sym", path="escape.json", key_path="v", cap=100.0),
                RegentJsonMetricProbe(name="oversize", path="big.json", key_path="v", cap=100.0),
                RegentJsonMetricProbe(name="missing", path="nope.json", key_path="v", cap=100.0),
            )
        )
        res = evaluate_custom_probes(policy, workspace_root=self.ws)
        self.assertTrue(res["has_warnings"])
        by_name = {item["name"]: item for item in res["json_metrics"]}

        self.assertEqual(by_name["pool_used"]["status"], "warn")
        self.assertAlmostEqual(by_name["pool_used"]["value"], 85.0)
        self.assertAlmostEqual(by_name["pool_used"]["pct"], 85.0)
        self.assertTrue(by_name["pool_used"]["warn"])

        self.assertEqual(by_name["escape_rel"]["error"], "path_outside_workspace")
        self.assertEqual(by_name["escape_sym"]["error"], "path_outside_workspace")
        self.assertEqual(by_name["oversize"]["error"], "file_too_large")
        self.assertEqual(by_name["missing"]["status"], "missing")

    def test_process_watchlist_orphans_protection_and_mount_and_netns(self) -> None:
        proc_rows = [
            {"pid": 100, "ppid": 1, "pcpu": 2.0, "etime": "10:00", "args": "python3 train.py --rank 0"},
            {"pid": 101, "ppid": 100, "pcpu": 95.0, "etime": "09:59", "args": "worker_child"},
            {"pid": 200, "ppid": 1, "pcpu": 0.1, "etime": "25:00", "args": "python3 train.py --rank 1"},
        ]
        policy = RegentProbesPolicy(
            mount_paths=(str(self.ws), str(self.root / "nonexistent_mount")),
            check_netns=True,
            process_watchlist=(
                RegentProcessWatchProbe(
                    name="trainers",
                    pattern=r"train\.py",
                    max_instances=1,
                    require_children=True,
                    protect_pids=(100,),
                ),
            ),
        )
        res = evaluate_custom_probes(
            policy,
            workspace_root=self.ws,
            proc_rows=proc_rows,
            netns_runner=lambda: ["ns-alpha", "ns-beta"],
        )
        self.assertTrue(res["has_warnings"])

        mounts = {m["path"]: m for m in res["mount_paths"]}
        self.assertEqual(mounts[str(self.ws)]["status"], "ok")
        self.assertEqual(mounts[str(self.root / "nonexistent_mount")]["status"], "missing")

        pw = res["process_watchlist"][0]
        self.assertTrue(pw["over_limit"])
        self.assertEqual(pw["matched_pids"], [100, 200])
        self.assertEqual(pw["protected_pids"], [100])
        self.assertEqual(pw["orphan_pids"], [200])
        self.assertTrue(pw["alert"])

        self.assertEqual(res["netns"]["status"], "ok")
        self.assertEqual(res["netns"]["namespaces"], ["ns-alpha", "ns-beta"])


if __name__ == "__main__":
    unittest.main()
