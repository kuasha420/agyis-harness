# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for import-graph test resolution, mutation fail-fast flags, and cross-CID receipts."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.commands.test import _record_verification_all, cmd_test
from harness.discovery import resolve_affected_tests
from harness.discovery_py_imports import _derive_module_targets, find_python_tests_importing_modules
from harness.hooks import completion_fence_hook
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.hooks.fence_state import (
    _has_explicit_state_override,
    _iter_bridge_state_dirs,
    load_repo_mutation_receipt,
    save_repo_mutation_receipt,
)
from harness.mutation.micro_probe import MutationConfig, _resolve_mutant_tests, run_micro_mutation
from harness.mutation.micro_probe_steps import find_python_tests_referencing_asset
from harness.mutation.probe_operators import inject_mutation_failfast
from harness.mutation.sampling import compute_mutable_diff_hashes
from harness.mutation.probe_safety import extract_diff_mutation_candidates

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
            if os.name == "nt":
                _orig_run = subprocess.run

                def _win_run(argv, *args, **kwargs):
                    if isinstance(argv, list) and argv and argv[0] == "python3":
                        argv = [sys.executable, *argv[1:]]
                    return _orig_run(argv, *args, **kwargs)

                with patch("harness.mutation.probe_safety.subprocess.run", side_effect=_win_run):
                    res = run_micro_mutation(target_diff=diff_text, config=cfg)
            else:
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
                if os.name == "nt":
                    _orig_run = subprocess.run

                    def _win_run_js(argv, *args, **kwargs):
                        if isinstance(argv, list) and argv and argv[0] == "python3":
                            argv = [sys.executable, *argv[1:]]
                        return _orig_run(argv, *args, **kwargs)

                    with patch("harness.mutation.probe_safety.subprocess.run", side_effect=_win_run_js):
                        mut_res = run_micro_mutation(
                            target_diff=js_diff,
                            config=MutationConfig(repo_root=root, max_mutants_total=4),
                        )
                else:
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
