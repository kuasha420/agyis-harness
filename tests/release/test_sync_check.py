# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification suite for uplifted `sync_check` and CI/Release workflow gates (Track 4)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

import pytest

from harness.fleet.mcp_tools import FLEET_MCP_TOOL_NAMES
from harness.release.release_bump import _is_historically_frozen_html, plan_release_bump
from harness.release.ssot_common import (
    ASSET_QUERY_VER_MATCH_RE,
    ASSET_QUERY_VER_SUB_RE,
    count_cli_logical_subcommands_safe,
    count_cli_subcommands,
    count_live_tests_and_modules,
    is_historically_frozen_html as common_is_historically_frozen_html,
    read_json_safe,
    read_pyproject_meta,
    read_pyproject_release_meta,
    read_pyproject_version,
)
from harness.release.sync_check import (
    count_surface_inventory,
    format_sync_check_report,
    is_historically_frozen_html,
    run_sync_check,
)
from harness.release.sync_check_site import (
    build_website_surfaces_payload,
    check_website_bundles,
    classify_skill_category,
    count_fleet_mcp_tools,
    extract_re_commands,
)
from pipeline.export_website_metrics import export_website_surfaces_only
from pipeline.sync_ssot import is_frozen_path, run_sync_ssot

pytestmark = pytest.mark.unit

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

        self.assertIn("uv run --frozen python3 -m harness.cli verify --ci-static --include-site", verify_text)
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


