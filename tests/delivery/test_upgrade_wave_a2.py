#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for Wave A2 delivery, upgrade, installer, and release fixes:
- P1-CI-1: uv tool bin resolution order over stale PATH binary
- P1-CI-2: dev_symlink up_to_date, rollback loop prevention, fail-closed git status, branch restore
- P1-CI-4: upgrade_notifier transient error cache preservation + 1800s backoff TTL
- P2-CI-1: upgrade_systemd return code checking & broken symlink handling
- P2-CI-6: explicit warning logging on delivery/installer errors (PSL-INV-003)
- P2-CI-8: upgrade_release HTTPS URL enforcement & release.yml anchored prerelease regex
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

from harness.delivery import upgrade as upgrade_mod
from harness.delivery import upgrade_history, upgrade_notifier, upgrade_release, upgrade_systemd
from harness.delivery.installer import PluginInstaller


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


class TestUpgradeWaveA2(unittest.TestCase):
    """Hermetic regression suite for Wave A2 delivery & upgrade fixes."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.home = self.root / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.cfg_dir = self.root / "gemini" / "config"
        (self.cfg_dir / "plugins").mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_PLUGINS_DIR": str(self.cfg_dir / "plugins" / "agyis-harness"),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_NO_UPDATE_CHECK": "",
                "UV_TOOL_BIN_DIR": "",
                "XDG_BIN_HOME": "",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_p1_ci_1_prefers_uv_tool_bin_over_stale_path(self) -> None:
        stale_dir = self.root / "stale_bin"
        stale_dir.mkdir()
        stale_agyis = stale_dir / "agyis"
        stale_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        stale_agyis.chmod(0o755)

        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        fresh_agyis = local_bin / "agyis"
        fresh_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        fresh_agyis.chmod(0o755)

        with patch("shutil.which", return_value=str(stale_agyis)):
            self.assertEqual(upgrade_mod._resolve_agyis_binary(), str(fresh_agyis))
            svc = upgrade_systemd.generate_upgrade_service()
            from harness.utils.systemd import quote_systemd_token

            self.assertIn(f"ExecStart={quote_systemd_token(str(fresh_agyis))} upgrade --auto --plugins", svc)

        custom_uv_bin = self.root / "custom_uv_bin"
        custom_uv_bin.mkdir()
        uv_agyis = custom_uv_bin / "agyis"
        uv_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        uv_agyis.chmod(0o755)
        with patch.dict(os.environ, {"UV_TOOL_BIN_DIR": str(custom_uv_bin)}, clear=False), \
             patch("shutil.which", return_value=str(stale_agyis)):
            self.assertEqual(upgrade_mod._resolve_agyis_binary(), str(uv_agyis))

    def _init_dev_repo_with_bare(self, name: str = "dev") -> tuple[Path, Path, Path]:
        bare = self.root / f"{name}_bare.git"
        checkout = self.root / f"{name}_checkout"
        subprocess.run(["git", "init", "--bare", "-b", "develop", str(bare)], capture_output=True, check=True)
        subprocess.run(["git", "clone", str(bare), str(checkout)], capture_output=True, check=True)
        (checkout / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
        _run_git(checkout, "add", "pyproject.toml")
        _run_git(checkout, "commit", "-m", "c1")
        _run_git(checkout, "push", "-u", "origin", "develop")
        plugin_link = self.cfg_dir / "plugins" / "agyis-harness"
        if plugin_link.exists() or plugin_link.is_symlink():
            plugin_link.unlink()
        plugin_link.symlink_to(checkout)
        return bare, checkout, plugin_link

    def test_p1_ci_2_up_to_date_noop_and_cache_preservation(self) -> None:
        _, checkout, plugin_link = self._init_dev_repo_with_bare("noop")
        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            installed_version="2.0.0",
            latest_version="9.9.9",
            channel="stable",
            update_available=True,
            tag="v9.9.9",
        )

        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart") as mock_sync:
            res = upgrade_mod.run_upgrade(plugin_dir=plugin_link, state_dir=self.state_dir, no_restart=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["status"], "up_to_date")
        self.assertEqual(res["from_ref"], res["to_ref"])
        mock_sync.assert_not_called()
        self.assertEqual(upgrade_history.read_upgrade_history(state_dir=self.state_dir), [])
        cached = json.loads((self.state_dir / "update_check.json").read_text(encoding="utf-8"))
        self.assertEqual(cached["latest_version"], "9.9.9")
        self.assertTrue(cached["update_available"])

    def test_p1_ci_2_branch_restore_and_no_rollback_loop(self) -> None:
        bare, checkout, plugin_link = self._init_dev_repo_with_bare("rb")
        ref1 = _run_git(checkout, "rev-parse", "HEAD")

        pusher = self.root / "pusher"
        subprocess.run(["git", "clone", str(bare), str(pusher)], capture_output=True, check=True)
        (pusher / "CHANGELOG.md").write_text("v2\n", encoding="utf-8")
        _run_git(pusher, "add", "CHANGELOG.md")
        _run_git(pusher, "commit", "-m", "c2")
        _run_git(pusher, "push", "origin", "develop")

        fake_deliv = MagicMock(success=True, surfaces_synced=[])
        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart", return_value=(fake_deliv, {"exit_code": 0})):
            up_res = upgrade_mod.run_upgrade(plugin_dir=plugin_link, state_dir=self.state_dir, no_restart=True)
        self.assertEqual(up_res["status"], "upgraded")
        self.assertEqual(up_res["branch"], "develop")
        ref2 = _run_git(checkout, "rev-parse", "HEAD")
        self.assertNotEqual(ref1, ref2)

        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart", return_value=(fake_deliv, {"exit_code": 0})):
            rb_res = upgrade_mod.rollback_upgrade(state_dir=self.state_dir, no_restart=True)
        self.assertTrue(rb_res["success"])
        self.assertEqual(rb_res["status"], "rolled_back")
        self.assertEqual(rb_res["branch"], "develop")
        self.assertEqual(_run_git(checkout, "rev-parse", "HEAD"), ref1)
        self.assertEqual(_run_git(checkout, "symbolic-ref", "--short", "HEAD"), "develop")

        # Second rollback must NOT loop back onto the already-rolled-back record
        self.assertIsNone(upgrade_history.get_latest_rollback_target(state_dir=self.state_dir))
        rb_again = upgrade_mod.rollback_upgrade(state_dir=self.state_dir, no_restart=True)
        self.assertFalse(rb_again["success"])
        self.assertEqual(rb_again["status"], "no_rollback_target")

    def test_p1_ci_2_fail_closed_on_nonzero_git_status(self) -> None:
        _, checkout, _ = self._init_dev_repo_with_bare("failclosed")
        err_proc = subprocess.CompletedProcess(["git", "status", "--porcelain"], 128, stdout="", stderr="fatal: bad index")
        with patch("subprocess.run", return_value=err_proc):
            up_res = upgrade_mod.upgrade_dev_checkout(checkout)
        self.assertFalse(up_res["success"])
        self.assertEqual(up_res["status"], "error")

        upgrade_history.record_upgrade_event(
            {
                "action": "upgrade",
                "mode": "dev_symlink",
                "checkout_dir": str(checkout),
                "from_ref": "a" * 40,
                "to_ref": "b" * 40,
            },
            state_dir=self.state_dir,
        )
        with patch("harness.delivery.upgrade_history._git_head_sha", return_value="b" * 40), \
             patch("subprocess.run", return_value=err_proc):
            rb_res = upgrade_mod.rollback_upgrade(state_dir=self.state_dir)
        self.assertFalse(rb_res["success"])
        self.assertEqual(rb_res["status"], "error")

    def test_p1_ci_4_transient_error_preserves_cache_and_uses_short_backoff(self) -> None:
        self.assertGreaterEqual(upgrade_notifier.ERROR_BACKOFF_TTL_SECONDS, 900)
        self.assertLessEqual(upgrade_notifier.ERROR_BACKOFF_TTL_SECONDS, 3600)

        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            checked_at=time.time() - 90000,
            installed_version=upgrade_mod.__version__,
            latest_version="9.9.9",
            channel="stable",
            update_available=True,
            tag="v9.9.9",
        )
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("dns timeout")):
            notice = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, force=False
            )
        self.assertIsNotNone(notice)
        self.assertEqual(notice["latest_version"], "9.9.9")
        self.assertTrue(notice["update_available"])

        raw = json.loads((self.state_dir / "update_check.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["latest_version"], "9.9.9")
        self.assertEqual(raw["tag"], "v9.9.9")
        self.assertTrue(raw["update_available"])
        self.assertIn("dns timeout", raw["error"])

        # Within 1800s backoff TTL, network is skipped
        with patch("urllib.request.urlopen", side_effect=AssertionError("backoff should skip network")):
            cached = upgrade_notifier.check_for_update_cached(state_dir=self.state_dir, allow_network=True)
        self.assertIsNotNone(cached)

        # Past 1800s backoff TTL (well under 86400s), network is retried
        raw["checked_at"] = time.time() - (upgrade_notifier.ERROR_BACKOFF_TTL_SECONDS + 30)
        (self.state_dir / "update_check.json").write_text(json.dumps(raw), encoding="utf-8")
        releases = [{"tag_name": "v10.0.0", "prerelease": False, "draft": False}]
        fake_resp = MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False
        fake_resp.read.return_value = json.dumps(releases).encode("utf-8")
        with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
            refreshed = upgrade_notifier.check_for_update_cached(state_dir=self.state_dir, allow_network=True)
        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(refreshed["latest_version"], "10.0.0")

    def test_p2_ci_1_systemd_broken_symlinks_and_return_codes(self) -> None:
        sdir = self.root / "systemd" / "user"
        sdir.mkdir(parents=True)
        timer = sdir / upgrade_systemd.TIMER_NAME
        service = sdir / upgrade_systemd.SERVICE_NAME
        timer.symlink_to(self.root / "missing.timer")
        service.symlink_to(self.root / "missing.service")

        with patch("shutil.which", return_value="/usr/bin/systemctl"):
            with patch("sys.stdout", new_callable=io.StringIO) as out_st:
                rc_st = upgrade_systemd.manage_upgrade_service("status", systemd_dir=sdir, json_output=True)
            self.assertEqual(rc_st, 1)
            self.assertEqual(json.loads(out_st.getvalue())["status"], "broken_symlink")

            with patch("sys.stdout", new_callable=io.StringIO):
                rc_start = upgrade_systemd.manage_upgrade_service("start", systemd_dir=sdir, json_output=True)
            self.assertEqual(rc_start, 1)

            # daemon-reload failure surfaces non-zero exit code
            def fail_reload(cmd, *args, **kwargs):
                if "daemon-reload" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Failed to connect to bus")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with patch("subprocess.run", side_effect=fail_reload), \
                 patch("sys.stderr", new_callable=io.StringIO):
                rc_fail = upgrade_systemd.manage_upgrade_service("uninstall", systemd_dir=sdir, json_output=False)
            self.assertEqual(rc_fail, 1)
            # Broken symlinks were still unlinked before daemon-reload
            self.assertFalse(timer.is_symlink())
            self.assertFalse(service.is_symlink())

            # Non-zero stop with empty stderr also surfaces failure
            with patch("subprocess.run", return_value=subprocess.CompletedProcess(["systemctl"], 1, stdout="", stderr="")), \
                 patch("sys.stderr", new_callable=io.StringIO) as err_buf:
                rc_empty = upgrade_systemd.manage_upgrade_service("uninstall", systemd_dir=sdir, json_output=False)
            self.assertEqual(rc_empty, 1)
            self.assertIn("exit 1", err_buf.getvalue())

    def test_p2_ci_6_explicit_warning_logging_on_delivery_and_installer_errors(self) -> None:
        fake_agyis = self.root / "agyis_bin"
        fake_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_agyis.chmod(0o755)

        with patch("subprocess.run", return_value=subprocess.CompletedProcess([str(fake_agyis)], 0, stdout="{bad json", stderr="")), \
             patch("harness.runtime.doctor.run_doctor", return_value={"summary": {"ok": 1, "missing": 0, "outdated": 0}}):
            with self.assertLogs("harness.delivery.upgrade", level="WARNING") as logs_doc:
                doc = upgrade_mod._run_post_upgrade_doctor(str(fake_agyis))
            self.assertEqual(doc["exit_code"], 0)
            self.assertTrue(any("doctor --json" in m for m in logs_doc.output))

        with patch("harness.delivery.upgrade.record_upgrade_event", side_effect=OSError("disk full")):
            with self.assertLogs("harness.delivery.upgrade", level="WARNING") as logs_hist:
                upgrade_mod._record_upgrade_history_from_result(
                    {"status": "upgraded", "success": True, "mode": "release"}, state_dir=self.state_dir
                )
            self.assertTrue(any("disk full" in m for m in logs_hist.output))

        installer = PluginInstaller(source_dir=self.root, config_dir=self.cfg_dir)
        (self.cfg_dir / "config.json").write_text("{bad json", encoding="utf-8")
        with self.assertLogs("harness.delivery.installer", level="WARNING") as logs_en:
            installer._enable_in_config()
        self.assertTrue(any("Failed to enable plugin" in m for m in logs_en.output))

        with self.assertLogs("harness.delivery.installer", level="WARNING") as logs_rm:
            installer._remove_from_config()
        self.assertTrue(any("Failed to remove plugin" in m for m in logs_rm.output))

        # manage_upgrade_service dispatches to launchd only when systemd_dir is None
        with (
            patch("harness.delivery.upgrade_systemd.shutil.which", return_value=None),
            patch("harness.utils.launchd.is_launchd_available", return_value=True),
            patch("harness.utils.launchd_services.manage_upgrade_launchd_service", return_value=0) as mock_ld,
        ):
            self.assertEqual(upgrade_systemd.manage_upgrade_service("status", systemd_dir=None), 0)
            mock_ld.assert_called_once()
            mock_ld.reset_mock()
            with patch("sys.stderr", new_callable=io.StringIO):
                rc_custom = upgrade_systemd.manage_upgrade_service("status", systemd_dir=self.root / "sd")
            self.assertNotEqual(rc_custom, 0)
            mock_ld.assert_not_called()

    def test_p2_ci_8_https_url_guard_and_release_yml_prerelease_regex(self) -> None:
        bad_sums = {
            "tag_name": "v2.0.1",
            "assets": [
                {"name": "agyis_harness-2.0.1-py3-none-any.whl", "browser_download_url": "https://example.test/a.whl"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "http://example.test/SHA256SUMS.txt"},
            ],
        }
        with patch("urllib.request.urlopen", side_effect=AssertionError("must not fetch non-HTTPS")):
            with self.assertRaises(RuntimeError) as ctx1:
                upgrade_release.download_and_verify_wheel(bad_sums, self.root)
        self.assertIn("non-HTTPS", str(ctx1.exception))

        bad_whl = {
            "tag_name": "v2.0.1",
            "assets": [
                {"name": "agyis_harness-2.0.1-py3-none-any.whl", "browser_download_url": "file:///tmp/evil.whl"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.test/SHA256SUMS.txt"},
            ],
        }
        fake_sums = hashlib.sha256(b"x").hexdigest() + "  agyis_harness-2.0.1-py3-none-any.whl\n"
        with patch("harness.delivery.upgrade_release._github_get_bytes", return_value=fake_sums.encode("utf-8")):
            with self.assertRaises(RuntimeError) as ctx2:
                upgrade_release.download_and_verify_wheel(bad_whl, self.root)
        self.assertIn("non-HTTPS", str(ctx2.exception))

        wf_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
        wf_text = wf_path.read_text(encoding="utf-8")
        m = re.search(r'\[\[ "\$TAG" =~ (\^[^\s]+) \]\]', wf_text)
        self.assertIsNotNone(m, "Anchored prerelease regex missing from release.yml")
        pattern = re.compile(m.group(1))
        self.assertIsNone(pattern.match("v2.0.1"))
        self.assertIsNone(pattern.match("v2.0.1+src1"))
        self.assertIsNone(pattern.match("v2.0.1+devbuild"))
        for pre_tag in ("v2.0.1-rc0", "v2.0.1rc1", "v2.0.1-alpha.1", "v2.0.1-beta2", "v2.0.1-dev0"):
            self.assertIsNotNone(pattern.match(pre_tag), f"Expected prerelease match for {pre_tag}")


if __name__ == "__main__":
    unittest.main()
