# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for background telemetry sync systemd user service management (Issue #57 / R4).
Ensures hermetic execution, mocked subprocesses, and <1.0s benchmark (ADR-015).
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch

import pytest

from harness.cli import main
from harness.telemetry.sync import systemd
from harness.utils.systemd import format_systemd_env, quote_systemd_token
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestSyncServiceGenerator(unittest.TestCase):
    """Verifies unit definition generator and dynamic executable resolution."""

    @staticmethod
    def _clean_telemetry_env(**overrides: str) -> dict[str, str]:
        env = dict(os.environ)
        for key in ("AGYIS_TELEMETRY_DB", "AGYIS_DATA_DIR", "AGYIS_HARNESS_STATE_DIR"):
            env.pop(key, None)
        env.update(overrides)
        if "HOME" in overrides and "USERPROFILE" not in overrides:
            env["USERPROFILE"] = overrides["HOME"]
        return env

    def test_generate_systemd_service_default(self):
        with patch("shutil.which", return_value=None):
            unit = systemd.generate_systemd_service(interval_sec=10.0)
            self.assertIn("[Unit]", unit)
            self.assertIn("[Service]", unit)
            self.assertIn("[Install]", unit)
            self.assertIn("Description=Agyis Telemetry Background Sync Service", unit)
            self.assertIn("Restart=on-failure", unit)
            self.assertIn("RestartSec=10s", unit)
            self.assertIn("Environment=PYTHONUNBUFFERED=1", unit)
            self.assertIn("WantedBy=default.target", unit)
            self.assertIn(f"{quote_systemd_token(sys.executable)} -m harness.cli sync --watch --interval 10.0", unit)

    def test_generate_systemd_service_with_agyis_binary(self):
        with patch("shutil.which", return_value="/home/dev/.local/bin/agyis"):
            unit = systemd.generate_systemd_service(interval_sec=5.0)
            self.assertIn("ExecStart=/home/dev/.local/bin/agyis sync --watch --interval 5.0", unit)

    def test_generate_systemd_service_python_bin_override(self):
        unit = systemd.generate_systemd_service(
            python_bin="/usr/custom/python3",
            interval_sec=15.0,
            working_dir="/opt/custom",
        )
        self.assertIn("ExecStart=/usr/custom/python3 -m harness.cli sync --watch --interval 15.0", unit)
        self.assertIn(f"WorkingDirectory={quote_systemd_token(str(Path('/opt/custom').resolve()))}", unit)

    def test_is_transient_dir_excludes_plugins_and_deleted_cwd(self):
        """Issue #121: Plugin installation dirs are transient and deleted CWD falls back safely."""
        self.assertTrue(systemd._is_transient_dir(Path("/home/user/.gemini/config/plugins/agyis-harness")))
        self.assertTrue(systemd._is_transient_dir(Path("/opt/agyis/plugins/agyis-harness")))
        self.assertFalse(systemd._is_transient_dir(Path("/home/user/Dev/agyis-harness")))

        plugin_cand = Path(tempfile.gettempdir()) / "fake_home" / ".gemini" / "config" / "plugins" / "agyis-harness" / "harness" / "telemetry" / "sync" / "systemd.py"
        with patch.object(systemd, "__file__", str(plugin_cand)), \
             patch("pathlib.Path.cwd", side_effect=FileNotFoundError(2, "deleted cwd")), \
             patch("shutil.which", return_value=None):
            unit = systemd.generate_systemd_service(interval_sec=5.0)
        self.assertIn(f"WorkingDirectory={quote_systemd_token(str(Path.home()))}", unit)
        self.assertNotIn("/plugins/", unit)

    def test_generate_systemd_service_agyis_bin_pins_home_working_dir(self):
        """Global agyis launcher must use HOME WorkingDirectory to avoid CWD repo DB diversion."""
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "checkout"
            fake_systemd = repo_dir / "harness" / "telemetry" / "sync" / "systemd.py"
            fake_systemd.parent.mkdir(parents=True, exist_ok=True)
            fake_systemd.touch()
            (repo_dir / "data").mkdir(parents=True, exist_ok=True)
            (repo_dir / "data" / "telemetry.db").touch()

            expected_db = (Path.home() / ".local" / "share" / "agyis" / "telemetry.db").resolve()
            with patch.object(systemd, "__file__", str(fake_systemd)), \
                 patch.object(systemd, "_is_transient_dir", return_value=False), \
                 patch("pathlib.Path.cwd", return_value=repo_dir), \
                 patch("shutil.which", return_value="/opt/test/bin/agyis"), \
                 patch.dict(os.environ, self._clean_telemetry_env(), clear=True):
                unit_discovered = systemd.generate_systemd_service(interval_sec=5.0)
                unit_explicit = systemd.generate_systemd_service(
                    interval_sec=5.0,
                    agyis_bin="/opt/bin/agyis",
                )

            self.assertIn(f"WorkingDirectory={quote_systemd_token(str(Path.home()))}", unit_discovered)
            self.assertIn(format_systemd_env("AGYIS_TELEMETRY_DB", str(expected_db)), unit_discovered)
            self.assertNotIn(str(repo_dir), unit_discovered)
            self.assertIn(f"WorkingDirectory={quote_systemd_token(str(Path.home()))}", unit_explicit)
            self.assertIn(format_systemd_env("AGYIS_TELEMETRY_DB", str(expected_db)), unit_explicit)
            self.assertNotIn(str(repo_dir), unit_explicit)

    def test_generate_systemd_service_venv_and_dev_symlink_pin_home_and_db(self):
        """Both .venv launchers and dev symlinks pin HOME WorkingDirectory and XDG DB."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = (tmp_path / "home").resolve()
            fake_home.mkdir(parents=True, exist_ok=True)
            venv_bin = tmp_path / "checkout" / ".venv" / "bin" / "agyis"
            venv_bin.parent.mkdir(parents=True, exist_ok=True)
            venv_bin.touch()
            dev_symlink = tmp_path / "bin" / "agyis"
            dev_symlink.parent.mkdir(parents=True, exist_ok=True)
            symlink_or_skip(self, dev_symlink, venv_bin)
            expected_db = (fake_home / ".local" / "share" / "agyis" / "telemetry.db").resolve()

            with patch.dict(os.environ, self._clean_telemetry_env(HOME=str(fake_home)), clear=True):
                unit_venv = systemd.generate_systemd_service(interval_sec=5.0, agyis_bin=str(venv_bin))
                unit_symlink = systemd.generate_systemd_service(interval_sec=5.0, agyis_bin=str(dev_symlink))

            for unit in (unit_venv, unit_symlink):
                self.assertIn(f"WorkingDirectory={quote_systemd_token(str(fake_home))}", unit)
                self.assertIn(format_systemd_env("AGYIS_TELEMETRY_DB", str(expected_db)), unit)

    def test_generate_systemd_service_python_fallback_pins_xdg_db_env(self):
        """Python fallback from a repo checkout with data/telemetry.db pins AGYIS_TELEMETRY_DB to XDG."""
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "checkout"
            fake_systemd = repo_dir / "harness" / "telemetry" / "sync" / "systemd.py"
            fake_systemd.parent.mkdir(parents=True, exist_ok=True)
            fake_systemd.touch()
            (repo_dir / "data").mkdir(parents=True, exist_ok=True)
            (repo_dir / "data" / "telemetry.db").touch()
            xdg_data = (Path(tmp) / "xdg_data").resolve()

            with patch.object(systemd, "__file__", str(fake_systemd)), \
                 patch.object(systemd, "_is_transient_dir", return_value=False), \
                 patch("pathlib.Path.cwd", return_value=repo_dir), \
                 patch("shutil.which", return_value=None), \
                 patch.dict(os.environ, self._clean_telemetry_env(AGYIS_DATA_DIR=str(xdg_data)), clear=True):
                unit = systemd.generate_systemd_service(interval_sec=5.0)

            self.assertIn(f"WorkingDirectory={quote_systemd_token(str(repo_dir.resolve()))}", unit)
            self.assertIn(format_systemd_env("AGYIS_TELEMETRY_DB", str(xdg_data / "telemetry.db")), unit)

    def test_generate_systemd_service_quotes_and_escapes_env_assignment(self):
        """Spaces and % specifiers in AGYIS_DATA_DIR produce valid systemd.exec(5) Environment= lines."""
        with tempfile.TemporaryDirectory() as tmp:
            spaced_data = (Path(tmp) / "agyis data" / "100%dir").resolve()
            spaced_data.mkdir(parents=True, exist_ok=True)
            expected_db = f"{spaced_data / 'telemetry.db'}".replace("%", "%%")
            unspaced_db = (Path(tmp) / "50%cache" / "telemetry.db").resolve()
            expected_unspaced = str(unspaced_db).replace("%", "%%")

            with patch.dict(os.environ, self._clean_telemetry_env(AGYIS_DATA_DIR=str(spaced_data)), clear=True):
                unit_spaced = systemd.generate_systemd_service(interval_sec=5.0, agyis_bin="/opt/test/bin/agyis")

            with patch.dict(os.environ, self._clean_telemetry_env(AGYIS_TELEMETRY_DB=str(unspaced_db)), clear=True):
                unit_unspaced = systemd.generate_systemd_service(interval_sec=5.0, agyis_bin="/opt/test/bin/agyis")

            if os.name != "nt":
                self.assertIn(f'Environment="AGYIS_TELEMETRY_DB={expected_db}"', unit_spaced)
                self.assertNotIn('Environment=AGYIS_TELEMETRY_DB="', unit_spaced)
                self.assertIn(f"Environment=AGYIS_TELEMETRY_DB={expected_unspaced}", unit_unspaced)
            else:
                win_spaced = expected_db.replace("\\", "\\\\")
                win_unspaced = expected_unspaced.replace("\\", "\\\\")
                self.assertIn(f'Environment="AGYIS_TELEMETRY_DB={win_spaced}"', unit_spaced)
                self.assertNotIn('Environment=AGYIS_TELEMETRY_DB="', unit_spaced)
                self.assertIn(f'Environment="AGYIS_TELEMETRY_DB={win_unspaced}"', unit_unspaced)

    def test_generate_systemd_service_honors_explicit_db_and_ignores_state_dir(self):
        """Explicit AGYIS_TELEMETRY_DB wins while AGYIS_HARNESS_STATE_DIR never leaks into units."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = (tmp_path / "home").resolve()
            fake_home.mkdir(parents=True, exist_ok=True)
            transient_state = (tmp_path / "transient_hook_state").resolve()
            explicit_db = (tmp_path / "custom" / "prod.db").resolve()
            default_db = (fake_home / ".local" / "share" / "agyis" / "telemetry.db").resolve()

            with patch.dict(
                os.environ,
                self._clean_telemetry_env(HOME=str(fake_home), AGYIS_HARNESS_STATE_DIR=str(transient_state)),
                clear=True,
            ):
                unit_state_only = systemd.generate_systemd_service(interval_sec=5.0, agyis_bin="/opt/test/bin/agyis")

            with patch.dict(
                os.environ,
                self._clean_telemetry_env(
                    HOME=str(fake_home),
                    AGYIS_TELEMETRY_DB=str(explicit_db),
                    AGYIS_DATA_DIR=str(transient_state),
                    AGYIS_HARNESS_STATE_DIR=str(transient_state),
                ),
                clear=True,
            ):
                unit_explicit = systemd.generate_systemd_service(interval_sec=5.0, agyis_bin="/opt/test/bin/agyis")

            self.assertNotIn(str(transient_state), unit_state_only)
            self.assertIn(format_systemd_env("AGYIS_TELEMETRY_DB", str(default_db)), unit_state_only)
            self.assertIn(format_systemd_env("AGYIS_TELEMETRY_DB", str(explicit_db)), unit_explicit)
            self.assertNotIn(str(transient_state), unit_explicit)

    def test_generate_systemd_service_fresh_checkout_and_explicit_python_pin_db(self):
        """Fresh checkouts without data/telemetry.db and explicit python_bin without working_dir pin DB."""
        with tempfile.TemporaryDirectory() as tmp:
            fresh_repo = Path(tmp) / "fresh_checkout"
            fake_systemd = fresh_repo / "harness" / "telemetry" / "sync" / "systemd.py"
            fake_systemd.parent.mkdir(parents=True, exist_ok=True)
            fake_systemd.touch()
            (fresh_repo / ".git").mkdir()
            (fresh_repo / "pipeline").mkdir()
            xdg_data = (Path(tmp) / "xdg_data").resolve()
            expected_env = format_systemd_env("AGYIS_TELEMETRY_DB", str(xdg_data / "telemetry.db"))

            with patch.object(systemd, "__file__", str(fake_systemd)), \
                 patch.object(systemd, "_is_transient_dir", return_value=False), \
                 patch("shutil.which", return_value=None), \
                 patch.dict(os.environ, self._clean_telemetry_env(AGYIS_DATA_DIR=str(xdg_data)), clear=True):
                unit_fresh = systemd.generate_systemd_service(interval_sec=5.0)
                unit_python = systemd.generate_systemd_service(
                    python_bin="/opt/venv/bin/python3",
                    interval_sec=5.0,
                )

            self.assertIn(f"WorkingDirectory={quote_systemd_token(str(fresh_repo.resolve()))}", unit_fresh)
            self.assertIn(expected_env, unit_fresh)
            self.assertIn("ExecStart=/opt/venv/bin/python3 -m harness.cli sync --watch --interval 5.0", unit_python)
            self.assertIn(f"WorkingDirectory={quote_systemd_token(str(fresh_repo.resolve()))}", unit_python)
            self.assertIn(expected_env, unit_python)

    def test_generate_systemd_service_explicit_working_dir_omits_db_env(self):
        """Explicit working_dir preserves caller control and omits AGYIS_TELEMETRY_DB."""
        with patch.dict(os.environ, self._clean_telemetry_env(AGYIS_DATA_DIR="/opt/xdg_data"), clear=True):
            unit_py = systemd.generate_systemd_service(
                python_bin="/usr/custom/python3",
                interval_sec=15.0,
                working_dir="/opt/custom",
            )
            unit_bin = systemd.generate_systemd_service(
                agyis_bin="/opt/test/bin/agyis",
                interval_sec=15.0,
                working_dir="/opt/custom",
            )

        expected_custom_wd = f"WorkingDirectory={quote_systemd_token(str(Path('/opt/custom').resolve()))}"
        self.assertIn(expected_custom_wd, unit_py)
        self.assertNotIn("AGYIS_TELEMETRY_DB", unit_py)
        self.assertIn(expected_custom_wd, unit_bin)
        self.assertNotIn("AGYIS_TELEMETRY_DB", unit_bin)


