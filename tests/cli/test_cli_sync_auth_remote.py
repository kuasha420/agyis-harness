#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration tests for harness/cli.py
"""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.cli import main

import pytest

pytestmark = pytest.mark.unit

DYNAMIC_TEST_MODULES = (
    "test_sample",
    "test_clear_state_sample",
    "test_dual_cli_sample",
)


class TestCliSyncAuthRemote(unittest.TestCase):
    """CLI auth, sync, subagents, remote, and deprecated psl alias tests."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.orig_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_agyis_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_brain_dir = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
        self.orig_gemini_brain_dir = os.environ.get("GEMINI_BRAIN_DIR")
        self.orig_sync_endpoint = os.environ.get("AGYIS_SYNC_ENDPOINT")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = self.temp_dir.name
        os.environ["AGYIS_SYNC_ENDPOINT"] = "http://localhost:8000"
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
        if self.orig_sync_endpoint is not None:
            os.environ["AGYIS_SYNC_ENDPOINT"] = self.orig_sync_endpoint
        else:
            os.environ.pop("AGYIS_SYNC_ENDPOINT", None)
        self.temp_dir.cleanup()

    def test_cli_auth_login(self):
        """Verifies `psl auth login` validates token and saves credentials."""
        buf = io.StringIO()
        with patch("harness.telemetry.sync.verify_auth_token", return_value={"status": "ok", "authenticated": True, "username": "alice", "org": "example-org"}), \
             contextlib.redirect_stdout(buf):
            code = main(["auth", "login", "--token", "test-token-123", "--endpoint", "https://hub.example.com"])
            self.assertEqual(code, 0)
            self.assertIn("Successfully authenticated as alice", buf.getvalue())

        from harness.telemetry import config
        creds = config.load_credentials()
        self.assertEqual(creds["token"], "test-token-123")
        self.assertIn("alice", creds.get("github_username", ""))
        self.assertIs(creds.get("authenticated", True), True)
        cfg = config.load_config()
        self.assertEqual(cfg["endpoint"], "https://hub.example.com")

    def test_cli_auth_login_with_gh(self):
        """Verifies `psl auth login --gh` lifts token via gh CLI."""
        buf = io.StringIO()
        with patch("harness.telemetry.config.get_gh_cli_token", return_value="gho_cli_token_999") as mock_gh, \
             patch("harness.telemetry.sync.verify_auth_token", return_value={"status": "ok", "authenticated": True, "username": "gh-alice", "org": "mesh"}), \
             contextlib.redirect_stdout(buf):
            code = main(["auth", "login", "--gh", "--endpoint", "https://hub.example.com"])
            self.assertEqual(code, 0)
            self.assertEqual(mock_gh.call_count, 1)
            self.assertIn("Successfully authenticated as gh-alice", buf.getvalue())

        from harness.telemetry import config
        creds = config.load_credentials()
        self.assertEqual(creds["token"].split("_")[-1], "999")
        self.assertEqual(creds["github_username"].split("-")[0], "gh")
        self.assertEqual(len(creds["token"]), len("gho_cli_token_999"))

    def test_cli_auth_login_workspace_scope(self):
        """Verifies `psl auth login --workspace` persists endpoint into workspace config."""
        ws_root = Path(self.temp_dir.name) / "workspace"
        (ws_root / ".git").mkdir(parents=True)

        with patch("harness.telemetry.config.find_workspace_root", return_value=ws_root), \
             patch("harness.telemetry.sync.verify_auth_token", return_value={"status": "ok", "authenticated": True, "username": "ws-alice"}), \
             patch("sys.stdout", new_callable=io.StringIO):
            code = main(["auth", "login", "--token", "tok-123", "--endpoint", "https://ws.example.com", "--workspace"])
            self.assertEqual(code, 0)

        ws_cfg_path = (ws_root / ".agyis" / "config.json") if (ws_root / ".agyis" / "config.json").exists() else (ws_root / ".psl" / "config.json")
        self.assertTrue(ws_cfg_path.exists())
        ws_data = json.loads(ws_cfg_path.read_text())
        self.assertEqual(ws_data["endpoint"], "https://ws.example.com")

        # Legacy .psl directory is no longer used; writes canonically to .agyis/config.json
        legacy_ws = Path(self.temp_dir.name) / "legacy_workspace"
        (legacy_ws / ".psl").mkdir(parents=True)
        (legacy_ws / ".git").mkdir(parents=True)
        with patch("harness.telemetry.config.find_workspace_root", return_value=legacy_ws), \
             patch("harness.telemetry.sync.verify_auth_token", return_value={"status": "ok", "authenticated": True, "username": "ws-alice"}), \
             patch("sys.stdout", new_callable=io.StringIO):
            code = main(["auth", "login", "--token", "tok-123", "--endpoint", "https://legacy.example.com", "--workspace"])
            self.assertEqual(code, 0)
        self.assertTrue((legacy_ws / ".agyis" / "config.json").exists())
        self.assertFalse((legacy_ws / ".psl" / "config.json").exists())
        legacy_data = json.loads((legacy_ws / ".agyis" / "config.json").read_text())
        self.assertEqual(legacy_data["endpoint"], "https://legacy.example.com")

    def test_cli_auth_status_and_logout(self):
        """Verifies `psl auth status` and `psl auth logout`."""
        from harness.telemetry import config
        config.save_credentials({"token": "ghp_1234567890abcdef", "github_username": "bob"})

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["auth", "status"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Authenticated: Yes", out)
            self.assertIn("Username:      bob", out)
            self.assertIn("ghp_****cdef", out)

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["auth", "logout"])
            self.assertEqual(code, 0)
            self.assertIn("Credentials cleared successfully", mock_out.getvalue())

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["auth", "status", "--json"])
            self.assertEqual(code, 1)
            data = json.loads(mock_out.getvalue())
            self.assertFalse(data["authenticated"])

    def test_cli_sync_bi_directional_default(self):
        """Verifies `psl sync` defaults to bi-directional sync and formats output."""
        mock_res = {
            "status": "success",
            "direction": "both",
            "push": {"sessions_pushed": 2, "steps_pushed": 5, "tool_calls_pushed": 3},
            "pull": {"sessions_inserted": 1, "steps_inserted": 2, "sessions_pulled": 1, "steps_pulled": 2},
        }
        with patch("harness.telemetry.sync.sync_telemetry", return_value=mock_res) as mock_sync, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["sync"])
            self.assertEqual(code, 0)
            mock_sync.assert_called_once_with(
                direction="both",
                interactive=False,
                endpoint=None,
                db_path=None,
                limit=None,
                dry_run=False,
                on_progress=unittest.mock.ANY,
            )
            out = mock_out.getvalue()
            self.assertIn("Telemetry sync completed successfully", out)
            self.assertIn("Pushed: 2 sessions", out)
            self.assertIn("Pulled: 1 new sessions", out)

    def test_cli_sync_flags_and_json(self):
        """Verifies `psl sync` flag variations: --push, --pull, --dry-run, --json."""
        recorded = []
        def _fake_sync(**kwargs):
            recorded.append(kwargs)
            return {
                "status": "dry_run",
                "direction": kwargs["direction"],
                "push": {"status": "dry_run", "sessions_pushed": 1},
                "pull": None,
            }

        buf = io.StringIO()
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=_fake_sync), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--push", "--dry-run", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(len(recorded), 1)
            self.assertIs(recorded[0]["dry_run"], True)
            self.assertIsNone(recorded[0]["on_progress"])
            data = json.loads(buf.getvalue())
            self.assertEqual(data["push"]["sessions_pushed"], 1)
            self.assertIsNone(data["pull"])
            self.assertIn("direction", data)

    def test_cli_sync_with_db_flag(self):
        """Verifies `psl sync --db <path>` passes custom db path to sync_telemetry."""
        mock_res = {"status": "success", "direction": "both", "push": None, "pull": None}
        custom_db = Path(self.temp_dir.name) / "custom.db"
        with patch("harness.telemetry.sync.sync_telemetry", return_value=mock_res) as mock_sync, \
             patch("sys.stdout", new_callable=io.StringIO):
            code = main(["sync", "--db", str(custom_db)])
            self.assertEqual(code, 0)
            mock_sync.assert_called_once_with(
                direction="both",
                interactive=False,
                endpoint=None,
                db_path=str(custom_db),
                limit=None,
                dry_run=False,
                on_progress=unittest.mock.ANY,
            )

    def test_cli_sync_with_session_id_ingestion(self):
        """Verifies `psl sync --session-id <id>` ingests session before synchronizing."""
        import sqlite3
        mock_res = {"status": "success", "direction": "both", "push": None, "pull": None}
        dummy_t = Path(self.temp_dir.name) / "transcript.jsonl"
        dummy_t.write_text('{"step_index": 0, "type": "USER_INPUT", "content": "hi"}\n', encoding="utf-8")
        db_file = Path(self.temp_dir.name) / "test_ingest.db"
        buf = io.StringIO()
        with patch("harness.trajectory.transcript_reader.find_transcript_path", return_value=(dummy_t, None)), \
             patch("harness.telemetry.sync.sync_telemetry", return_value=mock_res), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--session-id", "test-sess-123", "--db", str(db_file)])
            self.assertEqual(code, 0)
            self.assertTrue(db_file.exists())
            with contextlib.closing(sqlite3.connect(db_file)) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("sessions", tables)
            self.assertIn("Telemetry sync completed", buf.getvalue())

    def test_cli_sync_systemd(self):
        """Verifies `psl sync --systemd` prints the systemd service file."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["sync", "--systemd"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("[Unit]", out)
            self.assertIn("ExecStart=", out)

    def test_cli_sync_review_flag(self):
        """Verifies `psl sync --review` passes review=True to sync_telemetry."""
        recorded = []
        def _fake_sync(**kwargs):
            recorded.append(kwargs)
            return {"status": "success", "direction": "both", "push": None, "pull": None}

        buf = io.StringIO()
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=_fake_sync), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--review"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertIs(recorded[0]["review"], True)
        self.assertEqual(recorded[0]["direction"], "both")
        self.assertFalse(recorded[0]["dry_run"])

    def test_cli_sync_developer_filter(self):
        """Verifies `agyis sync --pull --developer <user>` passes developer argument."""
        recorded = []
        def _fake_sync(**kwargs):
            recorded.append(kwargs)
            return {"status": "success", "direction": "pull", "push": None, "pull": {"sessions_inserted": 2}}

        buf = io.StringIO()
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=_fake_sync), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--pull", "--developer", "kuasha420"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["developer"], "kuasha420")
        self.assertEqual(recorded[0]["direction"], "pull")
        self.assertFalse(recorded[0]["dry_run"])

    def test_cli_sync_all_developers(self):
        """Verifies `agyis sync --pull --all` passes all_developers=True."""
        recorded = []
        def _fake_sync(**kwargs):
            recorded.append(kwargs)
            return {"status": "success", "direction": "pull", "push": None, "pull": {"sessions_inserted": 5}}

        buf = io.StringIO()
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=_fake_sync), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--pull", "--all"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertIs(recorded[0]["all_developers"], True)
        self.assertEqual(recorded[0]["direction"], "pull")
        self.assertFalse(recorded[0]["dry_run"])

    def test_cli_sync_since(self):
        """Verifies `agyis sync --pull --since <timestamp>` passes since argument."""
        recorded = []
        def _fake_sync(**kwargs):
            recorded.append(kwargs)
            return {"status": "success", "direction": "pull", "push": None, "pull": {"sessions_inserted": 1}}

        buf = io.StringIO()
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=_fake_sync), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--pull", "--since", "2026-10-01T00:00:00Z"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["since"], "2026-10-01T00:00:00Z")
        self.assertEqual(recorded[0]["direction"], "pull")
        self.assertFalse(recorded[0]["dry_run"])

    def test_cli_sync_watch_daemon(self):
        """Verifies `agyis sync --watch --interval 10.0` invokes watch_and_sync daemon."""
        recorded = []
        def _fake_watch(**kwargs):
            recorded.append(kwargs)
            return {"iterations": 2, "total_sessions_pushed": 4}

        buf = io.StringIO()
        with patch("harness.telemetry.sync.watch_and_sync", side_effect=_fake_watch), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--watch", "--interval", "10.0"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["interval_sec"], 10.0)
        self.assertIn("Watch daemon stopped: 2 iterations, 4 sessions pushed", buf.getvalue())

    def test_cli_sync_watch_daemon_json(self):
        """Verifies `agyis sync --watch --json` outputs formatted json."""
        mock_watch_res = {"iterations": 1, "total_sessions_pushed": 2}
        buf = io.StringIO()
        with patch("harness.telemetry.sync.watch_and_sync", return_value=mock_watch_res), \
             contextlib.redirect_stdout(buf):
            code = main(["sync", "--watch", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(set(data.keys()), {"iterations", "total_sessions_pushed"})
        self.assertEqual(data["iterations"], 1)
        self.assertGreater(data["total_sessions_pushed"], 0)

    def test_cli_sync_dry_run_pull_output(self):
        """Verifies human-readable formatting of pending pull counts in dry-run mode."""
        mock_res = {
            "status": "dry_run",
            "direction": "pull",
            "push": None,
            "pull": {"status": "dry_run", "sessions_to_pull": 1041, "sessions_pulled": 1041},
        }
        with patch("harness.telemetry.sync.sync_telemetry", return_value=mock_res), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["sync", "--pull", "--developer", "kuasha420", "--dry-run"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Telemetry sync completed successfully (dry run):", out)
            self.assertIn("Pending to pull: 1041 sessions", out)

    def test_cli_sync_error_auth_failure(self):
        """Verifies actionable stderr diagnostics on HTTP 401 unauthorized error."""
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=ValueError("Token verification failed (HTTP 401): Unauthorized")), \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = main(["sync"])
            self.assertEqual(code, 1)
            err = mock_err.getvalue()
            self.assertIn("Telemetry sync authentication failed (HTTP 401: Unauthorized)", err)
            self.assertIn("agyis auth login --gh", err)

    def test_cli_sync_error_forbidden(self):
        """Verifies actionable stderr diagnostics on HTTP 403 forbidden error."""
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=ValueError("Token verification failed (HTTP 403): Forbidden")), \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = main(["sync"])
            self.assertEqual(code, 1)
            err = mock_err.getvalue()
            self.assertIn("Telemetry sync authorization failed (HTTP 403: Forbidden)", err)
            self.assertIn("configured GitHub organization", err)

    def test_cli_sync_error_connection(self):
        """Verifies actionable stderr diagnostics on network connection error."""
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=ConnectionError("Failed to connect to telemetry hub")), \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = main(["sync"])
            self.assertEqual(code, 1)
            err = mock_err.getvalue()
            self.assertIn("Failed to connect to telemetry hub", err)
            self.assertIn("AGYIS_SYNC_ENDPOINT", err)

    def test_cli_sync_error_db_locked(self):
        """Verifies actionable stderr diagnostics on SQLite database locked error."""
        import sqlite3
        with patch("harness.telemetry.sync.sync_telemetry", side_effect=sqlite3.OperationalError("database is locked")), \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = main(["sync"])
            self.assertEqual(code, 1)
            err = mock_err.getvalue()
            self.assertIn("SQLite database error: database is locked", err)
            self.assertIn("Wait for active background operations to complete", err)

    def test_cli_subagents_subcommand(self):
        """Verifies `psl subagents` renders ASCII table and handles empty directories."""
        empty_brain = Path(self.temp_dir.name) / "empty_brain"
        empty_brain.mkdir()

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["subagents", "--brain-dir", str(empty_brain)])
            self.assertEqual(code, 0)
            self.assertIn("No active subagents found", mock_out.getvalue())

        # Now create mock subagents
        mock_brain = Path(self.temp_dir.name) / "mock_brain"
        sub_dir = mock_brain / "mock-subagent-1" / ".system_generated" / "logs"
        sub_dir.mkdir(parents=True)
        (sub_dir / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "content": "You are harness_builder to implement"})
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["subagents", "--brain-dir", str(mock_brain)])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertTrue("Agyis Active Subagents" in out or "PSL Active Subagents" in out)
            self.assertIn("Conversation ID", out)
            self.assertIn("harness_builder", out)

    def test_cli_subagents_json(self):
        """Verifies `psl subagents --json` outputs structured JSON."""
        mock_brain = Path(self.temp_dir.name) / "json_brain"
        sub_dir = mock_brain / "mock-json-sub" / ".system_generated" / "logs"
        sub_dir.mkdir(parents=True)
        (sub_dir / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "content": "You are harness_auditor, verifying"})
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["subagents", "--brain-dir", str(mock_brain), "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertIsInstance(data, list)
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["conversation_id"], "mock-json-sub")
            self.assertEqual(data[0]["role"], "harness_auditor")
            self.assertEqual(data[0]["health_zone"], "HEALTHY")
            self.assertEqual(data[0]["recommendation"], "REUSE")

    def test_cli_status_with_active_subagents(self):
        """Verifies `psl status` renders live subagents section when subagents are active."""
        from harness.subagents import SubagentContextStatus

        mock_status = SubagentContextStatus(
            conversation_id="test-sub-1234",
            role="ladder_executioner",
            step_count=25,
            token_count=12000,
            health_zone="HEALTHY",
            recommendation="REUSE",
            latency_ms=1.2,
        )
        with patch("harness.subagents.list_active_subagent_statuses", return_value=[mock_status]), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["status"])
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Live Active Subagents (1 active):", out)
            self.assertIn("ladder_executioner", out)
            self.assertIn("HEALTHY", out)

    def test_cli_remote_exec(self):
        """Verifies `psl remote exec` dispatches command to RemoteRunner."""
        from harness.remote import RemoteRunner
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "uptime 12:00:00\n"
        mock_proc.stderr = ""

        with patch.object(RemoteRunner, "run", return_value=mock_proc) as mock_run, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["remote", "exec", "user@target", "uptime"])
            self.assertEqual(code, 0)
            mock_run.assert_called_once()
            call_kwargs = mock_run.call_args[1]
            self.assertEqual(call_kwargs["target"], "user@target")
            self.assertEqual(call_kwargs["remote_cmd"], "uptime")
            self.assertIn("uptime 12:00:00", mock_out.getvalue())

    def test_cli_remote_script_streaming_and_staging(self):
        """Verifies `psl remote script` dispatches to ScriptStreamer stream and stage."""
        from harness.remote import ScriptStreamer
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "script done\n"
        mock_proc.stderr = ""

        script_file = Path(self.temp_dir.name) / "test_remote.sh"
        script_file.write_text("echo hi\n")

        with patch.object(ScriptStreamer, "stream_script", return_value=mock_proc) as mock_stream, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["remote", "script", "target-host", str(script_file)])
            self.assertEqual(code, 0)
            mock_stream.assert_called_once()
            self.assertIn("script done", mock_out.getvalue())

        with patch.object(ScriptStreamer, "stage_script", return_value=mock_proc) as mock_stage, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["remote", "script", "target-host", str(script_file), "--stage"])
            self.assertEqual(code, 0)
            mock_stage.assert_called_once()

    def test_cli_remote_triage(self):
        """Verifies `psl remote triage` dispatches to RemoteTriage and renders reports."""
        from harness.remote import RemoteTriage
        mock_report = {
            "target": "vps-box",
            "profile": "ports",
            "service": None,
            "exit_code": 0,
            "report_markdown": "### Triage Report\nListening on 80\n",
            "raw_output": "raw",
        }

        with patch.object(RemoteTriage, "run_triage", return_value=mock_report) as mock_triage, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["remote", "triage", "vps-box", "--profile", "ports"])
            self.assertEqual(code, 0)
            mock_triage.assert_called_once()
            self.assertIn("### Triage Report", mock_out.getvalue())

        # Test --json flag
        buf = io.StringIO()
        with patch.object(RemoteTriage, "run_triage", return_value=mock_report), \
             contextlib.redirect_stdout(buf):
            code = main(["remote", "triage", "vps-box", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(buf.getvalue().strip())
            self.assertEqual(data["exit_code"], 0)
            self.assertIn("Listening on 80", data["report_markdown"])
            self.assertIn("target", data)

    def test_cli_remote_socket(self):
        """Verifies `psl remote socket status` and `psl remote socket cleanup`."""
        from harness.remote import RemoteRunner
        runner = RemoteRunner()
        sock = runner.socket_dir / "cm_test_socket"
        sock.write_text("socket")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["remote", "socket", "status"])
            self.assertEqual(code, 0)
            self.assertIn("Active OpenSSH ControlMaster sockets", mock_out.getvalue())
            self.assertIn("cm_test_socket", mock_out.getvalue())

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["remote", "socket", "cleanup"])
            self.assertEqual(code, 0)
            self.assertIn("Cleaned up 1 active ControlMaster socket(s)", mock_out.getvalue())
            self.assertFalse(sock.exists())

    def test_cli_install_auto_restart_live_target_only(self):
        """Issue #121: Live Linux install restarts agyis-sync.service unless --no-restart, --dry-run, or custom --target."""
        import subprocess
        from harness.delivery.constants import DEFAULT_PLUGIN_DIR, DeliveryResult

        ok_res = DeliveryResult(
            success=True,
            mode="symlink",
            target_dir=DEFAULT_PLUGIN_DIR,
            source_dir=Path(self.temp_dir.name),
            items_installed=["harness"],
            message="Installed",
        )
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("AGYIS_PLUGINS_DIR", "AGYIS_TELEMETRY_DB")
        }
        iso_home = Path(self.temp_dir.name) / "install_home"
        clean_env["HOME"] = str(iso_home)
        clean_env["XDG_CONFIG_HOME"] = str(iso_home / ".config")
        clean_env["AGYIS_DATA_DIR"] = str(iso_home / ".local" / "share" / "agyis")
        ok_proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        with patch("harness.commands.install.sys.platform", "linux"), \
             patch.dict(os.environ, clean_env, clear=True), \
             patch("harness.delivery.PluginInstaller.install", return_value=ok_res), \
             patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=ok_proc) as mock_run:
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                self.assertEqual(main(["install", "--json"]), 0)
                data = json.loads(mock_out.getvalue())
                self.assertTrue(data["daemon_restart"]["restarted"])
                mock_run.assert_called_once_with(
                    ["systemctl", "--user", "try-restart", "agyis-sync.service"],
                    capture_output=True, text=True, timeout=5.0,
                )

            mock_run.reset_mock()
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                for argv in (
                    ["install", "--no-restart", "--json"],
                    ["install", "--dry-run", "--json"],
                    ["install", "--target", str(Path(self.temp_dir.name) / "custom_plugin"), "--json"],
                ):
                    self.assertEqual(main(argv), 0)
                    payload = json.loads(mock_out.getvalue())
                    self.assertNotIn("daemon_restart", payload)
                    mock_out.truncate(0)
                    mock_out.seek(0)
                self.assertEqual(mock_run.call_count, 0)

        with patch("harness.commands.install.sys.platform", "linux"), \
             patch.dict(os.environ, {"AGYIS_PLUGINS_DIR": str(Path(self.temp_dir.name) / "env_plugin")}, clear=False), \
             patch("harness.delivery.PluginInstaller.install", return_value=ok_res), \
             patch("subprocess.run") as mock_run, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            self.assertEqual(main(["install", "--json"]), 0)
            self.assertNotIn("daemon_restart", json.loads(mock_out.getvalue()))
            self.assertEqual(mock_run.call_count, 0)

        with patch("harness.commands.install.sys.platform", "win32"), \
             patch.dict(os.environ, clean_env, clear=True), \
             patch("harness.delivery.PluginInstaller.install", return_value=ok_res), \
             patch("subprocess.run") as mock_run, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            self.assertEqual(main(["install", "--json"]), 0)
            self.assertNotIn("daemon_restart", json.loads(mock_out.getvalue()))
            self.assertEqual(mock_run.call_count, 0)


if __name__ == "__main__":
    unittest.main()
