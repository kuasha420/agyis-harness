---
name: cockpit-director
description: Root Air Traffic Control runbook for strategic direction, 12 workflow routes, compaction lifecycles, and zero-code-thrash dispatch.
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

# Cockpit Flight Director: Air Traffic Control & Root Pairing Standard

**Standard**: `PSL-SPEC-2026-COCKPIT-DIRECTOR-001` (`docs/official-specs/cockpit-director.md`) | **Track C**: Long-Horizon Autonomous Engineering. Diagrams: [Flight Control Topology](references/flight-control-diagrams.md); extended CLI & `v2.40.0` notes: [CLI & Runtime Notes](references/cli-and-runtime-notes.md).

## Table of Contents
1. [Air Traffic Control Tower Mandate](#1-air-traffic-control-tower-mandate)
2. [Pillar 1: Zero-Code-Thrash Invariant](#2-pillar-1-zero-code-thrash-invariant)
3. [Pillar 2: The 12 Canonical Routing Workflows](#3-pillar-2-the-12-canonical-routing-workflows)
4. [Pillar 3: Dual-Plane Communication Contract](#4-pillar-3-dual-plane-communication-contract)
5. [Pillar 4: Compaction Lifecycle and Native Succession](#5-pillar-4-compaction-lifecycle-and-native-succession)
6. [Pillar 5: 3-Tier Storage Hierarchy and CLI Palette](#6-pillar-5-3-tier-storage-hierarchy-and-cli-palette)

## 1. Air Traffic Control Tower Mandate

The Root Cockpit is an Air Traffic Control Tower, not a construction site: preserve root context for strategic steering, trade-offs, living artifacts, and specialist dispatch.
- **Healthy (`<70%` context and `<80` steps)**: Normal autonomous routing across `512k`/`1M` windows (`SOFT_CHECKPOINT_STEP_ADVISORY = 80`).
- **Amber (`~70%–89%` or `>=80` steps)**: Converge active stages cleanly; avoid new sweeps.
- **Red (`>=90%` or `>=16` spawns)**: Capture checkpoint (`agyis checkpoint prep --note "..."` / `generate`), hand off via `/crosstalk` or `/compact`.

## 2. Pillar 1: Zero-Code-Thrash Invariant

- **Forbidden in Root**: Never `edit_file`/`write_file` product code (`harness/**`, `src/**`, `lib/**`, `tests/**` — blocked by `anti_drift_hook`), never debug 500-line stack traces inline, never run complex `bash -c` one-liners, and never run unbounded `find`/`rg` sweeps.
- **Dedicated Root Scope**: Strategic milestone decomposition, HITL confirmation gates (`PSL-INV-005`), role-pinned specialist dispatch (`subagent-router` + `specialist-roles` on built-in `research`/`self`), Architectural Fitness (`agyis audit aff`) & Dual-Auditor governance, and living artifacts (`implementation_plan.md`, `project_ledger.md`, `roadmap.md`).

## 3. Pillar 2: The 12 Canonical Routing Workflows

Classify work and dispatch built-in `research` or `self` (`[AGYIS-ROLE: <role>]`, `agyis agents prompt <role>`):
- **A (`investigator`)**: Bugfix / RCA | **B (`planner`)**: New Feature Milestone | **C (`builder`)**: Single-Phase Task | **D (`architect`)**: Arch Overhaul
- **E (`investigator`)**: QA Heisenbug (anti-bypass) | **F (`architect`)**: Macro Regression | **G (`coordinator`)**: Parallel Research (`research`) | **H (`investigator`)**: Cleanroom Audit
- **I (`architect`)**: Golden Merge | **J (`auditor`+`reviewer`)**: Victory Council | **K (`custodian`)**: Milestone / Issue Sync | **L (`builder`/`investigator`)**: Adversarial Fuzzing

Full matrix: `harness/skills/subagent-router/references/workflow-routing-table.md` and [references/flight-control-diagrams.md](references/flight-control-diagrams.md).

## 4. Pillar 3: Dual-Plane Communication Contract

- **Plane 1 (Operator / Tiered Native UX)**:
  - **Desktop**: Emit `<agent-embed src="file:///.../status_board.html"></agent-embed>` via `agyis status --widget --artifact-dir <artifactDir> --write` (and `crosstalk_constellation.html` for multi-thread views) + clickable `[<title>](conversation://<id>)` and `[<artifact>](file://...)` pills.
  - **CLI / Headless**: Emit plain-Unicode tables + `agy --conversation <id>` hints (`agyis status --widget --surface cli`), suppressing HTML/`conversation://`.
  - Crystallize multi-file changes in `implementation_plan.md`, gate destructive ops, and escalate after two consecutive failures.
- **Plane 2 (Agent Channel & Reactive Wait)**: Subagents communicate via `send_message`/`post_message` (never addressing the operator directly without `ask_question`). After async dispatch, emit one update and STOP calling tools (or call `swarm_wait`) — zero polling loops. All handoffs use `agyis_stage_transition_payload.json` (`harness.subagents.routing.build_stage_transition_payload()`).

## 5. Pillar 4: Compaction Lifecycle and Native Succession

At `>=90%` context (or `>120k` pre-orchestration), run `agyis checkpoint prep [--note "..."]` to refresh `.agents/artifacts/checkpoints/<cid>.md` AND write atomic `.wakeup_<cid>.json` (preserving live subagents across compaction with zero `/pause`), then `/compact` or hand off via `/crosstalk` (`agyis crosstalk handoff --new`) / `TypeName="self"` (`[AGYIS-ROLE: coordinator]`) / `swarm` `fork`. On post-compaction wake-up (`SessionStart` / `PreInvocation` consumes `.wakeup_<cid>.json` once), autonomously run `git status`, read the latest checkpoint + plan, run native tests, and continue without asking *"What was I doing?"* (see [references/cli-and-runtime-notes.md](references/cli-and-runtime-notes.md)).

## 6. Pillar 5: 3-Tier Storage Hierarchy and CLI Palette

- **Tier 1 (Living Artifacts)**: Durable plans/ledgers | **Tier 2 (Scratch)**: Ephemeral repro scripts (never committed) | **Tier 3 (Git Tree — AC5)**: Production code, docs, tests only.
- **Anti-Code-Monkey Gate**: Never fabricate delegate progress; verify heartbeats with `agyis subagents --liveness` before reporting status.
```bash
agyis cockpit status [--json]            # Attention horizon, stage & active subagents
agyis cockpit route <letter|alias>       # Dispatch briefing & agyis_stage_transition_payload.json
agyis cockpit verify [--allow-dirty]     # Audit session against the 5 Flight Director invariants
agyis subagents --liveness [--json]      # Deterministic delegate heartbeat inspection
agyis checkpoint [prep --note "..."|status|create|prune]   # Pre-compaction wake-up & checkpoint capture
agyis clean [--all]                      # Safe workspace debris & worktree cleanup
```
