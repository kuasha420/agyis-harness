# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification suite for Track A (`harness/ux/widgets.py`, `pills.py`, HTML assets)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

from harness import cli as harness_cli  # noqa: E402
from harness.commands import doctor as cmd_doctor_mod  # noqa: E402
from harness.commands import remote as cmd_remote_mod  # noqa: E402
from harness.commands import skills as cmd_skills_mod  # noqa: E402
from harness.commands import status as cmd_status_mod  # noqa: E402
from harness.hooks import command_safety_hook, drift_validators  # noqa: E402
from harness.re import address as re_address  # noqa: E402
from harness.re import cache as re_cache  # noqa: E402
from harness.re import daemon as re_daemon  # noqa: E402
from harness.re import decompile as re_decompile  # noqa: E402
from harness.runtime import doctor as runtime_doctor  # noqa: E402
from harness.skills import DEFAULT_SKILLS_DIR, get_skill  # noqa: E402
from harness.ux import (  # noqa: E402
    conversation_pill,
    customization_pill,
    is_desktop_surface,
    load_ux_asset,
    normalize_crosstalk_view_data,
    render_cli_fallback,
    render_crosstalk_widget,
    render_pill_strip,
    sidecar_pill,
)
from tests.helpers.fixtures import require_node  # noqa: E402

pytestmark = pytest.mark.unit


