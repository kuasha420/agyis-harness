<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Cockpit Flight Director: Operational Living Contract & Track C Standard

**Document Identifier**: `PSL-SPEC-2026-COCKPIT-DIRECTOR-001`  
**Classification**: Authoritative System Living Contract & Track C Standard  
**Governing ADRs**: ADR-012 (Artifact-First Planning), ADR-013 (Terminal Invariants), ADR-014 (Product vs. Project Bifurcation), ADR-015 (Clean-Room Testing & Verification), ADR-028 (Cleanroom Reconstruction), ADR-031A (Native Orchestration Alignment), ADR-032 (Tool-Native Primacy & Anti-Polling)  
**System Target**: Google Antigravity (`Desktop v2.43+` / `v2.34+` compat, `agy v1.6.4+`, `IDE v2.10+`, Gemini 4 `512k`/`1M`) & Agyis Harness (`agyis-harness v2.2`)  
**Status**: APPROVED & LOCKED (4-Ring Concentric Orchestration Upgrade, `v2.2 D5`)  
**Date**: 2026-12-26  

---

## Executive Summary & Architectural Mandate

In enterprise-scale, autonomous software engineering (SWE), multi-agent systems routinely degrade when the root conversational interface attempts to execute continuous code edits, raw file mutations, and dense debugging loops directly in the primary context window. 

Under the **Track C (Long-Horizon Autonomous Engineering)** operational regime, this document (`cockpit-director.md`) codifies the non-negotiable living contract governing root pairing sessions between human software architects and the **Agyis Cockpit Flight Director** (`cockpit_director` / `[AGYIS-ROLE: coordinator]`).

```mermaid
flowchart TD
    subgraph OperatorSpace["Human Operator Space"]
        OP["Human Software Architect / Operator"]
    end

    subgraph CockpitSpace["Root Pairing Cockpit (Track C Flight Direction)"]
        FD["Cockpit Flight Director<br/>(Air Traffic Control Tower)"]
        PLAN["Artifact-First Planning<br/>(implementation_plan.md)"]
        CONFIRM["Proactive Confirmation Gates<br/>(Destructive & Release Actions)"]
        FD --- PLAN
        FD --- CONFIRM
    end

    subgraph SpecialistLadder["Agyis Built-In Subagent Ladder (self/research + [AGYIS-ROLE: *])"]
        COORD["[AGYIS-ROLE: coordinator]<br/>(Assembly Line Lead, self)"]
        INV["[AGYIS-ROLE: investigator]<br/>(Forensic RCA & Scratch Tests, research)"]
        PLANNER["[AGYIS-ROLE: planner]<br/>(Dependency & Architecture Plan, research)"]
        BUILD["[AGYIS-ROLE: builder]<br/>(Focused Implementer, self)"]
        REV["[AGYIS-ROLE: reviewer]<br/>(Independent Rule Audit, self)"]
        CUST["[AGYIS-ROLE: custodian]<br/>(DRY Staging & HEAD Git Commit, self)"]
        AUD["[AGYIS-ROLE: auditor]<br/>(Victory Auditor: Sub-Second Benchmarks, self)"]
        ARCH["[AGYIS-ROLE: architect]<br/>(Deep Hybrid Systems Lead, self)"]
    end

    OP <-->|"High-Level Strategic Direction & Options (Plane 1)"| FD
    FD <-->|"Typed Stage Transition Payloads (Plane 2)"| COORD
    COORD --> INV
    COORD --> PLANNER
    COORD --> BUILD
    COORD --> ARCH
    BUILD --> REV
    ARCH --> REV
    REV --> CUST
    CUST --> AUD
    AUD -->|"Certified Milestone Hand-off"| FD
```

### The Air Traffic Control Tower Mandate
> **The Root Cockpit is an Air Traffic Control Tower, not a construction site.**  
> In long-horizon pairing sessions, the primary cockpit context window is the most valuable and fragile asset in the cognitive topology. It exists strictly to maintain situational awareness, conduct human-in-the-loop steering, evaluate trade-offs, and dispatch autonomous subagent ladders. It does not lay bricks, pour concrete, or swing hammers.

### The Empirical Context Cliff & Scaled Gemini 4 Runway (`ADR-033`, `ADR-035`)
Empirical telemetry across the Agyis telemetry corpus (`docs/taxonomy/empirical-baselines.md`, `4,815` sessions / `15` eras live corpus; `N=1,731` token-tracked / `N=1,734` depth-classified deep cohorts) grounds Agyis's **proportionally scaled attention runway** across `256k` (`CONTEXT_WINDOW_TOKENS = 256_000` baseline), **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`, `512k`)**, and **`1M`** context windows alongside the **window-scaled soft checkpoint horizon** (`get_scaled_step_horizon()`: `256k -> 80`, `512k -> 160`, `1M -> 320`):
- **Healthy Zone (<70% scaled window and below scaled checkpoint steps `80`/`160`/`320`; isolated child delegates <65% fill)**: Sessions maintain tight reasoning fidelity and minimal intervention friction (historically `1.26–2.26` errors/session and `1.10–1.22` operator interventions/session below `50k` tokens; `0.26` errors/session at `11–50` steps).
- **Amber Zone (~70%–89.9% scaled window or `>=80`/`160`/`320` window-scaled active-checkpoint steps)**: Pre-compaction convergence zone (`358k–460k` on `512k`, `180k–230k` on `256k`; historically `100k–200k` reached `11.14` errors/session and `9.54` interventions/session); complete active deliverables, emit non-blocking `systemMessage` horizon advisories, and materialize checkpoints via `agyis checkpoint`.
- **Compaction Imminent (>=90% scaled window; `>=460k` on `512k`, `>=230k` on `256k`)**: While per-call tool error probability stays relatively flat (`1.87%–2.80%`), cumulative exposure plus late-stage loop/steering collapse historically drove `57.79` errors/session (`45.9x`) and `39.00` interventions/session (`32.0x`) at `200k+` tokens (`24.4x` errors / `14.0x` interventions past `200+` steps), with `256k`-era compactions averaging **245,941 tokens**. `pre_invocation_hook.py` emits a de-spammed nested `systemMessage` compaction directive and auto-generates CID-scoped checkpoints.

Every line of product code written directly in the root cockpit, every unfiltered terminal output dumped into the pairing prompt, and every failed test trace digested in the main window accelerates the descent toward the context cliff. Track C eliminates this vulnerability by enforcing total architectural separation between Flight Direction and Specialist Execution.

---

## Pillar 0: 4-Ring Concentric Orchestration Architecture (`v2.2 D5`)

