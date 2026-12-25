# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace instantiation, tagged rules management, and stack-tailored skill deployment (ADR-030).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import stat
import sys
from typing import Any, Dict, List, Optional, Sequence, Union

from harness.delivery.cache import purge_workspace_build_caches
from harness.delivery.constants import REPO_ROOT
from harness.delivery.rules_inject import (
    LEGACY_TAG_END,
    LEGACY_TAG_START,
    TAG_END,
    TAG_START,
    TAGGED_BLOCK_PATTERN,
    build_workspace_rules_block,
    inject_tagged_block_clean,
)
from harness.delivery.surfaces import find_workspace_root
from harness.skills import (
    ARCHITECTURAL_ROLE_PRESETS,
    LANGUAGE_RUNTIME_PRESETS,
    STACK_PRESETS,
    detect_workspace_stack,
    resolve_skills_to_sync,
)

def _dedup_skills(skills: Sequence[str]) -> List[str]:
    """Deduplicates skill identifiers in insertion order using normalized names."""
    seen: set[str] = set()
    result: List[str] = []
    for s in skills:
        norm = s.strip().lower().replace("_", "-")
        if norm and norm not in seen:
            seen.add(norm)
            result.append(s)
    return result


_ALL_WORKSPACE_SKILLS: List[str] = _dedup_skills(
    [
        s
        for group_skills in LANGUAGE_RUNTIME_PRESETS.values()
        for s in group_skills
    ]
    + [
        "agyis-stack-standards",
        "db-ops",
        "agyis-test-harmonize",
        "agyis-audit-toolkit",
        "re-ops",
    ]
)

STACK_SKILL_PRESETS: Dict[str, List[str]] = {
    **STACK_PRESETS,
    "audit": ["agyis-audit-toolkit"],
    "all": list(_ALL_WORKSPACE_SKILLS),
}


def resolve_skills_for_workspace(
    workspace_dir: Path | str,
    stack: Optional[str] = None,
    role: Optional[str] = None,
    subproject: Optional[Union[Path, str]] = None,
    skills: Optional[Sequence[str]] = None,
) -> List[str]:
    """Resolves workspace skills via decoupled Language Runtime, Architectural Role, and Subproject presets.

    Supports legacy/composite stack presets (``"audit"``, ``"all"``, ``"generic"``,
    ``"auto"``, and comma-separated language tokens) while delegating auto-detection
    and standard language/role/subproject resolution to ``harness.skills.resolve_skills_to_sync``.
    Unknown stack tokens emit a warning and are skipped without discarding valid sibling tokens.
    """
    if skills is not None:
        return _dedup_skills(skills)

    root_ws = Path(workspace_dir).resolve()
    stk_norm = stack.strip().lower() if stack else None
    role_norm = role.strip().lower() if role else None
    role_suppressed = role_norm == "none"
    if role_suppressed:
        role_norm = None

    if role_norm and role_norm not in ARCHITECTURAL_ROLE_PRESETS:
        raise ValueError(
            f"Unknown architectural role '{role}'. Choose from: {', '.join(sorted(ARCHITECTURAL_ROLE_PRESETS.keys()))}"
        )

    if not stk_norm or stk_norm == "auto":
        resolved_skills = resolve_skills_to_sync(
            stack="auto",
            role="none" if role_suppressed else role_norm,
            workspace_root=root_ws,
            subproject=subproject,
        )
        return _dedup_skills(resolved_skills or [])

    tokens = [t.strip().lower() for t in stk_norm.split(",") if t.strip()]
    resolved: List[str] = []
    valid_standard_tokens: List[str] = []

    for tok in tokens:
        if tok == "audit":
            resolved.append("agyis-audit-toolkit")
        elif tok == "all":
            resolved.extend(_ALL_WORKSPACE_SKILLS)
        elif tok == "generic":
            continue
        elif tok == "auto":
            auto_skills = resolve_skills_to_sync(
                stack="auto",
                role=None,
                workspace_root=root_ws,
                subproject=subproject,
            )
            resolved.extend(auto_skills or [])
        elif tok in STACK_PRESETS or tok in LANGUAGE_RUNTIME_PRESETS:
            valid_standard_tokens.append(tok)
        else:
            sys.stderr.write(f"Warning: Ignoring unknown stack preset token '{tok}'.\n")

    if valid_standard_tokens:
        std_skills = resolve_skills_to_sync(
            stack=valid_standard_tokens,
            role=None,
            workspace_root=root_ws,
            subproject=subproject,
        )
        resolved.extend(std_skills or [])

    if role_norm:
        resolved.extend(ARCHITECTURAL_ROLE_PRESETS[role_norm])

    return _dedup_skills(resolved)


from harness.delivery.workspace_probe import (  # noqa: F401
    STANDARD_VERB_DESCRIPTIONS,
    _has_python_files,
    adapt_spdx_license,
    detect_repository_license,
    detect_test_command,
    extract_command_descriptions,
    extract_command_dictionary,
    format_command_dictionary,
    normalize_tagged_rules,
)



