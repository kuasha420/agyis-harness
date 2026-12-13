---
name: subagent-router
description: >-
  Dynamic subagent routing and multi-agent SWE execution protocol. Coordinates specialized
  agent pipelines (Investigator -> Planner -> Builder -> Reviewer -> Custodian -> Auditor)
  across the 12 canonical workflows, native Antigravity teamwork graphs, and tournament boosts.
  Callable manually via /subagent-router or dispatched downstream by Cockpit Flight Directors.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Subagent Router: Dynamic Multi-Agent SWE Execution Protocol 🤖🧭

The **Subagent Router** (formerly known as `subagent-ladder`) formalizes the dynamic multi-agent execution engine for complex software engineering milestones, architectural refactorings, and multi-node delivery campaigns in Agyis Harness.

Rather than enforcing a rigid 1-dimensional waterfall or duplicating `.agents/agents/*.md` specs, the Subagent Router dynamically routes engineering tasks through **`9` role playbooks** in [`specialist-roles`](../specialist-roles/SKILL.md) executed on built-in agents (`research`, `self`, `run_workflow`, `/crosstalk`) with Turn-0 `[AGYIS-ROLE: <role>]` pinning (`role_pinning.py` + `drift_guards.py`) across **12 canonical workflows** and **4 distinct execution modes** (Sequential Quality Gates, Parallel Fan-Out, Native Teamwork Task DAGs, and Tournament Boosts).

> [!NOTE]
> **Invocation Contracts (Built-In Role-Pinned Dispatch)**:
> - **Upstream Cockpit Dispatch**: Naturally dispatched downstream by the **Cockpit Flight Director** (`cockpit-director`) via typed stage transition payloads (`psl_stage_transition_payload.json`).
> - **Operator / Manual Engagement**: Can also be engaged directly by human operators using `/subagent-router`, `agyis cockpit route <letter>`, or `agyis agents prompt <role>`.
> - **Specialist Orchestration**: Coordinated via `[AGYIS-ROLE: coordinator]` (for assembly lines and research fan-outs) or `[AGYIS-ROLE: architect]` (for cross-module overhauls) on built-in `self` / `research`.

