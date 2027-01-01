#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for bounded cross-device auto-pull in watch_and_sync,
agyis-sync.service unit generation, CLI watch flags, and agyis-audit-toolkit SKILL.md paths.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from typing import Any, Dict, List
import unittest
from unittest.mock import patch

import pytest

from harness import cli_parsers_core

pytestmark = pytest.mark.unit
from harness.cli import main as cli_main
from harness.commands import sync as sync_cmd
from harness.telemetry import sync
from harness.telemetry.db import get_sync_watermark
from harness.telemetry.extractor import ensure_telemetry_schema
from harness.telemetry.sync import daemon, systemd


class _JsonResp:
    """Minimal HTTP response context manager for urlopen boundary tests."""

    def __init__(self, payload: Dict[str, Any], status: int = 200) -> None:
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def __enter__(self) -> "_JsonResp":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False

    def read(self) -> bytes:
        return self._raw


class TestWatchCrossDevicePull(unittest.TestCase):
    """Verifies bounded cross-device pull cadence, backward compatibility, and local safety."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db_path = self.tmp / "telemetry.db"
        self.empty_brain = self.tmp / "brain"
        self.empty_brain.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.tmp / "state"
        self.config_dir = self.tmp / "config"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(
            os.environ,
            {"AGYIS_CONFIG_DIR": str(self.config_dir)},
            clear=False,
        )
        self._env_patch.start()
        conn = sqlite3.connect(self.db_path)
        ensure_telemetry_schema(conn)
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_compute_pull_every_n_boundaries(self) -> None:
        """Cadence helper computes bounded tick ratio with minimum 1."""
        self.assertEqual(daemon._compute_pull_every_n(5.0, 60.0), 12)
        self.assertEqual(daemon._compute_pull_every_n(5.0, 15.0), 3)
        self.assertEqual(daemon._compute_pull_every_n(60.0, 10.0), 1)
        self.assertEqual(daemon._compute_pull_every_n(0.0, 60.0), 1)
        self.assertEqual(daemon._compute_pull_every_n(5.0, 0.0), 1)

    def test_watch_and_sync_pull_cadence_triggers_on_interval_not_every_tick(self) -> None:
        """pull_in_watch=True with pull_interval_sec=60.0 at 5s ticks pulls on iters 1, 13, 25."""
        pull_iters: List[int] = []
        pull_kwargs: List[Dict[str, Any]] = []
        cur_iter = [0]

        def on_iter(idx: int, _payload: Dict[str, Any]) -> None:
            cur_iter[0] = idx

        def fake_pull(**kwargs: Any) -> Dict[str, Any]:
            pull_iters.append(cur_iter[0] + 1)
            pull_kwargs.append(kwargs)
            return {"sessions_pulled": 2}

        with patch("harness.telemetry.sync.push_local_sessions", return_value={"sessions_pushed": 0}), \
             patch("harness.telemetry.sync.pull_remote_sessions", side_effect=fake_pull), \
             patch("harness.telemetry.sync.daemon.time.sleep"):
            res = sync.watch_and_sync(
                interval_sec=5.0,
                db_path=self.db_path,
                endpoint="https://hub.example.test",
                token="test-tok",
                max_iterations=25,
                on_iteration=on_iter,
                brain_dir=self.empty_brain,
                state_dir=self.state_dir,
                pull_in_watch=True,
                include_self=True,
                pull_interval_sec=60.0,
            )

        self.assertEqual(res["iterations"], 25)
        self.assertEqual(pull_iters, [1, 13, 25])
        self.assertEqual(res["total_sessions_pulled"], 6)
        self.assertTrue(all(kw.get("include_self") is True for kw in pull_kwargs))

    def test_watch_cross_device_pull_uses_server_seq_cursor_and_preserves_newer_local(self) -> None:
        """Real SQLite + pull_remote_sessions path advances scope='self' server_seq and protects local rows."""
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, total_steps, origin_developer,
                origin_machine, source_kind, remote_synced_at, local_dirty
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                "sess-local-newer",
                "2026-12-28T09:00:00Z",
                10,
                "local",
                "desktop",
                "transcript_full",
                "2026-12-28T09:30:00Z",
            ),
        )
        conn.commit()
        conn.close()

        pull_urls: List[str] = []

        def fake_urlopen(req: Any, timeout: float = 30.0, **_kwargs: Any) -> _JsonResp:
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "/api/v1/sync/pull" not in url:
                return _JsonResp({"status": "accepted"})
            pull_urls.append(url)
            if len(pull_urls) == 1:
                return _JsonResp({
                    "sessions": [
                        {
                            "session_id": "sess-local-newer",
                            "start_time": "2026-12-28T09:00:00Z",
                            "total_steps": 4,
                            "origin_developer": "kuasha420",
                            "origin_machine": "desktop",
                            "source_kind": "transcript",
                            "remote_synced_at": "2026-12-28T09:10:00Z",
                            "server_seq": 100,
                        },
                        {
                            "session_id": "sess-laptop-1",
                            "start_time": "2026-12-28T10:05:00Z",
                            "total_steps": 6,
                            "origin_developer": "kuasha420",
                            "origin_machine": "devbox",
                            "source_kind": "transcript",
                            "remote_synced_at": "2026-12-28T10:06:00Z",
                            "server_seq": 101,
                        },
                    ],
                    "steps": [],
                    "tool_calls": [],
                    "user_interventions": [],
                    "next_after_seq": 101,
                    "has_more": False,
                })
            return _JsonResp({
                "sessions": [
                    {
                        "session_id": "sess-deck-1",
                        "start_time": "2026-12-28T10:15:00Z",
                        "total_steps": 3,
                        "origin_developer": "kuasha420",
                        "origin_machine": "psl-0000",
                        "source_kind": "transcript",
                        "remote_synced_at": "2026-12-28T10:16:00Z",
                        "server_seq": 102,
                    }
                ],
                "steps": [],
                "tool_calls": [],
                "user_interventions": [],
                "next_after_seq": 102,
                "has_more": False,
            })

        with patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("harness.telemetry.sync.daemon.time.sleep"):
            res = sync.watch_and_sync(
                interval_sec=5.0,
                db_path=self.db_path,
                endpoint="https://hub.example.test",
                token="test-tok",
                max_iterations=5,
                brain_dir=self.empty_brain,
                state_dir=self.state_dir,
                pull_in_watch=True,
                include_self=True,
                pull_interval_sec=15.0,
            )

        # Pull runs on iteration 1 and iteration 4 (every 3 ticks)
        self.assertEqual(len(pull_urls), 2)
        self.assertIn("include_self=true", pull_urls[0])
        self.assertIn("after_seq=101", pull_urls[1])
        self.assertIn("include_self=true", pull_urls[1])
        self.assertEqual(res["total_sessions_pulled"], 3)

        conn = sqlite3.connect(self.db_path)
        local_row = conn.execute(
            "SELECT origin_developer, total_steps, source_kind FROM sessions WHERE session_id = ?",
            ("sess-local-newer",),
        ).fetchone()
        self.assertEqual(local_row, ("local", 10, "transcript_full"))

        machines = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT session_id, origin_machine FROM sessions WHERE session_id IN ('sess-laptop-1', 'sess-deck-1')"
            ).fetchall()
        }
        self.assertEqual(machines, {"sess-laptop-1": "devbox", "sess-deck-1": "psl-0000"})

        wm = get_sync_watermark(conn, "self")
        conn.close()
        self.assertIsNotNone(wm)
        assert wm is not None
        self.assertEqual(wm[1], 102)

    def test_watch_and_sync_default_pull_in_watch_false_stays_backward_compatible(self) -> None:
        """Default watch_and_sync(run_once=True) without pull_in_watch does not issue pull requests."""
        seen_urls: List[str] = []

        def fake_urlopen(req: Any, timeout: float = 30.0, **_kwargs: Any) -> _JsonResp:
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen_urls.append(url)
            return _JsonResp({"status": "accepted"})

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = sync.watch_and_sync(
                interval_sec=0.01,
                db_path=self.db_path,
                endpoint="https://hub.example.test",
                token="test-tok",
                run_once=True,
                brain_dir=self.empty_brain,
                state_dir=self.state_dir,
            )

        self.assertEqual(res["iterations"], 1)
        self.assertEqual(res["total_sessions_pulled"], 0)
        self.assertFalse(any("/sync/pull" in u for u in seen_urls))


class TestSystemdAndCliCrossDevicePull(unittest.TestCase):
    """Verifies generated systemd units and CLI watch flags enable bounded cross-device pull."""

    def test_generate_systemd_service_includes_cross_device_pull_flags(self) -> None:
        unit_agyis = systemd.generate_systemd_service(
            agyis_bin="/usr/local/bin/agyis",
            interval_sec=5.0,
        )
        self.assertIn(
            "ExecStart=/usr/local/bin/agyis sync --watch --interval 5.0 --pull-self --pull-interval 60.0",
            unit_agyis,
        )

        unit_py = systemd.generate_systemd_service(
            python_bin="/usr/bin/python3",
            interval_sec=10.0,
            pull_interval_sec=120.0,
            working_dir="/opt/work",
        )
        self.assertIn(
            "ExecStart=/usr/bin/python3 -m harness.cli sync --watch --interval 10.0 --pull-self --pull-interval 120.0",
            unit_py,
        )

        unit_nopull = systemd.generate_systemd_service(
            agyis_bin="/usr/local/bin/agyis",
            interval_sec=5.0,
            pull_self=False,
        )
        self.assertIn(
            "ExecStart=/usr/local/bin/agyis sync --watch --interval 5.0 --no-pull",
            unit_nopull,
        )
        self.assertNotIn("--pull-self", unit_nopull)

    def test_install_service_persists_pull_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unit_default = Path(tmp) / "default.service"
            unit_managed = Path(tmp) / "managed.service"
            unit_custom = Path(tmp) / "custom.service"
            ok_proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
            with patch("shutil.which", side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("systemctl", "agyis") else None), \
                 patch("subprocess.run", return_value=ok_proc), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(systemd.install_service(interval=5.0, unit_path=unit_default), 0)
                self.assertEqual(systemd.manage_service("install", interval=5.0, unit_path=unit_managed), 0)
                self.assertEqual(
                    systemd.install_service(interval=5.0, unit_path=unit_custom, pull_interval=90.0),
                    0,
                )
            self.assertIn("--pull-self --pull-interval 60.0", unit_default.read_text(encoding="utf-8"))
            self.assertIn("--pull-self --pull-interval 60.0", unit_managed.read_text(encoding="utf-8"))
            self.assertIn("--pull-self --pull-interval 90.0", unit_custom.read_text(encoding="utf-8"))

    def test_sync_parser_registers_watch_pull_flags(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")
        cli_parsers_core.register_core_parsers(sub)
        parsed = parser.parse_args(["sync", "--watch", "--pull-self", "--pull-interval", "45.0"])
        self.assertTrue(parsed.watch)
        self.assertTrue(parsed.pull_self)
        self.assertEqual(parsed.pull_interval, 45.0)
        self.assertFalse(parsed.no_pull)

    def test_cli_sync_watch_enables_cross_device_pull_and_supports_opt_out(self) -> None:
        recorded: List[Dict[str, Any]] = []

        def fake_watch(**kwargs: Any) -> Dict[str, Any]:
            recorded.append(kwargs)
            return {"iterations": 1, "total_sessions_pushed": 0, "total_sessions_pulled": 0}

        with patch("harness.telemetry.sync.watch_and_sync", side_effect=fake_watch):
            buf_default = io.StringIO()
            with contextlib.redirect_stdout(buf_default):
                rc = cli_main(["sync", "--watch", "--interval", "5.0"])
            self.assertEqual(rc, 0)
            self.assertIn("cross-device pull=every 60.0s", buf_default.getvalue())
            self.assertTrue(recorded[-1]["pull_in_watch"])
            self.assertTrue(recorded[-1]["include_self"])
            self.assertEqual(recorded[-1]["pull_interval_sec"], 60.0)

            # Direct cmd_sync with bare Namespace (omitting optional pull_interval/no_pull attrs)
            buf_bare = io.StringIO()
            with contextlib.redirect_stdout(buf_bare):
                rc = sync_cmd.cmd_sync(argparse.Namespace(watch=True, interval=5.0))
            self.assertEqual(rc, 0)
            self.assertIn("cross-device pull=every 60.0s", buf_bare.getvalue())
            self.assertTrue(recorded[-1]["pull_in_watch"])
            self.assertEqual(recorded[-1]["pull_interval_sec"], 60.0)

            with contextlib.redirect_stdout(io.StringIO()):
                rc = cli_main(["sync", "--watch", "--pull-self", "--pull-interval", "30.0"])
            self.assertEqual(rc, 0)
            self.assertTrue(recorded[-1]["pull_in_watch"])
            self.assertTrue(recorded[-1]["include_self"])
            self.assertEqual(recorded[-1]["pull_interval_sec"], 30.0)

            with contextlib.redirect_stdout(io.StringIO()):
                rc = cli_main(["sync", "--watch", "--pull-self", "--developer", "alice"])
            self.assertEqual(rc, 0)
            self.assertTrue(recorded[-1]["include_self"])
            self.assertEqual(recorded[-1]["developer"], "alice")

            with contextlib.redirect_stdout(io.StringIO()):
                rc = cli_main(["sync", "--watch", "--pull", "--developer", "alice"])
            self.assertEqual(rc, 0)
            self.assertTrue(recorded[-1]["pull_in_watch"])
            self.assertNotIn("include_self", recorded[-1])
            self.assertEqual(recorded[-1]["developer"], "alice")

            buf_nopull = io.StringIO()
            with contextlib.redirect_stdout(buf_nopull):
                rc = cli_main(["sync", "--watch", "--no-pull"])
            self.assertEqual(rc, 0)
            self.assertIn("cross-device pull=disabled", buf_nopull.getvalue())
            self.assertNotIn("pull_in_watch", recorded[-1])
            self.assertNotIn("include_self", recorded[-1])

    def test_cli_sync_systemd_and_service_forward_pull_flags(self) -> None:
        buf_bare = io.StringIO()
        with contextlib.redirect_stdout(buf_bare):
            rc = sync_cmd.cmd_sync(argparse.Namespace(systemd=True, interval=5.0))
        self.assertEqual(rc, 0)
        self.assertIn("--pull-self --pull-interval 60.0", buf_bare.getvalue())

        buf_unit = io.StringIO()
        with contextlib.redirect_stdout(buf_unit):
            rc = cli_main(["sync", "--systemd", "--pull-interval", "90.0"])
        self.assertEqual(rc, 0)
        self.assertIn("--pull-self --pull-interval 90.0", buf_unit.getvalue())

        buf_nopull = io.StringIO()
        with contextlib.redirect_stdout(buf_nopull):
            rc = cli_main(["sync", "--systemd", "--no-pull"])
        self.assertEqual(rc, 0)
        self.assertIn("--no-pull", buf_nopull.getvalue())
        self.assertNotIn("--pull-self", buf_nopull.getvalue())

        recorded: List[Dict[str, Any]] = []
        with patch("harness.telemetry.sync.systemd.manage_service", side_effect=lambda **kw: recorded.append(kw) or 0):
            rc_default = sync_cmd.cmd_sync(
                argparse.Namespace(service="install", interval=5.0, json=False, pull_interval=60.0, no_pull=False)
            )
            rc_custom = cli_main(["sync", "--service", "install", "--no-pull", "--pull-interval", "120.0"])
        self.assertEqual(rc_default, 0)
        self.assertNotIn("pull_interval", recorded[0])
        self.assertNotIn("pull_self", recorded[0])
        self.assertEqual(rc_custom, 0)
        self.assertEqual(recorded[1]["action"], "install")
        self.assertIs(recorded[1]["pull_self"], False)
        self.assertEqual(recorded[1]["pull_interval"], 120.0)


class TestAuditToolkitSkillCanonicalDbPath(unittest.TestCase):
    """Verifies agyis-audit-toolkit SKILL.md uses canonical XDG telemetry.db path within 130-line budget."""

    def test_skill_has_no_legacy_data_telemetry_db_and_respects_line_budget(self) -> None:
        skill_path = Path(__file__).resolve().parents[2] / "harness" / "skills" / "agyis-audit-toolkit" / "SKILL.md"
        content = skill_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        self.assertLessEqual(len(lines), 130, f"SKILL.md exceeded 130-line budget: {len(lines)} lines")
        self.assertNotIn("data/telemetry.db", content)
        self.assertIn("~/.local/share/agyis/telemetry.db", content)
        self.assertIn("os.path.expanduser('~/.local/share/agyis/telemetry.db')", content)


if __name__ == "__main__":
    unittest.main()
