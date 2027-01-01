# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for `agyis onboard` refresh idempotency, verification
gates, readiness preflight, pnpm v10 engine probe, `rules --lint`, branch isolation,
dirty filtering, fork PR reuse, and v1.1.2 onboard/verify contracts.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.cleanroom.obligation import ReviewedObligation
from harness.cli import main as cli_main
from harness.commands.onboard import _find_existing_open_pr, cmd_onboard
from harness.commands.onboard_gates import (
    checkout_onboarding_branch,
    commit_onboarded_files,
    run_onboard_verification,
)
from harness.commands.verify import cmd_verify
from harness.delivery import verify_zero_git_pollution
from harness.delivery.onboard_report import collect_onboard_diagnostics
from harness.delivery.projects import list_registered_projects
from harness.delivery.surfaces import lint_rule_echo
from harness.hooks.fence_classifiers import is_manifest_verified, resolve_cleanroom_ledger_path
from harness.runtime.engine_checks import _probe_cli_version, check_package_engines
from harness.runtime.hygiene_checks import check_workspace_readiness
from tests.helpers.cli import run_cli
from tests.helpers.fixtures import symlink_or_skip
from tests.helpers.git import commit_file, git_run, make_repo

pytestmark = pytest.mark.integration


def _build_typed_rea_ledger(disposition: str = "active") -> dict:
    """Build a valid REA 6.9.0 typed obligation ledger fixture."""
    bin_sha = hashlib.sha256(b"track3-sample-binary").hexdigest()
    ev_id = f"ev_{hashlib.sha256(b'track3-evidence-1').hexdigest()}"
    owner_sha = hashlib.sha256(b"track3-owner-module").hexdigest()
    ob_id = "OBL-01"
    ob = ReviewedObligation(
        obligation_id=ob_id,
        disposition=disposition,
        title="Cleanroom obligation OBL-01",
        target={
            "artifact_sha256": bin_sha,
            "application_node_id": None,
            "semantic_node_id": None,
            "location": "src/mod_1.py:fn_1",
        },
        review_evidence_ids=[ev_id],
    ).to_dict()

    return {
        "evidence_bundle": {
            "providers": [{"id": "rea", "name": "rea-agents", "version": "6.9.0"}],
            "records": [
                {
                    "evidence_id": ev_id,
                    "provider": {"id": "rea", "name": "rea-agents", "version": "6.9.0"},
                    "subject": {
                        "name": "sample.bin",
                        "digest": {"sha256": bin_sha},
                        "format": "elf",
                        "local_path": "sample.bin",
                        "architecture": "x86_64",
                    },
                    "predicate_type": "decompile",
                    "operation": "procedure_pseudo_code",
                    "confidence": "observed",
                    "authority": "shipped-artifact",
                }
            ],
            "artifacts": [{"digest": {"sha256": bin_sha}, "format": "elf"}],
            "captures": [],
            "environments": [],
            "scenarios": [],
            "unknowns": [],
        },
        "reviewed_obligations": [ob],
        "manifest": {
            "bindings": [
                {
                    "obligation_id": ob_id,
                    "owner": {
                        "module_path": "src/mod_1.py",
                        "symbol": "fn_1",
                        "owner_sha256": owner_sha,
                    },
                    "parser_type": None,
                    "original_cases": [
                        {"kind": "positive", "evidence_id": ev_id, "location": "0x1001"}
                    ],
                    "fixtures": [
                        {
                            "fixture_id": "FIX-01",
                            "case_kind": "positive",
                            "authority": "unit",
                            "evidence_ids": [ev_id],
                        }
                    ],
                    "verifier": {
                        "verifier_id": "VER-01",
                        "claim_id": "CLM-01",
                        "command": "python3 -m unittest",
                        "authority": "unit",
                        "status": "pass",
                        "result_evidence_id": ev_id,
                        "enumerated_obligation_ids": [ob_id],
                        "nondeterminism": {
                            "mode": "total-order",
                            "specification": "deterministic single-thread unit check",
                        },
                    },
                }
            ],
            "contradictions": [],
        },
    }


def _invoke_cli(argv: list[str], *, env_overrides: dict[str, str] | None = None):
    return run_cli(
        argv,
        env=env_overrides,
        main_fn=lambda a: cli_main(a, prog="agyis"),
    )


