# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Specialist role normalization and legacy agent moniker bridge (Zero-Custom-Agent v2).

Custom `.md` agent definitions in `TypeName` (`agyis_*`) consume 2.6-4x quota
(upstream `google-antigravity/antigravity-cli#1890`) and are no longer shipped.
Instead, specialist roles execute at `1x` standard quota via built-in `self` /
`research` subagents tagged with `[AGYIS-ROLE: <role>]` and paired with
`harness/skills/specialist-roles/`.

This module retains a clean Python normalization bridge mapping legacy monikers
(`agyis_builder`, `harness_builder`, `psl_main`, etc.) to internal role slugs.
"""

from __future__ import annotations

from typing import Dict, Tuple

# Canonical 9 specialist role slugs (Zero-Custom-Agent Skill/Prompt-Template roles)
CANONICAL_ROLES: Tuple[str, ...] = (
    "architect",
    "auditor",
    "builder",
    "coordinator",
    "custodian",
    "investigator",
    "planner",
    "reviewer",
    "swarm_orchestrator",
)

# Backwards-compatible export referencing the canonical role slugs
CANONICAL_AGENTS: Tuple[str, ...] = CANONICAL_ROLES

# Legacy name / alias / custom agyis_* moniker -> canonical internal role slug
LEGACY_AGENT_ALIASES: Dict[str, str] = {
    # Builder / Executioner
    "agyis_builder": "builder",
    "agyis-builder": "builder",
    "harness_builder": "builder",
    "harness-builder": "builder",
    "builder": "builder",
    "executioner": "builder",
    "worker": "builder",
    "implementer": "builder",
    # Reviewer / Hammer
    "agyis_reviewer": "reviewer",
    "agyis-reviewer": "reviewer",
    "harness_reviewer": "reviewer",
    "harness-reviewer": "reviewer",
    "reviewer": "reviewer",
    "hammer": "reviewer",
    "inspector": "reviewer",
    # Custodian / Git Commit Gate
    "agyis_custodian": "custodian",
    "agyis-custodian": "custodian",
    "harness_custodian": "custodian",
    "harness-custodian": "custodian",
    "custodian": "custodian",
    "git_custodian": "custodian",
    "commit_gate": "custodian",
    "subagent_x_custodian": "custodian",
    # Auditor / Verifier
    "agyis_auditor": "auditor",
    "agyis-auditor": "auditor",
    "harness_auditor": "auditor",
    "harness-auditor": "auditor",
    "auditor": "auditor",
    "qa": "auditor",
    "qa_verifier": "auditor",
    "verifier": "auditor",
    # Coordinator
    "agyis_coordinator": "coordinator",
    "agyis-coordinator": "coordinator",
    "coordinator": "coordinator",
    "orchestrator": "coordinator",
    "swarm_lead": "coordinator",
    # Planner
    "agyis_planner": "planner",
    "agyis-planner": "planner",
    "planner": "planner",
    "designer": "planner",
    "researcher": "planner",
    # Architect / Main
    "agyis_architect": "architect",
    "agyis-architect": "architect",
    "architect": "architect",
    "lead": "architect",
    "main": "architect",
    "psl_main": "architect",
    "psl-main": "architect",
    "general": "architect",
    "default": "architect",
    "master_implementer": "architect",
    "deep_hybrid": "architect",
    # Investigator
    "agyis_investigator": "investigator",
    "agyis-investigator": "investigator",
    "investigator": "investigator",
    "detective": "investigator",
    "forensic": "investigator",
    "root_cause_analyst": "investigator",
    "rca": "investigator",
    # Swarm Orchestrator (Knot mesh)
    "swarm_orchestrator": "swarm_orchestrator",
    "swarm-orchestrator": "swarm_orchestrator",
    "agyis_swarm_orchestrator": "swarm_orchestrator",
    "agyis-swarm-orchestrator": "swarm_orchestrator",
    "knot_orchestrator": "swarm_orchestrator",
    "knot-orchestrator": "swarm_orchestrator",
}


def resolve_agent_name(name: str) -> str:
    """
    Normalize a legacy custom agent name, alias, or moniker to its canonical role slug.
    Supports plugin namespace prefixes and colon variant suffixes (e.g. 'builder:fast' -> 'builder:fast').
    """
    norm = name.strip().lower()
    for pfx in ("psl-agy-harness:", "agyis-harness:", "psl_agy_harness:", "agyis_harness:", "psl:", "plugin:"):
        if norm.startswith(pfx):
            norm = norm[len(pfx):].strip()
            break
    norm = norm.replace("-", "_")
    if ":" in norm:
        base, variant = norm.split(":", 1)
        base = base.strip()
        variant = variant.strip().replace("-", "_").replace(":", "_")
        resolved_base = LEGACY_AGENT_ALIASES.get(base, base)
        return f"{resolved_base}:{variant}"
    return LEGACY_AGENT_ALIASES.get(norm, norm)


__all__ = [
    "CANONICAL_ROLES",
    "LEGACY_AGENT_ALIASES",
    "CANONICAL_AGENTS",
    "resolve_agent_name",
]
