# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for v1.2.8 CUA computer-use runtime, hooks, anti-loop, and skill contracts."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.hooks.anti_loop_hook import check_anti_loop
from harness.hooks.mcp_normalizer import _split_direct_mcp_name, normalize_mcp_tool_call
from harness.runtime.doctor import execute_doctor_cli, run_doctor
from harness.runtime.tool_checks_cua import (
    CUA_EXISTING_PROFILE_GRANT_ENV_KEY,
    CUA_READONLY_TOOLS,
    CUA_WAYLAND_ENV_KEY,
    check_cua_display_prerequisites,
    check_cua_tooling,
    check_kde_kwin_capture,
    check_linux_browser_wrapper,
    configure_cua_mcp_server,
    format_cua_doctor_lines,
    get_cua_existing_profile_grant_setting,
    get_cua_mcp_args,
    get_cua_mcp_wayland_setting,
    heal_cua_tooling,
    is_cua_mcp_configured,
    is_wayland_environment,
    parse_cua_version,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestCuaToolChecks(unittest.TestCase):
    """Tests for harness.runtime.tool_checks_cua and doctor integration."""

    def test_parse_cua_version(self) -> None:
        self.assertEqual(parse_cua_version("cua-driver 0.73.1"), (0, 73, 1))
        self.assertEqual(parse_cua_version("0.35.2"), (0, 35, 2))
        self.assertIsNone(parse_cua_version("unknown"))

    def test_fast_path_optional_missing_and_ok(self) -> None:
        env_base = {"PATH": "", "HOME": "", "USERPROFILE": ""}
        with tempfile.TemporaryDirectory() as tmp:
            env_base = {"PATH": tmp, "HOME": tmp, "USERPROFILE": tmp}
            with patch.dict(os.environ, env_base):
                res = check_cua_tooling(cua=False)
            self.assertEqual(res["status"], "optional_missing")
            self.assertIs(res["fast_path"], True)
            self.assertFalse(res["installed"])

            if os.name == "nt":
                cua_bin = Path(tmp) / "cua-driver.cmd"
                cua_bin.write_text("@echo off\necho cua-driver 0.73.1\n", encoding="utf-8")
            else:
                cua_bin = Path(tmp) / "cua-driver"
                cua_bin.write_text("#!/bin/sh\necho cua-driver 0.73.1\n", encoding="utf-8")
                cua_bin.chmod(0o755)
            mcp_cfg = Path(tmp) / ".gemini" / "antigravity" / "mcp_config.json"
            mcp_cfg.parent.mkdir(parents=True, exist_ok=True)
            mcp_cfg.write_text(json.dumps({"mcpServers": {"cua-driver": {"command": str(cua_bin)}}}), encoding="utf-8")
            with patch.dict(os.environ, env_base):
                res_ok = check_cua_tooling(cua=False, mcp_config_path=mcp_cfg)
            self.assertEqual(res_ok["status"], "ok")
            self.assertIs(res_ok["installed"], True)
            self.assertIs(res_ok["mcp_configured"], True)

    def test_deep_cua_audit_versions_and_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mcp_config.json"
            cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8")
            self.assertFalse(is_cua_mcp_configured(mcp_config_path=cfg))

            # Outdated (< 0.35.2) and unconfigured -> warning
            proc_old = MagicMock(stdout="cua-driver 0.30.0\n", stderr="")
            with (
                patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/usr/local/bin/cua-driver"),
                patch("harness.runtime.tool_checks_cua.subprocess.run", return_value=proc_old),
            ):
                res_old = check_cua_tooling(cua=True, mcp_config_path=cfg)
            self.assertEqual(res_old["status"], "warning")
            self.assertFalse(res_old["version_ok"])
            self.assertFalse(res_old["mcp_configured"])

            # Heal dry_run does not mutate disk
            with patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/home/u/.local/bin/cua-driver"):
                dry = heal_cua_tooling(dry_run=True, mcp_config_path=cfg)
            self.assertTrue(dry["healed"])
            self.assertNotIn("cua-driver", json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"])

            # Real heal atomically merges preserving existing servers
            with patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/home/u/.local/bin/cua-driver"):
                real = heal_cua_tooling(dry_run=False, mcp_config_path=cfg)
            self.assertTrue(real["healed"])
            updated = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertIn("other", updated["mcpServers"])
            self.assertEqual(updated["mcpServers"]["cua-driver"]["args"], ["mcp", "--grant", "existing-profile"])
            self.assertTrue(is_cua_mcp_configured(mcp_config_path=cfg))

            # Up-to-date (>= 0.35.2) and configured -> ok
            proc_ok = MagicMock(stdout="cua-driver 0.73.1\n", stderr="")
            with (
                patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/home/u/.local/bin/cua-driver"),
                patch("harness.runtime.tool_checks_cua.subprocess.run", return_value=proc_ok),
            ):
                res_ok = check_cua_tooling(cua=True, mcp_config_path=cfg)
            self.assertEqual(res_ok["status"], "ok")
            self.assertTrue(res_ok["version_ok"])
            self.assertTrue(res_ok["mcp_configured"])

    def test_display_prerequisites_all_platforms(self) -> None:
        with patch.dict(os.environ, {"DISPLAY": ":0", "WAYLAND_DISPLAY": ""}, clear=False):
            lin = check_cua_display_prerequisites("linux")
            self.assertTrue(lin["ready"])
        mac = check_cua_display_prerequisites("darwin")
        self.assertEqual(mac["os"], "darwin")
        self.assertTrue(any("permissions grant" in h for h in mac["hints"]))
        win = check_cua_display_prerequisites("windows")
        self.assertEqual(win["os"], "windows")
        self.assertTrue(any("autostart kick" in h for h in win["hints"]))

    def test_configure_cua_preserves_env_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mcp_config.json"
            cfg.write_text(
                json.dumps({"mcpServers": {"cua-driver": {"command": "/old/cua", "env": {"DISPLAY": ":1"}}}}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": ""}, clear=False):
                res = configure_cua_mcp_server(cua_bin="/home/u/.local/bin/cua-driver", mcp_config_path=cfg)
            self.assertTrue(res["configured"])
            self.assertFalse(res["wayland_enabled"])
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(data["mcpServers"]["cua-driver"]["env"], {"DISPLAY": ":1"})
            self.assertEqual(data["mcpServers"]["cua-driver"]["command"], "/home/u/.local/bin/cua-driver")

    def test_is_wayland_environment_platforms(self) -> None:
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": ""}, clear=False):
            self.assertTrue(is_wayland_environment("linux"))
            self.assertFalse(is_wayland_environment("darwin"))
            self.assertFalse(is_wayland_environment("windows"))
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "", "WAYLAND_DISPLAY": "wayland-0"}, clear=False):
            self.assertTrue(is_wayland_environment("linux"))
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": ""}, clear=False):
            self.assertFalse(is_wayland_environment("linux"))

    def test_configure_cua_wayland_auto_inject_and_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mcp_config.json"
            cfg.write_text(
                json.dumps({"mcpServers": {"cua-driver": {"command": "/old/cua", "env": {"FOO": "bar"}}}}),
                encoding="utf-8",
            )
            with (
                patch("harness.runtime.tool_checks_cua.platform.system", return_value="Linux"),
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, clear=False),
            ):
                res = configure_cua_mcp_server(cua_bin="/home/u/.local/bin/cua-driver", mcp_config_path=cfg)
            self.assertTrue(res["configured"])
            self.assertTrue(res["wayland_enabled"])
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(data["mcpServers"]["cua-driver"]["env"], {"FOO": "bar", CUA_WAYLAND_ENV_KEY: "1"})
            self.assertEqual(get_cua_mcp_wayland_setting(mcp_config_path=cfg), "1")

            # Explicit opt-out ("0") must be preserved
            cfg_optout = Path(tmp) / "mcp_optout.json"
            cfg_optout.write_text(
                json.dumps({"mcpServers": {"cua-driver": {"command": "/old/cua", "env": {CUA_WAYLAND_ENV_KEY: "0"}}}}),
                encoding="utf-8",
            )
            with (
                patch("harness.runtime.tool_checks_cua.platform.system", return_value="Linux"),
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, clear=False),
            ):
                res_optout = configure_cua_mcp_server(cua_bin="/home/u/.local/bin/cua-driver", mcp_config_path=cfg_optout)
            self.assertFalse(res_optout["wayland_enabled"])
            self.assertEqual(get_cua_mcp_wayland_setting(mcp_config_path=cfg_optout), "0")

    def test_check_cua_tooling_wayland_warn_heal_and_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mcp_config.json"
            cfg.write_text(
                json.dumps({"mcpServers": {"cua-driver": {"command": "/home/u/.local/bin/cua-driver", "args": ["mcp"]}}}),
                encoding="utf-8",
            )
            proc_ok = MagicMock(stdout="cua-driver 0.73.1\n", stderr="")
            with (
                patch("harness.runtime.tool_checks_cua.platform.system", return_value="Linux"),
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, clear=False),
                patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/home/u/.local/bin/cua-driver"),
                patch("harness.runtime.tool_checks_cua.subprocess.run", return_value=proc_ok),
            ):
                warn_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                self.assertEqual(warn_res["status"], "warning")
                self.assertTrue(warn_res["wayland_session"])
                self.assertIsNone(warn_res["wayland_env"])
                self.assertIn("CUA_DRIVER_RS_ENABLE_WAYLAND=1", warn_res["details"])

                heal_res = heal_cua_tooling(dry_run=False, mcp_config_path=cfg)
                self.assertTrue(heal_res["healed"])
                self.assertIn("CUA_DRIVER_RS_ENABLE_WAYLAND=1", heal_res["actions"][0])

                ok_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                self.assertEqual(ok_res["status"], "ok")
                self.assertEqual(ok_res["wayland_env"], "1")
                self.assertIn("Wayland: Enabled", ok_res["details"])

                # Opt-out "0" -> ok without warning
                cfg.write_text(
                    json.dumps({"mcpServers": {"cua-driver": {"command": "/home/u/.local/bin/cua-driver", "args": ["mcp", "--grant", "existing-profile"], "env": {CUA_WAYLAND_ENV_KEY: "0"}}}}),
                    encoding="utf-8",
                )
                opt_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                self.assertEqual(opt_res["status"], "ok")
                self.assertEqual(opt_res["wayland_env"], "0")
                self.assertIn("Wayland: Opted-out", opt_res["details"])

    def test_doctor_exits_zero_when_cua_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp_matrix = Path(tmp) / "matrix.json"
            temp_matrix.write_text(json.dumps({"tiers": {}}), encoding="utf-8")

            with (
                patch.dict(os.environ, {"PATH": tmp, "HOME": tmp}),
                patch("harness.runtime.doctor.print_cli_report"),
                patch("harness.runtime.doctor.check_architectural_fitness", return_value={"status": "OK", "score": 100.0}),
                patch("harness.runtime.doctor.check_database_port_conflicts", return_value={"status": "PASS"}),
                patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK", "message": "ok"}),
            ):
                self.assertEqual(execute_doctor_cli(temp_matrix, cua=False, as_json=False, workspace_root=Path(tmp)), 0)
                self.assertEqual(execute_doctor_cli(temp_matrix, cua=True, as_json=False, workspace_root=Path(tmp)), 0)
                self.assertEqual(run_doctor(temp_matrix, cua=False, workspace_root=Path(tmp))["cua_tooling"]["status"], "optional_missing")
                self.assertEqual(run_doctor(temp_matrix, cua=True, workspace_root=Path(tmp))["cua_tooling"]["status"], "warning")

    def test_configure_cua_preserves_custom_args_and_grant_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mcp_config.json"
            cfg.write_text(
                json.dumps({
                    "mcpServers": {
                        "cua-driver": {
                            "command": "/old/cua",
                            "args": ["mcp", "--text-only", "--cursor-theme", "minimal"],
                        }
                    }
                }),
                encoding="utf-8",
            )
            res = configure_cua_mcp_server(
                cua_bin="/home/u/.local/bin/cua-driver",
                mcp_config_path=cfg,
                enable_wayland=False,
            )
            self.assertTrue(res["configured"])
            self.assertTrue(res["existing_profile_granted"])
            expected_args = ["mcp", "--text-only", "--cursor-theme", "minimal", "--grant", "existing-profile"]
            self.assertEqual(res["args"], expected_args)
            self.assertEqual(get_cua_mcp_args(mcp_config_path=cfg), expected_args)
            self.assertEqual(get_cua_existing_profile_grant_setting(mcp_config_path=cfg), "granted")

            # Idempotent re-run does not duplicate --grant existing-profile
            res_again = configure_cua_mcp_server(
                cua_bin="/home/u/.local/bin/cua-driver",
                mcp_config_path=cfg,
                enable_wayland=False,
            )
            self.assertEqual(res_again["args"], expected_args)

            # --grant=existing-profile is recognized without duplicating --grant
            cfg_eq = Path(tmp) / "mcp_eq.json"
            cfg_eq.write_text(
                json.dumps({
                    "mcpServers": {
                        "cua-driver": {
                            "command": "/old/cua",
                            "args": ["mcp", "--grant=existing-profile", "--socket", "/tmp/cua.sock"],
                        }
                    }
                }),
                encoding="utf-8",
            )
            res_eq = configure_cua_mcp_server(
                cua_bin="/home/u/.local/bin/cua-driver",
                mcp_config_path=cfg_eq,
                enable_wayland=False,
            )
            self.assertTrue(res_eq["existing_profile_granted"])
            self.assertEqual(res_eq["args"], ["mcp", "--grant=existing-profile", "--socket", "/tmp/cua.sock"])
            self.assertEqual(get_cua_existing_profile_grant_setting(mcp_config_path=cfg_eq), "granted")

            # Explicit opt-out ("0") preserves args without adding --grant
            cfg_opt = Path(tmp) / "mcp_opt.json"
            cfg_opt.write_text(
                json.dumps({
                    "mcpServers": {
                        "cua-driver": {
                            "command": "/old/cua",
                            "args": ["mcp", "--text-only"],
                            "env": {CUA_EXISTING_PROFILE_GRANT_ENV_KEY: "0"},
                        }
                    }
                }),
                encoding="utf-8",
            )
            res_opt = configure_cua_mcp_server(
                cua_bin="/home/u/.local/bin/cua-driver",
                mcp_config_path=cfg_opt,
                enable_wayland=False,
            )
            self.assertFalse(res_opt["existing_profile_granted"])
            self.assertEqual(res_opt["args"], ["mcp", "--text-only"])
            self.assertEqual(get_cua_existing_profile_grant_setting(mcp_config_path=cfg_opt), "opted_out")

    def test_check_cua_tooling_grant_warn_heal_opt_out_and_legacy_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mcp_config.json"
            cfg.write_text(
                json.dumps({"mcpServers": {"cua-driver": {"command": "/home/u/.local/bin/cua-driver", "args": ["mcp"]}}}),
                encoding="utf-8",
            )
            proc_ok = MagicMock(stdout="cua-driver 0.73.1\n", stderr="")
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "", "DISPLAY": ":0"}, clear=False),
                patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/home/u/.local/bin/cua-driver"),
                patch("harness.runtime.tool_checks_cua.subprocess.run", return_value=proc_ok),
            ):
                warn_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                self.assertEqual(warn_res["status"], "warning")
                self.assertIsNone(warn_res["existing_profile_grant"])
                self.assertIn("--grant existing-profile", warn_res["details"])

                heal_res = heal_cua_tooling(dry_run=False, mcp_config_path=cfg)
                self.assertTrue(heal_res["healed"])
                self.assertIn("(--grant existing-profile)", heal_res["actions"][0])

                ok_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                self.assertEqual(ok_res["status"], "ok")
                self.assertEqual(ok_res["existing_profile_grant"], "granted")
                self.assertIn("Browser Grant: existing-profile", ok_res["details"])

                # Opt-out "0" -> ok without warning
                cfg.write_text(
                    json.dumps({
                        "mcpServers": {
                            "cua-driver": {
                                "command": "/home/u/.local/bin/cua-driver",
                                "args": ["mcp"],
                                "env": {CUA_EXISTING_PROFILE_GRANT_ENV_KEY: "0"},
                            }
                        }
                    }),
                    encoding="utf-8",
                )
                opt_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                self.assertEqual(opt_res["status"], "ok")
                self.assertEqual(opt_res["existing_profile_grant"], "opted_out")
                self.assertIn("Browser Grant: Opted-out", opt_res["details"])

            # Legacy < 0.70.0 (e.g. 0.35.2) does not warn or inject --grant existing-profile
            legacy_bin = Path(tmp) / "cua-driver-legacy"
            legacy_bin.write_text("#!/bin/sh\necho cua-driver 0.35.2\n", encoding="utf-8")
            cfg_legacy = Path(tmp) / "mcp_legacy.json"
            cfg_legacy.write_text(
                json.dumps({"mcpServers": {"cua-driver": {"command": str(legacy_bin), "args": ["mcp"]}}}),
                encoding="utf-8",
            )
            proc_legacy = MagicMock(stdout="cua-driver 0.35.2\n", stderr="")
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "", "DISPLAY": ":0"}, clear=False),
                patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value=str(legacy_bin)),
                patch("harness.runtime.tool_checks_cua.subprocess.run", return_value=proc_legacy),
            ):
                legacy_check = check_cua_tooling(cua=True, mcp_config_path=cfg_legacy)
                self.assertEqual(legacy_check["status"], "ok")
                self.assertNotIn("Browser Grant", legacy_check["details"])

                legacy_heal = heal_cua_tooling(dry_run=False, mcp_config_path=cfg_legacy)
                self.assertTrue(legacy_heal["healed"])
                self.assertNotIn("--grant", legacy_heal["actions"][0])
                self.assertEqual(get_cua_mcp_args(mcp_config_path=cfg_legacy), ["mcp"])

    def test_check_linux_browser_wrapper_and_doctor_lines(self) -> None:
        non_linux = check_linux_browser_wrapper(os_family="darwin")
        self.assertFalse(non_linux["checked"])
        self.assertFalse(non_linux["wrapper_detected"])
        self.assertEqual(non_linux["wrappers"], [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wrapper = root / "google-chrome-stable"
            wrapper.write_bytes(b"#!/bin/bash\nexec /opt/google/chrome/chrome \"$@\"\n")
            elf_bin = root / "chrome"
            elf_bin.write_bytes(b"\x7fELF\x02\x01\x01\x00")
            flags = root / "chrome-flags.conf"
            flags.write_text("--ozone-platform=wayland\n", encoding="utf-8")

            info = check_linux_browser_wrapper(
                os_family="linux",
                browser_candidates=[wrapper, root / "missing-browser"],
                direct_elf_candidates=[elf_bin, root / "missing-elf"],
                chrome_flags_path=flags,
            )
            self.assertTrue(info["checked"])
            self.assertTrue(info["wrapper_detected"])
            self.assertEqual(info["wrappers"], [str(wrapper)])
            self.assertEqual(info["direct_elf_candidates"], [str(elf_bin)])
            self.assertEqual(info["chrome_flags_conf"], str(flags))
            self.assertIn("browser_endpoint_owner_mismatch", info["hint"] or "")

            lines = format_cua_doctor_lines({
                "status": "ok",
                "details": "cua-driver 0.73.1 (/usr/bin/cua-driver) | MCP: Configured | Browser Grant: existing-profile",
                "linux_browser_wrapper": info,
            })
            self.assertEqual(len(lines), 2)
            self.assertIn("[PASS] CUA Computer-Use", lines[0])
            self.assertIn("[INFO] CUA Browser Wrapper", lines[1])
            self.assertIn(str(wrapper), lines[1])

    def test_check_kde_kwin_capture_and_doctor_lines(self) -> None:
        non_linux = check_kde_kwin_capture(os_family="darwin")
        self.assertFalse(non_linux["applicable"])
        self.assertIsNone(non_linux["hint"])

        with tempfile.TemporaryDirectory() as tmp:
            desktop_file = Path(tmp) / "ai.cua.driver.desktop"
            with patch.dict(
                os.environ,
                {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland"},
                clear=False,
            ):
                missing = check_kde_kwin_capture(os_family="linux", is_wayland=True, desktop_entry_path=desktop_file)
                self.assertTrue(missing["applicable"])
                self.assertTrue(missing["is_kde"])
                self.assertTrue(missing["is_wayland"])
                self.assertFalse(missing["desktop_entry_present"])
                self.assertIn("cua-driver kwin-capture on", missing["hint"] or "")

                lines = format_cua_doctor_lines({
                    "status": "ok",
                    "details": "cua-driver 0.73.1 (/usr/bin/cua-driver) | MCP: Configured",
                    "kde_kwin_capture": missing,
                })
                self.assertEqual(len(lines), 2)
                self.assertIn("[PASS] CUA Computer-Use", lines[0])
                self.assertIn("[INFO] CUA KWin Capture", lines[1])
                self.assertIn("cua-driver kwin-capture on", lines[1])

                desktop_file.write_text("[Desktop Entry]\nName=Cua Driver\n", encoding="utf-8")
                present = check_kde_kwin_capture(os_family="linux", is_wayland=True, desktop_entry_path=desktop_file)
                self.assertTrue(present["desktop_entry_present"])
                self.assertIsNone(present["hint"])
                lines_present = format_cua_doctor_lines({
                    "status": "ok",
                    "details": "cua-driver 0.73.1 (/usr/bin/cua-driver) | MCP: Configured",
                    "kde_kwin_capture": present,
                })
                self.assertEqual(len(lines_present), 1)

                cfg = Path(tmp) / "mcp_config.json"
                cfg.write_text(
                    json.dumps({"mcpServers": {"cua-driver": {"command": "/usr/bin/cua-driver", "args": ["mcp"]}}}),
                    encoding="utf-8",
                )
                proc_ok = MagicMock(stdout="cua-driver 0.73.1\n", stderr="")
                with (
                    patch("harness.runtime.tool_checks_cua.platform.system", return_value="Linux"),
                    patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/usr/bin/cua-driver"),
                    patch("harness.runtime.tool_checks_cua.subprocess.run", return_value=proc_ok),
                    patch("harness.runtime.tool_checks_cua.Path.home", return_value=Path(tmp)),
                ):
                    cua_res = check_cua_tooling(cua=True, mcp_config_path=cfg)
                    self.assertTrue(cua_res["kde_kwin_capture"]["applicable"])
                    self.assertTrue(any("kwin-capture" in h for h in cua_res["prerequisites"]["hints"]))


class TestCuaMcpNormalizerGuards(unittest.TestCase):
    """Tests for mcp_normalizer CUA splitting and fail-closed safety guards."""

    def test_split_direct_mcp_name_cua_driver(self) -> None:
        self.assertEqual(_split_direct_mcp_name("cua_driver_get_window_state"), ("cua-driver", "get_window_state"))
        self.assertEqual(_split_direct_mcp_name("cua-driver_click"), ("cua-driver", "click"))

    def test_readonly_allowed_during_pause_plan_and_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True, exist_ok=True)
            gate.write_text(json.dumps({"status": "paused"}), encoding="utf-8")

            with patch.dict(os.environ, {"ANTIGRAVITY_MODE": "plan", "AGYIS_ROLE": "reviewer"}, clear=False):
                for tool in ("get_window_state", "get_desktop_state", "verify_state"):
                    self.assertIn(tool, CUA_READONLY_TOOLS)
                    dec, _, rsn = normalize_mcp_tool_call(f"mcp_cua_driver_{tool}", {}, workspace_dir=ws)
                    self.assertEqual(dec, "allow", msg=f"{tool} should be allowed: {rsn}")

    def test_mutating_denied_during_pause_plan_and_readonly_roles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # 1. Pause gate blocks mutating & unknown tools
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True, exist_ok=True)
            gate.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
            for tool in ("click", "run_steps", "run_script", "unknown_future_cua_tool"):
                dec, _, rsn = normalize_mcp_tool_call(
                    "call_mcp_tool",
                    {"ServerName": "cua-driver", "ToolName": tool, "Arguments": {}},
                    workspace_dir=ws,
                )
                self.assertEqual(dec, "deny")
                self.assertIn("PAUSE GATE", rsn or "")

            gate.unlink()

            # 2. Plan mode blocks mutating tools
            with patch.dict(os.environ, {"ANTIGRAVITY_MODE": "plan"}, clear=False):
                dec, _, rsn = normalize_mcp_tool_call("mcp_cua_driver_click", {"x": 10, "y": 20}, workspace_dir=ws)
                self.assertEqual(dec, "deny")
                self.assertIn("CUA GUARD", rsn or "")

            # 3. Read-only roles block mutating tools
            for role in ("reviewer", "planner", "coordinator", "investigator"):
                with patch.dict(os.environ, {"AGYIS_ROLE": role}, clear=False):
                    dec, _, _ = normalize_mcp_tool_call("mcp_cua_driver_run_steps", {}, workspace_dir=ws)
                    self.assertEqual(dec, "deny", msg=f"role={role} should be denied")

            # 4. Builder, auditor, and unpinned interactive sessions are allowed when unpaused
            for role in ("builder", "auditor", ""):
                env = {"AGYIS_ROLE": role} if role else {}
                with patch.dict(os.environ, env, clear=False):
                    if not role:
                        os.environ.pop("AGYIS_ROLE", None)
                    dec, _, _ = normalize_mcp_tool_call("mcp_cua_driver_click", {"x": 10, "y": 20}, workspace_dir=ws)
                    self.assertEqual(dec, "allow", msg=f"role={role!r} should be allowed")

    def test_fail_closed_on_corrupt_or_nondict_pause_gate_and_plan_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            artifacts = ws / ".agents" / "artifacts"
            artifacts.mkdir(parents=True, exist_ok=True)
            gate = artifacts / "pause_gate.json"
            plan_file = artifacts / "plan_mode.json"

            # Corrupt, non-dict, and unreadable pause_gate.json fail closed
            for raw in (b"{bad json", b"[]", b"\xff\xfe"):
                gate.write_bytes(raw)
                dec, _, rsn = normalize_mcp_tool_call("mcp_cua_driver_click", {"x": 1, "y": 2}, workspace_dir=ws)
                self.assertEqual(dec, "deny", msg=f"pause_gate raw={raw!r} must fail closed")
                self.assertIn("PAUSE GATE", rsn or "")
            gate.unlink()

            # Corrupt, non-dict, and unreadable plan_mode.json fail closed
            for raw in (b"{bad json", b"[1, 2]", b"\xff\xfe"):
                plan_file.write_bytes(raw)
                dec, _, rsn = normalize_mcp_tool_call("mcp_cua_driver_click", {"x": 1, "y": 2}, workspace_dir=ws)
                self.assertEqual(dec, "deny", msg=f"plan_mode raw={raw!r} must fail closed")
                self.assertIn("CUA GUARD", rsn or "")
            plan_file.unlink()

    def test_agiyis_mode_plan_blocks_and_psl_env_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, {"AGYIS_MODE": "plan"}, clear=False):
                dec, _, rsn = normalize_mcp_tool_call("mcp_cua_driver_click", {"x": 1, "y": 2}, workspace_dir=ws)
                self.assertEqual(dec, "deny")
                self.assertIn("CUA GUARD", rsn or "")

            clean_env = {"AGYIS_MODE": "plan", "AGYIS_ROLE": "reviewer"}
            with patch.dict(os.environ, clean_env, clear=False):
                for key in ("ANTIGRAVITY_MODE", "AGY_MODE", "AGYIS_MODE", "AGYIS_ROLE", "AGYIS_AGENT_ROLE"):
                    os.environ.pop(key, None)
                dec, _, _ = normalize_mcp_tool_call("mcp_cua_driver_click", {"x": 1, "y": 2}, workspace_dir=ws)
                self.assertEqual(dec, "allow")


