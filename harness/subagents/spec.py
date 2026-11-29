# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Specialist subagent data models, archetypes, and spec loader (ADR-014).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.utils.frontmatter import parse_frontmatter

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"
DEFAULT_TARGET_DIR = REPO_ROOT / ".agents" / "agents"


class AgentArchetype(str, Enum):
    """Specialist subagent archetypes in the Subagent Ladder protocol."""

    EXECUTIONER = "executioner"
    HAMMER = "hammer"
    AUDITOR = "auditor"
    PLANNER = "planner"
    COORDINATOR = "coordinator"
    MAIN = "main"
    CUSTODIAN = "custodian"
    INVESTIGATOR = "investigator"

    @classmethod
    def from_string(cls, val: str) -> AgentArchetype:
        """Parse string to archetype enum safely, handling colons, dashes, and variant suffixes (ADR-014)."""
        val_clean = val.strip().lower()
        for pfx in ("psl-agy-harness:", "agyis-harness:", "psl_agy_harness:", "agyis_harness:", "psl:", "plugin:"):
            if val_clean.startswith(pfx):
                val_clean = val_clean[len(pfx):].strip()
                break
        base = val_clean.split(":")[0].strip().replace("-", "_")
        norm = val_clean.replace("-", "_").replace(":", "_")
        for member in cls:
            if member.value in (norm, base) or member.name.lower() in (norm, base):
                return member
        # Fallback aliases
        for check in (norm, base):
            if check in (
                "agyis_architect",
                "agyis-architect",
                "architect",
                "main",
                "psl_main",
                "psl-main",
                "lead",
                "general",
                "default",
                "master_implementer",
                "deep_hybrid",
            ):
                return cls.MAIN
            elif check in ("builder", "harness_builder", "agyis_builder", "worker", "implementer", "executioner"):
                return cls.EXECUTIONER
            elif check in ("reviewer", "harness_reviewer", "agyis_reviewer", "inspector", "hammer"):
                return cls.HAMMER
            elif check in ("qa", "verifier", "qa_verifier", "auditor", "harness_auditor", "agyis_auditor"):
                return cls.AUDITOR
            elif check in ("planner", "agyis_planner", "designer", "researcher"):
                return cls.PLANNER
            elif check in (
                "coordinator",
                "agyis_coordinator",
                "orchestrator",
                "swarm_lead",
                "swarm_orchestrator",
                "agyis_swarm_orchestrator",
                "knot_orchestrator",
            ):
                return cls.COORDINATOR
            elif check in ("custodian", "harness_custodian", "agyis_custodian", "git_custodian", "commit_gate", "subagent_x_custodian"):
                return cls.CUSTODIAN
            elif check in ("investigator", "agyis_investigator", "detective", "forensic", "root_cause_analyst", "rca"):
                return cls.INVESTIGATOR
        raise ValueError(f"Unknown AgentArchetype: {val}")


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


@dataclass(frozen=True)
class ToolPermissions:
    """Tool group permissions for specialist subagents."""

    read: bool = True
    write: bool = False
    execute: bool = False
    subagent: bool = False
    mcp: Union[bool, List[str], Tuple[str, ...]] = False
    mcp_servers: Tuple[str, ...] = ()
    enable_write_tools: bool = False

    @property
    def can_mcp(self) -> bool:
        """Whether the agent has MCP server access."""
        return bool(self.mcp) or bool(self.mcp_servers)

    @property
    def allowed_mcp_servers(self) -> Tuple[str, ...]:
        """Tuple of allowed MCP server names, or empty tuple if unrestricted or none."""
        if isinstance(self.mcp, (list, tuple)):
            return tuple(str(s).strip() for s in self.mcp if str(s).strip())
        if self.mcp_servers:
            return tuple(str(s).strip() for s in self.mcp_servers if str(s).strip())
        return ()

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ToolPermissions:
        """Construct permissions from frontmatter dictionary."""
        subagent = bool(data.get("subagent", data.get("subagents", False)))

        raw_mcp = data.get("mcp", False)
        mcp: Union[bool, Tuple[str, ...]]
        if isinstance(raw_mcp, (list, tuple)):
            mcp = tuple(str(s).strip() for s in raw_mcp if str(s).strip())
        elif isinstance(raw_mcp, str):
            norm_str = raw_mcp.strip().lower()
            if norm_str in ("true", "1", "yes"):
                mcp = True
            elif norm_str in ("false", "0", "no", ""):
                mcp = False
            else:
                mcp = tuple(s.strip() for s in raw_mcp.split(",") if s.strip())
        else:
            mcp = bool(raw_mcp)

        raw_servers = data.get("mcp_servers", ())
        if isinstance(raw_servers, (list, tuple)):
            mcp_servers = tuple(str(s).strip() for s in raw_servers if str(s).strip())
        elif isinstance(raw_servers, str):
            mcp_servers = tuple(s.strip() for s in raw_servers.split(",") if s.strip())
        else:
            mcp_servers = ()

        return cls(
            read=bool(data.get("read", True)),
            write=bool(data.get("write", False)),
            execute=bool(data.get("execute", False)),
            subagent=subagent,
            mcp=mcp,
            mcp_servers=mcp_servers,
            enable_write_tools=bool(data.get("enable_write_tools", False)),
        )


