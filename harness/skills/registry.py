# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Modular Skills Registry, Discovery & Synchronization Engine.

Discovers, parses, and synchronizes modular product skills between
harness/skills/ and .agents/skills/.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from harness.skills.detection import (
    detect_monorepo_stack,
    detect_workspace_role,
    detect_workspace_stacks,
    is_monorepo,
)
from harness.skills.presets import (
    ARCHITECTURAL_ROLE_PRESETS,
    GROUP_PRESETS,
    LANGUAGE_RUNTIME_PRESETS,
    STACK_PRESETS,
    classify_skill_pack,
)
from harness.utils.frontmatter import parse_frontmatter

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SKILLS_DIR = Path(__file__).resolve().parent
DEFAULT_TARGET_DIR = REPO_ROOT / ".agents" / "skills"


@dataclass(frozen=True)
class SkillSpec:
    name: str
    description: str
    path: Path
    body: str = ""
    frontmatter: Dict[str, Any] = field(default_factory=dict)
    tier: str = "harness"
    pack: str = "core"
    disable_slash_command: bool = False
    disable_model_invocation: bool = False


def _scan_skills_dir(src: Path, tier: str = "harness") -> List[SkillSpec]:
    """Scan a single skills directory for SKILL.md manifests."""
    if not src.exists() or not src.is_dir():
        return []

    specs: List[SkillSpec] = []
    for item in sorted(src.iterdir()):
        skill_file = item / "SKILL.md" if item.is_dir() else None
        if not skill_file or not skill_file.exists():
            continue

        content = skill_file.read_text(encoding="utf-8", errors="replace")
        fm, body = parse_frontmatter(content)
        name = str(fm.get("name", item.name))
        desc = str(fm.get("description", ""))
        disable_slash = bool(fm.get("disable-slash-command", fm.get("disable_slash_command", False)))
        disable_model = bool(fm.get("disable-model-invocation", fm.get("disable_model_invocation", False)))

        specs.append(
            SkillSpec(
                name=name,
                description=desc,
                path=skill_file,
                body=body,
                frontmatter=fm,
                tier=tier,
                pack=classify_skill_pack(name),
                disable_slash_command=disable_slash,
                disable_model_invocation=disable_model,
            )
        )
    return specs


def list_skills(
    skills_dir: Optional[Path] = None,
    include_external: bool = False,
    workspace_root: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    app_data_dir: Optional[Path] = None,
) -> List[SkillSpec]:
    """Scan and list modular skills (hermetic by default, multi-tier when include_external=True)."""
    if skills_dir is not None or not include_external:
        return _scan_skills_dir(skills_dir or DEFAULT_SKILLS_DIR, tier="harness")

    from harness.subagents.liveness import get_app_data_dir

    ws = Path(workspace_root) if workspace_root else REPO_ROOT
    cfg = Path(config_dir) if config_dir else (Path.home() / ".gemini" / "config")
    app_dir = get_app_data_dir(app_data_dir)

    tier_dirs: List[Tuple[str, Path]] = [
        ("workspace", ws / ".agents" / "skills"),
        ("workspace_alt", ws / "_agents" / "skills"),
        ("user", cfg / "skills"),
    ]
    plugins_dir = cfg / "plugins"
    if plugins_dir.is_dir():
        for plug in sorted(plugins_dir.iterdir()):
            if plug.is_dir() and (plug / "skills").is_dir():
                tier_dirs.append((f"plugin:{plug.name}", plug / "skills"))
    tier_dirs.append(("builtin", app_dir / "builtin" / "skills"))
    tier_dirs.append(("harness", DEFAULT_SKILLS_DIR))

    seen: Set[str] = set()
    merged: List[SkillSpec] = []
    for tier_name, tdir in tier_dirs:
        for spec in _scan_skills_dir(tdir, tier=tier_name):
            norm = spec.name.strip().lower().replace("_", "-")
            if norm not in seen:
                seen.add(norm)
                merged.append(spec)
    return merged


def get_skill(name: str, skills_dir: Optional[Path] = None) -> Optional[SkillSpec]:
    """Find a skill by name or directory name."""
    norm = name.strip().lower().replace("_", "-")
    for spec in list_skills(skills_dir):
        if (
            spec.name.lower().replace("_", "-") == norm
            or spec.path.parent.name.lower().replace("_", "-") == norm
        ):
            return spec
    return None


def _resolve_auto_stack(
    target_ws: Optional[Path],
    subproject: Optional[Union[Path, str]],
    role_norm: Optional[str],
    role_suppressed: bool,
) -> List[str]:
    """Resolve skill names automatically for monorepo or single-project workspace."""
    resolved: List[str] = []
    if target_ws and is_monorepo(target_ws) and not subproject:
        mono_langs, mono_roles = detect_monorepo_stack(target_ws)
        for lang in mono_langs:
            if lang in LANGUAGE_RUNTIME_PRESETS:
                resolved.extend(LANGUAGE_RUNTIME_PRESETS[lang])
        if not role_norm and not role_suppressed:
            for r in mono_roles:
                if r in ARCHITECTURAL_ROLE_PRESETS:
                    resolved.extend(ARCHITECTURAL_ROLE_PRESETS[r])
        return resolved

    detected_stacks = detect_workspace_stacks(target_ws) if target_ws else []
    for detected in detected_stacks:
        if detected in LANGUAGE_RUNTIME_PRESETS:
            resolved.extend(LANGUAGE_RUNTIME_PRESETS[detected])
        elif detected in STACK_PRESETS:
            resolved.extend(STACK_PRESETS[detected])
    if not role_norm and not role_suppressed and target_ws:
        detected_r = detect_workspace_role(target_ws)
        if detected_r and detected_r in ARCHITECTURAL_ROLE_PRESETS:
            resolved.extend(ARCHITECTURAL_ROLE_PRESETS[detected_r])
    return resolved


