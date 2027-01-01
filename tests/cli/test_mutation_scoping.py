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
import sys
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser
from harness.commands.test import _build_delegated_test_cmd, cmd_test
from harness.discovery import ResolvedTests, is_test_file_path, resolve_affected_tests
from harness.discovery_subpkg import (
    find_owning_node_package,
    is_ambient_declaration_file,
    is_excluded_from_mutation,
    parse_tsconfig_excludes,
    parse_vitest_excludes,
)
from harness.harmonize.test_probes import discover_node_manifests
from harness.harmonize.test_runner import harmonize_test_runners
from harness.hooks import completion_fence_hook
from harness.hooks.fence_classifiers import is_mutation_test_command, is_test_command
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.mutation.micro_probe import (
    CANONICAL_OPERATORS,
    FunctionMutant,
    MutationCandidate,
    extract_diff_mutation_candidates,
    is_merge_in_progress,
    run_micro_mutation,
)
from harness.mutation.micro_probe_steps import (
    apply_sampling_and_dry_run,
    plan_all_mutants,
)
from harness.mutation.probe_operators import MutationConfig, mutate_token_source
from harness.mutation.probe_safety import is_test_file
from harness.mutation.sampling import (
    compute_mutable_diff_hashes,
    stratified_sample_mutants,
    summarize_mutants_by_file,
)
from tests.helpers.git import git_run, init_git_repo

pytestmark = pytest.mark.integration


