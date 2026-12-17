# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for Track 2+3 UX widget, `agyis onboard` CLI flags,
and `/onboard` skill + `GROUP_PRESETS` integration.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.commands.onboard import cmd_onboard
from harness.skills import GROUP_PRESETS, get_skill
from harness.ux import (
    build_onboard_widget_data,
    load_ux_asset,
    render_onboard_cli_fallback,
    render_onboard_widget,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_repo(repo: Path, branch: str = "main", remote_url: str | None = None) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if remote_url:
        subprocess.run(["git", "remote", "add", "origin", remote_url], cwd=repo, check=True)


def _run_cli(argv: list[str], *, env_overrides: dict[str, str] | None = None) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with (
        patch.dict(os.environ, env_overrides or {}, clear=False),
        contextlib.redirect_stdout(out_buf),
        contextlib.redirect_stderr(err_buf),
    ):
        rc = cli_main(argv, prog="agyis")
    return rc, out_buf.getvalue(), err_buf.getvalue()


class TestOnboardWidgetCliAndSkill(unittest.TestCase):
    """Validates `onboard_preflight.html`, `onboard_widget.py`, CLI flags, and `onboard` skill."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.cfg_dir = self.root / "cfg"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_onboard_preflight_template_obeys_generative_ui_rules_and_xss_escaping(self) -> None:
        html = load_ux_asset("onboard_preflight.html")
        self.assertIn(
            '<script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>',
            html,
        )
        self.assertIn('<body class="bg-transparent text-[var(--foreground)] antialiased p-0 m-0">', html)
        self.assertIn("var(--foreground)", html)
        self.assertIn("var(--card-border)", html)
        self.assertIn("var(--primary)", html)
        self.assertIn('window.addEventListener("themechange"', html)
        self.assertIn('classList.contains("light")', html)
        self.assertIn('id="onboard-data"', html)
        self.assertIn("__ONBOARD_VIEW_DATA__", html)

        lower = html.lower()
        for forbidden in (
            "100vh",
            "min-h-screen",
            "h-screen",
            "height: 100%",
            "min-height: 100%",
            "<agent-embed height=",
            ":root {",
            ":root{",
            "--vscode-",
            "--app-",
            "innerhtml",
            "outerhtml",
            "insertadjacenthtml",
            "document.write",
            "font-size: 11px",
            "font-size: 10px",
        ):
            self.assertNotIn(forbidden, lower, f"onboard_preflight.html violated constraint: {forbidden}")

        external_urls = re.findall(r'https?://[^\s"\'<>]+', html)
        self.assertEqual(
            external_urls,
            ["https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"],
        )

        evil = '</script><script>alert("xss")</script><!-- &\u2028\u2029'
        rendered = render_onboard_widget(
            {
                "mode": "report",
                "goal": {"title": evil, "line": evil},
                "workspace": {"name": "repo", "branch": "main", "stack": "python"},
                "target": {"repo": "kuasha420/agyis-harness", "visibility_badge": "Private -> OSS"},
                "shield": {"warnings": [evil]},
                "preview": evil,
            },
            artifact_dir=self.root / "artifacts",
            surface="desktop",
        )
        out_html = rendered["html"]
        self.assertNotIn('</script><script>alert("xss")', out_html)
        self.assertNotIn("\u2028", out_html)
        self.assertNotIn("\u2029", out_html)
        self.assertTrue(rendered["is_desktop"])
        self.assertIn("<agent-embed src=\"file://", rendered["embed_hint"])
        self.assertTrue(rendered["embed_hint"].endswith('onboard_preflight.html"></agent-embed>'))

    def test_onboard_widget_desktop_vs_cli_fallback(self) -> None:
        repo = self.root / "widget-repo"
        _init_repo(repo)
        (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        view = build_onboard_widget_data(
            mode="dry-run",
            workspace=repo,
            onboard_summary={
                "dry_run": True,
                "stack": "python",
                "role": "cli",
                "skills_provisioned": ["agyis-stack-python", "agyis-test-python"],
                "topology": {"current_branch": "main", "pr_target_repo": "org/widget-repo"},
                "engine_check": {"status": "OK"},
            },
        )
        desk = render_onboard_widget(view, artifact_dir=self.root / "art", surface="desktop")
        self.assertTrue(desk["is_desktop"])
        self.assertIn("<agent-embed src=\"file://", desk["embed_hint"])
        self.assertIn("](file://", desk["pill_strip"])

        cli_txt = render_onboard_cli_fallback(view, surface="cli")
        self.assertIn("Onboard Preflight", cli_txt)
        self.assertIn("skills=2", cli_txt)
        self.assertNotIn("<agent-embed", cli_txt)

        rep_view = build_onboard_widget_data(
            mode="report",
            workspace=repo,
            report={"issue_title": "Test"},
            diagnostics={"topology": {"current_branch": "feat/diag"}},
        )
        self.assertEqual(rep_view["workspace"]["branch"], "feat/diag")

    def test_cli_onboard_diagnose_report_and_widget_flags(self) -> None:
        repo = self.root / "cli-diag-repo"
        _init_repo(repo, remote_url="https://github.com/private-org/closed-app.git")
        art_dir = self.root / "art_out"
        env = {"AGYIS_CONFIG_DIR": str(self.cfg_dir), "AGYIS_CONFIG_DIR": str(self.cfg_dir)}
        real_run = subprocess.run

        def _offline_gh(cmd, *args, **kwargs):
            if cmd and Path(str(cmd[0])).name == "gh":
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
            return real_run(cmd, *args, **kwargs)

        with patch("harness.delivery.onboard_report.subprocess.run", side_effect=_offline_gh):
            # 1. --diagnose --json
            rc_diag, out_diag, _ = _run_cli(["onboard", str(repo), "--diagnose", "--json"], env_overrides=env)
            self.assertEqual(rc_diag, 0)
            diag_json = json.loads(out_diag)
            self.assertEqual(diag_json["mode"], "diagnose")
            self.assertEqual(diag_json["visibility"], "private")
            self.assertIn("doctor_checks", diag_json["diagnostics"])

            # 2. --report --mre --visibility private --json (dry-run default)
            rc_rep, out_rep, _ = _run_cli(
                ["onboard", str(repo), "--report", "--mre", "--visibility", "private", "--json"],
                env_overrides=env,
            )
            self.assertEqual(rc_rep, 0)
            rep_json = json.loads(out_rep)
            self.assertEqual(rep_json["visibility_badge"], "Private -> OSS")
            self.assertFalse(rep_json["submission"]["submitted"])
            self.assertTrue(rep_json["submission"]["dry_run"])
            self.assertNotIn("private-org/closed-app", rep_json["body"])
            self.assertIn("tempfile.TemporaryDirectory()", rep_json["mre"])

            # 3. --dry-run --widget --surface desktop --artifact-dir writes HTML cleanly
            rc_w, out_w, _ = _run_cli(
                ["onboard", str(repo), "--dry-run", "--widget", "--surface", "desktop", "--artifact-dir", str(art_dir)],
                env_overrides=env,
            )
            self.assertEqual(rc_w, 0)
            self.assertIn("<agent-embed src=\"file://", out_w)
            self.assertTrue((art_dir / "onboard_preflight.html").is_file())

    def test_cmd_onboard_submit_issue_hard_blocks_dirtyroom_and_submits_clean(self) -> None:
        repo = self.root / "submit-cli-repo"
        _init_repo(repo, remote_url="https://github.com/org/open-lib.git")
        real_run = subprocess.run
        gh_calls: list[list[str]] = []

        def _mock_gh_only(cmd, *args, **kwargs):
            if cmd and Path(str(cmd[0])).name == "gh":
                gh_calls.append(list(cmd))
                if cmd[:3] == ["gh", "issue", "create"]:
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout="https://github.com/kuasha420/agyis-harness/issues/321\n", stderr=""
                    )
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
            return real_run(cmd, *args, **kwargs)

        # Hard block on .dirtyroom/ leakage
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf), patch(
            "harness.delivery.onboard_report.subprocess.run", side_effect=_mock_gh_only
        ):
            rc_blk = cmd_onboard(
                repo,
                report=True,
                submit_issue=True,
                visibility="private",
                last_failure_trace="Crash in .dirtyroom/cache.bin",
                config_dir=self.cfg_dir,
            )
        self.assertEqual(rc_blk, 1)
        self.assertIn("dirtyroom_leakage", err_buf.getvalue())
        self.assertEqual([c for c in gh_calls if c[:3] == ["gh", "issue", "create"]], [])

        # Clean --submit-issue via CLI parser
        gh_calls.clear()
        with patch("harness.delivery.onboard_report.subprocess.run", side_effect=_mock_gh_only):
            rc_ok, out_ok, _ = _run_cli(
                [
                    "onboard",
                    str(repo),
                    "--report",
                    "--submit-issue",
                    "--visibility",
                    "oss",
                    "--target-repo",
                    "kuasha420/agyis-harness",
                    "--issue-title",
                    "chore(onboard): cli submit test",
                    "--json",
                ],
                env_overrides={"AGYIS_CONFIG_DIR": str(self.cfg_dir)},
            )
        self.assertEqual(rc_ok, 0)
        res_ok = json.loads(out_ok)
        self.assertTrue(res_ok["submission"]["submitted"])
        self.assertEqual(res_ok["submission"]["issue_url"], "https://github.com/kuasha420/agyis-harness/issues/321")
        issue_calls = [c for c in gh_calls if c[:3] == ["gh", "issue", "create"]]
        self.assertEqual(len(issue_calls), 1)
        self.assertEqual(issue_calls[0][:5], ["gh", "issue", "create", "-R", "kuasha420/agyis-harness"])

    def test_onboard_ensure_and_update_project_forward_update_kwarg_when_supported(self) -> None:
        repo = self.root / "upd-proj-repo"
        _init_repo(repo)
        seen_kwargs: list[dict] = []

        def _fake_ensure_with_update(ws, config_dir=None, default_branch=None, dry_run=False, update=False):
            seen_kwargs.append({"update": update, "dry_run": dry_run})
            return {
                "success": True,
                "action": "updated" if update and not dry_run else "would_update",
                "project_id": "pid-123",
            }

        with patch("harness.commands.onboard.ensure_project_registered", side_effect=_fake_ensure_with_update), \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            rc = cmd_onboard(repo, update_project=True, dry_run=False, config_dir=self.cfg_dir)
        self.assertEqual(rc, 0)
        self.assertEqual(seen_kwargs, [{"update": True, "dry_run": False}])
        self.assertIn("Project Registry: updated (pid-123)", out_buf.getvalue())

    def test_onboard_skill_symlink_and_presets_contract(self) -> None:
        spec = get_skill("onboard")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.name, "onboard")
        content = spec.path.read_text(encoding="utf-8")
        self.assertLess(len(content.encode("utf-8")), 24_576)
        self.assertIn("## Table of Contents", content)
        for stage_marker in (
            "Stage 1: Preflight",
            "Stage 2: Visual Dry-Run Card",
            "Stage 3: Golden-Path Execution",
            "Stage 4: Gotcha Troubleshooting",
            "Stage 5: `permissioned-github` Issue Reporting Shield",
        ):
            self.assertIn(stage_marker, content)

        ref_file = spec.path.parent / "references" / "gotchas-and-issue-reporting.md"
        self.assertTrue(ref_file.is_file())

        symlink_path = REPO_ROOT / ".agents" / "skills" / "onboard"
        self.assertTrue(symlink_path.is_symlink())
        self.assertEqual(os.readlink(symlink_path), "../../harness/skills/onboard")
        self.assertIn("onboard", GROUP_PRESETS["workflow"])
        self.assertIn("onboard", GROUP_PRESETS["continuity"])
        self.assertIn("agyis onboard . --dry-run --widget --json --artifact-dir", content)
        self.assertIn("Pre-`--verify` JSON Decision Gate", content)
        self.assertIn("--refresh", content)
        self.assertIn("--last-failure-trace", content)
        self.assertIn('"rea": true', content)

    def test_onboard_and_init_role_none_suppresses_role_detection_and_persists_none(self) -> None:
        from harness.delivery.workspace import resolve_skills_for_workspace

        py_api_ws = self.root / "role-none-onboard"
        _init_repo(py_api_ws)
        (py_api_ws / "pyproject.toml").write_text('[project]\nname="api"\ndependencies=["fastapi"]\n', encoding="utf-8")
        resolved = resolve_skills_for_workspace(py_api_ws, stack="auto", role=" NONE ")
        self.assertIn("agyis-stack-python", resolved)
        self.assertNotIn("agyis-stack-backend", resolved)

        # onboard --role none suppresses backend role detection, persists "none", emits role=null
        rc_onb, out_onb, _ = _run_cli(
            ["onboard", str(py_api_ws), "--allow-dirty", "--role", "none", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(rc_onb, 0)
        d_onb = json.loads(out_onb)
        self.assertIsNone(d_onb["role"])
        self.assertNotIn("agyis-stack-backend", d_onb["skills_provisioned"])
        cfg_onb = json.loads((py_api_ws / ".agyis" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg_onb["role"], "none")
        tm_onb = json.loads((py_api_ws / ".agyis" / "test_manifest.json").read_text(encoding="utf-8"))
        self.assertIsNone(tm_onb["role"])

        # Subsequent --refresh preserves persisted "role": "none" without re-detecting backend
        with patch("sys.stdout", new_callable=io.StringIO) as out_ref, \
             patch("sys.stderr", new_callable=io.StringIO):
            rc_ref = cmd_onboard(py_api_ws, allow_dirty=True, refresh=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc_ref, 0)
        self.assertIsNone(json.loads(out_ref.getvalue())["role"])

        # init --role none works cleanly via CLI and persists "role": "none"
        init_ws = self.root / "role-none-init"
        _init_repo(init_ws)
        (init_ws / "pyproject.toml").write_text('[project]\nname="svc"\ndependencies=["fastapi"]\n', encoding="utf-8")
        rc_init, out_init, _ = _run_cli(
            ["init", str(init_ws), "--role", "none", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(rc_init, 0)
        d_init = json.loads(out_init)
        self.assertIsNone(d_init["role"])
        self.assertNotIn("agyis-stack-backend", d_init["skills_installed"])
        self.assertEqual(json.loads((init_ws / ".agyis" / "config.json").read_text(encoding="utf-8"))["role"], "none")


if __name__ == "__main__":
    unittest.main()