class TestSyncServiceLifecycle(unittest.TestCase):
    """Verifies systemctl lifecycle management operations."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.fake_home = Path(self.temp_dir.name) / "home"
        self.fake_xdg = self.fake_home / ".config"
        self.unit_path = self.fake_xdg / "systemd" / "user" / "agyis-sync.service"
        self._env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.fake_home),
                "XDG_CONFIG_HOME": str(self.fake_xdg),
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self.temp_dir.cleanup()

    @patch("shutil.which")
    @patch("subprocess.run")
    def test_install_service_success(self, mock_run, mock_which):
        mock_which.side_effect = lambda cmd: "/usr/bin/" + cmd if cmd in ("systemctl", "agyis") else None
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        with patch("sys.stdout", new_callable=io.StringIO):
            rc = systemd.install_service(interval=10.0, unit_path=self.unit_path)
        self.assertEqual(rc, 0)
        self.assertTrue(self.unit_path.exists())
        content = self.unit_path.read_text(encoding="utf-8")
        self.assertIn("[Unit]", content)
        self.assertIn("[Service]", content)
        self.assertIn("--interval 10.0", content)

        # Verify systemctl calls
        mock_run.assert_any_call(
            ["systemctl", "--user", "daemon-reload"],
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        mock_run.assert_any_call(
            ["systemctl", "--user", "enable", "--now", "agyis-sync.service"],
            capture_output=True,
            text=True,
            timeout=15.0,
        )

    @patch("shutil.which", return_value=None)
    def test_install_service_missing_systemctl(self, mock_which):
        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            rc = systemd.install_service(unit_path=self.unit_path)
            self.assertEqual(rc, 1)
            self.assertIn("systemctl command not found", mock_err.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    def test_status_service_not_installed(self, mock_which):
        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            rc = systemd.service_status(unit_path=self.unit_path)
            self.assertEqual(rc, 1)
            self.assertIn("is not installed", mock_err.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_status_service_active(self, mock_run, mock_which):
        # Create dummy unit
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="● agyis-sync.service - Agyis Telemetry Background Sync Service\n   Active: active (running)",
            stderr="",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.service_status(unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertIn("Active: active (running)", mock_out.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_status_service_inactive_returns_zero(self, mock_run, mock_which):
        # In systemd, code 3 means loaded but inactive/stopped
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=[],
            returncode=3,
            stdout="● agyis-sync.service - Agyis Telemetry Background Sync Service\n   Active: inactive (dead)",
            stderr="",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.service_status(unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertIn("Active: inactive (dead)", mock_out.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_status_service_json(self, mock_run, mock_which):
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="Active: active (running)",
            stderr="",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.service_status(unit_path=self.unit_path, json_output=True)
            self.assertEqual(rc, 0)
            data = json.loads(mock_out.getvalue())
            self.assertEqual(data["service"], "agyis-sync.service")
            self.assertTrue(data["installed"])
            self.assertTrue(data["active"])

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_start_service_success(self, mock_run, mock_which):
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.start_service(unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertIn("Started agyis-sync.service", mock_out.getvalue())
            mock_run.assert_called_with(
                ["systemctl", "--user", "start", "agyis-sync.service"],
                capture_output=True,
                text=True,
                timeout=15.0,
            )

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    def test_start_service_not_installed(self, mock_which):
        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            rc = systemd.start_service(unit_path=self.unit_path)
            self.assertEqual(rc, 1)
            self.assertIn("is not installed", mock_err.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_stop_service_success(self, mock_run, mock_which):
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.stop_service(unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertIn("Stopped agyis-sync.service", mock_out.getvalue())
            mock_run.assert_called_with(
                ["systemctl", "--user", "stop", "agyis-sync.service"],
                capture_output=True,
                text=True,
                timeout=15.0,
            )

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_uninstall_service_success(self, mock_run, mock_which):
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.uninstall_service(unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertFalse(self.unit_path.exists())
            self.assertIn("Successfully uninstalled agyis-sync.service", mock_out.getvalue())

            mock_run.assert_any_call(
                ["systemctl", "--user", "stop", "agyis-sync.service"],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            mock_run.assert_any_call(
                ["systemctl", "--user", "disable", "agyis-sync.service"],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            mock_run.assert_any_call(
                ["systemctl", "--user", "daemon-reload"],
                capture_output=True,
                text=True,
                timeout=15.0,
            )

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_uninstall_service_idempotent_when_already_missing(self, mock_run, mock_which):
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with patch("sys.stdout", new_callable=io.StringIO):
            rc = systemd.uninstall_service(unit_path=self.unit_path)
        self.assertEqual(rc, 0)

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_dbus_not_connected_error(self, mock_run, mock_which):
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout="",
            stderr="Failed to connect to bus: No such file or directory",
        )

        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            rc = systemd.start_service(unit_path=self.unit_path)
            self.assertEqual(rc, 1)
            self.assertIn("Unable to communicate with systemd user session bus", mock_err.getvalue())
            self.assertIn("XDG_RUNTIME_DIR", mock_err.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["systemctl"], timeout=15.0))
    def test_subprocess_timeout(self, mock_run, mock_which):
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")

        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            rc = systemd.start_service(unit_path=self.unit_path)
            self.assertEqual(rc, 1)
            self.assertIn("timed out", mock_err.getvalue())

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_restart_service_and_try_restart_service(self, mock_run, mock_which):
        """Issue #121: restart_service and try_restart_service handle success and bus/missing errors safely."""
        with patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(systemd.restart_service(unit_path=self.unit_path), 1)

        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text("[Unit]\n", encoding="utf-8")
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            rc = systemd.manage_service("restart", unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertIn("Restarted agyis-sync.service", mock_out.getvalue())
            mock_run.assert_any_call(
                ["systemctl", "--user", "restart", "agyis-sync.service"],
                capture_output=True, text=True, timeout=15.0,
            )

        res_ok = systemd.try_restart_service()
        self.assertTrue(res_ok["attempted"])
        self.assertTrue(res_ok["restarted"])

        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Failed to connect to bus"
        )
        res_nobus = systemd.try_restart_service()
        self.assertTrue(res_nobus["attempted"])
        self.assertFalse(res_nobus["restarted"])
        self.assertIn("Failed to connect to bus", res_nobus["reason"])

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["systemctl"], timeout=5.0)):
            res_to = systemd.try_restart_service()
            self.assertFalse(res_to["restarted"])

        with patch("shutil.which", return_value=None):
            res_missing = systemd.try_restart_service()
            self.assertFalse(res_missing["attempted"])
            self.assertFalse(res_missing["restarted"])

    def test_legacy_unit_detection_and_rewrite_pins_telemetry_db(self):
        """TEL-3: Detects legacy unit missing AGYIS_TELEMETRY_DB= and rewrites + daemon-reloads."""
        legacy_unit = (
            "[Unit]\nDescription=Legacy\n\n"
            "[Service]\nExecStart=/usr/bin/agyis sync --watch --interval 12.0\n"
            "Environment=PYTHONUNBUFFERED=1\n"
            "# Environment=AGYIS_TELEMETRY_DB=/commented/out.db\n"
        )
        self.assertTrue(systemd.is_legacy_unit_missing_db_env(legacy_unit))
        self.assertFalse(systemd.is_legacy_unit_missing_db_env("Environment=AGYIS_TELEMETRY_DB=/data/telemetry.db\n"))
        self.assertFalse(systemd.is_legacy_unit_missing_db_env('Environment="AGYIS_TELEMETRY_DB=/my dir/telemetry.db"\n'))

        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text(legacy_unit, encoding="utf-8")
        with patch.dict(os.environ, {"AGYIS_TELEMETRY_DB": str(Path(self.temp_dir.name) / "pinned.db")}):
            self.assertTrue(systemd.ensure_unit_pins_telemetry_db(unit_path=self.unit_path))
            rewritten = self.unit_path.read_text(encoding="utf-8")
            self.assertRegex(rewritten, r'(?m)^Environment="?AGYIS_TELEMETRY_DB=')
            self.assertIn("--interval 12.0", rewritten)
            self.assertFalse(systemd.ensure_unit_pins_telemetry_db(unit_path=self.unit_path))

        # restart_service and try_restart_service auto-rewrite legacy units and run daemon-reload
        self.unit_path.write_text(legacy_unit, encoding="utf-8")
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")) as mock_run, \
             patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.fake_xdg), "AGYIS_TELEMETRY_DB": str(Path(self.temp_dir.name) / "pinned.db")}), \
             patch("sys.stdout", new_callable=io.StringIO):
            rc = systemd.restart_service(unit_path=self.unit_path)
            self.assertEqual(rc, 0)
            self.assertRegex(self.unit_path.read_text(encoding="utf-8"), r'(?m)^Environment="?AGYIS_TELEMETRY_DB=')
            self.assertEqual(
                [c.args[0] for c in mock_run.call_args_list],
                [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "restart", "agyis-sync.service"]],
            )

            self.unit_path.write_text(legacy_unit, encoding="utf-8")
            mock_run.reset_mock()
            res = systemd.try_restart_service()
            self.assertTrue(res["restarted"])
            self.assertRegex(self.unit_path.read_text(encoding="utf-8"), r'(?m)^Environment="?AGYIS_TELEMETRY_DB=')
            self.assertEqual(
                [c.args[0] for c in mock_run.call_args_list],
                [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "try-restart", "agyis-sync.service"]],
            )

            # OSError during rewrite logs warning and returns False without crashing
            self.unit_path.write_text(legacy_unit, encoding="utf-8")
            with patch("pathlib.Path.write_text", side_effect=OSError("read-only fs")), \
                 patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                self.assertFalse(systemd.ensure_unit_pins_telemetry_db(unit_path=self.unit_path))
                self.assertIn("read-only fs", mock_err.getvalue())

    def test_hermetic_regression_never_touches_sentinel_host_systemd_user(self):
        """A2 regression: isolated HOME/XDG prevents sync & upgrade systemd paths from touching a sentinel host dir."""
        from harness.delivery import upgrade_systemd

        sentinel_home = Path(self.temp_dir.name) / "sentinel_host"
        sentinel_unit_dir = sentinel_home / ".config" / "systemd" / "user"
        sentinel_unit_dir.mkdir(parents=True, exist_ok=True)
        sentinel_unit = sentinel_unit_dir / "agyis-sync.service"
        legacy_content = "[Unit]\nDescription=Sentinel Legacy\n[Service]\nExecStart=/usr/bin/agyis sync --watch --interval 9.0\n"
        sentinel_unit.write_text(legacy_content, encoding="utf-8")

        iso_home = Path(self.temp_dir.name) / "iso_home"
        iso_env = dict(os.environ)
        iso_env["HOME"] = str(iso_home)
        iso_env["USERPROFILE"] = str(iso_home)
        iso_env.pop("XDG_CONFIG_HOME", None)

        with patch.dict(os.environ, iso_env, clear=True), \
             patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="active\n", stderr="")):
            res = systemd.try_restart_service()
            self.assertTrue(res["restarted"])
            self.assertFalse(systemd.ensure_unit_pins_telemetry_db())
            with patch("sys.stdout", new_callable=io.StringIO):
                rc_up = upgrade_systemd.manage_upgrade_service("install", json_output=True)
            self.assertEqual(rc_up, 0)

        self.assertEqual(sentinel_unit.read_text(encoding="utf-8"), legacy_content)
        self.assertFalse((sentinel_unit_dir / "agyis-upgrade.service").exists())
        self.assertFalse((sentinel_unit_dir / "agyis-upgrade.timer").exists())
        self.assertTrue((iso_home / ".config" / "systemd" / "user" / "agyis-upgrade.service").is_file())


