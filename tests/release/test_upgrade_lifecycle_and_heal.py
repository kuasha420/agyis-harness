# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for upgrade lifecycle, auto-upgrade automation,
`install --symlink` UX polish, and `agyis doctor --heal`.

Consolidates `test_upgrade_and_doctor_heal.py` and
`test_upgrade_automation_and_install_ux.py`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

import pytest

from harness import __version__
from harness.cli import build_parser, main
from harness.cli_parsers_core_ext import register_upgrade_parser
from harness.commands.install import cmd_install
from harness.commands.status import _print_telemetry_summary, cmd_status
from harness.commands.test import _delegate_to_cwd_checkout, cmd_test
from harness.commands.upgrade import _print_upgrade_report, cmd_upgrade
from harness.delivery import constants as delivery_constants
from harness.delivery import upgrade as upgrade_mod
from harness.delivery import upgrade_history, upgrade_notifier, upgrade_systemd
from harness.delivery.installer import DeliveryMode, PluginInstaller
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.session_start_hook import _build_update_notice_step, evaluate_session_start
from harness.runtime.doctor import DEFAULT_MATRIX, run_doctor
from harness.runtime.doctor_report import _render_services_and_toolchains, print_cli_report
from harness.runtime.healing import heal_environment
from harness.runtime.hygiene_checks import check_cloned_plugins
from harness.runtime.tool_checks import check_stale_psl_shims
from harness.telemetry import config as telemetry_config
from harness.telemetry.db import compute_telemetry_lag
from harness.telemetry.schema import SCHEMA_SQL
from harness.telemetry.sync import daemon as sync_daemon

from tests.helpers.fixtures import symlink_or_skip
from tests.helpers.http import FakeHttpResponse as _FakeHttpResponse

pytestmark = pytest.mark.integration


def _run_git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


class TestReleaseWorkflowChecksums(unittest.TestCase):
    """Verify release workflow builds, checks, and publishes dist/SHA256SUMS.txt."""

    def test_release_yml_generates_verifies_and_publishes_sha256sums(self) -> None:
        wf_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
        content = wf_path.read_text(encoding="utf-8")
        self.assertIn("SHA256SUMS.txt", content)
        self.assertIn("sha256sum -c SHA256SUMS.txt", content)
        self.assertIn('ASSETS=("${WHL_FILES[0]}" "${SDIST_FILES[0]}" "dist/SHA256SUMS.txt")', content)