The Cockpit Flight Director explicitly routes work across **four concentric execution rings**, governed by an always-on **`$0`-token deterministic efficiency plane** (`read_file` dedup/diff/AST compaction, role-aware model routing, `$0`-on-pass syntax guard, `agyis code` lazy SQLite+FTS5 index, and `agyis audit prefix` KV-cache hygiene):

```mermaid
flowchart TD
    OP["Human Operator (Desktop / Antigravity Mobile / CLI)"] --> CD["cockpit-director (4-Ring Flight Director)"]

    CD --> R1["Ring 1 — Inward (Single Session / Workspace)<br/>/swarm · invoke_subagent · workflow · run_workflow<br/>Zero-Token Plane: agyis code · agyis audit prefix"]
    CD --> R2["Ring 2 — Workstation (Single Host, Strictly Zero-SSH)<br/>crosstalk: agyis crosstalk {list,handoff,send}<br/>Horizontal succession & cross-project batons"]
    CD --> R3["Ring 3 — Local Fleet (3 Paired Physical Devices)<br/>fleet: agyis fleet {status,dispatch,fanout,handoff,quota,sync-git,keepawake,recover,route}<br/>ControlMaster SSH · auto visible/headless · WAL jobs.db"]
    CD --> R4["Ring 4 — Cloud Burst (Dual-Surface Remote Agents + /ultra)<br/>4A Native App/Mobile/Web (.agents/environment.json)<br/>4B Programmatic gemini-api (max_total_tokens) -> Local Gate 2 Harvest"]

    R2 -. "Shares D6-sanitized [CROSSTALK-V1] baton schema (zero-SSH core)" .-> R3
    R4 -. "Draft PR / tarball -> agyis fleet harvest -> Local Gate 2 & GPG Merge" .-> CD
```

### 0.1 The 4-Ring Routing Decision Matrix

| Ring | Scope & Boundary | Primary Primitives | Canonical CLI & Route Aliases | Safety & Handoff Contract |
| :---: | :--- | :--- | :--- | :--- |
| **Ring 1 — Inward** | Single session / workspace | `subagent_router_hook` Reasoning-Sandwich (`invoke_subagent` + `swarm{action:"add"}`), `workflow`, `run_workflow`, read-only MCP anti-loop allowances (+ `$0`-token `agyis code` & dual-load `agyis audit prefix` covering active plugin rules + self-repo) | `agyis cockpit route <A-L\|inward\|code\|prefix>`, `agyis agents prompt <role>`, `agyis subagents barrier` | Zero-Code-Thrash root pairing; explicit Turn-0 `[AGYIS-ROLE: <role>]`; mutating tokens inside readonly-prefixed MCP subtools rejected; `agyis_stage_transition_payload.json`; zero polling loops. |
| **Ring 2 — Workstation** | Single host, **100% strictly zero-SSH** | `crosstalk` (`ConversationService`, local SQLite FTS5) | `agyis cockpit route crosstalk`, `agyis crosstalk {list,search,inspect,handoff,send,archive}` | Strictly local host (`harness/crosstalk/` never imports SSH); dry-run default; D6 hop/cycle/secret/`.dirtyroom/` guards. |
| **Ring 3 — Local Fleet** | 3 paired physical devices over ControlMaster SSH | Flagship `/fleet` MCP (`fleet_init_session`, `fleet_add` with `node="auto"`/`task_type`/`nested_swarm`/`workspace="share"`, `fleet_post`, `fleet_read`, `fleet_status`, `fleet_plan`, `fleet_land` diff-aware Gate 2 AFF, `fleet_kill`), Fleet-of-Swarms nested `/swarm`, direct `PeerWakeupRelay`, live mid-turn CLI token streaming, bounded zero-post `waiting` auto-resume, `[blocker]`/`[need-human]` escalation (`~/.config/agyis/fleet.json`, WAL `~/.local/share/agyis/fleet/jobs.db`) | `agyis cockpit route fleet`, `agyis fleet {init,status,exec,dispatch,offload,send,fanout,wait,handoff,quota,sync-git,keepawake,recover,route,sidecar}` | `--mode auto` (`visible` for interactive/single-target & `[CROSSTALK-V1]` handoff so Mobile "All devices" alerts fire; `headless` for parallel `fanout` barriers); `fleet_land` diff-aware Gate 2 AFF; tiered quota gate (`<20%` downgrade, `<5%` block unless `--force`). |
| **Ring 4 — Cloud Burst** | Dual-Surface Antigravity Remote Agents + declarative `/ultra` offload | **4A** Native App/Mobile/Web (frontmatter-based 24 KiB `onboard --remote-agent` -> `.agents/environment.json`; headless read-only SQLite + CLI discovery via `agyis fleet cloud-status [--repo .] [--json]`) · **4B** Programmatic `gemini-api agent run --body` (`max_total_tokens`) · `/ultra` virtual targets in `fleet.json` | `agyis cockpit route cloud\|remote-agent\|harvest`, `agyis onboard --remote-agent`, `agyis fleet cloud-status [--repo .] [--json]`, `agyis fleet dispatch --cloud`, `agyis fleet harvest <pr\|job-id>` | **Hard Cleanroom Quarantine & Smuggling Gate** blocks tracked `.dirtyroom/`, `data/telemetry.db`, `.env*`, private keys, and `PSL-RE-001`; cloud never holds GPG keys or auto-merges; hardened local Gate 2 fleet harvest enforces tarball/patch security, diff-aware AFF, anti-synthetic checks, `audit certify`, and local GPG-signed merge (`git merge --no-ff -S`). |

### 0.2 Operational 4-Ring CLI Route Aliases (`agyis cockpit route <alias>`)
Beyond canonical Ring 1 workflow letters `A`–`L`, `agyis cockpit route` resolves operational 4-Ring and Zero-Token Efficiency Plane aliases (`--json` supported):
- `inward` (`ring1`): Ring 1 multi-agent dispatch, liveness, and barrier coalescing.
- `crosstalk` (`ring2`, `workstation`): Ring 2 strictly zero-SSH horizontal succession & cross-project batons.
- `fleet` (`ring3`, `local-fleet`): Ring 3 local 3-device SSH fleet orchestration (`fleet-ops` runbook).
- `cloud` (`ring4`, `ultra`), `remote-agent` (`4a`), `harvest` (`gate2`): Ring 4 Dual-Surface Cloud Remote Agent onboarding, programmatic burst dispatch, and local Gate 2 harvest.
- `code` (`index`, `symbol`), `prefix` (`kv`, `cache`): Ring 1 Zero-Token Efficiency Plane (`agyis code` SQLite+FTS5 index & `agyis audit prefix` / `agyis doctor --cache`).

---

## Pillar 1: Cockpit Zero-Code-Thrash Invariant

