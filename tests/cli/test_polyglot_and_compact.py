# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for v1.2.12 (#163 polyglot .py discovery, #164 P2/exempt/read_file, #162/#165 compact freshness & roles)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.discovery import (
    get_git_modified_files,
    is_test_file_path,
    resolve_affected_tests,
)
from harness.discovery_py_subpkg import collect_python_test_roots
from harness.discovery_subpkg import (
    find_python_src_subpkg_tests,
    read_pyproject_pytest_testpaths,
    resolve_python_fallback_cmd,
    resolve_python_testpaths_candidates,
)
from harness.hooks.drift_guards import check_auditor_write_block
from harness.hooks.output_compactor_hook import (
    HEAD_CHARS,
    READ_FILE_HEAD_CHARS,
    READ_FILE_MAX_OUTPUT_CHARS,
    READ_FILE_TAIL_CHARS,
    TAIL_CHARS,
    process_payload,
)
from harness.hooks.pre_invocation_hook import (
    DEFAULT_CHECKPOINT_MAX_AGE_MINS,
    _is_checkpoint_stale,
    _is_compact_slash_command,
    evaluate_pre_invocation,
)
from harness.hooks.role_pinning import (
    ROLE_FLIGHT_DIRECTOR,
    check_pillar_2_behavior,
    classify_agent_role_details,
)
from harness.hooks.role_prompts import (
    build_post_compaction_persona_prompt,
)
from harness.mutation.micro_probe import MutationConfig, run_micro_mutation
from harness.mutation.probe_safety import is_test_file as probe_is_test_file
from tests.helpers.git import init_git_repo


