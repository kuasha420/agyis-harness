# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for workspace readiness preflight, pnpm v10 engine probe, and rules --lint."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.delivery.onboard_report import collect_onboard_diagnostics
from harness.delivery.surfaces import lint_rule_echo
from harness.runtime.engine_checks import _probe_cli_version, check_package_engines
from harness.runtime.hygiene_checks import check_workspace_readiness


class TestWorkspaceReadinessAndLint(unittest.TestCase):
    """Covers readiness preflight, pnpm v10 workspace probe fallback, and consumer rules --lint."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_readiness_missing_node_modules_and_stale_husky_hook(self) -> None:
        ws = self.root / "node-repo"
        hooks = ws / ".git" / "hooks"
        hooks.mkdir(parents=True)
        (ws / "package.json").write_text(
            json.dumps({"name": "app", "dependencies": {"react": "^19.0.0"}, "packageManager": "pnpm@10.0.0"}),
            encoding="utf-8",
        )
        (ws / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
        (hooks / "pre-commit.sample").write_text("# husky.sh ignored sample\n", encoding="utf-8")
        (hooks / "pre-commit").write_text('#!/bin/sh\n. "$(dirname "$0")/husky.sh"\n', encoding="utf-8")

        res = check_workspace_readiness(ws, git_root=ws)
        self.assertEqual(res["status"], "WARNING")
        by_code = {w["code"]: w for w in res["warnings"]}
        self.assertIn("MISSING_NODE_MODULES", by_code)
        self.assertIn("pnpm install", by_code["MISSING_NODE_MODULES"]["remediation"])
        self.assertIn("STALE_HUSKY_V4_HOOK", by_code)
        self.assertIn("pnpm install", by_code["STALE_HUSKY_V4_HOOK"]["remediation"])
        self.assertIn("--no-verify", by_code["STALE_HUSKY_V4_HOOK"]["remediation"])

        (ws / "node_modules" / "husky").mkdir(parents=True)
        ok_res = check_workspace_readiness(ws, git_root=ws)
        self.assertEqual(ok_res["status"], "OK")
        self.assertEqual(ok_res["warnings"], [])

    def test_readiness_missing_python_env_lockfile_and_src_pkg(self) -> None:
        ws_lock = self.root / "py-lock"
        ws_lock.mkdir()
        (ws_lock / "pyproject.toml").write_text('[project]\nname = "demo-pkg"\nversion = "0.1.0"\n', encoding="utf-8")
        (ws_lock / "uv.lock").write_text("version = 1\n", encoding="utf-8")

        res = check_workspace_readiness(ws_lock)
        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["warnings"][0]["code"], "MISSING_PYTHON_ENV")
        self.assertIn("uv sync", res["warnings"][0]["remediation"])

        (ws_lock / ".venv").mkdir()
        self.assertEqual(check_workspace_readiness(ws_lock)["status"], "OK")

        ws_src = self.root / "py-src"
        (ws_src / "src" / "uninstalled_demo_pkg").mkdir(parents=True)
        (ws_src / "src" / "uninstalled_demo_pkg" / "__init__.py").write_text("", encoding="utf-8")
        (ws_src / "pyproject.toml").write_text('[project]\nname = "uninstalled-demo-pkg"\nversion = "0.1.0"\n', encoding="utf-8")
        res_src = check_workspace_readiness(ws_src)
        self.assertEqual(res_src["status"], "WARNING")
        self.assertEqual(res_src["warnings"][0]["code"], "MISSING_PYTHON_ENV")

    def test_collect_diagnostics_wires_readiness_for_subproject(self) -> None:
        repo = self.root / "mono"
        sub = repo / "packages" / "web"
        (repo / ".git" / "hooks").mkdir(parents=True)
        (repo / ".git" / "hooks" / "pre-commit").write_text(". husky.sh\n", encoding="utf-8")
        sub.mkdir(parents=True)
        (sub / "package.json").write_text(json.dumps({"name": "web", "devDependencies": {"vitest": "^2.0.0"}}), encoding="utf-8")

        with patch("harness.delivery.onboard_report._probe_systemd_summary", return_value={"available": False, "version": None}):
            diag = collect_onboard_diagnostics(repo, subproject="packages/web", include_doctor=False)
        codes = {w["code"] for w in diag["readiness_warnings"]}
        self.assertIn("MISSING_NODE_MODULES", codes)
        self.assertIn("STALE_HUSKY_V4_HOOK", codes)
        self.assertEqual(diag["readiness"]["status"], "WARNING")

        from harness.commands.onboard_gates import collect_onboard_readiness_warnings

        gate_warnings = collect_onboard_readiness_warnings(
            {"status": "OK"}, None, None, None, subproject_path=sub, git_root=repo,
        )
        self.assertTrue(any("MISSING_NODE_MODULES" in w for w in gate_warnings))
        self.assertTrue(any("STALE_HUSKY_V4_HOOK" in w for w in gate_warnings))

    def test_pnpm_v10_workspace_failure_retries_in_isolated_tmpdir(self) -> None:
        ws = self.root / "pnpm-v10-ws"
        ws.mkdir()
        (ws / "package.json").write_text(
            json.dumps({"name": "ws-app", "engines": {"pnpm": ">=10.0.0"}, "packageManager": "pnpm@10.0.0"}),
            encoding="utf-8",
        )
        (ws / "pnpm-workspace.yaml").write_text("ignoredBuiltDependencies:\n  - esbuild\n", encoding="utf-8")
        pnpm_err = "ERR_PNPM_INVALID_WORKSPACE_CONFIGURATION  pnpm-workspace.yaml missing packages"

        def mock_run(cmd, *args, **kwargs):
            cwd = kwargs.get("cwd")
            if str(cmd[0]).endswith("pnpm"):
                if cwd == str(ws):
                    return MagicMock(returncode=1, stdout="", stderr=pnpm_err)
                return MagicMock(returncode=0, stdout="10.6.5\n", stderr="")
            return MagicMock(returncode=1, stdout="", stderr="")

        with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("subprocess.run", side_effect=mock_run):
            binary, ver = _probe_cli_version("pnpm", workspace_root=ws)
            res = check_package_engines(ws)

        self.assertEqual(binary, "/usr/bin/pnpm")
        self.assertEqual(ver, "10.6.5")
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["fix_hints"], [])
        self.assertEqual(res["checks"][0]["installed"], "10.6.5")
        self.assertEqual(res["checks"][0]["probe_stderr"], pnpm_err)
        self.assertEqual(len(res["workspace_warnings"]), 1)
        self.assertIn("ERR_PNPM_INVALID_WORKSPACE_CONFIGURATION", res["workspace_warnings"][0])
        self.assertIn("pnpm-workspace.yaml", res["details"])

    def test_pnpm_failure_in_both_workspace_and_tmpdir_captures_stderr(self) -> None:
        ws = self.root / "pnpm-broken"
        ws.mkdir()
        (ws / "package.json").write_text(json.dumps({"name": "broken", "engines": {"pnpm": ">=10.0.0"}}), encoding="utf-8")

        with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="fatal binary error")):
            res = check_package_engines(ws)

        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["checks"][0]["probe_stderr"], "fatal binary error")
        self.assertIn("fatal binary error", res["checks"][0]["message"])

    def test_lint_rule_echo_scans_consumer_workspace_rules_and_agents_md(self) -> None:
        ws = self.root / "consumer-ws"
        (ws / ".agents" / "rules").mkdir(parents=True)
        (ws / "rules").mkdir(parents=True)
        (ws / ".agents" / "rules" / "AGENTS.md").write_text("Empirical Verification & Clean-Room Testing\n", encoding="utf-8")
        (ws / "rules" / "extra.md").write_text("Epistemic Honesty & Observed Evidence\n", encoding="utf-8")
        (ws / "AGENTS.md").write_text("Surgical Contiguous Edits Invariant (99.9% Tool Success)\n", encoding="utf-8")

        res = lint_rule_echo(ws)
        self.assertFalse(res["clean"])
        self.assertEqual(res["files_scanned"], 3)
        self.assertEqual(len(res["echoes"]), 3)

        # Clean regular files and ignored symlinked root AGENTS.md
        clean_ws = self.root / "clean-consumer"
        (clean_ws / ".agents" / "rules").mkdir(parents=True)
        (clean_ws / ".agents" / "rules" / "AGENTS.md").write_text("# Project Specific Rules\n", encoding="utf-8")
        target_md = self.root / "external.md"
        target_md.write_text("Empirical Verification & Clean-Room Testing\n", encoding="utf-8")
        (clean_ws / "AGENTS.md").symlink_to(target_md)

        clean_res = lint_rule_echo(clean_ws)
        self.assertTrue(clean_res["clean"])
        self.assertEqual(clean_res["files_scanned"], 1)

    def test_readiness_hoisted_monorepo_subproject_and_permission_error(self) -> None:
        repo = self.root / "hoisted-mono"
        web_sub = repo / "packages" / "web"
        api_sub = repo / "services" / "api"
        (repo / ".git" / "hooks").mkdir(parents=True)
        (repo / "node_modules").mkdir()
        (repo / ".venv").mkdir()
        web_sub.mkdir(parents=True)
        (web_sub / "package.json").write_text(
            json.dumps({"name": "web", "dependencies": {"react": "^19.0.0"}}),
            encoding="utf-8",
        )
        api_sub.mkdir(parents=True)
        (api_sub / "pyproject.toml").write_text('[project]\nname = "api"\nversion = "0.1.0"\n', encoding="utf-8")
        (api_sub / "uv.lock").write_text("version = 1\n", encoding="utf-8")

        web_res = check_workspace_readiness(web_sub, git_root=repo)
        self.assertEqual(web_res["status"], "OK")
        self.assertEqual(web_res["warnings"], [])

        api_res = check_workspace_readiness(api_sub, git_root=repo)
        self.assertEqual(api_res["status"], "OK")
        self.assertEqual(api_res["warnings"], [])

        # Unreadable .git/hooks directory must not crash with PermissionError
        with patch.object(Path, "iterdir", side_effect=PermissionError("permission denied")):
            perm_res = check_workspace_readiness(web_sub, git_root=repo)
        self.assertEqual(perm_res["status"], "OK")


if __name__ == "__main__":
    unittest.main()