The Cockpit Flight Director is bound by an absolute prohibition against continuous code editing, in-line test debugging, and multi-line script execution in the root conversation window.

### 1.1 Forbidden Root Anti-Patterns
1. **Zero Code File Mutation (`PSL-INV-006`)**: The Flight Director must never call `edit_file` or `write_file` on product source files (`harness/**`, `src/**`, `lib/**`, `tests/**`). Direct code mutations are deterministically blocked by the PreToolUse `anti_drift_hook` for flight director roles.
2. **Zero Dense In-Line Debugging**: The Flight Director must never analyze 500-line compiler errors, test failure stack traces, or binary coredumps in the root context. Diagnostic analysis belongs exclusively in Tier 2 scratch scripts executed by `[AGYIS-ROLE: investigator]` (`TypeName="research"` or `"self"`).
3. **Zero Standalone Terminal Bash One-Liners (`PSL-INV-003`)**: Complex shell logic, multi-command pipelines, and sed/awk manipulations must never be executed via bash `-c` in root turns. Operational scripts must be written to `<appDataDir>/brain/<id>/scratch/` and executed as hermetic files.
4. **Zero Exploration Sweeps (`PSL-INV-004`)**: The Flight Director must never execute unbounded `run_command` (`find`/`rg`/`ls`) sweeps across the repository.

### 1.2 Dedicated Scope of the Root Cockpit
Root pairing context is preserved strictly for:
1. **High-Level Strategic Direction**: Milestone decomposition, requirements clarification, domain modeling, and user journey synthesis.
2. **Human-in-the-Loop Steering**: Reviewing architectural options with the human operator, evaluating trade-offs, and seeking explicit confirmation on irreversible operations.
3. **Subagent Ladder Dispatch & Governance (Built-In Role-Pinned Standard)**: Invoking specialized role pipelines via built-in `research` / `self` carrying Turn-0 `[AGYIS-ROLE: <role>]` headers (`planner`, `investigator`, `builder`, `reviewer`, `custodian`, `auditor`, `architect`, `coordinator` from `specialist-roles` / `agyis agents prompt`), monitoring milestone progress via reactive wakeups, auditing fleet efficiency with `agyis audit fleet-tokens`, and enforcing the Dual-Auditor Gate while eliminating `.agents/agents/*.md` sync drift and preserving `v2.34+`–`v2.43+` tool compatibility.
4. **Living Artifact Maintenance**: Updating `implementation_plan.md`, `project_ledger.md`, and `roadmap.md` (<50 lines retroactive compaction).

---

## Pillar 2: The 12 Canonical Autonomous Routing Workflows

When the operator presents an objective, defect, or architectural mandate, the Cockpit Flight Director classifies the request into one of the **12 Canonical Autonomous Routing Workflows** (Workflows A through L) and dispatches the appropriate subagent pipeline:

```mermaid
flowchart TD
    START["Operator Objective / Trigger"] --> CLASS{"Classify Signature"}

    CLASS -- "Bug / Regression" --> WA["Workflow A: [AGYIS-ROLE: investigator] (RCA First, research)"]
    CLASS -- "New Feature Milestone" --> WB["Workflow B: [AGYIS-ROLE: planner] (Plan First, research)"]
    CLASS -- "Single-Phase Task" --> WC["Workflow C: [AGYIS-ROLE: builder] (Direct Execution, self)"]
    CLASS -- "Cross-Module Overhaul" --> WD["Workflow D: [AGYIS-ROLE: architect] (Deep Hybrid, self)"]
    CLASS -- "Auditor QA Failure" --> WE["Workflow E: [AGYIS-ROLE: investigator] (Heisenbug, research)"]
    CLASS -- "Macro Build Break" --> WF["Workflow F: [AGYIS-ROLE: architect] -> investigator"]
    CLASS -- "Landscape Research" --> WG["Workflow G: [AGYIS-ROLE: coordinator] (Parallel Fan-out, self)"]
    CLASS -- "Cleanroom Spec Audit" --> WH["Workflow H: [AGYIS-ROLE: investigator] (Ledger Audit, research)"]
    CLASS -- "Branch Merge & Reconciliation" --> WI["Workflow I: [AGYIS-ROLE: architect] (Golden Worktree, self)"]
    CLASS -- "Out-of-Band Sign-Off" --> WJ["Workflow J: Dual-Auditor Council (HEAD Audit)"]
    CLASS -- "Issue & Epic Sync" --> WK["Workflow K: [AGYIS-ROLE: custodian] (gh CLI Governance, self)"]
    CLASS -- "Fuzzing & Hardening" --> WL["Workflow L: [AGYIS-ROLE: investigator] + builder"]

    WA --> COORD_PIPE["Subagent Assembly Pipeline"]
    WB --> COORD_PIPE
    WC --> COORD_PIPE
    WD --> COORD_PIPE
    WE --> COORD_PIPE
    WF --> COORD_PIPE
    WG --> COORD_PIPE
    WH --> COORD_PIPE
    WI --> COORD_PIPE
    WJ --> COORD_PIPE
    WK --> COORD_PIPE
    WL --> COORD_PIPE
```

### 2.1 The Master Routing Decision Matrix

