---
name: subagent-router
description: Dynamic multi-agent SWE routing across 12 workflows, 6-stage quality gates, 4 execution modes, and multi-node swarm PR ingestion.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.0
metadata:
  author: "Purrfect Software Limited"
  version: "2.0.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Subagent Router: Dynamic Multi-Agent SWE Execution Protocol

Routes engineering milestones through **`9` role playbooks** (`specialist-roles`, dispatched on built-in `research` / `self` / `run_workflow` / `/crosstalk` with Turn-0 `[AGYIS-ROLE: <role>]` pinning and `Workspace: "share"` for concurrent writers) across **12 canonical workflows** and **4 execution modes**. Engaged downstream by `cockpit-director` (`agyis_stage_transition_payload.json`) or directly via `/subagent-router` / `agyis cockpit route <alias>`.

## Table of Contents
1. [12 Canonical Workflows and 6-Stage Pipeline](#1-12-canonical-workflows-and-6-stage-pipeline)
2. [The 4 Multi-Agent Execution Modes](#2-the-4-multi-agent-execution-modes)
3. [State Machine Invariants and Swarm PR Ingestion](#3-state-machine-invariants-and-swarm-pr-ingestion)
4. [CLI Routing, Liveness, and Tiered Native UX](#4-cli-routing-liveness-and-tiered-native-ux)

## 1. 12 Canonical Workflows and 6-Stage Pipeline

Full visual topology and decision matrix: [Workflow Routing Table](references/workflow-routing-table.md). Visual formulas: [Pipeline Lifecycle Diagrams](references/pipeline-lifecycle.md).

| Workflow | Route Signature |
| :--- | :--- |
| **A (Bugfix / Regression)** / **L (Fuzzing)** | `Investigator -> [Planner] -> Builder -> Reviewer -> Custodian -> Auditor` |
| **B (New Feature)** / **C (Single Phase)** | `[Planner -> Coordinator] -> Builder -> Reviewer -> Custodian -> Auditor` |
| **D (Arch Overhaul)** / **F (Macro Reg)** / **I (Merge)** | `Architect [-> Investigator -> Architect] -> Reviewer -> Custodian -> Auditor` |
| **E (QA Heisenbug)** / **J (Victory Council)** | `Auditor FAIL -> Investigator -> Builder -> Reviewer -> Custodian -> Auditor` / `Auditor + Reviewer` |
| **G (Parallel Research)** / **H (Cleanroom)** / **K (Issues)** | `Coordinator -> Parallel Fan-Out` / `Investigator -> Coordinator -> Builder` / `Coordinator -> Custodian` |

### The 6-Stage Pipeline
1. **Stage 1 — Planning (`coordinator`/`planner`)**: Synthesize `implementation_plan.md` and lock operator approval.
2. **Stage 2 — Surgical Execution (`builder`/`architect`, `Workspace: "share"`)**: Contiguous `edit_file` edits + sub-second component tests.
3. **Stage 3 — Code Review (`reviewer`, Adversarial Reviewer)**: Diff audit vs `PSL-INV-001`–`008` (`drift_guards.py` blocks edits); emits PASS or Defect Ledger.
4. **Stage 4 — Macro Audit & Commit Gate (`custodian`)**: 4-Pillar Gate (DRY, `agyis audit aff`, asset decoupling, git porcelain); commits plan targets on `HEAD`.
5. **Stage 5 — Hermetic QA (`auditor`)**: Certifies committed `HEAD` via native test suite (`agyis test`) + `<1.0s` benchmarks.
6. **Stage 6 — Phase Archival (`cockpit-director`/`coordinator`)**: Archive phase report, update `project_ledger.md`, retire delegates.

## 2. The 4 Multi-Agent Execution Modes

1. **`LADDER`** — Sequential quality gates (`Builder -> Reviewer -> Custodian -> Auditor`) isolating author from verifier.
2. **`PARALLEL_FANOUT`** — Coordinator dispatches parallel read-only `research` / `self` (`planner` / `investigator`) sweeps and synthesizes findings.
3. **`TEAMWORK_DAG`** — Native `/teamwork` task DAG with isolated `.agents/teamwork/<agent>/` worktrees and `progress.md` heartbeats.
4. **`BOOST_TOURNAMENT`** — Native `/boost` competitive synthesis pairing DeepCoder and DeepInvestigator.

## 3. State Machine Invariants and Swarm PR Ingestion

- **Anti-Bypass Invariant**: `Auditor FAIL -> Builder (Remedy) -> Reviewer (Adversarial) -> Custodian (Commit Gate) -> Auditor (QA)` — remedies NEVER bypass Reviewer or Custodian; Custodian rejections likewise re-traverse Builder -> Reviewer -> Custodian.
- **Zero Coordinator Remediation**: `[AGYIS-ROLE: coordinator]` and `[AGYIS-ROLE: custodian]` never mutate product code (`drift_guards.py` blocks direct writes).
- **Swarm PR vs Multi-Host Fleet Landing**: For Ring 1 `/swarm` / contributor branch PRs (`gh pr list`, `gh pr diff`), use [Swarm PR Ingestion](references/swarm-pr-ingestion.md). For Ring 3 multi-host `/fleet` or Ring 4 cloud outputs, use `fleet_land` / `agyis fleet harvest` (local Gate 2 + GPG merge on the coordinator host).
- **Cache-TTL, Verification Choreography & `v2.43+` Swarm Alignment**: Reuse warm reviewers `<4 min` idle, spawn delta-only reviewers if `>150k` & `>=4 min` idle, and keep heavy verification (`--mutation`, full suite, `audit certify`) off the active swarm critical path (short-lived `custodian`/`verifier` after releasing builders, or async — never freeze behind a `>=240s` gate). Enforce `mentions_only=true` on idle workers, immediate retirement on `[done]` once landed, peer-to-peer handoffs without CC-ing `@coordinator`, and coordinator batching (`>= 2.5` tools/turn vs `1.79` serial). Switch `waiting` models via `swarm{action:"model"}`; see [Invariants & Modes Reference](references/invariants-and-modes.md).
- **Gemini-First Quota & Model-Speed Tiering**: Gemini provides **12x–48x** more quota than 3P/Claude (`$0` vs `$2.50–$5/M` cache writes). Default `builder`, `custodian`, `browser/QA`, and first-pass `reviewer` to `Helium` (`~7.8s/turn`, `27%` thought vs `Neon` `14.3s/turn`); reserve `Neon` for `planner/architect`, `re/forensics`, final adversarial `auditor`, and escalated loops. **NEVER** put `Neon` or `Claude/3P` on `swarm:monitor` (`1,430 kTok/min` avg); respect explicit operator model selection. Reserve Claude/3P strictly for explicit operator requests or surgical single-agent tasks when 3P headroom `>=35%`.

## 4. CLI Routing, Liveness, and Tiered Native UX

```bash
agyis cockpit route <letter|alias>                              # Canonical workflow route (A-L or alias)
agyis cockpit status                                            # Flight deck overview & active subagents
agyis subagents --liveness [--json]                             # Deterministic delegate heartbeat audit (never poll in loops!)
agyis fleet route --workflow <A-L> [--offload] [--json]         # Plan A-L across online Ring 3 nodes (Author != Verifier, local coordinator custodian)
agyis fleet offload <task-type> --prompt "<text>" [--execute]   # Hardware-aware remote offload (safe dry-run default)
```

- **Multi-Host `/fleet` Pairing**: `agyis fleet route --workflow <A-L> --json` emits ready `fleet_plan_payload` and `fleet_add_templates` with `Author != Verifier` cross-node isolation and local coordinator-pinned GPG custody; spawn smart-placed workers via `fleet_add(node="auto", task_type=..., exclude_nodes=...)`.

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact `<agent-embed src="file:///.../status_board.html"></agent-embed>` + `crosstalk_constellation.html` (`<= 450px`) | `[<role> (<id>)](conversation://<id>)` + `[ledger](file:///.../project_ledger.md)` | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode stage & delegate table (`Stage \| Role \| State`) | Plain `agy --conversation <id>` (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
