# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
CLI Integration & Lifecycle Hook Contract Tests: Anti-Synthetic Doctor & Mutation (RFC-051 Phase 3.1).
"""

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import build_parser
from harness.commands.doctor import cmd_doctor
from harness.commands.test import cmd_test
from harness.hooks import completion_fence_hook
from tests.helpers.env import isolated_state_dir

import pytest

pytestmark = pytest.mark.unit


class TestAntiSyntheticCLI(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self._state_ctx = isolated_state_dir(prefix="agyis-anti-synth-")
        self.state_dir = self._state_ctx.__enter__()

    def tearDown(self):
        self._state_ctx.__exit__(None, None, None)
        self.tmp_dir.cleanup()

    def _write_file(self, filename: str, content: str) -> Path:
        p = self.root / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_cli_parser_recognizes_new_flags(self):
        """Validates that doctor --anti-synthetic and test --mutation parse correctly."""
        parser = build_parser("agyis")

        args_doc = parser.parse_args(["doctor", "--anti-synthetic", "--json"])
        self.assertTrue(args_doc.anti_synthetic)
        self.assertTrue(args_doc.json)

        args_test = parser.parse_args(["test", "--mutation", "--json", "--no-buffer"])
        self.assertTrue(args_test.mutation)
        self.assertTrue(args_test.json)
        self.assertTrue(args_test.no_buffer)

    def test_doctor_anti_synthetic_clean_returns_zero(self):
        """agyis doctor --anti-synthetic on clean tests exits 0."""
        self._write_file("tests/test_good.py", "def test_val():\n    assert 2 + 2 == 4\n")

        parser = build_parser("agyis")
        args = parser.parse_args(["doctor", "--anti-synthetic", "--json"])

        stdout_buf = io.StringIO()
        with patch("pathlib.Path.cwd", return_value=self.root), patch("sys.stdout", stdout_buf):
            code = cmd_doctor(args)

        self.assertEqual(code, 0)
        report = json.loads(stdout_buf.getvalue())
        self.assertTrue(report["passed"])
        self.assertEqual(report["hard_rejects_count"], 0)

    def test_doctor_anti_synthetic_hard_reject_returns_one(self):
        """agyis doctor --anti-synthetic exits 1 on hard reject test smells."""
        self._write_file("tests/test_bad.py", "def test_bad():\n    assert 1 == 1\n")

        parser = build_parser("agyis")
        args = parser.parse_args(["doctor", "--anti-synthetic"])

        stdout_buf = io.StringIO()
        with patch("pathlib.Path.cwd", return_value=self.root), patch("sys.stdout", stdout_buf):
            code = cmd_doctor(args)

        self.assertEqual(code, 1)
        output = stdout_buf.getvalue()
        self.assertIn("[HARD REJECT]", output)
        self.assertIn("zero-state-tautology", output)

    def test_test_mutation_probe_clean_diff_returns_zero(self):
        """agyis test --mutation on clean working tree exits 0 with 100% score."""
        parser = build_parser("agyis")
        args = parser.parse_args(["test", "--mutation", "--json"])

        stdout_buf = io.StringIO()
        with patch("pathlib.Path.cwd", return_value=self.root), patch("sys.stdout", stdout_buf):
            code = cmd_test(args)

        self.assertEqual(code, 0)
        report = json.loads(stdout_buf.getvalue())
        self.assertEqual(report["total_mutants"], 0)
        self.assertEqual(report["score"], 100.0)

    def test_completion_fence_ast_smell_blocks_completion(self):
        """Completion fence stops agent and retains code_dirty when modified test file contains smells."""
        test_file = self._write_file("tests/test_smelly.py", "def test_synthetic():\n    assert 1 == 1\n")

        conv_id = "test_conv_smell"
        completion_fence_hook.record_edit(
            str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.root
        )

        res = completion_fence_hook.evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.root,
        )

        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("Anti-Synthetic AST Linter Error", res.get("reason", ""))
        self.assertIn("zero-state-tautology", res.get("reason", ""))

    def test_completion_fence_commit_gate_requires_mutation_verification(self):
        """Commit gate blocks when modified code contains unverified mutants."""
        self._write_file(".agyis/config.json", "{}\n")
        self._write_file(
            ".agyis/policy.toml",
            'schema_version = 3\n\n[verification]\nprofile = "strict"\nmutation_risk_paths = ["app"]\n',
        )
        impl_file = self._write_file(
            "app/compute.py",
            "def compute(x):\n    if x > 10:\n        return x * 2\n    return x\n",
        )
        conv_id = "test_conv_commit"
        completion_fence_hook.record_edit(
            str(impl_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.root
        )

        # Mark tier pkg to satisfy test tier check
        state = completion_fence_hook.load_state(conv_id=conv_id, state_dir=self.state_dir)
        state["verified_tier"] = "pkg"
        completion_fence_hook.save_state(state, conv_id=conv_id, state_dir=self.state_dir)

        # Mock generate_mutants_for_diff to return an unverified mutant
        fake_mutant = completion_fence_hook.load_state(conv_id=conv_id, state_dir=self.state_dir)
        with patch("harness.mutation.micro_probe.generate_mutants_for_diff") as mock_gen:
            from harness.mutation.micro_probe import Mutant
            mock_gen.return_value = [
                Mutant(
                    mutant_id="mut_1",
                    file_path=impl_file,
                    function_name="compute",
                    line_number=2,
                    operator="condition_inversion",
                    original_source="",
                    mutated_source="",
                    diff="",
                )
            ]

            res = completion_fence_hook.evaluate_stop(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=self.root,
                payload={"gate_type": "commit"},
            )

            self.assertEqual(res.get("decision"), "deny")
            self.assertIn("Commit Verification Required", res.get("reason", ""))
            self.assertIn("unverified mutants", res.get("reason", ""))

    def test_test_unit_dry_run_json_and_text(self):
        """agyis test --unit --dry-run uses fast pytest-xdist marker lane and records tier 'affected'."""
        from harness.commands.test import _build_delegated_test_cmd, _resolve_receipt_tier

        parser = build_parser("agyis")
        args_json = parser.parse_args(["test", "--unit", "--dry-run", "--json"])
        self.assertTrue(args_json.unit)
        self.assertIn("--unit", _build_delegated_test_cmd("python3", args_json))
        self.assertEqual(
            _resolve_receipt_tier(parser.parse_args(["test", "--unit"]), self.root),
            "affected",
        )

        # Simulate agyis source checkout layout
        self._write_file("pyproject.toml", '[project]\nname = "agyis-harness"\n')
        (self.root / "tests").mkdir(exist_ok=True)
        self._write_file("harness/cli.py", "# stub\n")

        stdout_json = io.StringIO()
        with (
            patch.dict("os.environ", {"_AGYIS_TEST_REEXEC": "1"}),
            patch("pathlib.Path.cwd", return_value=self.root),
            patch("sys.stdout", stdout_json),
        ):
            rc_json = cmd_test(args_json)
        self.assertEqual(rc_json, 0)
        payload = json.loads(stdout_json.getvalue())
        self.assertEqual(payload["mode"], "unit")
        self.assertEqual(payload["tier"], "affected")
        self.assertTrue(payload["dry_run"])
        self.assertIn("not integration and not cleanroom and not slow", payload["command"])

        args_txt = parser.parse_args(["test", "--unit", "--dry-run"])
        stdout_txt = io.StringIO()
        with (
            patch.dict("os.environ", {"_AGYIS_TEST_REEXEC": "1"}),
            patch("pathlib.Path.cwd", return_value=self.root),
            patch("sys.stdout", stdout_txt),
        ):
            rc_txt = cmd_test(args_txt)
        self.assertEqual(rc_txt, 0)
        self.assertIn("[DRY-RUN]", stdout_txt.getvalue())
        self.assertIn("-n auto --dist loadfile", stdout_txt.getvalue())

    def test_verify_ci_static_json_and_text(self):
        """agyis verify --ci-static bundles governance checks in a single process."""
        from types import SimpleNamespace
        from harness.commands.verify import cmd_verify

        self._write_file("docs/specs/spec.md", "# clean spec\n")
        parser = build_parser("agyis")
        args_json = parser.parse_args(["verify", "--ci-static", "--json", "--workspace", str(self.root)])
        fake_aff = SimpleNamespace(status="PASS", score=100.0)
        fake_tf = {"passed": True, "hard_rejects_count": 0}
        stdout_json = io.StringIO()
        with (
            patch("harness.runtime.aff.audit_architectural_fitness", return_value=fake_aff),
            patch("harness.runtime.aff_test_fitness.audit_test_fitness", return_value=fake_tf),
            patch("sys.stdout", stdout_json),
        ):
            rc = cmd_verify(args_json)
        self.assertEqual(rc, 0)
        report = json.loads(stdout_json.getvalue())
        self.assertEqual(report["status"], "passed")
        self.assertIn("elapsed_ms", report)
        for key in ("spec", "agents_validate", "rules_lint", "aff_tests"):
            self.assertIn(key, report["checks"])
            self.assertTrue(report["checks"][key]["passed"])
        self.assertNotIn("sync_check", report["checks"])

        args_txt = parser.parse_args(["verify", "--ci-static", "--include-site", "--workspace", str(self.root)])
        stdout_txt = io.StringIO()
        with (
            patch("harness.runtime.aff.audit_architectural_fitness", return_value=fake_aff),
            patch("harness.runtime.aff_test_fitness.audit_test_fitness", return_value=fake_tf),
            patch("harness.release.sync_check.run_sync_check", return_value={"status": "PASS", "mismatches": []}) as mock_sync,
            patch("sys.stdout", stdout_txt),
        ):
            rc_txt = cmd_verify(args_txt)
        self.assertEqual(rc_txt, 0)
        mock_sync.assert_called_once()
        self.assertIn("ci-static completed", stdout_txt.getvalue())


if __name__ == "__main__":
    unittest.main()