def resolve_skills_to_sync(
    skill_names: Optional[List[str]] = None,
    group: Optional[str] = None,
    stack: Optional[Union[str, List[str]]] = None,
    role: Optional[str] = None,
    workspace_root: Optional[Path] = None,
    subproject: Optional[Union[Path, str]] = None,
) -> Optional[List[str]]:
    """Resolve list of skill names to sync based on explicit names, group, stack, or role."""
    resolved: List[str] = []
    role_norm = role.strip().lower() if isinstance(role, str) and role.strip() else None
    role_suppressed = role_norm == "none"
    if role_suppressed:
        role_norm = None

    if skill_names:
        resolved.extend(skill_names)

    if group:
        grp_norm = group.strip().lower()
        if grp_norm in GROUP_PRESETS:
            resolved.extend(GROUP_PRESETS[grp_norm])
        else:
            raise ValueError(
                f"Unknown skill group '{group}'. Choose from: {', '.join(sorted(GROUP_PRESETS.keys()))}"
            )

    if stack:
        target_ws = Path(workspace_root) if workspace_root else None
        if target_ws and subproject:
            target_ws = (target_ws / subproject).resolve()

        if isinstance(stack, (list, tuple, set)):
            stack_tokens = [s.strip().lower() for s in stack if s and s.strip()]
        elif isinstance(stack, str):
            stack_tokens = [s.strip().lower() for s in stack.split(",") if s.strip()]
        else:
            stack_tokens = []

        for stk_norm in stack_tokens:
            if stk_norm == "auto":
                resolved.extend(_resolve_auto_stack(target_ws, subproject, role_norm, role_suppressed))
            elif stk_norm in STACK_PRESETS:
                resolved.extend(STACK_PRESETS[stk_norm])
            elif stk_norm in LANGUAGE_RUNTIME_PRESETS:
                resolved.extend(LANGUAGE_RUNTIME_PRESETS[stk_norm])
            else:
                valid_choices = sorted(
                    set(list(STACK_PRESETS.keys()) + list(LANGUAGE_RUNTIME_PRESETS.keys())) | {"auto"}
                )
                raise ValueError(
                    f"Unknown stack preset '{stk_norm}'. Choose from: {', '.join(valid_choices)}"
                )

    if role_norm:
        if role_norm in ARCHITECTURAL_ROLE_PRESETS:
            resolved.extend(ARCHITECTURAL_ROLE_PRESETS[role_norm])
        else:
            raise ValueError(
                f"Unknown architectural role '{role}'. Choose from: {', '.join(sorted(ARCHITECTURAL_ROLE_PRESETS.keys()))}"
            )

    if not skill_names and not group and not stack and not role_norm and not role_suppressed:
        return None

    seen: set[str] = set()
    result: List[str] = []
    for s in resolved:
        norm = s.strip().lower().replace("_", "-")
        if norm not in seen:
            seen.add(norm)
            result.append(s)
    return result


def sync_skills(
    target_dir: Optional[Path] = None,
    source_dir: Optional[Path] = None,
    skill_names: Optional[List[str]] = None,
    group: Optional[str] = None,
    stack: Optional[Union[str, List[str]]] = None,
    role: Optional[str] = None,
    subproject: Optional[Union[Path, str]] = None,
    dedup: bool = True,
    override: bool = False,
) -> List[Path]:
    """Synchronize skill definitions from harness/skills to .agents/skills."""
    src = source_dir or DEFAULT_SKILLS_DIR
    dst = target_dir or DEFAULT_TARGET_DIR
    dst.mkdir(parents=True, exist_ok=True)

    ws_root = (
        dst.parent.parent
        if dst.parent.name == ".agents"
        else (
            dst.parent
            if (
                (dst.parent / "pyproject.toml").is_file()
                or (dst.parent / "package.json").is_file()
                or (dst.parent / "Cargo.toml").is_file()
                or (dst.parent / "go.mod").is_file()
                or (dst.parent / "Makefile").is_file()
                or (dst.parent / "CMakeLists.txt").is_file()
                or (dst.parent / "meson.build").is_file()
                or (dst.parent / "flake.nix").is_file()
                or (dst.parent / "PKGBUILD").is_file()
            )
            else None
        )
    )
    filter_names = resolve_skills_to_sync(
        skill_names=skill_names, group=group, stack=stack, role=role,
        workspace_root=ws_root, subproject=subproject,
    )
    norm_filter = {s.strip().lower().replace("_", "-") for s in filter_names} if filter_names is not None else None

    synced: List[Path] = []
    for spec in list_skills(src):
        name_norm = spec.name.lower().replace("_", "-")
        dir_norm = spec.path.parent.name.lower().replace("_", "-")
        if norm_filter is not None and name_norm not in norm_filter and dir_norm not in norm_filter:
            continue

        dest_dir = dst / spec.path.parent.name
        dest_file = dest_dir / "SKILL.md"

        if dest_file.exists() and not override:
            is_identical = dest_file.read_bytes() == spec.path.read_bytes()
            if dedup and is_identical:
                synced.append(dest_file)
            continue

        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(spec.path, dest_file)
        for child in spec.path.parent.iterdir():
            if child.is_file() and child.name != "SKILL.md":
                shutil.copy2(child, dest_dir / child.name)
            elif child.is_dir() and not child.name.startswith("."):
                shutil.copytree(child, dest_dir / child.name, dirs_exist_ok=True)

        synced.append(dest_file)

    return synced