class TestPolyglotPythonDiscoveryV1212(unittest.TestCase):
    """Verify #163 polyglot Rust+Python .py test discovery, testpaths, and fallback routing."""

    def test_read_pyproject_pytest_testpaths_normalization_and_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(read_pyproject_pytest_testpaths(root), [])

            abs_sample = "C:/abs/path" if os.name == "nt" else "/abs/path"
            (root / "pyproject.toml").write_text(
                f'[tool.pytest.ini_options]\ntestpaths = ["./tests/", ".agents\\\\commands\\\\tests", "", "../escape", "{abs_sample}", "tests"]\n',
                encoding="utf-8",
            )
            self.assertEqual(
                read_pyproject_pytest_testpaths(root),
                ["tests", ".agents/commands/tests"],
            )

            (root / "pyproject.toml").write_text(
                '[tool.pytest]\ntestpaths = ".agents/commands/tests/"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                read_pyproject_pytest_testpaths(root),
                [".agents/commands/tests"],
            )

    def test_resolve_testpaths_and_sibling_candidates_and_git_modified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "Cargo.toml").write_text('[package]\nname = "poly"\nversion = "0.1.0"\n', encoding="utf-8")
            (root / "pyproject.toml").write_text(
                '[tool.pytest.ini_options]\ntestpaths = [".agents/commands/tests"]\n',
                encoding="utf-8",
            )
            cmd_dir = root / ".agents" / "commands"
            tests_dir = cmd_dir / "tests"
            tests_dir.mkdir(parents=True)
            cap = cmd_dir / "capture.py"
            cap_test = tests_dir / "test_capture.py"
            cap.write_text("def run(): return 1\n", encoding="utf-8")
            cap_test.write_text("def test_run(): assert True\n", encoding="utf-8")

            self.assertTrue(is_test_file_path(".agents/commands/tests/test_capture.py"))
            self.assertTrue(probe_is_test_file(".agents/commands/tests/test_capture.py"))

            exact, _ = find_python_src_subpkg_tests(root, ".agents/commands/capture.py")
            self.assertIn(Path(".agents/commands/tests/test_capture.py"), exact)
            tp_cands = resolve_python_testpaths_candidates(root, ".agents/commands/capture.py", [".agents/commands/tests"])
            self.assertIn(Path(".agents/commands/tests/test_capture.py"), tp_cands)
            self.assertEqual(
                resolve_python_testpaths_candidates(root, "scripts/build.sh", [".agents/commands/tests"]),
                [],
            )

            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=root, check=True)
            (root / ".agents" / "scratch").mkdir(parents=True)
            (root / ".agents" / "scratch" / "ephemeral.py").write_text("x = 1\n", encoding="utf-8")
            mod_files = get_git_modified_files(root)
            self.assertIn(".agents/commands/capture.py", mod_files)
            self.assertIn(".agents/commands/tests/test_capture.py", mod_files)
            self.assertNotIn(".agents/scratch/ephemeral.py", mod_files)

            res = resolve_affected_tests(repo_root=root, modified_files=[".agents/commands/capture.py"])
            self.assertEqual(res.tier, 2)
            self.assertEqual(res.test_files, [".agents/commands/tests/test_capture.py"])
            self.assertEqual(res.runner_cmd, "pytest .agents/commands/tests/test_capture.py")

    def test_polyglot_rust_python_level3_and_language_aware_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text('[package]\nname = "poly"\nversion = "0.1.0"\n', encoding="utf-8")
            (root / "pyproject.toml").write_text(
                '[tool.pytest.ini_options]\ntestpaths = [".agents/commands/tests"]\n',
                encoding="utf-8",
            )
            (root / "src").mkdir()
            (root / "src" / "lib.rs").write_text("pub fn ok() {}\n", encoding="utf-8")
            tests_dir = root / ".agents" / "commands" / "tests"
            tests_dir.mkdir(parents=True)
            (root / ".agents" / "commands" / "helper.py").write_text("x = 1\n", encoding="utf-8")
            (tests_dir / "test_capture.py").write_text("def test_ok(): pass\n", encoding="utf-8")

            # Level 3 dir check finds sibling tests dir for helper.py
            res_l3 = resolve_affected_tests(repo_root=root, modified_files=[".agents/commands/helper.py"])
            self.assertEqual(res_l3.tier, 3)
            self.assertEqual(res_l3.runner_cmd, "pytest .agents/commands/tests/test_capture.py")

            # Language-aware fallback when no test files match in Level 2/3 dirs
            (tests_dir / "test_capture.py").unlink()
            (tests_dir / "nested").mkdir()
            (tests_dir / "nested" / "test_deep.py").write_text("def test_deep(): pass\n", encoding="utf-8")
            res_py_fb = resolve_affected_tests(repo_root=root, modified_files=["scripts/tool.py"])
            self.assertEqual(res_py_fb.tier, 3)
            self.assertEqual(res_py_fb.runner_cmd, "pytest .agents/commands/tests")

            # Rust-only and mixed Rust+Python diffs still use cargo test
            res_rust = resolve_affected_tests(repo_root=root, modified_files=["src/lib.rs"])
            self.assertEqual(res_rust.runner_cmd, "cargo test")
            res_mixed = resolve_affected_tests(
                repo_root=root,
                modified_files=["src/lib.rs", ".agents/commands/helper.py"],
            )
            self.assertEqual(res_mixed.runner_cmd, "cargo test")

    def test_python_fallback_manifest_runners_and_unittest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text('[package]\nname = "poly"\nversion = "0.1.0"\n', encoding="utf-8")
            (root / ".agyis").mkdir()
            (root / ".agyis" / "test_manifest.json").write_text(
                json.dumps({
                    "runners": {"pytest": {"diff": "uv run pytest -q", "full": "uv run pytest"}},
                }),
                encoding="utf-8",
            )
            self.assertEqual(resolve_python_fallback_cmd(root), "uv run pytest -q")

            (root / ".agyis" / "test_manifest.json").write_text(
                json.dumps({
                    "secondary_runners": [
                        {"manifest_type": "setup.py", "test_framework": "pytest", "full": "pytest -s"},
                    ],
                }),
                encoding="utf-8",
            )
            self.assertEqual(resolve_python_fallback_cmd(root), "pytest -s")

            (root / ".agyis" / "test_manifest.json").unlink()
            (root / "tests").mkdir()
            (root / "tests" / "test_unit.py").write_text("import unittest\n", encoding="utf-8")
            res_ut = resolve_affected_tests(repo_root=root, modified_files=["pkg/mod.py"])
            self.assertEqual(res_ut.runner_cmd, "python3 -m unittest discover -s tests")

        with self.subTest("nested_subpkg_modules_in_cargo_workspace_never_route_to_cargo"):
            self._assert_nested_subpkg_modules_in_cargo_workspace()

        with self.subTest("other_nested_python_layouts_and_vitest_isolation"):
            self._assert_other_nested_python_layouts_and_vitest_isolation()

    def _assert_nested_subpkg_modules_in_cargo_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            init_git_repo(root, branch=None, user_name="Test User", user_email="test@example.com")
            (root / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/core"]\n', encoding="utf-8")
            (root / "crates" / "core" / "src").mkdir(parents=True)
            (root / "crates" / "core" / "Cargo.toml").write_text('[package]\nname = "core"\nversion = "0.1.0"\n', encoding="utf-8")
            (root / "crates" / "core" / "src" / "lib.rs").write_text("pub fn ok() -> i32 { 1 }\n", encoding="utf-8")
            (root / ".agyis").mkdir()
            (root / ".agyis" / "test_manifest.json").write_text(
                json.dumps({
                    "stack": "rust",
                    "framework": "cargo",
                    "tiers": {
                        "tier_1a_diff": {"command": "cargo test", "supported": True},
                        "tier_2b_full": {"command": "cargo test --workspace", "supported": True},
                    },
                }),
                encoding="utf-8",
            )

            cmd_dir = root / ".agents" / "commands"
            (cmd_dir / "lib").mkdir(parents=True)
            (cmd_dir / "flight_cmd").mkdir(parents=True)
            (cmd_dir / "tests").mkdir(parents=True)

            (cmd_dir / "lib" / "__init__.py").write_text("", encoding="utf-8")
            (cmd_dir / "lib" / "common.py").write_text("def clamp(x):\n    return x\n", encoding="utf-8")
            (cmd_dir / "lib" / "env.py").write_text("def is_isolated(flag):\n    return flag\n", encoding="utf-8")
            (cmd_dir / "flight_cmd" / "__init__.py").write_text(
                "from flight_cmd.runner import choose_mode\n", encoding="utf-8"
            )
            (cmd_dir / "flight_cmd" / "runner.py").write_text(
                "def choose_mode(fast):\n    return 'fast' if fast else 'safe'\n", encoding="utf-8"
            )
            (cmd_dir / "flight.py").write_text(
                "from flight_cmd import choose_mode\n", encoding="utf-8"
            )
            test_env = cmd_dir / "tests" / "test_env_isolation.py"
            test_flight = cmd_dir / "tests" / "test_flight.py"
            test_env.write_text(
                "from pathlib import Path\nimport sys, unittest\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "from lib import common, env\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(common.clamp(1), 1)\n"
                "        self.assertTrue(env.is_isolated(True))\n",
                encoding="utf-8",
            )
            test_flight.write_text(
                "from pathlib import Path\nimport sys, unittest\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import flight\nfrom lib import common\n"
                "class TF(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(common.clamp(1), 1)\n"
                "        self.assertEqual(flight.choose_mode(True), 'fast')\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            (cmd_dir / "lib" / "common.py").write_text(
                "def clamp(x):\n    if x > 0:\n        return x + 1\n    return 0\n",
                encoding="utf-8",
            )
            (cmd_dir / "lib" / "env.py").write_text(
                "def is_isolated(flag):\n    if flag:\n        return True\n    return False\n",
                encoding="utf-8",
            )
            (cmd_dir / "flight_cmd" / "runner.py").write_text(
                "def choose_mode(fast):\n    if fast:\n        return 'fast'\n    return 'safe'\n",
                encoding="utf-8",
            )
            test_env.write_text(
                "from pathlib import Path\nimport sys, unittest\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "from lib import common, env\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(common.clamp(2), 3)\n"
                "        self.assertEqual(common.clamp(0), 0)\n"
                "        self.assertTrue(env.is_isolated(True))\n"
                "        self.assertFalse(env.is_isolated(False))\n",
                encoding="utf-8",
            )
            test_flight.write_text(
                "from pathlib import Path\nimport sys, unittest\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import flight\nfrom lib import common\n"
                "class TF(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(common.clamp(3), 4)\n"
                "        self.assertEqual(flight.choose_mode(True), 'fast')\n"
                "        self.assertEqual(flight.choose_mode(False), 'safe')\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=str(root), check=True, capture_output=True)

            res_common = resolve_affected_tests(repo_root=root, modified_files=[".agents/commands/lib/common.py"])
            self.assertEqual(res_common.tier, 2)
            self.assertIn(cmd_dir / "tests", collect_python_test_roots(root, [".agents/commands/lib/common.py"], []))
            self.assertEqual(
                res_common.test_files,
                [".agents/commands/tests/test_env_isolation.py", ".agents/commands/tests/test_flight.py"],
            )
            self.assertNotIn("cargo", res_common.runner_cmd)

            res_env = resolve_affected_tests(repo_root=root, modified_files=[".agents/commands/lib/env.py"])
            self.assertEqual(res_env.tier, 2)
            self.assertEqual(res_env.test_files, [".agents/commands/tests/test_env_isolation.py"])
            self.assertNotIn("cargo", res_env.runner_cmd)

            res_runner = resolve_affected_tests(repo_root=root, modified_files=[".agents/commands/flight_cmd/runner.py"])
            self.assertEqual(res_runner.tier, 3)
            self.assertEqual(res_runner.runner_cmd, "python3 -m unittest discover -s .agents/commands/tests")
            self.assertNotIn("cargo", res_runner.runner_cmd)

            if os.name == "nt":
                _orig_run = subprocess.run

                def _win_run(argv, *args, **kwargs):
                    if isinstance(argv, list) and argv and argv[0] == "python3":
                        argv = [sys.executable, *argv[1:]]
                    return _orig_run(argv, *args, **kwargs)

                with patch("harness.mutation.probe_safety.subprocess.run", side_effect=_win_run):
                    mut_res = run_micro_mutation(config=MutationConfig(repo_root=root, staged=True))
            else:
                mut_res = run_micro_mutation(config=MutationConfig(repo_root=root, staged=True))
            self.assertEqual(mut_res.exit_code, 0, f"Unexpected failure: {mut_res.error_message}")
            self.assertGreater(mut_res.total_mutants, 0)
            self.assertEqual(mut_res.killed_mutants, mut_res.total_mutants)
            self.assertEqual(mut_res.survived_mutants, [])

    def _assert_other_nested_python_layouts_and_vitest_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/app"]\n', encoding="utf-8")
            (root / "package.json").write_text(
                json.dumps({"name": "poly-ui", "devDependencies": {"vitest": "^2.0.0"}}),
                encoding="utf-8",
            )
            (root / "vitest.config.ts").write_text("export default {};\n", encoding="utf-8")

            # Nested src/ package with its own pyproject.toml + custom testpaths + *_test.py
            tool = root / "tools" / "analyzer"
            (tool / "src" / "analyzer").mkdir(parents=True)
            (tool / "spec" / "unit").mkdir(parents=True)
            (tool / "pyproject.toml").write_text(
                '[tool.pytest.ini_options]\ntestpaths = ["spec"]\n',
                encoding="utf-8",
            )
            (tool / "src" / "analyzer" / "core.py").write_text("def score(x): return x\n", encoding="utf-8")
            (tool / "spec" / "unit" / "engine_test.py").write_text(
                "from analyzer.core import score\ndef test_score(): assert score(1) == 1\n",
                encoding="utf-8",
            )

            res_src = resolve_affected_tests(
                repo_root=root,
                modified_files=["tools/analyzer/src/analyzer/core.py"],
            )
            self.assertEqual(res_src.tier, 2)
            self.assertEqual(res_src.runner_cmd, "pytest tools/analyzer/spec/unit/engine_test.py")

            # Nested service with tests/unit/ and `import pytest` without pyproject.toml
            svc = root / "services" / "worker"
            (svc / "app").mkdir(parents=True)
            (svc / "tests" / "unit").mkdir(parents=True)
            (svc / "app" / "tasks.py").write_text("def run(): return True\n", encoding="utf-8")
            (svc / "app" / "unmatched.py").write_text("def noop(): return None\n", encoding="utf-8")
            (svc / "tests" / "unit" / "test_flow.py").write_text(
                "import pytest\nfrom app.tasks import run\ndef test_run(): assert run()\n",
                encoding="utf-8",
            )

            res_svc = resolve_affected_tests(
                repo_root=root,
                modified_files=["services/worker/app/tasks.py"],
            )
            self.assertEqual(res_svc.tier, 2)
            self.assertEqual(res_svc.runner_cmd, "pytest services/worker/tests/unit/test_flow.py")

            res_svc_fb = resolve_affected_tests(
                repo_root=root,
                modified_files=["services/worker/app/unmatched.py"],
            )
            self.assertEqual(res_svc_fb.tier, 3)
            self.assertEqual(res_svc_fb.runner_cmd, "pytest services/worker/tests/unit/test_flow.py")


class TestPillar2ExemptAndCompactorV1212(unittest.TestCase):
    """Verify #164 root Pillar-2 protection, auditor .md exemptions, and 16k+16k read_file compaction."""

    def test_root_never_flips_to_forensic_auditor_under_pillar2(self) -> None:
        tool_calls = [
            "read_file",
            "view_file",
            "grep_search",
            {"tool_name": "run_command", "arguments": "agyis audit aff"},
            {"tool_name": "run_command", "arguments": "agyis audit deep"},
            {"tool_name": "run_command", "arguments": "agyis audit volume"},
        ]
        for is_pc in (False, True):
            for payload in (
                {"step_count": 120, "tokens": 50_000, "tool_calls": tool_calls},
                {"step_count": 10, "tokens": 205_000, "tool_calls": tool_calls},
            ):
                self.assertIsNone(check_pillar_2_behavior(payload, is_post_compaction=is_pc))
                role, meta = classify_agent_role_details(payload, is_post_compaction=is_pc)
                self.assertEqual(role, ROLE_FLIGHT_DIRECTOR)
                self.assertTrue(meta["is_fallback"])
                self.assertEqual(meta["source"], "root_fallback")

    def test_auditor_write_block_exempts_docs_artifacts_scratch_but_blocks_code_and_keeps_custodian_strict(self) -> None:
        for role in ("auditor", "harness_auditor", "forensic_auditor"):
            for exempt in ("docs/findings.md", ".agents/artifacts/audit_report.json", "scratch/check.py"):
                res = check_auditor_write_block({
                    "role": role,
                    "toolCall": {"name": "write_file", "args": {"Path": exempt}},
                })
                self.assertIsNone(res, f"Expected {role} to be allowed on exempt path {exempt}")

            blocked = check_auditor_write_block({
                "role": role,
                "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py"}},
            })
            self.assertIsNotNone(blocked)
            self.assertEqual(blocked["decision"], "deny")

        for target in ("docs/findings.md", ".agents/artifacts/audit.md", "src/app.py"):
            cust_block = check_auditor_write_block({
                "role": "custodian",
                "toolCall": {"name": "write_file", "args": {"Path": target}},
            })
            self.assertIsNotNone(cust_block)
            self.assertEqual(cust_block["decision"], "deny")

    def test_output_compactor_read_file_preserves_16k_head_and_16k_tail(self) -> None:
        self.assertEqual(READ_FILE_MAX_OUTPUT_CHARS, 32768)
        self.assertEqual(READ_FILE_HEAD_CHARS, 16000)
        self.assertEqual(READ_FILE_TAIL_CHARS, 16000)
        self.assertEqual(HEAD_CHARS, 500)
        self.assertEqual(TAIL_CHARS, 1000)

        head = "H" * 16000
        middle = "M" * 8000
        tail = "T" * 16000
        big_read = head + middle + tail
        with tempfile.TemporaryDirectory() as tmp:
            rec = process_payload(
                {
                    "conversationId": "read-40k",
                    "toolCall": {"name": "read_file", "args": {"Path": "big.py"}},
                    "output": big_read,
                    "exitCode": 0,
                },
                state_dir=Path(tmp),
            )
            self.assertTrue(rec["wasCompacted"])
            comp = rec["compactedOutput"]
            self.assertGreater(len(comp), 30_000)
            self.assertLess(len(comp), 40_000)
            self.assertTrue(comp.startswith(head))
            self.assertTrue(comp.endswith(tail))

            rec_cmd = process_payload(
                {
                    "conversationId": "cmd-5k",
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "echo big"}},
                    "output": "A" * 5000,
                    "exitCode": 0,
                },
                state_dir=Path(tmp),
            )
            self.assertTrue(rec_cmd["wasCompacted"])
            self.assertLess(len(rec_cmd["compactedOutput"]), 2048)


