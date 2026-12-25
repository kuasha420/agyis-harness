# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Built-In Role-Pinned Specialist Playbooks & Turn-0 Prompt Templates.

Replaces custom `.md` agent definitions with deterministic role-pinned dispatch
templates targeting Antigravity built-in `TypeName="self"` or `TypeName="research"`
alongside `[AGYIS-ROLE: <role>]` markers and `harness/skills/specialist-roles/`,
eliminating `.agents/agents/*.md` sync drift while preserving `v2.34+`–`v2.38+`
tool compatibility and progressive disclosure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple, Union

from harness.subagents.roles import CANONICAL_ROLES, resolve_agent_name

SKILL_ROOT_REF: str = "harness/skills/specialist-roles/SKILL.md"
ONE_SHOT_FINAL_REPORT_RULE: str = (
    "One-Shot Final Reports: suppress interim progress chatter (`send_message`/`post_message`) "
    "that busts KV cache (`short_gap_swarm_message`); emit one coalesced final report on completion or true blocker."
)
GEMINI_PARALLEL_BATCHING_RULE: str = (
    "Parallel Tool Batching (Gemini 4 2,050-tok floor): batch independent reads, searches, and checks "
    "in parallel (up to 16 calls/turn) rather than 1-line micro-turns."
)
SWARM_EFFICIENCY_GUIDANCE: Tuple[str, ...] = (
    ONE_SHOT_FINAL_REPORT_RULE,
    GEMINI_PARALLEL_BATCHING_RULE,
)
_PURE_READONLY_ALIASES: frozenset[str] = frozenset({
    "research",
    "researcher",
    "explorer",
    "landscape_explorer",
    "read_only",
    "readonly",
})


@dataclass(frozen=True)
class RolePlaybook:
    """Structured Turn-0 playbook specification for a specialist role."""

    role: str
    title: str
    stage: str
    summary: str
    default_typename: str
    write_contract: str
    execute_contract: str
    delegation_contract: str
    invariants: Tuple[str, ...]
    skill_ref: str
    verification_rule: str

    def to_dict(self) -> Dict[str, object]:
        """Serialize playbook specification for JSON CLI and telemetry output."""
        return {
            "role": self.role,
            "title": self.title,
            "stage": self.stage,
            "summary": self.summary,
            "recommended_typename": self.default_typename,
            "write_contract": self.write_contract,
            "execute_contract": self.execute_contract,
            "delegation_contract": self.delegation_contract,
            "invariants": list(self.invariants),
            "skill_ref": self.skill_ref,
            "verification_rule": self.verification_rule,
        }


