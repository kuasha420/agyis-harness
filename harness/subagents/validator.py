# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Specialist subagent definition validation (ADR-014).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

from harness.utils.frontmatter import parse_frontmatter
from harness.subagents.spec import (
    AgentArchetype,
    ToolPermissions,
)
from harness.subagents.tool_registry import (
    CANONICAL_PLATFORM_TOOLS,
    LEGACY_PLATFORM_TOOL_ALIASES,
    MAX_AGENT_TOOLS,
    ROOT_PLAN_MODE_TOOLS,
    SWARM_RUNTIME_TOOLS,
)


def _validate_mcp_server_list(raw_servers: Any, field_label: str, errors: List[str]) -> None:
    """Validates a list/tuple of MCP server names (or string on top-level keys)."""
    if isinstance(raw_servers, (list, tuple)):
        for item in raw_servers:
            if not isinstance(item, str) or not item.strip():
                errors.append(
                    f"Invalid entry in {field_label}: expected non-empty string server name, got {item!r}"
                )


def _validate_metadata_and_mcp(fm: Dict[str, Any], errors: List[str]) -> Tuple[str, Any]:
    """Validates required agent metadata, boolean inheritance flags, and MCP server fields."""
    name = str(fm.get("name", "")).strip()
    if not name:
        errors.append("Missing required field 'name'")

    raw_arch = fm.get("archetype")
    if not raw_arch:
        errors.append("Missing required field 'archetype'")
    else:
        try:
            AgentArchetype.from_string(str(raw_arch))
        except ValueError:
            valid_archs = [a.value for a in AgentArchetype]
            errors.append(f"Invalid archetype '{raw_arch}'. Expected one of: {valid_archs}")

    for key in ("inheritCustomizations", "inherit_customizations", "inheritMcp", "inherit_mcp"):
        if key in fm:
            val = fm[key]
            if not isinstance(val, bool) and not (
                isinstance(val, str) and val.strip().lower() in ("true", "false")
            ):
                errors.append(f"Field '{key}' must be a boolean (true or false)")

    for key in ("mcpServers", "mcp_servers"):
        if key in fm:
            raw_top_servers = fm[key]
            if isinstance(raw_top_servers, (list, tuple)):
                _validate_mcp_server_list(raw_top_servers, key, errors)
            elif not isinstance(raw_top_servers, str):
                errors.append(f"Field '{key}' must be a list of server names")

    return name, raw_arch


def _validate_permissions(fm: Dict[str, Any], errors: List[str]) -> ToolPermissions:
    """Extracts and validates agent ToolPermissions and nested MCP server declarations."""
    raw_perms = fm.get("permissions", {})
    if not isinstance(raw_perms, dict):
        return ToolPermissions()
    perms = ToolPermissions.from_dict(raw_perms)
    _validate_mcp_server_list(raw_perms.get("mcp"), "permissions.mcp", errors)
    _validate_mcp_server_list(raw_perms.get("mcp_servers"), "permissions.mcp_servers", errors)
    return perms


def _extract_declared_tools(fm: Dict[str, Any]) -> List[str]:
    """Extracts deduplicated tool names from 'tools' and 'allowed_tools'."""
    declared_tools: List[str] = []
    raw_tools = fm.get("tools")
    raw_allowed = fm.get("allowed_tools")
    if isinstance(raw_tools, list):
        declared_tools.extend(str(t) for t in raw_tools)
    if isinstance(raw_allowed, list):
        for t in raw_allowed:
            st = str(t)
            if st not in declared_tools:
                declared_tools.append(st)
    return declared_tools