class TestCompactRefreshAndFreshnessV1212(unittest.TestCase):
    """Verify #162 /compact checkpoint refresh + stale warning and #165 role_prompts copy."""

    def test_compact_slash_detection_and_refresh_behavior(self) -> None:
        self.assertTrue(_is_compact_slash_command("/compact"))
        self.assertTrue(_is_compact_slash_command("/compact focus on tests"))
        self.assertTrue(_is_compact_slash_command("<USER_REQUEST>\n/compact\n</USER_REQUEST>"))
        self.assertFalse(_is_compact_slash_command("/compaction"))
        self.assertFalse(_is_compact_slash_command("/plan"))
        self.assertFalse(_is_compact_slash_command("please run /compact"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            brain = root / "brain"
            cid = "12345678-1234-4123-8123-123456789abc"
            (ws / ".agents").mkdir(parents=True)
            (brain / cid).mkdir(parents=True)
            cp_file = ws / ".agents" / "artifacts" / "checkpoints" / f"{cid}.md"

            with patch.dict(os.environ, {"AGYIS_BRAIN_DIR": str(brain)}, clear=False):
                # /plan must NOT trigger checkpoint refresh
                res_plan = evaluate_pre_invocation(
                    {"conversationId": cid, "prompt": "/plan", "workspacePath": str(ws)},
                    workspace_dir=ws,
                )
                self.assertEqual(res_plan, {"injectSteps": []})
                self.assertFalse(cp_file.exists())

                # /compact (with XML wrapper) triggers checkpoint creation and still returns empty injectSteps
                res_compact = evaluate_pre_invocation(
                    {"conversationId": cid, "prompt": "<USER_REQUEST>\n/compact\n</USER_REQUEST>", "workspacePath": str(ws)},
                    workspace_dir=ws,
                )
                self.assertEqual(res_compact, {"injectSteps": []})
                self.assertTrue(cp_file.is_file())

                # Fail-open when generate_compaction_checkpoint raises
                old_ts = time.time() - 10.0
                os.utime(cp_file, (old_ts, old_ts))
                with patch("harness.trajectory.compaction_checkpoint.generate_compaction_checkpoint", side_effect=RuntimeError("boom")):
                    res_fail = evaluate_pre_invocation(
                        {"conversationId": cid, "prompt": "/compact", "workspacePath": str(ws)},
                        workspace_dir=ws,
                    )
                self.assertEqual(res_fail, {"injectSteps": []})

    def test_post_compaction_checkpoint_freshness_warning_and_role_prompt_text(self) -> None:
        self.assertEqual(DEFAULT_CHECKPOINT_MAX_AGE_MINS, 30)
        self.assertIn("delegate=role_pinned_subagents", build_post_compaction_persona_prompt(ROLE_FLIGHT_DIRECTOR))
        self.assertNotIn("1x ", build_post_compaction_persona_prompt(ROLE_FLIGHT_DIRECTOR))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            brain = root / "brain"
            ws.mkdir()
            cid_miss = "aaaaaaaa-0000-4000-8000-000000000010"
            cid_stale = "aaaaaaaa-0000-4000-8000-000000000011"
            cid_fresh = "aaaaaaaa-0000-4000-8000-000000000012"
            for cid in (cid_miss, cid_stale, cid_fresh):
                (brain / cid).mkdir(parents=True)

            cp_dir = ws / ".agents" / "artifacts" / "checkpoints"
            cp_dir.mkdir(parents=True)
            stale_cp = cp_dir / f"{cid_stale}.md"
            stale_cp.write_text("# stale\n", encoding="utf-8")
            old_ts = time.time() - (45 * 60)
            os.utime(stale_cp, (old_ts, old_ts))

            fresh_cp = cp_dir / f"{cid_fresh}.md"
            fresh_cp.write_text("# fresh\n", encoding="utf-8")

            self.assertTrue(_is_checkpoint_stale(ws, f".agents/artifacts/checkpoints/{cid_miss}.md", None, cid_miss))
            self.assertTrue(_is_checkpoint_stale(ws, f".agents/artifacts/checkpoints/{cid_stale}.md", None, cid_stale))
            self.assertFalse(_is_checkpoint_stale(ws, f".agents/artifacts/checkpoints/{cid_fresh}.md", None, cid_fresh))

            comp_prompt = "<CONTEXT_SUMMARY>\nRESUMING MY OWN TASK\n</CONTEXT_SUMMARY>"
            with patch.dict(os.environ, {"AGYIS_BRAIN_DIR": str(brain)}, clear=False):
                res_miss = evaluate_pre_invocation(
                    {"conversationId": cid_miss, "role": ROLE_FLIGHT_DIRECTOR, "prompt": comp_prompt, "isPostCompaction": True, "workspacePath": str(ws)},
                    workspace_dir=ws,
                )
                msg_miss = res_miss["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[AGYIS:CHECKPOINT status=stale_or_missing", msg_miss)
                self.assertIn("<CONTEXT_SUMMARY>", msg_miss)

                res_stale = evaluate_pre_invocation(
                    {"conversationId": cid_stale, "role": ROLE_FLIGHT_DIRECTOR, "prompt": comp_prompt, "isPostCompaction": True, "workspacePath": str(ws)},
                    workspace_dir=ws,
                )
                msg_stale = res_stale["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[AGYIS:CHECKPOINT status=stale_or_missing", msg_stale)

                res_fresh = evaluate_pre_invocation(
                    {"conversationId": cid_fresh, "role": ROLE_FLIGHT_DIRECTOR, "prompt": comp_prompt, "isPostCompaction": True, "workspacePath": str(ws)},
                    workspace_dir=ws,
                )
                msg_fresh = res_fresh["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertNotIn("[AGYIS:CHECKPOINT", msg_fresh)


if __name__ == "__main__":
    unittest.main()
