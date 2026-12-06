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
    CUA_READONLY_TOOLS,
    check_cua_display_prerequisites,
    check_cua_tooling,
    configure_cua_mcp_server,
    heal_cua_tooling,
    is_cua_mcp_configured,
    parse_cua_version,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCuaToolChecks(unittest.TestCase):
    """Tests for harness.runtime.tool_checks_cua and doctor integration."""

    def test_parse_cua_version(self) -> None:
        self.assertEqual(parse_cua_version("cua-driver 0.73.1"), (0, 73, 1))
        self.assertEqual(parse_cua_version("0.35.2"), (0, 35, 2))
        self.assertIsNone(parse_cua_version("unknown"))

    def test_fast_path_optional_missing_and_ok(self) -> None:
        with patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value=None):
            res = check_cua_tooling(cua=False)
        self.assertEqual(res["status"], "optional_missing")
        self.assertTrue(res["fast_path"])
        self.assertFalse(res["installed"])

        with (
            patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value="/home/u/.local/bin/cua-driver"),
            patch("harness.runtime.tool_checks_cua.is_cua_mcp_configured", return_value=True),
        ):
            res_ok = check_cua_tooling(cua=False)
        self.assertEqual(res_ok["status"], "ok")
        self.assertTrue(res_ok["installed"])
        self.assertTrue(res_ok["mcp_configured"])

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
            self.assertEqual(updated["mcpServers"]["cua-driver"]["args"], ["mcp"])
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
            res = configure_cua_mcp_server(cua_bin="/home/u/.local/bin/cua-driver", mcp_config_path=cfg)
            self.assertTrue(res["configured"])
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(data["mcpServers"]["cua-driver"]["env"], {"DISPLAY": ":1"})
            self.assertEqual(data["mcpServers"]["cua-driver"]["command"], "/home/u/.local/bin/cua-driver")

    def test_doctor_exits_zero_when_cua_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp_matrix = Path(tmp) / "matrix.json"
            temp_matrix.write_text(json.dumps({"tiers": {}}), encoding="utf-8")

            with (
                patch("harness.runtime.tool_checks_cua.find_cua_binary", return_value=None),
                patch("harness.runtime.tool_checks_cua.is_cua_mcp_configured", return_value=False),
                patch("harness.runtime.doctor.print_cli_report"),
                patch("harness.runtime.doctor.find_hermetic_uv_python", return_value=None),
                patch(
                    "harness.runtime.doctor.check_cli_binary",
                    return_value={"status": "OK", "agyis_status": "OK", "collision": False},
                ),
                patch("harness.runtime.doctor.check_architectural_fitness", return_value={"status": "OK", "score": 100.0}),
                patch("harness.runtime.doctor.check_database_port_conflicts", return_value={"status": "PASS"}),
                patch("harness.runtime.doctor.check_duplicate_agents", return_value={"status": "OK"}),
                patch("harness.runtime.doctor.check_duplicate_skills", return_value={"status": "OK"}),
                patch("harness.runtime.doctor.check_hooks_health", return_value={"status": "OK"}),
                patch("harness.runtime.doctor.check_node_script_hygiene", return_value={"status": "OK"}),
                patch(
                    "harness.runtime.doctor.check_package_engines",
                    return_value={"status": "SKIPPED", "checks": [], "issues": [], "fix_hints": []},
                ),
                patch("harness.runtime.doctor.check_rea_tooling", return_value={"status": "optional_missing", "fast_path": True}),
                patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK", "message": "ok"}),
            ):
                self.assertEqual(execute_doctor_cli(temp_matrix, cua=False, as_json=False), 0)
                self.assertEqual(execute_doctor_cli(temp_matrix, cua=True, as_json=False), 0)
                self.assertEqual(run_doctor(temp_matrix, cua=False)["cua_tooling"]["status"], "optional_missing")
                self.assertEqual(run_doctor(temp_matrix, cua=True)["cua_tooling"]["status"], "warning")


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


class TestCuaAntiLoopBudget(unittest.TestCase):
    """Tests for anti_loop_hook CUA observation loop budget."""

    def test_interleaved_cua_observations_allow_8_plus_and_break_consecutive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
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