ROLE_PLAYBOOKS: Dict[str, RolePlaybook] = {
    "architect": RolePlaybook(
        role="architect",
        title="Lead Architect & Master Implementer",
        stage="Stage 1 / Macro Overhaul",
        summary="Cross-module design synthesis, AFF compliance, macro builds, and subagent delegation.",
        default_typename="self",
        write_contract="READ+WRITE product code, tests, docs, and artifacts.",
        execute_contract="READ+WRITE commands (native test runners, agyis audit aff, git inspection).",
        delegation_contract="May dispatch built-in TypeName='self' / 'research' subagents or run_workflow(type_name='self').",
        invariants=(
            "Artifact-First Planning (ADR-012) for multi-component refactors.",
            "Macro & Deduplication Sweep: avoid duplicate logic; maintain acyclic DAG imports (AFF 100.0/100).",
            "Delegate isolated RCA to [AGYIS-ROLE: investigator] on unexpected test regressions.",
            "Never declare complete without independent [AGYIS-ROLE: reviewer] + [AGYIS-ROLE: auditor] verification.",
        ),
        skill_ref="harness/skills/specialist-roles/references/architect.md",
        verification_rule="Run full targeted suite + `python3 -m harness.cli audit aff` and verify exit code 0.",
    ),
    "auditor": RolePlaybook(
        role="auditor",
        title="Victory Auditor & Hermetic Verifier",
        stage="Stage 4: QA_AUDIT",
        summary="Out-of-band clean-HEAD test suite, AFF gate, doctor audit, and signed verdict emission.",
        default_typename="self",
        write_contract="STRICTLY READ-ONLY on product code; artifact verdict emission only.",
        execute_contract="READ-ONLY verification commands (`./agyis test`, `agyis audit aff`, `agyis doctor`, `agyis audit certify`).",
        delegation_contract="Non-delegating verification role; return PASS/REJECT defect ledger to parent.",
        invariants=(
            "Anti-Fixing & Zero Error Swallowing: never patch product code or swallow failures.",
            "Dual-Auditor Clean-Revision Invariant: certify committed HEAD revisions, never dirty worktrees.",
            "Sub-Second Benchmark Verification & Real Failure Injection: verify real runtime behavior, not tautological mocks.",
            "Observed-Only Evidence (PSL-INV-002): report exact counts, timings, skips, and exit codes.",
        ),
        skill_ref="harness/skills/specialist-roles/references/auditor.md",
        verification_rule="Execute `python3 -m harness.cli test` and `python3 -m harness.cli audit aff`; report exact exit codes and counts.",
    ),
    "builder": RolePlaybook(
        role="builder",
        title="Surgical Execution Engineer",
        stage="Stage 1: EXECUTION",
        summary="Single-phase surgical code/test implementation anchored strictly to an approved plan or specification.",
        default_typename="self",
        write_contract="READ+WRITE scoped product source files and hermetic tests.",
        execute_contract="Native test execution, AFF verification, and read-only git inspection.",
        delegation_contract="Single-owner implementation leaf; escalate blockers instead of uncoordinated spawning.",
        invariants=(
            "Zero-Exploration Invariant: read targeted files directly; avoid blind repo sweeps.",
            "Surgical Contiguous Edits: preserve unrelated comments, docstrings, and interfaces.",
            "Complete Deliveries: zero bare `except:`, zero duplicated production logic in test assertions.",
            "Author != Verifier: run local verification, then yield clean diff for [AGYIS-ROLE: reviewer] / [AGYIS-ROLE: auditor].",
        ),
        skill_ref="harness/skills/specialist-roles/references/builder.md",
        verification_rule="Run targeted unit tests + `python3 -m harness.cli audit aff` after final edit.",
    ),
    "coordinator": RolePlaybook(
        role="coordinator",
        title="Swarm Coordinator & Flight Director",
        stage="Stage 0: COORDINATION",
        summary="Milestone decomposition, built-in subagent orchestration, horizontal /crosstalk succession, and ledger governance.",
        default_typename="self",
        write_contract="ARTIFACT-ONLY (plans, checkpoints, ledgers); forbidden from mutating product code directly.",
        execute_contract="Non-mutating status/routing/crosstalk CLI and inspection commands.",
        delegation_contract="Dispatches built-in `self` / `research` subagents (`invoke_subagent`, `run_workflow(type_name='self')`, `swarm`).",
        invariants=(
            "Zero Coordinator Code Thrash: route implementation/remediation downstream to [AGYIS-ROLE: builder].",
            "Author != Verifier: enforce independent [AGYIS-ROLE: reviewer] and [AGYIS-ROLE: auditor] gates.",
            "Non-Polling Reactive Discipline: await reactive wakeup instead of polling background tasks.",
            "Work Preservation Contract: prohibit `git checkout -- .`, `git reset --hard`, and `git clean -fd`.",
        ),
        skill_ref="harness/skills/specialist-roles/references/coordinator.md",
        verification_rule="Verify delegate liveness via `agyis subagents --liveness` and route completed diffs through QA.",
    ),
    "custodian": RolePlaybook(
        role="custodian",
        title="Macro Hygiene & Git Commit Custodian",
        stage="Stage 3: GIT_CUSTODY",
        summary="4-pillar architectural fitness audit, DRY deduplication check, workspace hygiene, and atomic git commit/issue custody.",
        default_typename="self",
        write_contract="STRICTLY READ-ONLY on source code (`edit_file`/`write_file` blocked by hook); git custody & `gh` governance only.",
        execute_contract="Git staging/commit/status/worktree inspection, `gh` CLI, and `agyis audit aff` / `agyis doctor`.",
        delegation_contract="Report refactoring/deduplication defects back to coordinator for [AGYIS-ROLE: builder] remediation.",
        invariants=(
            "Zero Speculative Mutation: audit hygiene and commit clean verified diffs atomically.",
            "4-Pillar Fitness Gate: enforce AFF 100.0/100, DAG boundaries, externalized assets, and bounded caches.",
            "Zero Repo Document Pollution: keep scratch scripts/reports out of tracked git history.",
            "Never run destructive `git reset --hard`, `git checkout -- .`, or `git clean -fd`.",
        ),
        skill_ref="harness/skills/specialist-roles/references/custodian.md",
        verification_rule="Run `git status --short` and `python3 -m harness.cli audit aff` prior to atomic commit.",
    ),
    "investigator": RolePlaybook(
        role="investigator",
        title="Root Cause Analyst & Cleanroom Investigator",
        stage="Stage 0.5: INVESTIGATION",
        summary="Hypothesis testing, minimal scratch reproduction scripts, binary/cleanroom RE analysis, and RCA reporting.",
        default_typename="self",
        write_contract="STRICTLY READ-ONLY on product code; writes permitted ONLY to `scratch/` and `.agents/artifacts/`.",
        execute_contract="Reproducer execution in `scratch/`, `rea` cleanroom CLI/MCP tools, and read-only tests/git inspection.",
        delegation_contract="Return typed `rca_report.md` and reproducer path to coordinator / [AGYIS-ROLE: builder].",
        invariants=(
            "Deterministic Reproduction First: confirm red failure in `scratch/reproduce_*.py` before proposing fixes.",
            "Cleanroom Boundary (PSL-RE-001): quarantine dirty-room binary evidence inside `.dirtyroom/`.",
            "RE Tool Priority (#153): (1) <5ms SQLite/native `agyis re find/addr/xrefs/disasm/scan` -> (2) `agyis re decompile` (cache/warm daemon) -> (3) REA MCP tools -> (4) serialized `rea` CLI last resort; forbid ad-hoc Python PE/ELF/vtable/byte-offset scrapers.",
            "Cleanroom Terminology & Output Hygiene (#152): pin neutral terms (`Actor`, `Replication`, `Property`, `Gate`, `Patch`, `Device`, `Buffer`) instead of dual-use/combat terms (`bypass`, `overwrite`, `payload`, `hook`, `injection`, `crack`, `weapon`), summarize disassembly via structured REA views rather than large raw hex/opcode dumps, and materialize verified findings early into `scratch/`.",
            "Zero Product Code Mutation: never patch `harness/` or product tests directly.",
        ),
        skill_ref="harness/skills/specialist-roles/references/investigator.md",
        verification_rule="Reproduce deterministic fail -> verify evidence paths -> deliver concrete fix contract.",
    ),
    "planner": RolePlaybook(
        role="planner",
        title="Architectural Planner & Topology Probe",
        stage="Stage 0.5: PLANNING",
        summary="Aperture-1 dependency/AFF topology probing and interactive implementation_plan.md synthesis.",
        default_typename="self",
        write_contract="ARTIFACT-ONLY (`implementation_plan.md` / `.md` plans); zero product code mutation.",
        execute_contract="Read-only dependency searches, `agyis audit aff`, and topology inspection.",
        delegation_contract="Return structured multi-phase plan with file ownership and verification criteria.",
        invariants=(
            "Aperture 1 Topology Probe: check module boundaries, AFF coupling, and cycle risk before specifying edits.",
            "Dynamic Sliding Aperture: high resolution for immediate phase, bounded summaries for future scope.",
            "Zero Speculative Code Edits: verify exact file paths and symbol names from direct reads.",
            "Specify explicit test commands and invariants for every planned task.",
        ),
        skill_ref="harness/skills/specialist-roles/references/planner.md",
        verification_rule="Ensure every referenced file/symbol was observed directly and plan steps avoid import cycles.",
    ),
    "reviewer": RolePlaybook(
        role="reviewer",
        title="Delta Code Reviewer (The Hammer)",
        stage="Stage 2: CODE_REVIEW",
        summary="Delta-focused diff review for regressions, error swallowing, DRY violations, and PSL stack invariants.",
        default_typename="self",
        write_contract="STRICTLY READ-ONLY (`write_file`/`edit_file` blocked by hook); report defects in structured output or artifacts.",
        execute_contract="READ-ONLY git diff / grep / targeted read-only verification inspection.",
        delegation_contract="Emit explicit PASS or typed REJECT defect ledger back to coordinator / parent.",
        invariants=(
            "Delta Focus: inspect committed/staged/target diff ranges without full-repo re-reading loops.",
            "Error Swallowing & Safety Audit: flag bare `except:`, silent pass, unguarded shell masking, or unbounded caches.",
            "Test Authenticity Audit: verify tests check real contracts rather than duplicating production math.",
            "Zero In-Band Self-Fixing: identify exact file/line defects without patching code directly.",
        ),
        skill_ref="harness/skills/specialist-roles/references/reviewer.md",
        verification_rule="Inspect exact `git diff` hunks and emit unambiguous PASS/REJECT verdict.",
    ),
    "swarm_orchestrator": RolePlaybook(
        role="swarm_orchestrator",
        title="Multi-Node Swarm Orchestrator",
        stage="Multi-Node Fleet Campaign",
        summary="Triadic multi-node SSH fleet coordination (worker-a, worker-b, worker-c) with Conductor Invariant and staggered PR delivery.",
        default_typename="self",
        write_contract="ORCHESTRATION & ARTIFACT/LEDGER ONLY (`operator_ledger.md`); never edit code locally when worker nodes have capacity.",
        execute_contract="Multiplexed SSH (`agyis remote exec`), `git worktree` / branch sync, `gh pr`, operator notifications, and staggered health probes.",
        delegation_contract="Dispatches parallel compute workers (`worker-a`, `worker-b`, `worker-c`) and `[AGYIS-ROLE: ...]` ladder stages (`--with-ladder`).",
        invariants=(
            "Conductor Invariant: orchestrate exclusively; enter Tier 2 Emergency Halt (ask operator) if all worker strands exhaust quota/capacity.",
            "Decoupled Wayland Cockpits: render live telemetry/diffs inside visible worker terminal panes (e.g. `kitty`) without interrupting SSH stdout.",
            "Adaptive Visual Resolution Gradient: 15-30s probes when P0/PR urgent, widening to 120s when stable.",
            "10-Minute PR Review Delay Fence + Delta Resolution: wait 10m post-PR before resolving delta comments, `--merge`, and fleet eager worktree sync.",
            "Tiered Escalation & Ledgering: route P0/P1/P2 via KDE Connect + maintain concise `operator_ledger.md`; honor 4-stage node recovery.",
        ),
        skill_ref="harness/skills/specialist-roles/references/swarm-orchestrator.md",
        verification_rule="Verify fleet strand parity, green remote test checks, PR CI checks, and synced worktree states.",
    ),
}


