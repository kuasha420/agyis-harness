#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Track 1 (WS1) workspace AGENTS.md injection and .agent/ rewriting."""

from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
import unittest

import pytest
from harness.delivery.constants import REPO_ROOT

pytestmark = pytest.mark.unit
from harness.harmonize.workspace import _rewrite_legacy_agent_references
from harness.delivery.rules_inject import (
    PLUGIN_INHERITANCE_POINTER,
    TAG_END,
    TAG_START,
    filter_universal_rules_for_workspace,
    inject_tagged_block_clean,
    relocate_custom_tagged_sections,
    strip_yaml_frontmatter,
)


def _assert_prettier_clean(test_case: unittest.TestCase, text: str) -> None:
    """Asserts core Prettier Markdown formatting invariants on injected text."""
    test_case.assertTrue(text.endswith("\n"))
    test_case.assertFalse(text.endswith("\n\n"))
    test_case.assertNotIn("\r", text)
    test_case.assertNotIn("\n\n\n", text)
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        test_case.assertEqual(line, line.rstrip(" \t"), f"Trailing space on line {idx + 1}: {line!r}")
        test_case.assertFalse(
            re.match(r"^#{1,6}\s*<!--\s*(?:Added by|End)\s+(?:AGYIS|PSL)-HARNESS", line),
            f"Malformed heading+marker collision on line {idx + 1}: {line!r}",
        )
    # Blank lines around headings and fenced code blocks
    in_fence = False
    for idx, line in enumerate(lines):
        if line.startswith("```"):
            if not in_fence:
                if idx > 0:
                    test_case.assertEqual(lines[idx - 1], "", f"Missing blank line before code fence at {idx + 1}")
                in_fence = True
            else:
                if idx + 1 < len(lines):
                    test_case.assertEqual(lines[idx + 1], "", f"Missing blank line after code fence at {idx + 1}")
                in_fence = False
            continue
        if not in_fence and re.match(r"^#{1,6}\s+\S", line):
            if idx > 0:
                test_case.assertEqual(lines[idx - 1], "", f"Missing blank line before heading at {idx + 1}")
            if idx + 1 < len(lines):
                test_case.assertEqual(lines[idx + 1], "", f"Missing blank line after heading at {idx + 1}")


class TestStripYamlFrontmatter(unittest.TestCase):
    """Tests for YAML frontmatter stripping."""

    def test_strips_standard_frontmatter_and_crlf_bom(self) -> None:
        raw = "\ufeff---\r\ntrigger: manual\r\ndescription: Template\r\n---\r\n\r\n# Title\r\nBody\r\n"
        stripped = strip_yaml_frontmatter(raw)
        self.assertEqual(stripped, "# Title\nBody\n")
        self.assertNotIn("trigger: manual", stripped)

    def test_preserves_markdown_horizontal_rules(self) -> None:
        raw = "---\n\n# Heading\n\nParagraph\n\n---\n"
        self.assertEqual(strip_yaml_frontmatter(raw), raw)

    def test_preserves_unclosed_frontmatter(self) -> None:
        raw = "---\ntrigger: manual\n# No closing fence\n"
        self.assertEqual(strip_yaml_frontmatter(raw), raw)


