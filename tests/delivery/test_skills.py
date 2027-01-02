#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for PSL Modular Skills (harness/skills).

Validates skill discovery, YAML frontmatter schemas, descriptions,
and filesystem synchronization between harness/skills and .agents/skills.
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser, main
from harness.commands.skills import cmd_skills
from harness.delivery.surfaces import enforce_single_source_skills
from harness.runtime.hygiene_checks import check_duplicate_skills, check_in_tree_skills_symlinks

from harness.skills import (
    ARCHITECTURAL_ROLE_PRESETS,
    CORE_SKILLS,
    DEFAULT_SKILLS_DIR,
    DEFAULT_TARGET_DIR,
    LANGUAGE_RUNTIME_PRESETS,
    OPT_IN_SKILL_PACKS,
    STACK_PRESETS,
    SkillSpec,
    classify_skill_pack,
    detect_monorepo_stack,
    detect_workspace_role,
    detect_workspace_stack,
    detect_workspace_stacks,
    get_skill,
    is_monorepo,
    list_skills,
    parse_frontmatter,
    resolve_skills_to_sync,
    sync_skills,
)
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestModularSkills(unittest.TestCase):
    """Test suite for modular stack skills and registry operations."""

    EXPECTED_STACK_SKILLS = {
        "agyis-stack-standards",
        "agyis-test-contracts",
        "agyis-test-harmonize",
        "fleet-ops",
    }

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.isolated_path = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_list_skills_discovers_all_skills(self) -> None:
        """Every skill folder in harness/skills/ must contain a discoverable SKILL.md."""
        skills = list_skills()
        self.assertGreaterEqual(len(skills), 8)

        skill_names = {s.name for s in skills}
        for expected in self.EXPECTED_STACK_SKILLS:
            self.assertIn(
                expected,
                skill_names,
                f"Expected stack skill '{expected}' not found in registry",
            )

    def test_skill_schema_and_frontmatter_contracts(self) -> None:
        """Each skill must have valid name, non-empty description, and body content."""
        skills = list_skills()
        for skill in skills:
            with self.subTest(skill=skill.name):
                self.assertTrue(skill.name, "Skill name must not be empty")
                self.assertTrue(
                    skill.description,
                    f"Skill '{skill.name}' must have a non-empty description",
                )
                self.assertGreater(
                    len(skill.description),
                    20,
                    f"Skill '{skill.name}' description is suspiciously short",
                )
                self.assertTrue(
                    skill.path.exists(),
                    f"Skill file path {skill.path} does not exist",
                )
                self.assertTrue(
                    skill.body.strip(),
                    f"Skill '{skill.name}' must have non-empty markdown instructions",
                )

    def test_get_skill_lookup(self) -> None:
        """Skills must be retrievable by exact name, hyphen, or underscore variant; removed micro-skills return None."""
        stack_spec = get_skill("agyis-stack-standards")
        self.assertIsNotNone(stack_spec)
        self.assertEqual(stack_spec.name, "agyis-stack-standards")

        stack_spec_under = get_skill("agyis_stack_standards")
        self.assertIsNotNone(stack_spec_under)
        self.assertEqual(stack_spec_under.name, "agyis-stack-standards")

        fleet_spec = get_skill("fleet-ops")
        self.assertIsNotNone(fleet_spec)
        self.assertEqual(fleet_spec.name, "fleet-ops")

        # Consolidated legacy micro-skills must no longer exist as top-level skills
        for removed in (
            "psl-stack-shell",
            "agyis-stack-shell",
            "agyis-stack-python",
            "agyis-test-python",
            "agyis-test-cargo",
        ):
            self.assertIsNone(get_skill(removed))

        non_existent = get_skill("non-existent-skill-xyz")
        self.assertIsNone(non_existent)

    def test_parse_frontmatter_folded_and_lists(self) -> None:
        """YAML frontmatter parser handles folded strings and basic data structures."""
        sample = (
            "---\n"
            "name: test-skill\n"
            "description: >-\n"
            "  This is line one.\n"
            "  This is line two.\n"
            "category: testing\n"
            "---\n"
            "# Content Body\n"
            "Instruction text here.\n"
        )
        fm, body = parse_frontmatter(sample)
        self.assertEqual(fm["name"], "test-skill")
        self.assertEqual(fm["description"], "This is line one. This is line two.")
        self.assertEqual(fm["category"], "testing")
        self.assertTrue(body.startswith("# Content Body"))

    def test_parse_frontmatter_empty_or_missing(self) -> None:
        """parse_frontmatter handles files without frontmatter gracefully."""
        plain = "# Just markdown\nNo frontmatter here."
        fm, body = parse_frontmatter(plain)
        self.assertEqual(fm, {})
        self.assertEqual(body, plain)

    def test_sync_skills_to_isolated_directory(self) -> None:
        """sync_skills copies all SKILL.md definitions to target directory."""
        target = self.isolated_path / "skills_target"
        synced = sync_skills(target_dir=target)

        self.assertGreaterEqual(len(synced), 8)
        for expected in self.EXPECTED_STACK_SKILLS:
            expected_file = target / expected / "SKILL.md"
            self.assertTrue(
                expected_file.exists(),
                f"Synced skill file {expected_file} was not created",
            )
            content = expected_file.read_text(encoding="utf-8")
            self.assertIn(f"name: {expected}", content)

    def test_agents_skills_mirror_in_sync(self) -> None:
        """The repository .agents/skills/ mirror must be in sync with harness/skills/."""
        source_skills = list_skills(DEFAULT_SKILLS_DIR)
        for skill in source_skills:
            mirrored = DEFAULT_TARGET_DIR / skill.path.parent.name / "SKILL.md"
            self.assertTrue(
                mirrored.exists(),
                f"Mirrored skill missing at {mirrored}",
            )
            # Verify contents are identical
            source_content = skill.path.read_text(encoding="utf-8")
            mirrored_content = mirrored.read_text(encoding="utf-8")
            self.assertEqual(
                source_content,
                mirrored_content,
                f"Mirrored skill at {mirrored} is out of sync with source {skill.path}",
            )

    def test_agents_rules_mirror_in_sync(self) -> None:
        """The repository .agents/rules/AGENTS.md mirror must be in sync with harness/rules/AGENTS.md."""
        repo_root = DEFAULT_SKILLS_DIR.parents[1]
        harness_rules = repo_root / "harness" / "rules" / "AGENTS.md"
        agents_rules = repo_root / ".agents" / "rules" / "AGENTS.md"
        self.assertTrue(harness_rules.exists(), f"Source rules missing at {harness_rules}")
        self.assertTrue(agents_rules.exists(), f"Mirrored rules missing at {agents_rules}")
        self.assertEqual(
            harness_rules.read_text(encoding="utf-8"),
            agents_rules.read_text(encoding="utf-8"),
            "Rule drift detected between harness/rules/AGENTS.md and .agents/rules/AGENTS.md",
        )

    def test_skills_hygiene_and_forbidden_strings(self) -> None:
        """Verify skill templates comply with Agyis standards:
        - No '2>/dev/null || true' (Ground Rule 1 antipattern)
        - No 'causes hangouts' typo
        - No 'psl doctor' (must be 'agyis doctor')
        - No 'Google Antigravity harnesses' (must be 'Agyis Harness')
        """
        forbidden_patterns = [
            ("2>/dev/null || true", "Ground Rule 1 antipattern"),
            ("causes hangouts", "typo in db-ops"),
            ("psl doctor", "deprecated command prefix"),
            ("Google Antigravity harnesses", "legacy branding string"),
        ]
        skills = list_skills(DEFAULT_SKILLS_DIR)
        for skill in skills:
            content = skill.path.read_text(encoding="utf-8")
            for pattern, reason in forbidden_patterns:
                self.assertNotIn(
                    pattern,
                    content,
                    f"Skill '{skill.name}' at {skill.path} contains forbidden pattern '{pattern}' ({reason})",
                )

    def test_subagent_router_replaces_retired_ladder_contract(self) -> None:
        """subagent-router skill must be discoverable and declare 6-stage lifecycle and swarm invariants."""
        self.assertIsNone(get_skill("subagent-ladder"), "retired subagent-ladder skill must not exist")
        router = get_skill("subagent-router")
        self.assertIsNotNone(router, "subagent-router skill must be discoverable")
        self.assertEqual(router.name, "subagent-router")
        self.assertGreater(len(router.description), 50)

        # Invariants & lifecycle
        body = router.body
        self.assertIn("6-Stage Pipeline", body)
        self.assertIn("Anti-Bypass Invariant", body)
        self.assertIn("Swarm PR vs Multi-Host Fleet Landing", body)
        self.assertIn("gh pr list", body)

    def test_cockpit_director_skill_contract(self) -> None:
        """cockpit-director skill must be discoverable and codify ATC tower mandate, 5 pillars, and 12 routes."""
        cockpit = get_skill("cockpit-director")
        self.assertIsNotNone(cockpit, "cockpit-director skill must be discoverable")
        self.assertEqual(cockpit.name, "cockpit-director")
        self.assertGreater(len(cockpit.description), 50)

        body = cockpit.body
        self.assertIn("Air Traffic Control Tower Mandate", body)
        self.assertIn("Pillar 1: Zero-Code-Thrash Invariant", body)
        self.assertIn("Pillar 2: The 12 Canonical Routing Workflows", body)
        self.assertIn("Pillar 3: Dual-Plane Communication Contract", body)
        self.assertIn("Pillar 4: Compaction Lifecycle", body)
        self.assertIn("Pillar 5: 3-Tier Storage Hierarchy", body)
        self.assertIn("agyis_stage_transition_payload.json", body)

    def test_subagent_router_skill_contract(self) -> None:
        """subagent-router skill must be discoverable and codify 12 workflows, 4 execution modes, and swarm PR ingestion."""
        router = get_skill("subagent-router")
        self.assertIsNotNone(router, "subagent-router skill must be discoverable")
        self.assertEqual(router.name, "subagent-router")
        self.assertGreater(len(router.description), 50)

        body = router.body
        self.assertIn("The 4 Multi-Agent Execution Modes", body)
        self.assertIn("6-Stage Pipeline", body)
        self.assertIn("Anti-Bypass Invariant", body)
        self.assertIn("Swarm PR vs Multi-Host Fleet Landing", body)
        self.assertIn("gh pr list", body)

    def test_reverse_engineer_anything_dynamic_provisioning(self) -> None:
        """Verifies on-demand skill provisioner dynamically locates and links official REA skill without vendoring."""
        import json
        from unittest.mock import MagicMock, patch
        from harness.runtime.healing import provision_rea_skill

        repo_root = DEFAULT_SKILLS_DIR.parents[1]
        harness_rea = repo_root / "harness" / "skills" / "reverse-engineer-anything"
        # Product code must remain clean per ADR-014
        self.assertFalse(harness_rea.exists(), "harness/skills/reverse-engineer-anything must not be vendored")

        # Create mock source package
        mock_pkg_root = self.isolated_path / "mock_rea_package"
        mock_rea_src = mock_pkg_root / "skills" / "reverse-engineer-anything"
        mock_rea_src.mkdir(parents=True)
        (mock_rea_src / "SKILL.md").write_text(
            "---\nname: reverse-engineer-anything\ndescription: Dynamic REA skill\nmetadata:\n  version: '42'\n---\n# REA Guide",
            encoding="utf-8",
        )
        (mock_rea_src / "references").mkdir()
        (mock_rea_src / "references" / "native-and-artifacts.md").write_text("# Native", encoding="utf-8")

        target_dir = self.isolated_path / "test_provision_target"
        # Test provisioning from mock package via mock subprocess returning root_path
        mock_prov_json = json.dumps({
            "server_identity": {
                "package": {
                    "name": "rea-agents",
                    "root_path": str(mock_pkg_root),
                }
            }
        })

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = mock_prov_json

        with patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("subprocess.run", return_value=mock_proc):
            prov_path = provision_rea_skill(target_dir, link=True, allow_download=False)
            self.assertIsNotNone(prov_path)
            self.assertEqual(prov_path, target_dir / "reverse-engineer-anything")
            self.assertTrue((prov_path / "SKILL.md").is_file())
            self.assertTrue((prov_path / "references" / "native-and-artifacts.md").is_file())
            content = (prov_path / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Dynamic REA skill", content)

    def test_agyis_test_runner_skills_contract(self) -> None:
        """Consolidated agyis-test-contracts & agyis-stack-standards packs preserve all language references (v2.2 D3)."""
        test_pack = get_skill("agyis-test-contracts")
        self.assertIsNotNone(test_pack, "Consolidated skill 'agyis-test-contracts' not found")
        self.assertEqual(test_pack.name, "agyis-test-contracts")
        self.assertGreater(len(test_pack.description), 25)
        expected_test_refs = {
            "python.md": ("Sub-Second Benchmark Invariant", "pytest"),
            "node.md": ("vitest", "jest"),
            "cargo.md": ("cargo test", "clippy"),
            "go.md": ("go test", "-race"),
        }
        for ref_name, keywords in expected_test_refs.items():
            with self.subTest(test_ref=ref_name):
                ref_path = test_pack.path.parent / "references" / ref_name
                self.assertTrue(ref_path.is_file(), f"Missing consolidated reference {ref_path}")
                self.assertIn(f"references/{ref_name}", test_pack.body)
                ref_text = ref_path.read_text(encoding="utf-8")
                for kw in keywords:
                    self.assertIn(kw, ref_text, f"Expected keyword '{kw}' in '{ref_name}'")

        stack_pack = get_skill("agyis-stack-standards")
        self.assertIsNotNone(stack_pack, "Consolidated skill 'agyis-stack-standards' not found")
        self.assertEqual(stack_pack.name, "agyis-stack-standards")
        self.assertGreater(len(stack_pack.description), 25)
        expected_stack_refs = {
            "backend.md": ("tenant_id", "CREATE INDEX CONCURRENTLY"),
            "python.md": ("TemporaryDirectory", "CPython >= 3.12"),
            "shell.md": ("set -euo pipefail", "ControlMaster=auto"),
            "systems.md": ("optionxform = str", "os.replace"),
            "typescript.md": ("Zod", "noImplicitAny"),
        }
        for ref_name, keywords in expected_stack_refs.items():
            with self.subTest(stack_ref=ref_name):
                ref_path = stack_pack.path.parent / "references" / ref_name
                self.assertTrue(ref_path.is_file(), f"Missing consolidated reference {ref_path}")
                self.assertIn(f"references/{ref_name}", stack_pack.body)
                ref_text = ref_path.read_text(encoding="utf-8")
                for kw in keywords:
                    self.assertIn(kw, ref_text, f"Expected keyword '{kw}' in '{ref_name}'")

        # Stand-alone harmonization skill remains intact
        self.assertIsNotNone(get_skill("agyis-test-harmonize"))

    def test_workstation_and_remote_modular_skills_contracts(self) -> None:
        """Workstation and remote modular skills must satisfy discovery, frontmatter, and empirical runbook contracts."""
        expected_skills = {
            "storage-ops": (
                "Bounded-Depth Disk Triage",
                "du -h",
                "pacman",
                "journalctl",
                "docker",
                "btrfs",
                "timeshift",
                "ntfs3",
            ),
            "audio-ops": (
                "wpctl",
                "pipewire",
                "wireplumber",
                "bluetoothctl",
                "loudnorm",
                "ffmpeg",
                "vlc",
            ),
            "display-ops": (
                "kscreen-doctor",
                "xdg-desktop-portal",
                "Wayland",
                "PipeWire",
                "ozone",
                "sunshine",
                "cap_sys_admin",
            ),
            "sec-forensics": (
                "docker run --rm -v /:/host:ro",
                "gcloud iam service-accounts keys delete",
                "remote script",
                "pdf",
            ),
            "media-ops": (
                "yt-dlp",
                "ffmpeg",
                "vflip",
                "hflip",
            ),
            "db-ops": (
                "psql",
                "sqlite3",
                "docker",
                "vacuum",
                "pg_stat_activity",
                "connection",
            ),
            "git-worktree-ops": (
                "git worktree add",
                "git worktree prune",
                "git worktree remove",
                "git worktree list",
                "index.lock",
                "stash",
            ),
            "re-ops": (
                "PSL-RE-001",
                "PSL-INV-002",
                "agyis re init",
                "agyis re patch-rea",
                "agyis re pre-analyze",
                "agyis re daemon",
                "agyis verify --spec",
                "dirtyroom-operations.md",
                "rea-antigravity-architecture.md",
            ),
        }
        for skill_name, keywords in expected_skills.items():
            with self.subTest(skill=skill_name):
                spec = get_skill(skill_name)
                self.assertIsNotNone(spec, f"Modular skill '{skill_name}' not found")
                self.assertEqual(spec.name, skill_name)
                self.assertGreater(
                    len(spec.description),
                    30,
                    f"Skill '{skill_name}' description is suspiciously short",
                )
                for kw in keywords:
                    self.assertIn(
                        kw.lower(),
                        spec.body.lower(),
                        f"Expected keyword '{kw}' in '{skill_name}' body",
                    )

    def test_harness_skills_direct_api(self) -> None:
        """
        Exercises direct function calls on harness/skills/__init__.py:
        parse_frontmatter, list_skills, get_skill, and sync_skills in an isolated directory.
        """
        # 1. Direct parse_frontmatter tests
        fm_text = "---\nname: custom-tool-skill\ndescription: A specialized skill\ncustom_field: true\n---\n# Title\nBody content."
        fm, body = parse_frontmatter(fm_text)
        self.assertEqual(fm["name"], "custom-tool-skill")
        self.assertEqual(fm["description"], "A specialized skill")
        self.assertTrue(fm["custom_field"])
        self.assertEqual(body.strip(), "# Title\nBody content.")

        # Edge cases: no frontmatter, unclosed frontmatter
        fm_none, body_none = parse_frontmatter("# Pure markdown with no frontmatter")
        self.assertEqual(fm_none, {})
        self.assertEqual(body_none, "# Pure markdown with no frontmatter")

        fm_unclosed, body_unclosed = parse_frontmatter("---\nname: unclosed-frontmatter\nno ending delimiter")
        self.assertEqual(fm_unclosed, {})

        # 2. Setup mock source skills directory
        src_skills_dir = self.isolated_path / "source_skills"
        src_skills_dir.mkdir(parents=True, exist_ok=True)

        skill_a_dir = src_skills_dir / "skill-alpha"
        skill_a_dir.mkdir()
        (skill_a_dir / "SKILL.md").write_text(
            "---\nname: skill-alpha\ndescription: Alpha modular capability\n---\n## Alpha Guide\nDo alpha things.",
            encoding="utf-8",
        )

        skill_b_dir = src_skills_dir / "skill_beta"
        skill_b_dir.mkdir()
        (skill_b_dir / "SKILL.md").write_text(
            "---\nname: skill-beta\ndescription: Beta modular capability\n---\n## Beta Guide\nDo beta things.",
            encoding="utf-8",
        )

        # Directory without SKILL.md should be ignored
        (src_skills_dir / "empty-dir").mkdir()

        # 3. Direct list_skills call
        specs = list_skills(skills_dir=src_skills_dir)
        self.assertEqual(len(specs), 2)
        spec_names = {s.name for s in specs}
        self.assertEqual(spec_names, {"skill-alpha", "skill-beta"})

        # Non-existent directory returns empty list
        self.assertEqual(list_skills(skills_dir=self.isolated_path / "non_existent"), [])

        # 4. Direct get_skill call
        spec_a = get_skill("skill-alpha", skills_dir=src_skills_dir)
        self.assertIsNotNone(spec_a)
        self.assertEqual(spec_a.name, "skill-alpha")
        self.assertIn("Do alpha things.", spec_a.body)

        # Underscore / hyphen normalization in get_skill lookup
        spec_b = get_skill("skill_beta", skills_dir=src_skills_dir)
        self.assertIsNotNone(spec_b)
        self.assertEqual(spec_b.name, "skill-beta")

        # Lookup by directory name
        spec_b_dir = get_skill("skill-beta", skills_dir=src_skills_dir)
        self.assertIsNotNone(spec_b_dir)

        # Missing skill returns None
        self.assertIsNone(get_skill("nonexistent-skill", skills_dir=src_skills_dir))

        # 5. Direct sync_skills call
        target_skills_dir = self.isolated_path / "destination_skills"
        synced_files = sync_skills(target_dir=target_skills_dir, source_dir=src_skills_dir)
        self.assertEqual(len(synced_files), 2)
        for sf in synced_files:
            self.assertTrue(sf.exists())
            self.assertEqual(sf.name, "SKILL.md")

        synced_alpha = target_skills_dir / "skill-alpha" / "SKILL.md"
        synced_beta = target_skills_dir / "skill_beta" / "SKILL.md"
        self.assertTrue(synced_alpha.exists())
        self.assertTrue(synced_beta.exists())
        self.assertIn("Alpha modular capability", synced_alpha.read_text(encoding="utf-8"))

    def test_selective_skills_sync_by_name_group_stack(self) -> None:
        """Assert selective synchronization by skill_names, group presets, stack presets, and auto-stack."""
        # 1. Sync by explicit skill names
        target_name = self.isolated_path / "sync_name"
        synced_name = sync_skills(target_dir=target_name, skill_names=["agyis-stack-standards", "storage-ops"])
        self.assertEqual(len(synced_name), 2)
        self.assertTrue((target_name / "agyis-stack-standards" / "SKILL.md").exists())
        self.assertTrue((target_name / "agyis-stack-standards" / "references" / "python.md").exists())
        self.assertTrue((target_name / "storage-ops" / "SKILL.md").exists())
        self.assertFalse((target_name / "audio-ops").exists())

        # 2. Sync by group preset (ops)
        target_group = self.isolated_path / "sync_group"
        synced_group = sync_skills(target_dir=target_group, group="ops")
        self.assertGreaterEqual(len(synced_group), 8)
        self.assertTrue((target_group / "storage-ops" / "SKILL.md").exists())
        self.assertTrue((target_group / "remote-ops" / "SKILL.md").exists())
        self.assertTrue((target_group / "fleet-ops" / "SKILL.md").exists())
        self.assertFalse((target_group / "agyis-stack-standards").exists())

        # 3. Sync by stack preset (python)
        target_stack = self.isolated_path / "sync_stack"
        synced_stack = sync_skills(target_dir=target_stack, stack="python")
        self.assertEqual(len(synced_stack), 2)
        self.assertTrue((target_stack / "agyis-stack-standards" / "SKILL.md").exists())
        self.assertTrue((target_stack / "agyis-test-contracts" / "SKILL.md").exists())
        self.assertFalse((target_stack / "db-ops").exists())

        # 4. Sync by auto stack detection in workspace with pyproject.toml
        auto_ws = self.isolated_path / "auto_workspace"
        auto_ws.mkdir(parents=True, exist_ok=True)
        (auto_ws / "pyproject.toml").write_text("[project]\nname = 'auto-app'\n", encoding="utf-8")
        dest_dir = auto_ws / ".agents" / "skills"
        synced_auto = sync_skills(target_dir=dest_dir, stack="auto")
        self.assertEqual(len(synced_auto), 2)
        self.assertTrue((dest_dir / "agyis-stack-standards" / "SKILL.md").exists())
        self.assertTrue((dest_dir / "agyis-test-contracts" / "SKILL.md").exists())
        self.assertFalse((dest_dir / "db-ops").exists())

        # 5. Unknown group or stack raises ValueError
        with self.assertRaises(ValueError):
            sync_skills(target_dir=self.isolated_path / "err", group="unknown-group-xyz")
        with self.assertRaises(ValueError):
            sync_skills(target_dir=self.isolated_path / "err", stack="unknown-stack-xyz")

    def test_sync_skills_preserves_local_modifications_when_override_false(self) -> None:
        """Locally modified skill files are NOT overwritten when override=False."""
        src_skills_dir = self.isolated_path / "override_src"
        src_skills_dir.mkdir(parents=True, exist_ok=True)
        skill_dir = src_skills_dir / "test-skill"
        skill_dir.mkdir()
        src_file = skill_dir / "SKILL.md"
        src_file.write_text(
            "---\nname: test-skill\ndescription: Source description\n---\nSource instructions",
            encoding="utf-8",
        )

        target_dir = self.isolated_path / "override_dst"
        dest_file = target_dir / "test-skill" / "SKILL.md"
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        local_content = "---\nname: test-skill\ndescription: Local modified\n---\nLocally edited instructions"
        dest_file.write_text(local_content, encoding="utf-8")

        # Sync with override=False (default) should preserve local content
        synced = sync_skills(target_dir=target_dir, source_dir=src_skills_dir, override=False)
        self.assertEqual(dest_file.read_text(encoding="utf-8"), local_content)
        self.assertNotIn(dest_file, synced)

        # Sync with override=True should overwrite local content
        synced_override = sync_skills(target_dir=target_dir, source_dir=src_skills_dir, override=True)
        self.assertEqual(
            dest_file.read_text(encoding="utf-8"),
            "---\nname: test-skill\ndescription: Source description\n---\nSource instructions",
        )
        self.assertIn(dest_file, synced_override)

    def test_detect_workspace_stack_systems(self) -> None:
        """detect_workspace_stack recognizes systems build manifests."""
        manifests = ["Makefile", "CMakeLists.txt", "meson.build", "flake.nix", "PKGBUILD"]
        for manifest in manifests:
            with self.subTest(manifest=manifest):
                ws = self.isolated_path / f"sys_{manifest.replace('.', '_')}"
                ws.mkdir(parents=True)
                (ws / manifest).write_text("# Build config", encoding="utf-8")
                self.assertEqual(detect_workspace_stack(ws), "systems")

    def test_detect_workspace_stack_precedence(self) -> None:
        """Language-specific manifests take precedence over Makefile systems manifest."""
        ws_ts = self.isolated_path / "ts_and_make"
        ws_ts.mkdir(parents=True)
        (ws_ts / "package.json").write_text("{}", encoding="utf-8")
        (ws_ts / "Makefile").write_text("all:\n", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_ts), "typescript")

        ws_py = self.isolated_path / "py_and_make"
        ws_py.mkdir(parents=True)
        (ws_py / "pyproject.toml").write_text("", encoding="utf-8")
        (ws_py / "Makefile").write_text("all:\n", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_py), "python")

        ws_rs = self.isolated_path / "rs_and_make"
        ws_rs.mkdir(parents=True)
        (ws_rs / "Cargo.toml").write_text("", encoding="utf-8")
        (ws_rs / "Makefile").write_text("all:\n", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_rs), "rust")

    def test_node_stack_preset_alias(self) -> None:
        """node preset is a first-class alias for typescript preset."""
        self.assertIn("node", STACK_PRESETS)
        self.assertEqual(STACK_PRESETS["node"], STACK_PRESETS["typescript"])
        self.assertEqual(
            STACK_PRESETS["node"],
            ["agyis-stack-standards", "agyis-test-contracts"],
        )

    def test_language_runtime_presets_contract(self) -> None:
        """LANGUAGE_RUNTIME_PRESETS contains decoupled runtimes with consolidated packs and zero db-ops."""
        expected_keys = {
            "typescript",
            "node",
            "javascript",
            "python",
            "rust",
            "cargo",
            "go",
            "systems",
            "shell",
        }
        self.assertEqual(set(LANGUAGE_RUNTIME_PRESETS.keys()), expected_keys)
        for lang, skills in LANGUAGE_RUNTIME_PRESETS.items():
            self.assertNotIn(
                "db-ops",
                skills,
                f"db-ops must not be in default language preset for {lang}",
            )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["typescript"],
            ["agyis-stack-standards", "agyis-test-contracts"],
        )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["node"],
            ["agyis-stack-standards", "agyis-test-contracts"],
        )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["javascript"],
            ["agyis-stack-standards", "agyis-test-contracts"],
        )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["python"],
            ["agyis-stack-standards", "agyis-test-contracts"],
        )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["go"],
            ["agyis-test-contracts"],
        )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["rust"],
            ["agyis-test-contracts", "agyis-stack-standards"],
        )
        self.assertEqual(
            LANGUAGE_RUNTIME_PRESETS["shell"],
            ["agyis-stack-standards"],
        )

    def test_architectural_role_presets_contract(self) -> None:
        """ARCHITECTURAL_ROLE_PRESETS defines valid roles including boundary and composite roles."""
        expected_roles = {
            "backend",
            "frontend",
            "fullstack",
            "cli",
            "library",
            "mobile",
            "desktop_gui",
            "media",
            "audio",
            "infra",
            "re",
            "cleanroom",
        }
        self.assertEqual(set(ARCHITECTURAL_ROLE_PRESETS.keys()), expected_roles)
        # Boundary roles are empty lists
        self.assertEqual(ARCHITECTURAL_ROLE_PRESETS["cli"], [])
        self.assertEqual(ARCHITECTURAL_ROLE_PRESETS["library"], [])
        # Composite role synthesizes backend persistence and db ops
        self.assertEqual(
            ARCHITECTURAL_ROLE_PRESETS["fullstack"],
            ["agyis-stack-standards", "db-ops"],
        )
        # Backend role
        self.assertEqual(
            ARCHITECTURAL_ROLE_PRESETS["backend"],
            ["agyis-stack-standards", "db-ops"],
        )
        # Frontend role
        self.assertEqual(
            ARCHITECTURAL_ROLE_PRESETS["frontend"],
            [],
        )
        # Mobile role
        self.assertEqual(
            ARCHITECTURAL_ROLE_PRESETS["mobile"],
            [],
        )
        # Desktop GUI role
        self.assertEqual(
            ARCHITECTURAL_ROLE_PRESETS["desktop_gui"],
            ["display-ops"],
        )
        # Media and Audio roles
        self.assertEqual(ARCHITECTURAL_ROLE_PRESETS["media"], ["media-ops"])
        self.assertEqual(ARCHITECTURAL_ROLE_PRESETS["audio"], ["audio-ops"])
        # Infra role
        self.assertEqual(
            ARCHITECTURAL_ROLE_PRESETS["infra"],
            ["remote-ops", "sec-forensics", "storage-ops"],
        )
        # Cleanroom & Reverse Engineering roles
        self.assertEqual(ARCHITECTURAL_ROLE_PRESETS["re"], ["re-ops"])
        self.assertEqual(ARCHITECTURAL_ROLE_PRESETS["cleanroom"], ["re-ops"])

    def test_boundary_roles_cli_and_library_safety(self) -> None:
        """Boundary roles 'cli' and 'library' do not raise KeyError and install zero extra skills."""
        for role in ("cli", "library"):
            with self.subTest(role=role):
                dest = self.isolated_path / f"role_{role}"
                synced = sync_skills(target_dir=dest, stack="python", role=role)
                self.assertEqual(len(synced), 2)
                self.assertTrue((dest / "agyis-stack-standards" / "SKILL.md").exists())
                self.assertTrue((dest / "agyis-test-contracts" / "SKILL.md").exists())
                self.assertFalse((dest / "db-ops").exists())

    def test_composite_role_fullstack_provisioning(self) -> None:
        """Composite role 'fullstack' provisions consolidated stack/test packs and db-ops."""
        resolved = resolve_skills_to_sync(stack="typescript", role="fullstack")
        self.assertEqual(
            resolved,
            [
                "agyis-stack-standards",
                "agyis-test-contracts",
                "db-ops",
            ],
        )
        dest = self.isolated_path / "role_fullstack"
        synced = sync_skills(target_dir=dest, stack="typescript", role="fullstack")
        # In-tree skills available in harness/skills/ are synced to workspace
        self.assertEqual(len(synced), 3)
        self.assertTrue((dest / "agyis-stack-standards" / "SKILL.md").exists())
        self.assertTrue((dest / "agyis-test-contracts" / "SKILL.md").exists())
        self.assertTrue((dest / "db-ops" / "SKILL.md").exists())

    def test_detect_workspace_role_heuristics(self) -> None:
        """detect_workspace_role accurately identifies architectural roles across manifests."""
        # Backend via FastAPI in pyproject.toml
        ws_be_py = self.isolated_path / "role_be_py"
        ws_be_py.mkdir(parents=True)
        (ws_be_py / "pyproject.toml").write_text("[project]\ndependencies = ['fastapi', 'sqlalchemy']\n", encoding="utf-8")
        self.assertEqual(detect_workspace_role(ws_be_py), "backend")

        # Frontend via React in package.json
        ws_fe = self.isolated_path / "role_fe"
        ws_fe.mkdir(parents=True)
        (ws_fe / "package.json").write_text('{"dependencies": {"react": "^19.0.0", "vite": "^6.0.0"}}', encoding="utf-8")
        self.assertEqual(detect_workspace_role(ws_fe), "frontend")

        # Fullstack via Next.js in package.json
        ws_fs = self.isolated_path / "role_fs"
        ws_fs.mkdir(parents=True)
        (ws_fs / "package.json").write_text('{"dependencies": {"next": "^15.0.0", "react": "^19.0.0"}}', encoding="utf-8")
        self.assertEqual(detect_workspace_role(ws_fs), "fullstack")

        # Mobile via React Native
        ws_mob = self.isolated_path / "role_mob"
        ws_mob.mkdir(parents=True)
        (ws_mob / "package.json").write_text('{"dependencies": {"react-native": "^0.76.0"}}', encoding="utf-8")
        self.assertEqual(detect_workspace_role(ws_mob), "mobile")

        # Desktop GUI via Electron
        ws_el = self.isolated_path / "role_el"
        ws_el.mkdir(parents=True)
        (ws_el / "package.json").write_text('{"devDependencies": {"electron": "^33.0.0"}}', encoding="utf-8")
        self.assertEqual(detect_workspace_role(ws_el), "desktop_gui")

        # Desktop GUI via PyQt in requirements.txt
        ws_pyqt = self.isolated_path / "role_pyqt"
        ws_pyqt.mkdir(parents=True)
        (ws_pyqt / "requirements.txt").write_text("PyQt6>=6.5.0\n", encoding="utf-8")
        self.assertEqual(detect_workspace_role(ws_pyqt), "desktop_gui")

        # None for plain CLI or library without web/backend deps
        ws_plain = self.isolated_path / "role_plain"
        ws_plain.mkdir(parents=True)
        (ws_plain / "pyproject.toml").write_text("[project]\nname = 'simple-cli'\n", encoding="utf-8")
        self.assertIsNone(detect_workspace_role(ws_plain))

        with self.subTest("no_bare_vite_tailwind_false_positive"):
            ws_vite = self.isolated_path / "vite_lib_only"
            ws_vite.mkdir(parents=True)
            (ws_vite / "package.json").write_text(
                json.dumps({"name": "build-tool", "devDependencies": {"vite": "^6.0.0", "tailwindcss": "^4.0.0"}}),
                encoding="utf-8",
            )
            self.assertIsNone(detect_workspace_role(ws_vite))

    def test_monorepo_bounded_depth_scanning(self) -> None:
        """detect_monorepo_stack sweeps depth 2 across standard directories and aggregates polyglot stacks."""
        import time

        ws_mono = self.isolated_path / "monorepo_root"
        ws_mono.mkdir(parents=True)
        (ws_mono / "pnpm-workspace.yaml").write_text("packages:\n  - 'apps/*'\n  - 'services/*'\n", encoding="utf-8")

        # apps/web -> Next.js frontend (typescript, fullstack)
        app_web = ws_mono / "apps" / "web"
        app_web.mkdir(parents=True)
        (app_web / "package.json").write_text('{"dependencies": {"next": "^15.0.0"}}', encoding="utf-8")
        (app_web / "tsconfig.json").write_text("{}", encoding="utf-8")

        # services/api -> Python FastAPI (python, backend)
        svc_api = ws_mono / "services" / "api"
        svc_api.mkdir(parents=True)
        (svc_api / "pyproject.toml").write_text("[project]\ndependencies = ['fastapi', 'sqlalchemy']\n", encoding="utf-8")

        # services/worker -> Go worker (go)
        svc_worker = ws_mono / "services" / "worker"
        svc_worker.mkdir(parents=True)
        (svc_worker / "go.mod").write_text("module example.com/worker\ngo 1.22\n", encoding="utf-8")

        # packages/core -> Rust shared core (rust)
        pkg_core = ws_mono / "packages" / "core"
        pkg_core.mkdir(parents=True)
        (pkg_core / "Cargo.toml").write_text('[package]\nname = "core"\n', encoding="utf-8")

        self.assertTrue(is_monorepo(ws_mono))

        langs, roles = detect_monorepo_stack(ws_mono)

        self.assertIn("typescript", langs)
        self.assertIn("python", langs)
        self.assertIn("go", langs)
        self.assertIn("rust", langs)
        self.assertIn("fullstack", roles)
        self.assertIn("backend", roles)

        with self.subTest("pnpm_v10_and_cargo_workspace_globs"):
            ws_single = self.isolated_path / "pnpm_v10_single"
            ws_single.mkdir(parents=True)
            (ws_single / "pnpm-workspace.yaml").write_text(
                "ignoredBuiltDependencies:\n  - esbuild\nonlyBuiltDependencies:\n  - sharp\n",
                encoding="utf-8",
            )
            self.assertFalse(is_monorepo(ws_single))

            ws_empty_pkgs = self.isolated_path / "pnpm_empty_pkgs"
            ws_empty_pkgs.mkdir(parents=True)
            (ws_empty_pkgs / "pnpm-workspace.yaml").write_text(
                "packages:\n  # - 'apps/*'\n  - ''\nignoredBuiltDependencies:\n  - esbuild\n",
                encoding="utf-8",
            )
            self.assertFalse(is_monorepo(ws_empty_pkgs))

            ws_cargo_nested = self.isolated_path / "tauri_cargo_ws"
            (ws_cargo_nested / "src-tauri" / "crates" / "api").mkdir(parents=True)
            (ws_cargo_nested / "src-tauri" / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/*"]\n', encoding="utf-8")
            (ws_cargo_nested / "src-tauri" / "crates" / "api" / "Cargo.toml").write_text(
                '[package]\nname = "api"\n[dependencies]\naxum = "0.7"\n',
                encoding="utf-8",
            )
            self.assertTrue(is_monorepo(ws_cargo_nested))
            c_langs, c_roles = detect_monorepo_stack(ws_cargo_nested)
            self.assertIn("rust", c_langs)
            self.assertIn("backend", c_roles)

    def test_detect_workspace_stack_with_subproject(self) -> None:
        """detect_workspace_stack targets subproject when specified."""
        ws = self.isolated_path / "subproject_ws"
        ws.mkdir(parents=True)

        backend_dir = ws / "services" / "api"
        backend_dir.mkdir(parents=True)
        (backend_dir / "pyproject.toml").write_text("[project]\nname = 'api'\n", encoding="utf-8")

        frontend_dir = ws / "apps" / "web"
        frontend_dir.mkdir(parents=True)
        (frontend_dir / "tsconfig.json").write_text("{}", encoding="utf-8")

        self.assertEqual(detect_workspace_stack(ws, subproject="services/api"), "python")
        self.assertEqual(detect_workspace_stack(ws, subproject="apps/web"), "typescript")
        self.assertIsNone(detect_workspace_stack(ws, subproject="nonexistent"))

    def test_detect_workspace_stack_js_vs_ts(self) -> None:
        """detect_workspace_stack distinguishes TypeScript from JavaScript."""
        # TS with tsconfig
        ws_ts = self.isolated_path / "ws_ts"
        ws_ts.mkdir(parents=True)
        (ws_ts / "tsconfig.json").write_text("{}", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_ts), "typescript")

        # TS with package.json and .ts file
        ws_ts_files = self.isolated_path / "ws_ts_files"
        ws_ts_files.mkdir(parents=True)
        (ws_ts_files / "package.json").write_text('{"name": "ts-app"}', encoding="utf-8")
        (ws_ts_files / "index.ts").write_text("const x: number = 1;", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_ts_files), "typescript")

        # JS with jsconfig.json
        ws_js = self.isolated_path / "ws_js"
        ws_js.mkdir(parents=True)
        (ws_js / "jsconfig.json").write_text("{}", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_js), "javascript")

        # JS with package.json and .js file (no TS)
        ws_js_files = self.isolated_path / "ws_js_files"
        ws_js_files.mkdir(parents=True)
        (ws_js_files / "package.json").write_text('{"name": "js-app"}', encoding="utf-8")
        (ws_js_files / "index.js").write_text("console.log('hello');", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_js_files), "javascript")

    def test_detect_workspace_stack_shell(self) -> None:
        """detect_workspace_stack identifies shell repositories."""
        ws_sh = self.isolated_path / "ws_shell"
        ws_sh.mkdir(parents=True)
        (ws_sh / "install.sh").write_text("#!/bin/bash\necho install\n", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_sh), "shell")

        ws_sh_scripts = self.isolated_path / "ws_shell_scripts"
        ws_sh_scripts.mkdir(parents=True)
        (ws_sh_scripts / "scripts").mkdir()
        (ws_sh_scripts / "scripts" / "run.sh").write_text("#!/bin/bash\necho run\n", encoding="utf-8")
        self.assertEqual(detect_workspace_stack(ws_sh_scripts), "shell")

    def test_detect_workspace_stacks_tauri_polyglot(self) -> None:
        """detect_workspace_stacks discovers both TypeScript and Rust in non-monorepo Tauri apps."""
        ws = self.isolated_path / "ws_tauri"
        ws.mkdir(parents=True)
        (ws / "package.json").write_text(json.dumps({"name": "tauri-app", "devDependencies": {"typescript": "^5.0.0"}}), encoding="utf-8")
        (ws / "tsconfig.json").write_text("{}", encoding="utf-8")
        (ws / "src-tauri").mkdir()
        (ws / "src-tauri" / "Cargo.toml").write_text("[package]\nname = \"src-tauri\"\n", encoding="utf-8")

        stacks = detect_workspace_stacks(ws)
        self.assertEqual(stacks, ["typescript", "rust"])
        # Backwards compatible primary stack
        self.assertEqual(detect_workspace_stack(ws), "typescript")

    def test_resolve_skills_to_sync_comma_separated(self) -> None:
        """resolve_skills_to_sync accepts comma-separated stacks and deduplicates output."""
        skills = resolve_skills_to_sync(stack="typescript,rust")
        self.assertIsNotNone(skills)
        self.assertEqual(skills, ["agyis-stack-standards", "agyis-test-contracts"])

    def test_resolve_skills_to_sync_auto_polyglot(self) -> None:
        """resolve_skills_to_sync with stack='auto' detects all stacks in non-monorepo polyglot."""
        ws = self.isolated_path / "ws_tauri_auto"
        ws.mkdir(parents=True)
        (ws / "package.json").write_text(json.dumps({"name": "tauri-app"}), encoding="utf-8")
        (ws / "tsconfig.json").write_text("{}", encoding="utf-8")
        (ws / "src-tauri").mkdir()
        (ws / "src-tauri" / "Cargo.toml").write_text("[package]\nname = \"src-tauri\"\n", encoding="utf-8")

        skills = resolve_skills_to_sync(stack="auto", workspace_root=ws)
        self.assertIsNotNone(skills)
        self.assertIn("agyis-stack-standards", skills)
        self.assertIn("agyis-test-contracts", skills)


class TestPruneDuplicateSkills(unittest.TestCase):
    """Hermetic unit tests for 'agyis skills --prune-duplicates' CLI command (Issue #52)."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        self.cfg_dir = self.base_path / "config"
        self.ws_dir = self.base_path / "workspace"
        self.cfg_dir.mkdir(parents=True)
        self.ws_dir.mkdir(parents=True)

        # Setup mock plugin skills
        self.plugin_skills_dir = self.cfg_dir / "plugins" / "psl-agy-harness" / "skills"
        (self.plugin_skills_dir / "code-review").mkdir(parents=True)
        (self.plugin_skills_dir / "code-review" / "SKILL.md").write_text("# Plugin Code Review\n", encoding="utf-8")

        # Setup mock workspace skills
        self.ws_skills_dir = self.ws_dir / ".agents" / "skills"
        (self.ws_skills_dir / "code-review").mkdir(parents=True)
        (self.ws_skills_dir / "code-review" / "SKILL.md").write_text("# Redundant Code Review\n", encoding="utf-8")
        (self.ws_skills_dir / "custom-repo-skill").mkdir(parents=True)
        (self.ws_skills_dir / "custom-repo-skill" / "SKILL.md").write_text("# Unique Custom Skill\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_prune_duplicates_cli_dry_run(self) -> None:
        """--prune-duplicates --dry-run reports candidates without removing files."""
        args = argparse.Namespace(
            prune_duplicates=True,
            workspace=str(self.ws_dir),
            config_dir=str(self.cfg_dir),
            dry_run=True,
            json=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_skills(args)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["dry_run"])
            self.assertEqual(data["total_pruned"], 1)
            self.assertIn("code-review", data["pruned_workspace"][0])
            self.assertTrue((self.ws_skills_dir / "code-review").exists())

    def test_prune_duplicates_cli_live_execution(self) -> None:
        """--prune-duplicates purges redundant workspace duplicate and preserves custom skills."""
        args = argparse.Namespace(
            prune_duplicates=True,
            workspace=str(self.ws_dir),
            config_dir=str(self.cfg_dir),
            dry_run=False,
            json=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_skills(args)
            self.assertEqual(code, 0)
            output = mock_out.getvalue()
            self.assertIn("Pruned 1 duplicate skill(s)", output)
            self.assertIn("code-review", output)
            self.assertFalse((self.ws_skills_dir / "code-review").exists())
            self.assertTrue((self.ws_skills_dir / "custom-repo-skill").exists())

    def test_prune_duplicates_cli_parser_options(self) -> None:
        """CLI parser accepts --dry-run and --config-dir flags on skills subcommand."""
        parser = build_parser()
        args = parser.parse_args(["skills", "--prune-duplicates", "--dry-run"])
        self.assertTrue(args.dry_run)
        self.assertTrue(args.prune_duplicates)

        args_cfg = parser.parse_args(["skills", "--prune-duplicates", "--config-dir", "/tmp/cfg"])
        self.assertEqual(args_cfg.config_dir, Path("/tmp/cfg"))

    def test_prune_duplicates_cli_main_invocation(self) -> None:
        """python3 -m harness.cli skills --prune-duplicates --dry-run executes successfully via main()."""
        with patch("sys.stdout", new_callable=io.StringIO):
            code = main(["skills", "--prune-duplicates", "--dry-run"])
            self.assertEqual(code, 0)



class TestResilienceAndContinuitySkills(unittest.TestCase):
    """Hermetic unit tests validating consolidated pause/resume resilience and continuity skills and presets."""

    def test_resilience_and_continuity_skills_discovered(self) -> None:
        """pause and resume consolidate graceful-parking and powerloss-resume references."""
        from harness.skills import list_skills, get_skill
        skills = {s.name: s for s in list_skills()}
        self.assertIn("pause", skills)
        self.assertIn("resume", skills)
        self.assertNotIn("graceful-parking", skills)
        self.assertNotIn("powerloss-resume", skills)

        pause_spec = get_skill("pause")
        self.assertIsNotNone(pause_spec)
        self.assertIn("zero-kill", pause_spec.description.lower())
        self.assertIn("Zero-Kill", pause_spec.body)
        self.assertTrue((pause_spec.path.parent / "references" / "graceful-parking.md").is_file())

        resume_spec = get_skill("resume")
        self.assertIsNotNone(resume_spec)
        self.assertIn("references/powerloss-recovery.md", resume_spec.body)
        powerloss_ref = resume_spec.path.parent / "references" / "powerloss-recovery.md"
        self.assertTrue(powerloss_ref.is_file())
        self.assertIn("5-Phase", powerloss_ref.read_text(encoding="utf-8"))

    def test_resilience_and_continuity_group_presets(self) -> None:
        """GROUP_PRESETS must contain resilience and continuity preset groups."""
        from harness.skills import GROUP_PRESETS, resolve_skills_to_sync
        self.assertIn("resilience", GROUP_PRESETS)
        self.assertIn("continuity", GROUP_PRESETS)

        self.assertEqual(
            GROUP_PRESETS["resilience"],
            ["resume", "db-ops", "storage-ops"],
        )
        self.assertEqual(
            GROUP_PRESETS["continuity"],
            ["specialist-roles", "pause", "milestone-handoff", "git-worktree-ops", "crosstalk", "onboard", "watchtower"],
        )

        resilience_synced = resolve_skills_to_sync(group="resilience")
        self.assertEqual(resilience_synced, ["resume", "db-ops", "storage-ops"])

        continuity_synced = resolve_skills_to_sync(group="continuity")
        self.assertEqual(
            continuity_synced,
            ["specialist-roles", "pause", "milestone-handoff", "git-worktree-ops", "crosstalk", "onboard", "watchtower"],
        )


class TestReOpsSkillAndPresets(unittest.TestCase):
    """Hermetic contract tests for Layer 1 re-ops skill, presets, CLI role wiring, and ADR-014 purity."""

    def test_re_ops_skill_contract_and_complete_re_palette(self) -> None:
        """re-ops must be discoverable and document PSL-RE-001/PSL-INV-002, full agyis re lifecycle, 4-vector methodology, and 5-step ladder."""
        spec = get_skill("re-ops")
        self.assertIsNotNone(spec, "re-ops skill must be discoverable")
        self.assertEqual(spec.name, "re-ops")
        self.assertEqual(get_skill("re_ops"), spec)
        self.assertGreater(len(spec.description), 40)

        body = spec.body
        # Governance & verification contracts
        for required in (
            "PSL-RE-001",
            "PSL-INV-002",
            "agyis verify --spec",
            "agyis verify --scaffold",
            "agyis verify",
            "agyis doctor --rea",
            "Vector 1:",
            "Vector 2:",
            "Vector 3:",
            "Vector 4:",
            "5-Step REA Surgical Escalation Ladder",
            "docs/runbooks/dirtyroom-operations.md",
            "docs/official-specs/rea-antigravity-architecture.md",
        ):
            self.assertIn(required, body, f"re-ops SKILL.md missing required contract element: {required}")

        # Complete 14-subcommand agyis re lifecycle palette
        for subcmd in (
            "agyis re init",
            "agyis re status",
            "agyis re patch-rea",
            "agyis re pre-analyze",
            "agyis re seed",
            "agyis re daemon",
            "agyis re prime",
            "agyis re find",
            "agyis re decompile",
            "agyis re disasm",
            "agyis re xrefs",
            "agyis re pcap",
            "agyis re cache",
            "agyis re clean",
        ):
            self.assertIn(subcmd, body, f"re-ops SKILL.md missing agyis re subcommand: {subcmd}")

    def test_re_ops_strict_target_agnostic_adr014_purity(self) -> None:
        """Layer 1 re-ops must contain zero target/project-specific symbols, paths, or extensions (ADR-014)."""
        spec = get_skill("re-ops")
        self.assertIsNotNone(spec)
        raw_lower = spec.path.read_text(encoding="utf-8").lower()
        forbidden_project_tokens = (
            "paladins",
            "project immortal",
            "immortal-net",
            "immortal-server",
            "chaosgame",
            "fernando",
            "shootingrange",
            "gazebo",
            "utgmatchlobby",
            "mcts_token",
            "cmarshal",
            "agyis flight",
            "agyis mcts",
            "agyis game",
            "agyis input",
        )
        for token in forbidden_project_tokens:
            self.assertNotIn(
                token,
                raw_lower,
                f"Layer 1 re-ops violates ADR-014 purity by referencing target-specific token '{token}'",
            )

    def test_re_ops_portable_references_and_runtime_accuracy(self) -> None:
        """re-ops SKILL.md uses portable doc paths (zero broken ../ links), accurate xrefs/daemon semantics, and importlib.resources accessibility."""
        import importlib.resources as ir

        spec = get_skill("re-ops")
        self.assertIsNotNone(spec)
        raw = spec.path.read_text(encoding="utf-8")

        # Portable references: no repo-relative markdown links that break when installed externally
        self.assertNotIn("](../", raw, "re-ops SKILL.md must not contain fragile relative ../ markdown links")
        self.assertNotIn("../../../docs/", raw)

        # Runtime accuracy: PE32/PE32+ scope for agyis re xrefs and accurate CLI vs MCP daemon routing
        self.assertIn("PE32/PE32+", raw)
        self.assertIn("Interactive MCP Path", raw)

        # Package resource accessibility
        pkg_skill = ir.files("harness.skills") / "re-ops" / "SKILL.md"
        self.assertTrue(pkg_skill.is_file(), "re-ops/SKILL.md must be accessible via importlib.resources")

    def test_re_and_cleanroom_presets_and_sync(self) -> None:
        """Role presets ('re', 'cleanroom') and group presets ('ops', 're', 'cleanroom') resolve and sync re-ops."""
        from harness.delivery.workspace import resolve_skills_for_workspace
        from harness.skills import GROUP_PRESETS

        self.assertIn("re-ops", GROUP_PRESETS["ops"])
        self.assertEqual(GROUP_PRESETS["re"], ["re-ops"])
        self.assertEqual(GROUP_PRESETS["cleanroom"], ["re-ops"])

        for role in ("re", "cleanroom"):
            with self.subTest(role=role):
                self.assertEqual(resolve_skills_to_sync(role=role), ["re-ops"])
                self.assertEqual(resolve_skills_to_sync(group=role), ["re-ops"])
                with tempfile.TemporaryDirectory() as tmpdir:
                    ws = Path(tmpdir)
                    self.assertIn("re-ops", resolve_skills_for_workspace(ws, stack="generic", role=role))
                    dest = ws / ".agents" / "skills"
                    synced = sync_skills(target_dir=dest, role=role)
                    self.assertEqual(len(synced), 1)
                    self.assertTrue((dest / "re-ops" / "SKILL.md").is_file())

        with tempfile.TemporaryDirectory() as tmpdir:
            ops_dest = Path(tmpdir) / "ops_skills"
            synced_ops = sync_skills(target_dir=ops_dest, group="ops")
            self.assertGreaterEqual(len(synced_ops), 9)
            self.assertTrue((ops_dest / "re-ops" / "SKILL.md").is_file())

    def test_cli_parsers_accept_re_and_cleanroom_roles(self) -> None:
        """CLI subcommands (init, harmonize, onboard, install) accept --role re/cleanroom and skills --group help lists them."""
        parser = build_parser()
        for subcmd in ("init", "harmonize", "onboard", "install"):
            for role in ("re", "cleanroom"):
                with self.subTest(subcmd=subcmd, role=role):
                    args = parser.parse_args([subcmd, "--role", role])
                    self.assertEqual(args.role, role)

        # Verify skills --group help documents re and cleanroom presets
        subparsers_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        skills_parser = subparsers_actions[0].choices["skills"]
        skills_help = skills_parser.format_help()
        self.assertIn("re, cleanroom", skills_help)

    def test_dirtyroom_runbook_adr014_purity_and_tier_harmonization(self) -> None:
        """docs/runbooks/dirtyroom-operations.md must be target-agnostic (ADR-014) and match CLI vs MCP tier routing."""
        repo_root = Path(__file__).resolve().parents[2]
        runbook = repo_root / "docs" / "runbooks" / "dirtyroom-operations.md"
        self.assertTrue(runbook.is_file(), "docs/runbooks/dirtyroom-operations.md must exist")

        raw = runbook.read_text(encoding="utf-8")
        raw_lower = raw.lower()

        # ADR-014 target-agnostic purity: zero project/game-specific symbols or filenames
        forbidden_tokens = (
            "paladins",
            "project immortal",
            "immortal-net",
            "immortal-server",
            "chaosgame",
            "fernando",
            "shootingrange",
            "gazebo",
            "utgmatchlobby",
            "mcts_token",
            "cmarshal",
            "retail_session",
            "gameengine",
            "agyis flight",
            "agyis mcts",
            "agyis game",
            "agyis input",
        )
        for token in forbidden_tokens:
            self.assertNotIn(
                token,
                raw_lower,
                f"dirtyroom-operations.md violates ADR-014 purity by referencing target-specific token '{token}'",
            )

        # Harmonized two-path 3-tier routing (CLI Path: Tier 1 -> Tier 3; Interactive MCP Path: Tier 2)
        for required in (
            "CLI Path:",
            "Interactive MCP Path:",
            "Tier 1 (Cache)",
            "Tier 2 (Daemon)",
            "Tier 3 (Direct Mount)",
            "agyis re patch-rea --apply",
            "REA_GHIDRA_DIRECT_MOUNT=1",
            "agyis re daemon start",
            "../../harness/skills/re-ops/SKILL.md",
        ):
            self.assertIn(required, raw, f"dirtyroom-operations.md missing harmonized contract element: {required}")

        # Prevent regression to inaccurate CLI->daemon fallback claims
        for forbidden_claim in (
            "via warm daemon",
            "through the warm rea bridge",
        ):
            self.assertNotIn(
                forbidden_claim,
                raw_lower,
                f"dirtyroom-operations.md must not claim CLI commands route '{forbidden_claim}'",
            )

        # Companion relative link resolves to harness/skills/re-ops/SKILL.md
        companion_target = (runbook.parent / "../../harness/skills/re-ops/SKILL.md").resolve()
        self.assertTrue(companion_target.is_file(), f"Companion skill link target missing: {companion_target}")


SkillPruneDuplicatesTests = TestPruneDuplicateSkills


def _gfm_heading_slug(text: str) -> str:
    """Compute a GitHub-Flavored Markdown heading anchor slug."""
    cleaned = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"\s", "-", cleaned)


def _extract_markdown_headings(lines: list[str]) -> list[tuple[int, int, str, str]]:
    """Return (line_idx, level, text, slug) for ATX headings outside code fences."""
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


class TestSkillsHardening(unittest.TestCase):
    """Enforce platform byte caps and Table of Contents hygiene on all skills."""

    PLATFORM_SKILL_MAX_BYTES = 24576

    def _all_skill_files(self) -> list[Path]:
        repo_root = Path(__file__).resolve().parents[2]
        skills_dir = repo_root / "harness" / "skills"
        files = sorted(skills_dir.glob("*/SKILL.md"))
        self.assertGreater(len(files), 0, "Expected modular skills under harness/skills")
        return files

    def test_all_skills_under_24kb_platform_limit(self) -> None:
        """Every SKILL.md must remain strictly under 24,576 bytes, <= 130 lines, and declare agentskills.io v1.0 frontmatter."""
        for skill_md in self._all_skill_files():
            size = skill_md.stat().st_size
            self.assertLess(
                size,
                self.PLATFORM_SKILL_MAX_BYTES,
                f"{skill_md.parent.name}/SKILL.md is {size} bytes (>= {self.PLATFORM_SKILL_MAX_BYTES})",
            )
            raw = skill_md.read_text(encoding="utf-8")
            line_count = len(raw.splitlines())
            self.assertLessEqual(
                line_count,
                130,
                f"{skill_md.parent.name}/SKILL.md is {line_count} lines (> 130 line budget)",
            )
            fm, _ = parse_frontmatter(raw)
            self.assertEqual(
                fm.get("license"),
                "Apache-2.0",
                f"{skill_md.parent.name}/SKILL.md missing agentskills.io v1.0 license",
            )
            self.assertTrue(
                str(fm.get("compatibility", "")).strip(),
                f"{skill_md.parent.name}/SKILL.md missing agentskills.io v1.0 compatibility",
            )
            meta = fm.get("metadata")
            self.assertIsInstance(
                meta,
                dict,
                f"{skill_md.parent.name}/SKILL.md missing agentskills.io v1.0 metadata mapping",
            )
            assert isinstance(meta, dict)
            self.assertTrue(meta.get("author"), f"{skill_md.parent.name}/SKILL.md missing metadata.author")
            self.assertTrue(meta.get("version"), f"{skill_md.parent.name}/SKILL.md missing metadata.version")

    def test_skills_over_100_lines_have_valid_table_of_contents(self) -> None:
        """Any SKILL.md > 100 lines must include ## Table of Contents with valid #anchor links."""
        for skill_md in self._all_skill_files():
            lines = skill_md.read_text(encoding="utf-8").splitlines()
            if len(lines) <= 100:
                continue

            headings = _extract_markdown_headings(lines)
            toc_entries = [h for h in headings if h[1] == 2 and h[2] == "Table of Contents"]
            self.assertEqual(
                len(toc_entries),
                1,
                f"{skill_md.parent.name}/SKILL.md ({len(lines)} lines) must contain a single '## Table of Contents' heading",
            )

            toc_start = toc_entries[0][0] + 1
            toc_end = len(lines)
            for idx in range(toc_start, len(lines)):
                stripped = lines[idx].strip()
                if stripped == "---" or stripped.startswith("## "):
                    toc_end = idx
                    break

            toc_block = "\n".join(lines[toc_start:toc_end])
            anchors = re.findall(r"\[[^\]]+\]\(#([^)\s]+)\)", toc_block)
            self.assertGreater(
                len(anchors),
                0,
                f"{skill_md.parent.name}/SKILL.md Table of Contents must declare internal #anchor links",
            )

            all_slugs = {h[3] for h in headings}
            for anchor in anchors:
                self.assertIn(
                    anchor,
                    all_slugs,
                    f"{skill_md.parent.name}/SKILL.md ToC link #{anchor} does not match any heading slug ({sorted(all_slugs)})",
                )

            h2_section_slugs = {
                h[3] for h in headings if h[1] == 2 and h[2] != "Table of Contents"
            }
            missing_sections = sorted(h2_section_slugs - set(anchors))
            self.assertEqual(
                missing_sections,
                [],
                f"{skill_md.parent.name}/SKILL.md ToC is missing top-level sections: {missing_sections}",
            )

    def test_multi_tier_skill_discovery_and_v234_frontmatter(self) -> None:
        """list_skills(include_external=True) discovers workspace/user/plugin/builtin tiers and v2.34.0 flags."""
        from harness.skills import list_skills

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            cfg = root / "cfg"
            app = root / "app"
            (ws / ".agents" / "skills" / "ws-skill").mkdir(parents=True)
            (ws / ".agents" / "skills" / "ws-skill" / "SKILL.md").write_text(
                "---\nname: ws-skill\ndescription: Workspace skill\ndisable-slash-command: true\n---\nBody\n",
                encoding="utf-8",
            )
            (cfg / "skills" / "user-skill").mkdir(parents=True)
            (cfg / "skills" / "user-skill" / "SKILL.md").write_text(
                "---\nname: user-skill\ndescription: User skill\n---\nBody\n",
                encoding="utf-8",
            )
            (app / "builtin" / "skills" / "native-swarm").mkdir(parents=True)
            (app / "builtin" / "skills" / "native-swarm" / "SKILL.md").write_text(
                "---\nname: native-swarm\ndescription: Builtin swarm skill\ndisable-model-invocation: true\n---\nBody\n",
                encoding="utf-8",
            )

            discovered = list_skills(
                include_external=True,
                workspace_root=ws,
                config_dir=cfg,
                app_data_dir=app,
            )
            by_name = {s.name: s for s in discovered}
            self.assertIn("ws-skill", by_name)
            self.assertTrue(by_name["ws-skill"].disable_slash_command)
            self.assertEqual(by_name["ws-skill"].tier, "workspace")
            self.assertIn("user-skill", by_name)
            self.assertEqual(by_name["user-skill"].tier, "user")
            self.assertIn("native-swarm", by_name)
            self.assertTrue(by_name["native-swarm"].disable_model_invocation)
            self.assertEqual(by_name["native-swarm"].tier, "builtin")


class TestFleetOpsAndSkillConsolidation(unittest.TestCase):
    """Contract tests for v2.2 fleet-ops skill, 4-Ring cockpit-director skill, and D3 consolidation."""

    def test_fleet_ops_skill_contract_and_adr014_purity(self) -> None:
        """fleet-ops skill covers Ring 3 + Ring 4 contracts with zero personal paths, hosts, IPs, or emails."""
        import os

        spec = get_skill("fleet-ops")
        self.assertIsNotNone(spec, "fleet-ops skill must be discoverable")
        self.assertEqual(spec.name, "fleet-ops")
        self.assertGreater(len(spec.description), 40)

        # Verify relative symlink in .agents/skills/fleet-ops
        repo_root = Path(__file__).resolve().parents[2]
        link_path = repo_root / ".agents" / "skills" / "fleet-ops"
        self.assertTrue(link_path.is_symlink())
        self.assertEqual(os.readlink(link_path).replace("\\", "/"), "../../harness/skills/fleet-ops")

        raw = spec.path.read_text(encoding="utf-8")
        ref_path = spec.path.parent / "references" / "fleet-manifest-and-harvest.md"
        self.assertTrue(ref_path.is_file())
        ref_text = ref_path.read_text(encoding="utf-8")
        combined = raw + "\n" + ref_text

        # Validate embedded fleet.json template matches harness/fleet/manifest.py schema
        json_match = re.search(r"```json\s*(\{.*?\})\s*```", ref_text, re.DOTALL)
        self.assertIsNotNone(json_match, "fleet-manifest-and-harvest.md must include a JSON manifest template")
        manifest_tpl = json.loads(json_match.group(1))
        self.assertIsInstance(manifest_tpl["nodes"], list)
        self.assertIsInstance(manifest_tpl["virtual_targets"], list)
        valid_roles = {"anchor", "worker", "compute", "handheld", "mobile_companion"}
        for node in manifest_tpl["nodes"]:
            self.assertIn(node["role"], valid_roles)
            self.assertIsInstance(node["hardware_tags"], list)
            self.assertIsInstance(node["repo_roots"], list)
            self.assertNotIn("tags", node)
            self.assertNotIn("repo_root", node)
        self.assertTrue(any(n.get("is_local") is True for n in manifest_tpl["nodes"]))
        for vt in manifest_tpl["virtual_targets"]:
            for key in ("target_id", "kind", "surface", "capabilities", "config", "enabled"):
                self.assertIn(key, vt)

        for required in (
            "agyis fleet init",
            "agyis fleet status",
            "agyis fleet exec",
            "agyis fleet dispatch <node> --prompt",
            "agyis fleet fanout --nodes",
            "--tasks",
            "agyis fleet wait",
            "agyis fleet handoff <node> --brief",
            "agyis fleet quota",
            "agyis fleet sync-git <node> [--worktree <name>]",
            "agyis fleet keepawake <node>",
            "agyis fleet recover",
            "agyis fleet route",
            "agyis fleet sidecar",
            "agyis onboard --remote-agent",
            "agyis fleet dispatch --cloud --prompt",
            "--max-tokens",
            "agyis fleet harvest",
            "ssh_controlmaster",
            "host_health",
            "git_worktrees",
            "antigravity_daemons",
            ".dirtyroom/",
            "data/telemetry.db",
            ".env*",
            "PSL-RE-001",
            "~/.config/agyis/fleet.json",
            "git merge --no-ff -S",
            "Gate 2",
        ):
            self.assertIn(required, combined, f"fleet-ops missing required contract token: {required}")

        # Strict ADR-014 purity: zero personal paths, hostnames, IPs, or emails in skill body/content
        non_header_lines = [
            ln for ln in combined.splitlines() if not ln.strip().startswith("<!--")
        ]
        lowered = "\n".join(non_header_lines).lower()
        for forbidden in ("/home/kuasha", "kuasha@", "192.168.", "100.64.", "10.0.", "@gmail.com", "steamdeck", "rog-ally"):
            self.assertNotIn(forbidden, lowered, f"fleet-ops violates ADR-014 purity with '{forbidden}'")

    def test_cockpit_director_skill_documents_4_rings(self) -> None:
        """cockpit-director SKILL.md documents all 4 concentric routing rings."""
        cockpit = get_skill("cockpit-director")
        self.assertIsNotNone(cockpit)
        body = cockpit.body
        for required in (
            "Ring 1 — Inward",
            "Ring 2 — Workstation",
            "Ring 3 — Local Fleet",
            "Ring 4 — Cloud Burst",
            "agyis cockpit route",
            "fleet-ops",
            "agyis onboard --remote-agent",
            "agyis fleet harvest",
        ):
            self.assertIn(required, body, f"cockpit-director SKILL.md missing '{required}'")

    def test_d3_skill_consolidation_removes_9_micro_skills_and_links_packs(self) -> None:
        """Exactly 9 legacy micro-skills removed; consolidated packs & Wave 6 fleet symlinks intact."""
        import os
        from harness.skills import GROUP_PRESETS

        repo_root = Path(__file__).resolve().parents[2]
        skills_root = repo_root / "harness" / "skills"
        agents_skills = repo_root / ".agents" / "skills"

        removed_micro_skills = (
            "agyis-stack-backend",
            "agyis-stack-python",
            "agyis-stack-shell",
            "agyis-stack-systems",
            "agyis-stack-typescript",
            "agyis-test-cargo",
            "agyis-test-go",
            "agyis-test-node",
            "agyis-test-python",
        )
        for old in removed_micro_skills:
            self.assertFalse((skills_root / old).exists(), f"Removed micro-skill still present: {old}")
            self.assertFalse((agents_skills / old).exists(), f"Stale symlink still present: {old}")
            self.assertFalse((agents_skills / old).is_symlink(), f"Dangling symlink still present: {old}")

        for new_pack in ("agyis-stack-standards", "agyis-test-contracts", "fleet-ops", "fleet", "fleet-monitor"):
            self.assertTrue((skills_root / new_pack / "SKILL.md").is_file())
            link = agents_skills / new_pack
            self.assertTrue(link.is_symlink())
            self.assertEqual(os.readlink(link).replace("\\", "/"), f"../../harness/skills/{new_pack}")

        expected_count = sum(1 for p in skills_root.glob("*/SKILL.md") if p.is_file())
        self.assertGreater(expected_count, 0)
        self.assertEqual(len(list_skills()), expected_count)
        self.assertEqual(GROUP_PRESETS["stack"], ["agyis-stack-standards"])
        self.assertEqual(GROUP_PRESETS["testing"], ["agyis-test-contracts", "agyis-test-harmonize"])
        for fleet_sk in ("fleet", "fleet-monitor", "fleet-ops"):
            self.assertIn(fleet_sk, GROUP_PRESETS["fleet"])
            self.assertIn(fleet_sk, GROUP_PRESETS["workflow"])
        self.assertIn("fleet-ops", GROUP_PRESETS["ops"])

    def test_fleet_coordinator_and_monitor_skills_contracts_and_adr014(self) -> None:
        """Wave 6 /fleet coordinator & fleet-monitor watchdog skills satisfy frontmatter, symlink, sync, and ADR-014 contracts."""
        import importlib.resources as ir
        import os
        from harness.skills import GROUP_PRESETS

        repo_root = Path(__file__).resolve().parents[2]
        agents_skills = repo_root / ".agents" / "skills"

        # 1. /fleet Coordinator Skill
        fleet_spec = get_skill("fleet")
        self.assertIsNotNone(fleet_spec, "fleet skill must be discoverable")
        assert fleet_spec is not None
        self.assertEqual(fleet_spec.name, "fleet")
        self.assertTrue(fleet_spec.disable_model_invocation, "/fleet must set disable-model-invocation: true")
        self.assertFalse(fleet_spec.disable_slash_command, "/fleet must remain user-invocable via slash command")
        self.assertGreater(len(fleet_spec.description), 40)

        fleet_link = agents_skills / "fleet"
        self.assertTrue(fleet_link.is_symlink())
        self.assertEqual(os.readlink(fleet_link).replace("\\", "/"), "../../harness/skills/fleet")
        self.assertTrue((fleet_link / "SKILL.md").resolve().is_file())

        fleet_ref = fleet_spec.path.parent / "references" / "fleet-board-and-plan.md"
        self.assertTrue(fleet_ref.is_file(), "fleet companion reference missing")
        self.assertTrue((ir.files("harness.skills") / "fleet" / "SKILL.md").is_file())
        self.assertTrue((ir.files("harness.skills") / "fleet" / "references" / "fleet-board-and-plan.md").is_file())

        fleet_raw = fleet_spec.path.read_text(encoding="utf-8")
        fleet_ref_raw = fleet_ref.read_text(encoding="utf-8")
        fleet_combined = fleet_raw + "\n" + fleet_ref_raw
        self.assertNotIn("](../", fleet_raw, "fleet SKILL.md must not contain fragile relative ../ links")

        for required in (
            "Zero Coordinator Code Thrash",
            "author != verifier",
            "fleet-ops",
            "fleet_init_session",
            "fleet_add",
            "fleet_post",
            "fleet_read",
            "fleet_status",
            "fleet_plan",
            "fleet_land",
            "fleet_kill",
            "agyis fleet start",
            "agyis fleet status --json",
            "agyis fleet quota",
            "agyis fleet route",
            "agyis fleet wait-event",
            "headless_stream",
            "--visible",
            'workspace: "share"',
            "HEAD:refs/fleet/",
            ".worktrees/fleet-",
            "--cloud",
            "plan.json",
            "fleet-monitor",
            "[Open the Fleet UI](sidecar://agyis-harness/fleet_board/)",
            "[FLEET-WAKE]",
            "agentapi",
            "SendUserCascadeMessage",
            "Screenshot:",
            ".agents/artifacts/fleet/FLEET_LEDGER.md",
            "Gate 2",
            "git merge --no-ff -S",
            "[done]",
        ):
            self.assertIn(required, fleet_combined, f"fleet skill missing required contract token: {required}")

        # 2. fleet-monitor Stall & Tunnel Watchdog Skill
        mon_spec = get_skill("fleet-monitor")
        self.assertIsNotNone(mon_spec, "fleet-monitor skill must be discoverable")
        assert mon_spec is not None
        self.assertEqual(mon_spec.name, "fleet-monitor")
        self.assertEqual(get_skill("fleet_monitor"), mon_spec)
        self.assertTrue(mon_spec.disable_slash_command, "fleet-monitor must set disable-slash-command: true")
        self.assertFalse(mon_spec.disable_model_invocation, "fleet-monitor must be loadable by monitor worker")
        self.assertGreater(len(mon_spec.description), 40)

        mon_link = agents_skills / "fleet-monitor"
        self.assertTrue(mon_link.is_symlink())
        self.assertEqual(os.readlink(mon_link).replace("\\", "/"), "../../harness/skills/fleet-monitor")
        self.assertTrue((mon_link / "SKILL.md").resolve().is_file())
        self.assertTrue((ir.files("harness.skills") / "fleet-monitor" / "SKILL.md").is_file())

        mon_raw = mon_spec.path.read_text(encoding="utf-8")
        self.assertNotIn("](../", mon_raw, "fleet-monitor SKILL.md must not contain fragile relative ../ links")
        for required in (
            "*/3 * * * *",
            "IsDaemon=True",
            "fleet_read(status=True)",
            "agyis fleet status --json",
            "agyis fleet recover",
            ">10m",
            "429",
            "@coordinator [stall]",
            "[done]",
            "5 consecutive idle ticks",
            "~15m",
            "manage_task",
            "@monitor resume",
        ):
            self.assertIn(required, mon_raw, f"fleet-monitor skill missing required contract token: {required}")

        # 3. Strict ADR-014 purity across both skills and references (excluding SPDX comments)
        all_non_header = [
            ln
            for ln in (fleet_combined + "\n" + mon_raw).splitlines()
            if not ln.strip().startswith("<!--")
        ]
        lowered = "\n".join(all_non_header).lower()
        for forbidden in (
            "/home/kuasha",
            "kuasha@",
            "/home/",
            "192.168.",
            "100.64.",
            "10.0.",
            "@gmail.com",
            "steamdeck",
            "rog-ally",
            "kuasha-z490ud",
            "devbox",
            "psl-0000",
            "purrfecthq",
        ):
            self.assertNotIn(
                forbidden,
                lowered,
                f"Wave 6 fleet skills violate ADR-014 purity with '{forbidden}'",
            )

        # 4. Selective sync via GROUP_PRESETS["fleet"] includes both skills + references
        self.assertIn("fleet", GROUP_PRESETS["fleet"])
        self.assertIn("fleet-monitor", GROUP_PRESETS["fleet"])
        with tempfile.TemporaryDirectory() as tmpdir:
            dst = Path(tmpdir) / "synced_fleet"
            sync_skills(target_dir=dst, group="fleet")
            self.assertTrue((dst / "fleet" / "SKILL.md").is_file())
            self.assertTrue((dst / "fleet" / "references" / "fleet-board-and-plan.md").is_file())
            self.assertTrue((dst / "fleet-monitor" / "SKILL.md").is_file())
            self.assertTrue((dst / "fleet-ops" / "SKILL.md").is_file())

    def test_cmd_skills_groups_by_provenance_and_stays_compact_single_line(self) -> None:
        """agyis skills groups by Workspace/Plugin/Global/Built-in, collapses multiline bullets, and stays <10KB."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ws = root / "ws"
            cfg = root / "cfg"
            (ws / ".agents" / "skills" / "ws-skill").mkdir(parents=True)
            (ws / ".agents" / "skills" / "ws-skill" / "SKILL.md").write_text(
                "---\nname: ws-skill\ndescription: >-\n  Line one\n  - Bullet A\n  - Bullet B\n---\n# ws\n",
                encoding="utf-8",
            )
            (cfg / "skills" / "global-skill").mkdir(parents=True)
            (cfg / "skills" / "global-skill" / "SKILL.md").write_text(
                "---\nname: global-skill\ndescription: Global user skill\n---\n# global\n",
                encoding="utf-8",
            )
            for i in range(60):
                pdir = cfg / "plugins" / "demo-plug" / "skills" / f"plug-skill-{i:02d}"
                pdir.mkdir(parents=True)
                (pdir / "SKILL.md").write_text(
                    f"---\nname: plug-skill-{i:02d}\ndescription: |\n  Multi line {i}\n  - item one\n  - item two with very long prose {'x' * 150}\n---\n# p\n",
                    encoding="utf-8",
                )

            args = argparse.Namespace(
                prune_duplicates=False,
                sync=False,
                name=None,
                json=False,
                workspace=str(ws),
                config_dir=str(cfg),
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf), patch("harness.subagents.liveness.get_app_data_dir", return_value=root / "app"):
                rc = cmd_skills(args)
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertLess(len(out.encode("utf-8")), 10240)
            self.assertIn("Workspace (1):", out)
            self.assertIn("Plugin (60):", out)
            self.assertIn("Global (1):", out)
            self.assertIn("Built-in (", out)
            for line in out.splitlines():
                if line.startswith("  • "):
                    self.assertNotIn("\n", line)
                    if "plug-skill-" in line:
                        self.assertIn("...", line)


class TestSkillsDedupGate(unittest.TestCase):
    """Test suite for in-tree skills deduplication verification gate."""

    def test_current_repo_skills_are_pure_symlinks(self) -> None:
        """Every skill in .agents/skills mirroring harness/skills must be a valid symlink."""
        repo_root = Path(__file__).resolve().parents[2]
        result = check_in_tree_skills_symlinks(repo_root)
        self.assertEqual(
            result["status"],
            "PASS",
            f"In-tree skills deduplication gate failed in repository: {result.get('details')}",
        )
        self.assertGreater(result["checked"], 10, "Expected at least 10 in-tree mirrored skills to be checked")
        self.assertEqual(len(result["violations"]), 0)

        harness_skills = repo_root / "harness" / "skills"
        agents_skills = repo_root / ".agents" / "skills"

        for item in sorted(agents_skills.iterdir()):
            if item.name.startswith("."):
                continue
            mirror = harness_skills / item.name
            if mirror.is_dir() and (mirror / "SKILL.md").is_file():
                self.assertTrue(
                    item.is_symlink(),
                    f"Skill '{item.name}' in .agents/skills must be a symlink to harness/skills/{item.name}",
                )
                link_target = os.readlink(item).replace("\\", "/")
                expected_rel = f"../../harness/skills/{item.name}"
                self.assertEqual(
                    link_target,
                    expected_rel,
                    f"Symlink for '{item.name}' must point to '{expected_rel}', got '{link_target}'",
                )
                self.assertEqual(item.resolve(), mirror.resolve())

    def test_gate_detects_physical_copy_violation(self) -> None:
        """Gate must fail if a mirrored skill is an independent directory copy."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            h_skill = ws / "harness" / "skills" / "sample-skill"
            h_skill.mkdir(parents=True)
            (h_skill / "SKILL.md").write_text("# Sample Skill\n", encoding="utf-8")

            a_skill = ws / ".agents" / "skills" / "sample-skill"
            a_skill.mkdir(parents=True)
            (a_skill / "SKILL.md").write_text("# Copied Sample Skill\n", encoding="utf-8")

            result = check_in_tree_skills_symlinks(ws)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(len(result["violations"]), 1)
            self.assertEqual(result["violations"][0]["skill"], "sample-skill")
            self.assertIn("physical copy", result["violations"][0]["reason"])

    def test_gate_detects_wrong_symlink_target(self) -> None:
        """Gate must fail if a symlink points to an improper target path."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            h_skill = ws / "harness" / "skills" / "sample-skill"
            h_skill.mkdir(parents=True)
            (h_skill / "SKILL.md").write_text("# Sample Skill\n", encoding="utf-8")

            a_dir = ws / ".agents" / "skills"
            a_dir.mkdir(parents=True)
            symlink_or_skip(self, a_dir / "sample-skill", Path("../../other/path"))

            result = check_in_tree_skills_symlinks(ws)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(len(result["violations"]), 1)
            self.assertIn("Symlink points to", result["violations"][0]["reason"])

    def test_gate_allows_custom_unmirrored_workspace_skills(self) -> None:
        """Gate permits legitimate custom repo-specific skills that do not exist in harness/skills."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            h_skill = ws / "harness" / "skills" / "core-skill"
            h_skill.mkdir(parents=True)
            (h_skill / "SKILL.md").write_text("# Core Skill\n", encoding="utf-8")

            a_dir = ws / ".agents" / "skills"
            a_dir.mkdir(parents=True)
            symlink_or_skip(
                self,
                a_dir / "core-skill",
                Path(os.path.normpath("../../harness/skills/core-skill")),
                target_is_directory=True,
            )
            custom_skill = a_dir / "my-custom-tool"
            custom_skill.mkdir()
            (custom_skill / "SKILL.md").write_text("# Custom Skill\n", encoding="utf-8")

            result = check_in_tree_skills_symlinks(ws)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["checked"], 1)
            self.assertEqual(len(result["violations"]), 0)

    def test_gate_detects_absolute_symlink_violation(self) -> None:
        """Gate must reject absolute symlinks to prevent machine-local non-portable paths."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            h_skill = ws / "harness" / "skills" / "sample-skill"
            h_skill.mkdir(parents=True)
            (h_skill / "SKILL.md").write_text("# Sample Skill\n", encoding="utf-8")

            a_dir = ws / ".agents" / "skills"
            a_dir.mkdir(parents=True)
            symlink_or_skip(self, a_dir / "sample-skill", h_skill.resolve())

            result = check_in_tree_skills_symlinks(ws)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(len(result["violations"]), 1)
            self.assertIn("Symlink points to", result["violations"][0]["reason"])

    def test_gate_detects_broken_symlink_violation(self) -> None:
        """Gate must reject broken symlinks that point to deleted or non-existent directories."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            h_skill = ws / "harness" / "skills" / "sample-skill"
            h_skill.mkdir(parents=True)
            (h_skill / "SKILL.md").write_text("# Sample Skill\n", encoding="utf-8")

            a_dir = ws / ".agents" / "skills"
            a_dir.mkdir(parents=True)
            symlink_or_skip(self, a_dir / "sample-skill", Path("../../harness/skills/sample-skill"))
            shutil.rmtree(h_skill)
            dummy = ws / "harness" / "skills" / "other-skill"
            dummy.mkdir(parents=True)
            (dummy / "SKILL.md").write_text("# Other\n", encoding="utf-8")

            (ws / "harness" / "skills" / "sample-skill").write_text("not a dir", encoding="utf-8")

            broken_skill = a_dir / "other-skill"
            symlink_or_skip(self, broken_skill, Path("../../harness/skills/nonexistent"))

            result = check_in_tree_skills_symlinks(ws)
            self.assertEqual(result["status"], "FAIL")

    def test_gate_passes_on_non_harness_workspace(self) -> None:
        """Gate safely skips and passes on non-in-tree workspaces."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            result = check_in_tree_skills_symlinks(ws)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["checked"], 0)

    def test_enforce_single_source_skills_prunes_standalone_global_shadows(self) -> None:
        """enforce_single_source_skills prunes workspace copies/symlinks shadowing <config_dir>/skills/* even with 0 plugins."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            cfg = root / "config"
            ws = root / "consumer_ws"

            standalone = cfg / "skills" / "reverse-engineer-anything"
            standalone.mkdir(parents=True)
            (standalone / "SKILL.md").write_text("# Global REA\n", encoding="utf-8")
            (cfg / "plugins").mkdir(parents=True)

            ws_skills = ws / ".agents" / "skills"
            ws_skills.mkdir(parents=True)
            ws_link = ws_skills / "reverse-engineer-anything"
            symlink_or_skip(self, ws_link, standalone)

            standalone2 = cfg / "skills" / "global-tool"
            standalone2.mkdir(parents=True)
            (standalone2 / "SKILL.md").write_text("# Global Tool\n", encoding="utf-8")
            ws_copy = ws_skills / "global-tool"
            ws_copy.mkdir(parents=True)
            (ws_copy / "SKILL.md").write_text("# Copy\n", encoding="utf-8")

            ws_custom = ws_skills / "repo-local-only"
            ws_custom.mkdir(parents=True)
            (ws_custom / "SKILL.md").write_text("# Repo Local\n", encoding="utf-8")

            removed = enforce_single_source_skills(config_dir=cfg, workspace_dir=ws, dry_run=False)
            self.assertIn(str(ws_link), removed)
            self.assertIn(str(ws_copy), removed)
            self.assertFalse(ws_link.exists() or ws_link.is_symlink())
            self.assertFalse(ws_copy.exists())
            self.assertTrue((standalone / "SKILL.md").is_file())
            self.assertTrue((standalone2 / "SKILL.md").is_file())
            self.assertTrue((ws_custom / "SKILL.md").is_file())

    def test_check_duplicate_skills_handles_empty_and_named_workspace_plugin_json(self) -> None:
        """check_duplicate_skills ignores missing 'name' in plugin.json ({}) and skips self-named plugin."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cfg = root / "config"
            ws = root / "ws"
            (ws / ".agents" / "skills" / "demo-skill").mkdir(parents=True)
            (ws / ".agents" / "skills" / "demo-skill" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
            (cfg / "plugins" / "demo-plugin" / "skills" / "demo-skill").mkdir(parents=True)
            (cfg / "plugins" / "demo-plugin" / "skills" / "demo-skill" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")

            (ws / "plugin.json").write_text("{}", encoding="utf-8")
            res_empty = check_duplicate_skills(workspace_root=ws, config_dir=cfg)
            self.assertEqual(res_empty["status"], "WARNING")
            self.assertEqual(res_empty["duplicates"], ["demo-skill"])

            (ws / "plugin.json").write_text("[]", encoding="utf-8")
            res_list = check_duplicate_skills(workspace_root=ws, config_dir=cfg)
            self.assertEqual(res_list["status"], "WARNING")
            self.assertEqual(res_list["duplicates"], ["demo-skill"])

            (ws / "plugin.json").write_text('{\n  // JSONC comment\n  "name": "demo-plugin",\n}\n', encoding="utf-8")
            res_self = check_duplicate_skills(workspace_root=ws, config_dir=cfg)
            self.assertEqual(res_self["status"], "PASS")
            self.assertEqual(res_self["duplicates"], [])

    def test_core_and_opt_in_skill_packs_partition_bundled_skills(self) -> None:
        """Decision A7: 14 core + 3 disjoint opt-in packs (7 + 3 + 8 = 18) partition all 32 bundled skills."""
        self.assertEqual(len(CORE_SKILLS), 14)
        self.assertEqual(set(OPT_IN_SKILL_PACKS.keys()), {"host-ops", "sec-re-desktop", "obs-migration-ext"})
        self.assertEqual(len(OPT_IN_SKILL_PACKS["host-ops"]), 7)
        self.assertEqual(len(OPT_IN_SKILL_PACKS["sec-re-desktop"]), 3)
        self.assertEqual(len(OPT_IN_SKILL_PACKS["obs-migration-ext"]), 8)

        all_sets = [set(CORE_SKILLS), *(set(v) for v in OPT_IN_SKILL_PACKS.values())]
        seen: set[str] = set()
        for group in all_sets:
            self.assertTrue(seen.isdisjoint(group), f"Overlap detected: {seen & group}")
            seen |= group

        bundled = list_skills()
        self.assertEqual(len(bundled), 32)
        self.assertEqual(seen, {s.name for s in bundled})

        for spec in bundled:
            self.assertEqual(spec.pack, classify_skill_pack(spec.name))
            self.assertIn(spec.pack, {"core", "host-ops", "sec-re-desktop", "obs-migration-ext"})
        self.assertEqual(classify_skill_pack("my_custom_repo_skill"), "custom")


if __name__ == "__main__":
    unittest.main()