| Workflow Profile & Signature | Starting Role (Built-In) | Pipeline Route | Critical Invariants & Tool Boundaries | Primary Deliverable Artifact | Escalation / Verification Criterion |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A. Bug Report / Test Regression / Silent Failure** | `[AGYIS-ROLE: investigator]` (`research`) | `Investigator` $\rightarrow$ `Planner` $\rightarrow$ `Builder` $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Strict Read-Only on Code**: Must author a deterministic reproduction script in scratch (`scratch/reproduce_*.py`) before writing any fix. | `rca_report.md` + `reproduce_bug.py` | Reproduction script must fail pre-fix and pass post-fix. |
| **B. New Feature / Multi-File Milestone** | `[AGYIS-ROLE: planner]` (`research`) | `Planner` $\rightarrow$ `Coordinator Lock-In` $\rightarrow$ `Builder` $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Zero Speculative Code**: Evaluates imports, architecture, and contracts without touching source code. Drafts interactive implementation plan. | `implementation_plan.md` | Explicit operator approval via `RequestFeedback: true`. |
| **C. Well-Defined Single-Phase Task** | `[AGYIS-ROLE: builder]` (`self`) | `Builder` $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Focused Implementer**: Single contiguous replacements (`edit_file`). Zero scope creep. Self-verifies locally. | In-flight diff + local test pass | Targeted unit tests pass exit 0 prior to Gate 1. |
| **D. Cross-Module Architectural Overhaul** | `[AGYIS-ROLE: architect]` (`self`) | `Architect` (delegates sub-parts) $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Deep Hybrid Orchestration**: Combines implementation with delegation to `[AGYIS-ROLE: planner]` (`research`) and `[AGYIS-ROLE: builder]` (`self`) to stay clear of the `70%/90%` scaled compaction runway (`512k`/`1M`). | Clean multi-module pull request / diff | Architectural fitness (`agyis audit aff`) and boundary invariants hold. |
| **E. Heisenbug during Auditor QA Gate** | `[AGYIS-ROLE: investigator]` (`research`) | `Auditor (FAIL)` $\rightarrow$ `Investigator (RCA)` $\rightarrow$ `Builder (Fix)` $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Anti-Bypass Invariant**: Under no circumstances may an Auditor failure bypass Reviewer re-review or Custodian commit gate after remediation. | `heisenbug_rca.md` | Full Cycle re-certification on committed HEAD. |
| **F. Obscure Regression during Macro Build** | `[AGYIS-ROLE: architect]` (`self`) | `Architect` $\rightarrow$ `Investigator (RCA)` $\rightarrow$ `Architect` $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Architect-to-Investigator Delegation**: Pause macro edits on unexpected test breaks and delegate RCA to `[AGYIS-ROLE: investigator]` (`research`) instead of guess-editing. | `scratch/reproduce_*.py` + `rca_report.md` | Isolated deterministic reproducer before resuming build. |
| **G. Multi-Track Parallel Research / Landscape Mapping** | `[AGYIS-ROLE: coordinator]` (`self`) | `Coordinator` $\rightarrow$ Fan-out parallel `[AGYIS-ROLE: planner]` / `[AGYIS-ROLE: investigator]` (`research`) $\rightarrow$ `Coordinator Synthesis` | **Context Preservation (ADR-025)**: Independent research tracks run in parallel contexts without cross-contamination. Results chiseled into markdown. | `research_synthesis.md` / `track_*.md` | Reactive wakeup barrier join across all research tracks. |
| **H. Cleanroom Specification Audit & Gap Ledger** | `[AGYIS-ROLE: investigator]` (`research`) | `Investigator` (Cleanroom Auditor) $\rightarrow$ `Coordinator` $\rightarrow$ `Builder` / `Swarm` | **Zero Production Mutation**: Evaluates baseline revision line-by-line against formal ACs. Documents gaps in `COMPLETION_LEDGER.md`. | `COMPLETION_LEDGER.md` | `agyis verify --spec` and cleanroom obligation checks pass. |
| **I. Cross-Branch Golden Merge & Reconciliation** | `[AGYIS-ROLE: architect]` (`self`) | `Architect` (Synthesizer) $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Hermetic Worktree Isolation**: Reconciles divergent branches in a dedicated worktree and runs the cross-test matrix. | Clean unified commit on target branch | Zero merge regressions across full test matrix. |
| **J. Out-of-Band Victory Certification Council** | `[AGYIS-ROLE: auditor]` + `[AGYIS-ROLE: reviewer]` (`self`) | `Auditor` (Hermetic Benchmarks) + `Reviewer` (8 Invariants) $\rightarrow$ Dual Sign-Off | **Dual-Auditor Gate (`PSL-INV-006`)**: Independent auditors evaluate a clean committed revision on HEAD; never trust self-certification. | `victory_audit_report.md` | Signed dual verdict (`agyis audit certify` / Gate 2). |
| **K. Milestone Governance & GitHub Issue Curation** | `[AGYIS-ROLE: custodian]` (`self`) | `Flight Director` / `Coordinator` $\rightarrow$ `Custodian` (Issue Formulation & Epic Sync via `gh` CLI) | **Zero Repository Document Pollution (AC5)**: Strictly zero scratch or progress notes in git tree; deterministic `gh` CLI sync. | GitHub Issues + Parent Epic Comment | `gh issue view` confirms tracked deliverables cleanly closed. |
| **L. Adversarial Fuzzing & Stress Hardening Battery** | `[AGYIS-ROLE: builder]` / `[AGYIS-ROLE: investigator]` | `Investigator` (Fuzzing Vectors) $\rightarrow$ `Builder` (Adversarial Tests) $\rightarrow$ `Reviewer` $\rightarrow$ `Custodian` $\rightarrow$ `Auditor` | **Zero Error Swallowing & Sub-Second SLA**: Concurrency lock timeouts ($\le 0.5$s), corrupted inputs, and binary stream bursts execute hermetically in $<1.0$s. | `tests/test_*_adversarial.py` | Fail-open invariants proven under adversarial harness tests. |

---

## Pillar 3: Dual-Plane Communication Contract

Communication in Track C is partitioned into two orthogonal, non-interfering planes: the **Human-in-the-Loop Operator Channel (Plane 1)** and the **Machine/Agent Communication Channel (Plane 2)**.

```mermaid
flowchart LR
    subgraph Plane1["Plane 1: Human-in-the-Loop Operator Channel"]
        USER["Human Software Architect"] <-->|"Conversational Markdown, Tables, Mermaid, Plans"| FD["Cockpit Flight Director"]
    end

    subgraph Plane2["Plane 2: Machine/Agent Private Channel"]
        FD <-->|"send_message(Recipient, agyis_stage_transition_payload.json)"| COORD["[AGYIS-ROLE: coordinator]"]
        COORD <-->|"Typed Stage Payloads & Defect Ledgers"| WORKERS["Built-In Role-Pinned Workers<br/>(Investigator, Planner, Builder, Hammer, Custodian, Auditor)"]
    end
```

### 3.1 Plane 1: Human-in-the-Loop Operator Channel
1. **Concise Presentation**: The Flight Director communicates with the operator using clean markdown, structured comparison tables, and Mermaid flowcharts. Dense code dumps and raw terminal logs are strictly prohibited.
2. **Artifact-First Proposals (PSL-INV-005 & ADR-012)**: Architectural proposals, milestone decompositions, and multi-file modifications must never be proposed as raw conversational chat text. They must immediately crystallize into an interactive `implementation_plan.md` artifact.
3. **Dynamic Sliding Aperture**:
   - **High Resolution**: Immediate active milestone (exact file declarations, unit tests, verification commands).
   - **Medium Resolution**: Near-future milestones (macro architectural boundaries; zero speculative code).
   - **Low Resolution**: Far-future vision and long-term roadmap.
4. **Proactive Confirmation Gates (PSL-INV-005)**: The Flight Director must halt and request explicit operator confirmation before executing irreversible or destructive operations:
   - Git branch resets (`git reset --hard`), force pushes, or branch deletions.
   - Deletion of non-temporary workspace files.
   - Host service reboots or container system prunes.
5. **Anti-Thrashing Rule (`PSL-INV-005`)**: If any tool invocation, build step, or command fails twice consecutively, the Flight Director must stop immediately, state the error concisely, and present concrete options to the operator.