def normalize_role_slug(role: str) -> str:
    """Normalize a role slug or legacy `agyis_*` moniker to a canonical 9-role slug when recognized."""
    raw = (role or "").strip()
    if not raw:
        raise ValueError("Role name must be a non-empty string.")
    resolved = resolve_agent_name(raw)
    base = resolved.split(":", 1)[0].strip().lower()
    return base


def recommend_builtin_typename(role: str, *, pure_readonly: bool = False) -> str:
    """
    Recommend the built-in Antigravity `TypeName` (`"research"` or `"self"`).

    NEVER returns legacy custom `agyis_*` agent names.
    Returns `"research"` strictly for pure read-only exploration; `"self"` for all execution,
    command-running, artifact-writing, or delegating specialist roles.
    """
    if pure_readonly:
        return "research"
    raw_norm = (role or "").strip().lower().replace("-", "_")
    if ":" in raw_norm:
        raw_norm = raw_norm.split(":", 1)[0].strip()
    for pfx in ("psl_agy_harness:", "agyis_harness:", "psl:", "plugin:"):
        if raw_norm.startswith(pfx):
            raw_norm = raw_norm[len(pfx):].strip()
            break
    if raw_norm in _PURE_READONLY_ALIASES:
        return "research"
    return "self"


def get_role_playbook(role: str) -> RolePlaybook:
    """Retrieve a canonical `RolePlaybook` by role slug or legacy moniker."""
    slug = normalize_role_slug(role)
    if slug not in ROLE_PLAYBOOKS:
        valid = ", ".join(CANONICAL_ROLES)
        raise KeyError(f"Unknown specialist role '{role}' (normalized: '{slug}'). Valid roles: {valid}")
    return ROLE_PLAYBOOKS[slug]