@dataclass(frozen=True)
class AgentSpec:
    """Specification and system prompt contract for a specialist subagent."""

    name: str
    archetype: AgentArchetype
    description: str
    role: str
    system_prompt: str
    permissions: ToolPermissions
    allowed_tools: List[str] = field(default_factory=list)
    tools: List[str] = field(default_factory=list)
    subagent: bool = True
    main_agent: bool = True
    inherit_customizations: bool = True
    inherit_mcp: bool = False
    mcp_servers: Tuple[str, ...] = ()
    model: str = "inherit"
    source_file: Optional[Path] = None

    @property
    def can_write(self) -> bool:
        """Whether the agent has file modification permissions."""
        return self.permissions.write

    @property
    def can_execute(self) -> bool:
        """Whether the agent has command execution permissions."""
        return self.permissions.execute

    @property
    def can_subagent(self) -> bool:
        """Whether the agent can spawn nested subagents."""
        return self.permissions.subagent

    @property
    def can_mcp(self) -> bool:
        """Whether the agent has MCP server access."""
        return self.permissions.can_mcp

    @property
    def allowed_mcp_servers(self) -> Tuple[str, ...]:
        """Allowed MCP server names if restricted, or empty tuple."""
        return self.permissions.allowed_mcp_servers


def load_agent_spec(file_path: Path) -> AgentSpec:
    """Parse a single agent markdown definition file into an AgentSpec."""
    content = file_path.read_text(encoding="utf-8", errors="replace")
    fm, prompt = parse_frontmatter(content)

    name = str(fm.get("name", file_path.stem))
    raw_arch = str(fm.get("archetype", "executioner"))
    archetype = AgentArchetype.from_string(raw_arch)
    desc = str(fm.get("description", ""))
    role = str(fm.get("role", archetype.value.capitalize()))

    raw_perms = fm.get("permissions", {})
    if isinstance(raw_perms, dict):
        permissions = ToolPermissions.from_dict(raw_perms)
    else:
        permissions = ToolPermissions()

    raw_tools = fm.get("tools")
    raw_allowed = fm.get("allowed_tools")
    tools_list: List[str] = []
    if isinstance(raw_tools, list):
        tools_list = [str(t) for t in raw_tools]
    elif isinstance(raw_tools, str):
        tools_list = [t.strip().strip("'\"") for t in raw_tools.strip("[]").split(",") if t.strip()]

    allowed_list: List[str] = []
    if isinstance(raw_allowed, list):
        allowed_list = [str(t) for t in raw_allowed]
    elif isinstance(raw_allowed, str):
        allowed_list = [t.strip().strip("'\"") for t in raw_allowed.strip("[]").split(",") if t.strip()]

    if not tools_list and allowed_list:
        tools_list = list(allowed_list)
    if not allowed_list and tools_list:
        allowed_list = list(tools_list)

    subagent = bool(fm.get("subagent", True))
    main_agent = bool(fm.get("mainAgent", fm.get("main_agent", True)))
    raw_inherit = fm.get("inheritCustomizations", fm.get("inherit_customizations", True))
    if isinstance(raw_inherit, str):
        inherit_customizations = raw_inherit.strip().lower() not in ("false", "0", "no")
    elif raw_inherit is None:
        inherit_customizations = True
    else:
        inherit_customizations = bool(raw_inherit)
    raw_inherit_mcp = fm.get("inheritMcp", fm.get("inherit_mcp"))
    if isinstance(raw_inherit_mcp, str):
        inherit_mcp = raw_inherit_mcp.strip().lower() in ("true", "1", "yes")
    elif raw_inherit_mcp is not None:
        inherit_mcp = bool(raw_inherit_mcp)
    else:
        inherit_mcp = bool(permissions.can_mcp)

    raw_top_servers = fm.get("mcpServers", fm.get("mcp_servers"))
    top_servers: Tuple[str, ...] = ()
    if isinstance(raw_top_servers, (list, tuple)):
        top_servers = tuple(str(s).strip() for s in raw_top_servers if str(s).strip())
    elif isinstance(raw_top_servers, str):
        top_servers = tuple(s.strip() for s in raw_top_servers.split(",") if s.strip())
    if not top_servers:
        top_servers = permissions.allowed_mcp_servers

    if (inherit_mcp or top_servers) and not permissions.can_mcp:
        permissions = ToolPermissions(
            read=permissions.read,
            write=permissions.write,
            execute=permissions.execute,
            subagent=permissions.subagent,
            mcp=top_servers if top_servers else inherit_mcp,
            mcp_servers=top_servers,
            enable_write_tools=permissions.enable_write_tools,
        )

    model = str(fm.get("model", "inherit"))

    return AgentSpec(
        name=name,
        archetype=archetype,
        description=desc,
        role=role,
        system_prompt=prompt.strip(),
        permissions=permissions,
        allowed_tools=allowed_list,
        tools=tools_list,
        subagent=subagent,
        main_agent=main_agent,
        inherit_customizations=inherit_customizations,
        inherit_mcp=inherit_mcp,
        mcp_servers=top_servers,
        model=model,
        source_file=file_path,
    )


