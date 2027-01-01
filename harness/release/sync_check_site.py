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
import tomllib
from typing import Any, Dict, List, Optional, Tuple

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

CORPUS_BUNDLE_NAMES: Tuple[str, ...] = (
    "overview.json",
    "eras.json",
    "models.json",
    "fleet_and_team.json",
    "deep_metrics.json",
)

_OPTIONAL_EXTENDED_SURFACES_SECTIONS = frozenset({"release", "tests", "inventory", "re_commands"})

_CODENAME_BY_MINOR: Dict[str, str] = {
    "2.2": "X-Ray",
    "2.1": "Regent",
    "2.0": "Orbital Aegis",
}

_RE_CMD_GROUPS: Dict[str, str] = {
    "status": "lifecycle",
    "init": "lifecycle",
    "patch-rea": "lifecycle",
    "pre-analyze": "lifecycle",
    "daemon": "lifecycle",
    "clean": "utility",
    "cache": "utility",
    "find": "analysis",
    "read": "analysis",
    "vtable": "analysis",
    "sync-db": "analysis",
    "decompile": "analysis",
    "disasm": "analysis",
    "xrefs": "analysis",
    "addr": "analysis",
    "prime": "analysis",
    "scan": "analysis",
    "summarize": "analysis",
    "capture": "capture",
    "pcap": "capture",
    "seed": "capture",
    "name": "knowledge",
    "note": "knowledge",
    "struct": "knowledge",
    "unknown": "knowledge",
    "context": "knowledge",
}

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


def count_fleet_mcp_tools() -> int:
    """Return live count of registered `fleet_*` MCP tools (lazy import keeps DAG acyclic)."""
    from harness.fleet.mcp_tools import FLEET_MCP_TOOL_NAMES

    return len(FLEET_MCP_TOOL_NAMES)


def extract_re_commands() -> List[Dict[str, str]]:
    """Extract sorted list of all canonical `agyis re` subcommands (name, group, summary)."""
    from harness.re.cli_parsers import build_re_parser

    parser = build_re_parser()
    seen: Dict[str, str] = {}
    for action in parser._actions:
        choices_actions = getattr(action, "_choices_actions", None)
        if not choices_actions:
            continue
        for choice in choices_actions:
            name = str(getattr(choice, "dest", "") or "").strip()
            if name and name not in seen:
                seen[name] = str(getattr(choice, "help", "") or "").strip()
    return [
        {"name": name, "group": _RE_CMD_GROUPS.get(name, "analysis"), "summary": seen[name]}
        for name in sorted(seen.keys())
    ]


def _read_release_meta(root: Path) -> Dict[str, str]:
    """Read release version and codename from pyproject.toml (fallback to minor-series map)."""
    py_file = root / "pyproject.toml"
    version = ""
    codename = ""
    if py_file.is_file():
        raw = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            doc = tomllib.loads(raw)
            proj = doc.get("project") if isinstance(doc, dict) else None
            if isinstance(proj, dict) and isinstance(proj.get("version"), str):
                version = proj["version"].strip()
            tool = doc.get("tool") if isinstance(doc, dict) else None
            agyis_cfg = tool.get("agyis") if isinstance(tool, dict) else None
            if isinstance(agyis_cfg, dict) and isinstance(agyis_cfg.get("codename"), str):
                codename = agyis_cfg["codename"].strip()
        except (tomllib.TOMLDecodeError, ValueError):
            m = re.search(r'^version\s*=\s*"([^"]+)"', raw, re.M)
            if m:
                version = m.group(1).strip()
    if not codename and version:
        parts = version.split(".")
        if len(parts) >= 2:
            codename = _CODENAME_BY_MINOR.get(f"{parts[0]}.{parts[1]}", "")
    return {"version": version, "codename": codename}


def _count_cli_subcommands_safe() -> Optional[int]:
    """Count registered logical CLI subcommands directly from leaf parsers (acyclic)."""
    import argparse

    try:
        from harness.cli_parsers_core import register_core_parsers
        from harness.cli_parsers_ops import register_ops_parsers
        from harness.commands.code import register_code_parser
        from harness.commands.fleet import register_fleet_parser

        parser = argparse.ArgumentParser(prog="agyis", add_help=False)
        subparsers = parser.add_subparsers(dest="command")
        register_core_parsers(subparsers)
        register_ops_parsers(subparsers)
        register_code_parser(subparsers)
        register_fleet_parser(subparsers)
        name_map = getattr(subparsers, "_name_parser_map", {})
        return len({id(p) for p in name_map.values()})
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        return None


def _count_tests_offline(tests_dir: Path, workspace_root: Path) -> Tuple[int, int]:
    """Discover unittest count and test_*.py module count offline without importing sync_check."""
    import sys
    import unittest

    if not tests_dir.is_dir():
        return 0, 0
    mod_count = sum(1 for p in tests_dir.rglob("test_*.py") if p.is_file())
    top_dir = workspace_root if (tests_dir / "__init__.py").is_file() else tests_dir
    orig_path = list(sys.path)
    try:
        for p_ins in (str(top_dir), str(workspace_root)):
            if p_ins not in sys.path:
                sys.path.insert(0, p_ins)
        suite = unittest.TestLoader().discover(start_dir=str(tests_dir), top_level_dir=str(top_dir))
        return suite.countTestCases(), mod_count
    finally:
        sys.path[:] = orig_path


def _count_product_themes(root: Path) -> int:
    for rel in ("themes", "harness/themes"):
        themes_dir = root / rel
        if themes_dir.is_dir():
            return sum(1 for p in themes_dir.glob("*.json") if p.is_file())
    return 0