def _init_git_repo(root: Path) -> None:
    init_git_repo(root, branch=None, user_name="Test User", user_email="test@example.com")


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
            (repo / ".agyis").mkdir(parents=True, exist_ok=True)
            (repo / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
            (repo / ".agyis" / "policy.toml").write_text(
                'schema_version = 3\n\n[verification]\nprofile = "strict"\nmutation_risk_paths = ["a.py", "b.py"]\n',
                encoding="utf-8",
            )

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


class TestAmbientDeclarationExclusions(unittest.TestCase):
    """Verify *.d.ts, *.d.mts, and *.d.cts exclusions across mutation & discovery."""

    def test_ambient_declaration_helper_and_diff_extraction(self) -> None:
        for dts in ("global.d.ts", "src/env.d.mts", "types/cjs.d.cts", "TYPES/API.D.TS"):
            self.assertTrue(is_ambient_declaration_file(dts), dts)
        for non_dts in ("src/index.ts", "src/mod.mts", "src/lib.cts", "src/App.tsx"):
            self.assertFalse(is_ambient_declaration_file(non_dts), non_dts)

        diff = (
            "--- a/src/types.d.ts\n+++ b/src/types.d.ts\n@@ -1,0 +1,2 @@\n"
            "+declare const FOO: boolean;\n+export const check = true;\n"
            "--- a/src/esm.d.mts\n+++ b/src/esm.d.mts\n@@ -1,0 +1,1 @@\n+export const x = 1 + 1;\n"
            "--- a/src/cjs.d.cts\n+++ b/src/cjs.d.cts\n@@ -1,0 +1,1 @@\n+export const y = 2 > 1;\n"
            "--- a/src/logic.ts\n+++ b/src/logic.ts\n@@ -1,0 +1,1 @@\n+export const ok = a === b;\n"
        )
        cands = extract_diff_mutation_candidates(diff)
        self.assertEqual([c.file_path for c in cands], ["src/logic.ts"])

    def test_discovery_and_micro_probe_skip_ambient_declarations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(
                json.dumps({"devDependencies": {"vitest": "^2.0.0"}}), encoding="utf-8"
            )
            (root / "vitest.config.ts").write_text("export default {};\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "global.d.ts").write_text("export const flag = true;\n", encoding="utf-8")
            (root / "src" / "logic.ts").write_text("export const ok = (a: number) => a > 0;\n", encoding="utf-8")

            res_only_dts = resolve_affected_tests(
                root, modified_files=["src/global.d.ts", "src/env.d.mts", "src/cjs.d.cts"]
            )
            self.assertTrue(res_only_dts.is_empty)
            self.assertEqual(res_only_dts.runner_cmd, "")

            res_mixed = resolve_affected_tests(root, modified_files=["src/global.d.ts", "src/logic.ts"])
            self.assertFalse(res_mixed.is_empty)
            self.assertIn("src/logic.ts", res_mixed.runner_cmd)
            self.assertNotIn("global.d.ts", res_mixed.runner_cmd)

            diff_dts = (
                "--- a/src/global.d.ts\n+++ b/src/global.d.ts\n@@ -1,1 +1,1 @@\n"
                "+export const flag = true;\n"
            )
            mut_res = run_micro_mutation(
                target_diff=diff_dts,
                config=MutationConfig(repo_root=root),
            )
            self.assertEqual(mut_res.exit_code, 0)
            self.assertEqual(mut_res.total_mutants, 0)


class TestMergeHeadAwareness(unittest.TestCase):
    """Verify MERGE_HEAD detection and clean staged skip behavior."""

    def test_is_merge_in_progress_and_staged_skip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_git_repo(repo)
            app = repo / "app.py"
            app.write_text("def check(x):\n    return x > 0\n", encoding="utf-8")
            git_run(repo, "add", ".")
            git_run(repo, "commit", "-m", "base")
            self.assertFalse(is_merge_in_progress(repo))

            app.write_text("def check(x):\n    return x >= 0\n", encoding="utf-8")
            git_run(repo, "add", "app.py")
            merge_head = repo / ".git" / "MERGE_HEAD"
            merge_head.write_text("0" * 40 + "\n", encoding="utf-8")
            self.assertTrue(is_merge_in_progress(repo))

            err_buf = io.StringIO()
            with patch.object(sys, "argv", ["agyis"]), patch("sys.stderr", err_buf):
                res = run_micro_mutation(config=MutationConfig(repo_root=repo, staged=True))
            self.assertEqual(res.exit_code, 0)
            self.assertEqual(res.total_mutants, 0)
            self.assertEqual(res.scope, "staged")
            self.assertIn("MERGE_HEAD", res.skipped_reason or "")
            self.assertIn("MERGE_HEAD", err_buf.getvalue())

            # Explicit files override or allow_merge=True still plans mutants
            res_files = run_micro_mutation(
                files=["app.py"],
                config=MutationConfig(repo_root=repo, staged=True, dry_run=True),
            )
            self.assertGreater(res_files.total_mutants, 0)

            res_allow = run_micro_mutation(
                config=MutationConfig(repo_root=repo, staged=True, dry_run=True, allow_merge=True),
            )
            self.assertGreater(res_allow.total_mutants, 0)


class TestConfigManifestExclusionsAndRouting(unittest.TestCase):
    """Verify tsconfig/vitest/manifest exclusions and nested package routing (#170 #1/#4)."""

    def test_tsconfig_and_vitest_exclude_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tsconfig.json").write_text(
                '{\n  // comment\n  "exclude": ["website", "   ", 123, "e2e/**", /* trailing */],\n}\n',
                encoding="utf-8",
            )
            (root / "vitest.config.ts").write_text(
                "import { defineConfig, configDefaults } from 'vitest/config';\n"
                "export default defineConfig({\n"
                "  test: {\n"
                "    exclude: [\n"
                "      ...configDefaults.exclude,\n"
                "      'e2e/overlays/**',\n"
                '      "docs/**", // inline comment\n'
                "    ],\n"
                "  },\n"
                "  coverage: {\n"
                "    exclude: ['src/covered.ts'],\n"
                "  },\n"
                "});\n",
                encoding="utf-8",
            )
            self.assertEqual(parse_tsconfig_excludes(root), ["website", "e2e/**"])
            self.assertEqual(parse_vitest_excludes(root), ["e2e/overlays/**", "docs/**"])
            self.assertTrue(is_excluded_from_mutation(root, "e2e/overlays/expo/App.tsx"))
            self.assertTrue(is_excluded_from_mutation(root, "docs/guide.ts"))
            self.assertFalse(is_excluded_from_mutation(root, "src/covered.ts"))

    def test_nested_package_routing_and_no_test_subproject_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(
                json.dumps({"name": "root", "devDependencies": {"vitest": "^2.0.0"}}), encoding="utf-8"
            )
            (root / "vitest.config.ts").write_text(
                "export default { test: { exclude: ['e2e/**'] } };\n", encoding="utf-8"
            )
            # Standalone tested subproject
            app_web = root / "apps" / "web"
            (app_web / "src").mkdir(parents=True)
            (app_web / "package.json").write_text(
                json.dumps({"name": "@acme/web", "devDependencies": {"vitest": "^2.0.0"}}),
                encoding="utf-8",
            )
            (app_web / "src" / "calc.ts").write_text("export const add = (a: number, b: number) => a + b;\n", encoding="utf-8")

            # Standalone non-test website subproject
            website = root / "website"
            (website / "src").mkdir(parents=True)
            (website / "package.json").write_text(
                json.dumps({"name": "website", "scripts": {"build": "astro build"}}),
                encoding="utf-8",
            )
            (website / "src" / "page.ts").write_text("export const ok = (x: number) => x > 0;\n", encoding="utf-8")

            # Depth-3 E2E overlay subproject
            overlay = root / "e2e" / "overlays" / "expo"
            (overlay / "src").mkdir(parents=True)
            (overlay / "package.json").write_text(json.dumps({"name": "expo-overlay"}), encoding="utf-8")
            (overlay / "src" / "App.tsx").write_text("export const ready = true;\n", encoding="utf-8")

            # Tested nested subproject routes to its own cwd instead of root vitest related
            owner = find_owning_node_package(root, "apps/web/src/calc.ts")
            self.assertIsNotNone(owner)
            res_web = resolve_affected_tests(root, modified_files=["apps/web/src/calc.ts"])
            self.assertEqual(res_web.tier, 1)
            self.assertEqual(res_web.cwd, "apps/web")
            self.assertIn("vitest related src/calc.ts --run", res_web.runner_cmd)
            self.assertNotIn("apps/web/src/calc.ts", res_web.runner_cmd)

            # Non-test subprojects never fall back to root vitest related
            self.assertTrue(resolve_affected_tests(root, modified_files=["website/src/page.ts"]).is_empty)
            self.assertTrue(resolve_affected_tests(root, modified_files=["e2e/overlays/expo/src/App.tsx"]).is_empty)

            diff_site = (
                "--- a/website/src/page.ts\n+++ b/website/src/page.ts\n@@ -1,1 +1,1 @@\n"
                "+export const ok = (x: number) => x > 0;\n"
                "--- a/e2e/overlays/expo/src/App.tsx\n+++ b/e2e/overlays/expo/src/App.tsx\n@@ -1,1 +1,1 @@\n"
                "+export const ready = true;\n"
            )
            mut_res = run_micro_mutation(target_diff=diff_site, config=MutationConfig(repo_root=root))
            self.assertEqual(mut_res.exit_code, 0)
            self.assertEqual(mut_res.total_mutants, 0)
            self.assertEqual(mut_res.survived_mutants, [])

    def test_genuine_untested_root_source_still_fails_while_excluded_subproject_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "src").mkdir()
            orphan = root / "src" / "orphan.py"
            orphan.write_text("def check(x):\n    return x > 0\n", encoding="utf-8")

            diff_orphan = (
                "--- a/src/orphan.py\n+++ b/src/orphan.py\n@@ -1,2 +1,2 @@\n"
                " def check(x):\n+    return x > 0\n"
            )
            empty_res = ResolvedTests(
                runner_cmd="", test_files=[], source_files=["src/orphan.py"],
                tier=0, tier_name="empty", scope="diff", is_empty=True,
            )
            with patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=empty_res):
                res_fail = run_micro_mutation(
                    target_diff=diff_orphan,
                    config=MutationConfig(repo_root=root, max_mutants_total=2),
                )
            self.assertEqual(res_fail.exit_code, 1)
            self.assertGreater(len(res_fail.survived_mutants), 0)
            self.assertEqual(res_fail.survived_mutants[0].test_target, "<none>")

            # Defense-in-depth: even if plan_all_mutants yields a mutant for an excluded subproject,
            # empty test resolution does not fabricate surviving mutants.
            (root / "website").mkdir()
            (root / "website" / "package.json").write_text(json.dumps({"name": "website"}), encoding="utf-8")
            site_file = root / "website" / "app.ts"
            site_file.write_text("export const a = true;\n", encoding="utf-8")
            fake_pm = FunctionMutant(
                mutated_code="export const a = false;\n",
                operator="literal_mutation",
                line_number=1,
                diff_snippet="- export const a = true;\n+ export const a = false;",
                function_name="<external>",
            )
            with (
                patch("harness.mutation.micro_probe.plan_all_mutants", return_value=([("website/app.ts", site_file, "export const a = true;\n", fake_pm)], 0)),
                patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=empty_res),
            ):
                res_excl = run_micro_mutation(
                    target_diff="--- a/website/app.ts\n+++ b/website/app.ts\n@@ -1,1 +1,1 @@\n+export const a = true;\n",
                    config=MutationConfig(repo_root=root),
                )
            self.assertEqual(res_excl.exit_code, 0)
            self.assertEqual(res_excl.total_mutants, 0)
            self.assertEqual(res_excl.survived_mutants, [])


