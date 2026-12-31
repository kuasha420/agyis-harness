<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Cockpit Flight Director: Architecture Diagrams & Detailed 12-Workflow Reference

Supplementary diagrams and workflow matrix for [SKILL.md](../SKILL.md).

## 1. 4-Ring Concentric Topology & Downstream Execution

```mermaid
flowchart TD
    OP["Human Operator (Desktop / Antigravity Mobile / CLI)"] --> FD["Cockpit Flight Director<br/>(4-Ring Air Traffic Control Tower)"]

    FD --> R1["Ring 1 — Inward (Single Session / Workspace)<br/>invoke_subagent + swarm add (Reasoning-Sandwich) · workflow DAG · run_workflow<br/>$0 Plane: agyis code · agyis audit prefix (plugin + dual-load)"]
    FD --> R2["Ring 2 — Workstation (Single Host, Zero-SSH)<br/>crosstalk: horizontal succession, cross-project batons & D6 guards"]
    FD --> R3["Ring 3 — Local Fleet (3 Paired Physical Devices)<br/>/fleet MCP (fleet_*) + fleet-ops CLI (offload/send) · nested /swarm · PeerWakeupRelay<br/>live streaming · bounded auto-resume · [blocker]/[need-human]"]
    FD --> R4["Ring 4 — Cloud Burst (Dual-Surface Remote Agents + /ultra)<br/>4A cloud-status + 24 KiB onboard --remote-agent · 4B gemini-api agent run --body"]

    R2 -. "D6-sanitized [CROSSTALK-V1] baton" .-> R3
    R4 -. "Draft PR / tarball -> hardened agyis fleet harvest (diff-aware AFF) -> GPG Merge" .-> FD
```

## 2. Dual-Plane Communication Topology

```mermaid
flowchart LR
    subgraph Plane1["Plane 1: Human-in-the-Loop Operator Channel"]
        USER["Human Software Architect"] <-->|"Conversational Markdown, Tables, Mermaid, Plans"| FD["Cockpit Flight Director"]
    end

    subgraph Plane2["Plane 2: Machine/Agent Private Channel"]
        FD <-->|"send_message(Recipient, agyis_stage_transition_payload.json)"| ROUTER["subagent-router"]
        ROUTER <-->|"Typed Stage Payloads & Defect Ledgers"| WORKERS["Specialist Workers<br/>(Investigator, Planner, Builder, Reviewer, Custodian, Auditor)"]
    end
```

## 3. 3-Tier Storage Hierarchy Diagram

```mermaid
flowchart TD
    subgraph Tier1["Tier 1: Living Artifacts (Durable, Cross-Compaction)"]
        A1[".agents/artifacts/*.md<br/>(Master plans, delivery reports, architectural specifications)"]
        A2["<appDataDir>/brain/<conversation-id>/*.md<br/>(Interactive plans, operator ledgers, RCA reports)"]
    end

    subgraph Tier2["Tier 2: Scratch Directory (Ephemeral, Non-Committed)"]
        S1["<appDataDir>/brain/<conversation-id>/scratch/*<br/>(Reproduction scripts, fuzzers, trace logs)"]
        S2["scratch/* or /tmp/*<br/>(Temporary output dumps, intermediate diffs)"]
    end

    subgraph Tier3["Tier 3: Git Working Tree (Strictly Production Assets)"]
        G1["harness/**, src/**, lib/**, tests/**<br/>(Clean, tested, reviewed production source code)"]
    end

    Tier1 -.->|"Guides Execution"| Tier3
    Tier2 -.->|"Verifies Defect"| Tier3
```

## 4. Detailed 12-Workflow Invariants & Tool Boundaries