@dataclass
class WorkspaceInstallResult:
    """Outcome report for workspace initialization."""

    success: bool
    workspace_dir: Path
    stack: str
    skills_installed: List[str] = field(default_factory=list)
    skills_skipped: List[str] = field(default_factory=list)
    agents_installed: List[str] = field(default_factory=list)
    agents_skipped: List[str] = field(default_factory=list)
    rules_updated: bool = False
    legacy_notice: Optional[str] = None
    command_dictionary: Dict[str, str] = field(default_factory=dict)
    dry_run: bool = False
    message: str = ""


def _detect_legacy_notice(ws: Path) -> Optional[str]:
    """Detects legacy .agent/ or workflows/ directories in the workspace."""
    if (ws / ".agent").exists() and (ws / ".agent").is_dir():
        return (
            "Legacy '.agent/' directory detected. Run the /agyis-harmonize skill "
            "to migrate legacy agents, workflows, and rules to modern '.agents/' structure."
        )
    if (ws / "workflows").exists() or (ws / ".agent" / "workflows").exists():
        return (
            "Legacy workflow files detected. Run the /agyis-harmonize skill "
            "to migrate legacy workflows to modular skills."
        )
    return None


def _install_workspace_skills(
    ws: Path,
    root_ws: Path,
    src: Path,
    stack: Optional[str],
    skills: Optional[List[str]],
    role: Optional[str],
    subproject: Optional[Union[Path, str]],
    override: bool,
    dry_run: bool,
    repo_license: Optional[str],
) -> tuple[List[str], List[str]]:
    """Installs selected skills into <ws>/.agents/skills/ and adapts SPDX licenses."""
    src_skills = (src / "harness" / "skills") if (src / "harness" / "skills").is_dir() else (src / "skills")
    if skills is not None:
        selected_skills = list(skills)
    else:
        selected_skills = resolve_skills_for_workspace(
            workspace_dir=root_ws,
            stack=stack or "auto",
            role=role,
            subproject=subproject,
        )

    target_skills_dir = ws / ".agents" / "skills"
    skills_installed: List[str] = []
    skills_skipped: List[str] = []

    if selected_skills and src_skills.is_dir():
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
            if (real_dst_dir / "SKILL.md").exists() and not override:
                skills_skipped.append(sk_dir.name)
                continue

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
            skills_installed.append(sk_dir.name)

    if repo_license and not dry_run and target_skills_dir.exists():
        for sk_md in target_skills_dir.rglob("*.md"):
            if sk_md.is_file():
                try:
                    txt = sk_md.read_text(encoding="utf-8", errors="replace")
                    adp = adapt_spdx_license(txt, repo_license)
                    if adp != txt:
                        sk_md.write_text(adp, encoding="utf-8")
                except OSError:
                    pass

    return skills_installed, skills_skipped


def _install_workspace_agents(
    ws: Path,
    src: Path,
    agents: Optional[List[str]],
    include_agents: bool,
    override: bool,
    dry_run: bool,
) -> tuple[List[str], List[str]]:
    """Prunes deprecated legacy agent files or installs explicitly requested agents."""
    src_agents = (src / "harness" / "agents") if (src / "harness" / "agents").is_dir() else (src / "agents")
    agents_installed: List[str] = []
    agents_skipped: List[str] = []
    target_agents_dir = ws / ".agents" / "agents"
    if not dry_run and not include_agents and agents is None and target_agents_dir.is_dir():
        from harness.delivery.surfaces import LEGACY_CUSTOM_AGENT_FILES

        for fname in LEGACY_CUSTOM_AGENT_FILES:
            stale_ws_agent = target_agents_dir / fname
            if stale_ws_agent.is_file() or stale_ws_agent.is_symlink():
                try:
                    stale_ws_agent.unlink()
                except OSError:
                    pass
        if target_agents_dir.is_dir() and not any(target_agents_dir.iterdir()):
            try:
                target_agents_dir.rmdir()
            except OSError:
                pass
    if agents is not None:
        selected_agents = list(agents)
    elif include_agents and src_agents.is_dir():
        selected_agents = [p.stem for p in sorted(src_agents.glob("*.md"))]
    else:
        selected_agents = []

    if selected_agents and src_agents.is_dir():
        if not dry_run:
            target_agents_dir.mkdir(parents=True, exist_ok=True)
        for ag_name in selected_agents:
            ag_src = src_agents / f"{ag_name}.md"
            if not ag_src.is_file():
                for cand in src_agents.glob("*.md"):
                    if cand.stem.lower().replace("_", "-") == ag_name.lower().replace("_", "-"):
                        ag_src = cand
                        break
            if not ag_src.is_file():
                continue

            dst_ag_file = target_agents_dir / ag_src.name
            if dst_ag_file.exists() and not override:
                agents_skipped.append(ag_src.stem)
                continue

            if not dry_run:
                shutil.copy2(ag_src, dst_ag_file)
            agents_installed.append(ag_src.stem)

    return agents_installed, agents_skipped