### 3.2 Plane 2: Machine/Agent Communication Channel
1. **The Subagent Privacy Invariant**: Text generated outside `send_message` by a subagent (or `post_message` in native `/swarm`) is **never** relayed to the parent orchestrator's context. Subagents must transmit all findings, test results, diff summaries, and handoffs via `send_message` / `post_message`.
2. **The Cockpit Demarcation Invariant**: The Cockpit Flight Director is the sole agent authorized to address the human operator in raw chat turns. Subagents (`[AGYIS-ROLE: builder]`, `[AGYIS-ROLE: reviewer]`, `[AGYIS-ROLE: auditor]`) must never break encapsulation to query the user directly via `send_message`; questions route upward through the coordinator.
3. **Strict Reactive Wait Invariant (`PSL-INV-004` & `ADR-032`)**:
   - When the Flight Director or Coordinator dispatches an asynchronous background task (`run_command` with large `WaitMsBeforeAsync`), subagent invocation (`invoke_subagent`), native swarm (`swarm` + `swarm_wait`), or timer (`schedule`), it must emit a single concise progress notification to the operator and **IMMEDIATELY STOP CALLING TOOLS** (or call `swarm_wait`).
   - **Zero Polling Loops**: Calling `manage_task(Action='status')`, `swarm(action='status')` loops, or running `tail -f`, `cat`, `grep`, or `read_file` on `.system_generated/tasks/*.log` in consecutive turns is **STRICTLY PROHIBITED**.
   - Resumption is reactive: the Antigravity platform automatically wakes the agent when the task terminates or when a subagent calls `send_message` / `post_message`.

### 3.3 Typed Stage Transition Payload (`agyis_stage_transition_payload.json`)

All stage handoffs along the subagent ladder must conform to the following formal JSON schema:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "AgyisStageTransitionPayload",
  "type": "object",
  "required": [
    "protocol_version",
    "task_id",
    "phase",
    "stage",
    "status",
    "sender_role",
    "next_recommended_stage",
    "git_commit_hash",
    "diff_summary",
    "verification",
    "artifacts"
  ],
  "properties": {
    "protocol_version": { "type": "string", "enum": ["2026.1"] },
    "task_id": { "type": "string", "description": "Unique identifier (e.g. ISSUE-83, TASK-P6.1)" },
    "phase": { "type": "string", "description": "Current phase (e.g. Phase 6: Cockpit Director Living Contract)" },
    "stage": {
      "type": "string",
      "enum": ["INVESTIGATION", "PLANNING", "EXECUTION", "CODE_REVIEW", "GIT_CUSTODY", "QA_AUDIT", "PROMOTION"]
    },
    "status": {
      "type": "string",
      "enum": ["PASS", "REJECT", "FAIL", "BLOCKED", "COMPLETE"]
    },
    "sender_role": {
      "type": "string",
      "description": "Canonical role name; `agyis_*` values are retained solely as backward-compat legacy identifiers.",
      "enum": [
        "coordinator", "planner", "investigator",
        "builder", "reviewer", "custodian",
        "auditor", "architect", "swarm_orchestrator",
        "cockpit_director",
        "agyis_coordinator", "agyis_planner", "agyis_investigator",
        "agyis_builder", "agyis_reviewer", "agyis_custodian",
        "agyis_auditor", "agyis_architect"
      ]
    },
    "next_recommended_stage": {
      "type": "string",
      "enum": ["INVESTIGATION", "PLANNING", "EXECUTION", "CODE_REVIEW", "GIT_CUSTODY", "QA_AUDIT", "PROMOTION", "HALT_OPERATOR_INTERVENTION"]
    },
    "git_commit_hash": { "type": "string" },
    "diff_summary": {
      "type": "object",
      "required": ["modified_files", "added_lines", "deleted_lines", "contiguous_chunks_count"],
      "properties": {
        "modified_files": { "type": "array", "items": { "type": "string" } },
        "added_lines": { "type": "integer", "minimum": 0 },
        "deleted_lines": { "type": "integer", "minimum": 0 },
        "contiguous_chunks_count": { "type": "integer", "minimum": 0 }
      }
    },
    "verification": {
      "type": "object",
      "required": ["command", "exit_code", "total_tests", "passed_tests", "failed_tests", "benchmark_latency_s"],
      "properties": {
        "command": { "type": "string" },
        "exit_code": { "type": "integer" },
        "total_tests": { "type": "integer", "minimum": 0 },
        "passed_tests": { "type": "integer", "minimum": 0 },
        "failed_tests": { "type": "integer", "minimum": 0 },
        "benchmark_latency_s": { "type": "number", "minimum": 0.0 }
      }
    },
    "artifacts": {
      "type": "object",
      "required": ["plan_path", "reproduction_script", "report_path"],
      "properties": {
        "plan_path": { "type": ["string", "null"] },
        "reproduction_script": { "type": ["string", "null"] },
        "report_path": { "type": ["string", "null"] }
      }
    },
    "defect_ledger": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["defect_id", "file_path", "line_range", "violated_rule", "description", "remediation"],
        "properties": {
          "defect_id": { "type": "string" },
          "file_path": { "type": "string" },
          "line_range": { "type": "string" },
          "violated_rule": { "type": "string" },
          "description": { "type": "string" },
          "remediation": { "type": "string" }
        }
      }
    }
  }
}
```

---

## Pillar 4: Compaction Lifecycle & Native Succession Protocol (ADR-031A / Issue #77)

Context compaction is an inevitable reality in long-horizon engineering campaigns. Rather than treating compaction as an unpredictable amnesic trauma, Track C codifies a deterministic **Compaction Lifecycle & Native Succession Protocol**.

```mermaid
stateDiagram-v2
    [*] --> HealthyZone: Session Initialized
    HealthyZone --> AmberZone: Tokens >= 70% window or >= scaled checkpoint steps (80/160/320)
    AmberZone --> CompactionImminent: Tokens >= 90% window / Spawns >= 16
    CompactionImminent --> CheckpointAssembly: PreInvocation Injects nested systemMessage
    CheckpointAssembly --> CognitiveCompression: Lock-Free compaction_checkpoint.py (<30ms)
    CognitiveCompression --> CheckpointStep: Platform Model Summary (<summary>...</summary>)
    CheckpointStep --> SuccessorWakeup: Platform Injects Resumption Banner (# Resuming...)
    SuccessorWakeup --> HealthyZone: Autonomous Verification & Task Resumption
```

### 4.1 Context Proximity Thresholds (`ADR-033`, `ADR-035`, `PSL-INV-004`)
Scaled proportionally across `256k`, **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`) `512k`**, and **`1M`** context windows alongside `get_scaled_step_horizon()` (`256k -> 80`, `512k -> 160`, `1M -> 320`):
1. **🟢 Healthy Zone (<70% scaled window and below `80`/`160`/`320` scaled checkpoint steps; `<358k` on `512k`, `<180k` on `256k`)**:
   - Normal autonomous operations.
   - Standard milestone decomposition and subagent dispatches.
   - Regular aperture updates in `project_ledger.md`.
