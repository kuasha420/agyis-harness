# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic test suite for `harness/delivery/onboard_report.py`, the onboard preflight
UX widget, `/onboard` skill contract, CLI flags, PR/DB port warnings, and git topology probes.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import main as cli_main
from harness.commands.onboard import cmd_onboard
from harness.delivery import REPO_ROOT
from harness.delivery.onboard_report import (
    DEFAULT_TARGET_REPO,
    build_onboard_report,
    collect_onboard_diagnostics,
    detect_target_visibility,
    submit_onboard_issue,
    synthesize_mre_snippet,
)
from harness.skills import GROUP_PRESETS, get_skill
from harness.ux import (
    build_onboard_widget_data,
    load_ux_asset,
    render_onboard_cli_fallback,
    render_onboard_widget,
)
from tests.helpers.cli import run_cli
from tests.helpers.git import commit_file, git_run, make_repo

pytestmark = pytest.mark.unit


def _init_repo(repo: Path, remote_url: str | None = None, branch: str = "main") -> str:
    make_repo(repo, branch=branch, remote_url=remote_url)
    return commit_file(repo, "README.md", "# Sample\n", "init")


def _gh_only_mock(gh_handler):
    """Wrap subprocess.run to intercept ONLY `gh` CLI invocations and pass `git`/`systemctl` through."""
    real_run = subprocess.run

    def _wrapper(cmd, *args, **kwargs):
        if cmd and Path(str(cmd[0])).name == "gh":
            return gh_handler(cmd, *args, **kwargs)
        return real_run(cmd, *args, **kwargs)

    return _wrapper


def _invoke_cli(argv: list[str], *, env_overrides: dict[str, str] | None = None):
    return run_cli(
        argv,
        env=env_overrides,
        main_fn=lambda a: cli_main(a, prog="agyis"),
    )


