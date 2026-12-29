# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for v1.2.11 (#159 sub-package discovery, #160 mutation timeouts)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.commands.test import _build_delegated_test_cmd
from harness.discovery import resolve_affected_tests
from harness.discovery_manifest import guard_package_manager_cmd
from harness.discovery_py_imports import build_unittest_cmd
from harness.discovery_subpkg import (
    build_js_file_runner_cmd,
    find_owning_node_package,
    find_python_src_subpkg_tests,
    resolve_nested_node_package_manager,
    resolve_python_test_cmd,
)
from harness.mutation.probe_diff import _resolve_probe_target
from harness.hooks.fence_classifiers import is_test_command
from harness.mutation.cli_flags import register_mutation_test_flags
from harness.mutation.micro_probe import (
    MutationConfig,
    run_micro_mutation,
    run_micro_mutation_probe,
)
from harness.mutation.probe_operators import (
    DEFAULT_BASELINE_TIMEOUT_SEC,
    MIN_AUTO_MUTANT_TIMEOUT_SEC,
    check_baseline_timed,
    inject_mutation_failfast,
    resolve_exec_cwd,
    resolve_mutation_timeouts,
)
from tests.helpers.git import init_git_repo


class TestNestedNodeSubpkgDiscovery(unittest.TestCase):
    """Verify nested Node sub-package resolution and multi-package chaining (#159)."""

    def test_single_nested_node_pkg_returns_cwd_and_rel_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pnpm-workspace.yaml").write_text("packages:\n  - web\n", encoding="utf-8")
            web = root / "web"
            (web / "src").mkdir(parents=True)
            (web / "package.json").write_text(
                json.dumps({"name": "@acme/web", "devDependencies": {"vitest": "^2.0.0"}}),
                encoding="utf-8",
            )
            (web / "src" / "math.ts").write_text("export const add = (a: number, b: number) => a + b;\n", encoding="utf-8")
            (web / "src" / "math.test.ts").write_text("import { add } from './math';\n", encoding="utf-8")

            res = resolve_affected_tests(repo_root=root, modified_files=["web/src/math.ts"], mode="diff")
            self.assertEqual(res.tier, 2)
            self.assertEqual(res.cwd, "web")
            self.assertEqual(res.package, "@acme/web")
            self.assertIn("src/math.test.ts", res.runner_cmd)
            self.assertTrue(res.runner_cmd.startswith("pnpm exec vitest run"))

    def test_nested_pkg_without_test_capability_falls_back_to_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(json.dumps({"name": "root-app"}), encoding="utf-8")
            (root / "package-lock.json").write_text("{}", encoding="utf-8")
            sub = root / "packages" / "shared"
            (sub / "src").mkdir(parents=True)
            (sub / "package.json").write_text(json.dumps({"name": "shared"}), encoding="utf-8")
            (sub / "src" / "util.test.ts").write_text("test('ok', () => {});\n", encoding="utf-8")

            self.assertIsNone(find_owning_node_package(root, "packages/shared/src/util.test.ts"))
            res = resolve_affected_tests(
                repo_root=root,
                modified_files=["packages/shared/src/util.test.ts"],
                mode="diff",
            )
            self.assertIsNone(res.cwd)
            self.assertIn("packages/shared/src/util.test.ts", res.runner_cmd)

    def test_ancestor_package_manager_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(json.dumps({"packageManager": "yarn@4.1.0"}), encoding="utf-8")
            pkg_dir = root / "apps" / "portal"
            pkg_dir.mkdir(parents=True)
            sub_data = {"name": "portal", "scripts": {"test": "jest"}}
            (pkg_dir / "package.json").write_text(json.dumps(sub_data), encoding="utf-8")

            pm = resolve_nested_node_package_manager(root, pkg_dir, sub_data)
            self.assertEqual(pm, "yarn")

    def test_multi_owner_chaining_and_fence_classifier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("web", "admin"):
                pdir = root / name
                (pdir / "src").mkdir(parents=True)
                (pdir / "package.json").write_text(
                    json.dumps({"name": name, "scripts": {"test": "vitest run"}}),
                    encoding="utf-8",
                )
                (pdir / "pnpm-lock.yaml").write_text("", encoding="utf-8")
                (pdir / "src" / "a.test.ts").write_text("", encoding="utf-8")

            res = resolve_affected_tests(
                repo_root=root,
                modified_files=["admin/src/a.test.ts", "web/src/a.test.ts"],
                mode="diff",
            )
            self.assertIsNone(res.cwd)
            self.assertIn("pnpm --dir admin test -- src/a.test.ts", res.runner_cmd)
            self.assertIn("pnpm --dir web test -- src/a.test.ts", res.runner_cmd)
            self.assertIn(" && ", res.runner_cmd)
            self.assertTrue(is_test_command("pnpm --dir web test -- src/a.test.ts"))
            self.assertTrue(is_test_command("yarn --cwd web test"))
            self.assertTrue(is_test_command("bun --cwd web test"))

    def test_level3_nested_node_fallback_respects_local_lockfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web = root / "web"
            (web / "src").mkdir(parents=True)
            (web / "package.json").write_text(
                json.dumps({"name": "web-client", "scripts": {"test": "vitest run"}}),
                encoding="utf-8",
            )
            (web / "package-lock.json").write_text("{}", encoding="utf-8")
            (web / "src" / "index.ts").write_text("export const x = 1;\n", encoding="utf-8")

            res = resolve_affected_tests(repo_root=root, modified_files=["web/src/index.ts"], mode="diff")
            self.assertEqual(res.tier, 3)
            self.assertEqual(res.cwd, "web")
            self.assertEqual(res.package, "web-client")
            self.assertEqual(res.runner_cmd, "npm test")

    def test_build_js_file_runner_bun_and_vitest_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(
                json.dumps({"scripts": {"test": "vitest"}}),
                encoding="utf-8",
            )
            guarded = guard_package_manager_cmd("npm test", cwd=root)
            self.assertEqual(guarded, "npm test -- --run")

            with self.subTest("non_watch_python_wrapper"):
                for script in (
                    "python3 -m harness.cli test",
                    "pytest -q",
                    "python -m unittest",
                    "./agyis test",
                    "cargo test",
                    "go test ./...",
                    "make test",
                ):
                    (root / "package.json").write_text(
                        json.dumps({"scripts": {"test": script}}),
                        encoding="utf-8",
                    )
                    self.assertEqual(guard_package_manager_cmd("npm test", cwd=root), "npm test")

            bun_cmd = build_js_file_runner_cmd(root, "a.test.ts", {"scripts": {"test": "vitest"}}, pm="bun")
            self.assertEqual(bun_cmd, "bun run test -- a.test.ts")
            bun_native = build_js_file_runner_cmd(root, "a.test.ts", {"scripts": {"test": "bun test"}}, pm="bun")
            self.assertEqual(bun_native, "bun test a.test.ts")


