# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace Harmonization Engine (ADR-014, ADR-030).
Antigravity Immune System (Autonomous Agent Runtime).

Non-destructively harmonizes legacy Google Antigravity configurations:
- Migrates legacy .agent/agents/ to .agents/agents/
- Converts legacy .agent/workflows/*.md to .agents/skills/<name>/SKILL.md (synthesizing frontmatter)
- Migrates legacy .agent/rules/ to .agents/rules/
- Updates legacy <!-- Added by PSL-HARNESS --> tagged blocks in AGENTS.md to <!-- Added by AGYIS-HARNESS -->
- Preserves pre-existing user rules outside tagged fences 100% intact
- Supports dry-run inspection mode with zero filesystem side-effects
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from harness.delivery.constants import REPO_ROOT
from harness.delivery.workspace import (
    detect_repository_license,
    extract_command_dictionary,
)
from harness.harmonize.workspace_steps import (  # noqa: F401
    _compute_sha256,
    _find_git_root,
    _rewrite_legacy_agent_references,
    adapt_existing_skill_licenses,
    archive_legacy_agent_dir,
    build_harmonize_message,
    harmonize_agents_md,
    migrate_legacy_agents,
    migrate_legacy_rules,
    migrate_legacy_workflows,
    provision_workspace_skills,
    prune_legacy_agent_dir,
    scan_legacy_agent_dir,
    synthesize_skill_frontmatter,
)


def sanitize_workspace_links(workspace_dir: Path, dry_run: bool = False) -> List[Path]:
    """
    Recursively sweeps all .md files in .agents/ (rules/, overlays/, skills/, overview.md)
    and root AGENTS.md to rewrite legacy .agent/ references to .agents/.
    Returns a list of Path objects for all modified files.
    """
    ws = Path(workspace_dir).resolve()
    modified_files: List[Path] = []

    candidates: List[Path] = []
    agents_dir = ws / ".agents"
    if agents_dir.is_dir():
        for p in agents_dir.rglob("*.md"):
            if p.is_file() and not p.is_symlink():
                if ".agents/archive" in str(p) or "archive/" in str(p):
                    continue
                candidates.append(p)

    root_agents = ws / "AGENTS.md"
    if root_agents.is_file() and not root_agents.is_symlink():
        candidates.append(root_agents)

    for md_path in sorted(candidates):
        try:
            content = md_path.read_text(encoding="utf-8", errors="replace")
            rewritten = _rewrite_legacy_agent_references(content)
            if rewritten != content:
                modified_files.append(md_path)
                if not dry_run:
                    md_path.write_text(rewritten, encoding="utf-8")
        except OSError:
            pass

    return modified_files


@dataclass
class HarmonizeResult:
    """Outcome report for workspace harmonization."""

    success: bool
    workspace_dir: Path
    dry_run: bool
    legacy_agent_dir_found: bool = False
    legacy_workflows_migrated: List[str] = field(default_factory=list)
    legacy_agents_migrated: List[str] = field(default_factory=list)
    legacy_rules_migrated: List[str] = field(default_factory=list)
    rules_action: str = ""  # "migrated_tagged_block", "inserted_tagged_block", "created_rules_file", "already_up_to_date"
    command_dictionary: Dict[str, str] = field(default_factory=dict)
    modified: bool = False
    message: str = ""
    pruned_legacy: bool = False
    backup_archive: Optional[Path] = None
    backup_manifest: Optional[Dict[str, Any]] = None
    untracked_debris_cleaned: List[str] = field(default_factory=list)
    skills_provisioned: List[str] = field(default_factory=list)
    sanitized_files: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert harmonization result to JSON-serializable dictionary."""
        return {
            "success": self.success,
            "workspace_dir": str(self.workspace_dir),
            "dry_run": self.dry_run,
            "legacy_agent_dir_found": self.legacy_agent_dir_found,
            "legacy_workflows_migrated": self.legacy_workflows_migrated,
            "legacy_agents_migrated": self.legacy_agents_migrated,
            "legacy_rules_migrated": self.legacy_rules_migrated,
            "rules_action": self.rules_action,
            "command_dictionary": self.command_dictionary,
            "modified": self.modified,
            "message": self.message,
            "pruned_legacy": self.pruned_legacy,
            "backup_archive": str(self.backup_archive) if self.backup_archive else None,
            "backup_manifest": self.backup_manifest,
            "untracked_debris_cleaned": self.untracked_debris_cleaned,
            "skills_provisioned": self.skills_provisioned,
            "sanitized_files": self.sanitized_files,
        }


def harmonize_workspace(
    workspace_dir: Path,
    dry_run: bool = False,
    source_dir: Optional[Path] = None,
    prune_legacy: bool = False,
    backup: bool = True,
    archive_dir: Optional[Path] = None,
    stack: Optional[str] = None,
    skills: Optional[List[str]] = None,
    role: Optional[str] = None,
    subproject: Optional[Union[Path, str]] = None,
    rea_enabled: bool = False,
) -> HarmonizeResult:
    """
    Non-destructively harmonizes a workspace from legacy .agent/ configuration
    and PSL-HARNESS tagged rules into modern .agents/ structure and AGYIS-HARNESS rules.

    Executes a 4-phase atomic legacy deprecation lifecycle when prune_legacy is enabled:
    Phase 1: Scan & SHA-256 pre-flight verification of legacy .agent/ files.
    Phase 2: Progressive migration, frontmatter synthesis, reference rewriting & checksum verification.
    Phase 3: Atomic safety archival (.tar.gz + manifest JSON in .agents/archive/ with git exclusion).
    Phase 4: Controlled deterministic pruning (git rm -rf .agent + disk debris cleanup + invariant assertion).
    """
    root_ws = Path(workspace_dir).resolve()
    ws = (root_ws / subproject).resolve() if subproject else root_ws
    if not ws.exists():
        return HarmonizeResult(
            success=False,
            workspace_dir=ws,
            dry_run=dry_run,
            message=f"Target workspace directory '{ws}' does not exist",
        )

    src = Path(source_dir).resolve() if source_dir else REPO_ROOT.resolve()
    legacy_agent_dir = ws / ".agent"
    target_agents_dir = ws / ".agents"

    # PHASE 1: SCAN & PRE-FLIGHT VERIFICATION
    legacy_agent_dir_found, scan_err = scan_legacy_agent_dir(ws, dry_run=dry_run)
    if scan_err:
        return HarmonizeResult(
            success=False, workspace_dir=ws, dry_run=dry_run,
            legacy_agent_dir_found=True, message=scan_err,
        )

    # PHASE 2: PROGRESSIVE MIGRATION & INTEGRITY VERIFICATION
    legacy_agents_migrated, mod_agents, err_agents = migrate_legacy_agents(
        legacy_agent_dir, target_agents_dir / "agents", dry_run=dry_run
    )
    legacy_workflows_migrated, mod_wf, err_wf = (
        ([], False, None)
        if err_agents
        else migrate_legacy_workflows(
            ws, legacy_agent_dir, target_agents_dir, target_agents_dir / "skills", dry_run=dry_run
        )
    )
    legacy_rules_migrated, mod_rules, err_rules = (
        ([], False, None)
        if (err_agents or err_wf)
        else migrate_legacy_rules(legacy_agent_dir, target_agents_dir / "rules", dry_run=dry_run)
    )
    migration_err = err_agents or err_wf or err_rules
    if migration_err:
        return HarmonizeResult(
            success=False, workspace_dir=ws, dry_run=dry_run,
            legacy_agent_dir_found=legacy_agent_dir_found, message=migration_err,
        )

    repo_license = detect_repository_license(ws)
    cmd_dict = extract_command_dictionary(ws)
    rules_action, mod_agents_md = harmonize_agents_md(
        ws=ws, src=src, cmd_dict=cmd_dict, stack=stack,
        repo_license=repo_license, rea_enabled=rea_enabled, dry_run=dry_run,
    )
    skills_provisioned, mod_skills = provision_workspace_skills(
        root_ws=root_ws, ws=ws, src=src, stack=stack, role=role,
        skills=skills, subproject=subproject, repo_license=repo_license, dry_run=dry_run,
    )

    sanitized_paths = sanitize_workspace_links(ws, dry_run=dry_run)
    sanitized_files = [str(p.relative_to(ws)) for p in sanitized_paths] if sanitized_paths else []
    mod_licenses = adapt_existing_skill_licenses(ws, repo_license, dry_run=dry_run)

    any_modified = any(
        (mod_agents, mod_wf, mod_rules, mod_agents_md, mod_skills, bool(sanitized_paths), mod_licenses)
    )

    # PHASE 3: ATOMIC SAFETY ARCHIVAL
    backup_archive_path: Optional[Path] = None
    backup_manifest: Optional[Dict[str, Any]] = None
    manifest_path: Optional[Path] = None
    if backup and legacy_agent_dir_found:
        backup_archive_path, backup_manifest, manifest_path, mod_archive = archive_legacy_agent_dir(
            ws, legacy_agent_dir, archive_dir, dry_run=dry_run
        )
        any_modified = any_modified or mod_archive

    # PHASE 4: CONTROLLED DETERMINISTIC PRUNING
    pruned_legacy_done = False
    untracked_debris_cleaned: List[str] = []
    if prune_legacy and legacy_agent_dir_found:
        any_modified = True
        pruned_legacy_done, untracked_debris_cleaned = prune_legacy_agent_dir(
            ws, legacy_agent_dir, backup_manifest, manifest_path, dry_run=dry_run
        )

    msg = build_harmonize_message(
        dry_run=dry_run, any_modified=any_modified,
        legacy_agents_migrated=legacy_agents_migrated,
        legacy_workflows_migrated=legacy_workflows_migrated,
        legacy_rules_migrated=legacy_rules_migrated,
        rules_action=rules_action, skills_provisioned=skills_provisioned,
        sanitized_files=sanitized_files, pruned_legacy_done=pruned_legacy_done,
    )

    return HarmonizeResult(
        success=True,
        workspace_dir=ws,
        dry_run=dry_run,
        legacy_agent_dir_found=legacy_agent_dir_found,
        legacy_workflows_migrated=legacy_workflows_migrated,
        legacy_agents_migrated=legacy_agents_migrated,
        legacy_rules_migrated=legacy_rules_migrated,
        rules_action=rules_action,
        command_dictionary=cmd_dict,
        modified=any_modified,
        message=msg,
        pruned_legacy=pruned_legacy_done,
        backup_archive=backup_archive_path,
        backup_manifest=backup_manifest,
        untracked_debris_cleaned=untracked_debris_cleaned,
        skills_provisioned=skills_provisioned,
        sanitized_files=sanitized_files,
    )
