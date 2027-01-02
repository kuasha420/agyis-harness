#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic contract tests for the `/watchtower` modular skill.

Verifies registry discovery, agentskills.io v1.0 frontmatter, Stage 4D size/line
budgets, Table of Contents anchor integrity, relative symlink hygiene, preset
membership (`ops`, `workflow`, `continuity`), reference companion file, and
Product-Skill Purity (`sync_check._SKILL_PURITY_PATTERNS` + zero personal paths).
"""

from __future__ import annotations

import importlib.resources as ir
import os
from pathlib import Path
import re
import tempfile
import unittest

from harness.release.sync_check import _SKILL_PURITY_PATTERNS
from harness.skills import (
    DEFAULT_SKILLS_DIR,
    DEFAULT_TARGET_DIR,
    GROUP_PRESETS,
    get_skill,
    list_skills,
    parse_frontmatter,
    resolve_skills_to_sync,
    sync_skills,
)

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_SKILL_MAX_BYTES = 24_576
SKILL_MAX_LINES = 130


def _gfm_heading_slug(text: str) -> str:
    """Compute a GitHub-Flavored Markdown heading anchor slug."""
    cleaned = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"\s", "-", cleaned)


def _extract_markdown_headings(lines: list[str]) -> list[tuple[int, int, str, str]]:
    """Return (line_idx, level, text, slug) for ATX headings outside fenced code blocks."""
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


class TestWatchtowerSkill(unittest.TestCase):
    """Contract tests for `harness/skills/watchtower` and preset integration."""

    def test_discovery_frontmatter_and_package_resources(self) -> None:
        """`get_skill('watchtower')` discovers valid agentskills.io v1.0 frontmatter and package assets."""
        spec = get_skill("watchtower")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.name, "watchtower")
        self.assertGreater(len(spec.description), 40)
        self.assertIn("watchtower", {s.name for s in list_skills()})

        raw = spec.path.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(raw)
        self.assertEqual(fm.get("name"), "watchtower")
        self.assertEqual(fm.get("description"), spec.description)
        self.assertEqual(fm.get("license"), "Apache-2.0")
        self.assertEqual(fm.get("compatibility"), "Antigravity >=2.34, agyis-harness >=2.1")
        meta = fm.get("metadata")
        self.assertIsInstance(meta, dict)
        assert isinstance(meta, dict)
        self.assertEqual(meta.get("author"), "Purrfect Software Limited")
        self.assertRegex(str(meta.get("version", "")), r"^\d+\.\d+\.\d+")
        self.assertIn("SPDX-License-Identifier: Apache-2.0", body)

        pkg_skill = ir.files("harness.skills") / "watchtower" / "SKILL.md"
        pkg_ref = ir.files("harness.skills") / "watchtower" / "references" / "mcp-and-autoheal.md"
        self.assertTrue(pkg_skill.is_file())
        self.assertTrue(pkg_ref.is_file())

    def test_stage4d_size_line_budget_and_toc_integrity(self) -> None:
        """`SKILL.md` stays <= 130 lines, < 24,576 bytes, and has valid ToC anchors."""
        skill_md = DEFAULT_SKILLS_DIR / "watchtower" / "SKILL.md"
        raw = skill_md.read_text(encoding="utf-8")
        lines = raw.splitlines()
        self.assertLessEqual(len(lines), SKILL_MAX_LINES)
        self.assertLess(skill_md.stat().st_size, PLATFORM_SKILL_MAX_BYTES)

        headings = _extract_markdown_headings(lines)
        toc_entries = [h for h in headings if h[1] == 2 and h[2] == "Table of Contents"]
        self.assertEqual(len(toc_entries), 1)
        toc_start = toc_entries[0][0] + 1
        toc_end = next(
            (i for i in range(toc_start, len(lines)) if lines[i].strip() == "---" or lines[i].lstrip().startswith("## ")),
            len(lines),
        )
        anchors = re.findall(r"\[[^\]]+\]\(#([^)\s]+)\)", "\n".join(lines[toc_start:toc_end]))
        self.assertGreaterEqual(len(anchors), 4)
        all_slugs = {h[3] for h in headings}
        for anchor in anchors:
            self.assertIn(anchor, all_slugs)
        h2_slugs = {h[3] for h in headings if h[1] == 2 and h[2] != "Table of Contents"}
        self.assertEqual(sorted(h2_slugs - set(anchors)), [])

    def test_required_mcp_autoheal_and_litert_contracts(self) -> None:
        """`SKILL.md` and `references/mcp-and-autoheal.md` cover MCP tools, D6 guards, and LiteRT."""
        spec = get_skill("watchtower")
        assert spec is not None
        body = spec.body
        for token in (
            "get_watchtower_state",
            "run_watchtower_brief",
            "open_trajectory_hud",
            "show_mcp_savings_card",
            "show_obligation_card",
            "agyis-harness_agyis",
            "call_mcp_tool",
            "refresh: false",
            "refresh: true",
            "PSL-INV-004",
            "agyis gui --watchtower --json",
            "agyis gui --watchtower --gemma-brief --json",
            "watchtower_v2",
            "interactive_cockpit_mcp",
            'tier == "p0"',
            'kind in ("health", "env")',
            "remediation.eligible == True",
            "agyis crosstalk autoheal --dry-run --json",
            "macro_verdict.json",
            "AGYIS_LITERT_MODEL_PATH",
            "references/mcp-and-autoheal.md",
        ):
            self.assertIn(token, body, f"watchtower/SKILL.md missing required token: {token}")

        ref_file = spec.path.parent / "references" / "mcp-and-autoheal.md"
        self.assertTrue(ref_file.is_file())
        ref_text = ref_file.read_text(encoding="utf-8")
        for token in (
            "watchtower.v2",
            "macro_verdict.json",
            "operator_coaching",
            "recommendations",
            "latency_ms",
            "runtime_status",
            "~/.litert-lm/models/gemma4-26b/model.litertlm",
            "dispatch_policy.json",
            "dispatch_ledger.json",
            "dry_run",
            "armed",
            "paused",
            "litert-lm",
            ".agyis/policy.toml",
            "AGYIS_LITERT_MODEL_PATH",
        ):
            self.assertIn(token, ref_text, f"mcp-and-autoheal.md missing required token: {token}")
        self.assertNotIn("`coaching`", ref_text)

    def test_relative_symlink_and_group_presets(self) -> None:
        """`.agents/skills/watchtower` resolves to `harness/skills/watchtower` and presets include it."""
        link_path = DEFAULT_TARGET_DIR / "watchtower"
        expected_source = (DEFAULT_SKILLS_DIR / "watchtower").resolve()
        self.assertTrue(link_path.is_symlink())
        self.assertEqual(os.readlink(link_path).replace("\\", "/"), "../../harness/skills/watchtower")
        self.assertEqual(link_path.resolve(), expected_source)
        self.assertTrue((link_path / "SKILL.md").is_file())
        self.assertTrue((link_path / "references" / "mcp-and-autoheal.md").is_file())

        for group_name in ("ops", "workflow", "continuity"):
            self.assertIn("watchtower", GROUP_PRESETS[group_name])
            self.assertIn("watchtower", resolve_skills_to_sync(group=group_name) or [])

        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / ".agents" / "skills"
            synced = sync_skills(target_dir=dest, skill_names=["watchtower"])
            self.assertEqual(len(synced), 1)
            self.assertTrue((dest / "watchtower" / "SKILL.md").is_file())
            self.assertTrue((dest / "watchtower" / "references" / "mcp-and-autoheal.md").is_file())

    def test_product_skill_purity_and_zero_personal_paths(self) -> None:
        """All markdown files under `harness/skills/watchtower/` obey sync_check purity and have zero `/home/` paths."""
        skill_dir = DEFAULT_SKILLS_DIR / "watchtower"
        md_files = sorted(skill_dir.rglob("*.md"))
        self.assertEqual(len(md_files), 2)

        personal_path_re = re.compile(r"/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+")
        for md_file in md_files:
            text = md_file.read_text(encoding="utf-8")
            rel = md_file.relative_to(REPO_ROOT).as_posix()
            for idx, line in enumerate(text.splitlines(), 1):
                for label, pattern in _SKILL_PURITY_PATTERNS:
                    self.assertIsNone(
                        pattern.search(line),
                        f"{rel}:{idx} violates Product-Skill Purity ({label}): {line}",
                    )
                self.assertIsNone(
                    personal_path_re.search(line),
                    f"{rel}:{idx} leaks personal path: {line}",
                )
            self.assertNotIn("2>/dev/null || true", text)
            self.assertNotIn("](../", text)


if __name__ == "__main__":
    unittest.main()
