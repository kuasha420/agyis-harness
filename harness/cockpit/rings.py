# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
4-Ring Concentric Routing Definitions & Briefings for `cockpit-director` (v2.2 D5).

Zero external dependencies; strictly acyclic leaf module (ADR-014).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class ConcentricRing:
    """Formal specification for one concentric routing ring in 4-Ring cockpit-director."""

    ring: int
    slug: str
    name: str
    scope: str
    primitives: Tuple[str, ...]
    primary_cli: Tuple[str, ...]
    route_aliases: Tuple[str, ...]
    boundary: str


@dataclass(frozen=True)
class RingRoute:
    """Operational route alias specification for `agyis cockpit route <alias>`."""

    alias: str
    mnemonic_aliases: Tuple[str, ...]
    ring: int
    ring_name: str
    title: str
    scope: str
    skill_playbook: str
    primary_commands: Tuple[str, ...]
    invariants: str
    handoff_protocol: str
    primary_deliverable: str

    def matches(self, query: str) -> bool:
        """Return True if query matches primary alias or any mnemonic alias (case-insensitive)."""
        q = query.strip().lower().replace("_", "-")
        if not q:
            return False
        if q == self.alias.lower():
            return True
        return q in (a.lower() for a in self.mnemonic_aliases)


CONCENTRIC_RINGS: Tuple[ConcentricRing, ...] = (
    ConcentricRing(
        ring=1,
        slug="inward",
        name="Inward",
        scope="Single session / workspace",
        primitives=(
            "/swarm (swarm{action:\"add\"})",
            "invoke_subagent",
            "teamwork",
            "run_workflow",
            "subagent_router_hook (Reasoning-Sandwich)",
        ),
        primary_cli=(
            "agyis cockpit route <A-L|alias>",
            "agyis agents prompt <role>",
            "agyis code {outline,symbol,slice,patch,refs,impacted}",
            "agyis audit prefix",
        ),
        route_aliases=("inward", "code", "prefix"),
        boundary=(
            "Zero-Code-Thrash root pairing with built-in role-pinned delegates "
            "(self/research + Turn-0 [AGYIS-ROLE: <role>]), Reasoning-Sandwich routing "
            "via subagent_router_hook on BOTH invoke_subagent and swarm{action:\"add\"}, "
            "read-only MCP anti-loop allowances (mutating tokens in readonly subtools rejected), "
            "and $0-token efficiency plane (agyis code + dual-load agyis audit prefix)."
        ),
    ),
    ConcentricRing(
        ring=2,
        slug="workstation",
        name="Workstation",
        scope="Single host, strictly zero-SSH",
        primitives=("crosstalk", "horizontal succession", "cross-project batons"),
        primary_cli=(
            "agyis crosstalk list",
            "agyis crosstalk handoff --new|--to <repo>",
            "agyis crosstalk send <cid> <msg>",
        ),
        route_aliases=("crosstalk",),
        boundary=(
            "100% single-host local ConversationService + SQLite FTS5; strictly zero SSH; "
            "D6 hop/cycle/secret/.dirtyroom/ quarantine guards and dry-run preview default."
        ),
    ),
    ConcentricRing(
        ring=3,
        slug="local-fleet",
        name="Local Fleet",
        scope="3 paired physical devices over ControlMaster SSH",
        primitives=(
            "fleet MCP (fleet_init_session, fleet_add, fleet_post, fleet_read, fleet_status, fleet_plan, fleet_land, fleet_kill)",
            "Fleet-of-Swarms nested /swarm",
            "PeerWakeupRelay direct peer relay",
            "ControlMaster SSH + [CROSSTALK-V1] batons + WAL jobs.db",
        ),
        primary_cli=(
            "agyis fleet status",
            "agyis fleet dispatch <node>",
            "agyis fleet offload <task-type> --prompt \"<task>\"",
            "agyis fleet send <node> <cid> --message \"<msg>\"",
            "agyis fleet fanout",
            "agyis fleet handoff <node>",
            "agyis fleet quota",
            "agyis fleet sync-git",
            "agyis fleet keepawake",
            "agyis fleet recover",
            "agyis fleet route",
        ),
        route_aliases=("fleet",),
        boundary=(
            "Flagship /fleet MCP (fleet_add with node=\"auto\", task_type, nested_swarm, "
            "workspace=\"share\"; fleet_land diff-aware Gate 2 AFF) + CLI (offload, send). "
            "Supports Fleet-of-Swarms nested /swarm, direct PeerWakeupRelay, live mid-turn "
            "CLI token streaming, bounded zero-post waiting auto-resume, [blocker]/[need-human] "
            "escalation, auto visible/headless split (--mode auto), shared quota gate "
            "(<20% downgrade, <5% block), and D6-sanitized [CROSSTALK-V1] batons."
        ),
    ),
    ConcentricRing(
        ring=4,
        slug="cloud-burst",
        name="Cloud Burst",
        scope="Dual-Surface Antigravity Remote Agents + /ultra offload awareness",
        primitives=(
            "Surface 4A: Native App/Mobile/Web (frontmatter-based 24 KiB .agents/environment.json)",
            "Surface 4B: Programmatic gemini-api agent run --body (max_total_tokens fence)",
            "Declarative /ultra virtual targets (~/.config/agyis/fleet.json)",
        ),
        primary_cli=(
            "agyis onboard --remote-agent",
            "agyis fleet dispatch --cloud",
            "agyis fleet cloud-status [--repo .] [--json]",
            "agyis fleet harvest <pr|job-id>",
        ),
        route_aliases=("cloud", "remote-agent", "harvest"),
        boundary=(
            "Hard cleanroom quarantine & smuggling gate blocks tracked .dirtyroom/, "
            "data/telemetry.db, .env*, private keys, and PSL-RE-001; cloud sandboxes never "
            "hold GPG keys or auto-merge — hardened Anchor Gate 2 harvest enforces tarball/patch "
            "security, diff-aware AFF, anti-synthetic checks, and local GPG merge."
        ),
    ),
)


