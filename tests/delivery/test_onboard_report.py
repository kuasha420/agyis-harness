# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic test suite for `harness/delivery/onboard_report.py` (Track 2).

Covers diagnostics collection (never enumerating `.dirtyroom/`), fail-closed
visibility detection, `Private -> OSS` vs `OSS -> OSS` redaction/cross-linking,
`.dirtyroom/` hard-block (`dirtyroom_leakage`), `tempfile.TemporaryDirectory()`
MRE synthesis, and `permissioned-github` dry-run/submit issue creation.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.delivery.onboard_report import (
    DEFAULT_TARGET_REPO,
    build_onboard_report,
    collect_onboard_diagnostics,
    detect_target_visibility,
    submit_onboard_issue,
    synthesize_mre_snippet,
)


def _init_repo(repo: Path, remote_url: str | None = None, branch: str = "main") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Sample\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if remote_url:
        subprocess.run(["git", "remote", "add", "origin", remote_url], cwd=repo, check=True)
    return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=repo, text=True).strip()


def _gh_only_mock(gh_handler):
    """Wrap subprocess.run to intercept ONLY `gh` CLI invocations and pass `git`/`systemctl` through."""
    real_run = subprocess.run

    def _wrapper(cmd, *args, **kwargs):
        if cmd and Path(str(cmd[0])).name == "gh":
            return gh_handler(cmd, *args, **kwargs)
        return real_run(cmd, *args, **kwargs)

    return _wrapper


class TestOnboardReport(unittest.TestCase):
    """Hermetic unit tests for onboarding diagnostics, privacy shield, and issue submission."""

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

    def test_collect_diagnostics_aggregates_checks_and_ignores_dirtyroom(self) -> None:
        repo = self.root / "diag-repo"
        sha = _init_repo(repo, remote_url="https://github.com/acme-corp/secret-proj.git", branch="feat/test")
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

    def test_detect_target_visibility_and_fail_closed_defaults(self) -> None:
        repo = self.root / "vis-repo"
        _init_repo(repo, remote_url="https://github.com/org/public-app.git")

        # 1. Explicit override wins without invoking gh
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

        # 2. gh repo view isPrivate=false -> oss
        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 0, stdout='{"isPrivate": false}', stderr="")
            ),
        ):
            res_oss = detect_target_visibility(repo)
        self.assertEqual(res_oss["visibility"], "oss")
        self.assertEqual(res_oss["source"], "gh_repo_view")

        # 3. gh repo view isPrivate=true -> private
        with patch(
            "harness.delivery.onboard_report.subprocess.run",
            side_effect=_gh_only_mock(
                lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 0, stdout='{"isPrivate": true}', stderr="")
            ),
        ):
            res_priv = detect_target_visibility(repo)
        self.assertEqual(res_priv["visibility"], "private")
        self.assertTrue(res_priv["is_private"])

        # 4. Offline / error / missing gh -> fail closed to private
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

        # 5. No GitHub remote -> fail closed to private
        local_repo = self.root / "local-only"
        _init_repo(local_repo, remote_url=None)
        res_local = detect_target_visibility(local_repo)
        self.assertEqual(res_local["visibility"], "private")
        self.assertEqual(res_local["source"], "fail_closed")

    def test_private_to_oss_scrubs_slugs_remotes_and_secrets(self) -> None:
        repo = self.root / "priv-repo"
        _init_repo(repo, remote_url="https://github.com/acme-secret/internal-core.git", branch="main")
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

    def test_oss_to_oss_preserves_slug_sha_branch_and_cross_link(self) -> None:
        repo = self.root / "oss-repo"
        sha = _init_repo(repo, remote_url="https://github.com/kuasha420/sample-oss.git", branch="feat/onboard")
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

    def test_dirtyroom_reference_hard_blocks_report_and_submission(self) -> None:
        repo = self.root / "re-repo"
        _init_repo(repo, remote_url="https://github.com/acme/re-target.git")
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

    def test_submit_onboard_issue_dry_run_default_and_explicit_submit(self) -> None:
        repo = self.root / "submit-repo"
        _init_repo(repo, remote_url="https://github.com/org/demo-app.git")
        rep = build_onboard_report(
            repo,
            visibility="private",
            target_repo=DEFAULT_TARGET_REPO,
            issue_title="chore(onboard): test issue",
            include_mre=True,
            config_dir=self.cfg_dir,
        )

        # Default dry_run=True never calls gh
        with patch("harness.delivery.onboard_report.subprocess.run") as mock_gh:
            prev = submit_onboard_issue(rep)
        self.assertTrue(prev["success"])
        self.assertFalse(prev["submitted"])
        self.assertTrue(prev["dry_run"])
        self.assertIn("gh issue create -R kuasha420/agyis-harness", prev["gh_command_str"])
        mock_gh.assert_not_called()

        # Explicit dry_run=False calls gh issue create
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


if __name__ == "__main__":
    unittest.main()
