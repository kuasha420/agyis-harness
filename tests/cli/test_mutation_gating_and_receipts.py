# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for import-graph test resolution, mutation fail-fast flags, and cross-CID receipts."""

from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser
from harness.commands.test import _build_delegated_test_cmd, _record_verification_all, cmd_test
from harness.commands.test_runners import run_mutation_step
from harness.discovery import ResolvedTests, resolve_affected_tests
from harness.discovery_py_imports import _derive_module_targets, find_python_tests_importing_modules
from harness.hooks import completion_fence_hook
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.hooks.fence_gates_steps import (
    _check_diff_or_push_mutation,
    _check_staged_commit_mutation,
    is_repo_onboarded_for_mutation,
)
from harness.hooks.fence_state import (
    _has_explicit_state_override,
    _iter_bridge_state_dirs,
    load_repo_mutation_receipt,
    save_repo_mutation_receipt,
)
from harness.mutation.cli_flags import register_mutation_test_flags
from harness.mutation.micro_probe import (
    SLOW_BASELINE_THRESHOLD_SEC,
    MutationConfig,
    MutationResult,
    _apply_slow_suite_guardrail,
    _prepare_mutant_env,
    _resolve_mutant_tests,
    run_micro_mutation,
)
from harness.mutation.micro_probe_steps import find_python_tests_referencing_asset
from harness.mutation.probe_operators import FunctionMutant, inject_mutation_failfast
from harness.mutation.probe_safety import (
    MAX_MUTABLE_LINE_LENGTH,
    extract_diff_mutation_candidates,
    is_generated_build_artifact,
    iter_repo_onboarding_roots,
    parse_diff_lines,
    resolve_primary_git_worktree_root,
)
from harness.mutation.sampling import compute_mutable_diff_hashes
from tests.helpers.git import git_run, init_git_repo

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestPythonImportGraphResolution(unittest.TestCase):
    """Verify Tier 2 Python import-graph resolution avoids bare pytest fallback."""

    def test_find_python_tests_importing_modules_on_real_repo_targets(self) -> None:
        aff_tests = find_python_tests_importing_modules(REPO_ROOT, ["harness/runtime/aff.py"])
        self.assertIn("tests/runtime/test_architectural_fitness.py", aff_tests)

        cua_tests = find_python_tests_importing_modules(REPO_ROOT, ["harness/runtime/tool_checks_cua.py"])
        self.assertIn("tests/runtime/test_cua_computer_use.py", cua_tests)

        gui_tests = find_python_tests_importing_modules(REPO_ROOT, ["harness/gui/server.py"])
        self.assertIn("tests/cli/test_anti_vibe_server.py", gui_tests)

    def test_resolve_affected_tests_returns_tier2_targeted_for_unmatched_stems(self) -> None:
        for mod_path, expected_test in (
            ("harness/runtime/aff.py", "tests/runtime/test_architectural_fitness.py"),
            ("harness/runtime/tool_checks_cua.py", "tests/runtime/test_cua_computer_use.py"),
            ("harness/gui/server.py", "tests/cli/test_anti_vibe_server.py"),
        ):
            resolved = resolve_affected_tests(repo_root=REPO_ROOT, modified_files=[mod_path], mode="diff")
            self.assertEqual(resolved.tier, 2)
            self.assertEqual(resolved.tier_name, "structural")
            self.assertIn(expected_test, resolved.test_files)
            self.assertNotEqual(resolved.runner_cmd.strip(), "pytest")
            self.assertIn(expected_test, resolved.runner_cmd)

    def test_find_python_tests_supports_from_parent_import_leaf_and_ignores_venvs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg" / "sub").mkdir(parents=True)
            (root / "pkg" / "sub" / "mod.py").write_text("def calc(x):\n    return x + 1\n", encoding="utf-8")
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
            (root / "tests" / "test_parent_import.py").write_text(
                "from pkg.sub import mod\n", encoding="utf-8"
            )
            (root / "tests" / "helper.py").write_text("import pkg.sub.mod\n", encoding="utf-8")
            (root / "tests" / "test_notes.txt").write_text("import pkg.sub.mod\n", encoding="utf-8")
            (root / "tests" / ".venv").mkdir()
            (root / "tests" / ".venv" / "test_ignored.py").write_text(
                "import pkg.sub.mod\n", encoding="utf-8"
            )

            matched = find_python_tests_importing_modules(root, ["pkg/sub/mod.py"])
            self.assertEqual(matched, ["tests/test_parent_import.py"])
            src_targets = _derive_module_targets(["src/pkg/mod.py"])
            self.assertEqual(len(src_targets), len(set(src_targets)))
            self.assertIn(("pkg.mod", "pkg", "mod"), src_targets)
            self.assertEqual(
                _derive_module_targets(["src/mod.py"]),
                [("src.mod", "src", "mod"), ("mod", "", "mod")],
            )
            self.assertIn(
                ("sub.mod", "sub", "mod"),
                _derive_module_targets(["pkg/sub/mod.py"]),
            )
            self.assertIn(
                ("flight", "", "flight"),
                _derive_module_targets([".agents/flight.py"]),
            )
            self.assertIn(
                ("mod", "", "mod"),
                _derive_module_targets(["tools/src/mod.py"]),
            )

            # Passing a top-level test_*.py file in modified_py_files must be skipped,
            # whereas a .pyi stub starting with test_ is not a .py test file
            (root / "test_root.py").write_text("def x(): pass\n", encoding="utf-8")
            (root / "test_stubs.pyi").write_text("def y() -> int: ...\n", encoding="utf-8")
            (root / "tests" / "test_importer.py").write_text(
                "import test_root\nimport test_stubs\n", encoding="utf-8"
            )
            self.assertEqual(
                find_python_tests_importing_modules(root, ["test_root.py"]),
                [],
            )
            self.assertEqual(
                find_python_tests_importing_modules(root, ["test_stubs.pyi"]),
                ["tests/test_importer.py"],
            )
            self.assertEqual(
                find_python_tests_importing_modules(root, ["tests/test_parent_import.py"]),
                [],
            )

            # Non-Python or test-only files must not trigger import-graph resolution
            (root / "scripts").mkdir()
            (root / "scripts" / "build.sh").write_text("echo hi\n", encoding="utf-8")
            (root / "tests" / "test_uses_build.py").write_text("import build\n", encoding="utf-8")
            resolved_sh = resolve_affected_tests(
                repo_root=root,
                modified_files=["scripts/build.sh"],
                mode="diff",
            )
            self.assertEqual(resolved_sh.tier, 3)
            self.assertEqual(resolved_sh.test_files, [])

    def test_micro_probe_uses_comodified_test_file_importing_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "pkg" / "calc.py").write_text(
                "def is_positive(n: int) -> bool:\n    return n > 0\n",
                encoding="utf-8",
            )
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
            (root / "tests" / "test_custom_behavior.py").write_text(
                "import unittest\nfrom pkg.calc import is_positive\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_pos(self):\n"
                "        self.assertTrue(is_positive(1))\n"
                "        self.assertFalse(is_positive(0))\n",
                encoding="utf-8",
            )
            diff_text = (
                "diff --git a/pkg/calc.py b/pkg/calc.py\n"
                "--- a/pkg/calc.py\n"
                "+++ b/pkg/calc.py\n"
                "@@ -1,2 +1,2 @@\n"
                " def is_positive(n: int) -> bool:\n"
                "+    return n > 0\n"
                "diff --git a/tests/test_custom_behavior.py b/tests/test_custom_behavior.py\n"
                "--- a/tests/test_custom_behavior.py\n"
                "+++ b/tests/test_custom_behavior.py\n"
                "@@ -1,0 +1,1 @@\n"
                "+import unittest\n"
            )
            cfg = MutationConfig(repo_root=root, max_mutants_total=4)
            res = run_micro_mutation(target_diff=diff_text, config=cfg)
            self.assertEqual(res.exit_code, 0)
            self.assertGreater(res.killed_mutants, 0)
            self.assertEqual(res.survived_mutants, [])

        with self.subTest("js_asset_real_repo_hud_fleet_routing"):
            resolved_fleet = _resolve_mutant_tests(REPO_ROOT, "harness/gui/assets/hud_fleet.js", [])
            self.assertEqual(resolved_fleet.tier, 2)
            self.assertEqual(resolved_fleet.tier_name, "structural")
            self.assertNotIn("npm test", resolved_fleet.runner_cmd)
            self.assertTrue(resolved_fleet.test_files)
            self.assertEqual(resolved_fleet.test_files[0], "tests/gui/test_hud_fleet.py")
            self.assertIn("tests/gui/test_hud_fleet.py", resolved_fleet.runner_cmd)
            resolved_fleet_co = _resolve_mutant_tests(
                REPO_ROOT,
                "harness/gui/assets/hud_fleet.js",
                [REPO_ROOT / "tests" / "gui" / "test_hud_fleet.py"],
            )
            self.assertEqual(resolved_fleet_co.test_files, ["tests/gui/test_hud_fleet.py"])

        with self.subTest("js_asset_end_to_end_python_repo_with_npm_fallback"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "package.json").write_text(
                    '{"name": "py-repo", "scripts": {"test": "exit 99"}}\n',
                    encoding="utf-8",
                )
                asset_dir = root / "harness" / "gui" / "assets"
                asset_dir.mkdir(parents=True)
                js_file = asset_dir / "widget.js"
                js_file.write_text(
                    "function isReady(count) {\n  return count > 0;\n}\n",
                    encoding="utf-8",
                )
                (root / "tests" / "gui").mkdir(parents=True)
                (root / "tests" / "a_server").mkdir(parents=True)
                (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
                (root / "tests" / "gui" / "__init__.py").write_text("", encoding="utf-8")
                (root / "tests" / "a_server" / "__init__.py").write_text("", encoding="utf-8")
                primary_test = root / "tests" / "gui" / "test_widget.py"
                primary_test.write_text(
                    "import pathlib, unittest\n\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_widget_logic(self):\n"
                    "        src = pathlib.Path('harness/gui/assets/widget.js').read_text(encoding='utf-8')\n"
                    "        self.assertIn('count > 0', src)\n",
                    encoding="utf-8",
                )
                secondary_test = root / "tests" / "a_server" / "test_alpha_server.py"
                secondary_test.write_text(
                    "import unittest\n"
                    "ALLOWED = ('widget.js',)\n"
                    "class T2(unittest.TestCase):\n"
                    "    def test_allowlist(self):\n"
                    "        self.assertIn('widget.js', ALLOWED)\n",
                    encoding="utf-8",
                )
                unrelated_test = root / "tests" / "test_unrelated.py"
                unrelated_test.write_text("import unittest\n", encoding="utf-8")

                # Repo scan prioritizes exact stem match (test_widget.py) before secondary references
                resolved_repo = _resolve_mutant_tests(root, "harness/gui/assets/widget.js", [])
                self.assertEqual(resolved_repo.tier, 2)
                self.assertEqual(resolved_repo.tier_name, "structural")
                self.assertEqual(
                    resolved_repo.test_files,
                    ["tests/gui/test_widget.py", "tests/a_server/test_alpha_server.py"],
                )
                self.assertTrue(resolved_repo.runner_cmd.startswith("python3 -m unittest "))

                # Co-modified referencing test takes precedence over full repo scan
                resolved_co = _resolve_mutant_tests(root, "harness/gui/assets/widget.js", [secondary_test])
                self.assertEqual(resolved_co.test_files, ["tests/a_server/test_alpha_server.py"])

                # Unrelated co-modified test falls through to repo scan
                resolved_fallthrough = _resolve_mutant_tests(root, "harness/gui/assets/widget.js", [unrelated_test])
                self.assertEqual(
                    resolved_fallthrough.test_files,
                    ["tests/gui/test_widget.py", "tests/a_server/test_alpha_server.py"],
                )

                # End-to-end run_micro_mutation kills JS mutants via Python test without touching npm test
                js_diff = (
                    "diff --git a/harness/gui/assets/widget.js b/harness/gui/assets/widget.js\n"
                    "--- a/harness/gui/assets/widget.js\n"
                    "+++ b/harness/gui/assets/widget.js\n"
                    "@@ -1,3 +1,3 @@\n"
                    " function isReady(count) {\n"
                    "+  return count > 0;\n"
                    " }\n"
                )
                mut_res = run_micro_mutation(
                    target_diff=js_diff,
                    config=MutationConfig(repo_root=root, max_mutants_total=4),
                )
                self.assertEqual(mut_res.exit_code, 0, f"Unexpected error: {mut_res.error_message}")
                self.assertGreater(mut_res.killed_mutants, 0)
                self.assertEqual(mut_res.survived_mutants, [])

        with self.subTest("js_asset_mjs_cjs_boundaries_testpaths_and_dedup"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "test").mkdir()
                (root / "test" / "test_bridge.py").write_text(
                    'ASSET_MJS = "bridge.mjs"\nASSET_CJS = "shim.cjs"\n'
                    'DOC = "Checks hud.js."\n'
                    'FALSE_POS = ("my_hud.js", "hud.js.map", "hud.json")\n',
                    encoding="utf-8",
                )
                (root / "test" / "helper.py").write_text('ASSET = "bridge.mjs"\n', encoding="utf-8")
                (root / "test" / ".venv").mkdir()
                (root / "test" / ".venv" / "test_ignored.py").write_text('X = "bridge.mjs"\n', encoding="utf-8")

                # Non-JS returns []
                self.assertEqual(find_python_tests_referencing_asset(root, "pkg/mod.py"), [])
                # test/ fallback (no tests/, no pyproject.toml) finds .mjs, .cjs, and exact boundary hud.js
                self.assertEqual(
                    find_python_tests_referencing_asset(root, "assets/bridge.mjs"),
                    ["test/test_bridge.py"],
                )
                self.assertEqual(
                    find_python_tests_referencing_asset(root, "assets/shim.cjs"),
                    ["test/test_bridge.py"],
                )
                self.assertEqual(
                    find_python_tests_referencing_asset(root, "assets/hud.js"),
                    ["test/test_bridge.py"],
                )
                # False-positive boundary check: other.js not present; my_hud.js does not match hud.js
                (root / "test" / "test_false_only.py").write_text(
                    'A = "my_hud.js"\nB = "hud.js.map"\nC = "hud.json"\n',
                    encoding="utf-8",
                )
                self.assertEqual(
                    find_python_tests_referencing_asset(root, "assets/hud.js", test_paths=[root / "test" / "test_false_only.py"]),
                    [],
                )
                # Duplicate file/dir test_paths and non-test helper deduplicated cleanly
                dup_file = root / "test" / "test_bridge.py"
                self.assertEqual(
                    find_python_tests_referencing_asset(
                        root,
                        "assets/bridge.mjs",
                        test_paths=[dup_file, dup_file, root / "test" / "helper.py", root / "test", root / "test", root / "missing_dir"],
                    ),
                    ["test/test_bridge.py"],
                )
                # Relative test_paths work too
                self.assertEqual(
                    find_python_tests_referencing_asset(root, "assets/bridge.mjs", test_paths=[Path("test/test_bridge.py")]),
                    ["test/test_bridge.py"],
                )
                # Respect pyproject.toml [tool.pytest.ini_options].testpaths over default test/
                (root / "custom_tests").mkdir()
                (root / "custom_tests" / "bridge_test.py").write_text('X = "/assets/bridge.mjs"\n', encoding="utf-8")
                (root / "pyproject.toml").write_text(
                    '[tool.pytest.ini_options]\ntestpaths = ["custom_tests"]\n',
                    encoding="utf-8",
                )
                self.assertEqual(
                    find_python_tests_referencing_asset(root, "assets/bridge.mjs"),
                    ["custom_tests/bridge_test.py"],
                )
                # Empty resolve_affected_tests result still routes .mjs to Python test
                empty_res = _resolve_mutant_tests(root, "assets/bridge.mjs", [])
                self.assertEqual(empty_res.tier, 2)
                self.assertEqual(empty_res.test_files, ["custom_tests/bridge_test.py"])
                self.assertEqual(empty_res.runner_cmd, "pytest custom_tests/bridge_test.py")

        with self.subTest("js_asset_guards_preserve_native_nested_and_js_tests"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "tests").mkdir()
                (root / "tests" / "test_mentions.py").write_text(
                    'REFS = ("calc.js", "index.js", "helper.js")\n',
                    encoding="utf-8",
                )
                # 1. Native Vitest repo must NOT be hijacked
                (root / "package.json").write_text(
                    '{"name": "root", "devDependencies": {"vitest": "^2.0.0"}}\n',
                    encoding="utf-8",
                )
                (root / "src").mkdir()
                (root / "src" / "calc.js").write_text("export const f = (x) => x > 0;\n", encoding="utf-8")
                res_native = _resolve_mutant_tests(root, "src/calc.js", [])
                self.assertEqual(res_native.tier_name, "native")
                self.assertIn("vitest", res_native.runner_cmd)

                # 2. Nested Node package fallback (package="web" or cwd="web") must NOT be hijacked
                (root / "package.json").write_text('{"name": "root", "scripts": {"test": "pytest"}}\n', encoding="utf-8")
                (root / "web" / "src").mkdir(parents=True)
                (root / "web" / "package.json").write_text(
                    '{"name": "web", "scripts": {"test": "vitest run"}}\n',
                    encoding="utf-8",
                )
                (root / "web" / "src" / "index.js").write_text("export const y = 1;\n", encoding="utf-8")
                res_nested_pkg = _resolve_mutant_tests(root, "web/src/index.js", [])
                self.assertEqual(res_nested_pkg.package, "web")
                self.assertNotIn("test_mentions.py", res_nested_pkg.runner_cmd)

                (root / "web" / "package-lock.json").write_text("{}", encoding="utf-8")
                res_nested_cwd = _resolve_mutant_tests(root, "web/src/index.js", [])
                self.assertEqual(res_nested_cwd.cwd, "web")
                self.assertEqual(res_nested_cwd.runner_cmd, "npm test")

                # 3. Shallow JS test directory fallback (test_files contains .test.js) must NOT be hijacked
                (root / "client").mkdir()
                (root / "client" / "helper.js").write_text("export const h = 1;\n", encoding="utf-8")
                (root / "client" / "other.test.js").write_text("test('ok', () => {});\n", encoding="utf-8")
                res_shallow_js = _resolve_mutant_tests(root, "client/helper.js", [])
                self.assertEqual(res_shallow_js.tier_name, "fallback")
                self.assertEqual(res_shallow_js.test_files, ["client/other.test.js"])

                # 4. Unreferenced JS asset stays on original fallback
                (root / "orphan").mkdir()
                (root / "orphan" / "lonely.js").write_text("export const z = 1;\n", encoding="utf-8")
                res_orphan = _resolve_mutant_tests(root, "orphan/lonely.js", [])
                self.assertEqual(res_orphan.tier_name, "fallback")
                self.assertEqual(res_orphan.runner_cmd, "npm test")


class TestInjectMutationFailfast(unittest.TestCase):
    """Verify runner-native fail-fast flag injection and idempotency."""

    def test_pytest_variants_and_idempotency(self) -> None:
        self.assertEqual(
            inject_mutation_failfast("pytest tests/test_a.py"),
            "pytest tests/test_a.py -x",
        )
        self.assertEqual(
            inject_mutation_failfast("python -m pytest tests/test_a.py"),
            "python -m pytest tests/test_a.py -x",
        )
        self.assertEqual(
            inject_mutation_failfast("uv run --frozen pytest tests/test_a.py"),
            "uv run --frozen pytest tests/test_a.py -x",
        )
        self.assertEqual(
            inject_mutation_failfast("pytest tests/test_a.py -x"),
            "pytest tests/test_a.py -x",
        )
        self.assertEqual(
            inject_mutation_failfast("pytest tests/test_a.py --exitfirst"),
            "pytest tests/test_a.py --exitfirst",
        )
        self.assertEqual(
            inject_mutation_failfast("pytest tests/test_a.py --maxfail=2"),
            "pytest tests/test_a.py --maxfail=2",
        )

    def test_unittest_variants_and_idempotency(self) -> None:
        self.assertEqual(
            inject_mutation_failfast("python3 -m unittest tests/test_a.py"),
            "python3 -m unittest tests/test_a.py -f",
        )
        self.assertEqual(
            inject_mutation_failfast("python -m unittest discover -s tests"),
            "python -m unittest discover -s tests -f",
        )
        self.assertEqual(
            inject_mutation_failfast("python3 -m unittest tests/test_a.py -f"),
            "python3 -m unittest tests/test_a.py -f",
        )
        self.assertEqual(
            inject_mutation_failfast("python3 -m unittest tests/test_a.py --failfast"),
            "python3 -m unittest tests/test_a.py --failfast",
        )

    def test_vitest_and_jest_variants_and_idempotency(self) -> None:
        self.assertEqual(
            inject_mutation_failfast("pnpm exec vitest run src/a.test.ts"),
            "pnpm exec vitest run src/a.test.ts --bail=1",
        )
        self.assertEqual(
            inject_mutation_failfast("npx jest src/a.test.js"),
            "npx jest src/a.test.js --bail=1",
        )
        self.assertEqual(
            inject_mutation_failfast("pnpm exec vitest run src/a.test.ts --bail=1"),
            "pnpm exec vitest run src/a.test.ts --bail=1",
        )
        self.assertEqual(
            inject_mutation_failfast("npx jest src/a.test.js --bail"),
            "npx jest src/a.test.js --bail",
        )
        self.assertEqual(inject_mutation_failfast(""), "")
        self.assertEqual(inject_mutation_failfast("   "), "   ")


class TestCrossCidRepoMutationReceipt(unittest.TestCase):
    """Verify repo-scoped mutation receipt bridges across CIDs and invalidates on diff changes."""

    def test_iter_bridge_state_dirs_respects_explicit_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            with patch.dict(os.environ, {}, clear=True):
                self.assertTrue(_has_explicit_state_override(p))
                self.assertFalse(_has_explicit_state_override(None))
            self.assertEqual(_iter_bridge_state_dirs(p, explicit_override=True), [p])

    def test_cross_cid_repo_receipt_allows_custodian_and_invalidates_on_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_root = tmp_path / "repo"
            state_dir = tmp_path / "state"
            repo_root.mkdir()
            state_dir.mkdir()

            def _git(*args: str) -> str:
                proc = subprocess.run(
                    ["git", *args],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return proc.stdout

            _git("init")
            _git("config", "user.email", "test@example.com")
            _git("config", "user.name", "Test User")
            (repo_root / ".agyis").mkdir(parents=True, exist_ok=True)
            (repo_root / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
            (repo_root / ".agyis" / "policy.toml").write_text(
                'schema_version = 3\n\n[verification]\nprofile = "strict"\nmutation_risk_paths = ["app.py"]\n',
                encoding="utf-8",
            )
            mod_file = repo_root / "app.py"
            mod_file.write_text("def check(x):\n    return x > 0\n", encoding="utf-8")
            _git("add", "app.py")
            _git("commit", "-m", "init")

            # Stage a mutable change
            mod_file.write_text("def check(x):\n    return x >= 1\n", encoding="utf-8")
            _git("add", "app.py")
            staged_diff = _git("diff", "--cached", "-U0")
            cands = extract_diff_mutation_candidates(staged_diff)
            self.assertTrue(cands)
            diff_hash, file_hashes = compute_mutable_diff_hashes(cands)

            # Builder CID writes repo-scoped mutation receipt
            receipt = {
                "passed": True,
                "scope": "staged",
                "diff_hash": diff_hash,
                "file_hashes": file_hashes,
            }
            save_repo_mutation_receipt(repo_root, receipt, state_dir=state_dir)
            loaded = load_repo_mutation_receipt(repo_root, state_dir=state_dir)
            self.assertEqual(loaded["diff_hash"], diff_hash)

            # Custodian CID (never edited code, empty per-CID state) runs git commit -> ALLOW
            payload_commit = {
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "git commit -m 'feat: update'"},
                },
            }
            res_allow = completion_fence_hook._handle_tool_call_event(
                payload_commit,
                conv_id="custodian-cid-999",
                state_dir=state_dir,
                cwd=repo_root,
                turn_id=None,
            )
            self.assertEqual(res_allow.get("decision"), "allow")

            # Modify mutable line and re-stage -> hash changes -> DENY
            mod_file.write_text("def check(x):\n    return x >= 2\n", encoding="utf-8")
            _git("add", "app.py")
            res_deny = completion_fence_hook._handle_tool_call_event(
                payload_commit,
                conv_id="custodian-cid-999",
                state_dir=state_dir,
                cwd=repo_root,
                turn_id=None,
            )
            self.assertEqual(res_deny.get("decision"), "deny")
            self.assertIn("agyis test --mutation --staged", res_deny.get("reason", ""))

            # Also verify evaluate_commit_gate directly with state_dir
            gate_deny = evaluate_commit_gate(
                state={},
                effective_cwd=repo_root,
                cmd="git commit -m 'feat: update'",
                state_dir=state_dir,
            )
            self.assertIsNotNone(gate_deny)
            self.assertEqual(gate_deny.get("decision"), "deny")

            # Recording failed mutation clears repo receipt
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                with patch("harness.commands.test.Path.cwd", return_value=repo_root):
                    _record_verification_all(success=False, tier="mutation")
            self.assertIsNone(load_repo_mutation_receipt(repo_root, state_dir=state_dir))

            # cmd_test --mutation writes repo receipt with passed=True
            from harness.mutation.probe_operators import MutationResult
            mock_res = MutationResult(
                total_mutants=1,
                killed_mutants=1,
                survived_mutants=[],
                exit_code=0,
                scope="staged",
                diff_hash=diff_hash,
                file_hashes=file_hashes,
                scoped_files=["app.py"],
            )
            args = argparse.Namespace(
                mutation=True, staged=True, working_tree=False, branch=None,
                files=None, max_mutants=20, sample="stratified", strict_cap=False,
                timeout=None, dry_run=False, verbose=False, json=False, harmonize=False,
            )
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                with patch("harness.commands.test.Path.cwd", return_value=repo_root):
                    with patch("harness.mutation.micro_probe.run_micro_mutation", return_value=mock_res):
                        rc = cmd_test(args)
            self.assertEqual(rc, 0)
            saved = load_repo_mutation_receipt(repo_root, state_dir=state_dir)
            self.assertIsNotNone(saved)
            self.assertTrue(saved["passed"])


def _init_repo_with_app(repo: Path) -> Path:
    init_git_repo(repo, user_name="Test User", user_email="test@example.com", disable_gpgsign=True)
    app = repo / "app.py"
    app.write_text("def check(x):\n    return x > 0\n", encoding="utf-8")
    git_run(repo, "add", "app.py")
    git_run(repo, "commit", "-m", "init")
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

            git_run(primary, "worktree", "add", "-b", "feat/wt-test", str(wt_dir))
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
            git_run(wt_dir, "add", "app.py")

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
                (primary / ".agyis" / "policy.toml").write_text(
                    'schema_version = 3\n\n[verification]\nprofile = "strict"\nmutation_risk_paths = ["app.py"]\n',
                    encoding="utf-8",
                )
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
            git_run(repo, "add", "app.py")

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

                # Onboarding with .agyis/test_manifest.json + strict Policy v3 activates mutation enforcement
                (repo / ".agyis").mkdir(parents=True, exist_ok=True)
                (repo / ".agyis" / "test_manifest.json").write_text("{}\n", encoding="utf-8")
                (repo / ".agyis" / "policy.toml").write_text(
                    'schema_version = 3\n\n[verification]\nprofile = "strict"\nmutation_risk_paths = ["app.py"]\n',
                    encoding="utf-8",
                )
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

        # 2+ MB / 50,000-line dist/server.cjs bundle skipped via O(1) header pass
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

        huge_cands = extract_diff_mutation_candidates(huge_diff)
        self.assertEqual(len(huge_cands), 1)
        self.assertEqual(huge_cands[0].file_path, "src/real.py")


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


class TestRiskTriggeredMutation(unittest.TestCase):
    """Verify Policy v3 risk-path mutation filtering and --risk-only CLI skipping."""

    def test_filter_risk_path_files_segments_and_substrings(self) -> None:
        from harness.mutation.probe_safety import filter_risk_path_files

        files = [
            "docs/readme.md",
            "harness/hooks/fence_state.py",
            "src\\auth\\login.py",
            "harness/cli_parsers_core.py",
            "harness/utils/theme.py",
            "harness/release/sync_check.py",
            "harness/hooks/fence_state.py",  # duplicate
        ]
        risk_paths = ("auth", "crypto", "hooks", "state", "parsers", "release")
        matched = filter_risk_path_files(files, risk_paths)
        self.assertEqual(
            matched,
            [
                "harness/hooks/fence_state.py",
                "src\\auth\\login.py",
                "harness/cli_parsers_core.py",
                "harness/release/sync_check.py",
            ],
        )
        self.assertEqual(filter_risk_path_files(files, ()), [])

    def test_should_trigger_mutation_across_profiles_and_force(self) -> None:
        from harness.mutation.probe_safety import should_trigger_mutation

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # external profile (no .agyis/)
            ok, reason, matched = should_trigger_mutation(root, ["harness/hooks/x.py"])
            self.assertFalse(ok)
            self.assertEqual(reason, "profile=external")
            self.assertEqual(matched, [])

            # dev profile (default when .agyis/ exists)
            (root / ".agyis").mkdir()
            ok_dev, reason_dev, matched_dev = should_trigger_mutation(root, ["harness/hooks/x.py"])
            self.assertFalse(ok_dev)
            self.assertEqual(reason_dev, "profile=dev")
            self.assertEqual(matched_dev, [])

            # strict profile with low-risk diff -> skip
            (root / ".agyis" / "policy.toml").write_text(
                'schema_version = 3\n\n[verification]\nprofile = "strict"\n',
                encoding="utf-8",
            )
            ok_low, reason_low, matched_low = should_trigger_mutation(root, ["harness/utils/theme.py"])
            self.assertFalse(ok_low)
            self.assertEqual(reason_low, "no_risk_paths")
            self.assertEqual(matched_low, [])

            # strict profile with risk path -> trigger only matched risk files
            ok_risk, reason_risk, matched_risk = should_trigger_mutation(
                root, ["harness/utils/theme.py", "harness/auth/token.py"]
            )
            self.assertTrue(ok_risk)
            self.assertEqual(reason_risk, "risk_paths")
            self.assertEqual(matched_risk, ["harness/auth/token.py"])

            # force overrides profile and risk-path filtering
            ok_force, reason_force, matched_force = should_trigger_mutation(
                root, ["harness/utils/theme.py"], force=True
            )
            self.assertTrue(ok_force)
            self.assertEqual(reason_force, "explicit")
            self.assertEqual(matched_force, ["harness/utils/theme.py"])

    def test_run_mutation_step_risk_only_skips_low_risk_cleanly(self) -> None:
        import json

        parser = build_parser("agyis")
        args = parser.parse_args(["test", "--mutation", "--risk-only", "--json"])
        stdout_buf = io.StringIO()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".agyis").mkdir()
            (root / ".agyis" / "policy.toml").write_text(
                'schema_version = 3\n\n[verification]\nprofile = "strict"\n',
                encoding="utf-8",
            )
            with patch(
                "harness.commands.test_runners._collect_mutation_candidate_files",
                return_value=["harness/utils/theme.py"],
            ), patch("sys.stdout", stdout_buf):
                test_mod = sys.modules["harness.commands.test"]
                rc = run_mutation_step(root, args, as_json=True, test_mod=test_mod)
        self.assertEqual(rc, 0)
        payload = json.loads(stdout_buf.getvalue())
        self.assertEqual(payload["status"], "skipped_low_risk")
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["total_mutants"], 0)
        self.assertEqual(payload["skipped_reason"], "no_risk_paths")

        # CLI flags --risk-only / --force forward in delegated test command
        delegated = _build_delegated_test_cmd("python3", parser.parse_args(["test", "--mutation", "--risk-only", "--force"]))
        self.assertIn("--risk-only", delegated)
        self.assertIn("--force", delegated)