class TestManifestDiscoveryDepthAndExcludes(unittest.TestCase):
    """Verify depth <= 4 manifest discovery and mutation_exclude emission (#170 #4)."""

    def test_discover_depth4_and_emit_mutation_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(
                json.dumps({"name": "root", "devDependencies": {"vitest": "^2.0.0"}}),
                encoding="utf-8",
            )
            (root / "website").mkdir()
            (root / "website" / "package.json").write_text(
                json.dumps({"name": "website", "scripts": {"build": "vitepress build"}}),
                encoding="utf-8",
            )
            (root / "apps" / "web").mkdir(parents=True)
            (root / "apps" / "web" / "package.json").write_text(
                json.dumps({"name": "web", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "^2.0.0"}}),
                encoding="utf-8",
            )
            (root / "e2e" / "overlays" / "expo").mkdir(parents=True)
            (root / "e2e" / "overlays" / "expo" / "package.json").write_text(
                json.dumps({"name": "expo-overlay", "scripts": {"start": "expo start"}}),
                encoding="utf-8",
            )
            (root / "node_modules" / "pkg").mkdir(parents=True)
            (root / "node_modules" / "pkg" / "package.json").write_text("{}", encoding="utf-8")

            rels = [p.relative_to(root).as_posix() for p in discover_node_manifests(root)]
            self.assertEqual(
                rels,
                [
                    "package.json",
                    "apps/web/package.json",
                    "e2e/overlays/expo/package.json",
                    "website/package.json",
                ],
            )

            harm = harmonize_test_runners(root, dry_run=True)
            self.assertEqual(
                harm.audit.nested_manifests,
                ["apps/web/package.json", "e2e/overlays/expo/package.json", "website/package.json"],
            )
            excl = harm.manifest_data["mutation_exclude"]
            self.assertIn("website/**", excl)
            self.assertIn("e2e/overlays/expo/**", excl)
            self.assertNotIn("apps/web/**", excl)