class TestPythonSrcSubpkgDiscovery(unittest.TestCase):
    """Verify Python `src/<pkg>/<subpkg>/<mod>.py` candidate resolution (#159)."""

    def test_exact_stem_preferred_over_subpkg_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
            (root / "src" / "demo" / "auth").mkdir(parents=True)
            (root / "src" / "demo" / "auth" / "tokens.py").write_text("def issue(): return 1\n", encoding="utf-8")
            (root / "tests" / "auth").mkdir(parents=True)
            (root / "tests" / "auth" / "test_tokens.py").write_text("def test_issue(): pass\n", encoding="utf-8")
            (root / "tests" / "test_auth.py").write_text("def test_auth(): pass\n", encoding="utf-8")

            res = resolve_affected_tests(repo_root=root, modified_files=["src/demo/auth/tokens.py"], mode="diff")
            self.assertEqual(res.test_files, ["tests/auth/test_tokens.py"])
            self.assertEqual(res.runner_cmd, "pytest tests/auth/test_tokens.py")

    def test_subpkg_fallback_used_when_no_exact_stem(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "demo" / "billing").mkdir(parents=True)
            (root / "src" / "demo" / "billing" / "invoice.py").write_text("def calc(): return 1\n", encoding="utf-8")
            (root / "tests").mkdir(parents=True)
            (root / "tests" / "test_billing.py").write_text("import unittest\n", encoding="utf-8")

            exact, subpkg = find_python_src_subpkg_tests(root, "src/demo/billing/invoice.py")
            self.assertTrue(any(p.as_posix() == "tests/billing/test_invoice.py" for p in exact))
            self.assertTrue(any(p.as_posix() == "tests/test_billing.py" for p in subpkg))

            res = resolve_affected_tests(repo_root=root, modified_files=["src/demo/billing/invoice.py"], mode="diff")
            self.assertEqual(res.test_files, ["tests/test_billing.py"])
            self.assertEqual(res.runner_cmd, "python3 -m unittest tests/test_billing.py")


