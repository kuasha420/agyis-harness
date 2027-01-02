# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for 2x workspace/plugin skill duplication detection, onboarding, and healing (v2.2 D3)."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.commands.onboard import cmd_onboard
from harness.commands.skills import cmd_skills
from harness.delivery.skill_dedup import (
    canonical_skill_key,
    detect_duplicate_skills,
    enforce_single_source_skills,
    get_global_shadowed_skill_keys,
    get_plugin_provided_skills,
)
from harness.runtime.healing import heal_environment
from harness.runtime.hygiene_checks import check_duplicate_skills, check_in_tree_skills_symlinks
from tests.helpers.fixtures import symlink_or_skip
from tests.helpers.git import commit_file, git_run

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_skill(skill_dir: Path, name: str, description: str = "Test skill description") -> Path:
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n",
        encoding="utf-8",
    )
    return skill_md


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "TestUser"], cwd=repo_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_path, check=True)
    (repo_path / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    (repo_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_path, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class TestSkillsDuplicationFix(unittest.TestCase):
    """Tests 2x workspace/plugin skill duplicate detection, prevention in onboard/skills, and doctor --heal."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.cfg = self.root / "config"
        self.plugin_skills = self.cfg / "plugins" / "agyis-harness" / "skills"
        for sname in ("code-review", "agyis-stack-standards", "agyis-test-contracts", "watchtower"):
            _write_skill(self.plugin_skills / sname, sname)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detect_and_heal_variants_symlinks_frontmatter_and_alt_agents_dir(self) -> None:
        """Detects and prunes copies, symlinks, broken symlinks, _/- aliases, frontmatter shadows, legacy psl-*, and _agents/skills."""
        ws = self.root / "consumer"
        ws_skills = ws / ".agents" / "skills"
        alt_skills = ws / "_agents" / "skills"
        ws_skills.mkdir(parents=True)
        alt_skills.mkdir(parents=True)

        # 1. Symlink duplicate to plugin skill
        symlink_or_skip(self, ws_skills / "code-review", self.plugin_skills / "code-review")
        # 2. Underscore variant copy
        _write_skill(ws_skills / "agyis_stack_python", "agyis-stack-python")
        # 3. Legacy renamed psl-* copy
        _write_skill(ws_skills / "psl-test-python", "psl-test-python")
        # 4. Frontmatter name shadow under different dir name
        _write_skill(ws_skills / "local-wt-alias", "watchtower")
        # 5. Alt _agents/skills duplicate copy
        _write_skill(alt_skills / "code-review", "code-review")
        # 6. Dangling symlink shadowing a plugin skill
        symlink_or_skip(self, ws_skills / "watchtower", self.root / "deleted_target")
        # 7. Repo-local custom skill that MUST survive healing
        _write_skill(ws_skills / "repo-local-custom", "repo-local-custom")

        detected = check_duplicate_skills(workspace_root=ws, config_dir=self.cfg)
        self.assertEqual(detected["status"], "WARNING")
        for expected in ("agyis-stack-standards", "agyis-test-contracts", "code-review", "watchtower"):
            self.assertIn(expected, detected["duplicates"])
        self.assertNotIn("repo-local-custom", detected["duplicates"])

        # Heal via doctor's heal_environment
        audit = {"os_family": "linux", "duplicate_skills": detected, "tiers": {}}
        actions = heal_environment(
            audit,
            REPO_ROOT / "harness" / "runtime" / "matrix.json",
            workspace_dir=ws,
            config_dir=self.cfg,
        )
        self.assertTrue(any("Pruned 6 duplicate skill(s)" in act for act in actions), f"Unexpected actions: {actions}")

        # All 6 duplicates removed; custom skill untouched; re-check passes
        self.assertFalse((ws_skills / "code-review").is_symlink())
        self.assertFalse((ws_skills / "agyis_stack_python").exists())
        self.assertFalse((ws_skills / "psl-test-python").exists())
        self.assertFalse((ws_skills / "local-wt-alias").exists())
        self.assertFalse((alt_skills / "code-review").exists())
        self.assertFalse((ws_skills / "watchtower").is_symlink())
        self.assertTrue((ws_skills / "repo-local-custom" / "SKILL.md").is_file())

        after = check_duplicate_skills(workspace_root=ws, config_dir=self.cfg)
        self.assertEqual(after["status"], "PASS")
        self.assertEqual(after["duplicates"], [])

    def test_get_plugin_provided_skills_unions_all_plugins_and_respects_disabled(self) -> None:
        """get_plugin_provided_skills scans all active plugins even when plugin_skills_dir is passed, skipping disabled ones."""
        other_skills = self.cfg / "plugins" / "other-plugin" / "skills"
        _write_skill(other_skills / "other-cap", "other-cap")

        disabled_skills = self.cfg / "plugins" / "disabled-plugin" / "skills"
        _write_skill(disabled_skills / "off-cap", "off-cap")
        (self.cfg / "config.json").write_text(
            json.dumps({"plugins": {"disabled-plugin": {"enabled": False}}}),
            encoding="utf-8",
        )

        # Also ensure single-plugin frozen-wheel mirror (skills/ + harness/skills/) does not self-collide
        _write_skill(self.cfg / "plugins" / "agyis-harness" / "harness" / "skills" / "watchtower", "watchtower")

        names = get_plugin_provided_skills(self.cfg, plugin_skills_dir=self.plugin_skills)
        self.assertIn("code-review", names)
        self.assertIn("other-cap", names)
        self.assertNotIn("off-cap", names)

        ws = self.root / "clean_ws"
        ws.mkdir()
        res = detect_duplicate_skills(workspace_root=ws, config_dir=self.cfg)
        self.assertEqual(res["status"], "PASS")

        keys = get_global_shadowed_skill_keys(self.cfg)
        self.assertIn("agyis-stack-standards", keys)
        self.assertIn(canonical_skill_key("psl-stack-python"), keys)
        self.assertIn(canonical_skill_key("agyis-stack-python"), keys)
        self.assertEqual(len(keys), 5)

    def test_skills_cli_prune_path_classification_and_sync_avoids_duplication(self) -> None:
        """skills --prune-duplicates separates sibling-prefix paths cleanly and --sync skips active plugin skills."""
        # Sibling prefix trap: ws=/tmp/.../ws and cfg=/tmp/.../ws_cfg
        ws = self.root / "ws"
        ws_cfg = self.root / "ws_cfg"
        _write_skill(ws_cfg / "plugins" / "agyis-harness" / "skills" / "agyis-stack-standards", "agyis-stack-standards")
        _write_skill(ws_cfg / "plugins" / "agyis-harness" / "skills" / "agyis-test-contracts", "agyis-test-contracts")
        _write_skill(ws_cfg / "skills" / "agyis-stack-python", "agyis-stack-python")
        _write_skill(ws / ".agents" / "skills" / "agyis-stack-python", "agyis-stack-python")
        _write_skill(ws / ".agents" / "skills" / "custom-only", "custom-only")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_skills(
                argparse.Namespace(
                    prune_duplicates=True,
                    workspace=str(ws),
                    config_dir=str(ws_cfg),
                    dry_run=False,
                    json=True,
                )
            )
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["total_pruned"], 2)
        self.assertEqual(len(payload["pruned_workspace"]), 1)
        self.assertEqual(len(payload["pruned_config"]), 1)
        self.assertTrue(payload["pruned_workspace"][0].startswith(str(ws / ".agents")))
        self.assertTrue(payload["pruned_config"][0].startswith(str(ws_cfg / "skills")))
        self.assertIn("agyis-stack-standards", payload["detected_duplicates"])
        self.assertTrue((ws / ".agents" / "skills" / "custom-only" / "SKILL.md").is_file())

        # Now run `skills --sync --stack python` -> must skip both plugin-provided skills (0 duplicates created)
        sync_buf = io.StringIO()
        with redirect_stdout(sync_buf):
            rc_sync = cmd_skills(
                argparse.Namespace(
                    prune_duplicates=False,
                    sync=True,
                    workspace=str(ws),
                    config_dir=str(ws_cfg),
                    stack="python",
                    group=None,
                    skills=None,
                    name=None,
                    override=False,
                    no_dedup=False,
                    json=True,
                )
            )
        self.assertEqual(rc_sync, 0)
        sync_data = json.loads(sync_buf.getvalue())
        self.assertEqual(sync_data["synced"], [])
        self.assertEqual(sorted(sync_data["skipped_global"]), ["agyis-stack-standards", "agyis-test-contracts"])
        self.assertFalse((ws / ".agents" / "skills" / "agyis-stack-standards").exists())
        self.assertFalse((ws / ".agents" / "skills" / "agyis-test-contracts").exists())

    def test_onboard_skips_plugin_skills_and_prunes_existing_symlinks_preserving_custom(self) -> None:
        """onboard avoids duplicating global plugin skills (incl. via AGYIS_PLUGINS_DIR) while preserving custom skills."""
        repo = self.root / "onboard-target"
        _init_git_repo(repo)

        # Pre-existing symlink duplicate, legacy workflow with underscore, and custom skill
        ws_skills = repo / ".agents" / "skills"
        ws_skills.mkdir(parents=True)
        symlink_or_skip(self, ws_skills / "code-review", self.plugin_skills / "code-review")
        _write_skill(ws_skills / "custom-domain-skill", "custom-domain-skill")

        legacy_wf = repo / ".agent" / "workflows"
        legacy_wf.mkdir(parents=True)
        (legacy_wf / "code_review.md").write_text("# Legacy workflow colliding with plugin\n", encoding="utf-8")

        git_run(repo, "add", ".")
        git_run(repo, "commit", "-q", "-m", "add skills")

        out_buf = io.StringIO()
        env_override = {"AGYIS_PLUGINS_DIR": str(self.cfg / "plugins" / "agyis-harness")}
        with patch.dict(os.environ, env_override, clear=False), redirect_stdout(out_buf):
            rc = cmd_onboard(repo, lang="python", json_output=True)
        self.assertEqual(rc, 0)
        res = json.loads(out_buf.getvalue())
        self.assertEqual(res["skills_provisioned"], [])
        self.assertFalse((ws_skills / "agyis-stack-standards").exists())
        self.assertFalse((ws_skills / "agyis-test-contracts").exists())
        self.assertFalse((ws_skills / "code-review").is_symlink())
        self.assertFalse((ws_skills / "code_review").exists())
        self.assertTrue((ws_skills / "custom-domain-skill" / "SKILL.md").is_file())
        self.assertEqual(check_duplicate_skills(workspace_root=repo, config_dir=self.cfg)["status"], "PASS")

    def test_third_party_plugin_repo_preserves_own_skills_but_prunes_agyis_duplicates(self) -> None:
        """A third-party plugin repo keeps its own skills while pruning duplicates of agyis-harness."""
        ws = self.root / "third_party_plugin"
        ws.mkdir()
        (ws / "plugin.json").write_text(json.dumps({"name": "my-ext-plugin"}), encoding="utf-8")
        _write_skill(self.cfg / "plugins" / "my-ext-plugin" / "skills" / "ext-only", "ext-only")
        _write_skill(ws / ".agents" / "skills" / "ext-only", "ext-only")
        _write_skill(ws / ".agents" / "skills" / "code-review", "code-review")

        before = check_duplicate_skills(workspace_root=ws, config_dir=self.cfg)
        self.assertEqual(before["status"], "WARNING")
        self.assertEqual(before["duplicates"], ["code-review"])

        removed = enforce_single_source_skills(config_dir=self.cfg, workspace_dir=ws, dry_run=False)
        self.assertEqual(len(removed), 1)
        self.assertFalse((ws / ".agents" / "skills" / "code-review").exists())
        self.assertTrue((ws / ".agents" / "skills" / "ext-only" / "SKILL.md").is_file())
        self.assertEqual(check_duplicate_skills(workspace_root=ws, config_dir=self.cfg)["status"], "PASS")

    def test_doctor_and_skills_list_respect_agyis_config_dir_env(self) -> None:
        """check_duplicate_skills, heal_environment, and skills list honor AGYIS_CONFIG_DIR consistently."""
        ws = self.root / "env_ws"
        ws_skills = ws / ".agents" / "skills"
        _write_skill(ws_skills / "code-review", "code-review")
        _write_skill(ws_skills / "unique-ws-skill", "unique-ws-skill")

        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(self.cfg)}, clear=False):
            detected = check_duplicate_skills(workspace_root=ws)
            self.assertEqual(detected["status"], "WARNING")
            self.assertEqual(detected["duplicates"], ["code-review"])

            list_buf = io.StringIO()
            with redirect_stdout(list_buf):
                rc = cmd_skills(
                    argparse.Namespace(
                        prune_duplicates=False,
                        sync=False,
                        name=None,
                        workspace=str(ws),
                        config_dir=None,
                        json=False,
                    )
                )
            self.assertEqual(rc, 0)
            self.assertIn("Duplicate skills detected (1)", list_buf.getvalue())
            self.assertIn("agyis skills --prune-duplicates", list_buf.getvalue())

            audit = {"os_family": "linux", "duplicate_skills": detected, "tiers": {}}
            actions = heal_environment(
                audit,
                REPO_ROOT / "harness" / "runtime" / "matrix.json",
                workspace_dir=ws,
            )
            self.assertTrue(any("Pruned 1 duplicate skill(s)" in a for a in actions))
            self.assertFalse((ws_skills / "code-review").exists())
            self.assertTrue((ws_skills / "unique-ws-skill" / "SKILL.md").is_file())
            self.assertEqual(check_duplicate_skills(workspace_root=ws)["status"], "PASS")

    def test_reverse_linked_standalone_and_internal_alt_agents_parity(self) -> None:
        """Reverse-linked standalone->workspace passes cleanly, and .agents/_agents internal duplicates heal cleanly."""
        empty_cfg = self.root / "empty_cfg"
        (empty_cfg / "skills").mkdir(parents=True)
        ws = self.root / "parity_ws"

        # Case 1: Reverse-linked standalone symlink -> canonical non-symlink workspace skill (no plugin shadow)
        ws_local = ws / ".agents" / "skills" / "my-local"
        _write_skill(ws_local, "my-local")
        symlink_or_skip(self, empty_cfg / "skills" / "my-local", ws_local)

        self.assertEqual(detect_duplicate_skills(workspace_root=ws, config_dir=empty_cfg)["status"], "PASS")
        self.assertEqual(enforce_single_source_skills(config_dir=empty_cfg, workspace_dir=ws, dry_run=False), [])
        self.assertTrue((ws_local / "SKILL.md").is_file())

        # Case 2: Repo-local custom skill duplicated across .agents/skills and _agents/skills (0 plugins)
        _write_skill(ws / ".agents" / "skills" / "my-local2", "my-local2")
        _write_skill(ws / "_agents" / "skills" / "my-local2", "my-local2")

        before = detect_duplicate_skills(workspace_root=ws, config_dir=empty_cfg)
        self.assertEqual(before["status"], "WARNING")
        self.assertEqual(before["duplicates"], ["my-local2"])

        pruned = enforce_single_source_skills(config_dir=empty_cfg, workspace_dir=ws, dry_run=False)
        self.assertEqual(pruned, [str(ws / "_agents" / "skills" / "my-local2")])
        self.assertFalse((ws / "_agents" / "skills" / "my-local2").exists())
        self.assertTrue((ws / ".agents" / "skills" / "my-local2" / "SKILL.md").is_file())
        self.assertEqual(detect_duplicate_skills(workspace_root=ws, config_dir=empty_cfg)["status"], "PASS")

    def test_skills_sync_target_dir_dedups_workspace_but_allows_external_export(self) -> None:
        """--sync --target-dir <ws>/.agents/skills enforces plugin dedup while non-workspace export dir still writes."""
        ws = self.root / "target_dir_ws"
        ws_dest = ws / ".agents" / "skills"
        ws_dest.mkdir(parents=True)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_skills(
                argparse.Namespace(
                    prune_duplicates=False,
                    sync=True,
                    target_dir=str(ws_dest),
                    workspace=None,
                    config_dir=str(self.cfg),
                    stack="python",
                    group=None,
                    skills=None,
                    name=None,
                    override=False,
                    no_dedup=False,
                    json=True,
                )
            )
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["synced"], [])
        self.assertEqual(sorted(data["skipped_global"]), ["agyis-stack-standards", "agyis-test-contracts"])
        self.assertFalse((ws_dest / "agyis-stack-standards").exists())

        # Non-workspace export target_dir (does not end in .agents/skills or _agents/skills) still exports
        export_dest = self.root / "export_bundle"
        exp_buf = io.StringIO()
        with redirect_stdout(exp_buf):
            rc_exp = cmd_skills(
                argparse.Namespace(
                    prune_duplicates=False,
                    sync=True,
                    target_dir=str(export_dest),
                    workspace=None,
                    config_dir=str(self.cfg),
                    stack="python",
                    group=None,
                    skills=None,
                    name=None,
                    override=False,
                    no_dedup=False,
                    json=True,
                )
            )
        self.assertEqual(rc_exp, 0)
        exp_data = json.loads(exp_buf.getvalue())
        self.assertEqual(len(exp_data["synced"]), 2)
        self.assertTrue((export_dest / "agyis-stack-standards" / "SKILL.md").is_file())

    def test_self_repo_in_tree_symlinks_preserved(self) -> None:
        """Self-repo in-tree skill symlinks remain clean and valid for sync-check and plugin validate."""
        in_tree = check_in_tree_skills_symlinks(REPO_ROOT)
        self.assertEqual(in_tree["status"], "PASS")
        self.assertEqual(in_tree["violations"], [])

        # Even when agyis-harness is installed globally, self-repo check passes and preserves in-tree links
        self_dup = check_duplicate_skills(workspace_root=REPO_ROOT, config_dir=self.cfg)
        self.assertEqual(self_dup["status"], "PASS")
        self.assertEqual(self_dup["duplicates"], [])
        self.assertEqual(self_dup["self_repo_dual_load_count"], 4)

    def test_symlink_target_canonicalization_without_frontmatter_and_dangling_alias(self) -> None:
        """Workspace symlinks under alias names pointing to plugin skills (even without frontmatter) are detected and pruned."""
        ws = self.root / "symlink_canon_ws"
        ws_skills = ws / ".agents" / "skills"
        ws_skills.mkdir(parents=True)

        # Plugin skill WITHOUT YAML frontmatter name:
        bare_plugin_skill = self.cfg / "plugins" / "bare-plugin" / "skills" / "bare-cap"
        bare_plugin_skill.mkdir(parents=True)
        (bare_plugin_skill / "SKILL.md").write_text("# Bare Cap\nNo frontmatter here.\n", encoding="utf-8")

        # Workspace symlink with a DIFFERENT directory name pointing straight to the plugin skill
        symlink_or_skip(self, ws_skills / "renamed-alias-link", bare_plugin_skill)
        # Dangling symlink with an alias name whose target basename matches an active plugin skill
        symlink_or_skip(self, ws_skills / "stale-alias-link", self.root / "deleted_plugin" / "skills" / "code-review")

        detected = detect_duplicate_skills(workspace_root=ws, config_dir=self.cfg)
        self.assertEqual(detected["status"], "WARNING")
        self.assertIn("bare-cap", detected["duplicates"])
        self.assertIn("code-review", detected["duplicates"])

        pruned = enforce_single_source_skills(config_dir=self.cfg, workspace_dir=ws, dry_run=False)
        self.assertEqual(len(pruned), 2)
        self.assertFalse((ws_skills / "renamed-alias-link").is_symlink())
        self.assertFalse((ws_skills / "stale-alias-link").is_symlink())
        self.assertEqual(detect_duplicate_skills(workspace_root=ws, config_dir=self.cfg)["status"], "PASS")

    def test_plugin_vs_plugin_collision_detected_and_cli_reports_non_prunable_warning(self) -> None:
        """Plugin-vs-plugin skill collisions are detected across active plugins and surfaced cleanly by CLI."""
        ws = self.root / "plugin_collision_ws"
        ws.mkdir()
        _write_skill(self.cfg / "plugins" / "plugin-alpha" / "skills" / "shared-ops", "shared-ops")
        _write_skill(self.cfg / "plugins" / "plugin-beta" / "skills" / "shared_ops", "shared-ops")

        # Disabled plugin colliding with plugin-alpha MUST be ignored
        _write_skill(self.cfg / "plugins" / "plugin-gamma" / "skills" / "only-alpha", "only-alpha")
        _write_skill(self.cfg / "plugins" / "plugin-alpha" / "skills" / "only-alpha", "only-alpha")
        (self.cfg / "plugins" / "plugin-gamma" / "plugin.json").write_text(
            json.dumps({"name": "plugin-gamma", "disabled": True}),
            encoding="utf-8",
        )

        res = detect_duplicate_skills(workspace_root=ws, config_dir=self.cfg)
        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["duplicates"], ["shared-ops"])
        self.assertEqual(res["plugin_collision_count"], 1)
        self.assertEqual(res["plugin_collisions"], ["shared-ops"])
        self.assertIn("plugin-vs-plugin", res["remediation"])

        # skills --prune-duplicates CLI must NOT falsely print "No duplicate skills found"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_skills(
                argparse.Namespace(
                    prune_duplicates=True,
                    workspace=str(ws),
                    config_dir=str(self.cfg),
                    dry_run=True,
                    json=False,
                )
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("non-prunable plugin duplicate", out)
        self.assertNotIn("No duplicate skills found", out)

        # Even inside a self-plugin repo without workspace skills, plugin-vs-plugin collision with self-plugin is caught
        self_ws = self.root / "self_alpha"
        self_ws.mkdir()
        (self_ws / "plugin.json").write_text(json.dumps({"name": "plugin-alpha"}), encoding="utf-8")
        self_res = detect_duplicate_skills(workspace_root=self_ws, config_dir=self.cfg)
        self.assertEqual(self_res["status"], "WARNING")
        self.assertEqual(self_res["duplicates"], ["shared-ops"])
        self.assertEqual(self_res["plugin_collisions"], ["shared-ops"])


if __name__ == "__main__":
    unittest.main()
