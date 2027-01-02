#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration tests for harness/cli.py
"""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.cli import main
from tests.helpers.fixtures import symlink_or_skip
from tests.helpers.git import git_run, init_git_repo

pytestmark = pytest.mark.integration

DYNAMIC_TEST_MODULES = (
    "test_sample",
    "test_clear_state_sample",
    "test_dual_cli_sample",
)


class TestPslCli(unittest.TestCase):
    """Core CLI dispatch, hooks, test runner, and audit subcommand tests."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.orig_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_agyis_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_brain_dir = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
        self.orig_gemini_brain_dir = os.environ.get("GEMINI_BRAIN_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = self.temp_dir.name
        default_brain = Path(self.temp_dir.name) / "default_brain"
        default_brain.mkdir(parents=True, exist_ok=True)
        os.environ["ANTIGRAVITY_BRAIN_DIR"] = str(default_brain)
        os.environ["GEMINI_BRAIN_DIR"] = str(default_brain)

    def tearDown(self):
        for mod in DYNAMIC_TEST_MODULES:
            sys.modules.pop(mod, None)
        if self.orig_state_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        if self.orig_agyis_state_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_agyis_state_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        if self.orig_brain_dir is not None:
            os.environ["ANTIGRAVITY_BRAIN_DIR"] = self.orig_brain_dir
        else:
            os.environ.pop("ANTIGRAVITY_BRAIN_DIR", None)
        if self.orig_gemini_brain_dir is not None:
            os.environ["GEMINI_BRAIN_DIR"] = self.orig_gemini_brain_dir
        else:
            os.environ.pop("GEMINI_BRAIN_DIR", None)
        self.temp_dir.cleanup()

    def test_cli_help(self):
        """Verifies --help outputs usage and exits cleanly with 0 and clean stderr."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with self.assertRaises(SystemExit) as cm:
                main(["--help"], prog="agyis")
            self.assertEqual(cm.exception.code, 0)
            self.assertEqual(mock_err.getvalue(), "")
            self.assertIn("Agyis Harness for Google Antigravity", mock_out.getvalue())
            self.assertNotIn("PSL Harness", mock_out.getvalue())
            self.assertIn("usage: agyis", mock_out.getvalue())

    def test_cli_version(self):
        """Verifies --version prints package version with clean stderr on agyis."""
        import tomllib
        from harness import __version__

        repo_root = Path(__file__).resolve().parents[2]
        pyproject_version = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        plugin_version = json.loads((repo_root / "plugin.json").read_text(encoding="utf-8"))["version"]

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with self.assertRaises(SystemExit) as cm:
                main(["--version"], prog="agyis")
            self.assertEqual(cm.exception.code, 0)
            self.assertEqual(mock_err.getvalue(), "")
            self.assertRegex(__version__, r"^\d+\.\d+\.\d+(?:-(?:rc|dev)\d+)?$")
            self.assertEqual(__version__, pyproject_version)
            self.assertEqual(__version__, plugin_version)
            self.assertIn(f"agyis-harness {__version__}", mock_out.getvalue())

    def test_cli_status(self):
        """Verifies `psl status` prints repository, skills, agents, and hook status."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["status"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertTrue(
                "Agyis Harness for Google Antigravity" in out
                or "PSL Harness for Google Antigravity" in out
            )
            self.assertIn("Active Lifecycle Hooks", out)
            self.assertIn("anti-drift", out)
            self.assertIn("Cognitive Attention Horizon Gauge", out)
            self.assertIn("Modular Skills:", out)
            self.assertIn("Specialist Subagents:", out)

    def test_cli_status_json(self):
        """Verifies `agyis status --json` emits structured JSON report with expected keys (DEF-BB-004)."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["status", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue())
            self.assertIn("version", data)
            self.assertIn("repository_root", data)
            self.assertIn("platform", data)
            self.assertIn("skills_count", data)
            self.assertIn("subagents_count", data)
            self.assertIn("telemetry_sync", data)
            self.assertIn("active_hooks", data)
            self.assertIn("token_metrics", data)
            self.assertIn("pre-tool-use", data["active_hooks"])
            self.assertIn("post-tool-use", data["active_hooks"])
            self.assertIsInstance(data["skills_count"], int)
            self.assertIsInstance(data["subagents_count"], int)

    def test_cli_status_renders_telemetry_sync_lag_and_health(self):
        """Verifies `agyis status` surfaces daemon sync errors and unsynced transcript lag."""
        import sqlite3
        from harness.telemetry.schema import SCHEMA_SQL

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_db = td_path / "telemetry.db"
            conn = sqlite3.connect(fake_db)
            conn.executescript(SCHEMA_SQL)
            conn.commit()
            conn.close()

            brain_dir = td_path / "brain"
            t_dir = brain_dir / "sess-lag-01" / ".system_generated" / "logs"
            t_dir.mkdir(parents=True, exist_ok=True)
            (t_dir / "transcript.jsonl").write_text('{"step_index": 0}\n', encoding="utf-8")

            state_dir = td_path / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "telemetry_sync_status.json").write_text(
                json.dumps({
                    "status": "error",
                    "last_harvest_at": "2026-11-08T00:00:00Z",
                    "consecutive_failures": 2,
                    "last_error": "no such column",
                }),
                encoding="utf-8",
            )

            env_patch = {
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(brain_dir),
            }
            with patch.dict(os.environ, env_patch), \
                 patch("harness.commands.status.DEFAULT_DB", fake_db), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["status"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Telemetry Sync:", out)
            self.assertIn("state=error", out)
            self.assertIn("failures=2", out)
            self.assertIn("lag=1 unsynced / 0 stale", out)
            self.assertIn("no such column", out)

    def test_cli_skills_subcommand(self):
        """Verifies `agyis skills` lists skills and inspects details."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["skills"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertTrue("Agyis Modular Skills" in out or "PSL Modular Skills" in out)
            self.assertIn("agyis-stack-standards", out)
            self.assertIn("fleet-ops", out)

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["skills", "agyis-stack-standards"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Skill: agyis-stack-standards", out)

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["skills", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertIsInstance(data, list)
            self.assertGreaterEqual(len(data), 8)

    def test_cli_agents_subcommand(self):
        """Verifies `agyis agents` lists 9 built-in role-pinned playbooks, inspects, and renders Turn-0 prompts."""
        fake_cfg = Path(self.temp_dir.name) / "cfg_list"
        (fake_cfg / "agents").mkdir(parents=True, exist_ok=True)
        (fake_cfg / "agents" / "agyis_builder.md").write_text("# stale", encoding="utf-8")

        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(fake_cfg)}):
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents"])
                self.assertEqual(code, 0)
                out = mock_out.getvalue()
                self.assertIn("Agyis Specialist Subagents", out)
                self.assertIn("builder", out)
                self.assertIn("swarm_orchestrator", out)
                self.assertIn("stale custom .md agent artifact", out)
                self.assertNotIn("antigravity-cli#1890", out)
                self.assertNotIn("quota", out.lower())

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "harness_reviewer"])
                self.assertEqual(code, 0)
                out = mock_out.getvalue()
                self.assertIn("Role:              reviewer", out)
                self.assertIn("Built-in TypeName: self", out)
                self.assertIn("[AGYIS-ROLE: reviewer]", out)

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out, patch("sys.stderr", new_callable=io.StringIO):
                code = main(["agents", "--json"])
                self.assertEqual(code, 0)
                data = json.loads(mock_out.getvalue().strip())
                self.assertIsInstance(data, list)
                self.assertEqual(len(data), 9)

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "prompt", "reviewer", "--task", "Review PR #42", "--json"])
                self.assertEqual(code, 0)
                pdata = json.loads(mock_out.getvalue().strip())
                self.assertEqual(pdata["role"], "reviewer")
                self.assertEqual(pdata["recommended_typename"], "self")
                self.assertEqual(pdata["dispatch_mode"], "builtin-role-pinned")
                self.assertNotIn("quota_rate", pdata)
                self.assertIn("[AGYIS-ROLE: reviewer]", pdata["prompt"])
                self.assertIn("Review PR #42", pdata["prompt"])

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "--wipe", "--config-dir", str(fake_cfg)])
                self.assertEqual(code, 0)
                self.assertFalse((fake_cfg / "agents" / "agyis_builder.md").exists())

    def test_cli_agents_workspace_root_override(self):
        """Verifies `_get_repo_root()` and `agyis agents --wipe` prune workspace stale files."""
        import harness.cli
        from harness.commands.agents import _get_repo_root

        custom_root = Path(self.temp_dir.name) / "custom_ws"
        stale_dir = custom_root / ".agents" / "agents"
        stale_dir.mkdir(parents=True)
        (stale_dir / "agyis_builder.md").write_text("# stale", encoding="utf-8")
        fake_cfg = Path(self.temp_dir.name) / "cfg_ws"

        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(fake_cfg)}), patch.object(harness.cli, "_TEST_WORKSPACE_ROOT", custom_root):
            self.assertEqual(_get_repo_root(), custom_root)

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "--wipe", "--json"])
                self.assertEqual(code, 0)
                data = json.loads(mock_out.getvalue().strip())
                self.assertTrue(any("agyis_builder.md" in p for p in data["removed"]))
                self.assertFalse((stale_dir / "agyis_builder.md").exists())

        self.assertNotEqual(_get_repo_root(), custom_root)
        self.assertIsNone(harness.cli._TEST_WORKSPACE_ROOT)

    def test_cli_agents_help_and_prompt(self):
        """Verifies `agyis agents --help` and `agyis agents prompt <role>` without removed create/--allow-custom-agent."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            with self.assertRaises(SystemExit) as cm:
                main(["agents", "--help"], prog="agyis")
            self.assertEqual(cm.exception.code, 0)
            out = mock_out.getvalue()
            self.assertIn("custodian", out)
            self.assertIn("investigator", out)
            self.assertNotIn("--allow-custom-agent", out)
            self.assertNotIn("--sync", out)

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["agents", "prompt", "custodian", "--json"])
            self.assertEqual(code, 0)
            pdata = json.loads(mock_out.getvalue().strip())
            self.assertEqual(pdata["role"], "custodian")
            self.assertIn("[AGYIS-ROLE: custodian]", pdata["prompt"])

    def test_cli_agents_wipe_preserves_third_party_and_personal_agents(self):
        """Verifies `agents --wipe --config-dir` never flags or deletes third-party or personal agents."""
        import harness.cli
        from harness.commands.agents import _audit_stale_agent_files

        temp_root = Path(self.temp_dir.name).resolve()
        base_gemini = temp_root / "gemini_wipe_safety"
        fake_cfg = base_gemini / "config"
        custom_root = temp_root / "ws_wipe_safety"

        third_party_agent = fake_cfg / "plugins" / "firebase" / "agents" / "firestore-rules-author.md"
        third_party_agent.parent.mkdir(parents=True, exist_ok=True)
        third_party_agent.write_text("# Firebase rules author\n", encoding="utf-8")

        personal_agent = fake_cfg / "agents" / "my_custom_agent.md"
        personal_agent.parent.mkdir(parents=True, exist_ok=True)
        personal_agent.write_text("# User personal custom agent\n", encoding="utf-8")

        legacy_global = fake_cfg / "agents" / "agyis_builder.md"
        legacy_global.write_text("# Legacy global agent\n", encoding="utf-8")

        agyis_plugin_agent = fake_cfg / "plugins" / "agyis-harness" / "agents" / "agyis_architect.md"
        agyis_plugin_agent.parent.mkdir(parents=True, exist_ok=True)
        agyis_plugin_agent.write_text("# Legacy agyis-harness plugin agent\n", encoding="utf-8")

        psl_plugin_agent = fake_cfg / "plugins" / "psl-agy-harness" / "harness" / "agents" / "agyis_auditor.md"
        psl_plugin_agent.parent.mkdir(parents=True, exist_ok=True)
        psl_plugin_agent.write_text("# Legacy psl-agy-harness plugin agent\n", encoding="utf-8")

        ws_legacy = custom_root / ".agents" / "agents" / "agyis_reviewer.md"
        ws_legacy.parent.mkdir(parents=True, exist_ok=True)
        ws_legacy.write_text("# Legacy workspace agent\n", encoding="utf-8")

        ws_custom = custom_root / ".agents" / "agents" / "my_custom_agent.md"
        ws_custom.write_text(
            "---\n"
            "name: my_custom_agent\n"
            "archetype: executioner\n"
            "description: User personal custom agent\n"
            "role: Executioner\n"
            "subagent: true\n"
            "mainAgent: true\n"
            "tools:\n"
            "  - read_file\n"
            "  - edit_file\n"
            "permissions:\n"
            "  read: true\n"
            "  write: true\n"
            "  execute: false\n"
            "  subagents: false\n"
            "---\n\n"
            "# My Custom Agent\n\n## Zero-Exploration Invariant\nRead only explicitly assigned targets.\n",
            encoding="utf-8",
        )

        # Third-party workspace `agents` symlink is preserved, whereas legacy `.agents/agents` symlink is flagged
        ws_unrelated_link = custom_root / "agents"
        symlink_or_skip(self, ws_unrelated_link, third_party_agent.parent)
        obs_ws = Path(self.temp_dir.name) / "ws_obsolete_link"
        obs_ws.mkdir(parents=True, exist_ok=True)
        symlink_or_skip(self, obs_ws / "agents", Path(".agents/agents"), target_is_directory=True)
        obs_stale_paths = {item["path"] for item in _audit_stale_agent_files(obs_ws, fake_cfg)}
        self.assertIn(str(obs_ws / "agents"), obs_stale_paths)

        # Surface `agents` symlinks: obsolete config_dir/agents removed; third-party / other-plugin preserved
        obsolete_surf_link = base_gemini / "antigravity" / "agents"
        obsolete_surf_link.parent.mkdir(parents=True, exist_ok=True)
        symlink_or_skip(self, obsolete_surf_link, fake_cfg / "agents")

        third_party_surf_link = base_gemini / "antigravity-cli" / "agents"
        third_party_surf_link.parent.mkdir(parents=True, exist_ok=True)
        symlink_or_skip(self, third_party_surf_link, third_party_agent.parent)

        stale_paths = {item["path"] for item in _audit_stale_agent_files(custom_root, fake_cfg)}
        self.assertNotIn(str(third_party_agent), stale_paths)
        self.assertNotIn(str(personal_agent), stale_paths)
        self.assertNotIn(str(ws_custom), stale_paths)
        self.assertNotIn(str(ws_unrelated_link), stale_paths)
        self.assertIn(str(legacy_global), stale_paths)
        self.assertIn(str(agyis_plugin_agent), stale_paths)
        self.assertIn(str(psl_plugin_agent), stale_paths)
        self.assertIn(str(ws_legacy), stale_paths)

        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(fake_cfg)}), patch.object(harness.cli, "_TEST_WORKSPACE_ROOT", custom_root):
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "--wipe", "--dry-run", "--config-dir", str(fake_cfg), "--json"])
                self.assertEqual(code, 0)
                dry_data = json.loads(mock_out.getvalue().strip())
                self.assertTrue(dry_data["dry_run"])
                dry_removed = set(dry_data["removed"])
                dry_surf_removed = set(dry_data["surface_links_removed"])
                self.assertNotIn(str(third_party_agent), dry_removed)
                self.assertNotIn(str(personal_agent), dry_removed)
                self.assertNotIn(str(ws_custom), dry_removed)
                self.assertNotIn(str(ws_unrelated_link), dry_removed)
                self.assertIn(str(legacy_global.resolve()), dry_removed)
                self.assertIn(str(agyis_plugin_agent.resolve()), dry_removed)
                self.assertIn(str(psl_plugin_agent.resolve()), dry_removed)
                self.assertIn(str(ws_legacy.resolve()), dry_removed)
                self.assertIn(str(obsolete_surf_link.resolve()), {str(Path(p).resolve()) for p in dry_surf_removed} | dry_surf_removed)
                self.assertNotIn(str(third_party_surf_link), dry_surf_removed)
                self.assertTrue(ws_legacy.is_file())

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "--wipe", "--config-dir", str(fake_cfg), "--json"])
                self.assertEqual(code, 0)
                wipe_data = json.loads(mock_out.getvalue().strip())
                removed = set(wipe_data["removed"])
                surf_removed = set(wipe_data["surface_links_removed"])
                self.assertNotIn(str(third_party_agent), removed)
                self.assertNotIn(str(personal_agent), removed)
                self.assertNotIn(str(ws_custom), removed)
                self.assertNotIn(str(ws_unrelated_link), removed)
                self.assertIn(str(legacy_global.resolve()), removed)
                self.assertIn(str(agyis_plugin_agent.resolve()), removed)
                self.assertIn(str(psl_plugin_agent.resolve()), removed)
                self.assertIn(str(ws_legacy.resolve()), removed)
                self.assertIn(str(obsolete_surf_link.resolve()), {str(Path(p).resolve()) for p in surf_removed} | surf_removed)
                self.assertNotIn(str(third_party_surf_link), surf_removed)

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["agents", "validate", "--config-dir", str(fake_cfg), "--json"])
                self.assertEqual(code, 0)
                val_data = json.loads(mock_out.getvalue().strip())
                self.assertTrue(val_data["valid"])
                self.assertEqual(val_data["stale_custom_agents"], [])
                self.assertEqual(val_data["custom_agent_files"], 1)

        self.assertTrue(third_party_agent.is_file())
        self.assertTrue(personal_agent.is_file())
        self.assertTrue(ws_custom.is_file())
        self.assertTrue(ws_unrelated_link.is_symlink())
        self.assertTrue(third_party_surf_link.is_symlink())
        self.assertFalse(obsolete_surf_link.is_symlink())
        self.assertFalse(legacy_global.exists())
        self.assertFalse(agyis_plugin_agent.exists())
        self.assertFalse(psl_plugin_agent.exists())
        self.assertFalse(ws_legacy.exists())

    def test_cli_hook_dispatch_safety(self):
        """Verifies `psl hook safety` dispatches to command_safety_hook."""
        payload = {
            "conversationId": "test-cli-hook",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "ls -la"},
            },
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["hook", "safety"])
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_cli_hook_dispatch_anti_loop(self):
        """Verifies `psl hook anti-loop` dispatches to anti_loop_hook."""
        payload = {
            "conversationId": "test-cli-anti-loop",
            "toolCall": {
                "name": "view_file",
                "args": {"AbsolutePath": "/workspace/test.py"},
            },
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["hook", "anti-loop"])
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_cli_hook_dispatch_compactor(self):
        """Verifies `psl hook compactor` dispatches to output_compactor_hook."""
        payload = {
            "conversationId": "test-cli-compactor",
            "toolOutput": "Short output",
            "exitCode": 0,
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["hook", "compactor"])
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res, {})

    def test_cli_hook_dispatch_verification_fence(self):
        """Verifies `psl hook verification-fence` dispatches cleanly to completion_fence_hook."""
        payload = {
            "conversationId": "test-cli-fence",
            "action": "evaluate_stop",
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["hook", "verification-fence"])
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_cli_hook_dispatch_anti_drift(self):
        """Verifies `psl hook anti-drift` and its aliases dispatch to anti_drift_hook."""
        payload = {
            "conversationId": "test-cli-drift",
            "action": "check_drift",
            "target_file": "main.py",
            "plan_files": ["main.py"],
        }
        for alias in ("anti-drift", "drift", "anti_drift"):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["hook", alias])
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")

    def test_cli_test_runner(self):
        """Verifies `psl test` runs discovery against an isolated test folder without self-recursion."""
        sample_test = (
            "import unittest\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertTrue(True)\n"
        )
        sample_file = Path(self.temp_dir.name) / "test_sample.py"
        sample_file.write_text(sample_test, encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO), \
             patch("sys.stderr", new_callable=io.StringIO):
            code = main(["test", "-s", self.temp_dir.name])
            self.assertEqual(code, 0)

    def test_cli_test_runner_clears_verification_states(self):
        """Verifies `psl test` clears dirty flags across active state files."""
        from harness.hooks import completion_fence_hook
        # Record dirty states in multiple conversation files
        completion_fence_hook.record_edit("src/file1.py", conv_id="conv-1")
        completion_fence_hook.record_edit("src/file2.py", conv_id="conv-2")

        state1 = completion_fence_hook.load_state(conv_id="conv-1")
        self.assertTrue(state1["code_dirty"])

        sample_test = (
            "import unittest\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertTrue(True)\n"
        )
        sample_file = Path(self.temp_dir.name) / "test_clear_state_sample.py"
        sample_file.write_text(sample_test, encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO), \
             patch("sys.stderr", new_callable=io.StringIO):
            code = main(["test", "-s", self.temp_dir.name])
            self.assertEqual(code, 0)

        # Both states should now have code_dirty = False
        state1_after = completion_fence_hook.load_state(conv_id="conv-1")
        state2_after = completion_fence_hook.load_state(conv_id="conv-2")
        self.assertFalse(state1_after["code_dirty"])
        self.assertFalse(state2_after["code_dirty"])
        self.assertEqual(state1_after["block_count"], 0)
        self.assertEqual(state2_after["block_count"], 0)

    def test_cli_audit_portable_extract_and_rejects_pipeline_stages(self):
        """Verifies `agyis audit extract` dispatches to portable extract_runner and removed pipeline stages fail."""
        custom_db = (Path(self.temp_dir.name) / "portable.db").resolve()
        with patch("harness.telemetry.extract_runner.run_jsonl_extract", return_value=0) as mock_extract:
            code = main(["audit", "extract", "--db", str(custom_db), "--limit", "5", "--reset", "--backfill"])
            self.assertEqual(code, 0)
            mock_extract.assert_called_once_with(
                custom_db,
                limit=5,
                reset=True,
                force=False,
                backfill_volumes=True,
            )

        for removed_stage in ("all", "benchmark", "clusters", "artifacts", "configs", "session", "eras", "export-site"):
            with patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as ctx:
                    main(["audit", removed_stage])
                self.assertEqual(ctx.exception.code, 2)

    def test_cli_project_subcommand_and_onboard_ensure_project_flag(self):
        """Verifies `agyis project {list,ensure}` dispatch and `onboard --ensure-project` parser wiring."""
        from harness.cli import build_parser

        parser = build_parser()
        self.assertFalse(parser.parse_args(["onboard"]).ensure_project)
        self.assertTrue(parser.parse_args(["onboard", "--ensure-project"]).ensure_project)

        cfg_dir = Path(self.temp_dir.name) / "agyis_cfg"
        ws_dir = Path(self.temp_dir.name) / "sample_ws"
        ws_dir.mkdir(parents=True)

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = main(["project", "ensure", str(ws_dir), "--config-dir", str(cfg_dir), "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(mock_out.getvalue())
            self.assertTrue(data["success"])
            self.assertEqual(data["action"], "would_create")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = main(["project", "list", "--config-dir", str(cfg_dir), "--json"])
            self.assertEqual(rc, 0)
            listed = json.loads(mock_out.getvalue())
            self.assertEqual(listed["count"], 0)

    def test_cli_test_allow_no_tests_parser_and_delegated_forwarding(self):
        """Verifies `agyis test --allow-no-tests` is registered on parser and forwarded on re-exec."""
        import sys as _sys
        from harness.cli import build_parser
        from harness.commands.test import _build_delegated_test_cmd

        parser = build_parser("agyis")
        self.assertFalse(parser.parse_args(["test"]).allow_no_tests)
        parsed = parser.parse_args(["test", "--full", "--allow-no-tests", "--json"])
        self.assertTrue(parsed.allow_no_tests)
        self.assertTrue(parsed.full)
        self.assertTrue(parsed.json)

        forwarded = _build_delegated_test_cmd(_sys.executable, parsed)
        self.assertIn("--allow-no-tests", forwarded)
        self.assertIn("--full", forwarded)
        self.assertIn("--json", forwarded)

    def test_cli_crosstalk_dispatch_and_no_delete_subcommand(self) -> None:
        """Verifies `agyis crosstalk` parser registration, status --json, and absence of delete."""
        from harness.cli import build_parser

        parser = build_parser("agyis")
        parsed = parser.parse_args(["crosstalk", "status", "--json"])
        self.assertEqual(parsed.subcommand, "crosstalk")
        self.assertEqual(parsed.crosstalk_action, "status")

        cfg_dir = Path(self.temp_dir.name) / "xt_cfg"
        app_dir = Path(self.temp_dir.name) / "xt_app"
        ws_dir = Path(self.temp_dir.name) / "xt_ws"
        ws_dir.mkdir(parents=True, exist_ok=True)
        with patch.dict(
            os.environ,
            {
                "AGYIS_CONFIG_DIR": str(cfg_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(app_dir),
                "ANTIGRAVITY_LS_ADDRESS": "",
                "ANTIGRAVITY_CSRF_TOKEN": "",
                "ANTIGRAVITY_CONVERSATION_ID": "",
            },
        ), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = main(["crosstalk", "status", "--workspace", str(ws_dir), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(mock_out.getvalue())
            self.assertTrue(payload["success"])
            self.assertEqual(payload["recent_count"], 0)


class TestCliParityAndLaunchers(unittest.TestCase):
    """Tests CLI help forwarding, clean --caches, test --json, rules --lint --dedup, skills env, and bin_launcher."""

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_re_and_ext_help_forwarding(self) -> None:
        for cmd_name in ("re", "ext"):
            with patch("sys.stdout", new_callable=io.StringIO) as out_buf:
                with self.assertRaises(SystemExit) as ctx:
                    main([cmd_name, "--help"], prog="agyis")
                self.assertEqual(ctx.exception.code, 0)
                self.assertIn(f"agyis {cmd_name}", out_buf.getvalue())

    def test_clean_caches_dry_run_and_live(self) -> None:
        for rel in (".next", ".turbo", "node_modules/.cache"):
            d = self.ws / rel
            d.mkdir(parents=True, exist_ok=True)
            (d / "artifact.tmp").write_text("stale", encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO) as out_dry:
            code_dry = main(["clean", "-w", str(self.ws), "--caches", "--dry-run", "--json"], prog="agyis")
            self.assertEqual(code_dry, 0)
            data_dry = json.loads(out_dry.getvalue())
            self.assertEqual(data_dry["caches"]["count"], 3)
            self.assertTrue((self.ws / ".next").exists())

        with patch("sys.stdout", new_callable=io.StringIO) as out_live:
            code_live = main(["clean", "-w", str(self.ws), "--caches", "--json"], prog="agyis")
            self.assertEqual(code_live, 0)
            data_live = json.loads(out_live.getvalue())
            self.assertEqual(data_live["caches"]["count"], 3)
            self.assertFalse((self.ws / ".next").exists())
            self.assertFalse((self.ws / ".turbo").exists())

    def test_cmd_test_json_across_modes(self) -> None:
        test_dir = self.ws / "sample_tests"
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "test_mini.py").write_text(
            "import unittest\nclass M(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        orig_cwd = os.getcwd()
        os.chdir(self.ws)
        try:
            with patch("sys.stdout", new_callable=io.StringIO) as out_buf, \
                 patch("harness.commands.test._record_verification_all"):
                code = main(["test", "-s", str(test_dir), "--json"], prog="agyis")
                self.assertEqual(code, 0)
                payload = json.loads(out_buf.getvalue())
                self.assertTrue(payload["passed"])
                self.assertEqual(payload["mode"], "unittest")
                self.assertEqual(payload["tests_run"], 1)

            init_git_repo(self.ws, branch="main", user_name="T", user_email="t@e.com")
            git_run(self.ws, "add", ".")
            git_run(self.ws, "commit", "-m", "init")
            with patch("sys.stdout", new_callable=io.StringIO) as diff_buf, \
                 patch("harness.commands.test._record_verification_all"):
                code_diff = main(["test", "--diff", "--json"], prog="agyis")
                self.assertEqual(code_diff, 0)
                diff_data = json.loads(diff_buf.getvalue())
                self.assertTrue(diff_data["passed"])
                self.assertEqual(diff_data["mode"], "diff")
        finally:
            os.chdir(orig_cwd)

    def test_rules_lint_and_dedup_combined_and_skills_env(self) -> None:
        # 1. rules --lint --dedup in a single invocation
        fake_dedup = {"pruned_files": [str(self.ws / "AGENTS.md")], "tokens_saved": 12, "chars_removed": 48, "removed_sections": ["dup"]}
        fake_lint = {"workspace": str(self.ws), "clean": True, "files_scanned": 2, "echoes": []}
        with patch("harness.commands.rules.enforce_single_source_rules", return_value=fake_dedup) as mock_d, \
             patch("harness.commands.rules.lint_rule_echo", return_value=fake_lint) as mock_l, \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            code = main(["rules", "-w", str(self.ws), "--lint", "--dedup", "--json"], prog="agyis")
            self.assertEqual(code, 0)
            mock_d.assert_called_once()
            mock_l.assert_called_once()
            data = json.loads(out_buf.getvalue())
            self.assertIn("lint", data)
            self.assertIn("dedup", data)
            self.assertTrue(data["clean"])

        # 2. skills --prune-duplicates honors AGYIS_CONFIG_DIR
        cfg_dir = self.ws / "custom_cfg"
        (cfg_dir / "plugins" / "p1" / "skills" / "my-skill").mkdir(parents=True, exist_ok=True)
        (cfg_dir / "plugins" / "p1" / "skills" / "my-skill" / "SKILL.md").write_text("# S\n", encoding="utf-8")
        ws_skill = self.ws / ".agents" / "skills" / "my-skill"
        ws_skill.mkdir(parents=True, exist_ok=True)
        (ws_skill / "SKILL.md").write_text("# Duplicate\n", encoding="utf-8")
        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(cfg_dir)}), \
             patch("sys.stdout", new_callable=io.StringIO) as sk_out:
            code_sk = main(["skills", "--prune-duplicates", "-w", str(self.ws), "--json"], prog="agyis")
            self.assertEqual(code_sk, 0)
            sk_data = json.loads(sk_out.getvalue())
            self.assertEqual(sk_data["total_pruned"], 1)
            self.assertFalse(ws_skill.exists())

    def test_bin_launcher_preserves_uv_or_packaged_python(self) -> None:
        from harness.delivery.bin_launcher import _resolve_launcher_python, install_launchers

        bin_dir = self.ws / "bin"
        target_dir = self.ws / "plugin"
        source_dir = self.ws / "site-packages"
        target_dir.mkdir()
        source_dir.mkdir()
        fake_uv_py = "/home/testuser/.local/share/uv/tools/agyis-harness/bin/python3"

        with patch("harness.delivery.bin_launcher.is_packaged_wheel_install", return_value=True), \
             patch.object(sys, "prefix", "/home/testuser/.local/share/uv/tools/agyis-harness"), \
             patch.object(sys, "base_prefix", "/usr"), \
             patch.object(sys, "executable", fake_uv_py):
            resolved = _resolve_launcher_python(source_dir)
            if os.name == "nt":
                self.assertEqual(resolved.replace("\\", "/").endswith(fake_uv_py), True)
            else:
                self.assertEqual(resolved, fake_uv_py)
            agyis_bin = install_launchers(bin_dir, [], source_dir, target_dir)
            txt = agyis_bin.read_text(encoding="utf-8")
            if os.name == "nt":
                first_line = txt.splitlines()[0].replace("\\", "/")
                self.assertTrue(first_line.startswith("#!") and first_line.endswith(fake_uv_py))
            else:
                self.assertTrue(txt.startswith(f"#!{fake_uv_py}\n"))
            self.assertIn("_AGYIS_LAUNCHER_REEXEC", txt)
            self.assertIn("os.environ.pop('_AGYIS_LAUNCHER_REEXEC', None)", txt)
            self.assertIn("os.path.abspath(sys.executable)", txt)
            self.assertNotIn("#!/usr/bin/env python3\n", txt)

        # Source checkout launcher also uses abspath + reexec loop guard & cleanup
        with patch("harness.delivery.bin_launcher.is_packaged_wheel_install", return_value=False):
            checkout_dir = self.ws / "repo_src"
            checkout_dir.mkdir()
            agyis_src_bin = install_launchers(self.ws / "bin_src", [], checkout_dir, target_dir)
            src_txt = agyis_src_bin.read_text(encoding="utf-8")
            self.assertIn("os.path.normcase(os.path.abspath(sys.executable)) != os.path.normcase(target_py_abs)", src_txt)
            self.assertIn("os.environ.pop('_AGYIS_LAUNCHER_REEXEC', None)", src_txt)

    def test_cmd_test_delegates_to_cwd_checkout_and_forwards_flags(self) -> None:
        """cmd_test delegates to CWD checkout venv/PYTHONPATH when REPO_ROOT != cwd (Issue #120)."""
        import harness.commands.test as test_cmd_mod

        cwd_repo = self.ws / "cwd_checkout"
        cwd_repo.mkdir(parents=True)
        (cwd_repo / "pyproject.toml").write_text('[project]\nname = "agyis-harness"\n', encoding="utf-8")
        (cwd_repo / "tests").mkdir()
        (cwd_repo / "harness").mkdir()
        (cwd_repo / "harness" / "__init__.py").write_text("", encoding="utf-8")
        (cwd_repo / "harness" / "cli.py").write_text(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "def main():\n"
            "    payload = {\n"
            "        'cwd': str(Path.cwd().resolve()),\n"
            "        'argv': sys.argv[1:],\n"
            "        'pypath_first': sys.path[0],\n"
            "        'reexec': os.environ.get('_AGYIS_TEST_REEXEC'),\n"
            "        'venv_ran': os.environ.get('CWD_VENV_RAN', ''),\n"
            "    }\n"
            "    print(json.dumps(payload))\n"
            "    return 3 if '--verbose' in sys.argv else 0\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(main())\n",
            encoding="utf-8",
        )
        venv_py = cwd_repo / ".venv" / "bin" / "python"
        venv_py.parent.mkdir(parents=True, exist_ok=True)
        venv_py.write_text(
            f"#!/bin/sh\nexport CWD_VENV_RAN=1\nexec {sys.executable!r} \"$@\"\n",
            encoding="utf-8",
        )
        venv_py.chmod(0o755)

        orig_cwd = os.getcwd()
        os.chdir(cwd_repo)
        try:
            with patch.object(test_cmd_mod, "REPO_ROOT", self.ws / "other_installed_root"), \
                 patch.dict(os.environ, {"PYTHONPATH": str(self.ws / "stale_root")}, clear=False), \
                 patch("sys.stdout", new_callable=io.StringIO) as out_buf:
                os.environ.pop("_AGYIS_TEST_REEXEC", None)
                rc = main(["test", "--json", "--verbose", "--no-buffer"], prog="agyis")

            self.assertEqual(rc, 3)
            delegated = json.loads(out_buf.getvalue().strip())
            self.assertEqual(delegated["cwd"], str(cwd_repo.resolve()))
            self.assertEqual(delegated["reexec"], "1")
            self.assertEqual(delegated["venv_ran"], "1")
            self.assertEqual(delegated["pypath_first"], str(cwd_repo.resolve()))
            self.assertIn("--json", delegated["argv"])
            self.assertIn("--verbose", delegated["argv"])
            self.assertIn("--no-buffer", delegated["argv"])
        finally:
            os.chdir(orig_cwd)

    def test_cmd_test_same_root_inserts_cwd_at_sys_path_zero_for_package_imports(self) -> None:
        """cmd_test sets sys.path[0] to cwd and top_level_dir cleanly so tests/pipeline/server import (Issue #120)."""
        from harness.delivery.constants import REPO_ROOT as REAL_REPO_ROOT

        repo = self.ws / "local_repo"
        (repo / "tests").mkdir(parents=True)
        (repo / "pipeline").mkdir()
        (repo / "server").mkdir()
        (repo / "pyproject.toml").write_text('[project]\nname = "agyis-harness"\n', encoding="utf-8")
        symlink_or_skip(self, repo / "harness", REAL_REPO_ROOT / "harness")
        (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (repo / "tests" / "helper_pkg.py").write_text("VALUE = 'tests-ok'\n", encoding="utf-8")
        (repo / "pipeline" / "__init__.py").write_text("VALUE = 'pipeline-ok'\n", encoding="utf-8")
        (repo / "server" / "__init__.py").write_text("VALUE = 'server-ok'\n", encoding="utf-8")
        (repo / "tests" / "test_pkg_imports.py").write_text(
            "import sys, unittest\n"
            "import pipeline\n"
            "import server\n"
            "import tests.helper_pkg as helper_pkg\n"
            "class PkgImportTest(unittest.TestCase):\n"
            "    def test_imports(self):\n"
            "        self.assertEqual(pipeline.VALUE, 'pipeline-ok')\n"
            "        self.assertEqual(server.VALUE, 'server-ok')\n"
            "        self.assertEqual(helper_pkg.VALUE, 'tests-ok')\n"
            f"        self.assertEqual(sys.path[0], {str(repo.resolve())!r})\n",
            encoding="utf-8",
        )

        # Invoke harness.commands.test.cmd_test in a fresh interpreter with repo initially
        # removed from sys.path so cmd_test itself must wire sys.path[0] and top_level_dir.
        probe_code = (
            "import argparse, os, sys\n"
            "from pathlib import Path\n"
            "import harness.commands.test as tmod\n"
            "target_repo = Path(os.environ['TEST_TARGET_REPO']).resolve()\n"
            "tmod.REPO_ROOT = target_repo\n"
            "tmod._record_verification_all = lambda **kw: None\n"
            "sys.path[:] = [p for p in sys.path if p not in ('', str(target_repo))]\n"
            "args = argparse.Namespace(json=True, verbose=False, no_buffer=False, start_dir=None, "
            "diff=False, affected=False, branch=None, pkg=None, full=False, harmonize=False, dry_run=False, mutation=False)\n"
            "sys.exit(tmod.cmd_test(args))\n"
        )
        env = {k: v for k, v in os.environ.items() if k not in ("_AGYIS_TEST_REEXEC",)}
        env["PYTHONPATH"] = str(REAL_REPO_ROOT.resolve())
        env["TEST_TARGET_REPO"] = str(repo.resolve())
        proc = subprocess.run(
            [sys.executable, "-c", probe_code],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
        payload = json.loads(proc.stdout.strip())
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["tests_run"], 1)


if __name__ == "__main__":
    unittest.main()