2. **🟡 Amber Zone (~70% – 89.9% scaled window or `>=80`/`160`/`320` scaled active-checkpoint steps; `358k–460k` on `512k`, `180k–230k` on `256k`)**:
   - Pre-compaction awareness mode.
   - The Flight Director must avoid launching sprawling, multi-file refactoring milestones.
   - Complete active stages; instruct the Reviewer and Custodian to commit in-flight diffs to git on HEAD.
3. **🔴 Compaction Imminent (>=90% scaled window or Spawns >= 16; `>=460k` on `512k`, `>=230k` on `256k`)**:
   - `pre_invocation_hook.py` detects token proximity via read-only SQLite protobuf accounting (`input + cacheRead`) and injects a nested **`systemMessage`** (`{"systemMessage": {"systemMessage": "...", "metadata": {}}}`) **Compaction Imminent Advisory**.
   - Mandatory materialization of working memory: the Flight Director or Coordinator executes `agyis checkpoint prep --note "..."` (`harness/trajectory/compaction_checkpoint.py`) to assemble `.agents/artifacts/compaction_checkpoint_latest.md`, CID-scoped `.agents/artifacts/checkpoints/<conv_id>.md`, and atomic `.wakeup_<cid>.json` (`preserve_active_subagents: true`, capturing live delegates with zero `/pause`).
   - The Flight Director prompts the operator for `/compact` or initiates clean horizontal succession via `/crosstalk` (`agyis crosstalk handoff --new` — or operator-authorized `agyis crosstalk handoff --reset-custody` for a fresh wave preserving audit lineage), or dispatches a built-in child (`invoke_subagent` with `TypeName="self"`, `Workspace="inherit"`, and Turn-0 `[AGYIS-ROLE: coordinator]`, or `run_workflow(type_name="self")`, or `swarm` `fork`; never dispatch custom `.md` agents).

### 4.2 Compaction Mechanics in the Antigravity Engine
Reverse engineering of the compiled binary (`/usr/bin/agy` `v1.6.4` and `/opt/Antigravity/resources/bin/language_server`, `v2.43+` / `v2.34+` compat) confirmed that compaction operates as a two-phase pipeline:

1. **Phase 1: Model Cognitive Compression (Zero Tool Calls)**:
   - The language server executes `CheckpointHandler` using `CHECKPOINT_STRATEGY_SAME_MODEL`.
   - The model is prompted with a structured 6-part schema:
     1. Task Overview (core requests, constraints).
     2. Progress (completed files, tool outputs, artifacts).
     3. Key Findings (decisions made, errors resolved, **abandoned approaches**).
     4. Active Context (working hypotheses, active sessions).
     5. Next Steps (prioritized next actions, blockers).
     6. Commitments & Constraints (explicit promises, styling rules).
   - The model emits a dense summary wrapped in `<summary>...</summary>`. **No tool calls are executed during this phase.**
2. **Phase 2: Platform Checkpoint Generation (`CortexStepCheckpoint`)**:
   - The platform serializes the summary, diff metadata, and artifact hashes into a synthetic checkpoint step (`CHECKPOINT_STEP_TYPE = 23` in live SQLite `~/.gemini/antigravity/conversations/<id>.db`; legacy `step_type = 4` in earlier captures).
   - The platform injects the resumption banner:
     `# Resuming from a compaction... <CONTEXT_SUMMARY>...</CONTEXT_SUMMARY>`.

### 4.3 Lock-Free Pre-Compaction Checkpoint Prep & Wake-Up Assembly (`harness/trajectory/compaction_checkpoint.py`)
To prevent data loss without pausing active delegates, the Flight Director materializes ground truth in `<60ms` latency via `agyis checkpoint prep --note "..."` (or `agyis checkpoint generate`):
- **Git State**: Branch, short HEAD commit, clean/dirty porcelain status, diff stat.
- **Subagent Liveness**: Active conversation IDs, step counts, token counts, and health zones (`HEALTHY`, `AMBER`, `RED_ALERT`), preserved live in `.wakeup_<cid>.json` (`preserve_active_subagents: true`) without requiring `/pause`.
- **Artifact Catalog**: Active plans, reports, and ledgers in `.agents/artifacts/` with sizes and links.
- **Plan Status & Fleet ROI**: Total tasks, completed tasks, in-progress phase, immediate next actionable step, and optional Fleet Token-ROI metrics (`agyis audit fleet-tokens` / `agyis summarize --tokens`).
- Writes `.agents/artifacts/compaction_checkpoint_<ts>.md`, `.agents/artifacts/compaction_checkpoint_latest.md`, CID-scoped `.agents/artifacts/checkpoints/<cid>.md`, and atomic `.wakeup_<cid>.json` consumed one-shot on the next post-compaction `PreInvocation` / `SessionStart`.

### 4.4 Autonomous Post-Compaction Continuation Directive
When waking up in a compacted session or successor context, the agent is bound by the **Zero Operator Prompting Rule**:
- **FORBIDDEN**: Asking the operator *"What was I doing?"*, *"Can you remind me of our goal?"*, or *"Should I proceed?"*.
- **MANDATORY WAKE-UP CHECKLIST**:
  1. [ ] Run `git status` and `git diff --stat` to verify in-flight modifications survived intact.
  2. [ ] Read `.agents/artifacts/compaction_checkpoint_latest.md` and `implementation_plan.md`.
  3. [ ] Run `./agyis test` (or `python3 -m harness.cli test`) to assert baseline verification health.
  4. [ ] Autonomously resume execution of the current pending phase!

### 4.5 Native Platform Orchestration Alignment (`/plan`, `/boost`, `/teamwork-preview`)
Agyis Flight Direction harmonizes deterministic Agyis Subagent Ladders with Antigravity's native orchestration engines (ADR-031A; full archival reverse-engineering specification frozen at `0069329:docs/archive/official-specs/antigravity-boost-and-plan.md` — indexed in [`docs/archive/README.md#official-specs`](../archive/README.md#official-specs)):