class TestUXAssetsAndWidgets(unittest.TestCase):
    """Validates externalized Generative UI templates, schema safety, and CLI fallbacks."""

    def test_templates_load_via_importlib_and_obey_generative_ui_rules(self) -> None:
        for fname in ("crosstalk_preflight.html", "crosstalk_constellation.html"):
            html = load_ux_asset(fname)
            self.assertIn(
                '<script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>',
                html,
                fname,
            )
            self.assertIn('<body class="bg-transparent text-[var(--foreground)] antialiased p-0 m-0">', html, fname)
            self.assertIn("var(--foreground)", html, fname)
            self.assertIn("var(--card-border)", html, fname)
            self.assertIn("var(--primary)", html, fname)
            self.assertIn("window.addEventListener(\"themechange\"", html, fname)
            self.assertIn("classList.contains(\"light\")", html, fname)
            self.assertIn('id="crosstalk-data"', html, fname)
            self.assertIn("__CROSSTALK_VIEW_DATA__", html, fname)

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
                self.assertNotIn(forbidden, lower, f"{fname} violated constraint: {forbidden}")

            external_urls = [
                u for u in re.findall(r'https?://[^\s"\'<>]+', html)
                if u != "http://www.w3.org/2000/svg"
            ]
            self.assertEqual(
                external_urls,
                ["https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"],
                f"Unexpected external URL in {fname}: {external_urls}",
            )

        with self.assertRaises(ValueError):
            load_ux_asset("../pills.py")

    def test_xss_script_breakout_is_escaped_in_embedded_json(self) -> None:
        evil = '</script><script>alert("xss")</script><!-- &'
        evil_excerpt = f"{evil} mid\u2028line\u2029end"
        view = {
            "goal": {"title": evil, "line": "Check escaping"},
            "route": {"from_project": "repo-a", "to_project": "repo-b", "to_branch": evil},
            "redaction": {
                "tokens_scrubbed": 1,
                "blocked_files": [evil],
                "excerpt_preview": evil_excerpt,
                "cli_command": "agyis crosstalk status",
            },
            "entities": [
                {
                    "id": "conv-1234",
                    "title": evil,
                    "outcome": "active",
                    "surface": "desktop",
                    "activity": evil,
                    "refs": [{"label": "#step-1", "target": "#step-1"}],
                }
            ],
        }
        res = render_crosstalk_widget(view, mode="constellation", surface="desktop")
        html = res["html"]
        self.assertNotIn('</script><script>alert("xss")', html)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("\u2028", html)
        self.assertNotIn("\u2029", html)

        match = re.search(
            r'<script type="application/json" id="crosstalk-data">(.*?)</script>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        parsed = json.loads(match.group(1))
        self.assertEqual(parsed["goal"]["title"], evil)
        self.assertEqual(parsed["entities"][0]["title"], evil)
        self.assertEqual(parsed["redaction"]["excerpt_preview"], evil_excerpt)

    def test_preflight_widget_desktop_and_cli_fallback_fidelity(self) -> None:
        view = {
            "goal": {"title": "Handoff auth refactor", "line": "Move contract sync to purrmission"},
            "route": {
                "from_project": "agyis-harness",
                "from_branch": "feat/v1-2-0-crosstalk",
                "from_cid": "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb",
                "to_project": "purrmission",
                "to_branch": "master",
                "visibility": "Private -> OSS",
                "hop": 1,
                "max_hops": 2,
                "intent": "handoff",
            },
            "redaction": {
                "tokens_scrubbed": 2,
                "paths_anonymized": 4,
                "blocked_files": [".dirtyroom/secret.md"],
                "warnings": ["Home paths anonymized"],
                "passed": True,
                "excerpt_preview": "Sanitized summary excerpt",
                "cli_command": "agyis crosstalk handoff --to purrmission",
            },
            "artifacts": [{"label": "Checkpoint cp_01", "path": ".agents/artifacts/crosstalk/in.json"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            desktop_res = render_crosstalk_widget(
                view,
                mode="preflight",
                artifact_dir=Path(tmp),
                surface="desktop",
            )
            self.assertTrue(desktop_res["is_desktop"])
            self.assertEqual(desktop_res["suggested_filename"], "crosstalk_preflight.html")
            expected_uri = (Path(tmp).resolve() / "crosstalk_preflight.html").as_uri()
            self.assertEqual(desktop_res["embed_hint"], f'<agent-embed src="{expected_uri}"></agent-embed>')
            self.assertNotIn("height=", desktop_res["embed_hint"])
            self.assertIn("Private -> OSS", desktop_res["fallback_markdown"])
            self.assertIn("Hop 1/2", desktop_res["fallback_markdown"])
            self.assertIn(".dirtyroom/secret.md", desktop_res["fallback_markdown"])

            cli_res = render_crosstalk_widget(
                view,
                mode="preflight",
                artifact_dir=Path(tmp),
                surface="cli",
            )
            self.assertFalse(cli_res["is_desktop"])
            self.assertEqual(cli_res["embed_hint"], "")
            self.assertIn("agyis crosstalk handoff --to purrmission", cli_res["fallback_markdown"])
            self.assertNotIn("conversation://", cli_res["fallback_markdown"])

        with self.assertRaises(ValueError):
            render_crosstalk_widget(view, mode="unknown", surface="cli")

    def test_constellation_schema_citation_enforcement_and_ranking(self) -> None:
        view = {
            "version": "1.0",
            "goal": {"title": "Fleet Crosstalk Status", "line": "Unified Desktop + CLI threads"},
            "entities": [
                {
                    "id": "unverified-done-1",
                    "title": "Claimed done without ref",
                    "outcome": "done",
                    "surface": "cli",
                    "project": "repo-a",
                    "refs": [],
                },
                {
                    "id": "verified-done-2",
                    "title": "Verified wheel build",
                    "outcome": "done",
                    "surface": "desktop",
                    "project": "repo-b",
                    "generation": 2,
                    "hop": 1,
                    "max_hops": 2,
                    "refs": [{"label": "2695/2695 pass", "target": "#step-42"}],
                },
                {
                    "id": "blocked-3",
                    "title": "Resolve port collision",
                    "outcome": "blocked",
                    "surface": "cli",
                    "project": "repo-c",
                    "refs": [{"seq": 9}],
                },
                {
                    "id": "active-4",
                    "title": "Run Track A builder",
                    "outcome": "active",
                    "surface": "desktop",
                    "project": "repo-d",
                    "archived": False,
                    "refs": [{"label": "#step-15", "target": "#step-15"}],
                },
            ],
            "threads": [
                {"id": "t-1", "title": "Thread missing ref", "outcome": "verified", "refs": []},
            ],
            "edges": [{"from": "blocked-3", "to": "verified-done-2", "kind": "handoff", "hop": 1}],
            "attention": [
                {"id": "a-fyi", "kind": "fyi", "title": "FYI notice", "refs": []},
                {"id": "a-fail", "kind": "failure", "title": "Build failure", "refs": ["#step-3"]},
                {"id": "a-dec", "kind": "decision", "title": "Confirm OSS handoff", "refs": ["redaction#1"]},
            ],
        }
        res = render_crosstalk_widget(view, mode="constellation", artifact_dir="/tmp/brain/c1", surface="desktop")
        payload = res["json_payload"]

        for key in ("version", "mode", "goal", "entities", "threads", "edges", "redaction", "attention", "links"):
            self.assertIn(key, payload)

        # Ranking: decision > failure > fyi
        self.assertEqual([a["kind"] for a in payload["attention"]], ["decision", "failure", "fyi"])

        # Outcome order: blocked -> active -> idle -> done; unverified "done" downgraded to idle
        by_id = {ent["id"]: ent for ent in payload["entities"]}
        self.assertEqual(by_id["unverified-done-1"]["outcome"], "idle")
        self.assertTrue(by_id["unverified-done-1"]["unverified_claim"])
        self.assertEqual(by_id["verified-done-2"]["outcome"], "done")
        self.assertFalse(by_id["verified-done-2"]["unverified_claim"])
        self.assertEqual(payload["threads"][0]["outcome"], "idle")
        self.assertTrue(payload["threads"][0]["unverified_claim"])
        self.assertEqual([ent["outcome"] for ent in payload["entities"]], ["blocked", "active", "idle", "done"])

        # >= 4 distinct projects switches Constellation embed_hint to standalone artifact link
        self.assertTrue(res["embed_hint"].startswith("[Crosstalk Constellation](file://"))

        # CLI fallback preserves unverified downgrade and emits agy --conversation hints
        cli_md = render_cli_fallback(view, mode="constellation", surface="cli")
        self.assertIn("IDLE/UNVERIFIED", cli_md)
        self.assertIn("agy --conversation verified-done-2", cli_md)
        self.assertIn("[DECISION] Confirm OSS handoff (ref: redaction#1)", cli_md)
        self.assertNotIn("conversation://", cli_md)

        # Desktop CLI fallback emits clickable conversation:// pills
        desktop_md = render_cli_fallback(view, mode="constellation", surface="desktop")
        self.assertIn("[Verified wheel build](conversation://verified-done-2)", desktop_md)


class TestUXPillsAndSurfaceDetection(unittest.TestCase):
    """Validates deep-link pill builders, ID guards, and surface precedence."""

    def test_surface_detection_precedence(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(is_desktop_surface())
            self.assertTrue(is_desktop_surface("desktop"))
            self.assertFalse(is_desktop_surface("cli"))

        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": "/home/u/.gemini/antigravity"}, clear=True):
            self.assertTrue(is_desktop_surface())
            self.assertFalse(is_desktop_surface("cli"))

        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": "/home/u/.gemini/antigravity-cli"}, clear=True):
            self.assertFalse(is_desktop_surface())
            self.assertTrue(is_desktop_surface("desktop"))

        with patch.dict(
            os.environ,
            {
                "ANTIGRAVITY_APP_DATA_DIR": "/home/u/.gemini/antigravity-cli",
                "AGYIS_UX_SURFACE": "desktop",
            },
            clear=True,
        ):
            self.assertTrue(is_desktop_surface())

        with self.assertRaises(ValueError):
            is_desktop_surface("invalid-surface")

    def test_pill_builders_and_validation(self) -> None:
        cid = "4eacf503-1111-4222-8333-abcdef123456"
        self.assertEqual(
            conversation_pill(cid, "Verify [v1]\nRelease", surface="desktop"),
            f"[Verify (v1) Release](conversation://{cid})",
        )
        self.assertEqual(
            conversation_pill(cid, "Verify", surface="desktop", include_cli_hint=True),
            f"[Verify](conversation://{cid}) (`agy --conversation {cid}`)",
        )
        self.assertEqual(
            conversation_pill(cid, None, surface="cli"),
            f"Thread 4eacf503 (`agy --conversation {cid}`)",
        )
        self.assertEqual(
            customization_pill("agyis-harness", "Agyis Harness", surface="desktop"),
            "[Agyis Harness](customization://agyis-harness)",
        )
        self.assertEqual(
            customization_pill("-1870732469773246571", "Legacy Plugin", surface="cli"),
            "Legacy Plugin (plugin dir: `-1870732469773246571`)",
        )
        self.assertEqual(
            sidecar_pill("swarm/board", "/", "Swarm Board", surface="desktop"),
            "[Swarm Board](sidecar://swarm/board/)",
        )
        self.assertEqual(
            sidecar_pill("my-plugin/panel", "/host.html?view=auxpane", "Panel", surface="desktop"),
            "[Panel](sidecar://my-plugin/panel/host.html?view=auxpane)",
        )
        self.assertEqual(
            sidecar_pill("my-panel", "/", "Panel", surface="cli"),
            "Panel (sidecar: `my-panel/`)",
        )
        self.assertEqual(render_pill_strip(["A", "", "B"]), "A · B")

        for bad_cid in ("", " ", "../secret", "-flag", "a/b", "a b", "id?q=1", "id\nx"):
            with self.assertRaises(ValueError):
                conversation_pill(bad_cid, "Bad")

        for bad_dir in ("", ".", "..", "a/b", "../x", "dir name"):
            with self.assertRaises(ValueError):
                customization_pill(bad_dir, "Bad")

        for bad_sidecar, bad_view in (
            ("a/b/c", "/"),
            ("../bad", "/"),
            ("swarm/board", "../etc"),
            ("swarm/board", "javascript:alert(1)"),
        ):
            with self.assertRaises(ValueError):
                sidecar_pill(bad_sidecar, bad_view, "Bad")

    def test_normalize_drops_unsafe_entity_links_without_crashing(self) -> None:
        normalized = normalize_crosstalk_view_data(
            {
                "entities": [
                    {"id": "../bad-id", "title": "Unsafe", "outcome": "active"},
                    {"id": "good-id-1", "title": "Safe", "outcome": "active"},
                ]
            },
            mode="constellation",
            surface="desktop",
        )
        self.assertEqual(len(normalized["links"]), 1)
        self.assertEqual(normalized["links"][0]["id"], "good-id-1")
        self.assertEqual(normalized["entities"][0]["id"], "")
        self.assertEqual(normalized["entities"][0]["cli_command"], "")

    def test_unsafe_link_schemes_dropped_and_constellation_fallback_id_guarded(self) -> None:
        normalized = normalize_crosstalk_view_data(
            {
                "entities": [
                    {"id": "../traversal", "cli_command": "agy --conversation ../traversal", "title": "Bad", "outcome": "idle"},
                ],
                "links": [
                    {"kind": "web", "label": "JS", "uri": "javascript:alert(1)"},
                    {"kind": "web", "label": "Data", "uri": "data:text/html,<script>alert(1)</script>"},
                    {"kind": "web", "label": "VBS", "uri": "vbscript:msgbox(1)"},
                    {"kind": "web", "label": "EvilMD", "uri": "https://example.com", "markdown": "[X](javascript:alert(1))"},
                    {"kind": "web", "label": "HTTPS", "uri": "https://example.com/docs"},
                    {"kind": "web", "label": "File", "uri": "file:///tmp/report.html"},
                    {"kind": "web", "label": "Agyis", "uri": "agyis://status"},
                    {"kind": "conversation", "id": "conv-safe-9", "label": "Safe"},
                ],
            },
            mode="constellation",
            surface="desktop",
        )
        self.assertEqual(normalized["entities"][0]["id"], "")
        self.assertEqual(normalized["entities"][0]["cli_command"], "")
        uris = [lnk["uri"] for lnk in normalized["links"]]
        self.assertEqual(
            uris,
            [
                "https://example.com",
                "https://example.com/docs",
                "file:///tmp/report.html",
                "agyis://status",
                "conversation://conv-safe-9",
            ],
        )
        self.assertEqual(normalized["links"][0]["markdown"], "EvilMD")
        html = load_ux_asset("crosstalk_constellation.html")
        self.assertIn('/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(rawId)', html)
        self.assertIn('!rawId.includes("..")', html)
        self.assertIn('getAttribute("data-theme")', html)
        self.assertIn("prefers-color-scheme: light", html)
        self.assertIn('getPropertyValue("--background")', html)
        self.assertIn("MutationObserver", html)
        self.assertIn("createElementNS", html)
        self.assertIn('id="ct-graph-wrap"', html)
        self.assertIn("#8a5a00", html)
        self.assertNotIn("#bca136", html)
        self.assertIn("Object.create(null)", html)
        self.assertIn("Object.keys(hopBuckets)", html)
        self.assertIn("MAX_SVG_NODES = 40", html)
        self.assertIn("MAX_SVG_EDGES = 80", html)
        self.assertIn("Math.floor(rawHop)", html)
        self.assertIn("omitted", html)
        self.assertIn("dataset.agyisTheme", html)


PLATFORM_SKILL_MAX_BYTES = 24576
WAVE3_SKILLS = (
    "agent-builder",
    "agyis-audit-toolkit",
    "agyis-harmonize",
    "audio-ops",
    "code-review",
    "db-ops",
    "display-ops",
    "git-worktree-ops",
    "media-ops",
    "re-ops",
    "remote-ops",
    "sec-forensics",
    "specialist-roles",
    "storage-ops",
    "subagent-router",
)


def _gfm_heading_slug(text: str) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"\s", "-", cleaned)


def _extract_markdown_headings(lines: list[str]) -> list[tuple[int, int, str, str]]:
    headings: list[tuple[int, int, str, str]] = []
    in_fence = False
    fence_char = ""
    slug_counts: dict[str, int] = {}
    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            continue
        if in_fence:
            continue
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if not match:
            continue
        level = len(match.group(1))
        raw_text = re.sub(r"\s+#+\s*$", "", match.group(2)).strip()
        base_slug = _gfm_heading_slug(raw_text)
        seen = slug_counts.get(base_slug, 0) + 1
        slug_counts[base_slug] = seen
        slug = base_slug if seen == 1 else f"{base_slug}-{seen - 1}"
        headings.append((idx, level, raw_text, slug))
    return headings


class TestWave3SkillsUxAndToc(unittest.TestCase):
    """Validates Wave 3 skills: <24KB budget, ToC integrity, and Tiered Native UX."""

    def test_wave3_skills_size_toc_and_tiered_ux(self) -> None:
        for skill_name in WAVE3_SKILLS:
            with self.subTest(skill=skill_name):
                skill_md = DEFAULT_SKILLS_DIR / skill_name / "SKILL.md"
                self.assertTrue(skill_md.is_file())
                self.assertLess(skill_md.stat().st_size, PLATFORM_SKILL_MAX_BYTES)

                lines = skill_md.read_text(encoding="utf-8").splitlines()
                headings = _extract_markdown_headings(lines)
                toc_entries = [h for h in headings if h[1] == 2 and h[2] == "Table of Contents"]
                self.assertEqual(len(toc_entries), 1, f"{skill_name} must have exactly one ## Table of Contents")

                toc_start = toc_entries[0][0] + 1
                toc_end = len(lines)
                for idx in range(toc_start, len(lines)):
                    stripped = lines[idx].strip()
                    if stripped == "---" or stripped.startswith("## "):
                        toc_end = idx
                        break

                toc_block = "\n".join(lines[toc_start:toc_end])
                anchors = re.findall(r"\[[^\]]+\]\(#([^)\s]+)\)", toc_block)
                self.assertGreater(len(anchors), 0)

                all_slugs = {h[3] for h in headings}
                for anchor in anchors:
                    self.assertIn(anchor, all_slugs, f"{skill_name} broken ToC anchor #{anchor}")

                h2_slugs = {h[3] for h in headings if h[1] == 2 and h[2] != "Table of Contents"}
                self.assertEqual(sorted(h2_slugs - set(anchors)), [], f"{skill_name} ToC missing H2 headings")

                spec = get_skill(skill_name)
                self.assertIsNotNone(spec)
                assert spec is not None
                for token in ("<agent-embed", "conversation://", "file://", "agyis status --widget", "--surface cli"):
                    self.assertIn(token, spec.body, f"{skill_name} missing Tiered UX token {token}")


class TestCliBrokenPipeAndBadges(unittest.TestCase):
    """Verifies BrokenPipeError clean shutdown and standardized theme.badge FAIL paths."""

    def test_cli_main_handles_broken_pipe_cleanly(self) -> None:
        broken_stdout = MagicMock()
        broken_stdout.write.side_effect = BrokenPipeError(32, "Broken pipe")
        broken_stdout.flush.side_effect = BrokenPipeError(32, "Broken pipe")
        with patch("sys.stdout", broken_stdout):
            code = harness_cli.main(["skills"])
        self.assertEqual(code, 0)

    def test_cli_subprocess_broken_pipe_exits_zero_without_traceback(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-m", "harness.cli", "skills"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdout is not None and proc.stderr is not None
        # Read a single byte then close downstream pipe immediately
        proc.stdout.read(1)
        proc.stdout.close()
        stderr_data = proc.stderr.read().decode("utf-8", errors="replace")
        proc.stderr.close()
        rc = proc.wait(timeout=10)
        self.assertEqual(rc, 0, f"Unexpected rc={rc}, stderr={stderr_data!r}")
        self.assertNotIn("BrokenPipeError", stderr_data)
        self.assertNotIn("Traceback", stderr_data)

    def test_remote_and_skills_errors_use_theme_badge_fail(self) -> None:
        err_remote = io.StringIO()
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), patch("sys.stderr", err_remote):
            rc1 = cmd_remote_mod.cmd_remote(argparse.Namespace(remote_cmd=None))
            rc2 = cmd_remote_mod.cmd_remote(
                argparse.Namespace(remote_cmd="script", script="/nonexistent/script_xyz.sh")
            )
        self.assertEqual(rc1, 1)
        self.assertEqual(rc2, 1)
        self.assertIn("✕ Usage: agyis remote", err_remote.getvalue())
        self.assertIn("✕ Local script not found:", err_remote.getvalue())

        err_skills = io.StringIO()
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), patch("sys.stderr", err_skills):
            rc3 = cmd_skills_mod.cmd_skills(argparse.Namespace(name="__definitely_missing_skill_xyz__"))
        self.assertEqual(rc3, 1)
        self.assertIn("✕ Skill '__definitely_missing_skill_xyz__' not found.", err_skills.getvalue())


class TestDoctorAlignmentAndConsolidation(unittest.TestCase):
    """Verifies Doctor column alignment, single --heal helper, and clean doctor imports."""

    def test_doctor_status_rows_align_consistently_at_width_21(self) -> None:
        sample_audit = {
            "os_family": "linux",
            "hermetic_python_available": "/fake/uv/python3",
            "cli_binary": {
                "status": "OK",
                "agyis_status": "OK",
                "agyis_path": "/usr/local/bin/agyis",
            },
            "stale_psl_shims": {"status": "OK", "details": "No stale shims"},
            "duplicate_skills": {"status": "OK", "details": "0 duplicates"},
            "database_port_conflicts": {"status": "OK", "port": 5432, "details": "Available"},
            "tiers": {},
            "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 0},
        }
        out = io.StringIO()
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), patch("sys.stdout", out):
            runtime_doctor.print_cli_report(sample_audit)
        lines = out.getvalue().splitlines()
        badge_cols = [
            line.index("[PASS]")
            for line in lines
            if any(k in line for k in ("Agyis Launcher:", "Stale PSL Shims:", "Duplicate Skills:", "Database Port (5432):"))
        ]
        self.assertEqual(len(badge_cols), 4)
        self.assertEqual(len(set(badge_cols)), 1, f"Staggered badge columns: {badge_cols}")

    def test_doctor_and_status_commands_drop_psl_doctor_alias(self) -> None:
        self.assertFalse(hasattr(cmd_doctor_mod, "psl_doctor"))
        self.assertFalse(hasattr(cmd_status_mod, "psl_doctor"))
        self.assertTrue(hasattr(runtime_doctor, "execute_doctor_cli"))

    def test_execute_doctor_cli_shared_heal_flow_preserves_stale_psl_shims_key(self) -> None:
        fake_audit = {
            "os_family": "linux",
            "stale_psl_shims": {"status": "OK", "stale_shims": []},
            "tiers": {},
            "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 0},
        }
        run_calls = []
        heal_calls = []

        def _fake_run(*args, **kwargs):
            run_calls.append(kwargs)
            return dict(fake_audit)

        def _fake_heal(*args, **kwargs):
            heal_calls.append(args)
            return ["healed-x"]

        out = io.StringIO()
        with patch("harness.runtime.doctor.run_doctor", side_effect=_fake_run), \
             patch("harness.runtime.doctor.heal_environment", side_effect=_fake_heal), \
             contextlib.redirect_stdout(out):
            code = cmd_doctor_mod.cmd_doctor(argparse.Namespace(heal=True, json=True, matrix=None))
        self.assertEqual(code, 0)
        self.assertEqual(len(run_calls), 2)
        self.assertEqual(len(heal_calls), 1)
        payload = json.loads(out.getvalue())
        self.assertIn("stale_psl_shims", payload)
        self.assertEqual(len(payload["heal_actions"]), 1)
        self.assertIn("healed", payload["heal_actions"][0])


class TestRePrefixesAndHookCleanup(unittest.TestCase):
    """Verifies RE CLI themed badges, drift_validators copy, and command_safety_hook cleanup."""

    def test_re_modules_have_no_legacy_ascii_prefixes(self) -> None:
        for mod in (re_address, re_decompile, re_daemon, re_cache):
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertNotRegex(src, r"\[[!*+]\]", f"Legacy prefix remained in {mod.__name__}")

    def test_re_cache_and_daemon_cli_emit_themed_badges(self) -> None:
        out_cache = io.StringIO()
        with tempfile.TemporaryDirectory() as td, \
             patch.dict(os.environ, {"NO_COLOR": "1", "AGYIS_DIRTYROOM": td}, clear=False), \
             patch("harness.re.cache.get_dirtyroom_root", return_value=Path(td)), \
             patch("sys.stdout", out_cache):
            rc = re_cache.cmd_cache(argparse.Namespace(cache_action="clear", type="all", dry_run=True, json=False))
        self.assertEqual(rc, 0)
        self.assertIn("[DRY-RUN] Would clear", out_cache.getvalue())
        self.assertNotIn("[+]", out_cache.getvalue())

        err_daemon = io.StringIO()
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), patch("sys.stderr", err_daemon):
            rc_d = re_daemon.cmd_daemon(argparse.Namespace(daemon_action="bogus", json=False))
        self.assertEqual(rc_d, 1)
        self.assertIn("✕ Unknown daemon action 'bogus'", err_daemon.getvalue())

    def test_drift_validators_and_command_safety_hook_copy_and_imports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = drift_validators.check_ledger_cluster_tables(
                "operator_ledger.md",
                "| Node | Hardware Role | Status |\n| :--- | :--- | :--- |\n| @desktop | Anchor | ACTIVE |\n",
                conv_id="wave3-copy-test",
                state_dir=Path(td),
            )
            self.assertIsNotNone(res)
            assert res is not None
            self.assertIn("agyis checkpoint generate --json", res["reason"])
            self.assertIn("agyis status --json", res["reason"])
            self.assertNotIn("knot ledger generate", res["reason"])

            ok = drift_validators.record_telemetry_proof(
                "agyis checkpoint generate --json",
                conv_id="wave3-proof",
                state_dir=Path(td),
            )
            self.assertTrue(ok)
            self.assertTrue(drift_validators.has_telemetry_proof(conv_id="wave3-proof", state_dir=Path(td)))

        doc = command_safety_hook.__doc__ or ""
        self.assertIn("Agyis Harness:", doc)
        self.assertNotIn("PSL Harness:", doc)
        for removed in ("FILE_PATH_TOOLS", "REA_BYTE_TOOLS", "REMOTE_TOOLCHAINS", "get_schema_properties"):
            self.assertFalse(hasattr(command_safety_hook, removed), f"Dead import {removed} still present")


class TestWebsiteTelemetryToolDistSvg(unittest.TestCase):
    """Verifies website/telemetry/telemetry.js renderToolDist widens pad.left, truncates, and adds <title>."""

    def test_render_tool_dist_geometry_and_ellipsis_logic(self) -> None:
        js_path = REPO_ROOT / "website" / "telemetry" / "telemetry.js"
        src = js_path.read_text(encoding="utf-8")
        self.assertIn("left: 196", src)
        self.assertIn("const W = 620;", src)
        self.assertIn('distSvg.setAttribute("viewBox"', src)
        self.assertIn('svgEl("title"', src)
        self.assertIn("formatToolDistLabel", src)

        node_bin = require_node()
        match = re.search(r"function formatToolDistLabel\(.*?\n  \}", src, re.DOTALL)
        self.assertIsNotNone(match)
        assert match is not None
        js_probe = (
            match.group(0)
            + "\nconst r1 = formatToolDistLabel('replace_file_content', 27);"
            + "\nconst r2 = formatToolDistLabel('multi_replace_file_content', 27);"
            + "\nconst r3 = formatToolDistLabel('mcp_very_long_server_tool_name_here', 27);"
            + "\nconsole.log(JSON.stringify({r1, r2, r3}));"
        )
        res = subprocess.run([node_bin, "-e", js_probe], capture_output=True, text=True, check=True)
        data = json.loads(res.stdout.strip())
        self.assertFalse(data["r1"]["truncated"])
        self.assertEqual(data["r1"]["text"], "replace_file_content")
        self.assertFalse(data["r2"]["truncated"])
        self.assertEqual(data["r2"]["text"], "multi_replace_file_content")
        self.assertTrue(data["r3"]["truncated"])
        self.assertIn("…", data["r3"]["text"])
        self.assertLessEqual(len(data["r3"]["text"]), 27)


if __name__ == "__main__":
    unittest.main()