def list_role_playbooks() -> List[RolePlaybook]:
    """Return all 9 canonical specialist `RolePlaybook` specs in stable sorted order."""
    return [ROLE_PLAYBOOKS[name] for name in CANONICAL_ROLES]


def build_role_subagent_prompt(
    role: str,
    task: str = "",
    scope: str = "",
    deliverables: Optional[Union[str, Sequence[str]]] = None,
    skill_ref: Optional[str] = None,
    *,
    pure_readonly: bool = False,
    builtin_typename: Optional[str] = None,
    include_efficiency_guidance: bool = True,
) -> str:
    """
    Build a Turn-0 `[AGYIS-ROLE: <role>]` subagent dispatch prompt for built-in `self` / `research`.

    Injects:
    - Turn-0 `[AGYIS-ROLE: <role>]` header for `role_pinning` & `role_lineage` enforcement
    - Built-in `TypeName` guidance (`self` / `research` / `run_workflow(type_name="self")`)
    - Explicit read/write, shell, and delegation contract
    - Reference skill pointer (`harness/skills/specialist-roles/references/<role>.md`)
    - Verification and truthfulness invariants (`PSL-INV-001`, `PSL-INV-002`)
    """
    playbook = get_role_playbook(role)
    typename = (builtin_typename or recommend_builtin_typename(playbook.role, pure_readonly=pure_readonly)).strip()
    if typename not in ("self", "research"):
        raise ValueError(
            f"Unsupported built-in TypeName '{typename}': only built-in 'self' or 'research' are permitted."
        )

    eff_skill = (skill_ref or playbook.skill_ref).strip()
    task_block = task.strip() or f"Execute assigned {playbook.title} deliverable strictly within scope."
    scope_block = scope.strip() or "Strictly files and objectives explicitly enumerated in Task & Owned Paths."
    if isinstance(deliverables, (list, tuple)):
        deliv_items = [str(item).strip() for item in deliverables if str(item).strip()]
        deliv_block = "; ".join(deliv_items) if deliv_items else playbook.verification_rule
    elif isinstance(deliverables, str) and deliverables.strip():
        deliv_block = deliverables.strip()
    else:
        deliv_block = playbook.verification_rule

    inv_lines = "\n".join(f"- {item}" for item in playbook.invariants)
    efficiency_block = ""
    if include_efficiency_guidance:
        eff_lines = "\n".join(f"- {item}" for item in SWARM_EFFICIENCY_GUIDANCE)
        efficiency_block = f"\n## Execution & Reporting Efficiency\n{eff_lines}\n"
    return (
        f"[AGYIS-ROLE: {playbook.role}]\n"
        f"You are operating as `{playbook.role}` ({playbook.title} — {playbook.stage}) "
        f"on built-in `TypeName=\"{typename}\"` (`run_workflow` fan-outs use `type_name=\"self\"`).\n\n"
        f"## Skill Playbook\n"
        f"- Primary Skill: `{SKILL_ROOT_REF}`\n"
        f"- Role Reference: `{eff_skill}` (read if specialized playbook nuance is required)\n\n"
        f"## Authority & Guard Contract\n"
        f"- **File Writes**: {playbook.write_contract}\n"
        f"- **Command Execution**: {playbook.execute_contract}\n"
        f"- **Delegation**: {playbook.delegation_contract}\n\n"
        f"## Mandatory Invariants\n"
        f"{inv_lines}\n"
        f"- **Verification Discipline**: {playbook.verification_rule}\n"
        f"- **Observed-Only Reporting (PSL-INV-002)**: State only directly observed paths, symbols, and command outputs.\n"
        f"{efficiency_block}\n"
        f"## Task Assignment\n"
        f"- **Task**: {task_block}\n"
        f"- **Owned Scope**: {scope_block}\n"
        f"- **Expected Deliverables**: {deliv_block}\n"
    )


__all__ = [
    "GEMINI_PARALLEL_BATCHING_RULE",
    "ONE_SHOT_FINAL_REPORT_RULE",
    "SKILL_ROOT_REF",
    "SWARM_EFFICIENCY_GUIDANCE",
    "RolePlaybook",
    "ROLE_PLAYBOOKS",
    "normalize_role_slug",
    "recommend_builtin_typename",
    "get_role_playbook",
    "list_role_playbooks",
    "build_role_subagent_prompt",
]