class TestMutationTimeoutAndCwd(unittest.TestCase):
    """Verify configurable `--timeout`, auto-scaling, and `cwd` execution (#160)."""

    def test_resolve_mutation_timeouts_autoscaling_and_env(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_MUTATION_TIMEOUT", None)
            base_t, mut_t = resolve_mutation_timeouts(None, baseline_elapsed=0.5)
            self.assertEqual(base_t, DEFAULT_BASELINE_TIMEOUT_SEC)
            self.assertEqual(mut_t, MIN_AUTO_MUTANT_TIMEOUT_SEC)

            base_t2, mut_t2 = resolve_mutation_timeouts(None, baseline_elapsed=5.0)
            self.assertEqual(base_t2, DEFAULT_BASELINE_TIMEOUT_SEC)
            self.assertEqual(mut_t2, 15.0)

        with patch.dict(os.environ, {"AGYIS_MUTATION_TIMEOUT": "12.5"}):
            self.assertEqual(resolve_mutation_timeouts(None, baseline_elapsed=1.0), (12.5, 12.5))
            self.assertEqual(resolve_mutation_timeouts(4.0, baseline_elapsed=1.0), (4.0, 4.0))

        with patch.dict(os.environ, {"AGYIS_MUTATION_TIMEOUT": "-3"}):
            self.assertEqual(
                resolve_mutation_timeouts(None, baseline_elapsed=1.0),
                (DEFAULT_BASELINE_TIMEOUT_SEC, MIN_AUTO_MUTANT_TIMEOUT_SEC),
            )

    def test_resolve_exec_cwd_containment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "web").mkdir()
            self.assertEqual(resolve_exec_cwd(root, "web"), root / "web")
            self.assertEqual(resolve_exec_cwd(root, "../escape"), root)
            self.assertEqual(resolve_exec_cwd(root, "missing"), root)
            self.assertEqual(resolve_exec_cwd(root, None), root)

    def test_check_baseline_timed_caches_and_reports_timeout_tip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cache = {}
            with patch(
                "harness.mutation.probe_safety.run_targeted_test_cmd",
                side_effect=subprocess.TimeoutExpired(cmd="pytest", timeout=2.0),
            ) as mock_run:
                ok, err, _ = check_baseline_timed(cache, "pytest", {}, root, 2.0)
                ok2, err2, _ = check_baseline_timed(cache, "pytest", {}, root, 2.0)
            self.assertFalse(ok)
            self.assertEqual((ok, err), (ok2, err2))
            self.assertIn("--timeout SECONDS", err)
            self.assertEqual(mock_run.call_count, 1)

    def test_invalid_timeout_rejected_with_exit_2(self) -> None:
        for bad in (0.0, -1.5, float("nan")):
            res = run_micro_mutation(
                target_diff="",
                config=MutationConfig(timeout_sec=bad),
            )
            self.assertEqual(res.exit_code, 2)
            self.assertIn("--timeout must be greater than 0", res.error_message)

    def test_cli_flag_and_delegated_forwarding(self) -> None:
        parser = argparse.ArgumentParser()
        register_mutation_test_flags(parser)
        ns = parser.parse_args(["--timeout", "7.5"])
        self.assertEqual(ns.timeout, 7.5)

        cmd = _build_delegated_test_cmd("python3", ns)
        self.assertIn("--timeout", cmd)
        self.assertIn("7.5", cmd)

    def test_run_micro_mutation_uses_resolved_cwd_and_autoscaled_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "web" / "src").mkdir(parents=True)
            src_file = root / "web" / "src" / "calc.py"
            src_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            diff_text = (
                "diff --git a/web/src/calc.py b/web/src/calc.py\n"
                "--- a/web/src/calc.py\n"
                "+++ b/web/src/calc.py\n"
                "@@ -1,2 +1,2 @@\n"
                " def add(a, b):\n"
                "+    return a + b\n"
            )
            observed_calls = []

            def fake_run(cmd, env, cwd, timeout):
                observed_calls.append((cmd, cwd, timeout))
                if len(observed_calls) == 1:
                    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")
                return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")

            mock_resolved = argparse.Namespace(
                is_empty=False,
                runner_cmd="pytest tests/test_calc.py",
                cwd="web",
            )
            with (
                patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=mock_resolved),
                patch("harness.mutation.probe_safety.run_targeted_test_cmd", side_effect=fake_run),
                patch("harness.mutation.micro_probe.run_targeted_test_cmd", side_effect=fake_run),
            ):
                res = run_micro_mutation(
                    target_diff=diff_text,
                    config=MutationConfig(repo_root=root, max_mutants_total=1),
                )

            self.assertEqual(res.exit_code, 0)
            self.assertEqual(res.killed_mutants, 1)
            self.assertGreaterEqual(len(observed_calls), 2)
            self.assertEqual(observed_calls[0][1], root / "web")
            self.assertEqual(observed_calls[0][2], DEFAULT_BASELINE_TIMEOUT_SEC)
            self.assertEqual(observed_calls[1][1], root / "web")
            self.assertGreaterEqual(observed_calls[1][2], MIN_AUTO_MUTANT_TIMEOUT_SEC)
            self.assertEqual(src_file.read_text(encoding="utf-8"), "def add(a, b):\n    return a + b\n")

    def test_run_micro_mutation_probe_forwards_cwd_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "web" / "src").mkdir(parents=True)
            src_file = root / "web" / "src" / "calc.py"
            src_file.write_text("def is_pos(x):\n    return x > 0\n", encoding="utf-8")
            diff_text = (
                "diff --git a/web/src/calc.py b/web/src/calc.py\n"
                "--- a/web/src/calc.py\n"
                "+++ b/web/src/calc.py\n"
                "@@ -1,2 +1,2 @@\n"
                " def is_pos(x):\n"
                "+    return x > 0\n"
            )
            observed = []

            def fake_run(cmd, env, cwd, timeout):
                observed.append((cwd, timeout))
                rc = 0 if len(observed) == 1 else 1
                return subprocess.CompletedProcess(args=cmd, returncode=rc, stdout="", stderr="")

            mock_resolved = argparse.Namespace(
                is_empty=False,
                runner_cmd="pytest tests/test_calc.py",
                cwd="web",
            )
            with (
                patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=mock_resolved),
                patch("harness.mutation.probe_safety.run_targeted_test_cmd", side_effect=fake_run),
                patch("harness.mutation.probe_diff.run_targeted_test_cmd", side_effect=fake_run),
            ):
                report = run_micro_mutation_probe(repo_root=root, diff_text=diff_text, timeout_sec=5.0, max_mutants=1)

            self.assertTrue(report.passed)
            self.assertEqual(observed[0], (root / "web", 5.0))
            self.assertEqual(observed[1], (root / "web", 5.0))


