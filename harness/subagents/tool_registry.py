# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Platform tool registry constants for specialist subagents (ADR-014).
"""

from __future__ import annotations

from typing import Dict, List

MAX_AGENT_TOOLS: int = 20

# Swarm board tools are injected at runtime by Antigravity Swarm sessions.
# Listing them statically in agent frontmatter crashes `invoke_subagent` executor resolution.
SWARM_RUNTIME_TOOLS: frozenset[str] = frozenset({
    "swarm",
    "post_message",
    "read_board",
    "swarm_wait",
})

CANONICAL_PLATFORM_TOOLS: frozenset[str] = frozenset({
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "invoke_subagent",
    "manage_subagents",
    "send_message",
    "define_subagent",
    "schedule",
    "generate_image",
    "search_web",
    "ask_question",
    "finish",
    "run_workflow",
    "update_focus",
    "update_steps",
    "search_marketplace",
    "list_plugin_accounts",
})

# Lazy MCP tools (Antigravity 2.34+ / 2.39.0): resolved on-demand via call_mcp_tool,
# never listed statically in custom agent frontmatter.
LAZY_MCP_TOOLS: frozenset[str] = frozenset({
    "call_mcp_tool",
    "list_resources",
    "read_resource",
})

# Built-in Antigravity subagent TypeName values (2.39.0).
BUILTIN_SUBAGENT_TYPES: frozenset[str] = frozenset({
    "self",
    "research",
    "browser",
    "image-generator",
})

# Root-session plan mode tools (Antigravity 2.35.2): invalid in subagent frontmatter specs.
ROOT_PLAN_MODE_TOOLS: frozenset[str] = frozenset({
    "enter_plan_mode",
    "exit_plan_mode",
})

LEGACY_PLATFORM_TOOL_ALIASES: Dict[str, str] = {
    "view_file": "read_file",
    "write_to_file": "write_file",
    "replace_file_content": "edit_file",
    "multi_replace_file_content": "edit_file",
    "list_dir": "run_command",
    "grep_search": "run_command",
    "find_by_name": "run_command",
    "read_url_content": "search_web",
    "list_permissions": "list_plugin_accounts",
}

ANTIGRAVITY_PLATFORM_TOOLS: frozenset[str] = (
    CANONICAL_PLATFORM_TOOLS
    | ROOT_PLAN_MODE_TOOLS
    | frozenset(LEGACY_PLATFORM_TOOL_ALIASES.keys())
)

CAPABILITY_BUNDLES: Dict[str, List[str]] = {
    "read_only": [
        "read_file",
        "search_web",
        "send_message",
    ],
    "verifier": [
        "read_file",
        "search_web",
        "send_message",
        "run_command",
        "manage_task",
    ],
    "adversarial_verifier": [
        "read_file",
        "search_web",
        "send_message",
        "run_command",
        "manage_task",
        "write_file",
        "edit_file",
    ],
    "builder": [
        "read_file",
        "search_web",
        "send_message",
        "run_command",
        "manage_task",
        "write_file",
        "edit_file",
    ],
    "investigator": [
        "read_file",
        "search_web",
        "send_message",
        "run_command",
        "manage_task",
        "write_file",
        "edit_file",
    ],
    "orchestrator": [
        "read_file",
        "search_web",
        "send_message",
        "run_command",
        "invoke_subagent",
        "manage_task",
        "ask_question",
        "run_workflow",
        "schedule",
    ],
    "full": sorted(CANONICAL_PLATFORM_TOOLS),
}

__all__ = [
    "ANTIGRAVITY_PLATFORM_TOOLS",
    "BUILTIN_SUBAGENT_TYPES",
    "CANONICAL_PLATFORM_TOOLS",
    "CAPABILITY_BUNDLES",
    "LAZY_MCP_TOOLS",
    "LEGACY_PLATFORM_TOOL_ALIASES",
    "MAX_AGENT_TOOLS",
    "ROOT_PLAN_MODE_TOOLS",
    "SWARM_RUNTIME_TOOLS",
]