def _update_workspace_rules(
    ws: Path,
    src: Path,
    detected_stack: str,
    cmd_dict: Dict[str, str],
    repo_license: Optional[str],
    rea_enabled: bool,
    dry_run: bool,
) -> bool:
    """Updates tagged AGYIS invariants block in <ws>/AGENTS.md."""
    rules_path = ws / "AGENTS.md"
    stack_tokens = [
        s.strip()
        for s in detected_stack.split(",")
        if s.strip() and s.strip() != "generic"
    ]
    block_body = build_workspace_rules_block(
        workspace_dir=ws,
        source_dir=src,
        formatted_commands=format_command_dictionary(cmd_dict, workspace_dir=ws),
        stacks=stack_tokens or None,
        rea_enabled=rea_enabled,
    )
    if block_body is None:
        return False
    if repo_license:
        block_body = adapt_spdx_license(block_body, repo_license)

    if rules_path.exists():
        existing_rules = rules_path.read_text(encoding="utf-8")
        adapted_existing = (
            adapt_spdx_license(existing_rules, repo_license)
            if repo_license
            else existing_rules
        )
        new_rules = inject_tagged_block_clean(adapted_existing, block_body)
        if new_rules != existing_rules and normalize_tagged_rules(
            new_rules
        ) != normalize_tagged_rules(existing_rules):
            if not dry_run:
                rules_path.write_text(new_rules, encoding="utf-8")
            return True
        return False

    new_rules = inject_tagged_block_clean("", block_body)
    if not dry_run:
        rules_path.write_text(new_rules, encoding="utf-8")
    return True


def install_workspace(
    workspace_dir: Path,
    stack: Optional[str] = None,
    skills: Optional[List[str]] = None,
    agents: Optional[List[str]] = None,
    include_agents: bool = False,
    dedup: bool = True,
    override: bool = False,
    source_dir: Optional[Path] = None,
    dry_run: bool = False,
    role: Optional[str] = None,
    subproject: Optional[Union[Path, str]] = None,
    update_rules: bool = True,
    rea_enabled: bool = False,
) -> WorkspaceInstallResult:
    """
    Initializes a workspace with stack-tailored skills, tagged rules, and optional subagents.

    - Preserves existing rules in <ws>/AGENTS.md with tagged AGYIS delimiters (upgrading legacy PSL delimiters).
    - Installs stack skills to <ws>/.agents/skills/.
    - Installs subagents to <ws>/.agents/agents/ if requested.
    - Enforces non-destructive overwrite guards and content deduplication.
    - Emits actionable notice if legacy .agent/ configuration is detected.
    - Supports dry-run preview mode with zero filesystem modifications.
    """
    root_ws = Path(workspace_dir).resolve()
    ws = (root_ws / subproject).resolve() if subproject else root_ws
    if not ws.exists() and not dry_run:
        ws.mkdir(parents=True, exist_ok=True)

    src = Path(source_dir).resolve() if source_dir else REPO_ROOT.resolve()
    legacy_notice = _detect_legacy_notice(ws)
    detected_stack = stack.strip().lower() if stack else (detect_workspace_stack(ws) or "generic")
    cmd_dict = extract_command_dictionary(ws)
    repo_license = detect_repository_license(ws)

    skills_installed, skills_skipped = _install_workspace_skills(
        ws=ws,
        root_ws=root_ws,
        src=src,
        stack=stack,
        skills=skills,
        role=role,
        subproject=subproject,
        override=override,
        dry_run=dry_run,
        repo_license=repo_license,
    )
    agents_installed, agents_skipped = _install_workspace_agents(
        ws=ws,
        src=src,
        agents=agents,
        include_agents=include_agents,
        override=override,
        dry_run=dry_run,
    )
    rules_updated = (
        _update_workspace_rules(
            ws=ws,
            src=src,
            detected_stack=detected_stack,
            cmd_dict=cmd_dict,
            repo_license=repo_license,
            rea_enabled=rea_enabled,
            dry_run=dry_run,
        )
        if update_rules
        else False
    )

    return WorkspaceInstallResult(
        success=True,
        workspace_dir=ws,
        stack=detected_stack,
        skills_installed=skills_installed,
        skills_skipped=skills_skipped,
        agents_installed=agents_installed,
        agents_skipped=agents_skipped,
        rules_updated=rules_updated,
        legacy_notice=legacy_notice,
        command_dictionary=cmd_dict,
        dry_run=dry_run,
        message=(
            f"[DRY-RUN] Workspace initialization preview for stack '{detected_stack}'"
            if dry_run
            else f"Workspace initialized successfully for stack '{detected_stack}'"
        ),
    )


def purge_build_caches(
    workspace_dir: Path | str,
    subproject: Optional[Path | str] = None,
    dry_run: bool = False,
    target_dirs: Optional[Sequence[str]] = None,
    max_depth: int = 3,
) -> List[str]:
    """
    Purges stale build cache directories (.next/, .turbo/, node_modules/.cache) before verification gates (ADR-031).
    Delegates to harness.delivery.cache.purge_workspace_build_caches.
    """
    return purge_workspace_build_caches(
        workspace_dir=workspace_dir,
        target_dirs=target_dirs,
        dry_run=dry_run,
        max_depth=max_depth,
        subproject=subproject,
    )