class TestDotPrefixedUnittestMutation(unittest.TestCase):
    """Verify leading-dot and non-identifier directories use `unittest discover -s <dir> -p <file>`."""

    def test_build_unittest_cmd_and_failfast_for_dot_dirs(self) -> None:
        self.assertEqual(build_unittest_cmd(""), "python3 -m unittest")
        self.assertEqual(
            build_unittest_cmd("''"),
            "python3 -m unittest discover -s . -p ''",
        )
        self.assertEqual(
            build_unittest_cmd("tests/test_sample.py"),
            "python3 -m unittest tests/test_sample.py",
        )
        self.assertEqual(
            build_unittest_cmd(".agents/commands/tests/test_sample.py"),
            "python3 -m unittest discover -s .agents/commands/tests -p test_sample.py",
        )
        self.assertEqual(
            build_unittest_cmd("pkg/.hidden/tests/test_a.py v1.0/my-dir/test_b.py"),
            "python3 -m unittest discover -s pkg/.hidden/tests -p test_a.py && "
            "python3 -m unittest discover -s v1.0/my-dir -p test_b.py",
        )
        self.assertEqual(
            build_unittest_cmd(".agents/commands/tests/test_a.py tests/test_b.py"),
            "python3 -m unittest discover -s .agents/commands/tests -p test_a.py && "
            "python3 -m unittest tests/test_b.py",
        )
        self.assertEqual(
            inject_mutation_failfast(
                "python3 -m unittest discover -s '.agents/my cmds/tests' -p test_a.py && "
                "python3 -m unittest discover -s .agents/commands/tests -p test_b.py"
            ),
            "python3 -m unittest discover -s '.agents/my cmds/tests' -p test_a.py -f && "
            "python3 -m unittest discover -s .agents/commands/tests -p test_b.py -f",
        )
        with tempfile.TemporaryDirectory() as tmp:
            probe_root = Path(tmp).resolve()
            (probe_root / "tests").mkdir()
            (probe_root / "mod.py").write_text("x = 1\n", encoding="utf-8")
            (probe_root / "tests" / "test_mod.py").write_text("import unittest\n", encoding="utf-8")
            empty_resolved = argparse.Namespace(is_empty=True, runner_cmd="", cwd=None)
            with patch("harness.mutation.micro_probe.resolve_affected_tests", return_value=empty_resolved):
                cmd, exec_cwd = _resolve_probe_target(probe_root, probe_root / "mod.py", None)
            self.assertEqual(cmd, "python3 -m unittest tests/test_mod.py")
            self.assertEqual(exec_cwd, probe_root)

    def test_resolve_affected_tests_and_staged_mutation_on_dot_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            init_git_repo(repo, branch=None, user_name="Test User", user_email="test@example.com")
            cmd_dir = repo / ".agents" / "commands"
            tests_dir = cmd_dir / "tests"
            tests_dir.mkdir(parents=True)

            src = cmd_dir / "sample.py"
            tst = tests_dir / "test_sample.py"
            src.write_text("def clamp(x):\n    return x\n", encoding="utf-8")
            tst.write_text(
                "import pathlib, sys, unittest\n"
                "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
                "import sample\n"
                "class TestSample(unittest.TestCase):\n"
                "    def test_clamp(self):\n"
                "        self.assertEqual(sample.clamp(1), 1)\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

            updated_src = "def clamp(x):\n    if x > 0:\n        return x + 1\n    return 0\n"
            src.write_text(updated_src, encoding="utf-8")
            tst.write_text(
                "import pathlib, sys, unittest\n"
                "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
                "import sample\n"
                "class TestSample(unittest.TestCase):\n"
                "    def test_clamp(self):\n"
                "        self.assertEqual(sample.clamp(2), 3)\n"
                "        self.assertEqual(sample.clamp(0), 0)\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)

            resolved = resolve_affected_tests(
                repo_root=repo,
                modified_files=[".agents/commands/sample.py"],
                mode="diff",
            )
            self.assertEqual(resolved.test_files, [".agents/commands/tests/test_sample.py"])
            self.assertEqual(
                resolved.runner_cmd,
                "python3 -m unittest discover -s .agents/commands/tests -p test_sample.py",
            )
            self.assertEqual(
                resolve_python_test_cmd(repo, ".agents/commands/tests/test_sample.py"),
                "python3 -m unittest discover -s .agents/commands/tests -p test_sample.py",
            )

            if os.name == "nt":
                _orig_run = subprocess.run

                def _win_run(argv, *args, **kwargs):
                    if isinstance(argv, list) and argv and argv[0] == "python3":
                        argv = [sys.executable, *argv[1:]]
                    return _orig_run(argv, *args, **kwargs)

                with patch("harness.mutation.probe_safety.subprocess.run", side_effect=_win_run):
                    res = run_micro_mutation(config=MutationConfig(repo_root=repo, staged=True))
            else:
                res = run_micro_mutation(config=MutationConfig(repo_root=repo, staged=True))
            self.assertEqual(res.exit_code, 0, f"Unexpected failure: {res.error_message}")
            self.assertIsNone(res.error_message)
            self.assertGreater(res.total_mutants, 0)
            self.assertEqual(res.killed_mutants, res.total_mutants)
            self.assertEqual(res.survived_mutants, [])
            self.assertEqual(src.read_text(encoding="utf-8"), updated_src)


if __name__ == "__main__":
    unittest.main()
