# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Multi-surface synchronization and workspace path resolution (ADR-030).
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
from typing import Any, Dict, List, Optional, Set

from harness.delivery.constants import (
    DEFAULT_SURFACE_NAMES,
    SYNC_SURFACE_ITEMS,
)


def find_workspace_root(start_dir: Optional[Path] = None) -> Path:
    """
    Finds the root of the workspace repository.

    Traverses parent directories from start_dir (or current working directory)
    until a directory containing .git (as a directory or worktree pointer file) is found.
    """
    curr = Path(start_dir).resolve() if start_dir is not None else Path.cwd().resolve()
    for candidate in [curr] + list(curr.parents):
        git_target = candidate / ".git"
        if git_target.exists():
            return candidate
    return curr


LEGACY_CUSTOM_AGENT_FILES: frozenset[str] = frozenset({
    "agyis_architect.md",
    "agyis_auditor.md",
    "agyis_builder.md",
    "agyis_coordinator.md",
    "agyis_custodian.md",
    "agyis_investigator.md",
    "agyis_planner.md",
    "agyis_reviewer.md",
    "swarm_orchestrator.md",
})


def is_obsolete_config_agents_symlink(slink: Path, config_dir: Path) -> bool:
    """Return True only when ``slink`` is a symlink pointing to ``config_dir / 'agents'``."""
    if not slink.is_symlink():
        return False
    cfg_agents_norm = os.path.normpath(str(config_dir / "agents"))
    try:
        cfg_agents = (config_dir / "agents").resolve()
    except (OSError, RuntimeError):
        cfg_agents = Path(cfg_agents_norm)

    try:
        if slink.resolve() == cfg_agents:
            return True
    except (OSError, RuntimeError):
        pass

    try:
        raw_t = os.readlink(slink)
    except OSError:
        return False

    raw_joined = os.path.join(str(slink.parent), raw_t) if not os.path.isabs(raw_t) else raw_t
    raw_norm = os.path.normpath(raw_joined)
    if raw_norm == cfg_agents_norm or raw_norm == str(cfg_agents):
        return True

    try:
        if Path(raw_norm).resolve() == cfg_agents:
            return True
    except (OSError, RuntimeError):
        pass
    return False


def _unlink_if_exists(path: Path, *, dry_run: bool) -> bool:
    """Safely unlink a file or symlink (including dangling symlinks)."""
    if not (path.is_symlink() or path.is_file()):
        return False
    if not dry_run:
        try:
            path.unlink()
        except OSError:
            return False
    return True


def enforce_single_source_agents_impl(
    plugin_agents_dir: Optional[Path],
    config_dir: Path,
    target: Path,
    source_dir: Path,
    dry_run: bool = False,
    *,
    workspace_dir: Optional[Path] = None,
    surfaces: Optional[List[Path]] = None,
) -> List[str]:
    """
    Prunes legacy custom `.md` agent definitions and obsolete `agents`
    surface symlinks across global config, plugin targets, workspaces, and surfaces.
    """
    legacy_names: Set[str] = set(LEGACY_CUSTOM_AGENT_FILES)
    if plugin_agents_dir and plugin_agents_dir.is_dir():
        legacy_names.update(f.name for f in plugin_agents_dir.glob("*.md"))

    candidate_dirs = [config_dir / "agents"]
    if target.parent.name == "plugins":
        candidate_dirs.append(target.parent.parent / "agents")
    if workspace_dir is not None:
        candidate_dirs.append(Path(workspace_dir) / ".agents" / "agents")

    removed: List[str] = []
    seen_dirs: Set[Path] = set()
    resolved_source = source_dir.resolve()

    for cand_dir in candidate_dirs:
        if not cand_dir.exists() or not cand_dir.is_dir():
            continue
        resolved_cand = cand_dir.resolve()
        if resolved_cand in seen_dirs:
            continue
        seen_dirs.add(resolved_cand)

        try:
            if resolved_cand.is_relative_to(resolved_source):
                continue
        except (ValueError, OSError):
            pass

        for fname in sorted(legacy_names):
            dup_file = cand_dir / fname
            if _unlink_if_exists(dup_file, dry_run=dry_run):
                removed.append(str(dup_file))

    # Clean stale custom agent artifacts inside installed plugin targets (COPY/WHEEL)
    target_is_source = target.is_symlink() and target.resolve() == resolved_source
    if not target_is_source:
        try:
            if target.exists() and target.resolve() == resolved_source:
                target_is_source = True
        except OSError:
            pass
    if not target_is_source:
        target_agents = target / "agents"
        try:
            target_in_source = target.resolve().is_relative_to(resolved_source)
        except (ValueError, OSError):
            target_in_source = False
        if not target_in_source:
            if target_agents.is_symlink():
                if _unlink_if_exists(target_agents, dry_run=dry_run):
                    removed.append(str(target_agents))
            elif target_agents.is_dir():
                try:
                    agents_in_source = target_agents.resolve().is_relative_to(resolved_source)
                except (ValueError, OSError):
                    agents_in_source = False
                if not agents_in_source:
                    if not dry_run:
                        try:
                            shutil.rmtree(target_agents)
                            removed.append(str(target_agents))
                        except OSError:
                            pass
                    else:
                        removed.append(str(target_agents))

        target_pkg_agents = target / "harness" / "agents"
        if target_pkg_agents.is_dir() and not target_pkg_agents.is_symlink():
            try:
                pkg_agents_in_source = target_pkg_agents.resolve().is_relative_to(resolved_source)
            except (ValueError, OSError):
                pkg_agents_in_source = False
            if not pkg_agents_in_source:
                for md_file in sorted(target_pkg_agents.glob("*.md")):
                    if _unlink_if_exists(md_file, dry_run=dry_run):
                        removed.append(str(md_file))

    # Unlink obsolete `agents` symlinks on Antigravity surfaces when pointing to config_dir / "agents"
    surface_list = surfaces if surfaces is not None else [
        (config_dir.parent / sname) for sname in DEFAULT_SURFACE_NAMES
    ]
    for surf in surface_list:
        s_link = Path(surf) / "agents"
        if is_obsolete_config_agents_symlink(s_link, config_dir) and _unlink_if_exists(s_link, dry_run=dry_run):
            removed.append(str(s_link))

    return removed


