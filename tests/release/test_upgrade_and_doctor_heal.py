#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Unit and Integration Tests for:
- `agyis upgrade` (channel selection, fail-closed SHA256SUMS, dev symlink guard, cloned plugins)
- `.github/workflows/release.yml` SHA256SUMS contract
- `agyis doctor --heal` (telemetry_daemon, legacy ~/.config/psl migration, Oct-5 psl-* shims)
- `daemon.py` & `db.py` (per-iteration config reload, DNS error classification, zero-step lag cache)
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

from harness import __version__
from harness.cli import main
from harness.cli_parsers_core_ext import register_upgrade_parser
from harness.commands.upgrade import _print_upgrade_report, cmd_upgrade
from harness.delivery import upgrade as upgrade_mod
from harness.runtime.doctor import run_doctor
from harness.runtime.doctor_report import print_cli_report
from harness.runtime.healing import heal_environment
from harness.runtime.hygiene_checks import check_cloned_plugins
from harness.runtime.tool_checks import check_stale_psl_shims
from harness.telemetry import config as telemetry_config
from harness.telemetry.db import compute_telemetry_lag
from harness.telemetry.schema import SCHEMA_SQL
from harness.telemetry.sync import daemon as sync_daemon


from tests.helpers.http import FakeHttpResponse as _FakeHttpResponse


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
        plugin_link.symlink_to(checkout)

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
                # Mutate config & credentials between iterations while daemon runs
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
        # Non-0-byte file with malformed/empty lines yielding None from extract_session
        t_file.write_text("not-valid-json\n\n", encoding="utf-8")

        cache = {}
        stored = sync_daemon.harvest_local_transcripts(self.db_path, cache, brain_dir=self.brain_dir)
        self.assertEqual(stored, 0)
        self.assertIn(str(t_file), cache)

        lag = compute_telemetry_lag(db_path=self.db_path, brain_dir=self.brain_dir)
        self.assertEqual(lag["unsynced_local"], 0)
        self.assertEqual(lag["stale_local"], 0)

        # Appending a valid step invalidates the ignored cache and ingests cleanly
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
            # Non-destructive: non-empty dir and socket marker are preserved
            self.assertTrue(sock_marker.exists())

            # Empty directory is cleanly removed
            sock_marker.unlink()
            with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False):
                actions_empty = heal_environment(minimal_audit, Path(tmp) / "matrix.json")
            self.assertFalse(legacy_ssh.exists())
            self.assertTrue(any("Removed empty legacy SSH socket cache directory" in a for a in actions_empty), actions_empty)


if __name__ == "__main__":
    unittest.main()
