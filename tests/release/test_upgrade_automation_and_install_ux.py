#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for Phase 4: Auto-Upgrade Automation & `install --symlink` UX Polish.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.error

from harness import __version__
from harness.cli import build_parser, main
from harness.commands.install import cmd_install
from harness.commands.status import _print_telemetry_summary, cmd_status
from harness.commands.test import _delegate_to_cwd_checkout, cmd_test
from harness.commands.upgrade import cmd_upgrade
from harness.delivery import constants as delivery_constants
from harness.delivery import upgrade as upgrade_mod
from harness.delivery import upgrade_history, upgrade_notifier, upgrade_systemd
from harness.delivery.installer import DeliveryMode, PluginInstaller
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.session_start_hook import _build_update_notice_step, evaluate_session_start
from harness.runtime.doctor import DEFAULT_MATRIX, run_doctor
from harness.runtime.doctor_report import _render_services_and_toolchains, print_cli_report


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
        # Under unittest, allow_network=None must never hit urllib.request.urlopen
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

        # Within 24h TTL, subsequent call uses disk cache without network
        with patch("urllib.request.urlopen", side_effect=AssertionError("cache hit should skip network")):
            cached = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, channel="stable"
            )
            self.assertIsNotNone(cached)
            self.assertEqual(cached["latest_version"], "9.9.9")

        # Network error preserves prior cached update notice and applies short error backoff TTL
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

        # Cold-cache network error returns None and records error with short backoff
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

        # Rollback event on top should be skipped by get_latest_rollback_target
        upgrade_history.record_upgrade_event(
            {"action": "rollback", "mode": "release", "from_version": "2.0.0", "to_version": "1.0.14"},
            state_dir=self.state_dir,
        )
        target = upgrade_history.get_latest_rollback_target(state_dir=self.state_dir)
        self.assertIsNotNone(target)
        self.assertEqual(target["from_version"], "1.0.14")

    def test_auto_mode_skips_active_session_and_dirty_checkout(self) -> None:
        # Excluded files do not trigger active session
        (self.state_dir / "update_check.json").write_text("{}", encoding="utf-8")
        (self.state_dir / "upgrade_history.json").write_text("[]", encoding="utf-8")
        (self.state_dir / ".update_notified_cid1.json").write_text("{}", encoding="utf-8")
        self.assertIsNone(upgrade_mod.detect_recent_session_activity(state_dir=self.state_dir))

        # Active verification file triggers skip
        (self.state_dir / "verification_state_abc.json").write_text("{}", encoding="utf-8")
        res_active = upgrade_mod.run_upgrade(auto=True, state_dir=self.state_dir)
        self.assertTrue(res_active["success"])
        self.assertEqual(res_active["status"], "skipped_active_session")

        # Remove active file; test dirty dev_symlink checkout skip in auto mode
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
        plugin_link.symlink_to(checkout)

        res_dirty = upgrade_mod.run_upgrade(auto=True, state_dir=self.state_dir, plugin_dir=plugin_link)
        self.assertTrue(res_dirty["success"])
        self.assertEqual(res_dirty["status"], "skipped_dirty")

    def test_rollback_release_and_dev_symlink(self) -> None:
        # 0. Parser flags and cmd_upgrade dispatch for --service / --auto / --rollback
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

        # 1. Empty history returns clean failure
        empty_res = upgrade_mod.rollback_upgrade(state_dir=self.state_dir)
        self.assertFalse(empty_res["success"])
        self.assertEqual(empty_res["status"], "no_rollback_target")

        # 2. Release rollback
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

        # 3. Dev symlink rollback in temp git repo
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
        # 0. _print_telemetry_summary covers db_present True/False and sessions_count present/absent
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

            # _render_services_and_toolchains covers harness_update INFO vs OK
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

        # 1. status --json & terminal Update: row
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

        # 2. doctor harness_update is INFO (never WARNING/OUTDATED/MISSING)
        audit = run_doctor(DEFAULT_MATRIX, workspace_root=self.root)
        self.assertEqual(audit["harness_update"]["status"], "INFO")
        doc_out = io.StringIO()
        with patch("sys.stdout", doc_out):
            print_cli_report(audit)
        self.assertIn("Harness Update:", doc_out.getvalue())

        # 3. SessionStart & PreInvocation one-shot UI-only notice (0 model tokens) + child suppression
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
        # Second invocation on same CID is suppressed by marker
        root_res_2 = evaluate_pre_invocation(
            {"conversationId": "cid-root", "prompt": "continue"},
            workspace_dir=self.root,
        )
        self.assertFalse(any("Agyis Update Available" in str(s) for s in root_res_2["injectSteps"]))

    def test_install_symlink_source_dir_and_cwd_autodetect(self) -> None:
        # 0. Parser --source-dir + test.py AGYIS_NO_UPDATE_CHECK default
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

        # Non-agyis directories return False for is_agyis_source_checkout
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

        # Packaged wheel rejection message mentions --source-dir, use --copy, and agyis upgrade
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

        # Invalid --source-dir fails cleanly (JSON + terminal)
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

        # Valid --source-dir succeeds from packaged wheel context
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

        # Auto-detect CWD checkout when --source-dir is omitted under packaged wheel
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

        # Platform guard: cmd_install invokes try_restart_service on darwin and skips it on win32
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