LEGACY_RENAMED_SKILL_MAP: Dict[str, str] = {
    "psl-audit-toolkit": "agyis-audit-toolkit",
    "psl-harmonize": "agyis-harmonize",
    "psl-stack-backend": "agyis-stack-backend",
    "psl-stack-python": "agyis-stack-python",
    "psl-stack-shell": "agyis-stack-shell",
    "psl-stack-systems": "agyis-stack-systems",
    "psl-stack-typescript": "agyis-stack-typescript",
    "psl-test-cargo": "agyis-test-cargo",
    "psl-test-go": "agyis-test-go",
    "psl-test-harmonize": "agyis-test-harmonize",
    "psl-test-node": "agyis-test-node",
    "psl-test-python": "agyis-test-python",
}


def get_plugin_provided_skills(
    config_dir: Path | str,
    plugin_skills_dir: Optional[Path | str] = None,
) -> Set[str]:
    """Returns directory names of skills already provided by installed global plugins."""
    cfg = Path(config_dir).resolve()
    plugin_skill_names: Set[str] = set()
    if plugin_skills_dir:
        p_dir = Path(plugin_skills_dir).resolve()
        if p_dir.is_dir():
            for item in p_dir.iterdir():
                if item.is_dir() and not item.name.startswith("."):
                    if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                        plugin_skill_names.add(item.name)

    if not plugin_skill_names:
        plugins_root = cfg / "plugins"
        if plugins_root.is_dir():
            for plugin_dir in plugins_root.iterdir():
                if plugin_dir.is_dir() and not plugin_dir.name.startswith("."):
                    skills_sub = plugin_dir / "skills"
                    if skills_sub.is_dir():
                        for item in skills_sub.iterdir():
                            if item.is_dir() and not item.name.startswith("."):
                                if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                                    plugin_skill_names.add(item.name)
    return plugin_skill_names


