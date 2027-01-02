# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Ring 4 cleanroom gate, onboard --remote-agent, Surface 4B cloud, and Gate 2 harvest."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

import pytest

pytestmark = pytest.mark.integration
from typing import Any, List, Optional, Sequence

from harness.cli import build_parser, main as cli_main
from harness.commands.onboard_remote import (
    CLOUD_RULES_BUDGET_BYTES,
    SURFACE_4B_TOOL_MATCHER,
    audit_cloud_rules_and_skills,
    build_environment_json,
    run_onboard_remote,
)
from harness.fleet.cloud import check_cloud_cleanroom, dispatch_cloud_4b, get_cloud_status
from harness.fleet.harvest import harvest_cloud_artifact
from harness.fleet.jobs_db import FleetJobsDB


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Bot",
        "GIT_AUTHOR_EMAIL": "bot@example.test",
        "GIT_COMMITTER_NAME": "Test Bot",
        "GIT_COMMITTER_EMAIL": "bot@example.test",
    }
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("# Sample Project\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    _git(repo, "add", "README.md", "pyproject.toml")
    _git(repo, "commit", "-m", "initial")


class TestCloudCleanroomAndOnboardRemote(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_cleanroom_gate_allows_clean_repo_and_safe_env_example(self) -> None:
        repo = self.root / "clean_repo"
        _init_git_repo(repo)
        (repo / ".env.example").write_text("API_KEY=changeme\n", encoding="utf-8")
        (repo / "AGENTS.md").write_text(
            "<!-- Inherits Universal Invariants from Global Plugin: PSL-INV-001 through PSL-INV-008 (+ PSL-RE-001 on-demand) -->\n# Rules\n",
            encoding="utf-8",
        )
        _git(repo, "add", ".env.example", "AGENTS.md")
        _git(repo, "commit", "-m", "add safe template and generic agents")

        res = check_cloud_cleanroom(repo)
        self.assertTrue(res.allowed)
        self.assertFalse(res.blocked)
        self.assertEqual(res.violations, [])

    def test_cleanroom_gate_hard_blocks_all_forbidden_artifacts(self) -> None:
        # 1. Real git repo with tracked forbidden paths verifies live `git ls-files` integration
        repo = self.root / "dirty_real_git"
        _init_git_repo(repo)
        cases = [
            (".dirtyroom/sample.bin", "TRACKED_DIRTYROOM"),
            ("data/telemetry.db", "TRACKED_TELEMETRY_DB"),
            (".env.production", "TRACKED_ENV_SECRET"),
            ("keys/deploy.pem", "TRACKED_PRIVATE_KEY"),
            ("ssh/id_ed25519", "TRACKED_PRIVATE_KEY"),
        ]
        for rel_path, _ in cases:
            target = repo / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("sensitive\n", encoding="utf-8")
        _git(repo, "add", "-f", *[rel for rel, _ in cases])
        _git(repo, "commit", "-m", "track forbidden files")

        real_res = check_cloud_cleanroom(repo)
        self.assertFalse(real_res.allowed)
        self.assertEqual(
            {v.code for v in real_res.violations},
            {"TRACKED_DIRTYROOM", "TRACKED_TELEMETRY_DB", "TRACKED_ENV_SECRET", "TRACKED_PRIVATE_KEY"},
        )

        # 2. Verify each single forbidden artifact triggers hard-block independently
        clean_dir = self.root / "clean_single_probe"
        (clean_dir / ".git").mkdir(parents=True)
        for rel_path, expected_code in cases:
            res = check_cloud_cleanroom(
                clean_dir,
                git_runner=lambda cmd, _cwd, _t, rp=rel_path: subprocess.CompletedProcess(
                    args=list(cmd), returncode=0, stdout=f"README.md\n{rp}\n", stderr=""
                ),
            )
            self.assertFalse(res.allowed, f"Expected hard-block for {rel_path}")
            self.assertEqual({v.code for v in res.violations}, {expected_code})

        # 3. Active PSL-RE-001 metadata tag in .agyis/config.json and rule file
        re_repo = self.root / "re_repo"
        (re_repo / ".agyis").mkdir(parents=True)
        (re_repo / ".agyis" / "config.json").write_text(
            json.dumps({"role": "re", "rea": True}),
            encoding="utf-8",
        )
        res_re = check_cloud_cleanroom(re_repo)
        self.assertFalse(res_re.allowed)
        self.assertIn("PSL_RE_001_WORKSPACE", {v.code for v in res_re.violations})

        re_tag_repo = self.root / "re_tag_repo"
        re_tag_repo.mkdir(parents=True)
        (re_tag_repo / "AGENTS.md").write_text("workspace_tag: PSL-RE-001\n", encoding="utf-8")
        res_tag = check_cloud_cleanroom(re_tag_repo)
        self.assertFalse(res_tag.allowed)
        self.assertIn("PSL_RE_001_TAG", {v.code for v in res_tag.violations})

    def test_onboard_remote_generates_environment_and_4b_hooks_and_audits_warnings(self) -> None:
        repo = self.root / "web_py_repo"
        _init_git_repo(repo)
        (repo / "package.json").write_text(json.dumps({"name": "demo"}), encoding="utf-8")
        (repo / ".agents" / "rules").mkdir(parents=True)
        (repo / ".agents" / "rules" / "dev.md").write_text(
            "Local path leak: /home/alice/dev/demo\n" + ("x" * (CLOUD_RULES_BUDGET_BYTES + 200)),
            encoding="utf-8",
        )
        (repo / ".agents" / "mcp.json").write_text(
            json.dumps({"mcpServers": {"local-fs": {"command": "npx", "args": ["-y", "mcp-fs"]}}}),
            encoding="utf-8",
        )

        audit = audit_cloud_rules_and_skills(repo)
        self.assertFalse(audit["within_budget"])
        self.assertEqual(len(audit["hardcoded_paths"]), 1)
        self.assertEqual(len(audit["stdio_mcps"]), 1)

        rc, out = run_onboard_remote(repo, emit_4b_hooks=True)
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"])
        self.assertIn("python", out["toolchains"])
        self.assertIn("node", out["toolchains"])

        env_file = repo / ".agents" / "environment.json"
        self.assertTrue(env_file.is_file())
        env_data = json.loads(env_file.read_text(encoding="utf-8"))
        self.assertIn("agyis-harness", env_data["install"])
        self.assertTrue(any("agyis audit aff" in t["command"] for t in env_data["terminals"]))

        hooks_file = repo / ".agents" / "hooks.json"
        self.assertTrue(hooks_file.is_file())
        hooks_data = json.loads(hooks_file.read_text(encoding="utf-8"))
        self.assertIn("pre_tool_execution", hooks_data["hooks"])
        self.assertIn("post_tool_execution", hooks_data["hooks"])
        self.assertEqual(hooks_data["hooks"]["pre_tool_execution"][0]["matcher"], SURFACE_4B_TOOL_MATCHER)
        pre_cmd = hooks_data["hooks"]["pre_tool_execution"][0]["hooks"][0]["command"]
        post_cmd = hooks_data["hooks"]["post_tool_execution"][0]["hooks"][0]["command"]
        self.assertEqual(pre_cmd, "agyis hook pre-tool-use")
        self.assertEqual(post_cmd, "agyis hook post-tool-use")

        # Verify generated hook commands are valid CLI subcommands
        parser = build_parser()
        self.assertEqual(parser.parse_args(pre_cmd.split()[1:]).hook_name, "pre-tool-use")
        self.assertEqual(parser.parse_args(post_cmd.split()[1:]).hook_name, "post-tool-use")

        # Verify || fallbacks are grouped in { ...; } so preceding && failures are never masked
        rust_repo = self.root / "rust_repo"
        rust_repo.mkdir()
        (rust_repo / "Cargo.toml").write_text("[package]\nname='r'\n", encoding="utf-8")
        rust_env = build_environment_json(rust_repo, toolchains=["rust"], bootstrap_agyis_cli=True)
        self.assertIn("cargo fetch && { ", rust_env["install"])
        masked_check = subprocess.run(
            ["sh", "-c", "false && { false || true; }"],
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(masked_check.returncode, 0)

    def test_onboard_remote_cli_exits_nonzero_on_cleanroom_violation(self) -> None:
        repo = self.root / "blocked_cli"
        _init_git_repo(repo)
        (repo / ".env").write_text("SECRET=123\n", encoding="utf-8")
        _git(repo, "add", "-f", ".env")
        _git(repo, "commit", "-m", "track env")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["onboard", str(repo), "--remote-agent", "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["blocked"])
        self.assertFalse((repo / ".agents" / "environment.json").exists())


class TestSurface4BAndGate2Harvest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = FleetJobsDB(self.root / "jobs.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_dispatch_cloud_4b_and_status_dual_surface(self) -> None:
        repo = self.root / "cloud_repo"
        _init_git_repo(repo)

        captured_cmds: List[List[str]] = []

        def _fake_gemini(cmd: Sequence[str], _cwd: Optional[Path], _t: float) -> subprocess.CompletedProcess[str]:
            captured_cmds.append(list(cmd))
            return subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0,
                stdout=json.dumps(
                    {
                        "interaction_id": "int_4b_001",
                        "environment_id": "env_warm_7d",
                        "status": "running",
                        "tokens_used": 2500,
                    }
                ),
                stderr="",
            )

        res = dispatch_cloud_4b(
            "Fix flaky parser edge case",
            repo_root=repo,
            db=self.db,
            environment_id="env_warm_7d",
            network_allowlist=["api.github.com"],
            cli_runner=_fake_gemini,
            gemini_bin="gemini-api",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["ring"], "ring4b")
        self.assertEqual(res["token_budget"], 150000)
        self.assertEqual(res["environment_id"], "env_warm_7d")
        cmd = captured_cmds[0]
        self.assertIn("--agent", cmd)
        self.assertIn("--background", cmd)
        self.assertIn("--body", cmd)
        self.assertNotIn("--prompt", cmd)
        self.assertNotIn("--max-total-tokens", cmd)
        self.assertNotIn("--network-allowlist", cmd)
        self.assertNotIn("--environment-id", cmd)
        body = json.loads(cmd[cmd.index("--body") + 1])
        self.assertEqual(body["agent_config"], {"type": "antigravity", "max_total_tokens": "150000"})
        self.assertEqual(
            body["environment"],
            {
                "type": "remote",
                "environment_id": "env_warm_7d",
                "network": {"allowlist": [{"domain": "api.github.com"}]},
            },
        )

        # Fail-open 4A + persisted 4B status
        def _missing_agy(_cmd: Sequence[str], _cwd: Optional[Path], _t: float) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("agy missing")

        st = get_cloud_status(db=self.db, agy_runner=_missing_agy, repo_root=repo)
        self.assertTrue(st["ok"])
        self.assertFalse(st["surface_4a"]["available"])
        self.assertIn("failing open", st["surface_4a"]["warning"])
        self.assertEqual(st["surface_4b"]["total_jobs"], 1)
        self.assertEqual(st["surface_4b"]["active_count"], 1)

    def test_harvest_isolated_worktree_leaves_main_untouched_and_runs_gate2(self) -> None:
        # Create bare remote + local Anchor repo
        bare = self.root / "remote.git"
        bare.mkdir()
        _git(bare, "init", "--bare")

        anchor = self.root / "anchor"
        _init_git_repo(anchor)
        _git(anchor, "remote", "add", "origin", str(bare))
        _git(anchor, "push", "-u", "origin", "main")

        # Create a cloud feature branch on remote and return Anchor to main with local uncommitted WIP
        _git(anchor, "checkout", "-b", "cloud/fix-widget")
        (anchor / "widget.py").write_text("def widget() -> int:\n    return 42\n", encoding="utf-8")
        _git(anchor, "add", "widget.py")
        _git(anchor, "commit", "-m", "feat: cloud widget")
        _git(anchor, "push", "origin", "cloud/fix-widget")
        _git(anchor, "checkout", "main")
        _git(anchor, "branch", "-D", "cloud/fix-widget")

        # Uncommitted local edit in Anchor main working copy must stay completely untouched!
        (anchor / "local_wip.txt").write_text("anchor wip\n", encoding="utf-8")

        job = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity-preview-09-2026",
            mode="cloud_4b",
            status="running",
            branch_or_pr="cloud/fix-widget",
        )

        gate_cwds: List[Path] = []

        def _passing_gate(cmd: Sequence[str], cwd: Path, _t: float) -> subprocess.CompletedProcess[str]:
            gate_cwds.append(cwd)
            # Verify cloud file actually exists inside isolated worktree!
            assert (cwd / "widget.py").is_file()
            return subprocess.CompletedProcess(args=list(cmd), returncode=0, stdout=json.dumps({"status": "PASS"}), stderr="")

        ledger_out = self.root / "harvest_ledger.md"
        report = harvest_cloud_artifact(
            job["job_id"],
            workspace_root=anchor,
            run_certify=True,
            ledger_out=ledger_out,
            worktree_base=self.root / "wt_pool",
            db=self.db,
            gate_runner=_passing_gate,
        )
        self.assertTrue(report["ok"])
        self.assertTrue(report["gate2_passed"])
        self.assertTrue(report["main_worktree_untouched"])
        self.assertFalse(report["auto_merged"])
        self.assertEqual(len(report["gates"]), 4)
        self.assertIn("cleanroom", [g["gate"] for g in report["gates"]])
        self.assertFalse(Path(report["worktree_path"]).exists())  # Cleaned up automatically
        self.assertEqual(len(gate_cwds), 3)
        self.assertNotEqual(gate_cwds[0].resolve(), anchor.resolve())

        # Main working copy never got widget.py and still has local_wip.txt intact
        self.assertFalse((anchor / "widget.py").exists())
        self.assertEqual((anchor / "local_wip.txt").read_text(encoding="utf-8"), "anchor wip\n")

        # Operator ledger & GPG-signed merge instructions written (cloud branch retains Cloud Harvest title)
        ledger_text = ledger_out.read_text(encoding="utf-8")
        self.assertTrue(ledger_text.startswith(f"# Operator Ledger — Cloud Harvest `{job['job_id']}`"))
        self.assertIn("git merge --no-ff -S", ledger_text)

        # Cloud PR harvest also retains Cloud Harvest ledger title
        _git(anchor, "push", "origin", "refs/remotes/origin/cloud/fix-widget:refs/pull/42/head")
        pr_ledger = self.root / "pr42_ledger.md"
        pr_rep = harvest_cloud_artifact(
            "#42",
            workspace_root=anchor,
            ledger_out=pr_ledger,
            worktree_base=self.root / "wt_pool",
            db=self.db,
            gate_runner=_passing_gate,
        )
        self.assertTrue(pr_rep["ok"])
        self.assertEqual(pr_rep["source_kind"], "pr")
        self.assertTrue(pr_ledger.read_text(encoding="utf-8").startswith("# Operator Ledger — Cloud Harvest `#42`"))

        # Tracked job updated to completed with harvest metadata
        refreshed = self.db.get_job(job["job_id"])
        assert refreshed is not None
        self.assertEqual(refreshed["status"], "completed")
        self.assertTrue(refreshed["result"]["harvest"]["gate2_passed"])

    def test_harvest_hook_ready_ledger_and_local_branch_by_job_id(self) -> None:
        # Local repo with NO remote: harvest a local branch resolved through job_id & verify HOOK_READY rendering
        anchor = self.root / "anchor_local_br"
        _init_git_repo(anchor)
        _git(anchor, "checkout", "-b", "cloud/local-fix")
        (anchor / "local_fix.py").write_text("X = 1\n", encoding="utf-8")
        _git(anchor, "add", "local_fix.py")
        _git(anchor, "commit", "-m", "feat: local fix")
        _git(anchor, "checkout", "main")

        job = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity-preview-09-2026",
            mode="cloud_4b",
            status="running",
            branch_or_pr="cloud/local-fix",
        )
        ledger_out = self.root / "local_br_ledger.md"
        report = harvest_cloud_artifact(
            job["job_id"],
            workspace_root=anchor,
            run_certify=False,
            ledger_out=ledger_out,
            worktree_base=self.root / "wt_local_br",
            db=self.db,
            gate_runner=lambda cmd, cwd, _t: subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0 if (cwd / "local_fix.py").is_file() else 1,
                stdout="{}",
                stderr="",
            ),
        )
        self.assertTrue(report["ok"])
        ledger_text = ledger_out.read_text(encoding="utf-8")
        self.assertIn("| `audit_certify` | `HOOK_READY` |", ledger_text)
        self.assertNotIn("| `audit_certify` | `PASS` |", ledger_text)

    def test_harvest_safe_tarball_and_rejects_traversal(self) -> None:
        anchor = self.root / "anchor_tb"
        _init_git_repo(anchor)

        good_tar = self.root / "sandbox_out.tar.gz"
        src_file = self.root / "new_mod.py"
        src_file.write_text("VALUE = 7\n", encoding="utf-8")
        with tarfile.open(good_tar, "w:gz") as tf:
            tf.add(src_file, arcname="new_mod.py")

        rep = harvest_cloud_artifact(
            "job_tb_1",
            workspace_root=anchor,
            tarball=good_tar,
            ledger_out=self.root / "tb_ledger.md",
            worktree_base=self.root / "wt_tb",
            db=self.db,
            gate_runner=lambda cmd, cwd, _t: subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0 if (cwd / "new_mod.py").is_file() else 1,
                stdout="{}",
                stderr="",
            ),
        )
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["source_kind"], "tarball")
        self.assertTrue(rep["ledger_markdown"].startswith("# Operator Ledger — Cloud Harvest `job_tb_1`"))
        self.assertTrue((self.root / "tb_ledger.md").read_text(encoding="utf-8").startswith("# Operator Ledger — Cloud Harvest `job_tb_1`"))
        self.assertEqual(rep["extracted_files"], ["new_mod.py"])
        self.assertFalse((anchor / "new_mod.py").exists())

        # Path traversal tarball must be rejected cleanly
        bad_tar = self.root / "evil.tar.gz"
        with tarfile.open(bad_tar, "w:gz") as tf:
            info = tarfile.TarInfo(name="../escape.txt")
            data = b"pwn"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))

        with self.assertRaises(ValueError):
            harvest_cloud_artifact(
                "job_tb_evil",
                workspace_root=anchor,
                tarball=bad_tar,
                worktree_base=self.root / "wt_tb",
                db=self.db,
                gate_runner=lambda cmd, _cwd, _t: subprocess.CompletedProcess(args=list(cmd), returncode=0, stdout="{}", stderr=""),
            )


if __name__ == "__main__":
    unittest.main()