class TestFilterUniversalRulesForWorkspace(unittest.TestCase):
    """Tests stack-aware CLI filtering, global-rule dedup, and Prettier hygiene."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)
        self.template = (REPO_ROOT / "harness" / "rules" / "universal_agents.md").read_text(
            encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_pure_typescript_repo_omits_python_aff_and_rea_verify(self) -> None:
        (self.ws / "package.json").write_text('{"name": "ts-app"}', encoding="utf-8")
        # Python files inside ignored directories must not trigger agyis audit aff
        (self.ws / "node_modules" / "pkg").mkdir(parents=True)
        (self.ws / "node_modules" / "pkg" / "setup.py").write_text("x = 1\n", encoding="utf-8")
        (self.ws / ".venv" / "lib").mkdir(parents=True)
        (self.ws / ".venv" / "lib" / "site.py").write_text("x = 1\n", encoding="utf-8")

        filtered = filter_universal_rules_for_workspace(
            self.template, self.ws, stacks=["typescript"], rea_enabled=False
        )
        self.assertNotIn("trigger: manual", filtered)
        self.assertIn(PLUGIN_INHERITANCE_POINTER, filtered)
        self.assertNotIn("PSL-INV-001)", filtered)
        self.assertNotIn("PSL-RE-001", filtered)
        self.assertNotIn("agyis audit aff", filtered)
        self.assertNotIn("agyis verify --spec", filtered)
        self.assertNotIn("agyis verify ", filtered)
        self.assertIn("agyis test --diff", filtered)
        self.assertIn("agyis test --full", filtered)
        self.assertIn("_Explicit CLI palettes yield 10x lower human intervention rates:_", filtered)
        _assert_prettier_clean(self, filtered)

    def test_python_repo_retains_audit_aff_only(self) -> None:
        (self.ws / "src").mkdir()
        (self.ws / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")

        filtered = filter_universal_rules_for_workspace(self.template, self.ws)
        self.assertIn("agyis audit aff", filtered)
        self.assertNotIn("agyis verify --spec", filtered)
        self.assertNotIn("agyis verify ", filtered)
        _assert_prettier_clean(self, filtered)

    def test_specs_ledger_or_rea_retains_verify_commands(self) -> None:
        # Case 1: explicit rea_enabled=True
        res_flag = filter_universal_rules_for_workspace(
            self.template, self.ws, stacks=["rust"], rea_enabled=True
        )
        self.assertIn("agyis verify --spec", res_flag)
        self.assertIn("agyis verify ", res_flag)
        self.assertNotIn("agyis audit aff", res_flag)

        # Case 2: docs/specs directory
        ws_specs = self.ws / "specs_repo"
        (ws_specs / "docs" / "specs").mkdir(parents=True)
        res_specs = filter_universal_rules_for_workspace(self.template, ws_specs)
        self.assertIn("agyis verify --spec", res_specs)
        self.assertIn("agyis verify ", res_specs)

        # Case 3: .agents/ledger directory
        ws_ledger = self.ws / "ledger_repo"
        (ws_ledger / ".agents" / "ledger").mkdir(parents=True)
        res_ledger = filter_universal_rules_for_workspace(self.template, ws_ledger)
        self.assertIn("agyis verify --spec", res_ledger)
        self.assertIn("agyis verify ", res_ledger)

        # Case 4: .agyis/config.json rea=True vs rea=False
        ws_cfg = self.ws / "cfg_repo"
        (ws_cfg / ".agyis").mkdir(parents=True)
        (ws_cfg / ".agyis" / "config.json").write_text(json.dumps({"rea": False}), encoding="utf-8")
        res_cfg_false = filter_universal_rules_for_workspace(self.template, ws_cfg)
        self.assertNotIn("agyis verify --spec", res_cfg_false)
        (ws_cfg / ".agyis" / "config.json").write_text(json.dumps({"rea": True}), encoding="utf-8")
        res_cfg = filter_universal_rules_for_workspace(self.template, ws_cfg)
        self.assertIn("agyis verify --spec", res_cfg)

    def test_strips_legacy_codex_duplication_and_normalizes_italics(self) -> None:
        legacy_template = (
            "---\ntrigger: manual\n---\n\n"
            "# Universal Empirical Agent Rules: PSL Invariant Codex v2\n\n"
            "## 1. Explicit Project Command Dictionary (The Victory Pattern)\n\n"
            "*Explicit CLI palettes* keep `*.py` safe.\n\n"
            "```bash\n"
            "agyis test --diff\n"
            "agyis audit aff\n"
            "```\n\n"
            "---\n\n"
            "## 2. Empirical Verification & Clean-Room Testing (PSL-INV-001)\n\n"
            "1. Duplicated global rule.\n\n"
            "> **On-Demand Domain Pack — Cleanroom RE (`PSL-RE-001`)**: load re-ops.\n"
        )
        filtered = filter_universal_rules_for_workspace(legacy_template, self.ws, stacks=["typescript"])
        self.assertIn(PLUGIN_INHERITANCE_POINTER, filtered)
        self.assertIn("_Explicit CLI palettes_ keep `*.py` safe.", filtered)
        self.assertNotIn("Duplicated global rule.", filtered)
        self.assertNotIn("PSL-RE-001", filtered)
        self.assertNotIn("agyis audit aff", filtered)
        _assert_prettier_clean(self, filtered)


class TestRelocateAndInjectTaggedBlock(unittest.TestCase):
    """Tests custom section relocation and malformed fence repair."""

    def test_relocates_mi34_custom_sections_and_keeps_standard_discarded(self) -> None:
        legacy_inner = (
            "---\ntrigger: manual\n---\n\n"
            "## 1. Explicit Project Command Dictionary (The Victory Pattern)\n\n"
            "```bash\n"
            "## heading comment inside bash must not split\n"
            "cargo test\n"
            "```\n\n"
            "---\n\n"
            "## 2. Empirical Verification & Clean-Room Testing (PSL-INV-001)\n\n"
            "- Standard global rule.\n\n"
            "---\n\n"
            "## 2.1 Oracle Grounding Invariant\n\n"
            "- Every register offset must cite datasheet hardware docs.\n\n"
            "---\n\n"
            "## Hardware Probe Tests\n\n"
            "```bash\n"
            "cargo test --test live_hardware -- --ignored\n"
            "```\n"
        )
        remaining, relocated = relocate_custom_tagged_sections(legacy_inner)
        self.assertNotIn("Oracle Grounding Invariant", remaining)
        self.assertNotIn("live_hardware", remaining)
        self.assertEqual(len(relocated), 2)
        self.assertTrue(relocated[0].startswith("## 2.1 Oracle Grounding Invariant"))
        self.assertIn("datasheet hardware docs", relocated[0])
        self.assertFalse(relocated[0].endswith("---"))
        self.assertTrue(relocated[1].startswith("## Hardware Probe Tests"))
        self.assertIn("cargo test --test live_hardware -- --ignored", relocated[1])

    def test_repairs_purrmission_heading_marker_and_relocates_idempotently(self) -> None:
        existing = (
            "# Purrmission Codex Guide\n\n"
            "- Follow strict queue hygiene.\n\n"
            "## <!-- Added by AGYIS-HARNESS -->\n"
            "trigger: manual\n"
            "description: Template\n"
            "---\n\n"
            "## 2. Empirical Verification & Clean-Room Testing (PSL-INV-001)\n\n"
            "- Duplicate.\n\n"
            "## 2.1 Oracle Grounding Invariant\n\n"
            "- Keep this repo rule.\n"
            "<!-- End AGYIS-HARNESS -->\n"
        )
        slim_body = (
            "<!-- SPDX-License-Identifier: Apache-2.0 -->\n\n"
            f"{PLUGIN_INHERITANCE_POINTER}\n\n"
            "## Explicit Project Command Dictionary\n\n"
            "```bash\n"
            "pnpm test\n"
            "```\n"
        )
        updated = inject_tagged_block_clean(existing, slim_body)
        self.assertNotIn("## <!-- Added by AGYIS-HARNESS -->", updated)
        self.assertNotIn("trigger: manual", updated)
        self.assertNotIn("Duplicate.", updated)
        self.assertIn(f"\n\n{TAG_START}\n\n", updated)
        self.assertIn(f"\n\n{TAG_END}\n\n## 2.1 Oracle Grounding Invariant", updated)
        self.assertGreater(
            updated.index("## 2.1 Oracle Grounding Invariant"),
            updated.index(TAG_END),
        )
        _assert_prettier_clean(self, updated)

        # Second injection must not duplicate relocated sections
        second = inject_tagged_block_clean(updated, slim_body)
        self.assertEqual(second, updated)
        self.assertEqual(second.count("## 2.1 Oracle Grounding Invariant"), 1)

    def test_strips_legacy_v10x_boilerplate_and_preserves_custom_sections(self) -> None:
        legacy_v10x = (
            "## Mandatory Project-Native Automated Verification\n\n"
            "- Always run pytest.\n\n"
            "## The 5 Ground Rules\n\n"
            "- Never swallow errors.\n\n"
            "## Explicit Verification Commands\n\n"
            "```bash\npytest\n```\n\n"
            "## Custom Payment Reconciliation Invariant\n\n"
            "- Ledger postings must remain idempotent.\n"
        )
        remaining, relocated = relocate_custom_tagged_sections(legacy_v10x)
        self.assertNotIn("Custom Payment Reconciliation Invariant", remaining)
        self.assertEqual(len(relocated), 1)
        self.assertTrue(relocated[0].startswith("## Custom Payment Reconciliation Invariant"))
        self.assertIn("Ledger postings must remain idempotent.", relocated[0])
        for dropped in (
            "Mandatory Project-Native Automated Verification",
            "The 5 Ground Rules",
            "Explicit Verification Commands",
        ):
            self.assertNotIn(dropped, "\n".join(relocated))

    def test_inject_strips_previously_relocated_legacy_v10x_after_fence(self) -> None:
        existing = (
            "# Purrmission Codex Guide\n\n"
            "- Keep queue handlers deterministic.\n\n"
            f"{TAG_START}\n\n"
            "Outdated tagged content.\n\n"
            f"{TAG_END}\n\n"
            "## 2. Mandatory Project-Native Automated Verification Contract\n\n"
            "- Always run `pnpm test` after edits.\n\n"
            "---\n\n"
            "## 7. The 5 Ground Rules\n\n"
            "1. Never hide errors.\n\n"
            "---\n\n"
            "## Project-Specific Domain Rules\n\n"
            "- Never mutate production ledger rows directly.\n"
        )
        slim_body = (
            "<!-- SPDX-License-Identifier: Apache-2.0 -->\n\n"
            f"{PLUGIN_INHERITANCE_POINTER}\n\n"
            "## 1. Explicit Project Command Dictionary (The Victory Pattern)\n\n"
            "```bash\n"
            "pnpm test\n"
            "```\n"
        )
        updated = inject_tagged_block_clean(existing, slim_body)
        self.assertIn("# Purrmission Codex Guide", updated)
        self.assertIn("- Keep queue handlers deterministic.", updated)
        self.assertNotIn("Outdated tagged content.", updated)
        self.assertNotIn("Mandatory Project-Native Automated Verification Contract", updated)
        self.assertNotIn("The 5 Ground Rules", updated)
        self.assertIn(f"{TAG_END}\n\n## Project-Specific Domain Rules", updated)
        self.assertIn("- Never mutate production ledger rows directly.", updated)
        _assert_prettier_clean(self, updated)

        # Idempotent on subsequent injections
        second = inject_tagged_block_clean(updated, slim_body)
        self.assertEqual(second, updated)

        with self.subTest(case="workspace_probe_makefile_and_extensions"):
            self._verify_workspace_probe_makefile_comments_and_extension_commands()
        with self.subTest(case="preserve_custom_commands_in_command_dictionary"):
            self._verify_inject_preserves_custom_commands_idempotently()

    def _verify_workspace_probe_makefile_comments_and_extension_commands(self) -> None:
        from harness.delivery.workspace_probe import (
            extract_command_descriptions,
            extract_command_dictionary,
            format_command_dictionary,
        )

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "makefile").write_text(
                "# Run hardware smoke checks\n"
                ".PHONY: hw-check\n"
                "hw-check:\n"
                "\t@echo hw\n\n"
                "deploy: build ## Deploy release artifacts to staging\n"
                "\t@echo deploy\n",
                encoding="utf-8",
            )
            cmd_dir = ws / ".agents" / "commands"
            cmd_dir.mkdir(parents=True)
            ext_py = cmd_dir / "seed.py"
            ext_py.write_text("# Seed local development fixtures\nprint('ok')\n", encoding="utf-8")
            (cmd_dir / "ship.md").write_text("---\ndescription: Ship release bundle\n---\n# /ship\n", encoding="utf-8")

            cmds = extract_command_dictionary(ws)
            self.assertEqual(cmds["hw-check"], "make hw-check")
            self.assertEqual(cmds["deploy"], "make deploy")
            self.assertEqual(cmds["seed"], "agyis seed")
            self.assertEqual(cmds["/ship"], "/ship")

            descs = extract_command_descriptions(ws)
            self.assertEqual(descs["hw-check"], "Run hardware smoke checks")
            self.assertEqual(descs["deploy"], "Deploy release artifacts to staging")
            self.assertEqual(descs["seed"], "Seed local development fixtures")
            self.assertEqual(descs["/ship"], "Ship release bundle")

            formatted = format_command_dictionary(cmds, workspace_dir=ws)
            self.assertIn("make deploy", formatted)
            self.assertIn("# Deploy release artifacts to staging", formatted)
            self.assertIn("agyis seed", formatted)
            self.assertIn("# Seed local development fixtures", formatted)
            self.assertIn("/ship", formatted)
            self.assertIn("# Ship release bundle", formatted)

    def _verify_inject_preserves_custom_commands_idempotently(self) -> None:
        existing = (
            "# Repo Guide\n\n"
            f"{TAG_START}\n\n"
            f"{PLUGIN_INHERITANCE_POINTER}\n\n"
            "## 1. Explicit Project Command Dictionary (The Victory Pattern)\n\n"
            "```bash\n"
            "pnpm test                                      # Run tests\n"
            "pnpm db:seed                                   # Seed local dev database\n"
            "./scripts/smoke.sh                             # Run custom smoke suite\n"
            "make deploy                                    # Deploy release to staging\n"
            "agyis audit aff                                # Old boilerplate to drop\n"
            "```\n\n"
            f"{TAG_END}\n"
        )
        new_body = (
            "<!-- SPDX-License-Identifier: Apache-2.0 -->\n\n"
            f"{PLUGIN_INHERITANCE_POINTER}\n\n"
            "## Explicit Project Command Dictionary\n\n"
            "```bash\n"
            "pnpm test                                      # Run complete project test suite\n"
            "make deploy                                    # Execute deploy\n"
            "agyis test --diff                              # Run fast targeted tests\n"
            "```\n"
        )
        updated = inject_tagged_block_clean(existing, new_body)
        self.assertIn("pnpm db:seed", updated)
        self.assertIn("# Seed local dev database", updated)
        self.assertIn("./scripts/smoke.sh", updated)
        self.assertIn("# Run custom smoke suite", updated)
        self.assertIn("# Deploy release to staging", updated)
        self.assertNotIn("agyis audit aff", updated)
        _assert_prettier_clean(self, updated)

        second = inject_tagged_block_clean(updated, new_body)
        self.assertEqual(second, updated)


class TestRewriteLegacyAgentReferences(unittest.TestCase):
    """Tests bare .agent/ and .agent prose rewriting without false positives."""

    def test_rewrites_bare_agent_paths_and_prose_safely(self) -> None:
        sample = (
            "1. See `.agent/` and `.agent` directory.\n"
            "2. Check .agent/foo/bar.md and ../.agent/workflows/ci.md.\n"
            "3. Link: [Guide](.agent/rules/README.md) or (.agent) and .agent.\n"
            "4. Preserve .agents/, .agents/rules/keep.md, user-agent, and api.agent.json.\n"
        )
        rewritten = _rewrite_legacy_agent_references(sample)
        self.assertIn("`.agents/` and `.agents` directory.", rewritten)
        self.assertIn("Check .agents/foo/bar.md and ../.agents/workflows/ci.md.", rewritten)
        self.assertIn("[Guide](.agents/rules/README.md) or (.agents) and .agents.", rewritten)
        self.assertIn(".agents/, .agents/rules/keep.md, user-agent, and api.agent.json.", rewritten)
        self.assertNotIn(".agentss", rewritten)


if __name__ == "__main__":
    unittest.main()
