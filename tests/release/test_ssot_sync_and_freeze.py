# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for expanded SSOT surfaces, historical freeze, release_bump, and sync_ssot."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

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
from harness.release.sync_check import is_historically_frozen_html, run_sync_check
from harness.release.sync_check_site import (
    build_website_surfaces_payload,
    check_website_bundles,
    count_fleet_mcp_tools,
    extract_re_commands,
)
from pipeline.export_website_metrics import export_website_surfaces_only
from pipeline.sync_ssot import is_frozen_path, run_sync_ssot

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write(base: Path, rel: str, content: str) -> Path:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="\n")
    return target


class TestSSOTSyncAndFreeze(unittest.TestCase):
    """Verify Wave 1 SSOT engine, historical freeze, corpus coherence, and sync_ssot."""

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

        # All sharing the same corpus_generated_at passes.
        for name in ("overview.json", "eras.json", "models.json", "fleet_and_team.json", "deep_metrics.json"):
            (data_dir / name).write_text(
                json.dumps({"corpus_generated_at": "2026-12-30T12:00:00Z"}),
                encoding="utf-8",
            )
        mismatches_ok: list[str] = []
        check_website_bundles(self.root, mismatches_ok)
        self.assertEqual(mismatches_ok, [])

        # One stale corpus_generated_at triggers split-brain failure.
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
        # Frozen prose & test counts must NOT be flagged.
        self.assertNotIn("3,069", joined)
        self.assertNotIn("3,222", joined)
        self.assertNotIn("custom-frozen", joined)
        # Asset ?v= mismatches and stale fleet/RE counts MUST be flagged.
        self.assertIn("website/blog/agyis-v2-0-ga/index.html:2 asset query '?v=2.1.6'", joined)
        self.assertIn("website/xray/index.html:2 asset query '?v=2.1.9'", joined)
        self.assertIn("claims 8 fleet_* MCP tools (live: 9)", joined)
        self.assertIn("claims 16 RE commands (live: 26)", joined)

        # release_bump updates ?v= on frozen posts & roadmap.md:11, never mutating prose.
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

        # Second check is cleanly synced with zero drift.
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


if __name__ == "__main__":
    unittest.main()