def _validate_declared_tools(
    declared_tools: List[str],
    perms: ToolPermissions,
    errors: List[str],
) -> None:
    """Validates tool count, canonical platform tool names, and permission contradictions."""
    if not declared_tools:
        errors.append("Agent must declare at least one tool in 'tools' or 'allowed_tools'")
    elif len(declared_tools) > MAX_AGENT_TOOLS:
        errors.append(
            f"Agent declares {len(declared_tools)} tools, exceeding the {MAX_AGENT_TOOLS}-tool ceiling "
            "(PSL-INV-006 / Antigravity v2.34+)."
        )

    for tool in declared_tools:
        if tool in ("call_mcp_tool", "list_resources", "read_resource"):
            errors.append(
                f"Invalid tool '{tool}': MCP tools (call_mcp_tool, list_resources, read_resource) cannot be listed "
                "in 'tools' or 'allowed_tools'. Enable MCP via 'permissions: {mcp: true}' and 'inheritCustomizations: true' "
                "instead. Listing MCP tools statically causes Antigravity executor resolution to crash."
            )
        elif tool in SWARM_RUNTIME_TOOLS:
            errors.append(
                f"Invalid tool '{tool}': swarm board tools (swarm, post_message, read_board, swarm_wait) "
                "are runtime-injected by Antigravity Swarm sessions and cannot be listed statically in "
                "'tools' or 'allowed_tools'. Listing them statically crashes invoke_subagent executor resolution."
            )
        elif tool in ROOT_PLAN_MODE_TOOLS:
            errors.append(
                f"Invalid tool '{tool}': '{tool}' is a root-session-only tool and cannot be listed "
                "in specialist subagent specs (Antigravity v2.35.2). Subagents execute within the root "
                "session's plan lifecycle."
            )
        elif tool in LEGACY_PLATFORM_TOOL_ALIASES:
            replacement = LEGACY_PLATFORM_TOOL_ALIASES[tool]
            errors.append(
                f"Deprecated/legacy tool '{tool}' is not permitted in Antigravity v2.34+ agent specs; "
                f"use canonical tool '{replacement}' instead."
            )
        elif tool not in CANONICAL_PLATFORM_TOOLS:
            errors.append(
                f"Unknown tool '{tool}' not recognized in CANONICAL_PLATFORM_TOOLS (ANTIGRAVITY_PLATFORM_TOOLS v2.34+). "
                "Non-existent tools cause Antigravity subagent sessions to hang indefinitely."
            )

    if not perms.write:
        write_tools = [t for t in declared_tools if t in ("write_file", "edit_file", "write_to_file", "replace_file_content")]
        if write_tools:
            errors.append(
                f"Contradiction: agent has 'write: false' in permissions, but declares file mutation tools: {write_tools}"
            )
        if perms.enable_write_tools:
            errors.append(
                "Contradiction: agent has 'write: false' but 'enable_write_tools: true' in permissions. "
                "Reconcile by setting 'enable_write_tools: false' (or 'write: true')."
            )

    if not perms.execute:
        exec_tools = [t for t in declared_tools if t in ("run_command",)]
        if exec_tools:
            errors.append(
                f"Contradiction: agent has 'execute: false' in permissions, but declares execution tools: {exec_tools}"
            )

    if not perms.subagent:
        sub_tools = [t for t in declared_tools if t in ("invoke_subagent", "manage_subagents", "define_subagent", "swarm", "run_workflow")]
        if sub_tools:
            errors.append(
                f"Contradiction: agent has 'subagent: false' in permissions, but declares subagent tools: {sub_tools}"
            )


def _validate_prompt_body(prompt: str, raw_arch: Any, name: str, errors: List[str]) -> None:
    """Validates required prompt invariants for specialist subagent definitions."""
    if not prompt or not prompt.strip():
        errors.append("System prompt body cannot be empty")
        return

    has_sweep_invariant = (
        "Zero-Exploration Invariant" in prompt
        or "Targeted Macro & Deduplication Sweep Invariant" in prompt
    )
    if not has_sweep_invariant:
        errors.append(
            "System prompt must declare 'Zero-Exploration Invariant' or 'Targeted Macro & Deduplication Sweep Invariant'"
        )

    if raw_arch in ("investigator", "rca", "root_cause_analyst") or name in ("investigator", "agyis_investigator"):
        if "Tool-Native Reverse Engineering Invariant" not in prompt:
            errors.append(
                "Investigator system prompt must declare 'Tool-Native Reverse Engineering Invariant' and reference 'rea'"
            )


def validate_agent_spec(file_path: Path | str) -> List[str]:
    """
    Validates agent definition file:
    - Parses YAML frontmatter
    - Asserts tool names exist in ANTIGRAVITY_PLATFORM_TOOLS to prevent platform hanging bug
    - Flags contradictions (e.g. write tools listed when write: false)
    - Verifies prompt invariants (Zero-Exploration Invariant)
    """
    errors: List[str] = []
    p = Path(file_path)
    if not p.is_file():
        return [f"File not found: {p}"]

    try:
        content = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [f"Cannot read file {p}: {exc}"]

    if not content.startswith("---"):
        return ["Missing YAML frontmatter (must start with '---')"]

    try:
        fm, prompt = parse_frontmatter(content)
    except Exception as exc:
        return [f"Failed to parse frontmatter: {exc}"]

    if not fm:
        return ["Empty or invalid YAML frontmatter"]

    name, raw_arch = _validate_metadata_and_mcp(fm, errors)
    perms = _validate_permissions(fm, errors)
    declared_tools = _extract_declared_tools(fm)
    _validate_declared_tools(declared_tools, perms, errors)
    _validate_prompt_body(prompt, raw_arch, name, errors)
    return errors
