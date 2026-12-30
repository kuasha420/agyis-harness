# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Website Surfaces SSOT Payload Builder & `--include-site` Bundle Validators.

Standalone module (NOT imported in `harness/release/__init__.py`) to preserve
strictly acyclic import graph (AFF 100.0/100).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List

from harness.subagents.roles import CANONICAL_ROLES
from harness.skills.presets import (
    ARCHITECTURAL_ROLE_PRESETS,
    GROUP_PRESETS,
    LANGUAGE_RUNTIME_PRESETS,
)
from harness.subagents.prompt_templates import ROLE_PLAYBOOKS
from harness.subagents.routing import CANONICAL_ROUTES
from harness.subagents.tool_registry import (
    ANTIGRAVITY_PLATFORM_TOOLS,
    CANONICAL_PLATFORM_TOOLS,
    LEGACY_PLATFORM_TOOL_ALIASES,
    MAX_AGENT_TOOLS,
    ROOT_PLAN_MODE_TOOLS,
    SWARM_RUNTIME_TOOLS,
)
from harness.utils.frontmatter import parse_frontmatter

KNOWN_HOOK_EVENTS = (
    "PreToolUse",
    "PostToolUse",
    "PreInvocation",
    "PostInvocation",
    "Stop",
    "SessionStart",
)

_CODEX_HEADING_RE = re.compile(r"^##\s+\d+\.\s+(.+?)\s*\((PSL-INV-\d+)\)\s*$", re.M)
_CODEX_RE_PACK_RE = re.compile(
    r"Cleanroom RE\s*&\s*Pre-Analyzed Ghidra Cache\s*\(`?(PSL-RE-\d+)`?\)",
    re.I,
)


def classify_skill_category(skill_name: str) -> str:
    """Deterministically classify a product skill into one of 6 categories."""
    if skill_name.startswith("agyis-stack-"):
        return "stack"
    if skill_name.startswith("agyis-test-"):
        return "testing"
    if skill_name == "re-ops":
        return "re"
    if skill_name in ("telemetry-sync", "agyis-audit-toolkit"):
        return "telemetry"
    if skill_name.endswith("-ops") or skill_name == "sec-forensics":
        return "ops"
    return "workflow"


def _parse_codex_invariants(global_agents_path: Path) -> List[Dict[str, str]]:
    """Extract verified invariant IDs and titles from harness/rules/GLOBAL_AGENTS.md."""
    if not global_agents_path.is_file():
        return []
    text = global_agents_path.read_text(encoding="utf-8", errors="replace")
    items: List[Dict[str, str]] = [
        {"id": m.group(2).strip(), "title": m.group(1).strip()}
        for m in _CODEX_HEADING_RE.finditer(text)
    ]
    re_match = _CODEX_RE_PACK_RE.search(text)
    if re_match:
        items.append(
            {
                "id": re_match.group(1).strip(),
                "title": "Cleanroom RE & Pre-Analyzed Ghidra Cache",
            }
        )
    return items


def build_website_surfaces_payload(repo_root: Path) -> Dict[str, Any]:
    """Build deterministic, timestamp-free SSOT payload for website/data/surfaces.json."""
    root = Path(repo_root).resolve()

    tool_taxonomy = {
        "max_agent_tools": MAX_AGENT_TOOLS,
        "canonical_platform_tools": sorted(CANONICAL_PLATFORM_TOOLS),
        "swarm_runtime_tools": sorted(SWARM_RUNTIME_TOOLS),
        "root_plan_mode_tools": sorted(ROOT_PLAN_MODE_TOOLS),
        "legacy_platform_tool_aliases": dict(sorted(LEGACY_PLATFORM_TOOL_ALIASES.items())),
        "antigravity_platform_tools": sorted(ANTIGRAVITY_PLATFORM_TOOLS),
    }

    canonical_routes = [
        {
            "letter": route.letter,
            "alias": route.alias,
            "mnemonic_aliases": list(route.mnemonic_aliases),
            "title": route.title,
            "starting_specialist": route.starting_specialist,
            "pipeline_route": route.pipeline_route,
            "mode": route.mode.value if hasattr(route.mode, "value") else str(route.mode),
            "critical_invariants": route.critical_invariants,
            "primary_deliverable": route.primary_deliverable,
            "empirical_precedent": route.empirical_precedent,
            "stage_sequence": list(route.stage_sequence),
            "default_artifacts": dict(route.default_artifacts),
        }
        for route in CANONICAL_ROUTES
    ]

    presets = {
        "language_runtime": {k: list(v) for k, v in LANGUAGE_RUNTIME_PRESETS.items()},
        "architectural_role": {k: list(v) for k, v in ARCHITECTURAL_ROLE_PRESETS.items()},
        "groups": {k: list(v) for k, v in GROUP_PRESETS.items()},
    }

    roles = []
    for role_name in sorted(ROLE_PLAYBOOKS.keys()):
        pb = ROLE_PLAYBOOKS[role_name]
        default_typename = "self" if pb.role == "planner" else pb.default_typename
        roles.append(
            {
                "role": pb.role,
                "title": pb.title,
                "stage": pb.stage,
                "summary": pb.summary,
                "default_typename": default_typename,
                "write_contract": pb.write_contract,
                "execute_contract": pb.execute_contract,
                "delegation_contract": pb.delegation_contract,
                "invariants": list(pb.invariants),
                "skill_ref": pb.skill_ref,
                "verification_rule": pb.verification_rule,
            }
        )

    skills_dir = root / "harness" / "skills"
    skills: List[Dict[str, str]] = []
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            raw = skill_md.read_text(encoding="utf-8", errors="replace")
            fm, _ = parse_frontmatter(raw)
            name = str(fm.get("name") or skill_md.parent.name).strip()
            description = str(fm.get("description") or "").strip()
            skills.append(
                {
                    "name": name,
                    "category": classify_skill_category(name),
                    "description": description,
                }
            )

    codex_invariant_ids = _parse_codex_invariants(root / "harness" / "rules" / "GLOBAL_AGENTS.md")

    return {
        "tool_taxonomy": tool_taxonomy,
        "canonical_routes": canonical_routes,
        "presets": presets,
        "roles": roles,
        "skills": skills,
        "codex_invariant_ids": codex_invariant_ids,
    }


