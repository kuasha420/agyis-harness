---
name: cockpit-director
description: >-
  Standardized operational runbook and air-traffic control protocol for root pairing sessions.
  Use when conducting high-level strategic flight direction, decomposing milestones,
  evaluating operator trade-offs, routing tasks across the 12 canonical workflows,
  managing compaction lifecycles, and dispatching specialist subagent ladders without direct code thrash.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Cockpit Flight Director: Air Traffic Control & Root Pairing Standard 🛫🕹️

**Document Standard**: `PSL-SPEC-2026-COCKPIT-DIRECTOR-001` (`docs/official-specs/cockpit-director.md`)  
**Operational Regime**: Track C (Long-Horizon Autonomous Engineering)  
**Governing ADRs**: ADR-012 (Artifact-First Planning), ADR-013 (Terminal Invariants), ADR-014 (Product vs. Project Bifurcation), ADR-015 (Clean-Room Testing & Verification), ADR-028 (Cleanroom Reconstruction), ADR-031A (Native Orchestration Alignment), ADR-032 (Tool-Native Primacy & Anti-Polling)

## Table of Contents
1. [The Air Traffic Control Tower Mandate](#1-the-air-traffic-control-tower-mandate)
2. [Pillar 1: Zero-Code-Thrash Invariant](#2-pillar-1-zero-code-thrash-invariant)
3. [Pillar 2: The 12 Canonical Routing Workflows](#3-pillar-2-the-12-canonical-routing-workflows)
4. [Pillar 3: Dual-Plane Communication Contract](#4-pillar-3-dual-plane-communication-contract)
5. [Pillar 4: Compaction Lifecycle and Native Succession Protocol](#5-pillar-4-compaction-lifecycle-and-native-succession-protocol)
6. [Pillar 5: 3-Tier Storage Hierarchy and Zero Repo Pollution](#6-pillar-5-3-tier-storage-hierarchy-and-zero-repo-pollution)
7. [Interactive CLI Flight Control Palette](#7-interactive-cli-flight-control-palette)

---

## 1. The Air Traffic Control Tower Mandate

> **The Root Cockpit is an Air Traffic Control Tower, not a construction site.**  
> In long-horizon pairing sessions, the primary cockpit context window is the most valuable and fragile asset in the cognitive topology. It exists strictly to maintain situational awareness, conduct human-in-the-loop steering, evaluate trade-offs, and dispatch autonomous subagent pipelines. It does not lay bricks, pour concrete, or swing hammers.

### The Empirical Context Horizon
Modern `512k`/`1M` context runways pair proportional token budgeting with an 80-step soft checkpoint horizon (`SOFT_CHECKPOINT_STEP_ADVISORY = 80`):
- **🟢 Healthy Zone (<70% context and <80 checkpoint steps)**: Peak reasoning fidelity and low error rate.
- **🟡 Amber Zone (~70%–89% context or >=80 checkpoint steps)**: Soft convergence advisory (`pre-invocation` / `completion-fence`); complete active stages and avoid sprawling new sweeps.
- **🔴 Compaction Imminent (>=90% context or Spawns >=16)**: Generate checkpoint state immediately, hand off cleanly, and reset or rotate subagent contexts.

Direct code edits, uncompacted terminal dumps, and raw test traces in root accelerate descent toward the context cliff. Track C enforces total separation between Flight Direction and Downstream Execution (see [Flight Control Topology & Workflow Diagrams](references/flight-control-diagrams.md)).

---

## 2. Pillar 1: Zero-Code-Thrash Invariant

The Cockpit Flight Director is bound by an absolute prohibition against continuous code editing, in-line test debugging, and multi-line script execution in the root conversation window.

### Forbidden Root Anti-Patterns
1. **Zero Code File Mutation (`PSL-INV-006`)**: The Flight Director must never call `edit_file` or `write_file` on product source files (`harness/**`, `src/**`, `lib/**`, `tests/**`). Direct code mutations are intercepted by the PreToolUse `anti_drift_hook` for flight director roles.
2. **Zero Dense In-Line Debugging**: The Flight Director must never analyze 500-line compiler errors, test failure stack traces, or binary coredumps in root context. Diagnostic analysis belongs exclusively in Tier 2 scratch scripts executed via built-in `self` pinned with `[AGYIS-ROLE: investigator]`.
3. **Zero Standalone Terminal Bash One-Liners**: Complex shell logic, multi-command pipelines, and sed/awk manipulations must never be executed via `bash -c` in root turns. Operational scripts must be written to `<artifactDir>/scratch/` and executed as hermetic files.
4. **Zero Exploration Sweeps**: The Flight Director must never execute unbounded `run_command` (`find`/`rg`/`ls`) sweeps across the repository.

### Dedicated Scope of the Root Cockpit
Root pairing context is preserved strictly for:
1. **Strategic Direction & Milestone Decomposition**: Requirements clarification, domain modeling, and user journey synthesis.
2. **Human-in-the-Loop Steering**: Reviewing architectural options, evaluating trade-offs, and seeking explicit confirmation on irreversible operations.
3. **Subagent Ladder Dispatch & Governance (`PSL-INV-006`, `PSL-INV-008`)**: Invoking built-in role-pinned specialist pipelines via `subagent-router` + `specialist-roles` (`TypeName="research"` or `TypeName="self"` with `[AGYIS-ROLE: <role>]`), monitoring milestone progress via reactive wakeups, enforcing the Architectural Fitness Gate (`agyis audit aff`), and enforcing the Dual-Auditor Gate.
4. **Living Artifact Maintenance**: Updating `implementation_plan.md`, `project_ledger.md`, and `roadmap.md` (<50 lines retroactive compaction).

---

## 3. Pillar 2: The 12 Canonical Routing Workflows

When the operator presents an objective, defect, or architectural mandate, the Cockpit Flight Director classifies the task into one of the 12 canonical routing workflows and dispatches built-in **`research`** (pure read-only exploration) or **`self`** (`[AGYIS-ROLE: <role>]` from `specialist-roles` / `agyis agents prompt <role>`, enforced by `role_pinning.py`/`drift_guards.py`):
- **A (`[AGYIS-ROLE: investigator]`)**: Bug Report / Silent Failure (`rca_report.md` + scratch reproduction)
- **B (`[AGYIS-ROLE: planner]`)**: New Feature / Milestone (`implementation_plan.md`)
- **C (`[AGYIS-ROLE: builder]`)**: Single-Phase Task (contiguous edits + local tests)
- **D (`[AGYIS-ROLE: architect]`)**: Architectural Overhaul (delegated multi-module diff)
- **E (`[AGYIS-ROLE: investigator]`)**: Heisenbug during QA Gate (anti-bypass RCA -> remedy)
- **F (`[AGYIS-ROLE: architect]`)**: Macro Build Regression (pause and delegate RCA)
- **G (`[AGYIS-ROLE: coordinator]`)**: Parallel Research Mapping (`research_synthesis.md` via `TypeName="research"`)
- **H (`[AGYIS-ROLE: investigator]`)**: Cleanroom Spec Audit (`COMPLETION_LEDGER.md`)
- **I (`[AGYIS-ROLE: architect]`)**: Cross-Branch Golden Merge (isolated worktree synthesis)
- **J (`[AGYIS-ROLE: auditor]` + `[AGYIS-ROLE: reviewer]`)**: Victory Certification Council (Dual-Auditor sign-off)
- **K (`[AGYIS-ROLE: custodian]`)**: Milestone Governance (GitHub Issues & Epic sync via `gh`)
- **L (`[AGYIS-ROLE: builder]` / `[AGYIS-ROLE: investigator]`)**: Adversarial Fuzzing Battery (`tests/test_*_adversarial.py`)

For full pipeline paths, invariant boundaries, and topology diagrams, see [Flight Control Topology & Workflow Diagrams](references/flight-control-diagrams.md) and [`workflow-routing-table.md`](../subagent-router/references/workflow-routing-table.md).

---

## 4. Pillar 3: Dual-Plane Communication Contract

Communication in Track C is partitioned into two orthogonal, non-interfering planes (see [Dual-Plane Communication Diagram](references/flight-control-diagrams.md#2-dual-plane-communication-topology)):

### 4.1 Plane 1: Human-in-the-Loop Operator Channel
1. **Concise Presentation & Tiered Native UX**:
   - **Desktop App (`is_desktop_surface() == True`)**: Emit compact monochrome `<agent-embed>` widgets via `agyis status --widget --artifact-dir <artifactDir> --write` (`status_board.html`) and `agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write` (`crosstalk_constellation.html`) for multi-worker/multi-thread views, paired with clickable `[<title>](conversation://<id>)` pills (`harness.ux.conversation_pill`) and `[<artifact>](file://...)` links.
   - **CLI / Headless (`is_desktop_surface() == False`)**: Emit crisp plain-Unicode status tables, Mermaid flowcharts, and `agy --conversation <id>` resume hints (`agyis status --widget --surface cli`), suppressing `<agent-embed>` HTML and `conversation://` noise. Zero dense code dumps or raw terminal logs.
2. **Artifact-First Proposals (PSL-INV-005 & ADR-012)**: Non-trivial architectural changes must immediately crystallize into an interactive `implementation_plan.md` artifact.
3. **Dynamic Sliding Aperture**: High resolution for immediate active milestone; medium resolution for near-future boundaries; low resolution for long-term vision.
4. **Proactive Confirmation Gates (PSL-INV-005)**: Pause for explicit confirmation before git resets (`git reset --hard`), branch force-pushes, file deletions, or service restarts.
5. **Anti-Thrashing Rule**: If any tool invocation or command fails twice consecutively, stop immediately, state the error concisely, and present concrete options.

### 4.2 Plane 2: Machine/Agent Communication Channel
1. **Subagent Privacy Invariant**: Text generated outside `send_message` by a subagent is never relayed to the parent orchestrator's context. Subagents must transmit findings, test results, and handoffs via `send_message` (or `post_message` in native swarms).
2. **Cockpit Demarcation Invariant**: The Cockpit Flight Director is the sole agent authorized to address the human operator in raw chat turns. Subagents must never break encapsulation to query the user directly unless an explicit `ask_question` tool gate is authorized.
3. **Strict Reactive Wait Invariant (PSL-INV-004 & ADR-032)**:
   - When dispatching background tasks, swarm workers, or subagents, emit a single concise progress notification and **IMMEDIATELY STOP CALLING TOOLS** (or call `swarm_wait` for swarm work).
   - Zero polling loops (`manage_task(Action='status')`, `swarm(action='status')` loops, `tail -f` on task logs). Resumption is reactive.

### 4.3 Typed Stage Transition Payload (`psl_stage_transition_payload.json`)
All stage handoffs along the execution pipeline must conform to the formal schema generated via `harness.subagents.routing.build_stage_transition_payload()`.

---

## 5. Pillar 4: Compaction Lifecycle and Native Succession Protocol

### Context Proximity Thresholds (ADR-031A, PSL-INV-004)
Scaled proportionally across `512k`/`1M` context windows (`SOFT_CHECKPOINT_STEP_ADVISORY = 80`):
1. **🟢 Healthy Zone (<70% tokens and <80 checkpoint steps)**: Normal autonomous operations and subagent dispatches.
2. **🟡 Amber Zone (~70% – 89% tokens or >=80 checkpoint steps)**: Soft convergence advisory. Complete active stages; commit in-flight diffs cleanly.
3. **🔴 Compaction Imminent (>=90% tokens or Spawns >= 16)**: PreInvocation hook injects `systemMessage` advisory. Materialize working memory via `agyis checkpoint generate` (`harness.trajectory.compaction_checkpoint`) to `.agents/artifacts/compaction_checkpoint_latest.md`. Prompt operator for `/compact` or invoke horizontal succession via `/crosstalk` (`agyis crosstalk handoff --new`) or built-in `TypeName="self"` (`Workspace="inherit"`, `Prompt="[AGYIS-ROLE: coordinator] ..."`) / `swarm` `fork`.

### Horizontal Succession and 4-Way Native Routing (`/crosstalk`)
- **`invoke_subagent`**: Vertical specialist worker inside current session (`TypeName="research"` or `TypeName="self"` + `[AGYIS-ROLE: <role>]`, `Workspace="share"`/`"inherit"`).
- **`/swarm` (`run_workflow`)**: Multi-worker parallel DAG + blackboard inside current campaign (`type_name="self"`).
- **`conversations` (Native)**: Read-only platform lookup of Desktop threads when available.
- **`/crosstalk` (`agyis crosstalk`)**: Horizontal context succession (`--new`), cross-project sanitized baton handoff (`--to <repo>`), Desktop+CLI discovery, and mid-flight steering (`send`).

### Autonomous Post-Compaction Continuation Directive
When waking up in a compacted session or successor context:
- **FORBIDDEN**: Asking the operator *"What was I doing?"* or *"Should I proceed?"*.
- **MANDATORY WAKE-UP CHECKLIST**:
  1. [ ] Run `git status` to verify in-flight modifications survived intact.
  2. [ ] Read `.agents/artifacts/compaction_checkpoint_latest.md` and `implementation_plan.md`.
  3. [ ] Run the repository's native verification command (e.g., `agyis test`, `pytest`, `pnpm test`, `cargo test`) to assert baseline verification health.
  4. [ ] Autonomously resume execution of the current pending phase!

---

## 6. Pillar 5: 3-Tier Storage Hierarchy and Zero Repo Pollution

See the [3-Tier Storage Diagram](references/flight-control-diagrams.md#3-3-tier-storage-hierarchy-diagram) for the isolation flow:

- **Tier 1 (Living Artifacts)**: Durable markdown documents persisting high-level intent across compactions.
- **Tier 2 (Scratch Directory)**: Ephemeral sandbox for minimal bug reproduction scripts and fuzzers. Never committed to git.
- **Tier 3 (Git Working Tree — AC5)**: Strictly production code, documentation, and tests. Never polluted with scratch scripts or compaction dumps.

---

## 7. Interactive CLI Flight Control Palette

The Cockpit Flight Director leverages deterministic CLI commands to govern the swarm:

```bash
# 📊 Cockpit Flight Deck Status & Swarm Continuity (Anti-Code-Monkey Trap)
agyis cockpit status                          # Print attention horizon, active stage, and subagent telemetry
agyis cockpit status --json                   # Machine-readable flight deck status
agyis status --widget --artifact-dir <artifactDir> --write # Render Desktop <agent-embed> status board (or CLI summary)
agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write # Multi-thread constellation widget
agyis subagents --liveness                    # Deterministic delegate heartbeat & liveness inspection
agyis subagents --liveness --stale-threshold 180 # Custom staleness threshold (default: 300s)
agyis subagents --liveness --json             # Machine-readable liveness ledger for automated audits

# 🛫 Canonical Workflow Routing
agyis cockpit route A                         # Briefing & transition payload for Bug Report (RCA)
agyis cockpit route B                         # Briefing & transition payload for New Feature Milestone
agyis cockpit route <letter|alias>            # Route by letter (A–L) or alias (rca, builder, overhaul, victory)
agyis cockpit route <letter> --json           # Machine-readable dispatch payload template
agyis router <route>                          # Direct subagent router alias (e.g., agyis router victory)

# 🩺 Flight Deck & Macro Architectural Verification
agyis cockpit verify                          # Audit active session against the 5 flight director invariants
agyis cockpit verify --allow-dirty            # Audit invariants permitting active uncommitted in-flight diffs
agyis audit aff                               # Audit architectural fitness, boundary violations & structural debt
agyis audit fleet-tokens                      # Audit fleet prompt-cache ROI, cold re-prefill & fixed role overhead

# 💾 Carrier-Grade Compaction & Succession (ADR-031A)
agyis checkpoint status                       # Inspect latest compaction checkpoint freshness and state
agyis checkpoint create                       # Formally serialize pre-compaction working memory checkpoint
agyis checkpoint prune --keep 3               # Prune historical checkpoints retaining recent revisions

# 🧹 Workspace Clean & Hygiene
agyis clean                                   # Safe interactive workspace debris and scratchpad cleanup
agyis clean --all                             # Comprehensive purge of stale checkpoints, worktrees & scratchpads
```

### Pre-Orchestration Context Slimming Gate (`> 120k`, `#162`, `#171`)
Before launching a multi-stage ladder when root context exceeds `120k` tokens, dispatch an upfront `[AGYIS-ROLE: builder]` while root is `< 65k` or compact (`/compact` / `/crosstalk`) first. Reuse warm `[AGYIS-ROLE: reviewer]` within `< 4 min` idle, switch to fresh delta-only `reviewer` (`~55k`) when prior context `> 150k` & idle `>= 4–5 min`, and run `agyis audit fleet-tokens` to verify cache ROI.

### Anti-Code-Monkey Governance Directive
Flight Directors must **NEVER** fabricate delegate progress updates or assume subagents are executing without inspecting disk state. Before reporting progress on downstream delegates to the human operator, run `agyis subagents --liveness` to confirm delegate heartbeat freshness. If delegates are `DEAD` or `STALE`, pause and intervene rather than guessing progress.

### Antigravity `v2.40.0` / `agy 1.5.30` Runtime Notes
- **`swarm_pane` & `plan.json` / `channels/`**: `agyis subagents --liveness` inspects `.system_generated/swarm/plan.json` (`workers`, `members`, `agents`, `nodes`, `tasks`, `threads`, `channels`) and `.system_generated/swarm/channels/`.
- **`swarm{action:"model"}` & `native_swarm_sizing`**: Coordinators may switch a `waiting` worker's model via `swarm{action:"model"}` instead of `kill` + `add`, and remain bound by `PSL-INV-006` Zero-Code-Thrash (never mutate product code directly).
- **`run_workflow` & `ANTIGRAVITY_SOURCE_METADATA`**: `run_workflow` exposes `a.conversation_id` on agent handles, and `parse_antigravity_source_metadata()` provides SSOT extraction of `conversation_id`, `root_conversation_id`, `step_index`, and `tool_name`.