def _count_sidecars(root: Path) -> int:
    sidecars_dir = root / "sidecars"
    if not sidecars_dir.is_dir():
        return 0
    return sum(1 for p in sidecars_dir.glob("*/sidecar.json") if p.is_file())


def _build_inventory_block(
    root: Path,
    *,
    skills_count: int,
    roles_count: int,
    re_commands: List[Dict[str, str]],
    aff_score: Optional[float] = None,
) -> Dict[str, Any]:
    agents_dir = root / "harness" / "agents"
    agents_count = sum(1 for p in agents_dir.glob("*.md") if p.is_file()) if agents_dir.is_dir() else 0
    hooks_count = len(_live_hooks_events(root))
    inv: Dict[str, Any] = {
        "skills_count": skills_count,
        "roles_count": roles_count,
        "agents_count": agents_count,
        "hooks_count": hooks_count,
        "cli_subcommands": _count_cli_subcommands_safe(),
        "fleet_mcp_tools": count_fleet_mcp_tools(),
        "re_subcommands": len(re_commands),
        "themes_count": _count_product_themes(root),
        "sidecars_count": _count_sidecars(root),
    }
    if aff_score is not None:
        inv["aff"] = round(float(aff_score), 2)
    return inv


def build_website_surfaces_payload(
    repo_root: Path,
    *,
    live_tests: Optional[int] = None,
    live_modules: Optional[int] = None,
    aff_score: Optional[float] = None,
    include_extended: bool = True,
) -> Dict[str, Any]:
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

    payload: Dict[str, Any] = {
        "tool_taxonomy": tool_taxonomy,
        "canonical_routes": canonical_routes,
        "presets": presets,
        "roles": roles,
        "skills": skills,
        "codex_invariant_ids": codex_invariant_ids,
    }
    if include_extended:
        re_commands = extract_re_commands()
        if live_tests is None or live_modules is None:
            calc_tests, calc_mods = _count_tests_offline(root / "tests", root)
            live_tests = calc_tests if live_tests is None else live_tests
            live_modules = calc_mods if live_modules is None else live_modules
        payload["release"] = _read_release_meta(root)
        payload["tests"] = {"live_tests": int(live_tests), "live_modules": int(live_modules)}
        payload["inventory"] = _build_inventory_block(
            root,
            skills_count=len(skills),
            roles_count=len(roles),
            re_commands=re_commands,
            aff_score=aff_score,
        )
        payload["re_commands"] = re_commands
    return payload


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


def _check_corpus_timestamp_coherence(data_dir: Path, mismatches: List[str]) -> None:
    """Verify `corpus_generated_at` equality across the 5 telemetry corpus bundles when present."""
    timestamps: Dict[str, Optional[str]] = {}
    for fname in CORPUS_BUNDLE_NAMES:
        fpath = data_dir / fname
        if not fpath.is_file():
            continue
        try:
            obj = json.loads(fpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            val = obj.get("corpus_generated_at")
            timestamps[fname] = str(val).strip() if isinstance(val, str) and val.strip() else None

    present_values = {v for v in timestamps.values() if v is not None}
    if not present_values:
        return  # Preserve backward compatibility with pre-v1.2.0 fixtures lacking corpus_generated_at
    if len(present_values) > 1 or any(v is None for v in timestamps.values()):
        detail = ", ".join(f"{k}={v or 'MISSING'}" for k, v in sorted(timestamps.items()))
        mismatches.append(f"website/data corpus_generated_at split-brain detected: {detail}")


def _check_surfaces_parity(
    root: Path,
    actual_surfaces: Dict[str, Any],
    mismatches: List[str],
    *,
    live_tests: Optional[int] = None,
    live_modules: Optional[int] = None,
) -> None:
    """Validate legacy and extended (when present) sections of website/data/surfaces.json."""
    has_extended = any(sec in actual_surfaces for sec in _OPTIONAL_EXTENDED_SURFACES_SECTIONS)
    expected_surfaces = build_website_surfaces_payload(
        root,
        live_tests=live_tests,
        live_modules=live_modules,
        include_extended=has_extended,
    )
    for section, expected_val in expected_surfaces.items():
        if section in _OPTIONAL_EXTENDED_SURFACES_SECTIONS and section not in actual_surfaces:
            continue
        if section == "inventory" and isinstance(actual_surfaces.get("inventory"), dict) and isinstance(expected_val, dict):
            actual_inv = actual_surfaces["inventory"]
            for inv_key, inv_expected in expected_val.items():
                if actual_inv.get(inv_key) != inv_expected:
                    mismatches.append(
                        f"website/data/surfaces.json inventory.{inv_key}={actual_inv.get(inv_key)!r} != live {inv_expected!r}"
                    )
            continue
        if actual_surfaces.get(section) != expected_val:
            mismatches.append(f"website/data/surfaces.json section '{section}' differs from live harness SSOT")


def check_website_bundles(
    root: Path,
    mismatches: List[str],
    *,
    live_tests: Optional[int] = None,
    live_modules: Optional[int] = None,
) -> None:
    """Validate website/data/manifest.json, corpus timestamps, overview.json, and surfaces.json parity."""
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

    _check_corpus_timestamp_coherence(data_dir, mismatches)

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
        _check_surfaces_parity(
            root, actual_surfaces, mismatches, live_tests=live_tests, live_modules=live_modules
        )
    elif manifest_file.is_file() and sibling_jsons:
        mismatches.append("website/data/surfaces.json is missing")
