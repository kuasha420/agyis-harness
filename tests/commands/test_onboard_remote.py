# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for `harness.commands.onboard_remote` Turn-0 frontmatter budget & toolchains."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.commands.onboard_gates import run_onboard_verification
from harness.commands.onboard_remote import (
    CLOUD_RULES_BUDGET_BYTES,
    audit_cloud_rules_and_skills,
    build_environment_json,
    build_surface_4b_hooks_json,
    detect_project_toolchains,
    run_onboard_remote,
)
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestOnboardRemoteFrontmatterBudgetAndToolchains(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_audit_counts_full_rules_plus_skill_frontmatter_and_reports_skill_body_bytes(self) -> None:
        ws = self.root / "repo"
        (ws / ".agents" / "rules").mkdir(parents=True)
        (ws / ".agents" / "skills" / "large-skill").mkdir(parents=True)
        (ws / ".agents" / "skills" / "no-fm-skill").mkdir(parents=True)

        rule_text = "# Always-on rule\nKeep tests deterministic.\n"
        (ws / ".agents" / "rules" / "AGENTS.md").write_text(rule_text, encoding="utf-8", newline="\n")

        # Manual-trigger rule contributes 0 bytes to Turn-0 load
        (ws / ".agents" / "rules" / "manual.md").write_text(
            "---\ntrigger: manual\n---\n" + ("M" * 40000),
            encoding="utf-8",
            newline="\n",
        )

        # Skill with small frontmatter and huge body (>30 KiB) MUST stay under 24 KiB Turn-0 budget!
        fm_block = "---\nname: large-skill\ndescription: Small Turn-0 summary\n---\n"
        body_block = "# Detailed Instructions\n" + ("B" * 35000)
        (ws / ".agents" / "skills" / "large-skill" / "SKILL.md").write_text(
            fm_block + body_block, encoding="utf-8", newline="\n"
        )

        # Skill without YAML frontmatter caps Turn-0 footprint at 512 bytes (matching prefix_audit.py)
        (ws / ".agents" / "skills" / "no-fm-skill" / "SKILL.md").write_text("Z" * 5000, encoding="utf-8")

        audit = audit_cloud_rules_and_skills(ws)
        self.assertTrue(audit["within_budget"])
        self.assertTrue(audit["cloud_safe"])
        self.assertEqual(audit["rules_bytes"], len(rule_text.encode("utf-8")))
        self.assertEqual(audit["skill_frontmatter_bytes"], len(fm_block.encode("utf-8")) + 512)
        self.assertEqual(audit["total_bytes"], audit["rules_bytes"] + audit["skill_frontmatter_bytes"])
        self.assertGreater(audit["total_skill_body_bytes"], CLOUD_RULES_BUDGET_BYTES)
        self.assertEqual(audit["warnings"], [])

    def test_scripts_only_package_json_guards_npm_install_while_deps_package_runs_npm(self) -> None:
        ws_scripts = self.root / "scripts_only"
        ws_scripts.mkdir()
        (ws_scripts / "pyproject.toml").write_text("[project]\nname='py-only'\n", encoding="utf-8")
        (ws_scripts / "package.json").write_text(
            json.dumps({"name": "py-only", "scripts": {"test": "python3 -m unittest"}}),
            encoding="utf-8",
        )
        tc = detect_project_toolchains(ws_scripts)
        self.assertEqual(tc, ["python", "node"])
        env_scripts = build_environment_json(ws_scripts, toolchains=tc, bootstrap_agyis_cli=False)
        self.assertIn("if command -v npm >/dev/null 2>&1; then { npm ci || npm install; }; fi", env_scripts["install"])

        ws_deps = self.root / "real_node"
        ws_deps.mkdir()
        (ws_deps / "package.json").write_text(
            json.dumps({"name": "real-node", "dependencies": {"react": "^19.0.0"}}),
            encoding="utf-8",
        )
        env_deps = build_environment_json(ws_deps, toolchains=["node"], bootstrap_agyis_cli=False)
        self.assertEqual(env_deps["install"], "{ npm ci || npm install; }")

    def test_dry_run_writes_nothing_and_emit_4b_hooks_writes_both_manifests(self) -> None:
        ws = self.root / "dry_vs_write"
        ws.mkdir()
        (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")

        rc_dry, out_dry = run_onboard_remote(ws, emit_4b_hooks=True, dry_run=True)
        self.assertEqual(rc_dry, 0)
        self.assertTrue(out_dry["ok"])
        self.assertEqual(out_dry["written_files"], [])
        self.assertFalse((ws / ".agents" / "environment.json").exists())
        self.assertFalse((ws / ".agents" / "hooks.json").exists())

        rc_real, out_real = run_onboard_remote(ws, emit_4b_hooks=True, dry_run=False)
        self.assertEqual(rc_real, 0)
        self.assertTrue(out_real["ok"])
        self.assertEqual(len(out_real["written_files"]), 2)
        self.assertEqual(json.loads((ws / ".agents" / "hooks.json").read_text(encoding="utf-8")), build_surface_4b_hooks_json())

    def test_multibyte_utf8_frontmatter_cap_and_external_symlink_rejection(self) -> None:
        ws = self.root / "sec_repo"
        (ws / ".agents" / "skills" / "emoji-skill").mkdir(parents=True)
        (ws / ".agents" / "skills" / "inrepo-link").mkdir(parents=True)
        (ws / ".agents" / "skills" / "escape-link").mkdir(parents=True)
        (ws / "skills" / "real-skill").mkdir(parents=True)

        # Multibyte UTF-8 skill without frontmatter MUST cap Turn-0 footprint at 512 bytes (not 512 chars = 2048 bytes!)
        (ws / ".agents" / "skills" / "emoji-skill" / "SKILL.md").write_text("🚀" * 512, encoding="utf-8")

        # In-repo symlink is allowed (matches agyis-harness `.agents/skills/* -> ../../skills/*`)
        inrepo_target = ws / "skills" / "real-skill" / "SKILL.md"
        inrepo_fm = "---\nname: real-skill\ndescription: Safe in-repo symlink\n---\n"
        inrepo_target.write_text(inrepo_fm + "Body\n", encoding="utf-8", newline="\n")
        symlink_or_skip(self, ws / ".agents" / "skills" / "inrepo-link" / "SKILL.md", inrepo_target)

        # Symlink escaping workspace_root MUST be skipped (never read!) and flagged as warning
        outside = self.root / "outside_secret.md"
        outside.write_text("Leaked path: /home/victim/secret\n" + ("S" * 30000), encoding="utf-8")
        symlink_or_skip(self, ws / ".agents" / "skills" / "escape-link" / "SKILL.md", outside)

        audit = audit_cloud_rules_and_skills(ws)
        self.assertEqual(audit["skill_frontmatter_bytes"], 512 + len(inrepo_fm.encode("utf-8")))
        self.assertEqual(audit["hardcoded_paths"], [])  # Outside symlink was never read!
        self.assertEqual(len(audit["external_symlinks"]), 1)
        self.assertEqual(audit["external_symlinks"][0]["path"], ".agents/skills/escape-link/SKILL.md")
        self.assertFalse(audit["cloud_safe"])
        self.assertTrue(any("outside workspace root" in w for w in audit["warnings"]))

    def test_onboard_verification_resolves_npm_cmd_on_win32(self) -> None:
        ws = self.root / "js_win32"
        ws.mkdir()
        (ws / "package.json").write_text(
            json.dumps({"name": "js-win32", "scripts": {"test": "node --test"}}),
            encoding="utf-8",
        )
        bin_dir = self.root / "fake_bin"
        bin_dir.mkdir()
        stub_name = "npm.cmd" if os.name == "nt" else "npm"
        npm_stub = bin_dir / stub_name
        npm_stub.write_text(
            "@echo off\r\nexit /b 0\r\n" if os.name == "nt" else "#!/bin/sh\nexit 0\n",
            encoding="utf-8",
        )
        if os.name != "nt":
            npm_stub.chmod(0o755)
        seen_cmd: list[str] = []
        seen_shell: bool | None = None

        def _spy_run(cmd, *args, **kwargs):
            nonlocal seen_cmd, seen_shell
            seen_cmd = list(cmd)
            seen_shell = kwargs.get("shell")
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok", stderr="")

        with patch("harness.commands.onboard_gates._is_windows_platform", return_value=True), \
             patch.dict(os.environ, {"PATH": str(bin_dir), "PATHEXT": ".CMD;.BAT;.EXE"}, clear=False), \
             patch("harness.commands.onboard_gates.subprocess.run", side_effect=_spy_run):
            res = run_onboard_verification(
                ws,
                dry_run=False,
                manifest={"manifest_type": "package.json", "full_command": "npm test"},
            )
        self.assertTrue(res["passed"])
        self.assertTrue(res["ran"])
        self.assertEqual(Path(seen_cmd[0]).resolve(), npm_stub.resolve())
        self.assertEqual(seen_cmd[1:], ["test"])
        self.assertFalse(seen_shell)


if __name__ == "__main__":
    unittest.main()