def list_agent_specs(agents_dir: Optional[Path] = None) -> List[AgentSpec]:
    """Scan and list all specialist agent specifications in directory."""
    src = agents_dir or DEFAULT_AGENTS_DIR
    if not src.exists() or not src.is_dir():
        return []

    specs: List[AgentSpec] = []
    for item in sorted(src.glob("*.md")):
        if item.is_file():
            specs.append(load_agent_spec(item))

    return specs


def get_agent_spec(
    name: str, agents_dir: Optional[Path] = None
) -> Optional[AgentSpec]:
    """Retrieve an agent specification by name, stem, or archetype alias."""
    from harness.agents import resolve_agent_name

    norm = name.strip().lower().replace("-", "_")
    target_arch: Optional[AgentArchetype] = None
    try:
        target_arch = AgentArchetype.from_string(norm)
    except ValueError:
        target_arch = None

    resolved = resolve_agent_name(norm)

    for spec in list_agent_specs(agents_dir):
        spec_norm = spec.name.lower().replace("-", "_")
        stem_norm = (
            spec.source_file.stem.lower().replace("-", "_")
            if spec.source_file
            else ""
        )
        if (
            spec_norm in (norm, resolved)
            or stem_norm in (norm, resolved)
            or spec.archetype.value == norm
            or (target_arch is not None and spec.archetype == target_arch)
            or norm in spec.name.lower()
            or resolved in spec.name.lower()
        ):
            return spec
    return None


def sync_agent_definitions(
    target_dir: Optional[Path] = None,
    source_dir: Optional[Path] = None,
    agent_names: Optional[List[str]] = None,
    dedup: bool = True,
    override: bool = False,
) -> List[Path]:
    """Synchronize agent definitions from harness/agents to .agents/agents."""
    from harness.delivery import find_workspace_root

    src = source_dir or DEFAULT_AGENTS_DIR
    if target_dir is not None:
        dst = Path(target_dir)
    else:
        ws_root = find_workspace_root()
        if ws_root.resolve() == REPO_ROOT.resolve():
            dst = DEFAULT_TARGET_DIR
        else:
            dst = ws_root / ".agents" / "agents"
    dst.mkdir(parents=True, exist_ok=True)

    synced: List[Path] = []
    norm_filter = (
        {a.strip().lower().replace("_", "-") for a in agent_names}
        if agent_names is not None
        else None
    )

    for spec in list_agent_specs(src):
        if not (spec.source_file and spec.source_file.exists()):
            continue

        name_norm = spec.name.lower().replace("_", "-")
        stem_norm = spec.source_file.stem.lower().replace("_", "-")
        arch_norm = spec.archetype.value.lower().replace("_", "-")
        if (
            norm_filter is not None
            and name_norm not in norm_filter
            and stem_norm not in norm_filter
            and arch_norm not in norm_filter
        ):
            continue

        dest_file = dst / spec.source_file.name

        if dest_file.exists() and not override:
            continue

        if dest_file.is_symlink():
            dest_file.unlink()
        shutil.copy2(spec.source_file, dest_file)
        synced.append(dest_file)

    return synced