class TestCuaAntiLoopBudget(unittest.TestCase):
    """Tests for anti_loop_hook CUA observation loop budget."""

    def test_interleaved_cua_observations_allow_8_plus_and_break_consecutive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                {
                    "ANTIGRAVITY_APP_DATA_DIR": str(tmp),
                    "ANTIGRAVITY_BRAIN_DIR": str(Path(tmp) / "brain"),
                },
                clear=False,
            ):
                sd = Path(tmp)
                # 10 interleaved calls of get_window_state + click/verify_state should all be allowed
                for i in range(10):
                    res_obs = check_anti_loop(
                        "mcp_cua_driver_get_window_state",
                        {"app": "Calculator"},
                        conv_id="cua_test",
                        state_dir=sd,
                    )
                    self.assertEqual(res_obs["decision"], "allow", msg=f"iteration {i} denied: {res_obs}")
                    other_tool = "mcp_cua_driver_verify_state" if i % 2 == 0 else "mcp_cua_driver_get_desktop_state"
                    res_other = check_anti_loop(other_tool, {"step": i}, conv_id="cua_test", state_dir=sd)
                    self.assertEqual(res_other["decision"], "allow")

                # 4 consecutive identical observation calls must still trigger loop protection
                sd2 = Path(tmp) / "consec"
                sd2.mkdir(parents=True, exist_ok=True)
                for _ in range(3):
                    r = check_anti_loop("mcp_cua_driver_get_window_state", {"app": "Calc"}, conv_id="cua_c", state_dir=sd2)
                    self.assertEqual(r["decision"], "allow")
                r4 = check_anti_loop("mcp_cua_driver_get_window_state", {"app": "Calc"}, conv_id="cua_c", state_dir=sd2)
                self.assertEqual(r4["decision"], "deny")


