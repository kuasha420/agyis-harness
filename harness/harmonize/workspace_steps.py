# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Phase helpers for the Workspace Harmonization Engine."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.delivery.git_hygiene import configure_git_exclude
from harness.delivery.rules_inject import (
    build_workspace_rules_block,
    has_tagged_block,
    inject_tagged_block_clean,
)
from harness.delivery.workspace import (
    adapt_spdx_license,
    format_command_dictionary,
    normalize_tagged_rules,
)
from harness.utils.frontmatter import parse_frontmatter


def _compute_sha256(path: Path) -> str:
    """Computes SHA-256 digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _find_git_root(path: Path) -> Optional[Path]:
    """
    Resolves the root directory of the git repository containing path, if any.
    Correctly resolves repositories when path is a monorepo subproject.
    """
    from harness.utils.git import find_git_root

    return find_git_root(path, fallback_subprocess=True)


def _rewrite_legacy_agent_references(text: str) -> str:
    """
    Rewrites legacy .agent/ paths and bare .agent directory prose mentions to .agents
    in markdown text without modifying .agents/ or hyphenated names like user-agent.
    """
    return re.sub(
        r"(?<![a-zA-Z0-9_.-])\.agent(?=/|(?=[)\]\s`\"'.,:;!?*]|$))",
        ".agents",
        text,
    )


def synthesize_skill_frontmatter(content: str, default_name: str) -> str:
    """
    Ensures a workflow markdown file has valid YAML frontmatter with 'name' and 'description'.
    If missing, synthesizes standard YAML frontmatter while preserving existing body content.
    """
    fm, body = parse_frontmatter(content)
    has_name = bool(fm.get("name"))
    has_desc = bool(fm.get("description"))

    if has_name and has_desc:
        return content

    name = str(fm.get("name") or default_name).strip()
    desc = str(fm.get("description") or "").strip()

    if not desc:
        for line in body.splitlines():
            s = line.strip()
            if s and not s.startswith("#") and not s.startswith("<!--"):
                clean = s.lstrip("> *-").strip()
                if clean:
                    desc = clean[:120]
                    break
        if not desc:
            desc = f"Migrated workflow: {default_name}"

    safe_desc = desc.replace('"', '\\"')
    frontmatter_block = f"---\nname: {name}\ndescription: \"{safe_desc}\"\n---\n"

    clean_body = body.lstrip()
    if clean_body:
        return f"{frontmatter_block}\n{clean_body}"
    return frontmatter_block


def scan_legacy_agent_dir(ws: Path, dry_run: bool) -> Tuple[bool, Optional[str]]:
    """Phase 1: Detect legacy .agent/ roots, pre-flight digest scan, and writability check."""
    legacy_agent_dir = ws / ".agent"
    alt_legacy_roots = (
        ws / "_agent",
        ws / "_agents",
        ws / ".agents" / "workflows",
        ws / "_agents" / "workflows",
    )
    legacy_found = (
        legacy_agent_dir.is_dir()
        or any(p.is_dir() for p in alt_legacy_roots)
        or (ws / "workflows.json").is_file()
    )
    if not legacy_found:
        return False, None

    for root, _, files in os.walk(legacy_agent_dir):
        for f in sorted(files):
            p = Path(root) / f
            if p.is_file() and not p.is_symlink():
                try:
                    _compute_sha256(p)
                except OSError:
                    pass

    target_agents_dir = ws / ".agents"
    if not dry_run and target_agents_dir.exists() and not os.access(target_agents_dir, os.W_OK):
        return True, f"Target directory '{target_agents_dir}' is not writable"
    return True, None


def migrate_legacy_agents(
    legacy_agent_dir: Path,
    target_agents_subagents: Path,
    dry_run: bool,
) -> Tuple[List[str], bool, Optional[str]]:
    """Phase 2a: Migrate .agent/agents/*.md -> .agents/agents/*.md with SHA-256 verification."""
    migrated: List[str] = []
    modified = False
    src_agents_dir = legacy_agent_dir / "agents"
    if not src_agents_dir.is_dir():
        return migrated, modified, None

    for item in sorted(src_agents_dir.glob("*.md")):
        if not (item.is_file() and not item.is_symlink()):
            continue
        dst_file = target_agents_subagents / item.name
        needs_copy = True
        if dst_file.is_file():
            try:
                if dst_file.read_bytes() == item.read_bytes():
                    needs_copy = False
            except OSError:
                pass
        if not needs_copy:
            continue

        migrated.append(item.name)
        modified = True
        if not dry_run:
            target_agents_subagents.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst_file)
            if not dst_file.is_file() or _compute_sha256(dst_file) != _compute_sha256(item):
                return migrated, modified, f"Checksum verification failed for migrated agent {dst_file}"
    return migrated, modified, None


def migrate_legacy_workflows(
    ws: Path,
    legacy_agent_dir: Path,
    target_agents_dir: Path,
    target_skills_dir: Path,
    dry_run: bool,
) -> Tuple[List[str], bool, Optional[str]]:
    """Phase 2b: Convert legacy workflows/*.md into .agents/skills/<name>/SKILL.md."""
    migrated: List[str] = []
    modified = False
    workflow_dirs: List[Path] = []
    if (legacy_agent_dir / "workflows").is_dir():
        workflow_dirs.append(legacy_agent_dir / "workflows")
    if (ws / "workflows").is_dir() and (ws / "workflows") != (target_agents_dir / "workflows"):
        workflow_dirs.append(ws / "workflows")

    for wf_dir in workflow_dirs:
        for item in sorted(wf_dir.glob("*.md")):
            if not (item.is_file() and not item.is_symlink()):
                continue
            skill_name = item.stem
            dst_skill_dir = target_skills_dir / skill_name
            dst_skill_file = dst_skill_dir / "SKILL.md"

            content = item.read_text(encoding="utf-8", errors="replace")
            synthesized = synthesize_skill_frontmatter(content, default_name=skill_name)
            synthesized = _rewrite_legacy_agent_references(synthesized)

            needs_write = True
            if dst_skill_file.is_file():
                try:
                    if dst_skill_file.read_text(encoding="utf-8", errors="replace") == synthesized:
                        needs_write = False
                except OSError:
                    pass
            if not needs_write:
                continue

            migrated.append(skill_name)
            modified = True
            if not dry_run:
                dst_skill_dir.mkdir(parents=True, exist_ok=True)
                dst_skill_file.write_text(synthesized, encoding="utf-8")
                if "_" in skill_name:
                    alias_dir = target_skills_dir / skill_name.replace("_", "-")
                    if not alias_dir.exists():
                        try:
                            alias_dir.symlink_to(skill_name)
                        except (OSError, NotImplementedError):
                            pass
                if not dst_skill_file.is_file() or dst_skill_file.stat().st_size == 0:
                    return migrated, modified, f"Integrity check failed for synthesized skill {dst_skill_file}"
    return migrated, modified, None


def migrate_legacy_rules(
    legacy_agent_dir: Path,
    target_rules_dir: Path,
    dry_run: bool,
) -> Tuple[List[str], bool, Optional[str]]:
    """Phase 2c: Migrate .agent/rules/ -> .agents/rules/ with reference rewriting."""
    migrated: List[str] = []
    modified = False
    src_rules_dir = legacy_agent_dir / "rules"
    if not src_rules_dir.is_dir():
        return migrated, modified, None

    for item in sorted(src_rules_dir.rglob("*")):
        if not (item.is_file() and not item.is_symlink()):
            continue
        rel_path = item.relative_to(src_rules_dir)
        dst_file = target_rules_dir / rel_path
        needs_copy = True
        if dst_file.is_file():
            try:
                if dst_file.read_bytes() == item.read_bytes():
                    needs_copy = False
            except OSError:
                pass
        if not needs_copy:
            continue

        migrated.append(str(rel_path))
        modified = True
        if not dry_run:
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if item.suffix.lower() == ".md":
                rule_text = item.read_text(encoding="utf-8", errors="replace")
                dst_file.write_text(_rewrite_legacy_agent_references(rule_text), encoding="utf-8")
                if not dst_file.is_file() or (dst_file.stat().st_size == 0 and item.stat().st_size > 0):
                    return migrated, modified, f"Integrity check failed for rule {dst_file}"
            else:
                shutil.copy2(item, dst_file)
                if not dst_file.is_file() or _compute_sha256(dst_file) != _compute_sha256(item):
                    return migrated, modified, f"Checksum verification failed for rule {dst_file}"
    return migrated, modified, None


def harmonize_agents_md(
    ws: Path,
    src: Path,
    cmd_dict: Dict[str, str],
    stack: Optional[str],
    repo_license: Optional[str],
    rea_enabled: bool,
    dry_run: bool,
) -> Tuple[str, bool]:
    """Phase 2d: Harmonize AGENTS.md tagged block and rewrite internal references."""
    rules_path = ws / "AGENTS.md"
    stack_tokens = (
        [s.strip() for s in stack.split(",") if s.strip() and s.strip() != "generic"]
        if stack
        else None
    )
    block_body = build_workspace_rules_block(
        workspace_dir=ws,
        source_dir=src,
        formatted_commands=format_command_dictionary(cmd_dict, workspace_dir=ws),
        stacks=stack_tokens,
        rea_enabled=rea_enabled,
        fallback_text="# Universal Empirical Agent Rules: Agyis Harness Guidelines",
    )
    assert block_body is not None
    if repo_license:
        block_body = adapt_spdx_license(block_body, repo_license)

    if not rules_path.is_file():
        new_rules = inject_tagged_block_clean("", block_body)
        if not dry_run:
            rules_path.write_text(new_rules, encoding="utf-8")
        return "created_rules_file", True

    existing_rules = rules_path.read_text(encoding="utf-8")
    rewritten_existing = _rewrite_legacy_agent_references(existing_rules)
    if repo_license:
        rewritten_existing = adapt_spdx_license(rewritten_existing, repo_license)
    new_rules = inject_tagged_block_clean(rewritten_existing, block_body)

    if has_tagged_block(rewritten_existing):
        if new_rules != existing_rules and normalize_tagged_rules(new_rules) != normalize_tagged_rules(existing_rules):
            if not dry_run:
                rules_path.write_text(new_rules, encoding="utf-8")
            return "migrated_tagged_block", True
        return "already_up_to_date", False

    if not dry_run:
        rules_path.write_text(new_rules, encoding="utf-8")
    return "inserted_tagged_block", True


def provision_workspace_skills(
    root_ws: Path,
    ws: Path,
    src: Path,
    stack: Optional[str],
    role: Optional[str],
    skills: Optional[List[str]],
    subproject: Optional[Union[Path, str]],
    repo_license: Optional[str],
    dry_run: bool,
) -> Tuple[List[str], bool]:
    """Phase 2e: Provision decoupled language runtime and architectural role skills."""
    if not (stack or role or skills or subproject):
        return [], False

    from harness.delivery.workspace import resolve_skills_for_workspace

    selected_skills = resolve_skills_for_workspace(
        workspace_dir=root_ws,
        stack=stack,
        role=role,
        subproject=subproject,
        skills=skills,
    )
    src_skills = next(
        (cand for cand in (src / ".agents" / "skills", src / "skills", src / "harness" / "skills") if cand.is_dir()),
        None,
    )
    if not (selected_skills and src_skills and src_skills.is_dir()):
        return [], False

    skills_provisioned: List[str] = []
    modified = False
    target_skills_dir = ws / ".agents" / "skills"
    if not dry_run:
        target_skills_dir.mkdir(parents=True, exist_ok=True)

    for sk_name in selected_skills:
        sk_dir = src_skills / sk_name
        if not (sk_dir.exists() and sk_dir.is_dir()):
            for cand in src_skills.iterdir():
                if cand.is_dir() and cand.name.lower().replace("_", "-") == sk_name.lower().replace("_", "-"):
                    sk_dir = cand
                    break
        if not (sk_dir.exists() and sk_dir.is_dir()):
            continue

        dst_sk_dir = target_skills_dir / sk_dir.name
        real_dst_dir = dst_sk_dir.resolve() if dst_sk_dir.is_symlink() else dst_sk_dir
        dst_skill_file = real_dst_dir / "SKILL.md"
        src_skill_file = sk_dir / "SKILL.md"

        if dst_skill_file.is_file() and src_skill_file.is_file():
            src_bytes = src_skill_file.read_bytes()
            if repo_license:
                src_bytes = adapt_spdx_license(
                    src_skill_file.read_text(encoding="utf-8", errors="replace"), repo_license
                ).encode("utf-8")
            try:
                if dst_skill_file.read_bytes() == src_bytes:
                    continue
            except OSError:
                pass

        modified = True
        skills_provisioned.append(sk_dir.name)
        if not dry_run:
            real_dst_dir.mkdir(parents=True, exist_ok=True)
            for item in sk_dir.rglob("*"):
                if item.is_file():
                    out_f = real_dst_dir / item.relative_to(sk_dir)
                    out_f.parent.mkdir(parents=True, exist_ok=True)
                    if repo_license and item.suffix.lower() in (".md", ".txt", ".json", ".yaml", ".yml"):
                        file_text = item.read_text(encoding="utf-8", errors="replace")
                        out_f.write_text(adapt_spdx_license(file_text, repo_license), encoding="utf-8")
                    else:
                        shutil.copy2(item, out_f)
    return skills_provisioned, modified


def adapt_existing_skill_licenses(ws: Path, repo_license: Optional[str], dry_run: bool) -> bool:
    """Adapt existing skill markdown SPDX headers if a repository license is detected."""
    target_skills_dir = ws / ".agents" / "skills"
    if not (repo_license and not dry_run and target_skills_dir.exists()):
        return False
    modified = False
    for sk_md in target_skills_dir.rglob("*.md"):
        if sk_md.is_file():
            try:
                txt = sk_md.read_text(encoding="utf-8", errors="replace")
                adp = adapt_spdx_license(txt, repo_license)
                if adp != txt:
                    sk_md.write_text(adp, encoding="utf-8")
                    modified = True
            except OSError:
                pass
    return modified


def _ensure_archive_git_exclude(ws: Path, git_root: Optional[Path]) -> None:
    """Ensures .agents/archive/ (and subproject variant) is excluded in .git/info/exclude."""
    if git_root is None:
        return
    try:
        exclude_file = configure_git_exclude(git_root)
        if ws != git_root and exclude_file.exists():
            try:
                rel = ws.relative_to(git_root).as_posix()
                sub_pattern = f"{rel}/.agents/archive/"
                lines = [
                    line.strip()
                    for line in exclude_file.read_text(encoding="utf-8", errors="replace").splitlines()
                ]
                missing = [pat for pat in ("**/.agents/archive/", sub_pattern) if pat not in lines]
                if missing:
                    with open(exclude_file, "a", encoding="utf-8") as f:
                        for pat in missing:
                            f.write(f"{pat}\n")
            except OSError:
                pass
    except OSError:
        pass