class TestUpgradeChannelsAndVerification(unittest.TestCase):
    """Verify SemVer channel resolution, fail-closed SHA256 verification, and CLI flags."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.root / "home"),
                "USERPROFILE": str(self.root / "home"),
                "AGYIS_CONFIG_DIR": str(self.root / "agyis_cfg"),
                "AGYIS_PLUGINS_DIR": str(self.root / "plugins" / "agyis-harness"),
                "AGYIS_HARNESS_STATE_DIR": str(self.root / "state"),
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_auto_channel_tracks_ga_vs_prerelease_and_dev(self) -> None:
        releases = [
            {"tag_name": "v2.0.0", "prerelease": False, "draft": False},
            {"tag_name": "v2.1.0-rc1", "prerelease": True, "draft": False},
            {"tag_name": "v2.2.0-dev0", "prerelease": True, "draft": False},
            {"tag_name": "v2.0.1", "prerelease": False, "draft": False},
            {"tag_name": "v3.0.0", "prerelease": False, "draft": True},
        ]
        sel_ga, ch_ga = upgrade_mod.select_target_release(releases, "2.0.0", channel="auto")
        self.assertEqual(ch_ga, "stable")
        self.assertEqual(sel_ga["tag_name"], "v2.0.1")

        sel_rc, ch_rc = upgrade_mod.select_target_release(releases, "2.1.0-rc0", channel="auto")
        self.assertEqual(ch_rc, "rc")
        self.assertEqual(sel_rc["tag_name"], "v2.1.0-rc1")

        sel_dev, ch_dev = upgrade_mod.select_target_release(releases, "2.0.0-dev0", channel="auto")
        self.assertEqual(ch_dev, "dev")
        self.assertEqual(sel_dev["tag_name"], "v2.2.0-dev0")

        # RC channel also accepts newer stable over older rc
        rel_with_newer_ga = releases + [{"tag_name": "v2.1.0", "prerelease": False, "draft": False}]
        sel_rc_to_ga, _ = upgrade_mod.select_target_release(rel_with_newer_ga, "2.1.0-rc1", channel="auto")
        self.assertEqual(sel_rc_to_ga["tag_name"], "v2.1.0")

    def test_fail_closed_sha256_verification_rejects_missing_or_mismatched(self) -> None:
        whl_bytes = b"PK\x03\x04fake-wheel-payload"
        good_digest = hashlib.sha256(whl_bytes).hexdigest()
        bad_digest = "0" * 64
        wheel_name = "agyis_harness-9.9.9-py3-none-any.whl"
        release = {
            "tag_name": "v9.9.9",
            "prerelease": False,
            "draft": False,
            "assets": [
                {"name": wheel_name, "browser_download_url": f"https://example.test/{wheel_name}"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.test/SHA256SUMS.txt"},
            ],
        }
        releases_bytes = json.dumps([release]).encode("utf-8")

        # 1. Missing SHA256SUMS.txt asset fails closed before uv tool install
        rel_no_sums = {
            "tag_name": "v9.9.9",
            "prerelease": False,
            "draft": False,
            "assets": [release["assets"][0]],
        }
        with patch("urllib.request.urlopen", return_value=_FakeHttpResponse(json.dumps([rel_no_sums]).encode("utf-8"))), \
             patch("subprocess.run") as mock_sub:
            with self.assertRaises(RuntimeError) as ctx1:
                upgrade_mod.run_upgrade(channel="stable")
            self.assertIn("SHA256SUMS.txt", str(ctx1.exception))
            mock_sub.assert_not_called()

        # 2. Mismatched SHA256 digest fails closed before uv tool install
        def urlopen_bad_sum(req, timeout=15.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "releases" in url:
                return _FakeHttpResponse(releases_bytes)
            if url.endswith("SHA256SUMS.txt"):
                return _FakeHttpResponse(f"{bad_digest}  {wheel_name}\n".encode("utf-8"))
            return _FakeHttpResponse(whl_bytes)

        with patch("urllib.request.urlopen", side_effect=urlopen_bad_sum), \
             patch("subprocess.run") as mock_sub:
            with self.assertRaises(RuntimeError) as ctx2:
                upgrade_mod.run_upgrade(channel="stable")
            self.assertIn("SHA256 mismatch", str(ctx2.exception))
            mock_sub.assert_not_called()

        # 3. Valid SHA256 executes uv tool install --force, agyis install --copy --all-surfaces --no-restart, and doctor
        def urlopen_good(req, timeout=15.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "releases" in url:
                return _FakeHttpResponse(releases_bytes)
            if url.endswith("SHA256SUMS.txt"):
                return _FakeHttpResponse(f"{good_digest}  {wheel_name}\n".encode("utf-8"))
            return _FakeHttpResponse(whl_bytes)

        sub_calls = []

        def fake_sub(cmd, *args, **kwargs):
            sub_calls.append(cmd)
            if len(cmd) >= 3 and cmd[1] == "doctor" and cmd[2] == "--json":
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps({"summary": {"ok": 5, "warning": 0, "outdated": 0, "missing": 0}}), stderr=""
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        (fake_bin / "uv").write_text("#!/bin/sh\n", encoding="utf-8")
        (fake_bin / "uv").chmod(0o755)
        (fake_bin / "agyis").write_text("#!/bin/sh\n", encoding="utf-8")
        (fake_bin / "agyis").chmod(0o755)

        with patch("urllib.request.urlopen", side_effect=urlopen_good), \
             patch("shutil.which", side_effect=lambda name: str(fake_bin / name) if name in ("uv", "agyis") else None), \
             patch("subprocess.run", side_effect=fake_sub), \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            rc = main(["upgrade", "--channel", "stable", "--no-restart", "--json"])

        self.assertEqual(rc, 0)
        payload = json.loads(out_buf.getvalue())
        self.assertEqual(payload["status"], "upgraded")
        self.assertEqual(payload["sha256"], good_digest)
        self.assertEqual(sub_calls[0][:3], [str(fake_bin / "uv"), "tool", "install"])
        self.assertEqual(sub_calls[0][3], "--force")
        self.assertTrue(sub_calls[0][4].endswith(wheel_name))
        self.assertEqual(sub_calls[1], [str(fake_bin / "agyis"), "install", "--copy", "--all-surfaces", "--no-restart"])
        self.assertEqual(sub_calls[2], [str(fake_bin / "agyis"), "doctor", "--json"])

    def test_cli_upgrade_help(self) -> None:
        with patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            with self.assertRaises(SystemExit) as cm:
                main(["upgrade", "--help"], prog="agyis")
            self.assertEqual(cm.exception.code, 0)
        out = out_buf.getvalue()
        for flag in ("--check", "--channel", "--version", "--plugins", "--dry-run", "--no-restart", "--json"):
            self.assertIn(flag, out)

    def test_register_upgrade_parser_and_cmd_upgrade_direct(self) -> None:
        parser = argparse.ArgumentParser(prog="agyis")
        subparsers = parser.add_subparsers(dest="subcommand")
        register_upgrade_parser(subparsers)
        parsed = parser.parse_args(
            ["upgrade", "--check", "--channel", "rc", "--plugins", "--dry-run", "--no-restart", "--json"]
        )
        self.assertEqual(parsed.subcommand, "upgrade")
        self.assertTrue(parsed.check)
        self.assertEqual(parsed.channel, "rc")
        self.assertTrue(parsed.plugins)
        self.assertTrue(parsed.dry_run)
        self.assertTrue(parsed.no_restart)
        self.assertTrue(parsed.json)

        parsed_p4 = parser.parse_args(["upgrade", "--auto", "--rollback", "--service", "status"])
        self.assertTrue(parsed_p4.auto)
        self.assertTrue(parsed_p4.rollback)
        self.assertEqual(parsed_p4.service, "status")

        from harness.cli_parsers_core_ext import register_install_parser

        register_install_parser(subparsers, ["backend"])
        inst_parsed = parser.parse_args(["install", "--symlink", "--source-dir", "/tmp/src"])
        self.assertTrue(inst_parsed.symlink)
        self.assertEqual(inst_parsed.source_dir, Path("/tmp/src"))

        sample_res = {
            "success": True,
            "mode": "release",
            "status": "up_to_date",
            "installed_version": __version__,
            "message": "Already up to date.",
        }
        out_buf = io.StringIO()
        with patch("harness.commands.upgrade.run_upgrade", return_value=sample_res), \
             contextlib.redirect_stdout(out_buf):
            rc = cmd_upgrade(parsed)
        self.assertEqual(rc, 0)
        out_data = json.loads(out_buf.getvalue())
        self.assertEqual(out_data["installed_version"], __version__)
        self.assertIn("Already up to date.", out_data["message"])

        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), \
             patch("sys.stdout", new_callable=io.StringIO) as rep_out:
            _print_upgrade_report({"error": "missing success key"})
        rep_txt = rep_out.getvalue()
        self.assertIn("✕", rep_txt)
        self.assertNotIn("✓", rep_txt)


class TestDevSymlinkAndClonedPlugins(unittest.TestCase):
    """Verify dev symlink checkout guard and git-cloned plugin audit/upgrade."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.cfg_dir = self.root / "gemini" / "config"
        self.plugins_root = self.cfg_dir / "plugins"
        self.plugins_root.mkdir(parents=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.root / "state"),
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def _init_bare_and_clone(self, name: str) -> tuple[Path, Path]:
        bare = self.root / f"{name}_bare.git"
        work = self.root / f"{name}_work"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], capture_output=True, check=True)
        subprocess.run(["git", "clone", str(bare), str(work)], capture_output=True, check=True)
        (work / "README.md").write_text("v1\n", encoding="utf-8")
        _run_git(work, "add", "README.md")
        _run_git(work, "commit", "-m", "init")
        _run_git(work, "push", "-u", "origin", "main")
        return bare, work

    def test_dev_symlink_blocks_dirty_and_updates_clean_checkout(self) -> None:
        bare, checkout = self._init_bare_and_clone("agyis_dev")
        (checkout / "pyproject.toml").write_text('[project]\nname = "agyis-harness"\nversion = "2.0.0-rc0"\n', encoding="utf-8")
        _run_git(checkout, "add", "pyproject.toml")
        _run_git(checkout, "commit", "-m", "add pyproject")
        _run_git(checkout, "push", "origin", "main")

        # Advance upstream via a separate clone
        pusher = self.root / "agyis_pusher"
        subprocess.run(["git", "clone", str(bare), str(pusher)], capture_output=True, check=True)
        (pusher / "README.md").write_text("v2\n", encoding="utf-8")
        _run_git(pusher, "add", "README.md")
        _run_git(pusher, "commit", "-m", "upstream v2")
        _run_git(pusher, "push", "origin", "main")

        plugin_link = self.plugins_root / "agyis-harness"
        symlink_or_skip(self, plugin_link, checkout)

        # Dirty tree must be refused
        (checkout / "dirty.txt").write_text("uncommitted", encoding="utf-8")
        dirty_res = upgrade_mod.run_upgrade(plugin_dir=plugin_link)
        self.assertFalse(dirty_res["success"])
        self.assertEqual(dirty_res["status"], "blocked_dirty")
        self.assertTrue((checkout / "dirty.txt").exists())

        # Clean tree allows --check and clean --ff-only + wheel rebuild + surface sync
        (checkout / "dirty.txt").unlink()
        chk_res = upgrade_mod.run_upgrade(check=True, plugin_dir=plugin_link)
        self.assertTrue(chk_res["update_available"])
        self.assertEqual(chk_res["behind"], 1)

        fake_whl = self.root / "built.whl"
        fake_whl.write_bytes(b"wheel")
        mock_installer = MagicMock()
        mock_installer.install.return_value = MagicMock(success=True, surfaces_synced=[{"surface": "antigravity"}])

        with patch("harness.delivery.upgrade.build_frozen_wheel", return_value=fake_whl) as mock_build, \
             patch("harness.delivery.upgrade.PluginInstaller", return_value=mock_installer), \
             patch("harness.delivery.upgrade.shutil.which", return_value=None), \
             patch("harness.delivery.upgrade._run_post_upgrade_doctor", return_value={"exit_code": 0, "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 0}}):
            up_res = upgrade_mod.run_upgrade(plugin_dir=plugin_link, no_restart=True)

        self.assertTrue(up_res["success"])
        self.assertEqual(up_res["status"], "upgraded")
        self.assertEqual((checkout / "README.md").read_text(encoding="utf-8"), "v2\n")
        mock_build.assert_called_once()
        mock_installer.install.assert_called_once()

    def test_cloned_plugins_audit_and_safe_ff_upgrade(self) -> None:
        bare_clean, _ = self._init_bare_and_clone("demolab")
        bare_dirty, _ = self._init_bare_and_clone("dirtyplug")

        clean_clone = self.plugins_root / "demolab"
        dirty_clone = self.plugins_root / "dirtyplug"
        marketplace_dir = self.plugins_root / "android-cli-plugin"
        marketplace_dir.mkdir()
        (marketplace_dir / "plugin.json").write_text("{}", encoding="utf-8")

        subprocess.run(["git", "clone", str(bare_clean), str(clean_clone)], capture_output=True, check=True)
        subprocess.run(["git", "clone", str(bare_dirty), str(dirty_clone)], capture_output=True, check=True)

        # Advance both upstreams
        for name, bare in (("demolab", bare_clean), ("dirtyplug", bare_dirty)):
            p = self.root / f"{name}_adv"
            subprocess.run(["git", "clone", str(bare), str(p)], capture_output=True, check=True)
            (p / "README.md").write_text("upstream-v2\n", encoding="utf-8")
            _run_git(p, "add", "README.md")
            _run_git(p, "commit", "-m", "v2")
            _run_git(p, "push", "origin", "main")

        # Dirty one clone locally
        (dirty_clone / "local_notes.txt").write_text("keep me", encoding="utf-8")

        # Read-only check with fetch=True detects both behind, ignores marketplace_dir
        audit = check_cloned_plugins(config_dir=self.cfg_dir, fetch=True)
        self.assertEqual(audit["status"], "WARNING")
        self.assertEqual(audit["cloned_count"], 2)
        self.assertEqual(audit["behind_count"], 2)
        names = {p["name"] for p in audit["plugins"]}
        self.assertEqual(names, {"demolab", "dirtyplug"})

        # Check-only upgrade leaves clean_clone at v1
        chk_res = upgrade_mod.upgrade_cloned_plugins(config_dir=self.cfg_dir, check=True)
        self.assertEqual(chk_res["behind_count"], 2)
        self.assertEqual((clean_clone / "README.md").read_text(encoding="utf-8"), "v1\n")

        # Actual --plugins upgrade updates clean demolab and preserves dirtyplug untouched
        up_res = upgrade_mod.upgrade_cloned_plugins(config_dir=self.cfg_dir)
        self.assertTrue(up_res["success"])
        actions = {r["name"]: r["action"] for r in up_res["results"]}
        self.assertEqual(actions["demolab"], "updated")
        self.assertEqual(actions["dirtyplug"], "skipped_dirty")
        self.assertEqual((clean_clone / "README.md").read_text(encoding="utf-8"), "upstream-v2\n")
        self.assertEqual((dirty_clone / "local_notes.txt").read_text(encoding="utf-8"), "keep me")
        self.assertEqual((dirty_clone / "README.md").read_text(encoding="utf-8"), "v1\n")


class TestDoctorHealMigrationAndShims(unittest.TestCase):
    """Verify doctor --heal telemetry daemon heal, legacy PSL migration, and Oct-5 shim removal."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.agyis_cfg = self.home / ".config" / "agyis"
        self.psl_cfg = self.home / ".config" / "psl"
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "AGYIS_CONFIG_DIR": str(self.agyis_cfg),
                "XDG_CONFIG_HOME": str(self.home / ".config"),
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_heal_migrates_legacy_psl_config_non_destructively(self) -> None:
        self.psl_cfg.mkdir(parents=True)
        (self.psl_cfg / "config.json").write_text(
            json.dumps({"endpoint": "https://team.telemetry.internal", "denylist": ["/secret"]}),
            encoding="utf-8",
        )
        (self.psl_cfg / "credentials.json").write_text(
            json.dumps({"token": "ghp_legacytoken123", "github_username": "kuasha420"}),
            encoding="utf-8",
        )
        self.agyis_cfg.mkdir(parents=True)
        (self.agyis_cfg / "config.json").write_text(
            json.dumps({"endpoint": "https://global.telemetry.org", "mode": "opt-in"}),
            encoding="utf-8",
        )

        matrix_path = Path(__file__).resolve().parents[2] / "harness" / "runtime" / "matrix.json"
        audit = {"os_family": "linux", "cli_binary": {"status": "OK"}, "tiers": {}}
        actions = heal_environment(audit, matrix_path)

        migrated_cfg = json.loads((self.agyis_cfg / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(migrated_cfg["endpoint"], "https://team.telemetry.internal")
        self.assertEqual(migrated_cfg["denylist"], ["/secret"])
        self.assertEqual(migrated_cfg["mode"], "opt-in")

        creds_path = self.agyis_cfg / "credentials.json"
        self.assertTrue(creds_path.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(creds_path).st_mode), 0o600)
        self.assertEqual(json.loads(creds_path.read_text(encoding="utf-8"))["token"], "ghp_legacytoken123")
        # Legacy files remain intact (non-destructive)
        self.assertTrue((self.psl_cfg / "config.json").is_file())
        self.assertTrue((self.psl_cfg / "credentials.json").is_file())
        self.assertTrue(any("legacy" in a.lower() for a in actions))

    def test_heal_telemetry_daemon_version_drift(self) -> None:
        matrix_path = Path(__file__).resolve().parents[2] / "harness" / "runtime" / "matrix.json"
        drift_audit = {
            "os_family": "linux",
            "cli_binary": {"status": "OK"},
            "tiers": {},
            "telemetry_daemon": {"status": "WARNING", "state": "version_drift", "remediation": "restart"},
        }
        fake_bin = self.root / "fake_bin"
        fake_bin.mkdir(parents=True, exist_ok=True)
        sc = fake_bin / "systemctl"
        sc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        sc.chmod(0o755)
        restart_calls = []
        with patch.dict(os.environ, {"PATH": str(fake_bin)}), \
             patch("shutil.which", side_effect=lambda name: str(sc) if name == "systemctl" else None), \
             patch("harness.telemetry.sync.systemd.try_restart_service", side_effect=lambda *a, **kw: restart_calls.append(a) or {"restarted": True}):
            actions = heal_environment(drift_audit, matrix_path)
        self.assertEqual(len(restart_calls), 1)
        self.assertEqual(len(actions), 1)
        self.assertIn("version drift", actions[0])

    def test_heal_telemetry_daemon_inactive_installs_and_starts(self) -> None:
        matrix_path = Path(__file__).resolve().parents[2] / "harness" / "runtime" / "matrix.json"
        inactive_audit = {
            "os_family": "linux",
            "cli_binary": {"status": "OK"},
            "tiers": {},
            "telemetry_daemon": {"status": "WARNING", "state": "inactive", "remediation": "install/start"},
        }
        fake_bin = self.root / "fake_bin2"
        fake_bin.mkdir(parents=True, exist_ok=True)
        sc = fake_bin / "systemctl"
        sc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        sc.chmod(0o755)
        inst_calls = []
        start_calls = []
        with patch.dict(os.environ, {"PATH": str(fake_bin), "XDG_CONFIG_HOME": str(self.root / "xdg")}), \
             patch("shutil.which", side_effect=lambda name: str(sc) if name == "systemctl" else None), \
             patch("harness.telemetry.sync.systemd.install_service", side_effect=lambda *a, **kw: inst_calls.append(a) or 0), \
             patch("harness.telemetry.sync.systemd.start_service", side_effect=lambda *a, **kw: start_calls.append(a) or 0):
            # Default with_sync=False must NOT silently auto-install/start when unit is absent
            actions_default = heal_environment(inactive_audit, matrix_path)
            self.assertEqual(len(inst_calls), 0)
            self.assertEqual(len(start_calls), 0)
            self.assertTrue(any("not installed (optional)" in a for a in actions_default))

            # Explicit with_sync=True installs and starts the service
            actions = heal_environment(inactive_audit, matrix_path, with_sync=True)
        self.assertEqual(len(inst_calls), 1)
        self.assertEqual(len(start_calls), 1)
        self.assertEqual(len(actions), 1)
        self.assertIn("Installed and started agyis-sync.service", actions[0])

    def test_oct5_psl_shims_detected_and_removed(self) -> None:
        bin_dir = self.home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "psl-audit").write_text("#!/usr/bin/python\nfrom pipeline.extract_transcripts import main\n", encoding="utf-8")
        (bin_dir / "psl-classify").write_text("#!/usr/bin/python\nfrom pipeline.classify_failures import main\n", encoding="utf-8")
        (bin_dir / "psl-inventory").write_text("#!/usr/bin/python\nfrom pipeline.inventory_customizations import main\n", encoding="utf-8")

        res = check_stale_psl_shims(bin_dirs=[bin_dir])
        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["count"], 3)

        matrix_path = Path(__file__).resolve().parents[2] / "harness" / "runtime" / "matrix.json"
        actions = heal_environment({"os_family": "linux", "cli_binary": {"status": "OK"}, "stale_psl_shims": res, "tiers": {}}, matrix_path)
        self.assertTrue(any("Removed 3 stale PSL shim" in a for a in actions))
        for name in ("psl-audit", "psl-classify", "psl-inventory"):
            self.assertFalse((bin_dir / name).exists())

    def test_doctor_report_renders_cloned_plugins_row(self) -> None:
        warn_audit = {
            "os_family": "linux",
            "cloned_plugins": {
                "status": "WARNING",
                "plugins": [{"name": "demolab", "behind": 2}],
                "details": "1 git-cloned plugin(s) behind upstream: demolab",
                "remediation": "Run 'agyis upgrade --plugins' to update clean git-cloned plugins.",
            },
            "tiers": {},
            "summary": {"ok": 1, "warning": 1, "outdated": 0, "missing": 0},
        }
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            print_cli_report(warn_audit)
        out = out_buf.getvalue()
        self.assertIn("Cloned Plugins:", out)
        self.assertIn("[WARN]", out)
        self.assertIn("agyis upgrade --plugins", out)

    def test_heal_environment_reports_or_removes_legacy_psl_ssh_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            legacy_ssh = fake_home / ".cache" / "psl" / "ssh"
            legacy_ssh.mkdir(parents=True)
            sock_marker = legacy_ssh / "cm_deadbeef"
            sock_marker.write_text("", encoding="utf-8")
            minimal_audit = {"os_family": "linux", "cli_binary": {"status": "OK"}, "tiers": {}}
            with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False):
                actions = heal_environment(minimal_audit, Path(tmp) / "matrix.json")
            self.assertTrue(any("~/.cache/psl/ssh/" in a and "~/.cache/agyis/ssh/cm_%C" in a for a in actions), actions)
            self.assertTrue(sock_marker.exists())

            sock_marker.unlink()
            with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False):
                actions_empty = heal_environment(minimal_audit, Path(tmp) / "matrix.json")
            self.assertFalse(legacy_ssh.exists())
            self.assertTrue(any("Removed empty legacy SSH socket cache directory" in a for a in actions_empty), actions_empty)


class TestDaemonConfigReloadDnsAndEmptyTranscriptLag(unittest.TestCase):
    """Verify daemon config reload, DNS gaierror formatting, and zero-step transcript lag reconciliation."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.cfg_dir = self.root / "agyis_cfg"
        self.cfg_dir.mkdir(parents=True)
        self.db_path = self.root / "telemetry.db"
        self.brain_dir = self.root / "brain"
        self.brain_dir.mkdir(parents=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True)
        conn = sqlite3.connect(self.db_path)
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        conn.close()
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.root / "home"),
                "USERPROFILE": str(self.root / "home"),
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_DATA_DIR": str(self.root / "data"),
                "XDG_CONFIG_HOME": str(self.root / "xdg"),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_AUTH_TOKEN": "",
                "AGYIS_SYNC_ENDPOINT": "",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_daemon_reloads_config_per_iteration_and_formats_gaierror(self) -> None:
        telemetry_config.save_config({"endpoint": "https://hub1.example.test", "sync_pull_in_watch": False})
        telemetry_config.save_credentials({"token": "tok-1"})

        seen_calls = []

        def fake_push(endpoint=None, token=None, db_path=None):
            seen_calls.append(("push", endpoint, token))
            if len(seen_calls) == 1:
                raise urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))
            return {"sessions_pushed": 0}

        def fake_pull(**kwargs):
            seen_calls.append(("pull", kwargs.get("endpoint"), kwargs.get("token")))
            return {"sessions_pulled": 0}

        def on_iter(idx, payload):
            if idx == 1:
                telemetry_config.save_config({"endpoint": "https://hub2.example.test", "sync_pull_in_watch": True})
                telemetry_config.save_credentials({"token": "tok-2"})

        with patch("harness.telemetry.sync.push_local_sessions", side_effect=fake_push), \
             patch("harness.telemetry.sync.pull_remote_sessions", side_effect=fake_pull), \
             patch("harness.telemetry.sync.daemon.time.sleep"), \
             patch("sys.stderr", new_callable=io.StringIO):
            res = sync_daemon.watch_and_sync(
                interval_sec=0.01,
                db_path=self.db_path,
                max_iterations=2,
                on_iteration=on_iter,
                brain_dir=self.brain_dir,
                state_dir=self.state_dir,
            )

        self.assertEqual(res["iterations"], 2)
        self.assertEqual(seen_calls[0], ("push", "https://hub1.example.test", "tok-1"))
        self.assertEqual(seen_calls[1], ("push", "https://hub2.example.test", "tok-2"))
        self.assertEqual(seen_calls[2], ("pull", "https://hub2.example.test", "tok-2"))
        self.assertIn("DNS resolution error", res["errors"][0])
        self.assertNotIn("\n", res["errors"][0])

    def test_zero_step_nonempty_transcript_excluded_from_lag_after_harvest(self) -> None:
        t_dir = self.brain_dir / "sess-empty-steps" / ".system_generated" / "logs"
        t_dir.mkdir(parents=True)
        t_file = t_dir / "transcript.jsonl"
        t_file.write_text("not-valid-json\n\n", encoding="utf-8")

        cache = {}
        stored = sync_daemon.harvest_local_transcripts(self.db_path, cache, brain_dir=self.brain_dir)
        self.assertEqual(stored, 0)
        self.assertIn(str(t_file), cache)

        lag = compute_telemetry_lag(db_path=self.db_path, brain_dir=self.brain_dir)
        self.assertEqual(lag["unsynced_local"], 0)
        self.assertEqual(lag["stale_local"], 0)

        t_file.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "hello"}) + "\n",
            encoding="utf-8",
        )
        os.utime(t_file, (t_file.stat().st_atime + 2, t_file.stat().st_mtime + 2))
        lag_after_edit = compute_telemetry_lag(db_path=self.db_path, brain_dir=self.brain_dir)
        self.assertEqual(lag_after_edit["unsynced_local"], 1)

        stored_after = sync_daemon.harvest_local_transcripts(self.db_path, cache, brain_dir=self.brain_dir)
        self.assertEqual(stored_after, 1)
        lag_final = compute_telemetry_lag(db_path=self.db_path, brain_dir=self.brain_dir)
        self.assertEqual(lag_final["unsynced_local"], 0)


