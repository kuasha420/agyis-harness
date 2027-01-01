# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification suite for uplifted `sync_check` and CI/Release workflow gates (Track 4)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

from harness.release.sync_check import (
    count_surface_inventory,
    format_sync_check_report,
    run_sync_check,
)
from harness.release.sync_check_site import classify_skill_category

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write(base: Path, rel: str, text: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


class TestSyncCheckUplift(unittest.TestCase):
    """Contract tests for manifest parity, nested site checks, historical markers, and workflows."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        for mod_name in ("test_sync_site_fixture", "test_sync_ledger_fixture"):
            sys.modules.pop(mod_name, None)
        self.tmp.cleanup()

    def test_minimal_fixture_gracefully_skips_absent_optional_manifests(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "1.1.1"\n')
        _write(self.root, "plugin.json", '{"name": "agyis-harness", "version": "1.1.1"}\n')

        report = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report["status"], "PASS", f"Unexpected mismatches: {report['mismatches']}")
        self.assertEqual(report["manifest"]["pyproject_version"], "1.1.1")
        self.assertEqual(report["manifest"]["plugin_version"], "1.1.1")
        self.assertIsNone(report["manifest"]["harness_init_version"])
        self.assertIsNone(report["manifest"]["package_json_version"])
        self.assertIsNone(report["manifest"]["uv_lock_version"])
        self.assertIsNone(report["manifest"]["og_overlay_version"])

    def test_manifest_checks_detect_drift_across_init_package_lock_and_og_svg(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "1.1.1"\n')
        _write(self.root, "plugin.json", '{"name": "agyis-harness", "version": "1.1.1"}\n')
        _write(self.root, "harness/__init__.py", '__version__ = "1.1.0"\n')
        _write(self.root, "package.json", '{"name": "agyis-harness", "version": "1.1.0"}\n')
        _write(self.root, "uv.lock", 'version = 1\n\n[[package]]\nname = "agyis-harness"\nversion = "1.1.0"\n')
        _write(self.root, "website/brand/svg/og-overlay.svg", "<svg><text>Version 1.1.0  ·  agyis-harness.io</text></svg>\n")

        report = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report["status"], "FAIL")
        joined = "\n".join(report["mismatches"])
        self.assertIn("harness/__init__.py=1.1.0", joined)
        self.assertIn("package.json=1.1.0", joined)
        self.assertIn("uv.lock=1.1.0", joined)
        self.assertIn("website/brand/svg/og-overlay.svg=1.1.0", joined)

        # Synchronize all four and confirm PASS
        _write(self.root, "harness/__init__.py", '__version__ = "1.1.1"\n')
        _write(self.root, "package.json", '{"name": "agyis-harness", "version": "1.1.1"}\n')
        _write(self.root, "uv.lock", 'version = 1\n\n[[package]]\nname = "agyis-harness"\nversion = "1.1.1"\n')
        _write(self.root, "website/brand/svg/og-overlay.svg", "<svg><text>Version 1.1.1  ·  agyis-harness.io</text></svg>\n")

        report_ok = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report_ok["status"], "PASS", f"Unexpected mismatches: {report_ok['mismatches']}")

    def test_uv_lock_pep440_prerelease_normalization(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "2.0.0-rc0"\n')
        _write(self.root, "plugin.json", '{"name": "agyis-harness", "version": "2.0.0-rc0"}\n')
        _write(self.root, "uv.lock", 'version = 1\n\n[[package]]\nname = "agyis-harness"\nversion = "2.0.0rc0"\n')

        report_ok = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report_ok["status"], "PASS", f"Unexpected mismatches: {report_ok['mismatches']}")

        _write(self.root, "uv.lock", 'version = 1\n\n[[package]]\nname = "agyis-harness"\nversion = "2.0.0rc1"\n')
        report_drift = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report_drift["status"], "FAIL")
        self.assertIn("pyproject.toml=2.0.0-rc0 != uv.lock=2.0.0rc1", "\n".join(report_drift["mismatches"]))

    def test_include_site_scans_nested_routes_and_ignores_schema_and_historical_era_text(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "1.1.1"\n')
        _write(self.root, "plugin.json", '{"name": "agyis-harness", "version": "1.1.1"}\n')
        _write(
            self.root,
            "tests/test_sync_site_fixture.py",
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
        )
        _write(
            self.root,
            "website/telemetry/index.html",
            (
                "<title>Telemetry Observatory | Agyis Harness 1.1.1</title>\n"
                "<p>Corpus span: 2026-05-24 to 2026-11-25 UTC | Export schema 1.1.0 | Generated 2026-11-25T23:22:00Z</p>\n"
                "<p>Tracks harness impact across 12 release eras from Pre-Harness baseline through v1.0.0 HEAD.</p>\n"
                '<a href="https://github.com/kuasha420/agyis-harness/releases/tag/v1.1.1">Releases</a>\n'
            ),
        )
        _write(
            self.root,
            "website/cognitive/index.html",
            "<title>Cognitive Architecture | Agyis Harness 1.1.0</title>\n<p>2,572 hermetic tests</p>\n",
        )
        _write(
            self.root,
            "website/brand/index.html",
            '<p>1200 x 630 card for v1.1.0 release links.</p>\n<a href="https://github.com/kuasha420/agyis-harness/releases/tag/v1.1.0">Releases</a>\n',
        )

        report_no_site = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report_no_site["status"], "PASS")

        report_site = run_sync_check(workspace_root=self.root, include_site=True)
        self.assertEqual(report_site["status"], "FAIL")
        joined = "\n".join(report_site["mismatches"])
        self.assertIn("website/cognitive/index.html:1", joined)
        self.assertIn("website/cognitive/index.html:2", joined)
        self.assertIn("website/brand/index.html:1", joined)
        self.assertIn("website/brand/index.html:2", joined)
        self.assertNotIn("website/telemetry/index.html", joined)

    def test_historical_v1_1_marker_exempts_project_ledger_rows(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "1.1.1"\n')
        _write(self.root, "plugin.json", '{"name": "agyis-harness", "version": "1.1.1"}\n')
        _write(
            self.root,
            "tests/test_sync_ledger_fixture.py",
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
        )
        _write(
            self.root,
            "docs/taxonomy/project-ledger.md",
            (
                "# Agyis Harness Project Ledger (`v1.1.1` — Compacted)\n"
                "| **`v1.0.0` (GA Launch)** | 2026-11-25 | GA | `2,441` tests |\n"
                "| **`v1.1.0` (Uplift)** | 2026-11-27 | Uplift | `2,572` tests (`119` modules) |\n"
            ),
        )

        report = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report["status"], "PASS", f"Historical v1.1.0 row should be exempt: {report['mismatches']}")

    def test_ci_and_release_workflows_enforce_sync_check_and_changelog_section(self) -> None:
        verify_text = (REPO_ROOT / ".github" / "workflows" / "_verify.yml").read_text(encoding="utf-8")
        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        rel_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

        self.assertIn("uv run --frozen python3 -m harness.cli audit sync-check --include-site", verify_text)
        self.assertIn("uses: ./.github/workflows/_verify.yml", ci_text)
        self.assertIn("uses: ./.github/workflows/_verify.yml", rel_text)
        self.assertIn('release check --version "$TAG" --include-site', rel_text)

    def test_surface_inventory_reports_subparsers_and_logical_subcommands_parity(self) -> None:
        surface = count_surface_inventory(REPO_ROOT)
        self.assertGreater(surface["cli_subparsers"], 0)
        self.assertEqual(surface["cli_subparsers"], surface["cli_logical_subcommands"])

        formatted = format_sync_check_report({
            "status": "PASS",
            "manifest": {"pyproject_version": "1.1.1", "plugin_version": "1.1.1"},
            "tool_registry": {
                "canonical": 19,
                "max_agent_tools": 20,
                "root_plan_mode": 2,
                "legacy_aliases": 9,
                "antigravity_platform_total": 30,
            },
            "surface_inventory": surface,
            "tests": {"live_tests": 2623, "live_modules": 125},
            "include_site": False,
            "mismatches": [],
        })
        n = surface["cli_subparsers"]
        m = surface["cli_logical_subcommands"]
        self.assertIn(f"cli_subparsers={n} ({m} logical)", formatted)

    def test_product_skill_purity_catches_repo_leaks_and_passes_clean_skills(self) -> None:
        skills_dir = self.root / "harness" / "skills" / "demo-skill"
        skills_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skills_dir / "SKILL.md"

        # Clean skill passes
        skill_md.write_text(
            "# Demo Skill\nRun `agyis test` or the repository's native test runner.\n",
            encoding="utf-8",
        )
        clean_report = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(clean_report["status"], "PASS", f"Unexpected mismatches: {clean_report['mismatches']}")

        # Leaky skill fails on hardcoded test counts, ./agyis test, python3 -m harness.cli, and harness.cli
        skill_md.write_text(
            "# Leaky Skill\n"
            "- Runs 2,815 hermetic tests.\n"
            "- Execute `./agyis test`.\n"
            "- Run `python3 -m harness.cli test`.\n"
            "- Use `harness.cli remote script`.\n",
            encoding="utf-8",
        )
        leaky_report = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(leaky_report["status"], "FAIL")
        joined = "\n".join(leaky_report["mismatches"])
        self.assertIn("hardcoded repo test count", joined)
        self.assertIn("repo-local './agyis test' invocation", joined)
        self.assertIn("repo-local 'python3 -m harness.cli' invocation", joined)
        self.assertIn("repo-local 'harness.cli ' reference", joined)

    def test_include_site_validates_manifest_overview_surfaces_and_undeclared_siblings(self) -> None:
        from harness.release.sync_check_site import build_website_surfaces_payload

        data_dir = self.root / "website" / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        # Create minimal live skills/hooks so overview/surfaces checks match
        (self.root / "harness" / "skills" / "demo-skill").mkdir(parents=True, exist_ok=True)
        (self.root / "harness" / "skills" / "demo-skill" / "SKILL.md").write_text(
            "---\nname: demo-skill\ndescription: Demo skill\n---\n# Demo\n",
            encoding="utf-8",
        )
        (self.root / "harness" / "hooks").mkdir(parents=True, exist_ok=True)
        (self.root / "harness" / "hooks" / "hooks.json").write_text(
            json.dumps({"agyis-compaction-advisory": {"PreInvocation": [], "SessionStart": []}}),
            encoding="utf-8",
        )
        (self.root / "harness" / "rules").mkdir(parents=True, exist_ok=True)
        (self.root / "harness" / "rules" / "GLOBAL_AGENTS.md").write_text(
            "## 1. Empirical Verification (PSL-INV-001)\n",
            encoding="utf-8",
        )

        surfaces_payload = build_website_surfaces_payload(self.root)
        surfaces_bytes = (json.dumps(surfaces_payload, indent=2) + "\n").encode("utf-8")
        (data_dir / "surfaces.json").write_bytes(surfaces_bytes)

        overview_payload = {
            "workspace_inventory": {
                "skills": {"count": 1, "names": ["demo-skill"]},
                "agents": {"count": 0, "names": [], "roles_count": 9, "roles": [r["role"] for r in surfaces_payload["roles"]]},
                "hooks": {"count": 1, "events_by_hook": {"agyis-compaction-advisory": ["PreInvocation", "SessionStart"]}},
            }
        }
        overview_bytes = (json.dumps(overview_payload, indent=2) + "\n").encode("utf-8")
        (data_dir / "overview.json").write_bytes(overview_bytes)

        import hashlib
        manifest_payload = {
            "schema_version": "1.1.0",
            "bundles": {
                "overview.json": {"bytes": len(overview_bytes), "sha256": hashlib.sha256(overview_bytes).hexdigest()},
                "surfaces.json": {"bytes": len(surfaces_bytes), "sha256": hashlib.sha256(surfaces_bytes).hexdigest()},
            },
        }
        (data_dir / "manifest.json").write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")

        ok_report = run_sync_check(workspace_root=self.root, include_site=True)
        self.assertEqual(ok_report["status"], "PASS", f"Unexpected mismatches: {ok_report['mismatches']}")

        # Undeclared sibling JSON & tampered surfaces.json must fail
        (data_dir / "extra.json").write_text("{}\n", encoding="utf-8")
        surfaces_payload["skills"] = []
        (data_dir / "surfaces.json").write_text(json.dumps(surfaces_payload) + "\n", encoding="utf-8")
        bad_report = run_sync_check(workspace_root=self.root, include_site=True)
        self.assertEqual(bad_report["status"], "FAIL")
        joined = "\n".join(bad_report["mismatches"])
        self.assertIn("undeclared in website/data/manifest.json", joined)
        self.assertIn("sha256=", joined)
        self.assertIn("surfaces.json section 'skills'", joined)

    def test_doc_surface_parity_and_global_agents_ssot_guards(self) -> None:
        (self.root / "README.md").write_text(
            "Ships 99 modular skills, 99 logical CLI commands, 99 CLI subparsers, and 99 hook blocks.\n"
            "| **`v1.0.0`** | 2026-10-01 | 20 modular skills |\n",
            encoding="utf-8",
        )
        (self.root / "harness" / "rules").mkdir(parents=True, exist_ok=True)
        (self.root / "harness" / "rules" / "GLOBAL_AGENTS.md").write_text(
            "Run `./agyis test` or `python3 -m harness.cli test`.\n",
            encoding="utf-8",
        )
        (self.root / "GLOBAL_AGENTS.md").write_text("# Stale\n", encoding="utf-8")
        (self.root / "harness" / "skills" / "demo-skill").mkdir(parents=True, exist_ok=True)
        (self.root / "harness" / "skills" / "demo-skill" / "SKILL.md").write_text("---\nname: demo-skill\n---\n", encoding="utf-8")
        (self.root / "harness" / "hooks").mkdir(parents=True, exist_ok=True)
        (self.root / "harness" / "hooks" / "hooks.json").write_text('{"h1": {"PreToolUse": []}}\n', encoding="utf-8")

        report = run_sync_check(workspace_root=self.root, include_site=False)
        self.assertEqual(report["status"], "FAIL")
        joined = "\n".join(report["mismatches"])
        self.assertIn("claims 99 skills", joined)
        self.assertIn("claims 99 logical CLI commands", joined)
        self.assertIn("claims 99 CLI subparsers", joined)
        self.assertIn("claims 99 hook blocks", joined)
        self.assertNotIn("claims 20 skills", joined)
        self.assertIn("Stale root GLOBAL_AGENTS.md", joined)
        self.assertIn("leaks repo-local './agyis test'", joined)

    def test_repo_ci_workflows_use_shared_verify_reusable_workflow(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        verify_wf = repo_root / ".github" / "workflows" / "_verify.yml"
        ci_wf = repo_root / ".github" / "workflows" / "ci.yml"
        release_wf = repo_root / ".github" / "workflows" / "release.yml"
        self.assertTrue(verify_wf.is_file())
        self.assertIn("uses: ./.github/workflows/_verify.yml", ci_wf.read_text(encoding="utf-8"))
        self.assertIn("uses: ./.github/workflows/_verify.yml", release_wf.read_text(encoding="utf-8"))

    def test_classify_skill_category_covers_all_skill_taxonomy_branches(self) -> None:
        expected = {
            "agyis-stack-python": "stack",
            "agyis-stack-backend": "stack",
            "agyis-test-python": "testing",
            "agyis-test-harmonize": "testing",
            "re-ops": "re",
            "telemetry-sync": "telemetry",
            "agyis-audit-toolkit": "telemetry",
            "remote-ops": "ops",
            "sec-forensics": "ops",
            "agyis-harmonize": "workflow",
            "demo-skill": "workflow",
            "psl-audit-toolkit": "workflow",
        }
        for skill_name, category in expected.items():
            with self.subTest(skill=skill_name):
                self.assertEqual(classify_skill_category(skill_name), category)


if __name__ == "__main__":
    unittest.main()