def archive_legacy_agent_dir(
    ws: Path,
    legacy_agent_dir: Path,
    archive_dir: Optional[Path],
    dry_run: bool,
) -> Tuple[Path, Dict[str, Any], Path, bool]:
    """Phase 3: Create atomic safety backup tarball and manifest JSON for legacy .agent/."""
    target_archive_dir = Path(archive_dir).resolve() if archive_dir else (ws / ".agents" / "archive")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    tarball_path = target_archive_dir / f"legacy-agent-backup-{timestamp}.tar.gz"
    manifest_path = target_archive_dir / f"legacy-agent-backup-{timestamp}-manifest.json"

    if not dry_run:
        _ensure_archive_git_exclude(ws, _find_git_root(ws))

    manifest_entries: List[Dict[str, Any]] = []
    for root, _, files in os.walk(legacy_agent_dir):
        for f in sorted(files):
            p = Path(root) / f
            if p.is_file():
                try:
                    rel = p.relative_to(legacy_agent_dir).as_posix()
                    manifest_entries.append({
                        "path": rel,
                        "size": p.stat().st_size,
                        "sha256": _compute_sha256(p),
                    })
                except OSError:
                    pass

    backup_manifest: Dict[str, Any] = {
        "timestamp": timestamp,
        "archive_path": str(tarball_path),
        "files": manifest_entries,
        "digests": {m["path"]: m["sha256"] for m in manifest_entries},
        "file_count": len(manifest_entries),
    }

    modified = False
    if not dry_run:
        target_archive_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tarball_path, "w:gz") as tar:
            if manifest_entries:
                for entry in manifest_entries:
                    tar.add(legacy_agent_dir / entry["path"], arcname=(Path(".agent") / entry["path"]).as_posix())
            else:
                tar.add(legacy_agent_dir, arcname=".agent", recursive=False)
        manifest_path.write_text(json.dumps(backup_manifest, indent=2), encoding="utf-8")
        modified = True

    return tarball_path, backup_manifest, manifest_path, modified