class TestOnboardRefreshAndGates(unittest.TestCase):
    """Sub-second hermetic suite for onboarding refresh, role=none, gates, and PR reuse."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._tpl_repo = cls._tpl_root / "tpl_repo"
        make_repo(cls._tpl_repo, branch="main")
        with (cls._tpl_repo / ".git" / "config").open("a", encoding="utf-8") as fh:
            fh.write("[gc]\n\tauto = 0\n[maintenance]\n\tauto = false\n")
        commit_file(cls._tpl_repo, "README.md", "# Demo\n", "init")

        cls._py_tpl = cls._tpl_root / "py_tpl"
        shutil.copytree(cls._tpl_repo, cls._py_tpl, ignore=shutil.ignore_patterns("*.lock"))
        commit_file(cls._py_tpl, "pyproject.toml", "[project]\nname='demo'\n", "add pyproject")

        cls._branch_tpl = cls._tpl_root / "branch_tpl"
        shutil.copytree(cls._tpl_repo, cls._branch_tpl, ignore=shutil.ignore_patterns("*.lock"))
        git_run(cls._branch_tpl, "checkout", "-b", "dev")
        commit_file(cls._branch_tpl, "dev_marker.txt", "from dev\n", "dev commit")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_td.cleanup()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.cfg_dir = self.root / "cfg"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _clone_tpl(self, name: str, src: Path | None = None) -> Path:
        dst = self.root / name
        shutil.copytree(src or self._tpl_repo, dst, ignore=shutil.ignore_patterns("*.lock"))
        return dst

    def test_refresh_idempotency_compact_stdout_and_last_failure_trace(self) -> None:
        repo = self._clone_tpl("refresh-repo", self._py_tpl)

        with patch("sys.stdout", new_callable=io.StringIO) as out1:
            rc1 = cmd_onboard(repo, lang="python", role="cli", commit=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc1, 0)
        d1 = json.loads(out1.getvalue())
        self.assertTrue(d1["committed"])
        self.assertEqual(git_run(repo, "log", "-1", "--pretty=%s"), "chore: onboard workspace to Agyis Harness")

        manifest_file = repo / ".agyis" / "test_manifest.json"
        first_gen_at = json.loads(manifest_file.read_text(encoding="utf-8"))["generated_at"]

        res2 = _invoke_cli(["onboard", str(repo), "--maintenance", "--json", "--config-dir", str(self.cfg_dir)])
        self.assertEqual(res2.returncode, 0)
        d2 = json.loads(res2.stdout)
        self.assertTrue(d2["refresh"])
        self.assertTrue(d2["unchanged"])
        self.assertEqual(d2["stack"], "python")
        self.assertEqual(d2["role"], "cli")
        self.assertEqual(json.loads(manifest_file.read_text(encoding="utf-8"))["generated_at"], first_gen_at)

        with patch("sys.stdout", new_callable=io.StringIO) as out_txt:
            rc3 = cmd_onboard(repo, refresh=True, config_dir=self.cfg_dir)
        self.assertEqual(rc3, 0)
        self.assertIn("Onboarding up-to-date (no changes)", out_txt.getvalue())

        (repo / "AGENTS.md").write_text("# Modified\n", encoding="utf-8")
        with patch("sys.stdout", new_callable=io.StringIO) as out4:
            rc4 = cmd_onboard(repo, refresh=True, allow_dirty=True, commit=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc4, 0)
        self.assertTrue(json.loads(out4.getvalue())["committed"])
        self.assertEqual(git_run(repo, "log", "-1", "--pretty=%s"), "chore: refresh agyis-harness onboarding")

        real_run = subprocess.run
        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=lambda cmd, *a, **kw: (
                subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
                if cmd and Path(str(cmd[0])).name == "gh"
                else real_run(cmd, *a, **kw)
            ),
        ):
            res_rep = _invoke_cli(
                ["onboard", str(repo), "--report", "--last-failure-trace", "AssertionError: boom_trace", "--json"],
                env_overrides={"AGYIS_CONFIG_DIR": str(self.cfg_dir)},
            )
        self.assertEqual(res_rep.returncode, 0)
        self.assertEqual(json.loads(res_rep.stdout)["diagnostics"]["last_failure_trace"], "AssertionError: boom_trace")

    def test_init_and_onboard_persist_stack_role_and_diagnose_warnings(self) -> None:
        repo = self._clone_tpl("persist-repo")
        (repo / ".agyis").mkdir()
        (repo / ".agyis" / "config.json").write_text(json.dumps({"rea": True}, indent=2) + "\n", encoding="utf-8")
        (repo / ".git" / "info" / "exclude").write_text(".agyis/\n", encoding="utf-8")

        res_init = _invoke_cli(["init", str(repo), "-s", "rust", "-r", "library", "--config-dir", str(self.cfg_dir)])
        self.assertEqual(res_init.returncode, 0)
        cfg = json.loads((repo / ".agyis" / "config.json").read_text(encoding="utf-8"))
        self.assertTrue(cfg["rea"])
        self.assertEqual(cfg["stack"], "rust")
        self.assertEqual(cfg["role"], "library")

        fake_diag = {
            "collected_at": "2026-01-01T00:00:00Z",
            "workspace": str(repo),
            "subproject": None,
            "subproject_path": str(repo),
            "agyis_version": "1.2.2",
            "python_runtime": {"version": "3.14.0", "implementation": "CPython", "executable": "python3"},
            "os_summary": {"system": "Linux", "release": "6.0", "machine": "x86_64", "systemd": {}},
            "doctor_checks": {"engine_checks": {"status": "OK"}, "duplicate_skills": {"status": "OK"}, "hooks_health": {"status": "OK"}},
            "topology": {"current_branch": "main", "repo_slug": None},
            "test_manifest": {"exists": False},
            "last_failure_trace": None,
            "readiness_warnings": ["Missing node_modules dependencies"],
        }
        with patch("harness.delivery.onboard_report.collect_onboard_diagnostics", return_value=fake_diag):
            res_diag = _invoke_cli(
                ["onboard", str(repo), "--diagnose", "--json"],
                env_overrides={"AGYIS_CONFIG_DIR": str(self.cfg_dir)},
            )
        self.assertEqual(res_diag.returncode, 0)
        self.assertEqual(json.loads(res_diag.stdout)["readiness_warnings"], ["Missing node_modules dependencies"])

    def test_stderr_tail_no_test_script_skip_and_unconfigured_node_test_files_fail(self) -> None:
        fail_repo = self._clone_tpl("verify-fail-stderr")
        (fail_repo / "tests").mkdir()
        (fail_repo / "tests" / "test_boom.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('unique_failure_marker_xyz')\n",
            encoding="utf-8",
        )
        res_fail = _invoke_cli(["onboard", str(fail_repo), "--allow-dirty", "--verify", "--config-dir", str(self.cfg_dir)])
        self.assertEqual(res_fail.returncode, 1)
        self.assertIn("unique_failure_marker_xyz", res_fail.stderr)

        skip_repo = self.root / "no-test-script-repo"
        skip_repo.mkdir()
        (skip_repo / "package.json").write_text(json.dumps({"name": "app", "scripts": {"build": "vite build"}}), encoding="utf-8")
        (skip_repo / ".agyis").mkdir()
        (skip_repo / ".agyis" / "test_manifest.json").write_text(
            json.dumps({"full_command": None, "reason": "no_test_script", "tiers": {"tier_2b_full": {"supported": False, "command": None}}}),
            encoding="utf-8",
        )
        res = run_onboard_verification(skip_repo, dry_run=False)
        self.assertTrue(res["passed"])
        self.assertTrue(res["skipped"])
        self.assertEqual(res["reason"], "no_test_script")

        unconfigured_repo = self._clone_tpl("unconfigured-tsx-repo")
        (unconfigured_repo / "package.json").write_text(
            json.dumps({"name": "web-app", "scripts": {"build": "vite build"}}),
            encoding="utf-8",
        )
        (unconfigured_repo / "src" / "components").mkdir(parents=True)
        (unconfigured_repo / "src" / "components" / "Button.test.tsx").write_text(
            "export const ok = true;\n",
            encoding="utf-8",
        )
        res_tsx = _invoke_cli(
            ["onboard", str(unconfigured_repo), "--allow-dirty", "--verify", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(res_tsx.returncode, 1)
        tsx_payload = json.loads(res_tsx.stdout)
        self.assertFalse(tsx_payload["success"])
        self.assertEqual(tsx_payload["verification"]["status"], "no_executable_runner")

    def test_branch_head_default_base_branch_validation_and_switched_flag(self) -> None:
        repo = self._clone_tpl("branch-start-repo", self._branch_tpl)

        with patch("sys.stdout", new_callable=io.StringIO) as out_head:
            rc_head = cmd_onboard(repo, create_branch="feat/from-head", json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc_head, 0)
        self.assertTrue(json.loads(out_head.getvalue())["switched_branch"])
        self.assertTrue((repo / "dev_marker.txt").is_file())

        with patch("sys.stdout", new_callable=io.StringIO) as out_same:
            rc_same = cmd_onboard(repo, allow_dirty=True, create_branch="feat/from-head", config_dir=self.cfg_dir)
        self.assertEqual(rc_same, 0)
        self.assertNotIn("Switched to onboarding branch", out_same.getvalue())

        with patch("sys.stdout", new_callable=io.StringIO) as out_bad_base:
            rc_bad_base = cmd_onboard(repo, allow_dirty=True, base_branch="does-not-exist", json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc_bad_base, 1)
        self.assertIn("does-not-exist", json.loads(out_bad_base.getvalue())["error"])

        with patch("sys.stdout", new_callable=io.StringIO) as out_main:
            rc_main = cmd_onboard(repo, allow_dirty=True, base_branch="main", create_branch="feat/from-main", json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc_main, 0)
        self.assertTrue(json.loads(out_main.getvalue())["switched_branch"])
        self.assertFalse((repo / "dev_marker.txt").exists())

    def test_dirty_filters_harness_files_and_commits_tracked_config(self) -> None:
        repo = self._clone_tpl("dirty-filter-repo")
        commit_file(repo, ".agyis/config.json", '{"rea": false}\n', "track config")

        (repo / "AGENTS.md").write_text("# Old\n", encoding="utf-8")
        (repo / ".agents" / "skills" / "temp-skill").mkdir(parents=True)
        (repo / ".agents" / "skills" / "temp-skill" / "SKILL.md").write_text("# Temp\n", encoding="utf-8")

        with patch("sys.stderr", new_callable=io.StringIO) as err_buf, \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            rc = cmd_onboard(repo, allow_dirty=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc, 0)
        self.assertNotIn("untracked file", err_buf.getvalue().lower())
        data = json.loads(out_buf.getvalue())
        self.assertIsNone(data["untracked_warning"])
        self.assertIsNone(data["safety_patch"])
        self.assertFalse((repo / ".agents" / "artifacts" / "pre_onboard_safety.patch").exists())

        (repo / ".agyis" / "config.json").write_text('{"rea": true}\n', encoding="utf-8")
        committed, sha, err = commit_onboarded_files(repo, None, False, refresh=True)
        self.assertTrue(committed, msg=err)
        self.assertIsNotNone(sha)
        committed_files = git_run(repo, "show", "--name-only", "--format=", "HEAD")
        self.assertIn(".agyis/config.json", committed_files)

    def test_pr_reuse_failure_exit_standalone_skills_and_fork_head_matching(self) -> None:
        cfg = self.root / "standalone_cfg"
        standalone_py = cfg / "skills" / "agyis-stack-standards"
        standalone_py.mkdir(parents=True)
        (standalone_py / "SKILL.md").write_text("# Standalone Stack Standards\n", encoding="utf-8")

        repo = self._clone_tpl("pr-reuse-repo")
        git_run(repo, "checkout", "-b", "feat/onboard")

        with patch("sys.stdout", new_callable=io.StringIO) as out_txt:
            rc_txt = cmd_onboard(repo, skills=["agyis-stack-standards"], config_dir=cfg)
        self.assertEqual(rc_txt, 0)
        self.assertFalse((repo / ".agents" / "skills" / "agyis-stack-standards").exists())
        self.assertIn("0 workspace overrides (1 inherited from global plugin)", out_txt.getvalue())

        real_run = subprocess.run

        def _mock_pr_list(cmd, *a, **kw):
            if cmd and Path(str(cmd[0])).name == "git" and len(cmd) > 1 and cmd[1] == "push":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if cmd and cmd[:3] == ["gh", "pr", "list"]:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps([{"number": 77, "url": "https://github.com/o/r/pull/77"}]), stderr=""
                )
            return real_run(cmd, *a, **kw)

        with patch("harness.commands.onboard.subprocess.run", side_effect=_mock_pr_list), \
             patch("harness.commands.onboard.create_pull_request") as mock_create_pr, \
             patch("sys.stdout", new_callable=io.StringIO) as out_pr:
            rc_reuse = cmd_onboard(repo, allow_dirty=True, open_pr=True, no_verify=True, json_output=True, config_dir=cfg)
        self.assertEqual(rc_reuse, 0)
        mock_create_pr.assert_not_called()
        pr_data = json.loads(out_pr.getvalue())
        self.assertTrue(pr_data["pr_opened"])
        self.assertTrue(pr_data["pr_reused"])
        self.assertEqual(pr_data["pr_url"], "https://github.com/o/r/pull/77")

        def _mock_pr_empty(cmd, *a, **kw):
            if cmd and Path(str(cmd[0])).name == "git" and len(cmd) > 1 and cmd[1] == "push":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if cmd and cmd[:3] == ["gh", "pr", "list"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
            return real_run(cmd, *a, **kw)

        with patch("harness.commands.onboard.subprocess.run", side_effect=_mock_pr_empty), \
             patch("harness.commands.onboard.commit_onboarded_files", return_value=(False, None, None)), \
             patch("harness.commands.onboard.create_pull_request", return_value=(False, "gh auth missing")), \
             patch("sys.stdout", new_callable=io.StringIO) as out_fail:
            rc_fail = cmd_onboard(repo, allow_dirty=True, open_pr=True, no_verify=True, json_output=True, config_dir=cfg)
        self.assertEqual(rc_fail, 1)
        self.assertFalse(json.loads(out_fail.getvalue())["success"])

        seen_heads: list[str] = []

        def _capture_head(cmd, *a, **kw):
            if "--head" in cmd:
                seen_heads.append(cmd[cmd.index("--head") + 1])
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps([{"number": 88, "url": "https://github.com/up/r/pull/88"}]), stderr="")

        with patch("harness.commands.onboard.subprocess.run", side_effect=_capture_head):
            res_fork = _find_existing_open_pr(repo, "feat/onboard", "up/r", fork_owner="alice", requires_fork=True)
            res_fallback = _find_existing_open_pr(repo, "feat/onboard", "up/r", fork_owner=None, requires_fork=True)
        self.assertEqual(res_fork, (88, "https://github.com/up/r/pull/88"))
        self.assertEqual(res_fallback, (88, "https://github.com/up/r/pull/88"))
        self.assertEqual(seen_heads, ["alice:feat/onboard", "feat/onboard"])

        unborn = self.root / "unborn-repo"
        unborn.mkdir()
        git_run(unborn, "init", "-b", "main")
        err_unborn = checkout_onboarding_branch(unborn, "chore/onboard", "HEAD")
        self.assertIsNone(err_unborn)
        self.assertEqual(git_run(unborn, "symbolic-ref", "--short", "HEAD"), "chore/onboard")


class TestWorkspaceReadinessAndLint(unittest.TestCase):
    """Covers readiness preflight, pnpm v10 workspace probe fallback, and consumer rules --lint."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_readiness_missing_node_modules_and_stale_husky_hook(self) -> None:
        ws = self.root / "node-repo"
        hooks = ws / ".git" / "hooks"
        hooks.mkdir(parents=True)
        (ws / "package.json").write_text(
            json.dumps({"name": "app", "dependencies": {"react": "^19.0.0"}, "packageManager": "pnpm@10.0.0"}),
            encoding="utf-8",
        )
        (ws / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
        (hooks / "pre-commit.sample").write_text("# husky.sh ignored sample\n", encoding="utf-8")
        (hooks / "pre-commit").write_text('#!/bin/sh\n. "$(dirname "$0")/husky.sh"\n', encoding="utf-8")

        res = check_workspace_readiness(ws, git_root=ws)
        self.assertEqual(res["status"], "WARNING")
        by_code = {w["code"]: w for w in res["warnings"]}
        self.assertIn("MISSING_NODE_MODULES", by_code)
        self.assertIn("pnpm install", by_code["MISSING_NODE_MODULES"]["remediation"])
        self.assertIn("STALE_HUSKY_V4_HOOK", by_code)
        self.assertIn("pnpm install", by_code["STALE_HUSKY_V4_HOOK"]["remediation"])
        self.assertIn("--no-verify", by_code["STALE_HUSKY_V4_HOOK"]["remediation"])

        (ws / "node_modules" / "husky").mkdir(parents=True)
        ok_res = check_workspace_readiness(ws, git_root=ws)
        self.assertEqual(ok_res["status"], "OK")
        self.assertEqual(ok_res["warnings"], [])

    def test_readiness_missing_python_env_lockfile_and_src_pkg(self) -> None:
        ws_lock = self.root / "py-lock"
        ws_lock.mkdir()
        (ws_lock / "pyproject.toml").write_text('[project]\nname = "demo-pkg"\nversion = "0.1.0"\n', encoding="utf-8")
        (ws_lock / "uv.lock").write_text("version = 1\n", encoding="utf-8")

        res = check_workspace_readiness(ws_lock)
        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["warnings"][0]["code"], "MISSING_PYTHON_ENV")
        self.assertIn("uv sync", res["warnings"][0]["remediation"])

        (ws_lock / ".venv").mkdir()
        self.assertEqual(check_workspace_readiness(ws_lock)["status"], "OK")

        ws_src = self.root / "py-src"
        (ws_src / "src" / "uninstalled_demo_pkg").mkdir(parents=True)
        (ws_src / "src" / "uninstalled_demo_pkg" / "__init__.py").write_text("", encoding="utf-8")
        (ws_src / "pyproject.toml").write_text('[project]\nname = "uninstalled-demo-pkg"\nversion = "0.1.0"\n', encoding="utf-8")
        res_src = check_workspace_readiness(ws_src)
        self.assertEqual(res_src["status"], "WARNING")
        self.assertEqual(res_src["warnings"][0]["code"], "MISSING_PYTHON_ENV")

    def test_collect_diagnostics_wires_readiness_for_subproject(self) -> None:
        repo = self.root / "mono"
        sub = repo / "packages" / "web"
        (repo / ".git" / "hooks").mkdir(parents=True)
        (repo / ".git" / "hooks" / "pre-commit").write_text(". husky.sh\n", encoding="utf-8")
        sub.mkdir(parents=True)
        (sub / "package.json").write_text(json.dumps({"name": "web", "devDependencies": {"vitest": "^2.0.0"}}), encoding="utf-8")

        with patch("harness.delivery.onboard_report._probe_systemd_summary", return_value={"available": False, "version": None}):
            diag = collect_onboard_diagnostics(repo, subproject="packages/web", include_doctor=False)
        codes = {w["code"] for w in diag["readiness_warnings"]}
        self.assertIn("MISSING_NODE_MODULES", codes)
        self.assertIn("STALE_HUSKY_V4_HOOK", codes)
        self.assertEqual(diag["readiness"]["status"], "WARNING")

        from harness.commands.onboard_gates import collect_onboard_readiness_warnings

        gate_warnings = collect_onboard_readiness_warnings(
            {"status": "OK"}, None, None, None, subproject_path=sub, git_root=repo,
        )
        joined_gate_warnings = "\n".join(gate_warnings)
        self.assertIn("MISSING_NODE_MODULES", joined_gate_warnings)
        self.assertIn("STALE_HUSKY_V4_HOOK", joined_gate_warnings)

    def test_pnpm_v10_workspace_failure_retries_in_isolated_tmpdir(self) -> None:
        ws = self.root / "pnpm-v10-ws"
        ws.mkdir()
        (ws / "package.json").write_text(
            json.dumps({"name": "ws-app", "engines": {"pnpm": ">=10.0.0"}, "packageManager": "pnpm@10.0.0"}),
            encoding="utf-8",
        )
        (ws / "pnpm-workspace.yaml").write_text("ignoredBuiltDependencies:\n  - esbuild\n", encoding="utf-8")
        pnpm_err = "ERR_PNPM_INVALID_WORKSPACE_CONFIGURATION  pnpm-workspace.yaml missing packages"

        def mock_run(cmd, *args, **kwargs):
            cwd = kwargs.get("cwd")
            if str(cmd[0]).endswith("pnpm"):
                if cwd == str(ws):
                    return MagicMock(returncode=1, stdout="", stderr=pnpm_err)
                return MagicMock(returncode=0, stdout="10.6.5\n", stderr="")
            return MagicMock(returncode=1, stdout="", stderr="")

        with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("subprocess.run", side_effect=mock_run):
            binary, ver = _probe_cli_version("pnpm", workspace_root=ws)
            res = check_package_engines(ws)

        self.assertEqual(binary, "/usr/bin/pnpm")
        self.assertEqual(ver, "10.6.5")
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["fix_hints"], [])
        self.assertEqual(res["checks"][0]["installed"], "10.6.5")
        self.assertEqual(res["checks"][0]["probe_stderr"], pnpm_err)
        self.assertEqual(len(res["workspace_warnings"]), 1)
        self.assertIn("ERR_PNPM_INVALID_WORKSPACE_CONFIGURATION", res["workspace_warnings"][0])
        self.assertIn("pnpm-workspace.yaml", res["details"])

    def test_pnpm_failure_in_both_workspace_and_tmpdir_captures_stderr(self) -> None:
        ws = self.root / "pnpm-broken"
        ws.mkdir()
        (ws / "package.json").write_text(json.dumps({"name": "broken", "engines": {"pnpm": ">=10.0.0"}}), encoding="utf-8")

        with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="fatal binary error")):
            res = check_package_engines(ws)

        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["checks"][0]["probe_stderr"], "fatal binary error")
        self.assertIn("fatal binary error", res["checks"][0]["message"])

    def test_lint_rule_echo_scans_consumer_workspace_rules_and_agents_md(self) -> None:
        ws = self.root / "consumer-ws"
        (ws / ".agents" / "rules").mkdir(parents=True)
        (ws / "rules").mkdir(parents=True)
        (ws / ".agents" / "rules" / "AGENTS.md").write_text("Empirical Verification & Clean-Room Testing\n", encoding="utf-8")
        (ws / "rules" / "extra.md").write_text("Epistemic Honesty & Observed Evidence\n", encoding="utf-8")
        (ws / "AGENTS.md").write_text("Surgical Contiguous Edits Invariant (99.9% Tool Success)\n", encoding="utf-8")

        res = lint_rule_echo(ws)
        self.assertFalse(res["clean"])
        self.assertEqual(res["files_scanned"], 3)
        self.assertEqual(len(res["echoes"]), 3)

        clean_ws = self.root / "clean-consumer"
        (clean_ws / ".agents" / "rules").mkdir(parents=True)
        (clean_ws / ".agents" / "rules" / "AGENTS.md").write_text("# Project Specific Rules\n", encoding="utf-8")
        target_md = self.root / "external.md"
        target_md.write_text("Empirical Verification & Clean-Room Testing\n", encoding="utf-8")
        symlink_or_skip(self, clean_ws / "AGENTS.md", target_md)

        clean_res = lint_rule_echo(clean_ws)
        self.assertTrue(clean_res["clean"])
        self.assertEqual(clean_res["files_scanned"], 1)

    def test_readiness_hoisted_monorepo_subproject_and_permission_error(self) -> None:
        repo = self.root / "hoisted-mono"
        web_sub = repo / "packages" / "web"
        api_sub = repo / "services" / "api"
        (repo / ".git" / "hooks").mkdir(parents=True)
        (repo / "node_modules").mkdir()
        (repo / ".venv").mkdir()
        web_sub.mkdir(parents=True)
        (web_sub / "package.json").write_text(
            json.dumps({"name": "web", "dependencies": {"react": "^19.0.0"}}),
            encoding="utf-8",
        )
        api_sub.mkdir(parents=True)
        (api_sub / "pyproject.toml").write_text('[project]\nname = "api"\nversion = "0.1.0"\n', encoding="utf-8")
        (api_sub / "uv.lock").write_text("version = 1\n", encoding="utf-8")

        web_res = check_workspace_readiness(web_sub, git_root=repo)
        self.assertEqual(web_res["status"], "OK")
        self.assertEqual(web_res["warnings"], [])

        api_res = check_workspace_readiness(api_sub, git_root=repo)
        self.assertEqual(api_res["status"], "OK")
        self.assertEqual(api_res["warnings"], [])

        with patch.object(Path, "iterdir", side_effect=PermissionError("permission denied")):
            perm_res = check_workspace_readiness(web_sub, git_root=repo)
        self.assertEqual(perm_res["status"], "OK")