class TestBytecodeHygieneAndLiveProgress(unittest.TestCase):
    """Verify PYTHONDONTWRITEBYTECODE=1 injection and unbuffered stderr progress."""

    def test_pythondontwritebytecode_and_stderr_progress(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            src = root / "calc.py"
            src.write_text("def is_pos(x):\n    return x > 0\n", encoding="utf-8")
            diff = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def is_pos(x):\n+    return x > 0\n"
            observed_envs = []

            def fake_run(cmd, env, cwd, timeout):
                observed_envs.append(dict(env))
                rc = 0 if len(observed_envs) == 1 else 1
                return subprocess.CompletedProcess(args=cmd, returncode=rc, stdout="", stderr="")

            mock_resolved = ResolvedTests(
                runner_cmd="python3 -m unittest tests/test_calc.py",
                test_files=["tests/test_calc.py"],
                source_files=["calc.py"],
                tier=2,
                tier_name="structural",
                scope="diff",
            )
            err_buf = io.StringIO()
            with (
                patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=mock_resolved),
                patch("harness.mutation.probe_safety.run_targeted_test_cmd", side_effect=fake_run),
                patch("harness.mutation.micro_probe.run_targeted_test_cmd", side_effect=fake_run),
                patch.object(sys, "argv", ["agyis", "test", "--mutation"]),
                patch("sys.stderr", err_buf),
            ):
                res = run_micro_mutation(
                    target_diff=diff,
                    config=MutationConfig(repo_root=root, max_mutants_total=2),
                )

            self.assertEqual(res.exit_code, 0)
            self.assertGreaterEqual(len(observed_envs), 2)
            for env in observed_envs:
                self.assertEqual(env.get("PYTHONDONTWRITEBYTECODE"), "1")
            stderr_text = err_buf.getvalue()
            self.assertIn("[1/", stderr_text)
            self.assertIn("calc.py:2 (", stderr_text)

            # --json suppresses stderr progress and produces clean JSON stdout
            observed_envs.clear()
            err_json = io.StringIO()
            with (
                patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=mock_resolved),
                patch("harness.mutation.probe_safety.run_targeted_test_cmd", side_effect=fake_run),
                patch("harness.mutation.micro_probe.run_targeted_test_cmd", side_effect=fake_run),
                patch.object(sys, "argv", ["agyis", "test", "--mutation", "--json"]),
                patch("sys.stderr", err_json),
            ):
                res_json = run_micro_mutation(
                    target_diff=diff,
                    config=MutationConfig(repo_root=root, max_mutants_total=2),
                )
            self.assertEqual(res_json.exit_code, 0)
            self.assertEqual(err_json.getvalue(), "")

            # End-to-end cmd_test --json stdout remains valid JSON
            parser = build_parser()
            args = parser.parse_args(["test", "--mutation", "--dry-run", "--json"])
            out_buf = io.StringIO()
            err_cli = io.StringIO()
            with (
                patch("harness.commands.test._record_verification_all"),
                patch("harness.mutation.micro_probe.run_micro_mutation", return_value=res_json),
                patch("sys.stdout", out_buf),
                patch("sys.stderr", err_cli),
            ):
                rc = cmd_test(args)
            self.assertEqual(rc, 0)
            self.assertEqual(err_cli.getvalue(), "")
            payload = json.loads(out_buf.getvalue())
            self.assertTrue(payload["passed"])


