# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness.policy (.agyis/policy.toml)."""

from __future__ import annotations

from contextlib import redirect_stderr
from dataclasses import FrozenInstanceError
import io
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
    load_policy_safe,
    render_default_policy_toml,
)

import pytest

pytestmark = pytest.mark.unit


class TestPolicyToml(unittest.TestCase):
    """Tests for declarative TOML policy loading, merging, and validation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "global_config"
        self.state_dir.mkdir(parents=True)
        self.workspace = self.root / "workspace"
        (self.workspace / ".agyis").mkdir(parents=True)
        self._env_patch = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_CONFIG_DIR": str(self.state_dir),
                "AGYIS_POLICY_PATH": "",
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def _write_toml(self, path: Path, content: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_defaults_and_immutability(self) -> None:
        policy = load_policy(workspace_root=self.workspace)
        self.assertEqual(policy, AgyisPolicy())
        self.assertTrue(policy.mcp_pruner.enabled)
        self.assertEqual(policy.mcp_pruner.profile, "lossless")
        self.assertTrue(policy.mcp_pruner.spill_recovery)
        self.assertEqual(policy.mcp_pruner.max_inline_refs, 50)
        self.assertTrue(policy.re.auto_approve_readonly)
        self.assertEqual(policy.re.hydrate_top_n, 30)
        self.assertTrue(policy.post_invocation.enabled)
        self.assertEqual(policy.post_invocation.max_force_continue_per_turn, 2)
        self.assertFalse(policy.local_llm.enabled)
        self.assertEqual(policy.local_llm.model, "gemma4:26b")
        self.assertEqual(policy.local_llm.gemini_api_model, "gemma-4-26b-a4b-it")

        serialized = policy.to_dict()
        self.assertEqual(serialized["schema_version"], 3)
        self.assertEqual(serialized["mcp_pruner"]["allow_servers"], [])

        with self.assertRaises(FrozenInstanceError):
            policy.schema_version = 4  # type: ignore[misc]

    def test_render_default_policy_toml_round_trip(self) -> None:
        rendered = render_default_policy_toml()
        parsed = tomllib.loads(rendered)
        self.assertEqual(parsed["schema_version"], 3)
        self.assertEqual(parsed["mcp_pruner"]["profile"], "lossless")
        self.assertTrue(parsed["post_invocation"]["enabled"])
        self.assertTrue(parsed["read_compactor"]["enabled"])
        self.assertTrue(parsed["edit_guard"]["enabled"])
        self.assertEqual(parsed["fleet"]["default_dispatch_mode"], "auto")
        self.assertTrue(parsed["cloud"]["hard_block_dirtyroom"])
        self.assertFalse(parsed["local_llm"]["enabled"])

        path = self._write_toml(self.root / "roundtrip.toml", rendered)
        loaded = load_policy(policy_path=path)
        self.assertEqual(loaded, AgyisPolicy())

    def test_global_workspace_env_and_explicit_deep_merge(self) -> None:
        self._write_toml(
            self.state_dir / "policy.toml",
            """
            [mcp_pruner]
            profile = "compact"
            allow_servers = ["srv-a"]

            [re]
            large_binary_mb = 25
            default_scan_limit = 80
            """,
        )
        self._write_toml(
            self.workspace / ".agyis" / "policy.toml",
            """
            [mcp_pruner]
            deny_tools = ["dangerous_tool"]

            [re]
            default_scan_limit = 120
            """,
        )

        merged = load_policy(workspace_root=self.workspace)
        self.assertEqual(merged.mcp_pruner.profile, "compact")
        self.assertEqual(merged.mcp_pruner.allow_servers, ("srv-a",))
        self.assertEqual(merged.mcp_pruner.deny_tools, ("dangerous_tool",))
        self.assertEqual(merged.re.large_binary_mb, 25)
        self.assertEqual(merged.re.default_scan_limit, 120)
        self.assertEqual(merged.re.max_scan_limit, 500)

        env_file = self._write_toml(
            self.root / "env_override.toml",
            '[local_llm]\nenabled = true\nmodel = "custom:7b"\n',
        )
        explicit_file = self._write_toml(
            self.root / "explicit.toml",
            '[local_llm]\ntimeout_seconds = 12.5\n',
        )
        with patch.dict(os.environ, {"AGYIS_POLICY_PATH": str(env_file)}):
            via_env = load_policy(workspace_root=self.workspace)
            self.assertTrue(via_env.local_llm.enabled)
            self.assertEqual(via_env.local_llm.model, "custom:7b")
            self.assertEqual(via_env.local_llm.timeout_seconds, 30.0)

            via_explicit = load_policy(
                workspace_root=self.workspace, policy_path=explicit_file
            )
            self.assertTrue(via_explicit.local_llm.enabled)
            self.assertEqual(via_explicit.local_llm.model, "custom:7b")
            self.assertEqual(via_explicit.local_llm.timeout_seconds, 12.5)

    def test_strict_rejections(self) -> None:
        invalid_cases = [
            ("unknown_section", "[unknown_sec]\nfoo = 1\n"),
            ("unknown_key", "[re]\nno_such_key = 42\n"),
            ("non_table_section", "re = 123\n"),
            ("bad_schema_version_high", "schema_version = 4\n"),
            ("bad_schema_version_zero", "schema_version = 0\n"),
            ("bool_as_schema_version", "schema_version = true\n"),
            ("bool_as_int", "[re]\nlarge_binary_mb = true\n"),
            ("bool_as_float", "[local_llm]\ntimeout_seconds = false\n"),
            ("int_as_bool", "[mcp_pruner]\nenabled = 1\n"),
            ("str_list_bad_item", '[mcp_pruner]\nallow_servers = ["ok", 42]\n'),
            ("force_continue_too_high", "[post_invocation]\nmax_force_continue_per_turn = 3\n"),
            ("force_continue_negative", "[post_invocation]\nmax_force_continue_per_turn = -1\n"),
            ("ctx_pct_too_low", "[re]\nmaterialize_ctx_pct = 9\n"),
            ("ctx_pct_too_high", "[re]\nmaterialize_ctx_pct = 96\n"),
            ("invalid_profile", '[mcp_pruner]\nprofile = "aggressive"\n'),
            ("bad_base_url", '[local_llm]\nbase_url = "ftp://127.0.0.1:11434/v1"\n'),
            ("bad_temperature", "[local_llm]\ntemperature = 2.5\n"),
            ("bad_timeout", "[local_llm]\ntimeout_seconds = 0.5\n"),
            ("bad_toml_syntax", "[re\nlarge_binary_mb = 10\n"),
        ]
        for label, content in invalid_cases:
            with self.subTest(case=label):
                path = self._write_toml(self.root / f"{label}.toml", content)
                with self.assertRaises(PolicyValidationError):
                    load_policy(policy_path=path)

    def test_missing_explicit_and_env_paths_raise(self) -> None:
        missing = self.root / "does_not_exist.toml"
        with self.assertRaises(FileNotFoundError):
            load_policy(policy_path=missing)
        with patch.dict(os.environ, {"AGYIS_POLICY_PATH": str(missing)}):
            with self.assertRaises(FileNotFoundError):
                load_policy(workspace_root=self.workspace)

    def test_load_policy_safe_fail_open(self) -> None:
        self._write_toml(
            self.workspace / ".agyis" / "policy.toml",
            "[post_invocation]\nmax_force_continue_per_turn = 99\n",
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            policy = load_policy_safe(workspace_root=self.workspace)
        self.assertEqual(policy, AgyisPolicy())
        self.assertIn("[AGYIS POLICY] Warning:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