## Table of Contents
1. [Architectural Rationale and Dual-Sovereignty Model](#1-architectural-rationale-and-dual-sovereignty-model)
2. [Autonomous Routing Architecture & 12-Workflow Decision Table](#2-autonomous-routing-architecture--12-workflow-decision-table)
3. [The 6-Stage Pipeline Lifecycle](#3-the-6-stage-pipeline-lifecycle)
4. [Multi-Node Swarm PR Ingestion Protocol](#4-multi-node-swarm-pr-ingestion-protocol)
5. [Strict State Machine Invariants](#5-strict-state-machine-invariants)
6. [The 4 Multi-Agent Execution Modes](#6-the-4-multi-agent-execution-modes)
7. [Interactive CLI Routing Integration and Swarm Monitoring](#7-interactive-cli-routing-integration-and-swarm-monitoring)
8. [Tiered Native UX and Surface Adaptation](#8-tiered-native-ux-and-surface-adaptation)

---

## 1. Architectural Rationale and Dual-Sovereignty Model

Complex engineering initiatives easily cause **conversational context collapse** when executed in a single monolithic context window. Accumulated tool outputs, compile logs, and search results bloat context, degrade instruction following, and incur exponential token costs.

The Subagent Router enforces the **Dual-Sovereignty Principle** (Cognition vs. Harness):
- **Cognition governs reasoning, intent, and architectural synthesis**: Role-pinning mental models, falsifiable root-cause hypotheses, surgical laser implementation, and dual-auditor certification.
- **The Harness governs boundaries, state verification, and physical execution guarantees**: Deterministic pre-tool-use write blocks for read-only agents, terminal command safety, output compaction (<2KB), and completion fence verification gates.

Key cognitive benefits include:
1. **Zero Context Carryover**: Subagents operate in lean, task-focused contexts (well below the `~70%`/`~90%` compaction runway of the `512k`/`1M` window and `80`-step soft checkpoint horizon), preserving high reasoning capability and deterministic instruction following.
2. **Cognitive Role Isolation**: Separates the builder from the reviewer. An agent that writes code never reviews or audits its own diffs.
3. **Hermetic State Preservation**: High-level milestone state, plan artifacts, and empirical test logs are preserved in persistent markdown documents, resilient to conversational compaction or session resets.
4. **Anti-Anchoring Invariant**: Reviewers and auditors approach incoming diffs skeptically to break them with real repository tests rather than passively confirming prior attempts.

---

## 2. Autonomous Routing Architecture & 12-Workflow Decision Table

The Subagent Router provides dynamic, autonomous routing across the **9** role playbooks (`specialist-roles`, dispatched via `TypeName="research"` or `TypeName="self"` + `[AGYIS-ROLE: <role>]`) based on the operational profile of the incoming task.

For the complete visual flowchart and exhaustive 12-workflow decision matrix, see:
- 🗺️ **[Workflow Routing Table & Decision Matrix](references/workflow-routing-table.md)**: Full visual topology and formal decision table for Workflows A through L.

### Summary of Canonical Workflow Signatures:
- **Workflow A (Bug Report / Test Regression)**: `Investigator -> Planner -> Builder -> Reviewer -> Custodian -> Auditor`
- **Workflow B (New Feature / Multi-File Milestone)**: `Planner -> Coordinator Lock-In -> Builder -> Reviewer -> Custodian -> Auditor`
- **Workflow C (Well-Defined Single-Phase Task)**: `Builder -> Reviewer -> Custodian -> Auditor`
- **Workflow D (Cross-Module Architectural Overhaul)**: `Architect (delegates sub-parts) -> Reviewer -> Custodian -> Auditor`
- **Workflow E (Heisenbug during Auditor QA Gate)**: `Auditor (FAIL) -> Investigator (RCA) -> Builder (Fix) -> Reviewer -> Custodian -> Auditor`
- **Workflow F (Obscure Regression during Macro Build)**: `Architect -> Investigator (RCA) -> Architect -> Reviewer -> Custodian -> Auditor`
- **Workflow G (Multi-Track Parallel Research)**: `Coordinator -> Parallel Fan-Out (Planner + Investigator) -> Coordinator Synthesis`
- **Workflow H (Cleanroom Specification Audit)**: `Investigator (Cleanroom Auditor) -> Coordinator -> Builder / Swarm`
- **Workflow I (Cross-Branch Golden Merge)**: `Architect (Synthesizer) -> Reviewer -> Custodian -> Auditor`
- **Workflow J (Out-of-Band Victory Certification Council)**: `Auditor + Reviewer -> Dual Sign-Off Gate`
- **Workflow K (Milestone Governance & GitHub Issue Curation)**: `Flight Director / Coordinator -> Custodian (Issue Formulation & Epic Sync)`
- **Workflow L (Adversarial Fuzzing & Stress Hardening)**: `Investigator -> Builder -> Reviewer -> Custodian -> Auditor`

---

## 3. The 6-Stage Pipeline Lifecycle

Every engineering milestone progressing through the sequential execution path advances through the **6-Stage Pipeline**:

1. **Stage 1 — Planning and Operator Lock-In (`[AGYIS-ROLE: coordinator]` / `[AGYIS-ROLE: planner]`)**: Synthesizes architecture into `implementation_plan.md` and locks operator approval.
2. **Stage 2 — Surgical Execution (`[AGYIS-ROLE: builder]` / `[AGYIS-ROLE: architect]`)**: Applies single contiguous edits (`edit_file`) and verifies locally via component tests (<1.0s benchmark).
3. **Stage 3 — Code Review and Quality Audit (`[AGYIS-ROLE: reviewer]` — The Hammer)**: Audits diffs against the 8 Universal Invariants (`PSL-INV-001`..`PSL-INV-008`), Zero Error Swallowing, and Zero Self-Certification; emits PASS or Defect Ledger (`drift_guards.py` blocks edits).
4. **Stage 4 — Macro Architectural Audit and Git Commit Gate (`[AGYIS-ROLE: custodian]`)**: Runs the 4-Pillar Quality Gate (DRY, `agyis audit aff`, Asset Decoupling, Git Porcelain), stages plan-declared targets only, and commits on `HEAD`.
5. **Stage 5 — Hermetic QA and Verification Audit (`[AGYIS-ROLE: auditor]`)**: Evaluates strictly the committed `HEAD` revision using the repository's native test suite (or `agyis test`) + <1.0s benchmarks; returns failures to Stage 2/RCA and back through Hammer.
6. **Stage 6 — Phase Archival and Promotion (`cockpit-director` / `[AGYIS-ROLE: coordinator]`)**: Archives delivery report to `.agents/artifacts/phase_X_delivery.md`, updates the repository project ledger (e.g., `project_ledger.md`), retires subagents, and proposes Phase X+1.

For the full visual 6-Stage Pipeline diagram and state-transition formulas, see:
- 🔁 **[Pipeline Lifecycle & State Transition Diagrams](references/pipeline-lifecycle.md)**

---

## 4. Multi-Node Swarm PR Ingestion Protocol

When coordinating distributed campaigns across parallel feature worktrees, multi-agent branches, or remote contributor PRs, follow the formal [Multi-Node Swarm PR Ingestion Protocol](references/swarm-pr-ingestion.md) (`gh pr list`, `gh pr diff`) to discover, fetch, isolate, audit, and merge branch deliverables with zero dirty-tree mutations.

---

## 5. Strict State Machine Invariants

### 5.1 Anti-Bypass Invariant (Zero Shortcuts)
> [!CAUTION]
> If `[AGYIS-ROLE: auditor]` detects a failure and `[AGYIS-ROLE: builder]` produces a remedy patch:
> $$\text{Auditor FAIL} \longrightarrow \text{Builder (Remedy)} \longrightarrow \mathbf{Reviewer\ (The\ Hammer\ Re\text{-}Review)} \longrightarrow \mathbf{Custodian\ (Commit\ Gate)} \longrightarrow \text{Auditor (QA)}$$
> **Under NO circumstances may an Executioner remedy bypass Hammer review or Custodian commit gate.** An implementer fixing an edge case under test failure pressure is prone to introducing error-swallowing constructs or artificial mocks. Auditor must audit strictly the clean, committed revision.

### 5.2 Zero Coordinator Remediation Invariant
> [!CRITICAL]
> The Coordinator (`[AGYIS-ROLE: coordinator]`) is **strictly forbidden from modifying product code, patching files directly, or self-resolving review defects**.
> - The Coordinator orchestrates the ladder, manages persistent artifacts, and routes diagnostics.
> - Defect reports must be routed back to the designated `[AGYIS-ROLE: builder]`.

### 5.3 Macro Architectural Audit & Git Commit Gate (The Custodian Mandate)
> [!IMPORTANT]
> The Custodian (`[AGYIS-ROLE: custodian]`) is the sole entity authorized to stage and commit milestone deliverables, operating as the **4-Pillar Architectural & Git Commit Gate**:
> 1. **Pillar 4.1: DRY & Deduplication Audit**: Custodian sweeps repo (`run_command` with `rg`/`git`) to verify newly introduced helpers, utilities, and constants do NOT duplicate existing logic.
> 2. **Pillar 4.2: Architectural Fitness Gate (`agyis audit aff`)**: Custodian executes the native AFF engine to assert zero boundary breaches (ADR-014 bifurcation), zero dependency cycles, zero foreign language monoliths, and zero unbounded state caches.
> 3. **Pillar 4.3: Packaging & Asset Decoupling Audit**: Verify non-native assets (HTML, CSS, SQL, client JS scripts, templates, icons) are cleanly decoupled into dedicated `assets/` directories and declared in packaging manifests.
> 4. **Pillar 4.4: Git Porcelain & Atomic Staging Gate**: Verify porcelain tree status (`git status --porcelain`), deliberately stage only files specified in the approved plan (never blind `git add .`), and seal an atomic conventional commit on HEAD.
> - **Clean Revision Invariant**: The Auditor must certify a **committed git revision**, never a volatile, dirty working tree.
> - **Zero Scratch Debris (AC5)**: Telemetry databases, temporary logs, and scratch artifacts must never be staged into version control.
> - **Zero Direct Code Mutation**: The Custodian cannot modify product or test code (`drift_guards.py` blocks file edits).

### 5.4 Architectural Rejection Protocol
> [!CAUTION]
> If `[AGYIS-ROLE: custodian]` detects a Pillar 4.1 duplication, a Pillar 4.2 architectural defect (`agyis audit aff` failure), or a Pillar 4.3 packaging coupling defect:
> $$\text{Custodian REJECT} \longrightarrow \mathbf{Builder\ (Remediation)} \longrightarrow \mathbf{Reviewer\ (The\ Hammer\ Re\text{-}Review)} \longrightarrow \mathbf{Custodian\ (Re\text{-}Audit)}$$
> - **Immediate Stage Rejection**: Custodian immediately halts the commit gate, aborts staging, and generates an Architectural Defect Report detailing exact boundary violations, cyclic imports, or embedded foreign language monoliths.
> - **Mandatory Return to Stage 2**: Remediation must be performed by `[AGYIS-ROLE: builder]`.
> - **Hammer Re-Review Requirement**: Remediated diffs must re-traverse Hammer review (`[AGYIS-ROLE: reviewer]`) before returning to Custodian.
> - **Zero Bypass to Auditor**: Under no circumstances may an architectural failure or boundary violation be bypassed to Stage 5 Auditor.

### 5.5 Cache-TTL Delta Re-Review & Context Slimming (`#171`, `#162`)
- **Cache-TTL Delta Re-Review Routing**:
  - When a prior `[AGYIS-ROLE: reviewer]` is still warm (`< 4 min` idle, before the `240s–300s` KV cache TTL cliff) or recovering from a mid-sweep interruption, reuse it via `send_message` to preserve the `93.7%–99.1%` prompt-cache hit rate.
  - When prior reviewer context exceeds `150k` tokens and idle time is `>= 4–5 min` (`>= 240s`), spawn a fresh delta-only `[AGYIS-ROLE: reviewer]` (`~55k` tokens) seeded strictly with the prior defect checklist and `git diff -U3` rather than paying a cold re-prefill tax.
  - Avoid unnecessary mid-session model switching inside an active subagent (`53.1%` of mid-session cold `cache=0` events stem from mid-session model toggles).
- **Pre-Orchestration Context Slimming (`> 120k`, `#162`)**:
  - When root context exceeds `120k` tokens before launching a multi-stage ladder, dispatch an upfront `[AGYIS-ROLE: builder]` while root is `< 65k` or run `/compact` / `/crosstalk` handoff first.
- **Fleet Token-ROI Audit**: Run `agyis audit fleet-tokens` (or `agyis summarize --tokens`) to inspect per-agent cache hit rates, cold `cache=0` waste, and `TokenBreakdown` fixed-overhead percentages.

---

## 6. The 4 Multi-Agent Execution Modes

The Subagent Router supports 4 distinct execution topologies:

1. **`LADDER` (Sequential Specialist Quality Gates)**:
   - The default sequential path: `Builder -> Reviewer -> Custodian -> Auditor`.
   - Used for production code modifications where independent quality gates prevent regression.
2. **`PARALLEL_FANOUT` (Coordinator Diagnostic Exploration)**:
   - Used for Workflow G (Multi-Track Parallel Research).
   - Coordinator dispatches parallel read-only `TypeName="research"` or `TypeName="self"` (`[AGYIS-ROLE: planner]` / `[AGYIS-ROLE: investigator]`) workers in isolated contexts.
   - Findings are chiseled into persistent reports and synthesized by the Coordinator.
3. **`TEAMWORK_DAG` (Native `/teamwork` Task Graphs)**:
   - Native Antigravity multi-agent directed acyclic graph (DAG).
   - Spawns parallel worker worktrees under `.agents/teamwork/<agent_name>/`.
   - Liveness is tracked via `progress.md` heartbeats.
4. **`BOOST_TOURNAMENT` (Native `/boost` Multi-Perspective Synthesis)**:
   - Native Antigravity tournament mode pairing DeepCoder (`owl`) and DeepInvestigator.
   - Evaluates alternative architectural solutions through competitive reasoning before synthesis.

### 4-Way Native Routing Boundary (`invoke_subagent` vs `/swarm` vs `conversations` vs `/crosstalk`)
- **`invoke_subagent`**: Vertical child specialist inside the current session/workspace (`TypeName="research"` or `TypeName="self"` + `[AGYIS-ROLE: <role>]`, `Workspace="share"` or `"inherit"`).
- **`/swarm` (`swarm` / `run_workflow`)**: Coordinated multi-worker DAG + blackboard inside an active campaign (`type_name="self"`).
- **`conversations`**: Native platform read-only thread lookup when available inside Desktop.
- **`/crosstalk` (`agyis crosstalk`)**: Top-level peer conversation discovery across Desktop + CLI, horizontal context succession (`handoff --new`), cross-project sanitized batons (`handoff --to <repo>`), and mid-flight steering (`send`).

---

## 7. Interactive CLI Routing Integration and Swarm Monitoring

```bash
# 🛫 Canonical Workflow Routing
agyis router <route>                          # Dynamic subagent router CLI alias (e.g., agyis router victory)
agyis ladder <route>                          # Backwards-compatible router CLI alias (e.g., agyis ladder builder)
agyis cockpit route A                         # Route Workflow A (Bugfix / RCA)
agyis cockpit route B                         # Route Workflow B (New Feature Milestone)
agyis cockpit route <letter|alias>            # Route by letter (A–L) or alias (rca, builder, victory)
agyis cockpit route <letter> --json           # Machine-readable dispatch payload template

# 📋 View Registered Workflows & Execution Modes
agyis cockpit status                          # Flight deck overview & active subagents

# 🩺 Swarm Liveness & Delegate State Inspection
agyis subagents --liveness                    # Deterministic delegate heartbeat inspection & liveness audit
agyis subagents --liveness --stale-threshold 300 # Detect stalled or dead workers in multi-agent swarms
agyis subagents --liveness --json             # Machine-readable liveness ledger for automated orchestration guards
```

### Reactive Wakeup & Swarm Liveness Invariant (`PSL-INV-004`, `PSL-INV-006`)
Never poll `agyis subagents --liveness`, `manage_task(Action='status')`, or `swarm(action='status')` in loops. Await reactive wakeups (`swarm_wait` or turn completion) and run `agyis subagents --liveness` strictly on reactive wakeups, before reporting milestone progress, or when a scheduled timer fires. If a delegate stalls into `STALE` (>300s) or `DEAD` (>1800s) state without an active pause gate, halt and intervene rather than guessing progress.

---

## 8. Tiered Native UX and Surface Adaptation

Render pipeline stage transitions and multi-agent constellation overviews using `harness.ux`:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` + `crosstalk_constellation.html` (`<= 450px` height) | Clickable `[<role> (<id>)](conversation://<id>)` + `[ledger](file:///.../project_ledger.md)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode stage & delegate table (`Stage \| Role \| State`) | Plain `agy --conversation <id>` commands (suppressing HTML/`conversation://` noise) | `agyis status --widget --surface cli` |

### `v2.40.0` / `agy 1.5.30` Swarm & Workflow Alignment
- **Model Switching**: Use `swarm{action:"model", name:"...", model:"..."}` to switch a `waiting` worker's model without `kill` + `add`.
- **Workflow Handles & Metadata**: `run_workflow` agent handles expose `a.conversation_id`; `agyis subagents --liveness` inspects `.system_generated/swarm/plan.json` (`tasks`, `threads`, `channels`) and `.system_generated/swarm/channels/`.