def enforce_single_source_skills(
    config_dir: Path | str,
    workspace_dir: Optional[Path | str] = None,
    dry_run: bool = False,
    plugin_skills_dir: Optional[Path | str] = None,
    target: Optional[Path] = None,
    source_dir: Optional[Path] = None,
) -> List[str]:
    """
    Enforces single-source skill delivery (Issue #52).
    Removes standalone duplicate skill directories in ~/.gemini/config/skills/
    if already supplied by the plugin bundle. Also prunes redundant workspace
    duplicate skills from <workspace>/.agents/skills/ when workspace_dir is provided.
    """
    cfg = Path(config_dir).resolve()
    removed: List[str] = []

    plugin_skill_names = get_plugin_provided_skills(cfg, plugin_skills_dir=plugin_skills_dir)
    legacy_prunable: Set[str] = {
        old_name
        for old_name, new_name in LEGACY_RENAMED_SKILL_MAP.items()
        if new_name in plugin_skill_names
    }

    standalone_skills_dir = cfg / "skills"
    standalone_skill_names: Set[str] = set()
    if standalone_skills_dir.is_dir():
        for item in standalone_skills_dir.iterdir():
            if item.is_dir() and not item.name.startswith("."):
                if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                    standalone_skill_names.add(item.name)

    if not plugin_skill_names and not standalone_skill_names:
        return []

    candidate_dirs = [cfg / "skills"]
    if target is not None and target.parent.name == "plugins":
        candidate_dirs.append(target.parent.parent / "skills")

    seen_dirs: Set[Path] = set()
    for cand_dir in candidate_dirs:
        resolved_cand = cand_dir.resolve()
        if resolved_cand in seen_dirs:
            continue
        seen_dirs.add(resolved_cand)

        if not cand_dir.exists() or not cand_dir.is_dir():
            continue

        if source_dir is not None:
            try:
                if resolved_cand.is_relative_to(Path(source_dir).resolve()):
                    continue
            except (ValueError, OSError):
                pass

        for sname in sorted(plugin_skill_names | legacy_prunable):
            dup_dir = cand_dir / sname
            if dup_dir.exists() or dup_dir.is_symlink():
                if not dry_run:
                    try:
                        if dup_dir.is_symlink():
                            dup_dir.unlink()
                        elif dup_dir.is_dir():
                            shutil.rmtree(dup_dir)
                    except OSError:
                        continue
                removed.append(str(dup_dir))

    if workspace_dir is not None:
        ws_root = Path(workspace_dir).resolve()
        from harness.utils.workspace import is_harness_workspace
        if not is_harness_workspace(ws_root):
            ws_skills = ws_root / ".agents" / "skills"
            if ws_skills.is_dir():
                global_skill_names = plugin_skill_names | standalone_skill_names | legacy_prunable
                for sname in sorted(global_skill_names):
                    dup_ws_dir = ws_skills / sname
                    if dup_ws_dir.exists() or dup_ws_dir.is_symlink():
                        if not dup_ws_dir.is_symlink() and sname not in legacy_prunable:
                            standalone_cand = standalone_skills_dir / sname
                            try:
                                if standalone_cand.is_symlink() and standalone_cand.resolve() == dup_ws_dir.resolve():
                                    continue
                            except OSError:
                                pass
                        if not dry_run:
                            try:
                                if dup_ws_dir.is_symlink():
                                    dup_ws_dir.unlink()
                                elif dup_ws_dir.is_dir():
                                    shutil.rmtree(dup_ws_dir)
                            except OSError:
                                continue
                        removed.append(str(dup_ws_dir))

    return removed