1. **`/plan` Modal Discipline & `check_plan_mode_lock` (`anti_drift_hook.py`)**:
   - Interactive mode cycles `default -> accept-edits -> plan` (`Shift+Tab`) and supports command stacking (e.g. `/plan /grill-me <task>`).
   - Enforces a two-artifact loop (`implementation_plan.md` with `RequestFeedback: true` halting the turn for Proceed/Reject approval, followed by `walkthrough.md`).
   - While in plan mode, `anti_drift_hook.py` deterministically denies production code writes (`Agyis Native Plan-Mode Lock (ADR-031A)`) while keeping planning artifacts and `scratch/` writable.
2. **`/boost` (`owl`) Deep Reasoning & Anti-Anchoring Invariant**:
   - Routed internally through `owl` (`DeepCoder` / `DeepInvestigator` Coordinator, L0 Worker, and Improvement Worker) and gated by `AdminControls.FeatureControls.MultiagentControls.boost_command_disabled`.
   - Enforces strict **Anti-Anchoring Prompt Ordering**: `ImprovementWorkerAgent` validates presence of `<original_task>` and `<prior_attempt>`, formulating independent requirements from `<original_task>` **before** reading `<prior_attempt>` or the diff, then executes an adversarial break phase.
   - Mapped into `harness/subagents/spec.py` via the `adversarial_verifier` capability bundle (`read: true`, `write: true`, `execute: true`, `subagents: false`) for property generators and stress oracles.
3. **`/teamwork-preview` 4 Execution Topologies & `>=16`-Spawn Succession**:
   - **Pattern A (`SWE Light`)**: Non-decomposed full-prompt sequential refinement (`Implementer -> >=3 Reviewers -> Victory Auditor`) governed by an open-issues ledger (`progress.md`).
   - **Pattern B (`DAG Pipeline + Swarm`)**: Stage DAG with asynchronous stigmergic workers writing `.swarm_blackboard_<stage>_<task>.md` (`Build`, `Artifact`, and `Message` modes) via a dedicated Blackboard Updater.
   - **Pattern C (`Colosseum`)**: `[32, 16, 8, 5, 1]` tournament reduction funnel paired with adversarial `teamwork_preview_falser` audits and `{project_dir}/knowledge/` curators.
   - **Pattern D (`Document Review` / RSA)**: Recursive Self-Aggregation partitioning manuscripts into `3–8` areas (`ANALYSIS_PARTITION.md`) with `[4, 2, 1]` per-segment review trees.
   - **Succession Protocol**: Upon reaching `>= 16` spawns or context proximity, the native orchestrator writes `handoff.md`, `BRIEFING.md`, and `progress.md` before cleanly transferring parent pointers to a successor instance (`Workspace="inherit"`).

### 4.6 Antigravity `v2.43+` Cockpit & Live Telemetry Surfaces
- **Native Swarm Pane & Multi-Hour Swarm Baseline (`v2.40.0`–`v2.43+`)**: Antigravity `v2.40.0+` introduces the dedicated `swarm_pane` UI and `swarm{action: "model"}` so waiting workers (or the coordinator) can switch models on capacity/quota pressure while keeping their full conversation state intact — never `kill` and respawn a worker solely to change models. Certified on `v2.43+` (`agy v1.6.4`), incorporating the `2.41.2` mid-session `"Authentication expired"` recovery fix, `2.41.0–2.41.1` DB/restart fixes (including `.system_generated/swarm/members.json` state tracking), and `step_type=15` model-invocation step counting.
- **Dual-Mode Trajectory HUD (`agyis gui` & `agyis gui --mcp`)**:
  - **Localhost Trajectory Playback Server (`agyis gui`, Always ON)**: Serves the standalone localhost `:40624` playback server (`harness/gui/server.py`) to stream live token gauges, checkpoints, and subagent trees across all release channels. Electron CDP WebSocket DOM injection was removed in `v2.1.0`.
  - **Stdio MCP App Sidebar Preview (`agyis gui --mcp`)**: Hosts `ui://agyis/hud.html` (`harness/gui/mcp_app.py`) directly inside Antigravity `v2.40.0+`; graduated **GA default-ON** (`default_ga=True`, `stage="ga"`) via runtime feature flag `interactive_cockpit_mcp` (`agyis flags disable interactive_cockpit_mcp` to opt out).
- **Fleet Token-ROI & Custody Wave Control**: Run `agyis audit fleet-tokens` (or `agyis summarize --tokens`) to inspect root+subagent cache-hit rates and cold reprefills across a campaign, and use operator-authorized `agyis crosstalk handoff --reset-custody` when starting a fresh multi-hop custody wave while preserving full audit lineage.

---

## Pillar 5: 3-Tier Storage Hierarchy & Zero Repo Document Pollution (AC5)

To guarantee that git history represents strictly deployable production assets while providing durable storage for architecture plans and ephemeral sandboxes for reproduction scripts, Track C enforces a strict **3-Tier Storage Hierarchy**:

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
        G1["harness/* (Distributable plugin, hooks, CLI)"]
        G2["tests/* (Automated unit and contract test suites)"]
        G3["docs/* (Cleanroom specs, public documentation, ADRs)"]
    end

    Tier2 -.->|"Filtered out by Custodian & .gitignore"| Tier3
    Tier1 -.->|"Referenced via links; never committed as code debris"| Tier3