class TestSSOTSyncAndFreeze(unittest.TestCase):
    """Verify SSOT engine, historical freeze, corpus coherence, ssot_common helpers, and sync_ssot."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_surfaces_payload_includes_expanded_inventory_and_re_commands(self) -> None:
        # Synthetic fixture verifies mechanism without pinning volatile live repo counters.
        _write(
            self.root,
            "pyproject.toml",
            '[project]\nname = "agyis-harness"\nversion = "2.2.0"\n',
        )
        _write(
            self.root,
            "harness/skills/alpha/SKILL.md",
            "---\nname: alpha\ndescription: Alpha skill\n---\n# Alpha\n",
        )
        _write(
            self.root,
            "harness/themes/dark.json",
            '{"name": "dark"}\n',
        )
        _write(
            self.root,
            "sidecars/board/sidecar.json",
            '{"name": "board"}\n',
        )
        _write(
            self.root,
            "harness/hooks/hooks.json",
            json.dumps({"hook_a": {"PreToolUse": []}, "hook_b": {"PostToolUse": []}}),
        )

        payload = build_website_surfaces_payload(
            self.root,
            live_tests=4012,
            live_modules=309,
            aff_score=100.0,
        )
        self.assertEqual(payload["release"]["version"], "2.2.0")
        self.assertEqual(payload["release"]["codename"], "X-Ray")
        self.assertEqual(payload["tests"], {"live_tests": 4012, "live_modules": 309})

        inv = payload["inventory"]
        expected_mcp = len(FLEET_MCP_TOOL_NAMES)
        expected_re = extract_re_commands()
        self.assertEqual(inv["fleet_mcp_tools"], expected_mcp)
        self.assertGreater(expected_mcp, 0)
        self.assertEqual(inv["re_subcommands"], len(expected_re))
        self.assertGreater(len(expected_re), 0)
        self.assertEqual(inv["skills_count"], 1)
        self.assertGreater(inv["roles_count"], 0)
        self.assertEqual(inv["agents_count"], 0)
        self.assertEqual(inv["hooks_count"], 2)
        self.assertEqual(inv["themes_count"], 1)
        self.assertEqual(inv["sidecars_count"], 1)
        self.assertEqual(inv["aff"], 100.0)

        re_cmds = payload["re_commands"]
        self.assertEqual(len(re_cmds), len(expected_re))
        names = {c["name"] for c in re_cmds}
        for expected in ("status", "decompile", "scan", "context"):
            self.assertIn(expected, names)

        self.assertEqual(count_fleet_mcp_tools(), expected_mcp)

    def test_corpus_generated_at_coherence_detects_split_brain_and_allows_legacy(self) -> None:
        data_dir = self.root / "website" / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        for name in ("overview.json", "eras.json", "models.json", "fleet_and_team.json", "deep_metrics.json"):
            (data_dir / name).write_text(json.dumps({"generated_at": "2026-12-16T00:00:00Z"}), encoding="utf-8")

        mismatches_legacy: list[str] = []
        check_website_bundles(self.root, mismatches_legacy)
        self.assertEqual(mismatches_legacy, [])

        for name in ("overview.json", "eras.json", "models.json", "fleet_and_team.json", "deep_metrics.json"):
            (data_dir / name).write_text(
                json.dumps({"corpus_generated_at": "2026-12-30T12:00:00Z"}),
                encoding="utf-8",
            )
        mismatches_ok: list[str] = []
        check_website_bundles(self.root, mismatches_ok)
        self.assertEqual(mismatches_ok, [])

        (data_dir / "eras.json").write_text(
            json.dumps({"corpus_generated_at": "2026-12-16T00:00:00Z"}),
            encoding="utf-8",
        )
        mismatches_bad: list[str] = []
        check_website_bundles(self.root, mismatches_bad)
        self.assertTrue(any("corpus_generated_at split-brain" in m for m in mismatches_bad))

    def test_frozen_historical_field_notes_exempt_from_sync_check_and_prose_bump(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "2.2.0"\n')
        _write(self.root, "plugin.json", '{"name": "agyis-harness", "version": "2.2.0"}\n')
        _write(
            self.root,
            "tests/test_dummy_ssot.py",
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n",
        )
        _write(
            self.root,
            "website/blog/agyis-v2-0-ga/index.html",
            (
                '<title>Agyis Harness 2.0.0 GA | Field Notes</title>\n'
                '<link rel="stylesheet" href="../../styles.css?v=2.1.6">\n'
                '<p>Shipped with 3,069 hermetic tests across 176 modules.</p>\n'
            ),
        )
        _write(
            self.root,
            "website/blog/custom-frozen/index.html",
            (
                '<body data-historical-freeze="true">\n'
                '<title>Agyis Harness 2.1.0 | Field Notes</title>\n'
                '<p>3,222 hermetic tests</p>\n'
                '</body>\n'
            ),
        )
        _write(
            self.root,
            "website/blog/index.html",
            (
                '<title>Field Notes | Agyis Harness 2.2.0</title>\n'
                '<link rel="stylesheet" href="../styles.css?v=2.2.0">\n'
            ),
        )
        _write(
            self.root,
            "website/xray/index.html",
            (
                '<title>X-Ray | Agyis Harness 2.2.0</title>\n'
                '<link rel="stylesheet" href="./xray.css?v=2.1.9">\n'
            ),
        )
        _write(
            self.root,
            "roadmap.md",
            '**Last Updated**: 2026-12-27 (`v2.1.6` baseline + `v2.2 "X-Ray"` on `develop`)\n'
            "- **8** `fleet_*` MCP tools and **16** RE commands\n",
        )

        self.assertTrue(is_historically_frozen_html("website/blog/agyis-v2-0-ga/index.html", ""))
        self.assertFalse(is_historically_frozen_html("website/blog/index.html", ""))

        report = run_sync_check(workspace_root=self.root, include_site=True, strict_v22=True)
        joined = "\n".join(report["mismatches"])
        self.assertNotIn("3,069", joined)
        self.assertNotIn("3,222", joined)
        self.assertNotIn("custom-frozen", joined)
        self.assertIn("website/blog/agyis-v2-0-ga/index.html:2 asset query '?v=2.1.6'", joined)
        self.assertIn("website/xray/index.html:2 asset query '?v=2.1.9'", joined)
        self.assertIn("claims 8 fleet_* MCP tools (live: 9)", joined)
        self.assertIn("claims 16 RE commands (live: 26)", joined)

        plan = plan_release_bump(self.root, "2.3.0", release_date="2027-01-15", skip_lock=True, skip_og=True, skip_changelog=True)
        by_path = {e.path: e for e in plan.edits}
        blog_edit = by_path["website/blog/agyis-v2-0-ga/index.html"]
        self.assertIn("Agyis Harness 2.0.0 GA", blog_edit.updated_text)
        self.assertIn("3,069 hermetic tests", blog_edit.updated_text)
        self.assertIn("styles.css?v=2.3.0", blog_edit.updated_text)
        self.assertIn("2027-01-15 (`v2.3.0` baseline", by_path["roadmap.md"].updated_text)

        self._assert_ssot_common_shared_helpers()

    def test_surfaces_only_never_overwrites_overview_or_advances_corpus_timestamp(self) -> None:
        out_dir = self.root / "website" / "data"
        out_dir.mkdir(parents=True, exist_ok=True)
        overview_orig = json.dumps({
            "generated_at": "2026-12-16T00:00:00Z",
            "corpus_generated_at": "2026-12-16T00:00:00Z",
            "totals": {"total_sessions": 6959},
        }, indent=2) + "\n"
        (out_dir / "overview.json").write_text(overview_orig, encoding="utf-8")
        (out_dir / "manifest.json").write_text(
            json.dumps({
                "schema_version": "1.2.0",
                "corpus_generated_at": "2026-12-16T00:00:00Z",
                "bundles": {},
            }),
            encoding="utf-8",
        )

        res = export_website_surfaces_only(out_dir=out_dir, repo_root=REPO_ROOT, preserve_overview=False)
        self.assertEqual(res["status"], "exported_surfaces_only")
        self.assertEqual((out_dir / "overview.json").read_text(encoding="utf-8"), overview_orig)

        manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], "1.2.0")
        self.assertEqual(manifest["corpus_generated_at"], "2026-12-16T00:00:00Z")
        self.assertIn("surfaces_generated_at", manifest)
        self.assertIn("xray.json", manifest["bundles"])
        self.assertIn("surfaces.json", manifest["bundles"])
        xray_bytes = (out_dir / "xray.json").read_bytes()
        self.assertEqual(manifest["bundles"]["xray.json"]["sha256"], hashlib.sha256(xray_bytes).hexdigest())

    def test_sync_ssot_updates_markers_metrics_cache_busters_partials_and_skips_frozen(self) -> None:
        _write(self.root, "pyproject.toml", '[project]\nname = "agyis-harness"\nversion = "2.2.0"\n')
        _write(
            self.root,
            "website/data/surfaces.json",
            json.dumps({
                "release": {"version": "2.2.0", "codename": "X-Ray"},
                "tests": {"live_tests": 4012, "live_modules": 309},
                "inventory": {"skills_count": 31, "fleet_mcp_tools": 9, "re_subcommands": 26},
            }),
        )
        _write(
            self.root,
            "website/data/overview.json",
            json.dumps({"totals": {"total_sessions": 6959, "total_steps": 1149426}}),
        )
        _write(
            self.root,
            "website/data/xray.json",
            json.dumps({
                "constants": {"code_index_warm_ms": 22.66, "peer_wakeup_latency_ms": 40},
                "compactor_benchmarks": {"summary": {"l3_saved_pct": 83.19, "l2_saved_pct": 97.79, "l1_saved_pct": 99.52}},
            }),
        )
        _write(
            self.root,
            "website/_partials/nav.html",
            '<nav><a href="{{root}}/"{{active_home}}>Home</a><span>{{version_tag}}</span></nav>\n',
        )
        _write(
            self.root,
            "website/index.html",
            (
                '<link rel="stylesheet" href="./styles.css?v=2.1.6">\n'
                '<!-- agyis:partial:nav root="." active="home" -->\n<nav>OLD</nav>\n<!-- /agyis:partial:nav -->\n'
                '<span data-metric="total_sessions">4,815</span>\n'
                '<span data-metric="code_index_warm_ms">27 ms</span>\n'
            ),
        )
        _write(
            self.root,
            "website/blog/old-post/index.html",
            '<link rel="stylesheet" href="../../styles.css?v=2.1.6">\n<span data-metric="total_sessions">1,000</span>\n',
        )
        _write(
            self.root,
            "README.md",
            "Tests: <!-- agyis:fact:live_tests -->3,000<!-- /agyis:fact --> | MCP: <!-- agyis:fact:fleet_mcp_tools -->8<!-- /agyis:fact -->\n",
        )

        drift = run_sync_ssot(self.root, apply=False)
        self.assertEqual(drift["status"], "DRIFT")
        self.assertEqual(len(drift["drifted"]), 2)
        self.assertIn("website/blog/old-post/index.html", drift["skipped_frozen"])

        applied = run_sync_ssot(self.root, apply=True)
        self.assertEqual(applied["status"], "SYNCED")
        self.assertEqual(len(applied["written"]), 2)

        idx = (self.root / "website" / "index.html").read_text(encoding="utf-8")
        self.assertIn("styles.css?v=2.2.0", idx)
        self.assertIn('href="./" aria-current="page"', idx)
        self.assertIn("<span>v2.2.0</span>", idx)
        self.assertIn('data-metric="total_sessions">6,959</span>', idx)
        self.assertIn('data-metric="code_index_warm_ms">22.66 ms</span>', idx)

        readme = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn("<!-- agyis:fact:live_tests -->4,012<!-- /agyis:fact -->", readme)
        self.assertIn("<!-- agyis:fact:fleet_mcp_tools -->9<!-- /agyis:fact -->", readme)

        old_post = (self.root / "website" / "blog" / "old-post" / "index.html").read_text(encoding="utf-8")
        self.assertIn("1,000", old_post)
        self.assertIn("?v=2.1.6", old_post)

        clean = run_sync_ssot(self.root, apply=False)
        self.assertEqual(clean["status"], "SYNCED")
        self.assertEqual(clean["drifted"], [])

    def _assert_ssot_common_shared_helpers(self) -> None:
        self.assertIs(is_historically_frozen_html, common_is_historically_frozen_html)
        self.assertIs(_is_historically_frozen_html, common_is_historically_frozen_html)

        self.assertTrue(common_is_historically_frozen_html("website/blog/post-a/index.html", ""))
        self.assertFalse(common_is_historically_frozen_html("website/blog/index.html", ""))
        self.assertFalse(common_is_historically_frozen_html("website/blog/posts/a.md", ""))
        self.assertTrue(common_is_historically_frozen_html("website/blog/posts/a.md", "", include_blog_posts_dir=True))
        self.assertTrue(is_frozen_path("website/blog/posts/a.md", ""))
        self.assertTrue(common_is_historically_frozen_html("website/custom.html", '<body data-historical-freeze="true">'))

        sample_html = '<link href="app.css?v=2.2.1"><script src="main.js?v=2.3.0-rc1"></script>'
        found = [m.group("ver") for m in ASSET_QUERY_VER_MATCH_RE.finditer(sample_html)]
        self.assertEqual(found, ["2.2.1", "2.3.0-rc1"])
        rewritten = ASSET_QUERY_VER_SUB_RE.sub(r"\g<1>3.0.0\g<2>", sample_html)
        self.assertEqual(rewritten, '<link href="app.css?v=3.0.0"><script src="main.js?v=3.0.0"></script>')

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            self.assertEqual(read_json_safe(tmp_root / "missing.json"), {})
            _write(tmp_root, "bad.json", "{not json")
            self.assertEqual(read_json_safe(tmp_root / "bad.json"), {})
            _write(tmp_root, "arr.json", "[1, 2]")
            self.assertEqual(read_json_safe(tmp_root / "arr.json"), {})
            _write(tmp_root, "ok.json", '{"k": 1}')
            self.assertEqual(read_json_safe(tmp_root / "ok.json"), {"k": 1})

            _write(tmp_root, "pyproject.toml", '[project]\nname = "demo-pkg"\nversion = "2.5.0"\n')
            self.assertEqual(read_pyproject_meta(tmp_root), ("2.5.0", "demo-pkg"))
            self.assertEqual(read_pyproject_version(tmp_root), "2.5.0")
            self.assertEqual(
                read_pyproject_release_meta(tmp_root, codename_by_minor={"2.5": "Cobalt"}),
                {"version": "2.5.0", "codename": "Cobalt"},
            )

            subparsers, logical = count_cli_subcommands()
            self.assertGreater(logical, 0)
            self.assertGreaterEqual(subparsers, logical)
            self.assertEqual(count_cli_logical_subcommands_safe(), logical)

            _write(
                tmp_root,
                "tests/test_sample_unit.py",
                "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n",
            )
            t_count, m_count = count_live_tests_and_modules(tmp_root / "tests", tmp_root)
            self.assertEqual((t_count, m_count), (2, 1))


from hypothesis import HealthCheck, given, settings, strategies as st
import re as _re

from harness.release.ssot_common import FROZEN_HTML_MARKER, SEMVER_PATTERN

_SEMVER_FULL_RE = _re.compile(rf"^{SEMVER_PATTERN}$")
_VALID_SEMVER_ST = st.builds(
    lambda maj, mn, pat, pre: f"{maj}.{mn}.{pat}{pre}",
    st.integers(min_value=0, max_value=99),
    st.integers(min_value=0, max_value=99),
    st.integers(min_value=0, max_value=99),
    st.one_of(
        st.just(""),
        st.integers(min_value=0, max_value=20).map(lambda n: f"-rc{n}"),
        st.integers(min_value=0, max_value=20).map(lambda n: f"-dev{n}"),
    ),
)
_ASSET_EXT_ST = st.sampled_from(["css", "js"])
_ASSET_ATTR_ST = st.sampled_from(["href", "src"])
_PATH_ST = st.one_of(
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-_/", min_size=1, max_size=30),
    st.from_regex(r"website/blog/[a-z0-9-]{1,12}/index\.html", fullmatch=True),
    st.just("website/blog/index.html"),
    st.just("website/index.html"),
)


@pytest.mark.unit
class TestSsotCommonProperties(unittest.TestCase):
    """Hypothesis property-based invariants for ssot_common helpers and regexes."""

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(rel_path=_PATH_ST, body=st.text(max_size=120))
    def test_frozen_html_predicate_determinism_and_monotonicity(self, rel_path: str, body: str) -> None:
        first = common_is_historically_frozen_html(rel_path, body)
        second = common_is_historically_frozen_html(rel_path, body)
        self.assertIs(first, second)
        marked = f'<body {FROZEN_HTML_MARKER}>{body}</body>'
        self.assertTrue(common_is_historically_frozen_html(rel_path, marked))

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(
        old_ver=_VALID_SEMVER_ST,
        new_ver=_VALID_SEMVER_ST,
        attr=_ASSET_ATTR_ST,
        ext=_ASSET_EXT_ST,
        stem=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-_", min_size=1, max_size=12),
    )
    def test_asset_query_version_substitution_idempotent(
        self, old_ver: str, new_ver: str, attr: str, ext: str, stem: str
    ) -> None:
        html = f'<tag {attr}="assets/{stem}.{ext}?v={old_ver}">'
        once = ASSET_QUERY_VER_SUB_RE.sub(rf"\g<1>{new_ver}\g<2>", html)
        twice = ASSET_QUERY_VER_SUB_RE.sub(rf"\g<1>{new_ver}\g<2>", once)
        self.assertEqual(once, twice)
        matches = [m.group("ver") for m in ASSET_QUERY_VER_MATCH_RE.finditer(once)]
        self.assertEqual(matches, [new_ver])

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(ver=_VALID_SEMVER_ST)
    def test_semver_pattern_accepts_valid_semver(self, ver: str) -> None:
        self.assertIsNotNone(_SEMVER_FULL_RE.fullmatch(ver))

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(garbage=st.text(alphabet="abcdefghijklmnopqrstuvwxyz !@#$%^&*()", max_size=30))
    def test_semver_pattern_rejects_non_version_garbage(self, garbage: str) -> None:
        self.assertIsNone(_SEMVER_FULL_RE.fullmatch(garbage))


if __name__ == "__main__":
    unittest.main()
