# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Ring 4 gemini-api 4B CLI contract, headless 4A discovery, and `agyis fleet cloud-status`."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from typing import Any, List, Optional, Sequence
import unittest

import pytest

pytestmark = pytest.mark.integration
from unittest.mock import patch

from harness.cli import build_parser, main as cli_main
from harness.fleet.cloud import (
    build_cloud_4b_run_command,
    check_cloud_cleanroom,
    discover_surface_4a_sessions,
    dispatch_cloud_4b,
    get_cloud_status,
    poll_cloud_4b_job,
)
from harness.fleet.jobs_db import FleetJobsDB

_INVALID_LEGACY_FLAGS = frozenset({
    "--prompt",
    "--max-total-tokens",
    "--environment-id",
    "--network",
    "--network-allowlist",
})


def _make_summary_db(db_path: Path, rows: Sequence[tuple[Any, ...]]) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                preview TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                app_data_dir TEXT NOT NULL DEFAULT '',
                agent_name TEXT NOT NULL DEFAULT '',
                workspace_uris TEXT NOT NULL DEFAULT '[]',
                last_modified_time TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.executemany(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


class TestSurface4BGeminiApiContract(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "clean_repo"
        self.repo.mkdir()
        (self.repo / "README.md").write_text("# Clean\n", encoding="utf-8")
        self.db = FleetJobsDB(self.root / "jobs.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_command_uses_real_gemini_api_schema_and_no_legacy_flags(self) -> None:
        cmd, body, meta, err = build_cloud_4b_run_command(
            "Fix parser regression",
            gemini_bin="gemini-api",
            model="gemini-4-neon",
            max_total_tokens=120000,
            environment_id="env_warm_7d",
            network_allowlist=["pypi.org", "*.github.com"],
        )
        self.assertIsNone(err)
        assert cmd is not None
        self.assertEqual(cmd[:4], ["gemini-api", "agent", "run", "Fix parser regression"])
        self.assertIn("--agent", cmd)
        self.assertEqual(cmd[cmd.index("--agent") + 1], "antigravity-preview-09-2026")
        self.assertIn("--background", cmd)
        self.assertIn("--output-format", cmd)
        self.assertNotIn("--model", cmd)
        self.assertTrue(_INVALID_LEGACY_FLAGS.isdisjoint(set(cmd)))
        self.assertEqual(
            body,
            {
                "agent_config": {
                    "type": "antigravity",
                    "max_total_tokens": "120000",
                    "model": "gemini-4-neon",
                },
                "environment": {
                    "type": "remote",
                    "environment_id": "env_warm_7d",
                    "network": {"allowlist": [{"domain": "pypi.org"}, {"domain": "*.github.com"}]},
                },
            },
        )
        self.assertEqual(json.loads(cmd[cmd.index("--body") + 1]), body)
        self.assertEqual(meta["variant"], "agent")
        self.assertEqual(meta["agent"], "antigravity-preview-09-2026")

    def test_environment_shorthand_airgap_and_dash_prefixed_prompt(self) -> None:
        # Environment ID alone uses AgentInteraction.environment string shorthand
        cmd_env, body_env, _, err_env = build_cloud_4b_run_command(
            "Continue work",
            gemini_bin="gemini-api",
            environment_id="env_reuse_1",
        )
        self.assertIsNone(err_env)
        assert cmd_env is not None
        self.assertEqual(body_env["environment"], "env_reuse_1")

        # Airgap uses EnvironmentConfig {type: "remote", network: "disabled"}
        cmd_ag, body_ag, _, err_ag = build_cloud_4b_run_command(
            "- run strict audit",
            gemini_bin="gemini-api",
            airgap=True,
        )
        self.assertIsNone(err_ag)
        assert cmd_ag is not None
        self.assertEqual(body_ag["environment"], {"type": "remote", "network": "disabled"})
        self.assertEqual(body_ag["input"], "- run strict audit")
        self.assertNotIn("- run strict audit", cmd_ag)

    def test_agent_vs_model_mutual_exclusion_and_explicit_model_mode(self) -> None:
        # Non-antigravity agent + model must be rejected as mutually exclusive
        cmd_bad, _, _, err_bad = build_cloud_4b_run_command(
            "Research",
            gemini_bin="gemini-api",
            agent="deep-research-preview-04-2026",
            model="gemini-4-neon",
        )
        self.assertIsNone(cmd_bad)
        assert err_bad is not None
        self.assertIn("mutually exclusive", err_bad)

        # Explicit model_mode + agent must be rejected
        res_bad = dispatch_cloud_4b(
            "Test",
            repo_root=self.repo,
            agent="antigravity-preview-09-2026",
            model="gemini-4-neon",
            model_mode=True,
            dry_run=True,
        )
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["status"], "invalid")

        # Model mode rejects sandbox environment options
        res_bad_env = dispatch_cloud_4b(
            "Test",
            repo_root=self.repo,
            model="gemini-4-neon",
            model_mode=True,
            airgap=True,
            dry_run=True,
        )
        self.assertFalse(res_bad_env["ok"])
        self.assertEqual(res_bad_env["status"], "invalid")

        # Valid explicit model_mode omits --agent and --body
        res_model = dispatch_cloud_4b(
            "Summarize changelog",
            repo_root=self.repo,
            model="gemini-4-neon",
            model_mode=True,
            dry_run=True,
            gemini_bin="gemini-api",
        )
        self.assertTrue(res_model["ok"])
        self.assertEqual(res_model["variant"], "model")
        self.assertIn("--model", res_model["command"])
        self.assertNotIn("--agent", res_model["command"])
        self.assertNotIn("--body", res_model["command"])

        # Valid non-antigravity agent omits antigravity agent_config
        res_dr = dispatch_cloud_4b(
            "Research battery tech",
            repo_root=self.repo,
            agent="deep-research-preview-04-2026",
            dry_run=True,
            gemini_bin="gemini-api",
        )
        self.assertTrue(res_dr["ok"])
        self.assertEqual(res_dr["request_body"], {})
        self.assertNotIn("--body", res_dr["command"])

    def test_dispatch_and_poll_handle_interactions_api_status_and_usage(self) -> None:
        captured: List[List[str]] = []

        def _fake_run(cmd: Sequence[str], _cwd: Optional[Path], _t: float) -> subprocess.CompletedProcess[str]:
            captured.append(list(cmd))
            if "run" in cmd:
                return subprocess.CompletedProcess(
                    args=list(cmd),
                    returncode=0,
                    stdout=json.dumps({
                        "id": "v1_interaction_abc",
                        "status": "in_progress",
                        "environment": {"environment_id": "env_nested_99"},
                        "usage": {"total_input_tokens": 1200, "total_output_tokens": 300},
                    }),
                    stderr="",
                )
            return subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0,
                stdout=json.dumps({
                    "id": "v1_interaction_abc",
                    "status": "COMPLETED",
                    "usage": {"total_tokens": 9876},
                    "environment_id": "env_nested_99",
                    "pr_url": "https://github.com/org/repo/pull/7",
                }),
                stderr="",
            )

        disp = dispatch_cloud_4b(
            "Implement fix",
            repo_root=self.repo,
            db=self.db,
            cli_runner=_fake_run,
            gemini_bin="gemini-api",
        )
        self.assertTrue(disp["ok"])
        self.assertEqual(disp["remote_job_id"], "v1_interaction_abc")
        self.assertEqual(disp["environment_id"], "env_nested_99")
        self.assertEqual(disp["job"]["status"], "running")
        self.assertEqual(disp["job"]["tokens_used"], 1500)

        polled = poll_cloud_4b_job(
            disp["job"]["job_id"],
            db=self.db,
            cli_runner=_fake_run,
            gemini_bin="gemini-api",
        )
        self.assertTrue(polled["ok"])
        self.assertEqual(captured[1], ["gemini-api", "agent", "status", "v1_interaction_abc", "--output-format", "json"])
        self.assertEqual(polled["job"]["status"], "completed")
        self.assertEqual(polled["job"]["tokens_used"], 9876)
        self.assertEqual(polled["job"]["branch_or_pr"], "https://github.com/org/repo/pull/7")

    def test_security_validation_blocks_injection_conflicts_overflow_and_parses_str_int64(self) -> None:
        # 1. Non-ASCII tracked forbidden files must never bypass cleanroom via core.quotePath=true
        utf8_repo = self.root / "utf8_repo"
        utf8_repo.mkdir()
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test Bot",
            "GIT_AUTHOR_EMAIL": "bot@example.test",
            "GIT_COMMITTER_NAME": "Test Bot",
            "GIT_COMMITTER_EMAIL": "bot@example.test",
        }
        subprocess.run(["git", "init", "-b", "main"], cwd=utf8_repo, check=True, capture_output=True, env=git_env)
        cafe = utf8_repo / "café"
        cafe.mkdir()
        for fname in (".env", "deploy.pem", "id_rsa", "telemetry.db"):
            (cafe / fname).write_text("secret\n", encoding="utf-8")
        subprocess.run(["git", "add", "-f", "café"], cwd=utf8_repo, check=True, capture_output=True, env=git_env)
        subprocess.run(["git", "commit", "-m", "utf8 secrets"], cwd=utf8_repo, check=True, capture_output=True, env=git_env)
        cr = check_cloud_cleanroom(utf8_repo)
        self.assertFalse(cr.allowed)
        self.assertEqual(
            {v.code for v in cr.violations},
            {"TRACKED_ENV_SECRET", "TRACKED_PRIVATE_KEY", "TRACKED_TELEMETRY_DB"},
        )

        # 2. Strict validation on allowlist, identifiers, airgap conflict, empty prompt, bool/int64 overflow
        bad_allowlists = [
            ["*"],
            ["*.com"],
            ["https://evil.com/x"],
            ["evil.com\nX-Inject: 1"],
            ["evil.com; rm -rf /"],
        ]
        for allow in bad_allowlists:
            cmd, _, _, err = build_cloud_4b_run_command("Run", gemini_bin="gemini-api", network_allowlist=allow)
            self.assertIsNone(cmd, f"Expected reject for allowlist {allow!r}")
            self.assertIsNotNone(err)

        for kwargs in (
            dict(prompt="", gemini_bin="gemini-api"),
            dict(prompt="   \n\t ", gemini_bin="gemini-api"),
            dict(prompt="Run", gemini_bin="gemini-api", agent="--help"),
            dict(prompt="Run", gemini_bin="gemini-api", model="-m evil"),
            dict(prompt="Run", gemini_bin="gemini-api", environment_id="../../etc/passwd\n--evil"),
            dict(prompt="Run", gemini_bin="gemini-api", environment_id="env/bad"),
            dict(prompt="Run", gemini_bin="gemini-api", airgap=True, network_allowlist=["pypi.org"]),
            dict(prompt="Run", gemini_bin="gemini-api", max_total_tokens=True),
            dict(prompt="Run", gemini_bin="gemini-api", max_total_tokens=10**25),
        ):
            cmd, _, _, err = build_cloud_4b_run_command(**kwargs)  # type: ignore[arg-type]
            self.assertIsNone(cmd, f"Expected reject for {kwargs!r}")
            self.assertIsNotNone(err)

        # Dispatch rejects bool/overflow before int() coercion
        res_bool = dispatch_cloud_4b("Run", repo_root=self.repo, max_total_tokens=True, dry_run=True)  # type: ignore[arg-type]
        self.assertFalse(res_bool["ok"])
        self.assertEqual(res_bool["status"], "invalid")

        # 3. Protojson string-encoded int64 token counts parsed cleanly
        def _str_tokens_runner(cmd: Sequence[str], _cwd: Optional[Path], _t: float) -> subprocess.CompletedProcess[str]:
            if "run" in cmd:
                return subprocess.CompletedProcess(
                    args=list(cmd),
                    returncode=0,
                    stdout=json.dumps({"id": "v1_str_tok", "status": "in_progress", "usage": {"total_tokens": "4200"}}),
                    stderr="",
                )
            return subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0,
                stdout=json.dumps({"id": "v1_str_tok", "status": "completed", "usage": {"total_input_tokens": "8000", "total_output_tokens": "1876"}}),
                stderr="",
            )

        d_str = dispatch_cloud_4b("Run", repo_root=self.repo, db=self.db, cli_runner=_str_tokens_runner, gemini_bin="gemini-api")
        self.assertTrue(d_str["ok"])
        self.assertEqual(d_str["job"]["tokens_used"], 4200)
        p_str = poll_cloud_4b_job(d_str["job"]["job_id"], db=self.db, cli_runner=_str_tokens_runner, gemini_bin="gemini-api")
        self.assertTrue(p_str["ok"])
        self.assertEqual(p_str["job"]["tokens_used"], 9876)