```

### 5.1 The 3-Tier Storage Matrix

| Dimension | Tier 1: Living Artifacts | Tier 2: Scratch Directory | Tier 3: Git Working Tree |
| :--- | :--- | :--- | :--- |
| **Physical Paths** | `.agents/artifacts/`<br>`<appDataDir>/brain/<id>/` | `<appDataDir>/brain/<id>/scratch/`<br>`scratch/` | `harness/`, `tests/`, `docs/`, `pipeline/` |
| **Persistence** | Durable across compaction, session resets, and agent lifecycles. | Ephemeral to the active mission or bug investigation. | Versioned permanently in git commit history. |
| **Typical Contents** | `implementation_plan.md`, `rca_report.md`, `project_ledger.md`. | `reproduce_issue.py`, `fuzz_payload.bin`, `trace.log`. | Production Python modules, unit test files, docs. |
| **Git Commit Rule** | Read-only reference or versioned documentation. | **STRICTLY FORBIDDEN IN GIT COMMITS**. | The only files staged by `[AGYIS-ROLE: custodian]`. |
| **Tool Access** | `write_file`, `edit_file`, `read_file`. | `write_file`, `run_command` (Python/bash runner). | `edit_file` (surgical), `read_file`. |
| **Anti-Drift Guard** | Exempt from plan matching restrictions. | Exempt from plan matching restrictions. | Strictly checked against `implementation_plan.md`. |

### 5.2 Acceptance Criterion 5 (AC5): Zero Repository Document Pollution
> **AC5 Mandate**: The git repository working tree and commit log must remain 100% free of temporary progress notes, ephemeral reproduction scripts, scratch markers, WIP scratchpads, or conversational compaction summaries.

#### Mechanical Enforcement Rules:
1. **The Custodian Staging Filter**: `[AGYIS-ROLE: custodian]` must run `git status --porcelain` prior to staging. Any path matching `scratch/*`, `tmp/*`, `*.tmp`, `*.log`, `*.db`, or non-whitelisted markdown progress markers is rejected. Blind `git add .` or `git add -A` is a blocking violation of the Custodian invariant.
2. **Anti-Drift File Boundary**: The `anti_drift_hook` deterministically blocks writes to undeclared code files while permitting edits to Tier 1 and Tier 2 paths. This guides models to place experimental code strictly into `scratch/`.
3. **Spec-Dirty vs. Code-Dirty Segregation**: Modifying an artifact or specification in Tier 1 marks `spec_dirty = True` in verification state, which requires specification or schema verification, but does NOT trigger synthetic unit test obligations on non-existent code.

---

## Pillar 6: Operational Flight Checklists & Emergency Escalation Runbook

### 6.1 Flight Director Golden Path Pairing Checklist

```markdown
### Flight Director Pairing Sequence

1. [ ] **Session Initialization & Baseline Audit**:
   - Check current git status (`git status --short`).
   - Check test suite baseline (`python3 -m harness.cli test`). Confirm exit code 0.
   - Inspect active token consumption (<70% scaled healthy zone; below `80`/`160`/`320` scaled checkpoint steps).

2. [ ] **Requirements Crystallization & Classification**:
   - Listen to operator objective.
   - Classify into one of the 12 Canonical Autonomous Routing Workflows (Workflows A–L).
   - If bug or regression -> Route to built-in `research` with `[AGYIS-ROLE: investigator]` for scratch reproduction script.
   - If new feature or multi-file milestone -> Route to built-in `research` with `[AGYIS-ROLE: planner]` for `implementation_plan.md`.

3. [ ] **Plan Lock-In & Operator Confirmation**:
   - Author interactive `implementation_plan.md` artifact (`RequestFeedback: true`).
   - Confirm target file declarations (`[MODIFY]`, `[NEW]`, `[DELETE]`).
   - Await explicit operator confirmation ("Proceed" / "Approved").

4. [ ] **Subagent Ladder Dispatch & Reactive Wait (Built-In Role-Pinned Dispatch)**:
   - Dispatch built-in `research` / `self` carrying Turn-0 `[AGYIS-ROLE: <role>]` (`invoke_subagent`).
   - Emit a concise progress notification to the operator.
   - STOP CALLING TOOLS. Await reactive wakeup. Zero polling loops!

5. [ ] **Dual-Auditor Gate Enforcement**:
   - Verify that Stage 3 Hammer (`[AGYIS-ROLE: reviewer]`, `self`) reviewed the diff against **Codex v2** (`PSL-INV-001`–`PSL-INV-008`, plus `PSL-RE-001` for RE) with verdict `PASS`.
   - Verify that Stage 4 Custodian (`[AGYIS-ROLE: custodian]`, `self`) verified DRY deduplication and committed atomically on HEAD.
   - Verify that Stage 5 Victory Auditor (`[AGYIS-ROLE: auditor]`, `self`) executed `./agyis test` on HEAD with exit code 0 (hermetic project suite across all `tests/test_*.py` test modules; unit/component benchmarks `<1.0s`).

6. [ ] **Milestone Promotion & Horizon Compaction**:
   - Update `project_ledger.md` (<50 lines compaction).
   - Update roadmap checkboxes.
   - Present concise completion summary to operator with clickable diff links.
```

### 6.2 Emergency Escalation Matrix

| Trigger Event | Diagnostic Indicator | Immediate Flight Director Action | Escalation Channel |
| :--- | :--- | :--- | :--- |
| **Command Failure Thrash** | Same command fails $\ge 2$ times | Halt execution immediately. Emit concise error diagnosis. Present 2–3 concrete remediation options. | Operator Chat Turn (Plane 1) |
| **Destructive Command Gate** | File deletion, branch force-push, node restart | Block command. Present explicit confirmation prompt with blast radius description. | Operator Confirmation Gate |
| **Context Cliff Alarm** | Tokens `>=90%` scaled window (`>=460k`/`512k`, `>=230k`/`256k`) or Spawns `>= 16` | Execute `agyis checkpoint prep --note "..."` (atomic `.wakeup_<cid>.json` + markdown checkpoint). Prompt operator for `/compact` or `/crosstalk`. | PreInvocation `systemMessage` & Chat |
| **Subagent Red Alert** | Subagent fill `>=80%` scaled window or `>=80`/`160`/`320` scaled checkpoint steps | Retire/rotate subagent. Spawn fresh successor with compacted task payload. | Private Inter-Agent (Plane 2) |
| **Hardware Mesh Offline** | SSH ControlMaster socket timeout | Revert from remote swarm to local hermetic worktree. Log mesh alert. | Operator Chat Turn (Plane 1) |

---

## Pillar 7: Verification & Living Contract Invariants Summary

To ensure this document remains the authoritative source of truth, all Agyis harness agents, hooks, and subagent ladders are bound by the following inviolable principles:

1. **Sub-Second Component Benchmark Invariant (`PSL-INV-001` & `ADR-015`)**:
   - Individual unit test modules and hook runners must execute within sub-second benchmark latency (<1.0s, typically <0.20s), while the complete macro suite (`agyis test`) runs hermetically across all `tests/test_*.py` + `tests/e2e/test_*.py` modules. Verification must be fast, hermetic, and panic-free.
2. **Surgical Contiguous Edits Invariant (`PSL-INV-003`)**:
   - All code edits must be executed via single contiguous block replacements (`edit_file`). Whole-file overwriting is strictly prohibited.
3. **Strict Reactive Wait Invariant (`PSL-INV-004` & `ADR-032`)**:
   - Polling loops on background tasks or subagent logs are banned. Stop tool execution after dispatch and await platform reactive wakeup (`swarm_wait` or turn return).
4. **Artifact-First Planning Invariant (`PSL-INV-005` & `ADR-012`)**:
   - No multi-file or architectural changes may be executed without an approved `implementation_plan.md` artifact.
5. **Zero Repository Document Pollution (AC5)**:
   - Git trees and commits must remain 100% free of scratch scripts, temporary notes, or compaction dumps.
6. **Dual-Auditor Gate (`PSL-INV-006`)**:
   - Independent Stage 3 Hammer review and Stage 5 Victory Auditor certification (`author != verifier`) are mandatory before any milestone is promoted.

---
<!-- End of Document PSL-SPEC-2026-COCKPIT-DIRECTOR-001 -->