OPERATIONAL_RING_ROUTES: Tuple[RingRoute, ...] = (
    RingRoute(
        alias="inward",
        mnemonic_aliases=("inward", "ring1", "ring-1", "swarm", "teamwork"),
        ring=1,
        ring_name="Inward",
        title="Ring 1 — Inward Single-Session Multi-Agent Orchestration",
        scope="Single session / workspace (/swarm, invoke_subagent, teamwork, run_workflow)",
        skill_playbook="cockpit-director + subagent-router + specialist-roles",
        primary_commands=(
            "agyis cockpit route <A-L>",
            "agyis agents prompt <role>",
            "agyis subagents --liveness [--json]",
            "agyis subagents barrier --cids <id1,id2> --quiet-window 15",
            "agyis code {outline,symbol,slice,patch,refs,impacted}",
            "agyis audit prefix [--json]",
        ),
        invariants=(
            "Zero-Code-Thrash root pairing; explicit Turn-0 [AGYIS-ROLE: <role>] on built-in "
            "self/research delegates; subagent_router_hook Reasoning-Sandwich routing on BOTH "
            "invoke_subagent AND swarm{action:\"add\"}; read-only MCP anti-loop allowances "
            "(mutating tokens inside readonly-prefixed subtools rejected); zero polling loops "
            "(reactive wakeup / swarm_wait)."
        ),
        handoff_protocol="agyis_stage_transition_payload.json + one-shot final board/message reports",
        primary_deliverable="Verified diff on HEAD + Dual-Auditor Gate 2 sign-off",
    ),
    RingRoute(
        alias="crosstalk",
        mnemonic_aliases=("crosstalk", "ring2", "ring-2", "workstation", "succession", "baton"),
        ring=2,
        ring_name="Workstation",
        title="Ring 2 — Workstation Single-Host Crosstalk & Horizontal Succession",
        scope="Single host, strictly zero-SSH (Desktop, CLI, and cross-project threads)",
        skill_playbook="crosstalk",
        primary_commands=(
            "agyis crosstalk list --surface all --limit 15",
            "agyis crosstalk handoff --new --title \"Continue\" --summary \"...\" --task \"...\" --dry-run",
            "agyis crosstalk handoff --to <repo> --summary \"...\" --task \"...\" --dry-run",
            "agyis crosstalk send <cid> \"<message>\" --dry-run",
        ),
        invariants=(
            "100% single-host zero-SSH core; D6 hop/cycle/secret/.dirtyroom/ quarantine guards; "
            "dry-run preview default before --send; soft-archive only (never DeleteConversation)."
        ),
        handoff_protocol="D6-sanitized [CROSSTALK-V1] baton (.agents/artifacts/crosstalk/{inbound,outbound}_<cid>.json)",
        primary_deliverable="Sanitized successor conversation or cross-project handoff baton",
    ),
    RingRoute(
        alias="fleet",
        mnemonic_aliases=("fleet", "ring3", "ring-3", "local-fleet", "mesh", "nodes"),
        ring=3,
        ring_name="Local Fleet",
        title="Ring 3 — Local 3-Device Paired Fleet Orchestration",
        scope="3 paired physical devices over ControlMaster SSH (~/.config/agyis/fleet.json) + flagship /fleet MCP",
        skill_playbook="fleet-ops",
        primary_commands=(
            "agyis fleet status [--json] && agyis fleet quota [--json]",
            "agyis fleet dispatch <node> --prompt \"<task>\" [--mode auto|visible|headless]",
            "agyis fleet offload <task-type> --prompt \"<task>\" [--execute|--dry-run]",
            "agyis fleet send <node> <cid> --message \"<msg>\" [--dry-run]",
            "agyis fleet fanout --nodes <n1,n2> --tasks \"<task>\" && agyis fleet wait <group-id>",
            "agyis fleet handoff <node> --brief \"<summary>\" [--cid <id>] [--include-checkpoint]",
            "agyis fleet sync-git <node> [--worktree <name>] | keepawake <node> [--minutes 120] | recover <node> | route <task-type>",
            "MCP: fleet_init_session | fleet_add (node=\"auto\", task_type, nested_swarm, workspace=\"share\") | fleet_post | fleet_read | fleet_status | fleet_plan | fleet_land | fleet_kill",
        ),
        invariants=(
            "Flagship /fleet MCP + CLI surface with Fleet-of-Swarms nested /swarm, direct peer "
            "relay (PeerWakeupRelay), live mid-turn CLI token streaming, bounded zero-post waiting "
            "auto-resume, and [blocker]/[need-human] escalation. Smart --mode auto split (visible "
            "via remote agentapi/ConversationService; headless stream-json + WAL jobs.db for fanout); "
            "fleet_land enforces diff-aware Gate 2 AFF; tiered quota gate (<20% downgrade, <5% hard "
            "block unless --force); reuses D6-sanitized [CROSSTALK-V1]."
        ),
        handoff_protocol="Git sync-git/worktrees + ControlMaster SSH stdin [CROSSTALK-V1] baton + WAL jobs.db",
        primary_deliverable="Multi-device task execution + consolidated Anchor Operator Ledger",
    ),
    RingRoute(
        alias="cloud",
        mnemonic_aliases=("cloud", "ring4", "ring-4", "cloud-burst", "burst", "ultra"),
        ring=4,
        ring_name="Cloud Burst",
        title="Ring 4 — Dual-Surface Cloud Remote Agents & /ultra Offload",
        scope="Surface 4A Native App/Mobile/Web + Surface 4B gemini-api agent run --body + /ultra targets",
        skill_playbook="fleet-ops",
        primary_commands=(
            "agyis onboard --remote-agent [--emit-4b-hooks] [--dry-run]",
            "agyis fleet dispatch --cloud --prompt \"<task>\" [--max-tokens 150000]",
            "agyis fleet cloud-status [--repo .] [--json]",
            "agyis fleet harvest <pr|job-id> [--json]",
            "agyis fleet route <task-type> [--json]",
        ),
        invariants=(
            "Hard cleanroom quarantine & smuggling gate blocks tracked .dirtyroom/, data/telemetry.db, "
            ".env*, private keys, and PSL-RE-001; Surface 4B uses validated gemini-api agent run "
            "--body contract with max_total_tokens hard cost fence; headless read-only SQLite + CLI "
            "discovery via agyis fleet cloud-status (no interactive TUI); cloud never holds GPG keys "
            "or auto-merges (hardened local Anchor Gate 2 harvest mandatory)."
        ),
        handoff_protocol="Draft PR / remote branch / tarball -> agyis fleet harvest -> Anchor Gate 2 & GPG merge",
        primary_deliverable="Local Gate 2 certified worktree + Anchor Operator Ledger + local GPG merge command",
    ),
    RingRoute(
        alias="remote-agent",
        mnemonic_aliases=("remote-agent", "4a", "surface-4a", "environment", "cloud-onboard"),
        ring=4,
        ring_name="Cloud Burst",
        title="Ring 4A — Native Remote Agent Onboarding (.agents/environment.json)",
        scope="Make any clean repo ready for Antigravity App/Mobile/Web Remote Agents & Surface 4B hooks",
        skill_playbook="fleet-ops + onboard",
        primary_commands=(
            "agyis onboard --remote-agent --dry-run --json",
            "agyis onboard --remote-agent [--emit-4b-hooks]",
            "agyis fleet cloud-status [--repo .] [--json]",
        ),
        invariants=(
            "Cleanroom quarantine gate executes first (non-zero exit on violation); frontmatter-based "
            "24 KiB budget audit for cloud-safe rules/skills (flags local home paths & stdio MCPs); "
            "bootstraps pure-stdlib agyis CLI in .agents/environment.json; headless status discovery "
            "via agyis fleet cloud-status (read-only SQLite + CLI, never interactive TUI)."
        ),
        handoff_protocol=".agents/environment.json (+ optional Surface 4B snake_case .agents/hooks.json)",
        primary_deliverable="Cloud-ready .agents/environment.json passing cleanroom & size audits",
    ),
    RingRoute(
        alias="harvest",
        mnemonic_aliases=("harvest", "gate2", "cloud-harvest", "gpg-merge"),
        ring=4,
        ring_name="Cloud Burst",
        title="Ring 4 — Cloud PR / Job Harvest & Local Anchor Gate 2 Certification",
        scope="Fetch Surface 4A/4B Draft PRs or sandbox tarballs into an isolated Anchor worktree",
        skill_playbook="fleet-ops + code-review",
        primary_commands=(
            "agyis fleet harvest <pr|job-id> [--json]",
            "agyis audit aff --strict-no-baseline --tests",
            "agyis verify --anti-synthetic && agyis audit certify",
        ),
        invariants=(
            "Never mutates main working tree or auto-merges; enforces cleanroom smuggling gate "
            "and tarball/patch security (rejects path-traversal/symlink escapes); runs hardened "
            "local Anchor Gate 2 certification (diff-aware AFF, anti-synthetic, audit certify) "
            "with concise failure summaries and local GPG-signed merge (git merge --no-ff -S)."
        ),
        handoff_protocol="Isolated Anchor git worktree + Anchor Operator Ledger for one-tap Desktop/Mobile approval",
        primary_deliverable="Gate 2 verified worktree + Operator Ledger + signed local merge instructions",
    ),
    RingRoute(
        alias="code",
        mnemonic_aliases=("code", "code-index", "index", "symbol", "outline", "impacted"),
        ring=1,
        ring_name="Inward",
        title="Ring 1 Zero-Token Plane — Lazy SQLite+FTS5 Code Index & Hash Slice/Patch",
        scope="On-demand .agyis/code_index.db (<25ms refresh, <10ms queries) + impacted test discovery",
        skill_playbook="cockpit-director",
        primary_commands=(
            "agyis code outline <path>",
            "agyis code symbol <name> [--json]",
            "agyis code slice <path> <start> <end> [--hashes]",
            "agyis code patch <path> --spec <patch.json>",
            "agyis code refs <symbol> && agyis code impacted [git_ref] && agyis test --diff --use-index",
        ),
        invariants=(
            "Lazy on-demand index only (never blocks SessionStart/PostToolUse); pure-stdlib Python AST "
            "+ polyglot brace scanner; opt-in --hashes slice & atomic hash-validated patch."
        ),
        handoff_protocol="Compact line-numbered text (default) or flat JSON {v:1, items, truncated, total}",
        primary_deliverable="Targeted symbol outline, hash-verified slice/patch, or impacted test targets",
    ),
    RingRoute(
        alias="prefix",
        mnemonic_aliases=("prefix", "kv", "cache", "prefix-audit", "turn0"),
        ring=1,
        ring_name="Inward",
        title="Ring 1 Zero-Token Plane — Turn-0 Prefix & KV-Cache Hygiene Audit",
        scope="<100ms Turn-0 byte/token breakdown, active plugin rules + self-repo dual-load, duplicate skill check & 20k budget",
        skill_playbook="cockpit-director + agyis-audit-toolkit",
        primary_commands=(
            "agyis audit prefix [--json]",
            "agyis doctor --cache [--json]",
            "agyis skills --prune-duplicates [--dry-run]",
            "agyis status [--json]",
        ),
        invariants=(
            "0 LLM tokens; accounts for active plugin rules and self-repo dual-load; flags 2x "
            "workspace/plugin skill duplication, cache-busting volatile tokens/local paths, "
            "20k customization budget crowding, and 3P 300s-TTL cache cliffs."
        ),
        handoff_protocol="Deterministic JSON/table audit report with one-line remediation actions",
        primary_deliverable="Clean Turn-0 prefix budget with 0 duplicate skills and stable KV prefix",
    ),
)