class TestComputerUseOpsSkillContract(unittest.TestCase):
    """Tests for computer-use-ops skill, symlink, presets, and role references."""

    def test_skill_symlink_tokens_and_purity(self) -> None:
        skill_md = REPO_ROOT / "harness" / "skills" / "computer-use-ops" / "SKILL.md"
        symlink = REPO_ROOT / ".agents" / "skills" / "computer-use-ops"
        self.assertTrue(skill_md.is_file())
        self.assertTrue(symlink.is_symlink())
        self.assertEqual(symlink.resolve(), skill_md.parent.resolve())
        self.assertLessEqual(skill_md.stat().st_size, 24_576)

        text = skill_md.read_text(encoding="utf-8")
        self.assertIn("## Table of Contents", text)
        self.assertIn("CUA_DRIVER_RS_ENABLE_WAYLAND=1", text)
        for token in ("<agent-embed", "conversation://", "file://", "agyis status --widget", "--surface cli"):
            self.assertIn(token, text)
        for forbidden in ("./agyis test", "python3 -m harness.cli", "harness.cli "):
            self.assertNotIn(forbidden, text)

        # Verify H2 headings match ToC slugs 1:1
        toc_slugs = re.findall(r"\[[^\]]+\]\(#([^)]+)\)", text.split("## Table of Contents", 1)[1].split("---", 1)[0])
        h2_headings = [line[3:].strip() for line in text.splitlines() if line.startswith("## ") and line != "## Table of Contents"]
        expected_slugs = [re.sub(r"[^a-z0-9\- ]", "", h.lower()).replace(" ", "-") for h in h2_headings]
        self.assertEqual(toc_slugs, expected_slugs)

        auditor_md = (REPO_ROOT / "harness" / "skills" / "specialist-roles" / "references" / "auditor.md").read_text(encoding="utf-8")
        builder_md = (REPO_ROOT / "harness" / "skills" / "specialist-roles" / "references" / "builder.md").read_text(encoding="utf-8")
        self.assertIn("computer-use-ops", auditor_md)
        self.assertIn("computer-use-ops", builder_md)
