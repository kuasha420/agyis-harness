#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Issue #180: non-onboarded mutation gating, build bundle exclusion, and slow-suite guardrail."""

from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.cli import build_parser
from harness.commands.test import _build_delegated_test_cmd, cmd_test
from harness.commands.test_runners import run_mutation_step
from harness.discovery import ResolvedTests
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.hooks.fence_gates_steps import (
    _check_diff_or_push_mutation,
    _check_staged_commit_mutation,
    is_repo_onboarded_for_mutation,
)
from harness.mutation.cli_flags import register_mutation_test_flags
from harness.mutation.micro_probe import (
    SLOW_BASELINE_THRESHOLD_SEC,
    MutationResult,
    _apply_slow_suite_guardrail,
    _prepare_mutant_env,
    run_micro_mutation,
)
from harness.mutation.probe_operators import FunctionMutant, MutationConfig
from harness.mutation.probe_safety import (
    MAX_MUTABLE_LINE_LENGTH,
    extract_diff_mutation_candidates,
    is_generated_build_artifact,
    iter_repo_onboarding_roots,
    parse_diff_lines,
    resolve_primary_git_worktree_root,
)
from tests.helpers.git import init_git_repo
from tests._ci_timing import ci_budget

REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_repo_with_app(repo: Path) -> Path:
    init_git_repo(repo, user_name="Test User", user_email="test@example.com", disable_gpgsign=True)
    app = repo / "app.py"
    app.write_text("def check(x):\n    return x > 0\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)
    return app


class TestNonOnboardedRepoMutationGating(unittest.TestCase):
    """Verify strict micro-mutation gating skips non-onboarded repos while keeping native test verification."""

    def test_is_repo_onboarded_for_mutation_markers_env_and_subdirs(self) -> None:
        self.assertTrue(is_repo_onboarded_for_mutation(REPO_ROOT))

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "external_repo"
            repo.mkdir()
            _init_repo_with_app(repo)
            sub = repo / "packages" / "api"
            sub.mkdir(parents=True)

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AGYIS_FORCE_MUTATION_GATE", None)
                self.assertFalse(is_repo_onboarded_for_mutation(repo))
                self.assertFalse(is_repo_onboarded_for_mutation(sub))

                for val in ("1", "true", "yes", "YES"):
                    with patch.dict(os.environ, {"AGYIS_FORCE_MUTATION_GATE": val}):
                        self.assertTrue(is_repo_onboarded_for_mutation(repo), val)
                with patch.dict(os.environ, {"AGYIS_FORCE_MUTATION_GATE": "0"}):
                    self.assertFalse(is_repo_onboarded_for_mutation(repo))

                for marker in ("config.json", "test_manifest.json", "policy.toml"):
                    marker_path = repo / ".agyis" / marker
                    marker_path.parent.mkdir(parents=True, exist_ok=True)
                    marker_path.write_text("{}\n", encoding="utf-8")
                    self.assertTrue(is_repo_onboarded_for_mutation(repo), marker)
                    self.assertTrue(is_repo_onboarded_for_mutation(sub), marker)
                    marker_path.unlink()

                self.assertFalse(is_repo_onboarded_for_mutation(sub))
                (sub / ".agyis").mkdir(parents=True, exist_ok=True)
                (sub / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
                self.assertTrue(is_repo_onboarded_for_mutation(sub))
                nested_leaf = sub / "src" / "handlers"
                nested_leaf.mkdir(parents=True)
                self.assertTrue(is_repo_onboarded_for_mutation(nested_leaf))

    def test_linked_git_worktree_inherits_primary_repo_onboarding_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            primary = Path(td) / "primary_repo"
            wt_dir = Path(td) / "linked_wt"
            state_dir = Path(td) / "state"
            primary.mkdir()
            state_dir.mkdir()
            _init_repo_with_app(primary)

            subprocess.run(
                ["git", "worktree", "add", "-b", "feat/wt-test", str(wt_dir)],
                cwd=str(primary),
                check=True,
                capture_output=True,
            )
            self.assertTrue((wt_dir / ".git").is_file())
            self.assertEqual(resolve_primary_git_worktree_root(wt_dir), primary.resolve())
            self.assertIsNone(resolve_primary_git_worktree_root(primary))

            # Dangling or self-referential .git pointer files must return None
            dangling_wt = Path(td) / "dangling_wt"
            dangling_wt.mkdir()
            (dangling_wt / ".git").write_text(f"gitdir: {Path(td) / 'missing_repo' / '.git' / 'worktrees' / 'x'}\n", encoding="utf-8")
            self.assertIsNone(resolve_primary_git_worktree_root(dangling_wt))
            self_wt = Path(td) / "self_wt"
            self_wt.mkdir()
            (self_wt / ".git").write_text(f"gitdir: {self_wt / '.git'}\n", encoding="utf-8")
            self.assertIsNone(resolve_primary_git_worktree_root(self_wt))

            wt_sub = wt_dir / "pkg" / "sub"
            wt_sub.mkdir(parents=True)
            wt_app = wt_dir / "app.py"
            wt_app.write_text("def check(x):\n    return x >= 5\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=str(wt_dir), check=True, capture_output=True)

            verified_state = {
                "conversation_id": "wt-cid",
                "code_dirty": False,
                "session_modified_files": ["app.py"],
                "verified_tier": "full",
                "mutation_verified": False,
            }

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AGYIS_FORCE_MUTATION_GATE", None)
                os.environ.pop("AGYIS_NO_MUTATION", None)
                os.environ.pop("AGYIS_FENCE_BYPASS", None)

                # Non-onboarded primary repo -> linked worktree also skips mutation gating
                self.assertFalse(is_repo_onboarded_for_mutation(wt_dir))
                self.assertFalse(is_repo_onboarded_for_mutation(wt_sub))
                with patch("sys.stderr", io.StringIO()):
                    allow_unonboarded = evaluate_commit_gate(
                        state=dict(verified_state),
                        effective_cwd=wt_dir,
                        cmd="git commit -m 'feat: wt unonboarded'",
                        state_dir=state_dir,
                    )
                self.assertIsNone(allow_unonboarded)

                # Onboard primary repo (.agyis/ absent in linked worktree, present in primary root)
                (primary / ".agyis").mkdir(parents=True, exist_ok=True)
                (primary / ".agyis" / "test_manifest.json").write_text("{}\n", encoding="utf-8")
                self.assertFalse((wt_dir / ".agyis").exists())
                self.assertTrue(is_repo_onboarded_for_mutation(wt_dir))
                self.assertTrue(is_repo_onboarded_for_mutation(wt_sub))
                self.assertIn(primary.resolve(), iter_repo_onboarding_roots(wt_sub))

                # Linked worktree now enforces mutation gating on staged commits
                deny_onboarded = evaluate_commit_gate(
                    state=dict(verified_state),
                    effective_cwd=wt_dir,
                    cmd="git commit -m 'feat: wt onboarded'",
                    state_dir=state_dir,
                )
                self.assertIsNotNone(deny_onboarded)
                self.assertEqual(deny_onboarded["decision"], "deny")
                self.assertIn("agyis test --mutation --staged", deny_onboarded["reason"])

                # Slow-suite guardrail runs even when primary repo has .agyis/test_manifest.json (Horizon 1C)
                planned_stub = [
                    ("app.py", wt_app, "", FunctionMutant("", "condition_inversion", i + 1, "", f"f{i}"))
                    for i in range(6)
                ]
                err_wt = io.StringIO()
                with patch("sys.stderr", err_wt):
                    kept_wt, did_scale_wt = _apply_slow_suite_guardrail(
                        planned_stub, 0, 0, 25.0, wt_sub, MutationConfig(repo_root=wt_sub), True
                    )
                self.assertTrue(did_scale_wt)
                self.assertEqual(len(kept_wt), 3)
                self.assertIn("Slow baseline detected", err_wt.getvalue())

    def test_non_onboarded_repo_skips_mutation_but_still_requires_native_tests(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "external_repo"
            state_dir = Path(td) / "state"
            repo.mkdir()
            state_dir.mkdir()
            app = _init_repo_with_app(repo)

            app.write_text("def check(x):\n    return x >= 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=str(repo), check=True, capture_output=True)

            base_state = {
                "conversation_id": "ext-cid",
                "code_dirty": False,
                "session_modified_files": ["app.py"],
                "verified_tier": "affected",
                "mutation_verified": False,
            }
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AGYIS_FORCE_MUTATION_GATE", None)
                os.environ.pop("AGYIS_NO_MUTATION", None)
                os.environ.pop("AGYIS_FENCE_BYPASS", None)

                # Horizon 1C: non-onboarded repo accepts recent exit-0 affected run with advisory
                err_affected = io.StringIO()
                with patch("sys.stderr", err_affected):
                    allow_affected = evaluate_commit_gate(
                        state=dict(base_state),
                        effective_cwd=repo,
                        cmd="git commit -m 'feat: external change'",
                        state_dir=state_dir,
                    )
                self.assertIsNone(allow_affected)
                self.assertIn("non-onboarded repo", err_affected.getvalue())

                # No test verification at all (None/spec) STILL blocks even when not onboarded
                untested_state = dict(base_state, verified_tier=None)
                deny_untested = evaluate_commit_gate(
                    state=untested_state,
                    effective_cwd=repo,
                    cmd="git commit -m 'feat: external change'",
                    state_dir=state_dir,
                )
                self.assertIsNotNone(deny_untested)
                self.assertEqual(deny_untested["decision"], "deny")
                self.assertIn("Recovery:", deny_untested["reason"])

                # Once pkg/full tests pass, non-onboarded repo skips staged mutation gate with stderr note
                verified_state = dict(base_state, verified_tier="full")
                err_staged = io.StringIO()
                with patch("sys.stderr", err_staged):
                    allow_commit = evaluate_commit_gate(
                        state=dict(verified_state),
                        effective_cwd=repo,
                        cmd="git commit -m 'feat: external change'",
                        state_dir=state_dir,
                    )
                self.assertIsNone(allow_commit)
                self.assertIn("Skipping micro-mutation gate: repository not onboarded", err_staged.getvalue())

                # Direct helper contracts for staged commit and diff/push paths
                err_direct = io.StringIO()
                with patch("sys.stderr", err_direct):
                    has_staged, staged_deny = _check_staged_commit_mutation(repo, dict(verified_state), state_dir)
                    push_deny = _check_diff_or_push_mutation(dict(verified_state), repo, repo, is_push_or_pr=True)
                    all_deny = _check_diff_or_push_mutation(dict(verified_state), repo, repo, is_push_or_pr=False)
                self.assertEqual((has_staged, staged_deny), (True, None))
                self.assertIsNone(push_deny)
                self.assertIsNone(all_deny)
                self.assertIn(".agyis/ absent", err_direct.getvalue())

                # AGYIS_FORCE_MUTATION_GATE=1 enforces mutation gate on non-onboarded repo
                with patch.dict(os.environ, {"AGYIS_FORCE_MUTATION_GATE": "1"}):
                    forced_commit = evaluate_commit_gate(
                        state=dict(verified_state),
                        effective_cwd=repo,
                        cmd="git commit -m 'feat: forced'",
                        state_dir=state_dir,
                    )
                    forced_push = evaluate_commit_gate(
                        state=dict(verified_state),
                        effective_cwd=repo,
                        cmd="git push origin main",
                        state_dir=state_dir,
                    )
                self.assertIsNotNone(forced_commit)
                self.assertEqual(forced_commit["decision"], "deny")
                self.assertIsNotNone(forced_push)
                self.assertEqual(forced_push["decision"], "deny")

                # Onboarding with .agyis/test_manifest.json activates mutation enforcement
                (repo / ".agyis").mkdir(parents=True, exist_ok=True)
                (repo / ".agyis" / "test_manifest.json").write_text("{}\n", encoding="utf-8")
                onboarded_deny = evaluate_commit_gate(
                    state=dict(verified_state),
                    effective_cwd=repo,
                    cmd="git commit -m 'feat: onboarded'",
                    state_dir=state_dir,
                )
                self.assertIsNotNone(onboarded_deny)
                self.assertEqual(onboarded_deny["decision"], "deny")
                self.assertIn("agyis test --mutation --staged", onboarded_deny["reason"])


class TestBuildArtifactExclusionAndDiffPerformance(unittest.TestCase):
    """Verify generated build artifact filtering, ultra-long line skipping, and O(1) header short-circuiting."""

    def test_is_generated_build_artifact_directories_and_bundle_suffixes(self) -> None:
        excluded = (
            "dist/server.cjs",
            "dist/index.js",
            "packages/web/DIST/main.ts",
            "build/output.js",
            "apps\\web\\Build\\bundle.js",
            "out/server.js",
            ".next/static/chunks/page.js",
            ".nuxt/dist/server.mjs",
            ".output/public/app.js",
            ".svelte-kit/output/client.js",
            "coverage/lcov-report/prettify.js",
            "node_modules/pkg/index.js",
            "target/debug/main.rs",
            "src/vendor.min.js",
            "src/vendor.min.mjs",
            "src/vendor.min.cjs",
            "src/app.bundle.js",
            "src/app.bundle.mjs",
            "src/app.bundle.cjs",
            "src/123.chunk.js",
            "scripts/server.cjs",
        )
        for path in excluded:
            self.assertTrue(is_generated_build_artifact(path), f"Expected excluded: {path}")

        allowed = (
            "",
            "src/index.ts",
            "src/dist.py",
            "src/distribution/calc.py",
            "src/builder.ts",
            "src/output_helper.go",
            "src/target.rs",
            "lib/coverage_report.py",
            "harness/mutation/probe_safety.py",
        )
        for path in allowed:
            self.assertFalse(is_generated_build_artifact(path), f"Expected allowed: {path}")

    def test_extract_candidates_skips_bundles_long_lines_and_handles_2mb_diff_fast(self) -> None:
        boundary_line = "export const ok = " + ("x" * (MAX_MUTABLE_LINE_LENGTH - 19)) + ";"
        self.assertEqual(len(boundary_line), MAX_MUTABLE_LINE_LENGTH)
        long_line = boundary_line + "1"
        self.assertEqual(len(long_line), MAX_MUTABLE_LINE_LENGTH + 1)
        ok_line = "export const valid = count > 0;"

        diff_small = (
            "diff --git a/dist/server.js b/dist/server.js\n"
            "--- a/dist/server.js\n"
            "+++ b/dist/server.js\n"
            "@@ -1,0 +1,2 @@\n"
            "+export const bundled = a > b;\n"
            "+if (ready === true) { run(); }\n"
            "diff --git a/src/app.min.js b/src/app.min.js\n"
            "--- a/src/app.min.js\n"
            "+++ b/src/app.min.js\n"
            "@@ -1,0 +1,1 @@\n"
            "+var a = x > 1;\n"
            "diff --git a/src/header_only.py b/src/header_only.py\n"
            "+stray_line_before_hunk = 1\n"
            "diff --git a/src/logic.ts b/src/logic.ts\n"
            "--- a/src/logic.ts\n"
            "+++ b/src/logic.ts\n"
            "@@ -1,0 +1,3 @@\n"
            f"+{long_line}\n"
            f"+{boundary_line}\n"
            f"+{ok_line}\n"
        )
        cands = extract_diff_mutation_candidates(diff_small)
        self.assertEqual(len(cands), 2)
        self.assertEqual([(c.file_path, c.line_number) for c in cands], [("src/logic.ts", 2), ("src/logic.ts", 3)])
        self.assertEqual(cands[0].content, boundary_line)
        self.assertEqual(cands[1].content, ok_line)

        # parse_diff_lines remains unfiltered for general diff line tracking
        parsed = parse_diff_lines(diff_small)
        self.assertIn("dist/server.js", parsed)
        self.assertEqual(parsed["dist/server.js"], {1, 2})

        # 2+ MB / 50,000-line dist/server.cjs bundle skipped in sub-second O(1) header pass
        bundle_lines = ["+const x = a > b && c === d; // padded bundle line 0123456789abcdef"] * 50_000
        huge_diff = "\n".join([
            "diff --git a/dist/server.cjs b/dist/server.cjs",
            "--- a/dist/server.cjs",
            "+++ b/dist/server.cjs",
            "@@ -1,0 +1,50000 @@",
            *bundle_lines,
            "diff --git a/src/real.py b/src/real.py",
            "--- a/src/real.py",
            "+++ b/src/real.py",
            "@@ -1,0 +1,1 @@",
            "+    return value > 0",
        ])
        self.assertGreater(len(huge_diff), 2_000_000)

        t0 = time.perf_counter()
        huge_cands = extract_diff_mutation_candidates(huge_diff)
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(huge_cands), 1)
        self.assertEqual(huge_cands[0].file_path, "src/real.py")
        self.assertLess(elapsed, ci_budget(0.5), f"2MB bundle diff scan took {elapsed:.3f}s")


class TestSlowMonolithicSuiteGuardrail(unittest.TestCase):
    """Verify --max-mutants explicit tracking and >10s baseline auto-scaling guardrail."""

    def _build_multi_mutant_repo(self, root: Path) -> str:
        src = root / "calc.py"
        lines = []
        for idx in range(6):
            lines.append(f"def fn_{idx}(x):")
            lines.append(f"    return x > {idx}")
        src.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return (
            "diff --git a/calc.py b/calc.py\n"
            "--- a/calc.py\n"
            "+++ b/calc.py\n"
            f"@@ -1,0 +1,{len(lines)} @@\n"
            + "\n".join(f"+{line}" for line in lines)
            + "\n"
        )

    def test_cli_flags_track_explicit_max_mutants_and_delegate_cleanly(self) -> None:
        self.assertFalse(MutationConfig().max_mutants_explicit)
        raw_parser = argparse.ArgumentParser()
        register_mutation_test_flags(raw_parser)
        self.assertIsNone(raw_parser.parse_args([]).max_mutants)
        self.assertEqual(raw_parser.parse_args(["--max-mutants", "7"]).max_mutants, 7)

        parser = build_parser()
        default_args = parser.parse_args(["test", "--mutation"])
        self.assertIsNone(default_args.max_mutants)
        self.assertNotIn("--max-mutants", _build_delegated_test_cmd("python3", default_args))

        explicit_args = parser.parse_args(["test", "--mutation", "--max-mutants", "12"])
        self.assertEqual(explicit_args.max_mutants, 12)
        delegated = _build_delegated_test_cmd("python3", explicit_args)
        self.assertIn("--max-mutants", delegated)
        self.assertIn("12", delegated)

        captured_configs: list[MutationConfig] = []

        def _fake_run_micro_mutation(files=None, config=None, **_kwargs):
            captured_configs.append(config)
            return MutationResult(total_mutants=0, killed_mutants=0, survived_mutants=[], exit_code=0)

        with tempfile.TemporaryDirectory() as td:
            old_cwd = Path.cwd()
            try:
                os.chdir(td)
                with (
                    patch("harness.commands.test._record_verification_all"),
                    patch("harness.mutation.micro_probe.run_micro_mutation", side_effect=_fake_run_micro_mutation),
                    patch("sys.stdout", io.StringIO()),
                ):
                    cmd_test(default_args)
                    cmd_test(explicit_args)
                    cmd_test(parser.parse_args(["test", "--mutation", "--max-mutants", "20"]))
            finally:
                os.chdir(old_cwd)

        self.assertEqual(len(captured_configs), 3)
        self.assertEqual(captured_configs[0].max_mutants_total, 10)
        self.assertFalse(captured_configs[0].max_mutants_explicit)
        self.assertEqual(captured_configs[1].max_mutants_total, 12)
        self.assertTrue(captured_configs[1].max_mutants_explicit)
        self.assertEqual(captured_configs[2].max_mutants_total, 20)
        self.assertTrue(captured_configs[2].max_mutants_explicit)

        # Direct run_mutation_step clamp check (--max-mutants 0 clamps to 1 and stays explicit)
        zero_args = parser.parse_args(["test", "--mutation", "--max-mutants", "0"])
        captured_configs.clear()
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("harness.commands.test._record_verification_all"),
                patch("harness.mutation.micro_probe.run_micro_mutation", side_effect=_fake_run_micro_mutation),
                patch("sys.stdout", io.StringIO()),
            ):
                rc_zero = run_mutation_step(Path(td), zero_args, False, sys.modules["harness.commands.test"])
        self.assertEqual(rc_zero, 0)
        self.assertEqual(captured_configs[0].max_mutants_total, 1)
        self.assertTrue(captured_configs[0].max_mutants_explicit)

        # Verify run_diff_affected_step defaults dry_run=False when attribute is omitted
        import types
        from harness.commands.test_runners import run_diff_affected_step

        captured_dry: list[bool] = []
        fake_res = ResolvedTests(
            runner_cmd="pytest tests/test_calc.py",
            test_files=["tests/test_calc.py"],
            source_files=["calc.py"],
            tier=2,
            tier_name="structural",
            scope="diff",
        )
        fake_test_mod = types.SimpleNamespace(
            resolve_affected_tests=lambda **_kw: fake_res,
            _run_guarded_shell_runner=lambda **kw: (captured_dry.append(bool(kw.get("dry_run"))), 0)[1],
            theme=types.SimpleNamespace(badge=lambda _lvl, msg: msg),
        )
        with tempfile.TemporaryDirectory() as td:
            rc_diff = run_diff_affected_step(Path(td), argparse.Namespace(), False, False, fake_test_mod)
        self.assertEqual(rc_diff, 0)
        self.assertEqual(captured_dry, [False])

    def test_slow_baseline_autoscales_unconfigured_repo_and_respects_overrides(self) -> None:
        self.assertEqual(SLOW_BASELINE_THRESHOLD_SEC, 10.0)
        mock_resolved = ResolvedTests(
            runner_cmd="pytest tests/test_calc.py",
            test_files=["tests/test_calc.py"],
            source_files=["calc.py"],
            tier=3,
            tier_name="fallback",
            scope="diff",
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            diff_text = self._build_multi_mutant_repo(root)

            # Verify _prepare_mutant_env injects repo_root into PYTHONPATH only when absent
            with patch.dict(os.environ, {"PYTHONPATH": "/existing/lib"}, clear=False):
                _, _, env_added = _prepare_mutant_env(root, mock_resolved)
                self.assertEqual(env_added["PYTHONPATH"], f"{root}:/existing/lib")
            with patch.dict(os.environ, {"PYTHONPATH": f"{root}:/existing/lib"}, clear=False):
                _, _, env_kept = _prepare_mutant_env(root, mock_resolved)
                self.assertEqual(env_kept["PYTHONPATH"], f"{root}:/existing/lib")

            def _run_with_baseline(
                elapsed_sec: float,
                cfg: MutationConfig,
                *,
                argv: list[str] | None = None,
            ) -> tuple[MutationResult, str]:
                err_buf = io.StringIO()

                def _fake_baseline(cache, clean_cmd, guarded_env, exec_cwd, timeout_sec):
                    key = f"{exec_cwd.resolve()}\0{clean_cmd}"
                    outcome = (True, "", elapsed_sec)
                    cache[key] = outcome
                    return outcome

                def _fake_mutant(cmd, env, cwd, timeout):
                    return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")

                with (
                    patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=mock_resolved),
                    patch("harness.mutation.micro_probe.check_baseline_timed", side_effect=_fake_baseline),
                    patch("harness.mutation.micro_probe.run_targeted_test_cmd", side_effect=_fake_mutant),
                    patch.object(sys, "argv", argv or ["agyis", "test", "--mutation"]),
                    patch("sys.stderr", err_buf),
                ):
                    res = run_micro_mutation(target_diff=diff_text, config=cfg)
                return res, err_buf.getvalue()

            # 1. Slow baseline (25s) without test_manifest.json auto-scales 6 -> 3 mutants
            res_25, err_25 = _run_with_baseline(
                25.0, MutationConfig(repo_root=root, max_mutants_total=6, max_mutants_explicit=False)
            )
            self.assertEqual(res_25.exit_code, 0)
            self.assertEqual(res_25.total_mutants, 3)
            self.assertEqual(res_25.killed_mutants, 3)
            self.assertTrue(res_25.sampled)
            self.assertIn("25.0s", err_25)
            self.assertIn("Auto-scaled", err_25)
            self.assertIn("--max-mutants", err_25)
            self.assertIn("/onboard", err_25)

            # 2. Very slow baselines scale down proportionally: 70s -> 2, 95s -> 1, 250s -> 1
            res_70, _ = _run_with_baseline(
                70.0, MutationConfig(repo_root=root, max_mutants_total=6, max_mutants_explicit=False)
            )
            self.assertEqual(res_70.total_mutants, 2)
            res_95, _ = _run_with_baseline(
                95.0, MutationConfig(repo_root=root, max_mutants_total=6, max_mutants_explicit=False)
            )
            self.assertEqual(res_95.total_mutants, 1)
            # Even with <= 3 mutants initially (3 mutants), 95s baseline scales down 3 -> 1
            res_95_three, err_95_three = _run_with_baseline(
                95.0, MutationConfig(repo_root=root, max_mutants_total=3, max_mutants_explicit=False)
            )
            self.assertEqual(res_95_three.total_mutants, 1)
            self.assertTrue(res_95_three.sampled)
            self.assertIn("from 3 to 1 mutants", err_95_three)
            res_250, _ = _run_with_baseline(
                250.0, MutationConfig(repo_root=root, max_mutants_total=6, max_mutants_explicit=False)
            )
            self.assertEqual(res_250.total_mutants, 1)

            # Consistent unit logging when already_executed > 0 (e.g., 1 prior executed + 5 remaining = 6 -> 3)
            planned_six = [
                ("calc.py", root / "calc.py", "", FunctionMutant("", "condition_inversion", i + 1, "", f"fn_{i}"))
                for i in range(6)
            ]
            err_offset = io.StringIO()
            with patch("sys.stderr", err_offset):
                scaled_offset, did_offset = _apply_slow_suite_guardrail(
                    planned_six, idx=1, already_executed=1, base_elapsed=25.0,
                    repo_root=root, cfg=MutationConfig(repo_root=root), emit_progress=True,
                )
            self.assertTrue(did_offset)
            self.assertEqual(len(scaled_offset), 3)
            self.assertIn("from 6 to 3 mutants", err_offset.getvalue())

            # 3. Explicit --max-mutants warns about slow baseline but does NOT auto-scale
            res_explicit, err_explicit = _run_with_baseline(
                25.0, MutationConfig(repo_root=root, max_mutants_total=6, max_mutants_explicit=True)
            )
            self.assertEqual(res_explicit.total_mutants, 6)
            self.assertIn("Slow baseline detected", err_explicit)
            self.assertNotIn("Auto-scaled", err_explicit)

            # 4. strict_cap=True warns but does NOT auto-scale
            res_strict, err_strict = _run_with_baseline(
                25.0, MutationConfig(repo_root=root, max_mutants_total=20, strict_cap=True)
            )
            self.assertEqual(res_strict.total_mutants, 18)
            self.assertFalse(res_strict.sampled)
            self.assertIn("Slow baseline detected", err_strict)
            self.assertNotIn("Auto-scaled", err_strict)

            # 5. json_output=True still auto-scales silently without stderr output
            res_json, err_json = _run_with_baseline(
                25.0, MutationConfig(repo_root=root, max_mutants_total=6, json_output=True)
            )
            self.assertEqual(res_json.total_mutants, 3)
            self.assertTrue(res_json.sampled)
            self.assertEqual(err_json, "")

            # 6. Fast baseline (<= 10.0s) does not warn or auto-scale
            res_fast, err_fast = _run_with_baseline(
                10.0, MutationConfig(repo_root=root, max_mutants_total=20)
            )
            self.assertEqual(res_fast.total_mutants, 18)
            self.assertFalse(res_fast.sampled)
            self.assertNotIn("Slow baseline", err_fast)

            # 7. Horizon 1C: .agyis/test_manifest.json no longer bypasses the slow-suite guardrail
            (root / ".agyis").mkdir(parents=True, exist_ok=True)
            (root / ".agyis" / "test_manifest.json").write_text("{}\n", encoding="utf-8")
            res_manifest, err_manifest = _run_with_baseline(
                25.0, MutationConfig(repo_root=root, max_mutants_total=20)
            )
            self.assertEqual(res_manifest.total_mutants, 3)
            self.assertTrue(res_manifest.sampled)
            self.assertIn("Slow baseline", err_manifest)


if __name__ == "__main__":
    unittest.main()
