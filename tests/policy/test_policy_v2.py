# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for .agyis/policy.toml schema_version = 2 and v1 compatibility."""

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
import warnings

from harness.policy import (
    POLICY_SCHEMA_VERSION,
    SUPPORTED_POLICY_SCHEMA_VERSIONS,
    VALID_FLEET_DISPATCH_MODES,
    VALID_VERIFICATION_PROFILES,
    AgyisPolicy,
    CloudPolicy,
    EditGuardPolicy,
    FleetPolicy,
    PolicyValidationError,
    ReadCompactorPolicy,
    VerificationPolicy,
    load_policy,
    load_policy_safe,
    render_default_policy_toml,
    resolve_effective_profile,
)

import pytest

pytestmark = pytest.mark.unit


class TestPolicySchemaV2(unittest.TestCase):
    """Covers v2 defaults, v1 backward compatibility, precedence merging, and strict validation."""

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

    def _write_toml(self, rel_path: str, content: str) -> Path:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_v2_defaults_and_frozen_models(self) -> None:
        """All v2/v3 sections expose locked defaults and remain deeply immutable."""
        self.assertEqual(POLICY_SCHEMA_VERSION, 3)
        self.assertEqual(SUPPORTED_POLICY_SCHEMA_VERSIONS, frozenset({1, 2, 3}))
        self.assertEqual(VALID_FLEET_DISPATCH_MODES, frozenset({"auto", "visible", "headless"}))
        self.assertEqual(VALID_VERIFICATION_PROFILES, frozenset({"external", "dev", "strict"}))

        policy = load_policy(workspace_root=self.workspace)
        self.assertEqual(policy.schema_version, 3)

        # [read_compactor]
        self.assertEqual(policy.read_compactor, ReadCompactorPolicy())
        self.assertTrue(policy.read_compactor.enabled)
        self.assertTrue(policy.read_compactor.dedup_enabled)
        self.assertAlmostEqual(policy.read_compactor.diff_stub_max_ratio, 0.40)
        self.assertEqual(policy.read_compactor.ast_fold_threshold_chars, 16384)
        self.assertEqual(policy.read_compactor.max_snapshot_files, 32)
        self.assertEqual(policy.read_compactor.max_snapshot_bytes, 2097152)

        # [edit_guard]
        self.assertEqual(policy.edit_guard, EditGuardPolicy())
        self.assertTrue(policy.edit_guard.enabled)
        self.assertTrue(policy.edit_guard.syntax_check_on_pass)
        self.assertTrue(policy.edit_guard.fuzzy_recovery_on_mismatch)

        # [subagents] (v1 preserved + v2 additions)
        self.assertEqual(policy.subagents.max_parallel_workers, 4)
        self.assertEqual(policy.subagents.stale_threshold_seconds, 300)
        self.assertEqual(policy.subagents.dead_threshold_seconds, 1800)
        self.assertTrue(policy.subagents.require_disjoint_ownership)
        self.assertTrue(policy.subagents.auto_route_models)
        self.assertEqual(policy.subagents.default_worker_model, "Gemini Helium (Medium)")
        self.assertEqual(policy.subagents.verifier_model, "Gemini Neon (High)")
        self.assertEqual(policy.subagents.coalesce_burst_seconds, 30)

        # [fleet]
        self.assertEqual(policy.fleet, FleetPolicy())
        self.assertEqual(policy.fleet.manifest_path, "~/.config/agyis/fleet.json")
        self.assertEqual(policy.fleet.default_dispatch_mode, "auto")
        self.assertAlmostEqual(policy.fleet.quota_soft_warn_pct, 20.0)
        self.assertAlmostEqual(policy.fleet.quota_hard_floor_pct, 5.0)
        self.assertEqual(policy.fleet.keepawake_default_minutes, 120)

        # [cloud]
        self.assertEqual(policy.cloud, CloudPolicy())
        self.assertTrue(policy.cloud.hard_block_dirtyroom)
        self.assertTrue(policy.cloud.bootstrap_agyis_cli)
        self.assertEqual(policy.cloud.programmatic_agent, "antigravity-preview-09-2026")
        self.assertEqual(policy.cloud.default_max_total_tokens, 150000)
        self.assertTrue(policy.cloud.require_local_gate2_merge)

        # [local_llm] preserved with enabled=False default
        self.assertFalse(policy.local_llm.enabled)
        self.assertEqual(policy.local_llm.model, "gemma4:26b")
        self.assertEqual(policy.local_llm.gemini_api_model, "gemma-4-26b-a4b-it")

        # [verification] (v3)
        self.assertEqual(policy.verification, VerificationPolicy())
        self.assertEqual(policy.verification.profile, "dev")
        self.assertEqual(
            policy.verification.mutation_risk_paths,
            ("auth", "crypto", "hooks", "state", "parsers", "release"),
        )
        self.assertEqual(policy.verification.mutation_enabled_profiles, ("strict",))
        self.assertTrue(policy.verification.require_node)

        with self.assertRaises(FrozenInstanceError):
            policy.fleet.default_dispatch_mode = "headless"  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            policy.verification.profile = "strict"  # type: ignore[misc]

    def test_v1_backward_compatibility(self) -> None:
        """Legacy v1 TOML files load cleanly with v2 sections populated from defaults."""
        v1_path = self._write_toml(
            "workspace/.agyis/policy.toml",
            """
            schema_version = 1

            [mcp_pruner]
            profile = "compact"
            max_inline_refs = 25

            [re]
            large_binary_mb = 20

            [post_invocation]
            max_force_continue_per_turn = 1

            [subagents]
            max_parallel_workers = 6
            default_worker_model = "Gemini Helium (High)"

            [local_llm]
            enabled = true
            timeout_seconds = 15.0
            """,
        )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            policy = load_policy(workspace_root=self.workspace)
        self.assertTrue(
            any(
                issubclass(w.category, DeprecationWarning)
                and "schema_version = 1 is deprecated" in str(w.message)
                for w in caught
            ),
            f"Expected DeprecationWarning for schema_version=1, got {[str(w.message) for w in caught]}",
        )
        self.assertEqual(policy.schema_version, 1)
        self.assertEqual(policy.mcp_pruner.profile, "compact")
        self.assertEqual(policy.mcp_pruner.max_inline_refs, 25)
        self.assertEqual(policy.re.large_binary_mb, 20)
        self.assertEqual(policy.post_invocation.max_force_continue_per_turn, 1)
        self.assertEqual(policy.subagents.max_parallel_workers, 6)
        self.assertEqual(policy.subagents.default_worker_model, "Gemini Helium (High)")
        self.assertTrue(policy.subagents.auto_route_models)
        self.assertEqual(policy.subagents.coalesce_burst_seconds, 30)
        self.assertTrue(policy.local_llm.enabled)
        self.assertEqual(policy.local_llm.timeout_seconds, 15.0)
        # All v2 sections receive locked defaults
        self.assertEqual(policy.read_compactor, ReadCompactorPolicy())
        self.assertEqual(policy.edit_guard, EditGuardPolicy())
        self.assertEqual(policy.fleet, FleetPolicy())
        self.assertEqual(policy.cloud, CloudPolicy())

        # Direct explicit load of the same v1_path also succeeds and deduplicates the warning per source
        with warnings.catch_warnings(record=True) as caught_direct:
            warnings.simplefilter("always", DeprecationWarning)
            direct = load_policy(policy_path=v1_path)
        self.assertEqual(direct, policy)
        self.assertEqual(
            [w for w in caught_direct if issubclass(w.category, DeprecationWarning)],
            [],
        )

    def test_v2_full_parsing_and_render_round_trip(self) -> None:
        """Full v2/v3 TOML overrides parse accurately and render_default_policy_toml round-trips."""
        rendered = render_default_policy_toml()
        parsed = tomllib.loads(rendered)
        self.assertEqual(parsed["schema_version"], 3)
        for sec in ("read_compactor", "edit_guard", "subagents", "fleet", "cloud", "local_llm", "verification"):
            self.assertIn(sec, parsed)
        rt_path = self._write_toml("rt.toml", rendered)
        self.assertEqual(load_policy(policy_path=rt_path), AgyisPolicy())

        custom_path = self._write_toml(
            "custom_v2.toml",
            """
            schema_version = 2

            [read_compactor]
            enabled = true
            dedup_enabled = false
            diff_stub_max_ratio = 0.75
            ast_fold_threshold_chars = 32768
            max_snapshot_files = 16
            max_snapshot_bytes = 131072

            [edit_guard]
            enabled = true
            syntax_check_on_pass = false
            fuzzy_recovery_on_mismatch = true

            [subagents]
            auto_route_models = false
            default_worker_model = "Gemini Helium (Low)"
            verifier_model = "Gemini Neon (XHigh)"
            coalesce_burst_seconds = 0

            [fleet]
            manifest_path = "/etc/agyis/fleet.json"
            default_dispatch_mode = "headless"
            quota_soft_warn_pct = 30.0
            quota_hard_floor_pct = 10.0
            keepawake_default_minutes = 60

            [cloud]
            hard_block_dirtyroom = false
            bootstrap_agyis_cli = true
            programmatic_agent = "antigravity-preview-10-2026"
            default_max_total_tokens = 250000
            require_local_gate2_merge = true

            [local_llm]
            enabled = false
            """,
        )
        loaded = load_policy(policy_path=custom_path)
        self.assertEqual(loaded.schema_version, 2)
        self.assertFalse(loaded.read_compactor.dedup_enabled)
        self.assertAlmostEqual(loaded.read_compactor.diff_stub_max_ratio, 0.75)
        self.assertEqual(loaded.read_compactor.ast_fold_threshold_chars, 32768)
        self.assertEqual(loaded.read_compactor.max_snapshot_files, 16)
        self.assertEqual(loaded.read_compactor.max_snapshot_bytes, 131072)
        self.assertFalse(loaded.edit_guard.syntax_check_on_pass)
        self.assertFalse(loaded.subagents.auto_route_models)
        self.assertEqual(loaded.subagents.coalesce_burst_seconds, 0)
        self.assertEqual(loaded.fleet.default_dispatch_mode, "headless")
        self.assertAlmostEqual(loaded.fleet.quota_soft_warn_pct, 30.0)
        self.assertAlmostEqual(loaded.fleet.quota_hard_floor_pct, 10.0)
        self.assertEqual(loaded.fleet.keepawake_default_minutes, 60)
        self.assertFalse(loaded.cloud.hard_block_dirtyroom)
        self.assertEqual(loaded.cloud.default_max_total_tokens, 250000)

    def test_v2_valid_boundary_values_accepted(self) -> None:
        """Exact inclusive bounds and all valid dispatch modes pass validation."""
        for mode in ("auto", "visible", "headless"):
            with self.subTest(mode=mode):
                path = self._write_toml(
                    f"mode_{mode}.toml",
                    f"""
                    schema_version = 2
                    [read_compactor]
                    diff_stub_max_ratio = 1.0
                    max_snapshot_files = 1
                    max_snapshot_bytes = 65536
                    [fleet]
                    default_dispatch_mode = "{mode}"
                    quota_hard_floor_pct = 0.0
                    quota_soft_warn_pct = 0.5
                    keepawake_default_minutes = 1
                    [cloud]
                    default_max_total_tokens = 1000
                    """,
                )
                pol = load_policy(policy_path=path)
                self.assertEqual(pol.fleet.default_dispatch_mode, mode)
                self.assertAlmostEqual(pol.read_compactor.diff_stub_max_ratio, 1.0)
                self.assertEqual(pol.read_compactor.max_snapshot_files, 1)
                self.assertEqual(pol.read_compactor.max_snapshot_bytes, 65536)
                self.assertEqual(pol.cloud.default_max_total_tokens, 1000)

    def test_v2_validation_bounds_and_enums_rejected(self) -> None:
        """Out-of-bounds numbers, invalid enums, NaN/Inf, and inverted quota floors raise PolicyValidationError."""
        invalid_cases = [
            ("schema_v0", "schema_version = 0\n"),
            ("schema_v4", "schema_version = 4\n"),
            ("schema_str", 'schema_version = "3"\n'),
            ("verification_bad_profile", '[verification]\nprofile = "turbo"\n'),
            ("verification_bad_mut_profile", '[verification]\nmutation_enabled_profiles = ["dev", "nope"]\n'),
            ("verification_bad_require_node", '[verification]\nrequire_node = "yes"\n'),
            ("diff_ratio_zero", "[read_compactor]\ndiff_stub_max_ratio = 0.0\n"),
            ("diff_ratio_neg", "[read_compactor]\ndiff_stub_max_ratio = -0.2\n"),
            ("diff_ratio_gt_one", "[read_compactor]\ndiff_stub_max_ratio = 1.01\n"),
            ("diff_ratio_nan", "[read_compactor]\ndiff_stub_max_ratio = nan\n"),
            ("diff_ratio_inf", "[read_compactor]\ndiff_stub_max_ratio = inf\n"),
            ("ast_fold_zero", "[read_compactor]\nast_fold_threshold_chars = 0\n"),
            ("snap_files_zero", "[read_compactor]\nmax_snapshot_files = 0\n"),
            ("snap_bytes_too_small", "[read_compactor]\nmax_snapshot_bytes = 65535\n"),
            ("edit_guard_bad_bool", "[edit_guard]\nsyntax_check_on_pass = 1\n"),
            ("subagents_bad_burst", "[subagents]\ncoalesce_burst_seconds = -1\n"),
            ("subagents_bad_route", '[subagents]\nauto_route_models = "yes"\n'),
            ("fleet_bad_mode", '[fleet]\ndefault_dispatch_mode = "ssh"\n'),
            ("fleet_empty_manifest", '[fleet]\nmanifest_path = "   "\n'),
            ("fleet_quota_equal", "[fleet]\nquota_soft_warn_pct = 15.0\nquota_hard_floor_pct = 15.0\n"),
            ("fleet_quota_inverted", "[fleet]\nquota_soft_warn_pct = 10.0\nquota_hard_floor_pct = 12.0\n"),
            ("fleet_hard_exceeds_default_soft", "[fleet]\nquota_hard_floor_pct = 20.0\n"),
            ("fleet_soft_below_default_hard", "[fleet]\nquota_soft_warn_pct = 5.0\n"),
            ("fleet_keepawake_zero", "[fleet]\nkeepawake_default_minutes = 0\n"),
            ("cloud_tokens_too_low", "[cloud]\ndefault_max_total_tokens = 999\n"),
            ("cloud_empty_agent", '[cloud]\nprogrammatic_agent = ""\n'),
            ("cloud_unknown_key", "[cloud]\nunknown_knob = true\n"),
        ]
        for label, content in invalid_cases:
            with self.subTest(case=label):
                path = self._write_toml(f"invalid_{label}.toml", content)
                with self.assertRaises(PolicyValidationError):
                    load_policy(policy_path=path)

    def test_load_policy_safe_fail_open_on_v2_error(self) -> None:
        """load_policy_safe falls back cleanly to v2 defaults on validation failure."""
        self._write_toml(
            "workspace/.agyis/policy.toml",
            "[fleet]\ndefault_dispatch_mode = 'invalid'\n",
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            pol = load_policy_safe(workspace_root=self.workspace)
        self.assertEqual(pol, AgyisPolicy())
        self.assertIn("[AGYIS POLICY] Warning:", stderr.getvalue())

    def test_v3_verification_round_trip_and_effective_profile(self) -> None:
        """v3 [verification] parses cleanly and resolve_effective_profile handles external/dev/strict."""
        # No .agyis/ directory -> automatically resolves to "external"
        external_dir = self.root / "external_oss_repo"
        external_dir.mkdir(parents=True)
        self.assertEqual(resolve_effective_profile(cwd=external_dir), "external")

        # Onboarded repo with .agyis/ and no policy.toml -> defaults to "dev"
        self.assertEqual(resolve_effective_profile(cwd=self.workspace), "dev")

        # Explicit schema v3 with strict profile + custom risk paths
        v3_path = self._write_toml(
            "workspace/.agyis/policy.toml",
            """
            schema_version = 3

            [verification]
            profile = "strict"
            mutation_risk_paths = ["auth", "billing", "hooks"]
            mutation_enabled_profiles = ["strict"]
            require_node = true
            """,
        )
        loaded = load_policy(policy_path=v3_path)
        self.assertEqual(loaded.schema_version, 3)
        self.assertEqual(loaded.verification.profile, "strict")
        self.assertEqual(loaded.verification.mutation_risk_paths, ("auth", "billing", "hooks"))
        self.assertEqual(loaded.verification.mutation_enabled_profiles, ("strict",))
        self.assertTrue(loaded.verification.require_node)
        self.assertEqual(resolve_effective_profile(cwd=self.workspace), "strict")
        self.assertEqual(
            resolve_effective_profile(cwd=self.workspace, policy=loaded),
            "strict",
        )
        # Even if caller passes a strict policy object, absent .agyis/ stays "external"
        self.assertEqual(
            resolve_effective_profile(cwd=external_dir, policy=loaded),
            "external",
        )

        # Explicit external profile in onboarded repo
        self._write_toml(
            "workspace/.agyis/policy.toml",
            'schema_version = 3\n[verification]\nprofile = "external"\nrequire_node = false\n',
        )
        ext_pol = load_policy(workspace_root=self.workspace)
        self.assertEqual(resolve_effective_profile(cwd=self.workspace, policy=ext_pol), "external")
        self.assertFalse(ext_pol.verification.require_node)

        # v2 policy still loads without DeprecationWarning and gets default VerificationPolicy
        v2_path = self._write_toml("v2_compat.toml", "schema_version = 2\n")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            v2_pol = load_policy(policy_path=v2_path)
        self.assertEqual(v2_pol.schema_version, 2)
        self.assertEqual(v2_pol.verification, VerificationPolicy())
        self.assertEqual(caught, [])


if __name__ == "__main__":
    unittest.main()