class TestOnboardReport(unittest.TestCase):
    """Hermetic unit tests for onboarding diagnostics, privacy shield, and issue submission."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._base_tpl = cls._tpl_root / "base_tpl"
        make_repo(cls._base_tpl, branch="main")
        cls._base_sha = commit_file(cls._base_tpl, "README.md", "# Sample\n", "init")[:7]

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_td.cleanup()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.cfg_dir = self.root / "cfg"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        self._gh_patcher = patch(
            "harness.delivery.git_topology.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
            ),
        )
        self._systemd_patcher = patch(
            "harness.delivery.onboard_report._probe_systemd_summary",
            return_value={"available": False, "version": None},
        )
        self._gh_patcher.start()
        self._systemd_patcher.start()

    def tearDown(self) -> None:
        self._systemd_patcher.stop()
        self._gh_patcher.stop()
        self._td.cleanup()

    def _clone_repo(self, name: str, remote_url: str | None = None, branch: str = "main") -> tuple[Path, str]:
        repo = self.root / name
        shutil.copytree(self._base_tpl, repo, ignore=shutil.ignore_patterns("*.lock"))
        if branch != "main":
            git_run(repo, "checkout", "-b", branch)
        if remote_url:
            git_run(repo, "remote", "add", "origin", remote_url)
        return repo, git_run(repo, "rev-parse", "--short", "HEAD")

    @pytest.mark.integration
    def test_collect_diagnostics_aggregates_checks_and_ignores_dirtyroom(self) -> None:
        repo, sha = self._clone_repo(
            "diag-repo",
            remote_url="https://github.com/acme-corp/secret-proj.git",
            branch="feat/test",
        )
        (repo / "package.json").write_text(
            json.dumps({"name": "diag-app", "engines": {"node": ">=18.0.0"}}),
            encoding="utf-8",
        )
        (repo / ".agyis").mkdir()
        (repo / ".agyis" / "test_manifest.json").write_text(
            json.dumps({"framework": "vitest", "package_manager": "pnpm", "manifest_type": "package.json"}),
            encoding="utf-8",
        )
        dirty_dir = repo / ".dirtyroom" / "re_dumps"
        dirty_dir.mkdir(parents=True)
        (dirty_dir / "internal_symbols.txt").write_text("SECRET_INTERNAL_ADDR", encoding="utf-8")

        diag = collect_onboard_diagnostics(repo, config_dir=self.cfg_dir)

        self.assertIn("agyis_version", diag)
        self.assertIn("python_runtime", diag)
        self.assertIn("systemd", diag["os_summary"])
        self.assertIsInstance(diag["os_summary"]["systemd"], dict)
        self.assertIn("engine_checks", diag["doctor_checks"])
        self.assertIn("duplicate_skills", diag["doctor_checks"])
        self.assertIn("hooks_health", diag["doctor_checks"])
        self.assertEqual(diag["topology"]["short_sha"], sha)
        self.assertEqual(diag["topology"]["repo_slug"], "acme-corp/secret-proj")
        self.assertTrue(diag["test_manifest"]["exists"])
        self.assertEqual(diag["test_manifest"]["framework"], "vitest")
        self.assertIn("readiness", diag)
        self.assertIn("readiness_warnings", diag)
        self.assertEqual(diag["readiness"]["status"], "OK")
        self.assertEqual(diag["readiness_warnings"], [])
        self.assertNotIn(".dirtyroom", json.dumps(diag).lower())

    @pytest.mark.integration
    def test_detect_target_visibility_and_fail_closed_defaults(self) -> None:
        repo, _ = self._clone_repo("vis-repo", remote_url="https://github.com/org/public-app.git")

        gh_calls: list[list[str]] = []
        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(lambda cmd, *a, **kw: gh_calls.append(list(cmd))),
        ):
            res_exp = detect_target_visibility(repo, explicit_visibility="oss")
        self.assertEqual(res_exp["visibility"], "oss")
        self.assertFalse(res_exp["is_private"])
        self.assertEqual(res_exp["source"], "explicit")
        self.assertEqual(gh_calls, [])

        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 0, stdout='{"isPrivate": false}', stderr="")
            ),
        ):
            res_oss = detect_target_visibility(repo)
        self.assertEqual(res_oss["visibility"], "oss")
        self.assertEqual(res_oss["source"], "gh_repo_view")

        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 0, stdout='{"isPrivate": true}', stderr="")
            ),
        ):
            res_priv = detect_target_visibility(repo)
        self.assertEqual(res_priv["visibility"], "private")
        self.assertTrue(res_priv["is_private"])

        def _raise_not_found(cmd, *a, **kw):
            raise FileNotFoundError("gh not installed")

        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(_raise_not_found),
        ):
            res_offline = detect_target_visibility(repo)
        self.assertEqual(res_offline["visibility"], "private")
        self.assertEqual(res_offline["source"], "fail_closed")

        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="network error")
            ),
        ):
            res_err = detect_target_visibility(repo)
        self.assertEqual(res_err["visibility"], "private")
        self.assertEqual(res_err["source"], "fail_closed")

        local_repo, _ = self._clone_repo("local-only", remote_url=None)
        res_local = detect_target_visibility(local_repo)
        self.assertEqual(res_local["visibility"], "private")
        self.assertEqual(res_local["source"], "fail_closed")

    @pytest.mark.integration
    def test_private_to_oss_scrubs_slugs_remotes_and_secrets(self) -> None:
        repo, _ = self._clone_repo(
            "priv-repo",
            remote_url="https://github.com/acme-secret/internal-core.git",
            branch="main",
        )
        fake_gh_token = "ghp_" + ("A1b2C3d4" * 4)
        trace = (
            f"Error cloning https://github.com/acme-secret/internal-core.git from {repo}\n"
            f"Repo: acme-secret/internal-core | token={fake_gh_token}\n"
            "Contact: dev@acme-secret.io | config: .env.prod"
        )
        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
            ),
        ):
            rep = build_onboard_report(
                repo,
                include_mre=True,
                last_failure_trace=trace,
                config_dir=self.cfg_dir,
            )

        self.assertTrue(rep["success"])
        self.assertFalse(rep["blocked"])
        self.assertEqual(rep["visibility"], "private")
        self.assertEqual(rep["visibility_badge"], "Private -> OSS")
        self.assertIsNone(rep["cross_link_line"])
        body = rep["body"]
        self.assertNotIn("acme-secret/internal-core", body)
        self.assertNotIn("https://github.com/acme-secret/internal-core.git", body)
        self.assertNotIn(fake_gh_token, body)
        self.assertNotIn("dev@acme-secret.io", body)
        self.assertNotIn(str(repo), body)
        self.assertIn("[PRIVATE_REPO]", body)
        self.assertIn("[PRIVATE_REMOTE]", body)
        self.assertIn("[WORKSPACE_ROOT]", body)
        self.assertGreaterEqual(rep["counters"]["secrets_redacted"], 1)
        self.assertGreaterEqual(rep["counters"]["paths_anonymized"], 1)
        self.assertGreaterEqual(rep["counters"]["blocked_refs"], 1)
        self.assertGreaterEqual(rep["counters"]["private_identifiers_scrubbed"], 2)
        self.assertIn("tempfile.TemporaryDirectory()", rep["mre"])

    @pytest.mark.integration
    def test_oss_to_oss_preserves_slug_sha_branch_and_cross_link(self) -> None:
        repo, sha = self._clone_repo(
            "oss-repo",
            remote_url="https://github.com/kuasha420/sample-oss.git",
            branch="feat/onboard",
        )
        fake_sk = "sk-" + ("xY9z" * 8)
        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 0, stdout='{"isPrivate": false}', stderr="")
            ),
        ):
            rep = build_onboard_report(
                repo,
                last_failure_trace=f"Failed at {repo} with api_key={fake_sk}",
                config_dir=self.cfg_dir,
            )

        self.assertTrue(rep["success"])
        self.assertEqual(rep["visibility"], "oss")
        self.assertEqual(rep["visibility_badge"], "OSS -> OSS")
        expected_cross_link = f"Observed during onboarding of kuasha420/sample-oss ({sha}) on feat/onboard"
        self.assertEqual(rep["cross_link_line"], expected_cross_link)
        self.assertIn(expected_cross_link, rep["body"])
        self.assertIn(f"kuasha420/sample-oss@{sha}", rep["body"])
        self.assertIn("https://github.com/kuasha420/sample-oss", rep["body"])
        self.assertNotIn(fake_sk, rep["body"])
        self.assertNotIn(str(repo), rep["body"])

    @pytest.mark.integration
    def test_dirtyroom_reference_hard_blocks_report_and_submission(self) -> None:
        repo, _ = self._clone_repo("re-repo", remote_url="https://github.com/acme/re-target.git")
        rep = build_onboard_report(
            repo,
            visibility="private",
            last_failure_trace="Traceback: failed reading .dirtyroom/extracted/bin_cfg.json",
            config_dir=self.cfg_dir,
        )
        self.assertFalse(rep["success"])
        self.assertTrue(rep["blocked"])
        self.assertFalse(rep["can_submit"])
        self.assertEqual(rep["error_code"], "dirtyroom_leakage")
        self.assertTrue(rep["counters"]["dirtyroom_detected"])
        self.assertEqual(rep["gh_command"], [])

        with patch("harness.delivery.onboard_report.subprocess.run") as mock_gh:
            sub = submit_onboard_issue(rep, dry_run=False)
        self.assertFalse(sub["success"])
        self.assertTrue(sub["blocked"])
        self.assertEqual(sub["error_code"], "dirtyroom_leakage")
        mock_gh.assert_not_called()

    @pytest.mark.integration
    def test_submit_onboard_issue_dry_run_default_and_explicit_submit(self) -> None:
        repo, _ = self._clone_repo("submit-repo", remote_url="https://github.com/org/demo-app.git")
        rep = build_onboard_report(
            repo,
            visibility="private",
            target_repo=DEFAULT_TARGET_REPO,
            issue_title="chore(onboard): test issue",
            include_mre=True,
            config_dir=self.cfg_dir,
        )

        with patch("harness.delivery.onboard_report.subprocess.run") as mock_gh:
            prev = submit_onboard_issue(rep)
        self.assertTrue(prev["success"])
        self.assertFalse(prev["submitted"])
        self.assertTrue(prev["dry_run"])
        self.assertIn("gh issue create -R kuasha420/agyis-harness", prev["gh_command_str"])
        mock_gh.assert_not_called()

        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            return_value=subprocess.CompletedProcess(
                rep["gh_command"],
                0,
                stdout="https://github.com/kuasha420/agyis-harness/issues/999\n",
                stderr="",
            ),
        ) as mock_gh:
            live = submit_onboard_issue(rep, dry_run=False)
        self.assertTrue(live["success"])
        self.assertTrue(live["submitted"])
        self.assertEqual(live["issue_url"], "https://github.com/kuasha420/agyis-harness/issues/999")
        called_cmd = mock_gh.call_args[0][0]
        self.assertEqual(called_cmd[:5], ["gh", "issue", "create", "-R", DEFAULT_TARGET_REPO])

    def test_synthesize_mre_snippet_is_hermetic_and_clean(self) -> None:
        mre = synthesize_mre_snippet(
            {
                "topology": {"current_branch": "develop"},
                "test_manifest": {"framework": "pytest", "package_manager": "uv", "manifest_type": "pyproject.toml"},
                "doctor_checks": {"engine_checks": {"status": "SKIPPED"}},
            },
            visibility="private",
        )
        self.assertIn("tempfile.TemporaryDirectory()", mre)
        self.assertIn("pyproject.toml", mre)
        self.assertIn("[project]", mre)
        self.assertNotIn("package.json", mre)
        self.assertNotIn("@10.0.0", mre)
        self.assertNotIn(".dirtyroom", mre.lower())

    def test_synthesize_mre_snippet_native_stacks_and_real_engine_versions(self) -> None:
        cargo_mre = synthesize_mre_snippet(
            {"test_manifest": {"manifest_type": "Cargo.toml", "framework": "cargo", "package_manager": "cargo"}}
        )
        self.assertIn("Cargo.toml", cargo_mre)
        self.assertIn("[package]", cargo_mre)
        self.assertNotIn("package.json", cargo_mre)

        make_mre = synthesize_mre_snippet(
            {"test_manifest": {"manifest_type": "Makefile", "framework": "make", "package_manager": "make"}}
        )
        self.assertIn("Makefile", make_mre)
        self.assertNotIn("package.json", make_mre)

        go_mre = synthesize_mre_snippet(
            {"test_manifest": {"manifest_type": "go.mod", "framework": "go", "package_manager": "go"}}
        )
        self.assertIn("go.mod", go_mre)
        self.assertNotIn("package.json", go_mre)

        empty_mre = synthesize_mre_snippet({"doctor_checks": {"engine_checks": {"status": "SKIPPED"}}})
        self.assertIn("# No manifest setup required", empty_mre)
        self.assertNotIn("package.json", empty_mre)

        tests_mre = synthesize_mre_snippet(
            {"test_manifest": {"manifest_type": "tests", "framework": "unittest", "package_manager": "python"}}
        )
        self.assertIn("# Python unittest workspace (tests/)", tests_mre)
        self.assertIn("test_sample.py", tests_mre)
        self.assertNotIn("package.json", tests_mre)
        self.assertNotIn("# No manifest setup required", tests_mre)

        test_dir_mre = synthesize_mre_snippet({"test_manifest": {"manifest_type": "test"}})
        self.assertIn("# Python unittest workspace (tests/)", test_dir_mre)
        self.assertIn("test_sample.py", test_dir_mre)
        self.assertNotIn("package.json", test_dir_mre)

        node_ok_mre = synthesize_mre_snippet(
            {
                "test_manifest": {"manifest_type": "package.json", "framework": "vitest", "package_manager": "pnpm"},
                "doctor_checks": {"engine_checks": {"status": "SKIPPED"}},
            }
        )
        self.assertIn("package.json", node_ok_mre)
        self.assertNotIn("packageManager", node_ok_mre)
        self.assertNotIn("@10.0.0", node_ok_mre)

        node_warn_mre = synthesize_mre_snippet(
            {
                "test_manifest": {"manifest_type": "package.json", "framework": "vitest", "package_manager": "pnpm"},
                "doctor_checks": {
                    "engine_checks": {
                        "status": "ERROR",
                        "package_manager": "pnpm@9.15.9",
                        "checks": [{"tool": "node", "source": "engines", "required": ">=22.0.0", "installed": "20.11.0"}],
                    }
                },
            }
        )
        self.assertIn("pnpm@9.15.9", node_warn_mre)
        self.assertIn(">=22.0.0", node_warn_mre)
        self.assertNotIn("@10.0.0", node_warn_mre)


class TestOnboardWidgetCliAndSkill(unittest.TestCase):
    """Validates `onboard_preflight.html`, `onboard_widget.py`, CLI flags, and `onboard` skill."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._base_tpl = cls._tpl_root / "base_tpl"
        _init_repo(cls._base_tpl)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_td.cleanup()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.cfg_dir = self.root / "cfg"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _clone_repo(self, name: str, remote_url: str | None = None) -> Path:
        repo = self.root / name
        shutil.copytree(self._base_tpl, repo, ignore=shutil.ignore_patterns("*.lock"))
        if remote_url:
            git_run(repo, "remote", "add", "origin", remote_url)
        return repo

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

    @pytest.mark.integration
    def test_onboard_widget_desktop_vs_cli_fallback(self) -> None:
        repo = self._clone_repo("widget-repo")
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

    @pytest.mark.integration
    def test_cli_onboard_diagnose_report_and_widget_flags(self) -> None:
        repo = self._clone_repo("cli-diag-repo", remote_url="https://github.com/private-org/closed-app.git")
        art_dir = self.root / "art_out"
        env = {"AGYIS_CONFIG_DIR": str(self.cfg_dir)}
        real_run = subprocess.run

        def _offline_gh(cmd, *args, **kwargs):
            if cmd and Path(str(cmd[0])).name == "gh":
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline")
            return real_run(cmd, *args, **kwargs)

        with patch("harness.delivery.onboard_report.subprocess.run", side_effect=_offline_gh):
            res_diag = _invoke_cli(["onboard", str(repo), "--diagnose", "--json"], env_overrides=env)
            self.assertEqual(res_diag.returncode, 0)
            diag_json = json.loads(res_diag.stdout)
            self.assertEqual(diag_json["mode"], "diagnose")
            self.assertEqual(diag_json["visibility"], "private")
            self.assertIn("doctor_checks", diag_json["diagnostics"])

            res_rep = _invoke_cli(
                ["onboard", str(repo), "--report", "--mre", "--visibility", "private", "--json"],
                env_overrides=env,
            )
            self.assertEqual(res_rep.returncode, 0)
            rep_json = json.loads(res_rep.stdout)
            self.assertEqual(rep_json["visibility_badge"], "Private -> OSS")
            self.assertFalse(rep_json["submission"]["submitted"])
            self.assertTrue(rep_json["submission"]["dry_run"])
            self.assertNotIn("private-org/closed-app", rep_json["body"])
            self.assertIn("tempfile.TemporaryDirectory()", rep_json["mre"])

            res_w = _invoke_cli(
                ["onboard", str(repo), "--dry-run", "--widget", "--surface", "desktop", "--artifact-dir", str(art_dir)],
                env_overrides=env,
            )
            self.assertEqual(res_w.returncode, 0)
            self.assertIn("<agent-embed src=\"file://", res_w.stdout)
            self.assertTrue((art_dir / "onboard_preflight.html").is_file())

    @pytest.mark.integration
    def test_cmd_onboard_submit_issue_hard_blocks_dirtyroom_and_submits_clean(self) -> None:
        repo = self._clone_repo("submit-cli-repo", remote_url="https://github.com/org/open-lib.git")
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

        gh_calls.clear()
        with patch("harness.delivery.onboard_report.subprocess.run", side_effect=_mock_gh_only):
            res_ok = _invoke_cli(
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
        self.assertEqual(res_ok.returncode, 0)
        res_data = json.loads(res_ok.stdout)
        self.assertTrue(res_data["submission"]["submitted"])
        self.assertEqual(res_data["submission"]["issue_url"], "https://github.com/kuasha420/agyis-harness/issues/321")
        issue_calls = [c for c in gh_calls if c[:3] == ["gh", "issue", "create"]]
        self.assertEqual(len(issue_calls), 1)
        self.assertEqual(issue_calls[0][:5], ["gh", "issue", "create", "-R", "kuasha420/agyis-harness"])

    @pytest.mark.integration
    def test_onboard_ensure_and_update_project_forward_update_kwarg_when_supported(self) -> None:
        repo = self._clone_repo("upd-proj-repo")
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
        self.assertEqual(os.readlink(symlink_path).replace("\\", "/"), "../../harness/skills/onboard")
        self.assertIn("onboard", GROUP_PRESETS["workflow"])
        self.assertIn("onboard", GROUP_PRESETS["continuity"])
        self.assertIn("agyis onboard . --dry-run --widget --json --artifact-dir", content)
        self.assertIn("Pre-`--verify` JSON Decision Gate", content)
        self.assertIn("--refresh", content)
        self.assertIn("--last-failure-trace", content)
        self.assertIn('"rea": true', content)

    @pytest.mark.integration
    def test_onboard_and_init_role_none_suppresses_role_detection_and_persists_none(self) -> None:
        from harness.delivery.workspace import resolve_skills_for_workspace

        py_api_ws = self._clone_repo("role-none-onboard")
        (py_api_ws / "pyproject.toml").write_text('[project]\nname="api"\ndependencies=["fastapi"]\n', encoding="utf-8")
        resolved = resolve_skills_for_workspace(py_api_ws, stack="auto", role=" NONE ")
        self.assertIn("agyis-stack-standards", resolved)
        self.assertNotIn("db-ops", resolved)

        res_onb = _invoke_cli(
            ["onboard", str(py_api_ws), "--allow-dirty", "--role", "none", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(res_onb.returncode, 0)
        d_onb = json.loads(res_onb.stdout)
        self.assertIsNone(d_onb["role"])
        self.assertNotIn("db-ops", d_onb["skills_provisioned"])
        cfg_onb = json.loads((py_api_ws / ".agyis" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg_onb["role"], "none")
        tm_onb = json.loads((py_api_ws / ".agyis" / "test_manifest.json").read_text(encoding="utf-8"))
        self.assertIsNone(tm_onb["role"])

        with patch("sys.stdout", new_callable=io.StringIO) as out_ref, \
             patch("sys.stderr", new_callable=io.StringIO):
            rc_ref = cmd_onboard(py_api_ws, allow_dirty=True, refresh=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc_ref, 0)
        self.assertIsNone(json.loads(out_ref.getvalue())["role"])

        init_ws = self._clone_repo("role-none-init")
        (init_ws / "pyproject.toml").write_text('[project]\nname="svc"\ndependencies=["fastapi"]\n', encoding="utf-8")
        res_init = _invoke_cli(
            ["init", str(init_ws), "--role", "none", "--json", "--config-dir", str(self.cfg_dir)],
        )
        self.assertEqual(res_init.returncode, 0)
        d_init = json.loads(res_init.stdout)
        self.assertIsNone(d_init["role"])
        self.assertNotIn("db-ops", d_init["skills_installed"])
        self.assertEqual(json.loads((init_ws / ".agyis" / "config.json").read_text(encoding="utf-8"))["role"], "none")


class TestOnboardCliAndTopology(unittest.TestCase):
    """Hermetic tests for onboard JSON/PR/DB port warning and git topology probes."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._base_tpl = cls._tpl_root / "base_tpl"
        make_repo(cls._base_tpl, branch="main", user_name="TestUser", user_email="test@example.com")
        (cls._base_tpl / "README.md").write_text("# Test Repo\n", encoding="utf-8")
        commit_file(cls._base_tpl, ".gitignore", ".next\n.turbo\nnode_modules\n", "Initial commit")
        git_run(cls._base_tpl, "add", "README.md")
        git_run(cls._base_tpl, "commit", "--amend", "--no-edit")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_td.cleanup()

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name).resolve()
        self.isolated_cfg = self.ws / "isolated_cfg"
        stub_plugin = self.isolated_cfg / "plugins" / "isolated_stub" / "skills" / "isolated_skill"
        stub_plugin.mkdir(parents=True)
        (stub_plugin / "SKILL.md").write_text("# Isolated Skill\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _clone_repo(self, name: str, branch: str = "main") -> Path:
        dst = self.ws / name
        shutil.copytree(self._base_tpl, dst, ignore=shutil.ignore_patterns("*.lock"))
        if branch != "main":
            git_run(dst, "checkout", "-b", branch)
        return dst

    @pytest.mark.integration
    def test_onboard_json_output(self) -> None:
        """Verifies structured JSON output for automated pipelines."""
        target = self._clone_repo("json-project")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(target, lang="shell", role="infra", json_output=True, config_dir=self.isolated_cfg)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            self.assertEqual(data["stack"], "shell")
            self.assertEqual(data["role"], "infra")
            self.assertIn("topology", data)
            self.assertIn("skills_provisioned", data)
            self.assertIn("agyis-stack-standards", data["skills_provisioned"])
            self.assertIn("storage-ops", data["skills_provisioned"])

    @pytest.mark.integration
    def test_onboard_pr_open_mock(self) -> None:
        """Verifies open_pr calls create_pull_request with appropriate arguments."""
        target = self._clone_repo("pr-project", branch="feat/onboard")
        real_run = subprocess.run

        def mock_subprocess_run(cmd, *args, **kwargs):
            if cmd and cmd[0] == "git" and len(cmd) > 1 and cmd[1] == "push":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return real_run(cmd, *args, **kwargs)

        with patch("harness.commands.onboard.create_pull_request") as mock_pr, \
             patch("subprocess.run", side_effect=mock_subprocess_run), \
             patch("sys.stdout", new_callable=io.StringIO):
            mock_pr.return_value = (True, "https://github.com/org/repo/pull/42")

            code = cmd_onboard(target, open_pr=True, config_dir=self.isolated_cfg)
            self.assertEqual(code, 0)
            self.assertTrue(mock_pr.called)

    @pytest.mark.integration
    def test_cli_onboard(self) -> None:
        """Verifies `agyis onboard` CLI execution."""
        target = self._clone_repo("cli-project")

        res = _invoke_cli(["onboard", str(target), "--dry-run", "--json"])
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stderr, "")
        res1 = json.loads(res.stdout.strip())
        self.assertTrue(res1["dry_run"])

    @pytest.mark.integration
    def test_onboard_database_port_conflict_warning_backend_role(self) -> None:
        """Verifies database port conflict detection is invoked and reported for backend/fullstack roles."""
        def _fake_db_conflict(*_a, **_kw):
            return {
                "status": "WARNING",
                "collision": True,
                "port": 5432,
                "owner": {"type": "docker", "name": "foreign_pg"},
                "free_port": 5433,
                "details": "Foreign container collision on port 5432",
                "remediation": "Rebind port to 5433",
            }

        target_json = self._clone_repo("db-warning-json")
        out_buf = io.StringIO()
        with patch(
            "harness.runtime.hygiene_checks.check_database_port_conflicts",
            side_effect=_fake_db_conflict,
        ) as mock_chk, contextlib.redirect_stdout(out_buf):
            code = cmd_onboard(
                target_json,
                role="backend",
                json_output=True,
                config_dir=self.isolated_cfg,
            )
            self.assertEqual(code, 0)
            self.assertIs(mock_chk.called, True)
            data = json.loads(out_buf.getvalue().strip())
            self.assertEqual(data["database_port_check"]["status"], "WARNING")
            self.assertEqual(data["database_port_check"]["port"], 5432)
            self.assertIn("Foreign container collision", data["database_port_check"]["details"])
            self.assertIn("Rebind port", data["database_port_check"]["remediation"])

        target_console = self._clone_repo("db-warning-console")
        with patch(
            "harness.runtime.hygiene_checks.check_database_port_conflicts",
            side_effect=_fake_db_conflict,
        ), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(
                target_console,
                role="backend",
                json_output=False,
                config_dir=self.isolated_cfg,
            )
            self.assertEqual(code, 0)
            self.assertIn("Warning: Database port conflict detected on port 5432: Foreign container collision on port 5432", mock_out.getvalue())

        target_frontend = self._clone_repo("db-warning-frontend")
        with patch(
            "harness.runtime.hygiene_checks.check_database_port_conflicts",
            side_effect=_fake_db_conflict,
        ) as mock_chk_frontend, patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(
                target_frontend,
                role="frontend",
                json_output=True,
                config_dir=self.isolated_cfg,
            )
            self.assertEqual(code, 0)
            self.assertFalse(mock_chk_frontend.called)
            data = json.loads(mock_out.getvalue().strip())
            self.assertIsNone(data["database_port_check"])

    @pytest.mark.integration
    def test_onboard_dry_run_skips_git_topology_mutations(self) -> None:
        """DRIFT-P1-10: GitTopologyProbe.probe(..., dry_run=True) never runs gh repo fork or git remote add."""
        from harness.delivery.git_topology import GitTopologyProbe

        repo = self._clone_repo("dry-run-fork-repo")
        git_run(repo, "remote", "add", "origin", "https://github.com/org/repo.git")

        real_run = subprocess.run
        calls = []

        def _fake_run(cmd, *args, **kwargs):
            calls.append(cmd)
            if cmd[:2] == ["gh", "api"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="testuser\n", stderr="")
            if cmd[:3] == ["gh", "repo", "view"] and "org/repo" in cmd:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({"viewerPermission": "READ", "defaultBranchRef": {"name": "main"}}),
                    stderr="",
                )
            if cmd[:3] == ["gh", "repo", "view"]:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")
            return real_run(cmd, *args, **kwargs)

        with patch("shutil.which", return_value="/usr/bin/gh"), \
             patch("harness.delivery.git_topology.subprocess.run", side_effect=_fake_run):
            topo = GitTopologyProbe.probe(repo, dry_run=True)

        self.assertTrue(topo.requires_fork)
        self.assertEqual(topo.push_target_remote, "fork")
        self.assertFalse(any(c[:3] == ["gh", "repo", "fork"] for c in calls))
        self.assertFalse(any(c[:3] == ["git", "remote", "add"] for c in calls))


if __name__ == "__main__":
    unittest.main()