def sync_surfaces_impl(
    surfaces: List[Path],
    config_dir: Path,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    """
    Synchronizes all Antigravity surfaces (~/.gemini/antigravity,
    ~/.gemini/antigravity-cli, ~/.gemini/antigravity-ide) to link
    agents, skills, plugins, rules, hooks.json, AGENTS.md to canonical config.
    """
    cfg_root = Path(config_dir).resolve()
    if not dry_run:
        cfg_root.mkdir(parents=True, exist_ok=True)

    # Ensure canonical config directories exist (agents directory no longer auto-synced)
    for dname in ("skills", "plugins", "rules"):
        if not dry_run:
            (cfg_root / dname).mkdir(parents=True, exist_ok=True)

    # Ensure canonical hooks.json, mcp_config.json, and AGENTS.md exist if not present
    canonical_hooks = cfg_root / "hooks.json"
    if not canonical_hooks.exists() and not dry_run:
        canonical_hooks.write_text("{\n  \"hooks\": {}\n}\n", encoding="utf-8")

    canonical_mcp = cfg_root / "mcp_config.json"
    if not canonical_mcp.exists() and not dry_run:
        canonical_mcp.write_text("{\n  \"mcpServers\": {}\n}\n", encoding="utf-8")
        try:
            os.chmod(canonical_mcp, 0o600)
        except OSError:
            pass
    elif canonical_mcp.exists() and not canonical_mcp.is_symlink() and not dry_run:
        try:
            os.chmod(canonical_mcp, 0o600)
        except OSError:
            pass

    canonical_agents_md = cfg_root / "AGENTS.md"
    if not canonical_agents_md.exists() and not dry_run:
        canonical_agents_md.write_text("# Global Agent Rules\n", encoding="utf-8")

    results: List[Dict[str, Any]] = []

    for surface in surfaces:
        surface_resolved = Path(surface).resolve()
        if not dry_run:
            surface_resolved.mkdir(parents=True, exist_ok=True)

        if surface_resolved == cfg_root:
            continue

        stale_agents_link = surface_resolved / "agents"
        if is_obsolete_config_agents_symlink(stale_agents_link, cfg_root):
            if _unlink_if_exists(stale_agents_link, dry_run=dry_run):
                results.append({
                    "surface": str(surface_resolved),
                    "item": "agents",
                    "status": "pruned",
                    "target": str(cfg_root / "agents"),
                })

        for item in SYNC_SURFACE_ITEMS:
            canonical_item = cfg_root / item
            surface_link = surface_resolved / item

            # Avoid self-referencing if surface IS the config root
            if surface_resolved == cfg_root:
                continue

            if surface_link.is_symlink():
                try:
                    if surface_link.resolve() == canonical_item.resolve():
                        results.append({
                            "surface": str(surface_resolved),
                            "item": item,
                            "status": "already_linked",
                            "target": str(canonical_item),
                        })
                        continue
                except OSError:
                    pass
                if not dry_run:
                    surface_link.unlink()
            elif surface_link.exists():
                if surface_link.is_dir():
                    # Migrate files from surface dir to canonical before linking
                    if not dry_run:
                        for child in surface_link.iterdir():
                            dest = canonical_item / child.name
                            if not dest.exists():
                                shutil.move(str(child), str(dest))
                        shutil.rmtree(surface_link)
                else:
                    if not dry_run:
                        surface_link.unlink()

            if not dry_run:
                surface_link.symlink_to(canonical_item)

            results.append({
                "surface": str(surface_resolved),
                "item": item,
                "status": "linked",
                "target": str(canonical_item),
            })

    return results


def resolve_canonical_config_dir(config_dir: Optional[Path] = None) -> Path:
    """Resolves canonical config directory respecting AGYIS_CONFIG_DIR."""
    from harness.utils.context import get_config_dir

    return get_config_dir(config_dir, respect_plugins_env=True)


_resolve_canonical_config_dir = resolve_canonical_config_dir


def discover_surfaces(config_dir: Optional[Path] = None) -> List[Path]:
    """Discovers Antigravity surface directories for synchronization (ADR-030)."""
    env_surfaces = os.environ.get("AGYIS_SURFACES")
    if env_surfaces and env_surfaces.strip():
        return [
            Path(p).expanduser().resolve()
            for p in env_surfaces.split(os.pathsep)
            if p.strip()
        ]
    cfg_root = resolve_canonical_config_dir(config_dir)
    base_gemini = cfg_root.parent
    return [(base_gemini / name).resolve() for name in DEFAULT_SURFACE_NAMES]


def sync_surfaces(
    surfaces: Optional[List[Path]] = None,
    config_dir: Optional[Path] = None,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    """Standalone helper for multi-surface synchronization across Antigravity paths."""
    cfg_root = resolve_canonical_config_dir(config_dir)
    target_surfaces = (
        [Path(s).expanduser().resolve() for s in surfaces]
        if surfaces is not None
        else discover_surfaces(config_dir=cfg_root)
    )
    return sync_surfaces_impl(target_surfaces, cfg_root, dry_run=dry_run)


# --- Single-Source Rule Deduplication Engine (Issues #70 & #71, Codex v2) ---

UNIVERSAL_SECTION_KEYWORDS = [
    # Codex v2 (PSL-INV-001 through PSL-INV-008 + PSL-RE-001)
    "empirical verification & clean-room",
    "epistemic honesty",
    "tool determinism",
    "context signal hygiene",
    "risk-scaled planning",
    "independent verification",
    "live reality over static fakes",
    "sovereign boundaries",
    "cleanroom re & pre-analyzed ghidra",
    # Legacy v1 universal sections (retained for clean onboarding migration)
    "universal automated verification standard",
    "terminal invariants",
    "surgical contiguous edits",
    "context preservation",
    "artifact-first planning",
    "human-in-the-loop",
    "cleanroom reverse engineering",
    "cockpit flight direction",
    "pre-analyzed decompiler cache",
    "anti-vibe-coding & dynamic lifecycle invariant",
    "universal architectural fitness invariant",
]

VERBATIM_RULE_ECHO_SNIPPETS = [
    # Codex v2 (PSL-INV-001 through PSL-INV-008)
    "Empirical Verification & Clean-Room Testing",
    "Epistemic Honesty & Observed Evidence",
    "Tool Determinism, Failure Transparency & Minimal Diffs",
    "Context Signal Hygiene & Runway Discipline",
    "Risk-Scaled Planning & Human Steering",
    "Independent Verification & Subagent Governance",
    "Live Reality Over Static Fakes",
    "Architectural Fitness & Sovereign Boundaries",
    # Legacy v1 verbatim echoes
    "Universal Automated Verification Standard",
    "Terminal Invariants & Grep Probing Exception",
    "Surgical Contiguous Edits Invariant (99.9% Tool Success)",
    "Audit revealed single contiguous block replacements achieve 99.9% tool success",
    "Context Preservation, Reactive Wait & Anti-Loop Discipline",
    "Trajectories <50 steps / <50k tokens maintain 0.8 errors/session",
    "The Artifact-First Planning Invariant (ADR-012) & Dynamic Aperture",
    "Human-in-the-Loop & Steering Alignment",
    "Universal Cleanroom Reverse Engineering & Reconstruction Invariants",
    "Cockpit Flight Direction & Dual-Auditor Gate",
    "Pre-Analyzed Decompiler Cache Invariant",
    "Anti-Vibe-Coding & Dynamic Lifecycle Invariant",
    "Universal Architectural Fitness Invariant",
]


def enforce_single_source_rules(
    workspace_dir: Path | str,
    config_dir: Optional[Path | str] = None,
    dry_run: bool = False,
    universal_rules_file: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    Enforces single-source rule delivery across global plugin and workspace (Issue #70).
    Detects and strips duplicate universal rule blocks from <workspace>/.agents/rules/AGENTS.md
    and <workspace>/rules/AGENTS.md to eliminate token bloat and rule numbering collisions.

    Returns a dict with:
        workspace: str path
        pruned_files: List[str] of modified file paths
        removed_sections: List[str] of stripped rule section titles
        tokens_saved: int approximate token count saved
        chars_removed: int characters removed
        dry_run: bool
    """
    ws_root = Path(workspace_dir).resolve()
    agents_rules = ws_root / ".agents" / "rules" / "AGENTS.md"
    root_rules = ws_root / "rules" / "AGENTS.md"

    pruned_files: List[str] = []
    removed_sections: List[str] = []
    chars_removed = 0

    inheritance_notice = "<!-- Inherits Universal Invariants from Global Plugin: PSL-INV-001 through PSL-INV-008 (+ PSL-RE-001 on-demand) -->\n\n"
    legacy_notice_pattern = re.compile(
        r"<!-- Inherits Universal Invariants from Global Plugin: PSL-INV-001 through PSL-INV-011 -->\n*",
    )
    pruned_content: str = ""

    if agents_rules.exists() and not agents_rules.is_symlink():
        original_content = agents_rules.read_text(encoding="utf-8")
        sections = re.split(r"(?m)(?=^## )", original_content)
        kept_sections: List[str] = []
        file_removed_sections: List[str] = []

        preamble = sections[0]
        if legacy_notice_pattern.search(preamble):
            preamble = legacy_notice_pattern.sub(inheritance_notice, preamble, count=1)
        elif "<!-- Inherits Universal Invariants from Global Plugin: PSL-INV-001 through PSL-INV-008" not in preamble:
            match = re.search(r"((?:<!--.*?-->\n*)+)", preamble, re.DOTALL)
            if match and match.start() == 0:
                preamble = match.group(0) + inheritance_notice + preamble[match.end():]
            else:
                preamble = inheritance_notice + preamble
        kept_sections.append(preamble)

        for sec in sections[1:]:
            first_line = sec.split("\n", 1)[0].strip()
            is_universal = any(kw in first_line.lower() for kw in UNIVERSAL_SECTION_KEYWORDS)
            if is_universal:
                file_removed_sections.append(first_line)
            else:
                kept_sections.append(sec)

        pruned_content = "".join(kept_sections)
        if not pruned_content.endswith("\n"):
            pruned_content += "\n"

        if file_removed_sections or pruned_content != original_content:
            diff_chars = len(original_content) - len(pruned_content)
            if diff_chars > 0:
                chars_removed += diff_chars
            removed_sections.extend(file_removed_sections)
            pruned_files.append(str(agents_rules))
            if not dry_run:
                agents_rules.parent.mkdir(parents=True, exist_ok=True)
                agents_rules.write_text(pruned_content, encoding="utf-8")
    elif agents_rules.exists() and agents_rules.is_symlink():
        try:
            pruned_content = agents_rules.resolve().read_text(encoding="utf-8")
        except OSError:
            pruned_content = ""

    from harness.utils.workspace import is_harness_workspace

    if is_harness_workspace(ws_root):
        harness_rules = ws_root / "harness" / "rules" / "AGENTS.md"
        if harness_rules.is_symlink():
            if not dry_run:
                harness_rules.unlink()
        if pruned_content and (not harness_rules.exists() or (harness_rules.is_file() and harness_rules.read_text(encoding="utf-8") != pruned_content)):
            pruned_files.append(str(harness_rules))
            if not dry_run:
                harness_rules.parent.mkdir(parents=True, exist_ok=True)
                harness_rules.write_text(pruned_content, encoding="utf-8")

    else:
        # Handle root_rules symlink pointing to ../.agents/rules/AGENTS.md in consumer repositories.
        # NEVER unlink an existing rules/AGENTS.md into a dangling symlink when .agents/rules/AGENTS.md is absent.
        if agents_rules.exists():
            target_link = Path("../.agents/rules/AGENTS.md")
            symlink_needed = False

            if root_rules.is_symlink():
                try:
                    link_dst = os.readlink(root_rules)
                    if link_dst != str(target_link):
                        symlink_needed = True
                except (OSError, ValueError):
                    symlink_needed = True
            else:
                symlink_needed = True

            if symlink_needed:
                pruned_files.append(str(root_rules))
                if not dry_run:
                    root_rules.parent.mkdir(parents=True, exist_ok=True)
                    if root_rules.is_symlink() or root_rules.is_file():
                        root_rules.unlink()
                    elif root_rules.is_dir():
                        shutil.rmtree(root_rules)
                    root_rules.symlink_to(target_link)


    tokens_saved = chars_removed // 4
    return {
        "workspace": str(ws_root),
        "pruned_files": sorted(list(set(pruned_files))),
        "removed_sections": sorted(list(set(removed_sections))),
        "tokens_saved": tokens_saved,
        "chars_removed": chars_removed,
        "dry_run": dry_run,
    }


def lint_rule_echo(workspace_dir: Path | str) -> Dict[str, Any]:
    """
    Scans workspace skills, agent personas, rules directories, and root AGENTS.md
    for verbatim universal rule block repetition. Returns findings summary.
    """
    ws_root = Path(workspace_dir).resolve()
    findings: List[Dict[str, Any]] = []
    scanned_files: List[str] = []
    seen_resolved: Set[Path] = set()

    scan_dirs = [
        ws_root / ".agents" / "skills",
        ws_root / ".agents" / "agents",
        ws_root / ".agents" / "rules",
        ws_root / "rules",
        ws_root / "harness" / "skills",
        ws_root / "harness" / "agents",
    ]

    candidate_files: List[Path] = []
    for sdir in scan_dirs:
        if not sdir.is_dir() or sdir.is_symlink():
            continue
        for md_file in sorted(sdir.glob("**/*.md")):
            if md_file.is_file() and not md_file.is_symlink():
                resolved = md_file.resolve()
                if resolved not in seen_resolved:
                    seen_resolved.add(resolved)
                    candidate_files.append(md_file)

    root_agents_md = ws_root / "AGENTS.md"
    if root_agents_md.is_file() and not root_agents_md.is_symlink():
        resolved = root_agents_md.resolve()
        if resolved not in seen_resolved:
            seen_resolved.add(resolved)
            candidate_files.append(root_agents_md)

    for md_file in candidate_files:
        scanned_files.append(str(md_file))
        try:
            text = md_file.read_text(encoding="utf-8")
        except OSError:
            continue
        matches = [snippet for snippet in VERBATIM_RULE_ECHO_SNIPPETS if snippet in text]
        if matches:
            findings.append({
                "file": str(md_file),
                "matched_echoes": matches,
            })

    return {
        "workspace": str(ws_root),
        "clean": len(findings) == 0,
        "files_scanned": len(scanned_files),
        "echoes": findings,
    }