class TestV112OnboardAndVerify(unittest.TestCase):
    """Hermetic verification suite for v1.1.2 Track 3 onboard and verify behavior."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._tpl_repo = cls._tpl_root / "tpl_repo"
        make_repo(cls._tpl_repo, branch="main")
        commit_file(cls._tpl_repo, "README.md", "# Demo\n", "Initial commit")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_td.cleanup()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.ws = Path(self._td.name).resolve()
        self.cfg_dir = self.ws / "isolated_cfg"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        self._orig_state = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.state_dir = self.ws / ".state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

    def tearDown(self) -> None:
        if self._orig_state is None:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        else:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self._orig_state
        self._td.cleanup()

    def _clone_repo(self, name: str) -> Path:
        dst = self.ws / name
        shutil.copytree(self._tpl_repo, dst, ignore=shutil.ignore_patterns("*.lock"))
        return dst

    def test_onboard_dry_run_preserves_real_current_branch(self) -> None:
        """cmd_onboard --dry-run must report true checked-out current_branch while reporting planned/created_branch."""
        repo = self._clone_repo("dry-branch-repo")

        with patch("sys.stdout", new_callable=io.StringIO) as out_json:
            code = cmd_onboard(
                repo,
                create_branch="chore/onboard-preview",
                dry_run=True,
                json_output=True,
                config_dir=self.cfg_dir,
            )
        self.assertEqual(code, 0)
        payload = json.loads(out_json.getvalue())
        self.assertEqual(payload["topology"]["current_branch"], "main")
        self.assertEqual(payload["topology"]["pr_head_branch"], "main")
        self.assertEqual(payload["topology"]["planned_branch"], "chore/onboard-preview")
        self.assertEqual(payload["planned_branch"], "chore/onboard-preview")
        self.assertEqual(payload["created_branch"], "chore/onboard-preview")

        with patch("sys.stdout", new_callable=io.StringIO) as out_txt:
            code_txt = cmd_onboard(
                repo,
                create_branch="chore/onboard-preview",
                dry_run=True,
                json_output=False,
                config_dir=self.cfg_dir,
            )
        self.assertEqual(code_txt, 0)
        txt = out_txt.getvalue()
        self.assertIn("Current branch: main", txt)
        self.assertIn("[dry-run] Would checkout onboarding branch: chore/onboard-preview", txt)

        self.assertEqual(git_run(repo, "branch", "--show-current"), "main")

    def test_onboard_auto_writes_test_manifest_without_mutating_package_json(self) -> None:
        """cmd_onboard generates .agyis/test_manifest.json (git-excluded) and leaves package.json intact."""
        repo = self._clone_repo("node-manifest-repo")
        pkg_original = (
            '{\n'
            '    "name": "app-demo",\n'
            '    "packageManager": "pnpm@10.0.0",\n'
            '    "scripts": {\n'
            '        "test": "vitest run"\n'
            '    },\n'
            '    "devDependencies": {\n'
            '        "vitest": "^2.0.0"\n'
            '    }\n'
            '}\n'
        )
        commit_file(repo, "package.json", pkg_original, "add package.json")

        with patch("sys.stdout", new_callable=io.StringIO) as out_dry:
            code_dry = cmd_onboard(repo, dry_run=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(code_dry, 0)
        dry_data = json.loads(out_dry.getvalue())
        self.assertFalse((repo / ".agyis" / "test_manifest.json").exists())
        self.assertTrue(dry_data["test_manifest"]["planned"])
        self.assertFalse(dry_data["test_manifest"]["generated"])

        with patch("sys.stdout", new_callable=io.StringIO) as out_live:
            code_live = cmd_onboard(repo, dry_run=False, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(code_live, 0)
        live_data = json.loads(out_live.getvalue())
        manifest_file = repo / ".agyis" / "test_manifest.json"
        self.assertTrue(manifest_file.is_file())
        self.assertEqual((repo / "package.json").read_text(encoding="utf-8"), pkg_original)
        self.assertTrue(live_data["test_manifest"]["generated"])
        self.assertEqual(live_data["test_manifest"]["package_manager"], "pnpm")
        self.assertEqual(live_data["test_manifest"]["framework"], "vitest")

        self.assertNotIn(".agyis/", git_run(repo, "status", "--short"))
        self.assertEqual(verify_zero_git_pollution(repo), [])

    def test_onboard_surfaces_engine_check_warning_without_crashing(self) -> None:
        """cmd_onboard surfaces engine_check warnings and fix hints on Node/pnpm mismatch."""
        repo = self._clone_repo("engine-mismatch-repo")
        commit_file(
            repo,
            "package.json",
            json.dumps({
                "name": "engine-mismatch",
                "engines": {"node": ">=20.0.0", "pnpm": ">=10.0.0"},
                "packageManager": "pnpm@10.0.0",
                "scripts": {"test": "node --test"},
            }),
            "add package.json",
        )

        real_run = subprocess.run

        def _fake_run(cmd, *args, **kwargs):
            bin_name = Path(str(cmd[0])).name if cmd else ""
            if len(cmd) == 2 and cmd[1] == "--version":
                if bin_name == "node":
                    return subprocess.CompletedProcess(cmd, 0, stdout="v22.14.0\n", stderr="")
                if bin_name == "pnpm":
                    return subprocess.CompletedProcess(cmd, 0, stdout="9.15.9\n", stderr="")
            return real_run(cmd, *args, **kwargs)

        with patch("harness.runtime.engine_checks.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("harness.runtime.engine_checks.subprocess.run", side_effect=_fake_run), \
             patch("sys.stdout", new_callable=io.StringIO) as out_json:
            code = cmd_onboard(repo, dry_run=True, json_output=True, config_dir=self.cfg_dir)

        self.assertEqual(code, 0)
        data = json.loads(out_json.getvalue())
        self.assertEqual(data["engine_check"]["status"], "ERROR")
        self.assertTrue(any("9.15.9" in iss and ">=10.0.0" in iss for iss in data["engine_check"]["issues"]))
        self.assertIn("corepack enable", data["engine_check"]["fix_hints"])

        with patch("harness.runtime.engine_checks.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("harness.runtime.engine_checks.subprocess.run", side_effect=_fake_run), \
             patch("sys.stdout", new_callable=io.StringIO) as out_txt:
            code_txt = cmd_onboard(repo, dry_run=True, json_output=False, config_dir=self.cfg_dir)

        self.assertEqual(code_txt, 0)
        txt = out_txt.getvalue()
        self.assertIn("Engine Check (ERROR):", txt)
        self.assertIn("corepack enable", txt)

    def test_onboard_ensure_project_registers_in_isolated_config_dir(self) -> None:
        """cmd_onboard --ensure-project registers Antigravity project via CLI and direct call."""
        repo = self._clone_repo("proj-reg-repo")

        res_dry = _invoke_cli(
            ["onboard", str(repo), "--ensure-project", "--dry-run", "--json"],
            env_overrides={"AGYIS_CONFIG_DIR": str(self.cfg_dir)},
        )
        self.assertEqual(res_dry.returncode, 0)
        dry_data = json.loads(res_dry.stdout)
        self.assertEqual(dry_data["project_registry"]["action"], "would_create")
        self.assertEqual(list_registered_projects(config_dir=self.cfg_dir), [])

        with patch("sys.stdout", new_callable=io.StringIO) as out_live:
            code_live = cmd_onboard(
                repo,
                ensure_project=True,
                dry_run=False,
                json_output=True,
                config_dir=self.cfg_dir,
            )
        self.assertEqual(code_live, 0)
        live_data = json.loads(out_live.getvalue())
        self.assertEqual(live_data["project_registry"]["action"], "created")
        proj_file = Path(live_data["project_registry"]["project_file"])
        self.assertTrue(proj_file.is_file())
        self.assertTrue(proj_file.resolve().is_relative_to(self.cfg_dir.resolve()))
        projects = list_registered_projects(config_dir=self.cfg_dir)
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["id"], live_data["project_registry"]["project_id"])

        with patch("sys.stdout", new_callable=io.StringIO) as out_again:
            code_again = cmd_onboard(
                repo,
                allow_dirty=True,
                ensure_project=True,
                dry_run=False,
                json_output=False,
                config_dir=self.cfg_dir,
            )
        self.assertEqual(code_again, 0)
        self.assertIn("Project Registry: already registered", out_again.getvalue())
        self.assertEqual(len(list_registered_projects(config_dir=self.cfg_dir)), 1)

    def test_onboard_inherits_rea_from_workspace_config(self) -> None:
        """cmd_onboard inherits rea: true from .agyis/config.json in dry-run and live."""
        repo = self._clone_repo("rea-inherit-repo")
        (repo / ".agyis").mkdir()
        (repo / ".agyis" / "config.json").write_text(
            json.dumps({"rea": True}, indent=2) + "\n",
            encoding="utf-8",
        )
        (repo / ".git" / "info" / "exclude").write_text(".agyis/\n", encoding="utf-8")

        with patch("harness.runtime.healing.provision_rea_skill") as mock_prov, \
             patch("sys.stdout", new_callable=io.StringIO) as out_dry:
            code_dry = cmd_onboard(repo, dry_run=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(code_dry, 0)
        dry_data = json.loads(out_dry.getvalue())
        self.assertTrue(dry_data["rea"])
        mock_prov.assert_not_called()
        self.assertFalse((repo / "AGENTS.md").exists())

        with patch("harness.runtime.healing.provision_rea_skill") as mock_prov_live, \
             patch("sys.stdout", new_callable=io.StringIO) as out_live:
            code_live = cmd_onboard(repo, dry_run=False, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(code_live, 0)
        live_data = json.loads(out_live.getvalue())
        self.assertTrue(live_data["rea"])
        mock_prov_live.assert_called_once()
        agents_md = (repo / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("agyis verify --spec", agents_md)
        self.assertTrue((repo / ".agents" / "ledger").is_dir())

    def test_verify_and_is_manifest_verified_accept_obligations_json(self) -> None:
        """agyis verify and is_manifest_verified support .agents/ledger/obligations.json alongside obligation_ledger.json and manifest.json."""
        ws_typed = self.ws / "verify-typed-obligations"
        ledger_dir = ws_typed / ".agents" / "ledger"
        ledger_dir.mkdir(parents=True)
        obligations_file = ledger_dir / "obligations.json"
        obligations_file.write_text(json.dumps(_build_typed_rea_ledger("active"), indent=2), encoding="utf-8")

        self.assertEqual(resolve_cleanroom_ledger_path(ws_typed), obligations_file.resolve())
        self.assertTrue(is_manifest_verified(ws_typed))

        args_typed = argparse.Namespace(workspace=ws_typed, spec=False, json=True, scaffold=False)
        out_typed = io.StringIO()
        with patch("shutil.which", return_value=None), patch("sys.stdout", out_typed):
            code_typed = cmd_verify(args_typed)
        self.assertEqual(code_typed, 0)
        res_typed = json.loads(out_typed.getvalue())
        self.assertEqual(res_typed["status"], "verified")
        self.assertEqual(res_typed["manifest_path"], str(obligations_file.resolve()))
        self.assertTrue(res_typed["manifest_verified"])

        obligations_file.write_text(json.dumps(_build_typed_rea_ledger("blocked"), indent=2), encoding="utf-8")
        self.assertFalse(is_manifest_verified(ws_typed))

        ws_legacy = self.ws / "verify-legacy-obligations"
        legacy_dir = ws_legacy / ".agents" / "ledger"
        legacy_dir.mkdir(parents=True)
        legacy_file = legacy_dir / "obligations.json"
        legacy_file.write_text(
            json.dumps({
                "status": "verified",
                "evidence_hash": "b" * 64,
                "obligations": [{"id": "OBL-01", "status": "satisfied"}],
            }),
            encoding="utf-8",
        )
        self.assertTrue(is_manifest_verified(ws_legacy))

        args_legacy = argparse.Namespace(workspace=ws_legacy, spec=False, json=True, scaffold=False)
        out_legacy = io.StringIO()
        with patch("shutil.which", return_value="/usr/bin/rea"), patch("sys.stdout", out_legacy):
            code_legacy = cmd_verify(args_legacy)
        self.assertEqual(code_legacy, 0)
        res_legacy = json.loads(out_legacy.getvalue())
        self.assertEqual(res_legacy["status"], "verified")
        self.assertTrue(res_legacy["manifest_verified"])

        (legacy_dir / "obligation_ledger.json").write_text("{}", encoding="utf-8")
        self.assertEqual(
            resolve_cleanroom_ledger_path(ws_legacy),
            (legacy_dir / "obligation_ledger.json").resolve(),
        )
        self.assertFalse(is_manifest_verified(ws_legacy))

    def test_onboard_verify_guards_npx_without_network_download(self) -> None:
        """run_onboard_verification injects --no-install on npx commands so --verify never triggers downloads."""
        repo = self.ws / "npx-guard-repo"
        repo.mkdir(parents=True)
        (repo / "package.json").write_text(
            json.dumps({"devDependencies": {"@playwright/test": "^1.50.0"}}),
            encoding="utf-8",
        )

        seen_cmds: list[list[str]] = []
        seen_envs: list[dict] = []

        def _mock_npx(cmd, *args, **kwargs):
            seen_cmds.append(list(cmd))
            seen_envs.append(dict(kwargs.get("env") or {}))
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="npx: could not determine executable to run")

        with patch("harness.commands.onboard_gates.subprocess.run", side_effect=_mock_npx):
            res = run_onboard_verification(repo, dry_run=False)

        self.assertFalse(res["passed"])
        self.assertEqual(res["exit_code"], 1)
        if os.name == "nt":
            self.assertEqual(len(seen_cmds), 1)
            self.assertEqual(Path(seen_cmds[0][0]).stem.lower(), "npx")
            self.assertEqual(seen_cmds[0][1:], ["--no-install", "playwright", "test"])
        else:
            self.assertEqual(seen_cmds, [["npx", "--no-install", "playwright", "test"]])
        self.assertEqual(seen_envs[0].get("NPM_CONFIG_YES"), "false")


if __name__ == "__main__":
    unittest.main()
