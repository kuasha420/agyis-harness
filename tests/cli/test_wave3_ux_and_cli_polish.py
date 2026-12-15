#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Wave 3 Skills UX, CLI/Doctor/RE/Hook polish, and Telemetry SVG fix."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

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

        node_bin = shutil.which("node")
        if node_bin:
            # Extract and test formatToolDistLabel directly in Node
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