def _live_hooks_events(root: Path) -> Dict[str, List[str]]:
    hooks_file = root / "harness" / "hooks" / "hooks.json"
    if not hooks_file.is_file():
        return {}
    try:
        raw_hooks = json.loads(hooks_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(raw_hooks, dict):
        return {}
    events_by_hook: Dict[str, List[str]] = {}
    for h_name, h_spec in raw_hooks.items():
        if isinstance(h_spec, dict):
            events_by_hook[h_name] = [evt for evt in KNOWN_HOOK_EVENTS if evt in h_spec]
    return events_by_hook


def check_website_bundles(root: Path, mismatches: List[str]) -> None:
    """Validate website/data/manifest.json, overview.json, and surfaces.json parity."""
    data_dir = root / "website" / "data"
    if not data_dir.is_dir():
        return

    manifest_file = data_dir / "manifest.json"
    sibling_jsons = sorted(p for p in data_dir.glob("*.json") if p.is_file() and p.name != "manifest.json")

    if manifest_file.is_file():
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            mismatches.append(f"Malformed website/data/manifest.json: {exc}")
            return

        if not isinstance(manifest, dict):
            mismatches.append("website/data/manifest.json root must be a JSON object")
            return

        bundles = manifest.get("bundles")
        # Preserve minimal fixture compatibility (e.g., tests/test_release_bump.py)
        if bundles is None and not sibling_jsons:
            return

        if not isinstance(bundles, dict):
            mismatches.append("website/data/manifest.json missing 'bundles' object")
        else:
            for fname, meta in sorted(bundles.items()):
                target = data_dir / fname
                if not target.is_file():
                    mismatches.append(f"website/data/manifest.json declares missing bundle '{fname}'")
                    continue
                if not isinstance(meta, dict):
                    mismatches.append(f"website/data/manifest.json entry '{fname}' must be an object")
                    continue
                raw_bytes = target.read_bytes().replace(b"\r\n", b"\n")
                actual_bytes = len(raw_bytes)
                actual_sha = hashlib.sha256(raw_bytes).hexdigest()
                if meta.get("bytes") != actual_bytes:
                    mismatches.append(
                        f"website/data/manifest.json {fname} bytes={meta.get('bytes')} != actual {actual_bytes}"
                    )
                if meta.get("sha256") != actual_sha:
                    mismatches.append(
                        f"website/data/manifest.json {fname} sha256={meta.get('sha256')} != actual {actual_sha}"
                    )

            for sib in sibling_jsons:
                if sib.name not in bundles:
                    mismatches.append(f"website/data/{sib.name} is undeclared in website/data/manifest.json")

    overview_file = data_dir / "overview.json"
    if overview_file.is_file():
        try:
            ov = json.loads(overview_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            ov = None
        if isinstance(ov, dict):
            inv = ov.get("workspace_inventory") if isinstance(ov.get("workspace_inventory"), dict) else ov
            live_hooks = _live_hooks_events(root)
            hooks_node = inv.get("hooks") if isinstance(inv, dict) else None
            if isinstance(hooks_node, dict) and isinstance(hooks_node.get("events_by_hook"), dict) and live_hooks:
                if hooks_node["events_by_hook"] != live_hooks:
                    mismatches.append(
                        "website/data/overview.json hooks.events_by_hook != live harness/hooks/hooks.json"
                    )

            skills_dir = root / "harness" / "skills"
            live_skill_names = (
                sorted(p.parent.name for p in skills_dir.glob("*/SKILL.md") if p.is_file())
                if skills_dir.is_dir()
                else []
            )
            skills_node = inv.get("skills") if isinstance(inv, dict) else None
            if isinstance(skills_node, dict) and isinstance(skills_node.get("names"), list) and live_skill_names:
                if skills_node["names"] != live_skill_names:
                    mismatches.append("website/data/overview.json skills.names != live harness/skills/")

            agents_node = inv.get("agents") if isinstance(inv, dict) else None
            if isinstance(agents_node, dict) and "roles" in agents_node:
                if agents_node["roles"] != list(CANONICAL_ROLES):
                    mismatches.append("website/data/overview.json agents.roles != CANONICAL_ROLES")

    surfaces_file = data_dir / "surfaces.json"
    if surfaces_file.is_file():
        try:
            actual_surfaces = json.loads(surfaces_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            mismatches.append(f"Malformed website/data/surfaces.json: {exc}")
            return
        if not isinstance(actual_surfaces, dict):
            mismatches.append("website/data/surfaces.json root must be a JSON object")
            return
        expected_surfaces = build_website_surfaces_payload(root)
        for section, expected_val in expected_surfaces.items():
            if actual_surfaces.get(section) != expected_val:
                mismatches.append(f"website/data/surfaces.json section '{section}' differs from live harness SSOT")
    elif manifest_file.is_file() and sibling_jsons:
        mismatches.append("website/data/surfaces.json is missing")