class TestSourceTestNamedModulesAndSteps(unittest.TestCase):
    """Verify source modules named `test_*.py` are not misclassified as tests and `micro_probe_steps` resolves directly."""

    def test_source_package_test_named_modules_not_treated_as_tests(self) -> None:
        for src_path in (
            "harness/commands/test_runners.py",
            "harness/harmonize/test_probes.py",
            "harness/harmonize/test_runner.py",
            "src/pkg/test_helper.py",
            "pipeline/test_utils.py",
        ):
            self.assertFalse(is_test_file_path(src_path), src_path)
            self.assertFalse(is_test_file(src_path), src_path)

        for test_path in (
            ".agents/commands/tests/test_capture.py",
            "tests/test_foo.py",
            "test_foo.py",
            "src/foo_test.py",
            "src/Button.test.tsx",
            "pkg/server_test.go",
            "src/parser_test.rs",
        ):
            self.assertTrue(is_test_file(test_path), test_path)
            if not test_path.endswith(("_test.go", "_test.rs")):
                self.assertTrue(is_test_file_path(test_path), test_path)

    def test_resolve_affected_tests_for_test_named_harness_modules_and_steps(self) -> None:
        repo = Path(__file__).resolve().parents[2]
        for mod in (
            "harness/harmonize/test_probes.py",
            "harness/harmonize/test_runner.py",
        ):
            resolved = resolve_affected_tests(repo, [mod], mode="diff")
            self.assertEqual(resolved.tier, 2)
            self.assertNotIn("harness/", resolved.runner_cmd)
            self.assertTrue(
                any(
                    t in resolved.test_files
                    for t in (
                        "tests/delivery/test_harmonize.py",
                        "tests/delivery/test_harmonize_test.py",
                        "tests/cli/test_mutation_scoping.py",
                    )
                ),
                f"Unexpected test_files for {mod}: {resolved.test_files}",
            )

        steps_res = resolve_affected_tests(repo, ["harness/mutation/micro_probe_steps.py"], mode="diff")
        self.assertEqual(steps_res.tier, 2)
        self.assertIn("tests/cli/test_mutation_scoping.py", steps_res.test_files)

    def test_plan_all_mutants_and_apply_sampling_dry_run_skips_excluded_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "package.json").write_text(json.dumps({"name": "root"}), encoding="utf-8")
            (root / "website").mkdir()
            (root / "website" / "package.json").write_text(json.dumps({"name": "website"}), encoding="utf-8")
            (root / "website" / "app.ts").write_text("export const ok = true;\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "calc.py").write_text("def add(x):\n    return x + 1\n", encoding="utf-8")

            by_file = {
                "website/app.ts": [MutationCandidate("website/app.ts", 1, "export const ok = true;")],
                "src/types.d.ts": [MutationCandidate("src/types.d.ts", 1, "export const x = true;")],
                "src/calc.py": [MutationCandidate("src/calc.py", 2, "    return x + 1")],
            }
            planned, suppressed = plan_all_mutants(
                by_file=by_file,
                repo_root=root,
                scope="working_tree",
                allowed_ops=CANONICAL_OPERATORS,
                cfg=MutationConfig(repo_root=root, dry_run=True),
                reconcile_fn=lambda c, _lines, _staged: c,
            )
            self.assertEqual(suppressed, 0)
            self.assertTrue(planned)
            self.assertTrue(all(rel == "src/calc.py" for rel, _, _, _ in planned))

            selected, by_f, sel_f, gen_count, sampled, dry_res = apply_sampling_and_dry_run(
                planned,
                MutationConfig(repo_root=root, dry_run=True),
                scope="working_tree",
                diff_hash="abc",
                file_hashes={"src/calc.py": "def"},
                scoped_files=["src/calc.py"],
                suppressed_by_pragma=0,
            )
            self.assertIsNotNone(dry_res)
            self.assertEqual(dry_res.exit_code, 0)
            self.assertEqual(gen_count, len(selected))
            self.assertFalse(sampled)
            self.assertIn("src/calc.py", by_f)
            self.assertIn("src/calc.py", sel_f)


if __name__ == "__main__":
    unittest.main()