def list_rings() -> List[ConcentricRing]:
    """Return all 4 concentric cockpit routing rings in inner-to-outer order."""
    return list(CONCENTRIC_RINGS)


def get_rings_summary() -> List[Dict[str, Any]]:
    """Return JSON-serializable summary dicts for all 4 concentric routing rings."""
    return [
        {
            "ring": r.ring,
            "slug": r.slug,
            "name": r.name,
            "scope": r.scope,
            "primitives": list(r.primitives),
            "primary_cli": list(r.primary_cli),
            "route_aliases": list(r.route_aliases),
            "boundary": r.boundary,
        }
        for r in CONCENTRIC_RINGS
    ]


def list_ring_routes() -> List[RingRoute]:
    """Return all operational 4-Ring route aliases."""
    return list(OPERATIONAL_RING_ROUTES)


def get_ring_route(query: str) -> Optional[RingRoute]:
    """Resolve an operational 4-Ring route by primary alias or mnemonic alias."""
    for r in OPERATIONAL_RING_ROUTES:
        if r.matches(query):
            return r
    return None


def build_ring_route_payload(route: RingRoute, task_id: str = "TASK-001") -> Dict[str, Any]:
    """Build structured JSON payload for an operational 4-Ring route."""
    return {
        "status": "ok",
        "route_kind": "ring",
        "alias": route.alias,
        "mnemonic_aliases": list(route.mnemonic_aliases),
        "ring": route.ring,
        "ring_name": route.ring_name,
        "title": route.title,
        "scope": route.scope,
        "skill_playbook": route.skill_playbook,
        "primary_commands": list(route.primary_commands),
        "invariants": route.invariants,
        "handoff_protocol": route.handoff_protocol,
        "primary_deliverable": route.primary_deliverable,
        "task_id": task_id,
    }


def format_ring_route_briefing(route: RingRoute, task_id: str = "TASK-001") -> str:
    """Format terminal/markdown operational dispatch briefing for a 4-Ring route."""
    rule = "─" * 72
    aliases_str = ", ".join(route.mnemonic_aliases)
    cmds_block = "\n".join(f"  {cmd}" for cmd in route.primary_commands)
    return (
        f"{rule}\n"
        f"◆ RING {route.ring} ({route.ring_name.upper()}) ROUTE [{route.alias}]: {route.title.upper()}\n"
        f"{rule}\n"
        f"- **Task ID**: {task_id}\n"
        f"- **Scope**: {route.scope}\n"
        f"- **Skill Playbook**: `{route.skill_playbook}`\n"
        f"- **Mnemonic Aliases**: {aliases_str}\n"
        f"- **Invariant Boundary**: {route.invariants}\n"
        f"- **Handoff Protocol**: {route.handoff_protocol}\n"
        f"- **Primary Deliverable**: {route.primary_deliverable}\n"
        f"\n"
        f"### Canonical Commands\n"
        f"```bash\n"
        f"{cmds_block}\n"
        f"```\n"
    )