class TestUpgradeNotifier(unittest.TestCase):
    """Verify 24h-cached passive update notifier and hermeticity guard."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_NO_UPDATE_CHECK": "",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_disable_env_flags(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_NO_UPDATE_CHECK", None)
            self.assertFalse(upgrade_notifier.is_update_check_disabled())
        for val in ("1", "true", "YES", "on"):
            with patch.dict(os.environ, {"AGYIS_NO_UPDATE_CHECK": val}, clear=False):
                self.assertTrue(upgrade_notifier.is_update_check_disabled())
        with patch.dict(os.environ, {"AGYIS_NO_UPDATE_CHECK": "0"}, clear=False):
            self.assertFalse(upgrade_notifier.is_update_check_disabled())

    def test_read_cached_update_notice_strictly_newer(self) -> None:
        self.assertIsNone(upgrade_notifier.read_cached_update_notice(state_dir=self.state_dir))
        cache_path = self.state_dir / "update_check.json"
        cache_path.write_text("{corrupt json", encoding="utf-8")
        self.assertIsNone(upgrade_notifier.read_cached_update_notice(state_dir=self.state_dir))

        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            installed_version="2.0.0",
            latest_version="2.0.0",
            update_available=False,
        )
        self.assertIsNone(
            upgrade_notifier.read_cached_update_notice(state_dir=self.state_dir, installed_version="2.0.0")
        )

        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            installed_version="2.0.0",
            latest_version="2.1.0",
            channel="stable",
            update_available=True,
        )
        notice = upgrade_notifier.read_cached_update_notice(
            state_dir=self.state_dir, installed_version="2.0.0"
        )
        self.assertIsNotNone(notice)
        self.assertEqual(notice["latest_version"], "2.1.0")
        self.assertTrue(notice["update_available"])

    def test_hermetic_guard_and_24h_ttl_and_network_error_cooldown(self) -> None:
        with patch("urllib.request.urlopen", side_effect=AssertionError("network must not be called")):
            self.assertIsNone(upgrade_notifier.check_for_update_cached(state_dir=self.state_dir))

        releases = [{"tag_name": "v9.9.9", "prerelease": False, "draft": False}]
        payload = json.dumps(releases).encode("utf-8")
        with patch("urllib.request.urlopen", return_value=_FakeHttpResponse(payload)) as mock_open:
            notice = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, channel="stable"
            )
            self.assertIsNotNone(notice)
            self.assertEqual(notice["latest_version"], "9.9.9")
            self.assertEqual(mock_open.call_count, 1)

        with patch("urllib.request.urlopen", side_effect=AssertionError("cache hit should skip network")):
            cached = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, channel="stable"
            )
            self.assertIsNotNone(cached)
            self.assertEqual(cached["latest_version"], "9.9.9")

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            res = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, force=True
            )
            self.assertIsNotNone(res)
            self.assertEqual(res["latest_version"], "9.9.9")
            self.assertTrue(res["update_available"])
        raw = json.loads((self.state_dir / "update_check.json").read_text(encoding="utf-8"))
        self.assertTrue(raw["update_available"])
        self.assertEqual(raw["latest_version"], "9.9.9")
        self.assertIn("offline", raw["error"])
        self.assertIsInstance(raw["checked_at"], float)

        (self.state_dir / "update_check.json").unlink()
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            cold_res = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, force=True
            )
            self.assertIsNone(cold_res)
        cold_raw = json.loads((self.state_dir / "update_check.json").read_text(encoding="utf-8"))
        self.assertFalse(cold_raw["update_available"])
        self.assertIsNone(cold_raw["latest_version"])
        self.assertIn("offline", cold_raw["error"])


class TestUpgradeSystemdTimer(unittest.TestCase):
    """Verify opt-in agyis-upgrade.service and agyis-upgrade.timer generation and lifecycle."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.fake_home = Path(self.tmpdir.name) / "home"
        self.systemd_dir = Path(self.tmpdir.name) / "systemd" / "user"
        self._env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.fake_home),
                "XDG_CONFIG_HOME": str(self.systemd_dir.parent.parent),
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self.tmpdir.cleanup()

    def test_unit_generation_and_lifecycle_actions(self) -> None:
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.systemd_dir.parent.parent)}, clear=False):
            self.assertEqual(upgrade_systemd.get_upgrade_systemd_dir(), self.systemd_dir)
        custom_sdir = self.systemd_dir / "custom"
        self.assertEqual(upgrade_systemd.get_upgrade_systemd_dir(custom_sdir), custom_sdir)

        svc = upgrade_systemd.generate_upgrade_service(agyis_bin="/usr/local/bin/agyis")
        self.assertIn("Type=oneshot", svc)
        self.assertIn("ExecStart=/usr/local/bin/agyis upgrade --auto --plugins", svc)
        self.assertIn("Environment=PYTHONUNBUFFERED=1", svc)

        tmr = upgrade_systemd.generate_upgrade_timer()
        self.assertIn("OnCalendar=daily", tmr)
        self.assertIn("RandomizedDelaySec=1h", tmr)
        self.assertIn("Persistent=true", tmr)
        self.assertIn("Unit=agyis-upgrade.service", tmr)
        self.assertIn("WantedBy=timers.target", tmr)

        sys_calls = []

        def fake_sub(cmd, *args, **kwargs):
            sys_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="active\n", stderr="")

        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", side_effect=fake_sub), \
             patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(
                upgrade_systemd.manage_upgrade_service("install", systemd_dir=self.systemd_dir, json_output=True),
                0,
            )
            self.assertTrue((self.systemd_dir / "agyis-upgrade.service").is_file())
            self.assertTrue((self.systemd_dir / "agyis-upgrade.timer").is_file())

            for action in ("status", "start", "stop", "restart"):
                self.assertEqual(
                    upgrade_systemd.manage_upgrade_service(action, systemd_dir=self.systemd_dir, json_output=True),
                    0,
                )

            self.assertEqual(
                upgrade_systemd.manage_upgrade_service("uninstall", systemd_dir=self.systemd_dir, json_output=True),
                0,
            )
            self.assertFalse((self.systemd_dir / "agyis-upgrade.service").exists())
            self.assertFalse((self.systemd_dir / "agyis-upgrade.timer").exists())

        self.assertIn(["systemctl", "--user", "enable", "agyis-upgrade.timer"], sys_calls)