def _collect_relative_files(base_dir: Path) -> List[str]:
    """Collects sorted relative file paths under base_dir."""
    found: List[str] = []
    for root, _, files in os.walk(base_dir):
        for f in sorted(files):
            try:
                found.append(str((Path(root) / f).relative_to(base_dir)))
            except OSError:
                pass
    return found


def prune_legacy_agent_dir(
    ws: Path,
    legacy_agent_dir: Path,
    backup_manifest: Optional[Dict[str, Any]],
    manifest_path: Optional[Path],
    dry_run: bool,
) -> Tuple[bool, List[str]]:
    """Phase 4: Controlled deterministic pruning of legacy .agent/ directory."""
    git_root = _find_git_root(ws)
    if dry_run:
        return True, _collect_relative_files(legacy_agent_dir)

    if git_root is not None:
        try:
            subprocess.run(
                ["git", "-C", str(ws), "rm", "-rf", ".agent"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    untracked_debris_cleaned: List[str] = []
    if legacy_agent_dir.exists():
        untracked_debris_cleaned = _collect_relative_files(legacy_agent_dir)
        if backup_manifest is not None and untracked_debris_cleaned:
            backup_manifest["untracked_debris_cleaned"] = list(untracked_debris_cleaned)
            if manifest_path is not None and manifest_path.exists():
                manifest_path.write_text(json.dumps(backup_manifest, indent=2), encoding="utf-8")
        try:
            if legacy_agent_dir.is_symlink():
                legacy_agent_dir.unlink()
            else:
                shutil.rmtree(legacy_agent_dir)
        except OSError:
            pass

    assert not legacy_agent_dir.exists(), f"Legacy directory {legacy_agent_dir} still exists after pruning"
    return True, untracked_debris_cleaned


def build_harmonize_message(
    dry_run: bool,
    any_modified: bool,
    legacy_agents_migrated: List[str],
    legacy_workflows_migrated: List[str],
    legacy_rules_migrated: List[str],
    rules_action: str,
    skills_provisioned: List[str],
    sanitized_files: List[str],
    pruned_legacy_done: bool,
) -> str:
    """Builds the human-readable summary message for HarmonizeResult."""
    action_summary = []
    if legacy_agents_migrated:
        action_summary.append(f"{len(legacy_agents_migrated)} agents")
    if legacy_workflows_migrated:
        action_summary.append(f"{len(legacy_workflows_migrated)} workflows")
    if legacy_rules_migrated:
        action_summary.append(f"{len(legacy_rules_migrated)} rules")
    if rules_action in ("migrated_tagged_block", "inserted_tagged_block", "created_rules_file"):
        action_summary.append(f"rules: {rules_action}")
    if skills_provisioned:
        action_summary.append(f"{len(skills_provisioned)} skills provisioned")
    if sanitized_files:
        action_summary.append(f"{len(sanitized_files)} links sanitized")
    if pruned_legacy_done:
        action_summary.append("pruned legacy .agent/")

    prefix = "[dry-run] " if dry_run else ""
    if any_modified:
        return f"{prefix}Harmonized workspace ({', '.join(action_summary) if action_summary else 'updated'})"
    return f"{prefix}Workspace already harmonized (no changes needed)"
