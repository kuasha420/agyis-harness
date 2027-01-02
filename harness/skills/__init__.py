# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)
# agyis: allow-shrink

"""
PSL Modular Skills Registry & Discovery Engine.

Discovers, parses, and synchronizes modular product skills between
harness/skills/ and .agents/skills/.
"""

from __future__ import annotations

from harness.skills.detection import (
    _parse_pnpm_workspace_packages,
    _read_toml_section,
    detect_monorepo_stack,
    detect_workspace_role,
    detect_workspace_stack,
    detect_workspace_stacks,
    is_monorepo,
)
from harness.skills.presets import (
    ARCHITECTURAL_ROLE_PRESETS,
    CORE_SKILLS,
    GROUP_PRESETS,
    LANGUAGE_RUNTIME_PRESETS,
    OPT_IN_SKILL_PACKS,
    STACK_PRESETS,
    classify_skill_pack,
)
from harness.skills.registry import (
    DEFAULT_SKILLS_DIR,
    DEFAULT_TARGET_DIR,
    REPO_ROOT,
    SkillSpec,
    _scan_skills_dir,
    get_skill,
    list_skills,
    resolve_skills_to_sync,
    sync_skills,
)
from harness.utils.frontmatter import parse_frontmatter

__all__ = [
    "ARCHITECTURAL_ROLE_PRESETS",
    "CORE_SKILLS",
    "DEFAULT_SKILLS_DIR",
    "DEFAULT_TARGET_DIR",
    "GROUP_PRESETS",
    "LANGUAGE_RUNTIME_PRESETS",
    "OPT_IN_SKILL_PACKS",
    "STACK_PRESETS",
    "SkillSpec",
    "classify_skill_pack",
    "detect_monorepo_stack",
    "detect_workspace_role",
    "detect_workspace_stack",
    "detect_workspace_stacks",
    "get_skill",
    "is_monorepo",
    "list_skills",
    "parse_frontmatter",
    "resolve_skills_to_sync",
    "sync_skills",
]