class TestSurface4AHeadlessDiscoveryAndCli(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = FleetJobsDB(self.root / "jobs.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_discover_4a_from_readonly_sqlite_and_avoids_local_worktree_false_positives(self) -> None:
        sum_db = _make_summary_db(
            self.root / ".gemini" / "antigravity" / "conversation_summaries.db",
            [
                # Local worktree whose folder name happens to contain 'cloud' and 'remote' — MUST NOT match!
                (
                    "local-1",
                    "Local Cloud Worktree",
                    "preview",
                    "CASCADE_RUN_STATUS_RUNNING",
                    "",
                    "antigravity",
                    "tb-ring4-cloud",
                    json.dumps(["file:///home/dev/worktrees/swarm-tb-ring4-cloud"]),
                    "2026-12-26 19:00:00+00:00",
                ),
                # Local user whose home directory name is 'cloud' — MUST NOT trigger false positive on app_data_dir!
                (
                    "local-home-cloud",
                    "Local User Named Cloud",
                    "preview",
                    "CASCADE_RUN_STATUS_IDLE",
                    "",
                    "/home/cloud/.gemini/antigravity",
                    "self",
                    json.dumps(["file:///home/cloud/repo"]),
                    "2026-12-26 19:01:00+00:00",
                ),
                # Genuine Surface 4A session marked via source
                (
                    "remote-src-1",
                    "Mobile PR Triage",
                    "",
                    "CASCADE_RUN_STATUS_RUNNING",
                    "CORTEX_TRAJECTORY_SOURCE_REMOTE_AGENT",
                    "antigravity",
                    "",
                    "[]",
                    "2026-12-26 19:05:00+00:00",
                ),
                # Genuine Surface 4A session marked via remote workspace URI
                (
                    "remote-uri-2",
                    "GitHub Cloud Patch",
                    "",
                    "CASCADE_RUN_STATUS_IDLE",
                    "",
                    "antigravity",
                    "",
                    json.dumps(["github://kuasha420/agyis-harness"]),
                    "2026-12-26 19:04:00+00:00",
                ),
            ],
        )

        # Make DB read-only (0444) to verify strictly ?mode=ro access works without write permission
        sum_db.chmod(0o444)
        try:
            res = discover_surface_4a_sessions(home_dir=self.root)
        finally:
            sum_db.chmod(0o644)

        self.assertTrue(res["available"])
        self.assertEqual(res["source"], "sqlite_summaries_ro")
        self.assertIsNone(res["warning"])
        self.assertEqual(res["local_conversations_scanned"], 4)
        ids = [s["id"] for s in res["sessions"]]
        self.assertEqual(ids, ["remote-src-1", "remote-uri-2"])
        self.assertNotIn("local-1", ids)
        self.assertNotIn("local-home-cloud", ids)

    def test_discover_4a_truthful_empty_state_and_headless_cli_fallback_never_invokes_agentview(self) -> None:
        # 1. Existing DB with zero remote sessions -> truthful empty state with clear note
        _make_summary_db(
            self.root / ".gemini" / "antigravity" / "conversation_summaries.db",
            [("local-only", "Normal Local Chat", "", "CASCADE_RUN_STATUS_IDLE", "", "antigravity", "self", '["file:///repo"]', "2026-12-26")],
        )
        res_empty = discover_surface_4a_sessions(home_dir=self.root)
        self.assertTrue(res_empty["available"])
        self.assertEqual(res_empty["source"], "sqlite_summaries_ro")
        self.assertEqual(res_empty["sessions"], [])
        self.assertIn("not invoked headlessly", res_empty["note"])

        # 2. No DB -> falls back to headless `agy conversations list --limit 50`, NEVER `agentview`
        seen_cmds: List[List[str]] = []

        def _fake_agy_list(cmd: Sequence[str], _cwd: Optional[Path], _t: float) -> subprocess.CompletedProcess[str]:
            seen_cmds.append(list(cmd))
            return subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0,
                stdout=(
                    "Saved conversations: 2 (total 1.0 MB)\n\n"
                    "ID                                    SIZE     MODIFIED          STATUS  TITLE\n"
                    "11111111-1111-1111-1111-111111111111  100 KB   2026-12-26 10:00  idle    Local CLI session\n"
                    "22222222-2222-2222-2222-222222222222  200 KB   2026-12-26 11:00  active  [remote-agent] Cloud CI fix\n"
                ),
                stderr="",
            )

        res_cli = discover_surface_4a_sessions(summary_db_paths=[], agy_runner=_fake_agy_list, agy_bin="agy")
        self.assertEqual(seen_cmds[0], ["agy", "conversations", "list", "--limit", "50"])
        self.assertNotIn("agentview", seen_cmds[0])
        self.assertTrue(res_cli["available"])
        self.assertEqual(res_cli["source"], "agy_conversations_list")
        self.assertEqual(res_cli["local_conversations_scanned"], 2)
        self.assertEqual(len(res_cli["sessions"]), 1)
        self.assertEqual(res_cli["sessions"][0]["id"], "22222222-2222-2222-2222-222222222222")

    def test_cli_fleet_cloud_status_subcommand_json_and_text(self) -> None:
        parser = build_parser()
        ns = parser.parse_args(["fleet", "cloud-status", "--repo", str(self.root), "--json"])
        self.assertEqual(ns.fleet_cmd, "cloud-status")
        self.assertTrue(ns.json)

        _make_summary_db(
            self.root / "antigravity" / "conversation_summaries.db",
            [("r4a-cli-1", "Cloud Run", "", "CASCADE_RUN_STATUS_RUNNING", "REMOTE_AGENT", "antigravity", "", "[]", "2026-12-26")],
        )
        repo = self.root / "ws"
        repo.mkdir()
        (repo / "README.md").write_text("# Clean\n", encoding="utf-8")

        env = {
            "AGYIS_ANTIGRAVITY_DIR": str(self.root / "antigravity"),
            "AGYIS_FLEET_JOBS_DB": str(self.root / "jobs.db"),
        }
        with patch.dict(os.environ, env, clear=False):
            buf_json = io.StringIO()
            with contextlib.redirect_stdout(buf_json):
                rc_json = cli_main(["fleet", "cloud-status", "--repo", str(repo), "--json"])
            self.assertEqual(rc_json, 0)
            payload = json.loads(buf_json.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["surface_4a"]["source"], "sqlite_summaries_ro")
            self.assertEqual(len(payload["surface_4a"]["sessions"]), 1)
            self.assertTrue(payload["cleanroom"]["allowed"])

            buf_txt = io.StringIO()
            with contextlib.redirect_stdout(buf_txt):
                rc_txt = cli_main(["fleet", "cloud-status", "--repo", str(repo)])
            self.assertEqual(rc_txt, 0)
            rendered = buf_txt.getvalue()
            self.assertIn("Ring 4 Cloud Status", rendered)
            self.assertIn("r4a-cli-1", rendered)
            self.assertIn("Cleanroom Gate: ALLOWED", rendered)


if __name__ == "__main__":
    unittest.main()
