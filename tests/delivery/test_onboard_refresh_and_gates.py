# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for `agyis onboard` refresh idempotency, verification
gates, `--role none` suppression, branch isolation, dirty filtering, and fork PR reuse.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.commands.onboard import _find_existing_open_pr, cmd_onboard
from harness.commands.onboard_gates import (
    checkout_onboarding_branch,
    commit_onboarded_files,
    run_onboard_verification,
)


def _run_cli(argv: list[str], *, env_overrides: dict[str, str] | None = None) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with (
        patch.dict(os.environ, env_overrides or {}, clear=False),
        contextlib.redirect_stdout(out_buf),
        contextlib.redirect_stderr(err_buf),
    ):
        rc = cli_main(argv, prog="agyis")
    return rc, out_buf.getvalue(), err_buf.getvalue()


class TestOnboardRefreshAndGates(unittest.TestCase):
    """Sub-second hermetic suite for onboarding refresh, role=none, gates, and PR reuse."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._tpl_repo = cls._tpl_root / "tpl_repo"
        cls._tpl_repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main"], cwd=cls._tpl_repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with (cls._tpl_repo / ".git" / "config").open("a", encoding="utf-8") as fh:
            fh.write("[user]\n\tname = Tester\n\temail = tester@example.com\n")
        (cls._tpl_repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=cls._tpl_repo, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=cls._tpl_repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        cls._py_tpl = cls._tpl_root / "py_tpl"
        shutil.copytree(cls._tpl_repo, cls._py_tpl)
        (cls._py_tpl / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
        subprocess.run(["git", "add", "pyproject.toml"], cwd=cls._py_tpl, check=True)
        subprocess.run(["git", "commit", "-m", "add pyproject"], cwd=cls._py_tpl, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        cls._branch_tpl = cls._tpl_root / "branch_tpl"
        shutil.copytree(cls._tpl_repo, cls._branch_tpl)
        subprocess.run(["git", "checkout", "-b", "dev"], cwd=cls._branch_tpl, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (cls._branch_tpl / "dev_marker.txt").write_text("from dev\n", encoding="utf-8")
        subprocess.run(["git", "add", "dev_marker.txt"], cwd=cls._branch_tpl, check=True)
        subprocess.run(["git", "commit", "-m", "dev commit"], cwd=cls._branch_tpl, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
        shutil.copytree(src or self._tpl_repo, dst)
        return dst

    def test_refresh_idempotency_compact_stdout_and_last_failure_trace(self) -> None:
        repo = self._clone_tpl("refresh-repo", self._py_tpl)

        with patch("sys.stdout", new_callable=io.StringIO) as out1:
            rc1 = cmd_onboard(repo, lang="python", role="cli", commit=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc1, 0)
        d1 = json.loads(out1.getvalue())
        self.assertTrue(d1["committed"])
        msg1 = subprocess.check_output(["git", "log", "-1", "--pretty=%s"], cwd=repo, text=True).strip()
        self.assertEqual(msg1, "chore: onboard workspace to Agyis Harness")

        manifest_file = repo / ".agyis" / "test_manifest.json"
        first_gen_at = json.loads(manifest_file.read_text(encoding="utf-8"))["generated_at"]

        rc2, out2, _ = _run_cli(
            ["onboard", str(repo), "--maintenance", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(rc2, 0)
        d2 = json.loads(out2)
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
        msg4 = subprocess.check_output(["git", "log", "-1", "--pretty=%s"], cwd=repo, text=True).strip()
        self.assertEqual(msg4, "chore: refresh agyis-harness onboarding")

        real_run = subprocess.run
        with patch(
            "harness.delivery.onboard_report.collect_onboard_diagnostics",
            return_value={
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
                "last_failure_trace": "AssertionError: boom_trace",
                "readiness_warnings": [],
            },
        ), patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=lambda cmd, *a, **kw: (
                subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
                if cmd and Path(str(cmd[0])).name == "gh"
                else real_run(cmd, *a, **kw)
            ),
        ):
            rc_rep, out_rep, _ = _run_cli(
                ["onboard", str(repo), "--report", "--last-failure-trace", "AssertionError: boom_trace", "--json"],
                env_overrides={"AGYIS_CONFIG_DIR": str(self.cfg_dir)},
            )
        self.assertEqual(rc_rep, 0)
        self.assertEqual(json.loads(out_rep)["diagnostics"]["last_failure_trace"], "AssertionError: boom_trace")

    def test_init_and_onboard_persist_stack_role_and_diagnose_warnings(self) -> None:
        repo = self._clone_tpl("persist-repo")
        (repo / ".agyis").mkdir()
        (repo / ".agyis" / "config.json").write_text(json.dumps({"rea": True}, indent=2) + "\n", encoding="utf-8")
        (repo / ".git" / "info" / "exclude").write_text(".agyis/\n", encoding="utf-8")

        rc_init, _, _ = _run_cli(
            ["init", str(repo), "-s", "rust", "-r", "library", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(rc_init, 0)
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
            rc_diag, out_diag, _ = _run_cli(
                ["onboard", str(repo), "--diagnose", "--json"],
                env_overrides={"AGYIS_CONFIG_DIR": str(self.cfg_dir)},
            )
        self.assertEqual(rc_diag, 0)
        self.assertEqual(json.loads(out_diag)["readiness_warnings"], ["Missing node_modules dependencies"])

    def test_stderr_tail_no_test_script_skip_and_unconfigured_node_test_files_fail(self) -> None:
        fail_repo = self._clone_tpl("verify-fail-stderr")
        (fail_repo / "tests").mkdir()
        (fail_repo / "tests" / "test_boom.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('unique_failure_marker_xyz')\n",
            encoding="utf-8",
        )
        rc_fail, _, err_fail = _run_cli(
            ["onboard", str(fail_repo), "--allow-dirty", "--verify", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(rc_fail, 1)
        self.assertIn("unique_failure_marker_xyz", err_fail)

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

        # Unconfigured nested *.test.tsx with no_test_script manifest must FAIL with no_executable_runner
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
        rc_tsx, out_tsx, _ = _run_cli(
            ["onboard", str(unconfigured_repo), "--allow-dirty", "--verify", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(rc_tsx, 1)
        tsx_payload = json.loads(out_tsx)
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
        (repo / ".agyis").mkdir()
        (repo / ".agyis" / "config.json").write_text('{"rea": false}\n', encoding="utf-8")
        subprocess.run(["git", "add", ".agyis/config.json"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-m", "track config"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
        committed_files = subprocess.check_output(["git", "show", "--name-only", "--format=", "HEAD"], cwd=repo, text=True)
        self.assertIn(".agyis/config.json", committed_files)

    def test_pr_reuse_failure_exit_standalone_skills_and_fork_head_matching(self) -> None:
        cfg = self.root / "standalone_cfg"
        standalone_py = cfg / "skills" / "agyis-stack-python"
        standalone_py.mkdir(parents=True)
        (standalone_py / "SKILL.md").write_text("# Standalone Python\n", encoding="utf-8")

        repo = self._clone_tpl("pr-reuse-repo")
        subprocess.run(["git", "checkout", "-b", "feat/onboard"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        with patch("sys.stdout", new_callable=io.StringIO) as out_txt:
            rc_txt = cmd_onboard(repo, skills=["agyis-stack-python"], config_dir=cfg)
        self.assertEqual(rc_txt, 0)
        self.assertFalse((repo / ".agents" / "skills" / "agyis-stack-python").exists())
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

        # Fork PR --head matching (<owner>:<branch>) and clean fallback when owner unavailable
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

        # Unborn HEAD branch checkout works without start-point ref
        unborn = self.root / "unborn-repo"
        unborn.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=unborn, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        err_unborn = checkout_onboarding_branch(unborn, "chore/onboard", "HEAD")
        self.assertIsNone(err_unborn)
        cur_branch = subprocess.check_output(["git", "symbolic-ref", "--short", "HEAD"], cwd=unborn, text=True).strip()
        self.assertEqual(cur_branch, "chore/onboard")


if __name__ == "__main__":
    unittest.main()