| Route | Title | Starting Specialist | Pipeline Route | Critical Invariants & Tool Boundaries | Primary Deliverable |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **A** | **Bug Report / Silent Failure** | `[AGYIS-ROLE: investigator]` | `Investigator` -> `Planner` -> `Builder` -> `Reviewer` -> `Custodian` -> `Auditor` | **Strict Read-Only on Code**: Must author minimal reproduction script in scratch (`scratch/reproduce_*.py`) before writing fix (`drift_guards.py`). | `rca_report.md` + `reproduce_bug.py` |
| **B** | **New Feature / Milestone** | `[AGYIS-ROLE: planner]` | `Planner` -> `Coordinator Lock-In` -> `Builder` -> `Reviewer` -> `Custodian` -> `Auditor` | **Zero Speculative Code**: Evaluates imports and contracts without touching source code. Drafts interactive plan. | `implementation_plan.md` |
| **C** | **Single-Phase Task** | `[AGYIS-ROLE: builder]` | `Builder` -> `Reviewer` -> `Custodian` -> `Auditor` | **Implementation Builder**: Single contiguous replacements (`edit_file`). Zero scope creep. Self-verifies locally. | In-flight diff + local test pass |
| **D** | **Architectural Overhaul** | `[AGYIS-ROLE: architect]` | `Architect` (delegates sub-parts) -> `Reviewer` -> `Custodian` -> `Auditor` | **Deep Hybrid Orchestration**: Combines implementation with built-in subagent delegation to prevent context bloating above the `~70%`/`~90%` compaction runway (`512k`/`1M`). | Clean multi-module diff |
| **E** | **Heisenbug during QA Gate** | `[AGYIS-ROLE: investigator]` | `Auditor (FAIL)` -> `Investigator (RCA)` -> `Builder (Fix)` -> `Reviewer` -> `Custodian` -> `Auditor` | **Anti-Bypass Invariant**: Remediations must re-traverse Adversarial Reviewer and Custodian commit gate. | `heisenbug_rca.md` |
| **F** | **Macro Build Regression** | `[AGYIS-ROLE: architect]` | `Architect` -> `Investigator (RCA)` -> `Architect` -> `Reviewer` -> `Custodian` -> `Auditor` | **Architect-to-Investigator Delegation**: On mysterious test breakages, pause and delegate RCA instead of guess-editing. | `scratch/reproduce_*.py` + `rca_report.md` |
| **G** | **Parallel Research Mapping** | `[AGYIS-ROLE: coordinator]` | `Coordinator` -> Fan-out parallel `research` (`planner` / `investigator`) -> `Coordinator Synthesis` | **Context Preservation (ADR-025)**: Independent research tracks run in parallel isolated contexts without cross-contamination. | `research_synthesis.md` |
| **H** | **Cleanroom Spec Audit** | `[AGYIS-ROLE: investigator]` | `Investigator` (Auditor) -> `Coordinator` -> `Builder` / `Swarm` | **Zero Production Mutation**: Evaluates baseline line-by-line against formal ACs. Documents gaps in `COMPLETION_LEDGER.md`. | `COMPLETION_LEDGER.md` |
| **I** | **Cross-Branch Golden Merge** | `[AGYIS-ROLE: architect]` | `Architect` (Synthesizer) -> `Reviewer` -> `Custodian` -> `Auditor` | **Hermetic Worktree Isolation**: Reconciles divergent branches in dedicated worktree. Runs cross-test matrix. | Golden commit on unified branch |
| **J** | **Victory Certification Council** | `[AGYIS-ROLE: auditor]` + `[AGYIS-ROLE: reviewer]` | `Auditor` (Hermetic Benchmarks) + `Reviewer` (8 Invariants) -> Dual Sign-Off | **Dual-Auditor Gate**: Never trust in-band self-certification. Independent auditors evaluate clean committed revision on HEAD. | `victory_audit_report.md` |
| **K** | **Milestone Governance** | `[AGYIS-ROLE: custodian]` | `Flight Director` / `Coordinator` -> `Custodian` (Issue Formulation & Epic Sync via `gh` CLI) | **Zero Repository Document Pollution (AC5)**: Strictly zero scratch notes in git tree; deterministic CLI execution via `gh`. | GitHub Issues + Parent Epic Tracking Comment |
| **L** | **Adversarial Fuzzing Battery** | `[AGYIS-ROLE: builder]` / `[AGYIS-ROLE: investigator]` | `Investigator` (Fuzzing Vectors) -> `Builder` (Adversarial Tests) -> `Reviewer` -> `Custodian` -> `Auditor` | **Zero Error Swallowing & Sub-Second SLA**: Concurrency lock timeout <= 0.5s, schema corruption tests must fail-open cleanly. | `tests/test_*_adversarial.py` |
