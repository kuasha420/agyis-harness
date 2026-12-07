# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Tests for v1.2.10 mutation scoping, stratified sampling, dry-run, and polyglot safety."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import build_parser
from harness.commands.test import _build_delegated_test_cmd, cmd_test
from harness.hooks import completion_fence_hook
from harness.hooks.fence_classifiers import is_mutation_test_command, is_test_command
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.mutation.micro_probe import run_micro_mutation
from harness.mutation.probe_operators import MutationConfig, mutate_token_source
from harness.mutation.probe_safety import is_test_file
from harness.mutation.sampling import (
    compute_mutable_diff_hashes,
    stratified_sample_mutants,
    summarize_mutants_by_file,
)


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(root), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(root), check=True, capture_output=True)


class TestMutationScopingV1210(unittest.TestCase):
    """Hermetic tests for Issue #156 mutation scoping, sampling, and commit gates."""

    def test_staged_isolation_and_auto_scoping_in_shared_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_git_repo(repo)
            file_a = repo / "mod_a.py"
            file_b = repo / "mod_b.py"
            file_a.write_text("def alpha(x):\n    return x + 1\n", encoding="utf-8")
            file_b.write_text("def beta(y):\n    return y + 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

            # Stage mod_a.py, leave mod_b.py unstaged
            file_a.write_text("def alpha(x):\n    if x > 0:\n        return x + 2\n    return 0\n", encoding="utf-8")
            subprocess.run(["git", "add", "mod_a.py"], cwd=str(repo), check=True, capture_output=True)
            file_b.write_text("def beta(y):\n    if y < 10:\n        return y * 3\n    return 1\n", encoding="utf-8")

            # Explicit --staged only sees mod_a.py
            res_staged = run_micro_mutation(
                config=MutationConfig(repo_root=repo, staged=True, dry_run=True),
            )
            self.assertEqual(res_staged.exit_code, 0)
            self.assertEqual(res_staged.scope, "staged")
            self.assertEqual(res_staged.scoped_files, ["mod_a.py"])
            self.assertIn("mod_a.py", res_staged.mutants_by_file)
            self.assertNotIn("mod_b.py", res_staged.mutants_by_file)

            # Auto-scope prefers staged when staged changes exist
            res_auto = run_micro_mutation(
                config=MutationConfig(repo_root=repo, dry_run=True),
            )
            self.assertEqual(res_auto.scope, "staged")
            self.assertEqual(res_auto.scoped_files, ["mod_a.py"])

            # --working-tree forces full diff against HEAD
            res_wt = run_micro_mutation(
                config=MutationConfig(repo_root=repo, working_tree=True, dry_run=True),
            )
            self.assertEqual(res_wt.scope, "working_tree")
            self.assertEqual(sorted(res_wt.scoped_files), ["mod_a.py", "mod_b.py"])

    def test_partial_staging_drift_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_git_repo(repo)
            src = repo / "calc.py"
            src.write_text("def calc(x):\n    return x\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

            # Stage a change at line 2
            src.write_text("def calc(x):\n    if x > 5:\n        return x + 1\n    return 0\n", encoding="utf-8")
            subprocess.run(["git", "add", "calc.py"], cwd=str(repo), check=True, capture_output=True)

            # Add 2 unstaged comment lines above so line 2 shifts to line 4
            src.write_text("# header 1\n# header 2\ndef calc(x):\n    if x > 5:\n        return x + 1\n    return 0\n", encoding="utf-8")

            res = run_micro_mutation(config=MutationConfig(repo_root=repo, staged=True, dry_run=True))
            self.assertEqual(res.exit_code, 0)
            self.assertGreater(res.total_mutants, 0)
            self.assertTrue(all(m["line_number"] >= 4 for m in res.planned_mutants))

    def test_files_branch_and_conflict_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_git_repo(repo)
            f1 = repo / "a.py"
            f2 = repo / "b.py"
            f1.write_text("def a(x):\n    return x\n", encoding="utf-8")
            f2.write_text("def b(x):\n    return x\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "base"], cwd=str(repo), check=True, capture_output=True)
            base_branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(repo), capture_output=True, text=True, check=True,
            ).stdout.strip()

            subprocess.run(["git", "checkout", "-b", "feat"], cwd=str(repo), check=True, capture_output=True)
            f1.write_text("def a(x):\n    if x > 1:\n        return x + 1\n    return 0\n", encoding="utf-8")
            f2.write_text("def b(x):\n    if x < 2:\n        return x - 1\n    return 0\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "feat"], cwd=str(repo), check=True, capture_output=True)

            res_branch = run_micro_mutation(
                files=["a.py"],
                config=MutationConfig(repo_root=repo, branch=base_branch, dry_run=True),
            )
            self.assertEqual(res_branch.exit_code, 0)
            self.assertEqual(res_branch.scope, "branch")
            self.assertEqual(res_branch.scoped_files, ["a.py"])
            self.assertIn("a.py", res_branch.mutants_by_file)
            self.assertNotIn("b.py", res_branch.mutants_by_file)

            res_err = run_micro_mutation(
                config=MutationConfig(repo_root=repo, staged=True, branch=base_branch, dry_run=True),
            )
            self.assertEqual(res_err.exit_code, 2)
            self.assertIn("--staged and --branch cannot be combined", res_err.error_message or "")

    def test_deterministic_stratified_sampling_and_strict_cap(self) -> None:
        class _PM:
            def __init__(self, fn: str, op: str) -> None:
                self.function_name = fn
                self.operator = op

        planned = []
        for i in range(15):
            planned.append(("a.py", Path("a.py"), "", _PM(f"fn_{i % 3}", f"op_{i % 4}")))
        for i in range(10):
            planned.append(("b.py", Path("b.py"), "", _PM(f"g_{i % 2}", f"op_{i % 3}")))

        s1 = stratified_sample_mutants(planned, max_mutants=20)
        s2 = stratified_sample_mutants(planned, max_mutants=20)
        self.assertEqual(len(s1), 20)
        self.assertEqual([(x[0], x[3].function_name, x[3].operator) for x in s1],
                         [(x[0], x[3].function_name, x[3].operator) for x in s2])
        by_file, sel_by_file = summarize_mutants_by_file(planned, s1)
        self.assertEqual(by_file, {"a.py": 15, "b.py": 10})
        self.assertEqual(sel_by_file, {"a.py": 10, "b.py": 10})

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            src = repo / "many.py"
            lines = []
            for i in range(5):
                lines.append(f"def fn_{i}(x):")
                lines.append(f"    return x + {i + 1}")
            src.write_text("\n".join(lines) + "\n", encoding="utf-8")
            diff = "--- a/many.py\n+++ b/many.py\n@@ -1,1 +1,10 @@\n" + "\n".join(f"+{l}" for l in lines) + "\n"

            res_strict = run_micro_mutation(
                target_diff=diff,
                config=MutationConfig(repo_root=repo, max_mutants_total=3, strict_cap=True),
            )
            self.assertEqual(res_strict.exit_code, 1)
            self.assertIn("Exceeded hard mutant cap", res_strict.error_message or "")

            res_none = run_micro_mutation(
                target_diff=diff,
                config=MutationConfig(repo_root=repo, max_mutants_total=3, sample_strategy="none"),
            )
            self.assertEqual(res_none.exit_code, 1)

    def test_dry_run_json_zero_disk_writes_and_zero_credit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_git_repo(repo)
            src = repo / "app.py"
            src.write_text("def add(x):\n    return x\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

            modified_code = "def add(x):\n    if x > 0:\n        return x + 1\n    return 0\n"
            src.write_text(modified_code, encoding="utf-8")

            parser = build_parser()
            args = parser.parse_args(["test", "--mutation", "--dry-run", "--json"])
            buf = io.StringIO()
            old_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with patch("harness.commands.test._record_verification_all") as mock_rec, \
                     patch("sys.stdout", buf):
                    rc = cmd_test(args)
            finally:
                os.chdir(old_cwd)

            self.assertEqual(rc, 0)
            mock_rec.assert_not_called()
            self.assertEqual(src.read_text(encoding="utf-8"), modified_code)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["dry_run"])
            self.assertTrue(payload["passed"])
            self.assertGreater(payload["total_mutants"], 0)
            self.assertIsInstance(payload["planned_mutants"], list)
            self.assertIn("mutants_by_file", payload)
            self.assertIn("selected_by_file", payload)
            self.assertIn("diff_hash", payload)

        # --dry-run excluded from hook classifiers
        self.assertFalse(is_mutation_test_command("agyis test --mutation --dry-run --json"))
        self.assertFalse(is_test_command("agyis test --mutation --dry-run"))

    def test_rust_go_keyword_attribute_safety_and_per_file_cap(self) -> None:
        for line in (
            "#[test]",
            "#![allow(dead_code)]",
            "pub fn process(x: i32) -> i32 {",
            "let count = compute(x);",
            "func handle(ctx context.Context) {",
            "defer cleanup()",
        ):
            mutated, op = mutate_token_source(line, lang="rs")
            self.assertEqual(mutated, line, f"Should not mutate {line!r} (got {op})")
            self.assertEqual(op, "")

        self.assertTrue(is_test_file("src/parser_test.rs"))
        self.assertTrue(is_test_file("pkg/server_test.go"))

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            rs_file = repo / "lib.rs"
            rs_lines = ["pub fn f(x: i32) -> i32 {"] + [f"    if x > {i} {{ return {i}; }}" for i in range(10)] + ["    0", "}"]
            rs_file.write_text("\n".join(rs_lines) + "\n", encoding="utf-8")
            diff = "--- a/lib.rs\n+++ b/lib.rs\n@@ -1,1 +1,13 @@\n" + "\n".join(f"+{l}" for l in rs_lines[1:-2]) + "\n"
            res = run_micro_mutation(
                target_diff=diff,
                config=MutationConfig(repo_root=repo, max_mutants_per_function=6, dry_run=True),
            )
            self.assertEqual(res.exit_code, 0)
            self.assertEqual(res.candidates_generated, 6)

    def test_staged_commit_gate_receipt_validation_and_push_pr(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            state_dir = repo / ".state"
            _init_git_repo(repo)
            fa = repo / "a.py"
            fb = repo / "b.py"
            fa.write_text("def a(x):\n    return x\n", encoding="utf-8")
            fb.write_text("def b(x):\n    return x\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

            # Stage a.py, leave b.py unstaged
            fa.write_text("def a(x):\n    if x > 0:\n        return x + 1\n    return 0\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py"], cwd=str(repo), check=True, capture_output=True)
            fb.write_text("def b(x):\n    if x < 5:\n        return x - 1\n    return 0\n", encoding="utf-8")

            # Compute staged receipt for a.py
            from harness.mutation.probe_safety import extract_diff_mutation_candidates
            staged_diff = subprocess.run(
                ["git", "diff", "--cached", "-U0"],
                cwd=str(repo), capture_output=True, text=True, check=True,
            ).stdout
            diff_hash, file_hashes = compute_mutable_diff_hashes(extract_diff_mutation_candidates(staged_diff))

            completion_fence_hook.record_edit(str(fa), conv_id="c1", state_dir=state_dir, cwd=repo)
            completion_fence_hook.record_verification(success=True, tier="full", conv_id="c1", state_dir=state_dir)
            completion_fence_hook.record_verification(
                success=True,
                tier="mutation",
                conv_id="c1",
                state_dir=state_dir,
                mutation_receipt={"scope": "staged", "diff_hash": diff_hash, "file_hashes": file_hashes},
            )

            state = completion_fence_hook.load_state(conv_id="c1", state_dir=state_dir)
            # Staged commit of a.py passes despite unstaged b.py
            res_ok = evaluate_commit_gate(state=state, effective_cwd=repo, cmd='git commit -m "feat a"')
            self.assertIsNone(res_ok)

            # Split-commit: now stage b.py too -> stale receipt for a.py must be rejected
            subprocess.run(["git", "add", "b.py"], cwd=str(repo), check=True, capture_output=True)
            res_stale = evaluate_commit_gate(state=state, effective_cwd=repo, cmd='git commit -m "feat b"')
            self.assertIsNotNone(res_stale)
            self.assertEqual(res_stale["decision"], "deny")

            # gh pr create allows when mutation_verified is True without scanning unrelated unstaged files
            res_pr = evaluate_commit_gate(state=state, effective_cwd=repo, cmd="gh pr create --title test")
            self.assertIsNone(res_pr)

    def test_build_delegated_test_cmd_forwarding(self) -> None:
        parser = build_parser()
        args = parser.parse_args([
            "test", "--mutation", "--staged", "--working-tree",
            "--files", "a.py,b.rs", "--files", "c.go",
            "--max-mutants", "15", "--sample", "none", "--strict-cap", "--dry-run",
        ])
        cmd = _build_delegated_test_cmd("python3", args)
        for flag in ("--mutation", "--staged", "--working-tree", "--max-mutants", "15", "--sample", "none", "--strict-cap", "--dry-run"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd.count("--files"), 2)


if __name__ == "__main__":
    unittest.main()