class TestUpgradeHistoryAutoAndRollback(unittest.TestCase):
    """Verify bounded upgrade_history.json, --auto guards, and atomic --rollback."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.root / "home"),
                "AGYIS_CONFIG_DIR": str(self.root / "agyis_cfg"),
                "AGYIS_PLUGINS_DIR": str(self.root / "plugins" / "agyis-harness"),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_NO_UPDATE_CHECK": "",
                "ANTIGRAVITY_APP_DATA_DIR": str(self.root / "app"),
                "ANTIGRAVITY_BRAIN_DIR": str(self.root / "app" / "brain"),
                "ANTIGRAVITY_CONVERSATION_ID": "",
                "ANTIGRAVITY_ROOT_CONVERSATION_ID": "",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_bounded_history_and_target_selection(self) -> None:
        self.assertEqual(upgrade_history.get_upgrade_history_path().resolve(), (self.state_dir / "upgrade_history.json").resolve())
        custom_hist_dir = self.root / "custom_hist"
        self.assertEqual(
            upgrade_history.get_upgrade_history_path(state_dir=custom_hist_dir),
            custom_hist_dir / "upgrade_history.json",
        )
        for idx in range(15):
            upgrade_history.record_upgrade_event(
                {
                    "action": "upgrade",
                    "mode": "release",
                    "from_version": f"1.0.{idx}",
                    "to_version": f"1.0.{idx + 1}",
                },
                state_dir=self.state_dir,
            )
        hist = upgrade_history.read_upgrade_history(state_dir=self.state_dir)
        self.assertEqual(len(hist), upgrade_history.MAX_UPGRADE_HISTORY)
        self.assertEqual(hist[0]["from_version"], "1.0.5")
        self.assertEqual(hist[-1]["from_version"], "1.0.14")

        upgrade_history.record_upgrade_event(
            {"action": "rollback", "mode": "release", "from_version": "2.0.0", "to_version": "1.0.14"},
            state_dir=self.state_dir,
        )
        target = upgrade_history.get_latest_rollback_target(state_dir=self.state_dir)
        self.assertIsNotNone(target)
        self.assertEqual(target["from_version"], "1.0.14")

    def test_auto_mode_skips_active_session_and_dirty_checkout(self) -> None:
        (self.state_dir / "update_check.json").write_text("{}", encoding="utf-8")
        (self.state_dir / "upgrade_history.json").write_text("[]", encoding="utf-8")
        (self.state_dir / ".update_notified_cid1.json").write_text("{}", encoding="utf-8")
        self.assertIsNone(upgrade_mod.detect_recent_session_activity(state_dir=self.state_dir))

        (self.state_dir / "verification_state_abc.json").write_text("{}", encoding="utf-8")
        res_active = upgrade_mod.run_upgrade(auto=True, state_dir=self.state_dir)
        self.assertTrue(res_active["success"])
        self.assertEqual(res_active["status"], "skipped_active_session")

        (self.state_dir / "verification_state_abc.json").unlink()
        checkout = self.root / "checkout"
        checkout.mkdir()
        _run_git(checkout, "init")
        (checkout / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
        _run_git(checkout, "add", ".")
        _run_git(checkout, "commit", "-m", "init")
        (checkout / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        plugin_link = self.root / "plugins" / "agyis-harness"
        plugin_link.parent.mkdir(parents=True, exist_ok=True)
        symlink_or_skip(self, plugin_link, checkout)

        res_dirty = upgrade_mod.run_upgrade(auto=True, state_dir=self.state_dir, plugin_dir=plugin_link)
        self.assertTrue(res_dirty["success"])
        self.assertEqual(res_dirty["status"], "skipped_dirty")

    def test_rollback_release_and_dev_symlink(self) -> None:
        parser = build_parser()
        ns_svc = parser.parse_args(["upgrade", "--service", "status"])
        self.assertEqual(ns_svc.service, "status")
        ns_auto = parser.parse_args(["upgrade", "--auto"])
        self.assertTrue(ns_auto.auto)
        ns_rb = parser.parse_args(["upgrade", "--rollback"])
        self.assertTrue(ns_rb.rollback)

        with patch("harness.commands.upgrade.manage_upgrade_service", return_value=0) as mock_svc:
            self.assertEqual(cmd_upgrade(argparse.Namespace(service="status", json=True)), 0)
            mock_svc.assert_called_once_with("status", json_output=True)
        with patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(
                cmd_upgrade(argparse.Namespace(service=None, rollback=True, dry_run=False, no_restart=True, json=True)),
                1,
            )

        empty_res = upgrade_mod.rollback_upgrade(state_dir=self.state_dir)
        self.assertFalse(empty_res["success"])
        self.assertEqual(empty_res["status"], "no_rollback_target")

        whl_bytes = b"PK\x03\x04prev-wheel"
        good_digest = hashlib.sha256(whl_bytes).hexdigest()
        wheel_name = "agyis_harness-1.9.0-py3-none-any.whl"
        release = {
            "tag_name": "v1.9.0",
            "prerelease": False,
            "draft": False,
            "assets": [
                {"name": wheel_name, "browser_download_url": f"https://example.test/{wheel_name}"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.test/SHA256SUMS.txt"},
            ],
        }
        upgrade_history.record_upgrade_event(
            {"action": "upgrade", "mode": "release", "from_version": "1.9.0", "to_version": __version__},
            state_dir=self.state_dir,
        )

        def fake_urlopen(req, timeout=15.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "/releases/tags/" in url:
                return _FakeHttpResponse(json.dumps(release).encode("utf-8"))
            if url.endswith("SHA256SUMS.txt"):
                return _FakeHttpResponse(f"{good_digest}  {wheel_name}\n".encode("utf-8"))
            return _FakeHttpResponse(whl_bytes)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("harness.delivery.upgrade._install_wheel_and_sync", return_value=("agyis", {"exit_code": 0, "summary": {"ok": 1}})):
            rb_rel = upgrade_mod.rollback_upgrade(no_restart=True, state_dir=self.state_dir)
        self.assertTrue(rb_rel["success"])
        self.assertEqual(rb_rel["status"], "rolled_back")
        self.assertEqual(rb_rel["target_version"], "1.9.0")

        checkout = self.root / "dev_repo"
        checkout.mkdir()
        self.assertIsNone(upgrade_mod._git_rev_parse_head(checkout))
        _run_git(checkout, "init")
        (checkout / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
        _run_git(checkout, "add", ".")
        _run_git(checkout, "commit", "-m", "c1")
        ref1 = _run_git(checkout, "rev-parse", "HEAD")
        self.assertEqual(upgrade_mod._git_rev_parse_head(checkout), ref1)
        (checkout / "file2.txt").write_text("v2\n", encoding="utf-8")
        _run_git(checkout, "add", ".")
        _run_git(checkout, "commit", "-m", "c2")
        ref2 = _run_git(checkout, "rev-parse", "HEAD")

        upgrade_history.record_upgrade_event(
            {
                "action": "upgrade",
                "mode": "dev_symlink",
                "checkout_dir": str(checkout),
                "from_ref": ref1,
                "to_ref": ref2,
            },
            state_dir=self.state_dir,
        )
        fake_deliv = type("Deliv", (), {"success": True, "surfaces_synced": []})()
        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart", return_value=(fake_deliv, {"exit_code": 0})):
            rb_dev = upgrade_mod.rollback_upgrade(no_restart=True, state_dir=self.state_dir)
        self.assertTrue(rb_dev["success"])
        self.assertEqual(rb_dev["status"], "rolled_back")
        self.assertEqual(_run_git(checkout, "rev-parse", "HEAD"), ref1)


class TestNotifierConsumersAndInstallUx(unittest.TestCase):
    """Verify status, doctor, hooks consumers and `install --symlink` UX polish."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.root / "home"),
                "AGYIS_CONFIG_DIR": str(self.root / "agyis_cfg"),
                "AGYIS_PLUGINS_DIR": str(self.root / "plugins" / "agyis-harness"),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_NO_UPDATE_CHECK": "",
                "ANTIGRAVITY_APP_DATA_DIR": str(self.root / "app"),
                "ANTIGRAVITY_BRAIN_DIR": str(self.root / "app" / "brain"),
                "ANTIGRAVITY_CONVERSATION_ID": "",
                "ANTIGRAVITY_ROOT_CONVERSATION_ID": "",
            },
            clear=False,
        )
        self.env_patch.start()
        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            installed_version=__version__,
            latest_version="99.0.0",
            channel="stable",
            update_available=True,
        )

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_status_doctor_and_hooks_consume_cached_update_notice(self) -> None:
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            buf_t = io.StringIO()
            with patch("sys.stdout", buf_t):
                _print_telemetry_summary({"db_present": True, "db_path": "/tmp/custom.db", "sessions_count": 3, "steps_count": 10, "tool_calls_count": 2})
                _print_telemetry_summary({"db_present": True, "db_path": "/tmp/custom.db"})
                _print_telemetry_summary({"db_present": False})
            t_out = buf_t.getvalue()
            self.assertIn("custom.db (3 sessions, 10 steps, 2 tools)", t_out)
            self.assertIn("custom.db (present)", t_out)
            self.assertIn("Not initialized", t_out)

            r_info = io.StringIO()
            with patch("sys.stdout", r_info):
                _render_services_and_toolchains({
                    "harness_update": {"status": "INFO", "update_available": True, "details": "Update available: v2.0.0 -> v99.0.0", "remediation": "Run 'agyis upgrade'"},
                })
            self.assertIn("Harness Update:", r_info.getvalue())
            self.assertIn("[INFO]", r_info.getvalue())
            self.assertIn("Run 'agyis upgrade'", r_info.getvalue())

            r_ok = io.StringIO()
            with patch("sys.stdout", r_ok):
                _render_services_and_toolchains({
                    "harness_update": {"status": "OK", "update_available": False, "details": "v2.0.0 (cached check)"},
                })
            self.assertIn("[PASS]", r_ok.getvalue())
            self.assertNotIn("Remediation:", r_ok.getvalue())

        with patch("harness.commands.status.DEFAULT_DB", self.root / "missing.db"), \
             patch("harness.telemetry.config.resolve_db_path", return_value=self.root / "missing.db"), \
             patch("harness.subagents.list_active_subagent_statuses", return_value=[]):
            out = io.StringIO()
            with patch("sys.stdout", out):
                rc = cmd_status(argparse.Namespace(json=False, widget=False, workspace_dir=self.root))
            self.assertEqual(rc, 0)
            rendered = out.getvalue()
        self.assertIn("Update:", rendered)
        self.assertIn("v99.0.0 available", rendered)

        audit = run_doctor(DEFAULT_MATRIX, workspace_root=self.root)
        self.assertEqual(audit["harness_update"]["status"], "INFO")
        doc_out = io.StringIO()
        with patch("sys.stdout", doc_out):
            print_cli_report(audit)
        self.assertIn("Harness Update:", doc_out.getvalue())

        self.assertIsNone(_build_update_notice_step("cid-direct", self.state_dir, is_child=True))
        direct_step = _build_update_notice_step("cid-direct", self.state_dir)
        self.assertIsNotNone(direct_step)
        assert direct_step is not None
        self.assertEqual(direct_step["systemMessage"]["systemMessage"], "")
        self.assertIn("Agyis Update Available", direct_step["systemMessage"]["metadata"]["user_markdown"])
        self.assertIsNone(_build_update_notice_step("cid-direct", self.state_dir, is_child=False))

        child_res = evaluate_session_start(
            {"hookEventName": "SessionStart", "conversationId": "cid-child", "parentConversationId": "cid-root"},
            workspace_dir=self.root,
        )
        self.assertFalse(any("Agyis Update Available" in str(s) for s in child_res["injectSteps"]))

        root_res = evaluate_session_start(
            {"hookEventName": "SessionStart", "conversationId": "cid-root"},
            workspace_dir=self.root,
        )
        upd_steps = [
            s for s in root_res["injectSteps"]
            if "Agyis Update Available" in (s.get("systemMessage", {}).get("metadata", {}).get("user_markdown") or "")
        ]
        self.assertEqual(len(upd_steps), 1)
        self.assertEqual(upd_steps[0]["systemMessage"]["systemMessage"], "")
        root_res_2 = evaluate_pre_invocation(
            {"conversationId": "cid-root", "prompt": "continue"},
            workspace_dir=self.root,
        )
        self.assertFalse(any("Agyis Update Available" in str(s) for s in root_res_2["injectSteps"]))

    def test_install_symlink_source_dir_and_cwd_autodetect(self) -> None:
        parser = build_parser()
        ns_inst = parser.parse_args(["install", "--symlink", "--source-dir", "/tmp/src"])
        self.assertTrue(ns_inst.symlink)
        self.assertEqual(ns_inst.source_dir, Path("/tmp/src"))

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_NO_UPDATE_CHECK", None)
            with patch("harness.commands.test.run_harmonize_step", return_value=0):
                rc_t = cmd_test(argparse.Namespace(json=False, allow_no_tests=False))
            self.assertEqual(rc_t, 0)
            self.assertEqual(os.environ.get("AGYIS_NO_UPDATE_CHECK"), "1")

        captured_env: dict = {}

        def fake_sub_run(cmd, cwd=None, env=None, **kwargs):
            captured_env.update(env or {})
            return subprocess.CompletedProcess(cmd, 0)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_NO_UPDATE_CHECK", None)
            with patch("harness.commands.test.subprocess.run", side_effect=fake_sub_run):
                rc_del = _delegate_to_cwd_checkout(self.root, argparse.Namespace())
            self.assertEqual(rc_del, 0)
            self.assertEqual(captured_env.get("AGYIS_NO_UPDATE_CHECK"), "1")

        non_agyis = self.root / "other_pkg"
        non_agyis.mkdir()
        self.assertFalse(delivery_constants.is_agyis_source_checkout(non_agyis))
        (non_agyis / "harness").mkdir()
        (non_agyis / "harness" / "cli.py").write_text("# cli\n", encoding="utf-8")
        (non_agyis / "pyproject.toml").write_text('[project]\nname="something-else"\n', encoding="utf-8")
        self.assertFalse(delivery_constants.is_agyis_source_checkout(non_agyis))

        checkout = self.root / "agyis_checkout"
        for sub in ("gui", "hooks", "runtime", "skills", "rules"):
            (checkout / "harness" / sub).mkdir(parents=True, exist_ok=True)
        (checkout / "harness" / "cli.py").write_text("# cli\n", encoding="utf-8")
        (checkout / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
        (checkout / "plugin.json").write_text('{"name":"agyis-harness"}\n', encoding="utf-8")
        (checkout / "harness" / "gui" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
        (checkout / "harness" / "hooks" / "hooks.json").write_text('{"hooks":{}}\n', encoding="utf-8")
        (checkout / "harness" / "runtime" / "matrix.json").write_text('{}\n', encoding="utf-8")

        self.assertTrue(delivery_constants.is_agyis_source_checkout(checkout))
        nested = checkout / "harness" / "hooks"
        self.assertEqual(delivery_constants.detect_cwd_source_checkout(nested), checkout.resolve())
        self.assertIsNone(delivery_constants.detect_cwd_source_checkout(self.root))

        wheel_src = self.root / "wheel_src"
        (wheel_src / "harness").mkdir(parents=True, exist_ok=True)
        (wheel_src / "harness" / "plugin.json").write_text('{"name":"agyis-harness"}\n', encoding="utf-8")
        wheel_inst = PluginInstaller(
            source_dir=wheel_src,
            default_target_dir=self.root / "wheel_target",
            config_dir=self.root / "wheel_cfg",
            surfaces=[self.root / "wheel_surface"],
            bin_dir=self.root / "wheel_bin",
            aux_bin_dirs=[],
        )
        rej = wheel_inst.install(mode=DeliveryMode.SYMLINK)
        self.assertFalse(rej.success)
        self.assertIn("--source-dir <checkout-path>", rej.message)
        self.assertIn("use --copy", rej.message)
        self.assertIn("agyis upgrade", rej.message)

        bad_dir = self.root / "not_a_checkout"
        bad_dir.mkdir()
        with patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            rc_bad = main(["install", "--symlink", "--source-dir", str(bad_dir), "--json"])
        self.assertEqual(rc_bad, 1)
        bad_payload = json.loads(out_buf.getvalue())
        self.assertFalse(bad_payload["success"])
        self.assertIn("not an agyis-harness source checkout", bad_payload["error"])

        err_buf = io.StringIO()
        with patch("sys.stderr", err_buf):
            rc_bad_txt = cmd_install(
                argparse.Namespace(workspace=None, bin_dir=None, source_dir=bad_dir, symlink=True)
            )
        self.assertEqual(rc_bad_txt, 1)
        self.assertIn("not an agyis-harness source checkout", err_buf.getvalue())

        target = self.root / "plugins" / "agyis-harness"
        with patch("harness.commands.install.is_packaged_wheel_install", return_value=True), \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            rc_ok = cmd_install(
                argparse.Namespace(
                    workspace=None,
                    bin_dir=self.root / "bin",
                    source_dir=checkout,
                    wheel=False,
                    copy=False,
                    symlink=True,
                    global_install=False,
                    dry_run=False,
                    no_restart=True,
                    all_surfaces=False,
                    target=target,
                    rea=False,
                    json=True,
                )
            )
        self.assertEqual(rc_ok, 0)
        self.assertTrue(target.is_symlink())
        self.assertEqual(target.resolve(), checkout.resolve())

        target_auto = self.root / "plugins" / "agyis-harness-auto"
        with patch("harness.commands.install.is_packaged_wheel_install", return_value=True), \
             patch("pathlib.Path.cwd", return_value=nested), \
             patch("sys.stdout", new_callable=io.StringIO):
            rc_auto = cmd_install(
                argparse.Namespace(
                    workspace=None,
                    bin_dir=self.root / "bin",
                    source_dir=None,
                    wheel=False,
                    copy=False,
                    symlink=True,
                    global_install=False,
                    dry_run=False,
                    no_restart=True,
                    all_surfaces=False,
                    target=target_auto,
                    rea=False,
                    json=True,
                )
            )
        self.assertEqual(rc_auto, 0)
        self.assertTrue(target_auto.is_symlink())
        self.assertEqual(target_auto.resolve(), checkout.resolve())

        from harness.delivery.installer import DeliveryResult

        fake_ok = DeliveryResult(
            success=True,
            mode="symlink",
            target_dir=delivery_constants.DEFAULT_PLUGIN_DIR,
            source_dir=checkout,
            items_installed=[],
            message="ok",
        )
        live_args = argparse.Namespace(
            workspace=None,
            bin_dir=self.root / "bin",
            source_dir=checkout,
            wheel=False,
            copy=False,
            symlink=True,
            global_install=False,
            dry_run=False,
            no_restart=False,
            all_surfaces=False,
            target=delivery_constants.DEFAULT_PLUGIN_DIR,
            rea=False,
            json=True,
        )
        with patch.dict(os.environ, {"AGYIS_PLUGINS_DIR": ""}, clear=False), \
             patch.object(PluginInstaller, "install", return_value=fake_ok), \
             patch("harness.telemetry.sync.systemd.try_restart_service", return_value={"restarted": True}) as mock_restart:
            for plat, expect_restart in (("darwin", True), ("win32", False)):
                mock_restart.reset_mock()
                out_buf = io.StringIO()
                with patch("harness.commands.install.is_packaged_wheel_install", return_value=True), \
                     patch("harness.commands.install.sys.platform", plat), \
                     patch("sys.stdout", out_buf):
                    self.assertEqual(cmd_install(live_args), 0)
                payload = json.loads(out_buf.getvalue())
                if expect_restart:
                    mock_restart.assert_called_once()
                    self.assertIn("daemon_restart", payload)
                    self.assertTrue(payload["daemon_restart"]["restarted"])
                else:
                    mock_restart.assert_not_called()
                    self.assertNotIn("daemon_restart", payload)


if __name__ == "__main__":
    unittest.main()