class TestSyncServiceCliIntegration(unittest.TestCase):
    """Verifies CLI flag parsing and dispatch through agyis sync --service."""

    @patch("harness.telemetry.sync.systemd.manage_service")
    def test_cli_sync_service_dispatch(self, mock_manage):
        recorded = []
        mock_manage.side_effect = lambda **kw: recorded.append(kw) or 0
        code = main(["sync", "--service", "status"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["action"], "status")
        self.assertEqual(recorded[0]["interval"], 5.0)
        self.assertIs(recorded[0]["json_output"], False)

    @patch("harness.telemetry.sync.systemd.manage_service")
    def test_cli_sync_service_install_with_interval(self, mock_manage):
        recorded = []
        mock_manage.side_effect = lambda **kw: recorded.append(kw) or 0
        code = main(["sync", "--service", "install", "--interval", "15.0", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["action"], "install")
        self.assertEqual(recorded[0]["interval"], 15.0)
        self.assertIs(recorded[0]["json_output"], True)

    def test_cli_sync_service_invalid_choice(self):
        with patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as cm:
                main(["sync", "--service", "invalid-action"])
            self.assertEqual(cm.exception.code, 2)

    @patch("shutil.which", return_value="/usr/bin/systemctl")
    @patch("subprocess.run")
    def test_cli_sync_service_restart_dispatch(self, mock_run, mock_which):
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as tmp_xdg:
            unit = Path(tmp_xdg) / "systemd" / "user" / "agyis-sync.service"
            unit.parent.mkdir(parents=True, exist_ok=True)
            unit.write_text("[Unit]\n", encoding="utf-8")
            with patch.dict(os.environ, {"HOME": tmp_xdg, "XDG_CONFIG_HOME": tmp_xdg}, clear=False), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = main(["sync", "--service", "restart", "--json"])
                self.assertEqual(code, 0)
                data = json.loads(mock_out.getvalue())
                self.assertEqual(data["action"], "restart")
                self.assertTrue(data["success"])
            mock_run.assert_called_with(
                ["systemctl", "--user", "restart", "agyis-sync.service"],
                capture_output=True, text=True, timeout=15.0,
            )


if __name__ == "__main__":
    unittest.main()
