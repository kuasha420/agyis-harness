---
name: cockpit-director
description: Air Traffic Control runbook for 4-Ring routing (Inward, Crosstalk, Local Fleet, Cloud), 12 workflows, compaction, and zero-code-thrash dispatch.
license: Apache-2.0
compatibility: Antigravity >=2.43, agyis-harness >=2.2
metadata:
  author: "Purrfect Software Limited"
  version: "2.2.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Cockpit Flight Director: 4-Ring Air Traffic Control & Root Pairing Standard

**Standard**: `PSL-SPEC-2026-COCKPIT-DIRECTOR-001` (`docs/official-specs/cockpit-director.md`) | **Track C**: 4-Ring Long-Horizon Autonomous Engineering. Diagrams: [Flight Control Topology](references/flight-control-diagrams.md); extended CLI & runtime notes: [CLI & Runtime Notes](references/cli-and-runtime-notes.md).

## Table of Contents
1. [Air Traffic Control Tower Mandate and 4-Ring Routing](#1-air-traffic-control-tower-mandate-and-4-ring-routing)
2. [Pillar 1: Zero-Code-Thrash Invariant](#2-pillar-1-zero-code-thrash-invariant)
3. [Pillar 2: The 12 Canonical Routing Workflows](#3-pillar-2-the-12-canonical-routing-workflows)
4. [Pillar 3: Dual-Plane Communication Contract](#4-pillar-3-dual-plane-communication-contract)
5. [Pillar 4: Compaction Lifecycle and Native Succession](#5-pillar-4-compaction-lifecycle-and-native-succession)
6. [Pillar 5: 3-Tier Storage Hierarchy and CLI Palette](#6-pillar-5-3-tier-storage-hierarchy-and-cli-palette)

## 1. Air Traffic Control Tower Mandate and 4-Ring Routing

The Root Cockpit is an Air Traffic Control Tower, not a construction site: preserve root context for strategic steering, trade-offs, living artifacts, and explicit **4-Ring routing** backed by the `$0`-token efficiency plane (`agyis code`, `agyis audit prefix`):

| Ring | Scope & Boundary | Primary Primitives | Canonical Route & CLI |
| :---: | :--- | :--- | :--- |
| **Ring 1 — Inward** | Single session / workspace | `subagent_router_hook` Reasoning-Sandwich (`invoke_subagent` + `swarm{action:"add"}`), `workflow barrier DAG`, `run_workflow`, read-only MCP anti-loop allowances | `agyis cockpit route <A-L\|code\|prefix>` · `agyis audit prefix` (plugin + self-repo dual-load) · `agyis code` |
| **Ring 2 — Workstation** | Single host, **100% zero-SSH** | `crosstalk` (horizontal succession, cross-project batons, D6 guards) | `agyis cockpit route crosstalk` · `agyis crosstalk {list,handoff,send}` |
| **Ring 3 — Local Fleet** | 3 paired physical devices (ControlMaster SSH) | Flagship `/fleet` MCP (`fleet_init_session`, `fleet_add` `node="auto"`/`task_type`/`nested_swarm`/`workspace="share"`, `fleet_post`, `fleet_read`, `fleet_status`, `fleet_plan`, `fleet_land` diff-aware AFF, `fleet_kill`) · optional nested `/swarm` · `PeerWakeupRelay` · live mid-turn streaming · bounded zero-post `waiting` auto-resume · `[blocker]`/`[need-human]` escalation | `agyis cockpit route fleet` · `agyis fleet {status,dispatch,offload,send,fanout,handoff,quota,sync-git,keepawake,recover,route}` |
| **Ring 4 — Cloud Burst** | Dual-Surface Remote Agents + `/ultra` offload | **4A** App/Mobile/Web (frontmatter-based 24 KiB `onboard --remote-agent`, headless `cloud-status`) · **4B** `gemini-api agent run --body` (`max_total_tokens`) · hardened local Gate 2 `harvest` (cleanroom smuggling gate, tarball/patch security, diff-aware AFF) | `agyis cockpit route cloud\|remote-agent\|harvest` · `agyis onboard --remote-agent` · `agyis fleet cloud-status [--repo .] [--json]` · `agyis fleet dispatch --cloud` · `agyis fleet harvest` |

- **Attention Runway**: Healthy (`<70%`, `<80` steps) -> normal routing; Amber (`70%–89%` or `>=80` steps) -> converge cleanly; Red (`>=90%` or `>=16` spawns) -> `agyis checkpoint prep` + `/compact` or Ring 2 `/crosstalk`.
- **Gemini-First Quota & Model-Speed Tiering**: Every plan allocates Gemini **12x–48x** more quota than 3P/Claude (`$0` vs `$2.50–$5/M` cache writes). Default routine `builder`, `custodian`, `browser/QA`, and first-pass `reviewer` roles to `Helium` (`~7.8s/turn`, `27%` thought — `~2x` faster/turn than `Neon` at `14.3s/turn`); reserve `Neon` for `planner/architect`, `re/forensics`, final adversarial `auditor`, and escalated loops. **NEVER** put `Neon` or `Claude/3P` on `swarm:monitor` (`1,430 kTok/min` avg); respect explicit operator model selection on `/swarm`. Reserve Claude/3P strictly for explicit operator requests or narrow single-agent tasks when 3P headroom `>=35%`.
- **Ring 3 & Ring 4 Runbooks**: Use `/fleet` (`fleet_*` MCP) for interactive multi-host teams on the shared Fleet Board. Use `fleet-ops` for single-shot deterministic infra CLI ops (`init`, `exec`, `sync-git`, `keepawake`, `recover`), quota gates, cleanroom quarantine, and local Gate 2 cloud harvest.

## 2. Pillar 1: Zero-Code-Thrash Invariant

- **Forbidden in Root**: Never `edit_file`/`write_file` product code (`harness/**`, `src/**`, `lib/**`, `tests/**` — blocked by `anti_drift_hook`), never debug 500-line stack traces inline, never run complex `bash -c` one-liners, and never run unbounded `find`/`rg` sweeps.
- **Dedicated Root Scope**: Strategic milestone decomposition, HITL confirmation gates (`PSL-INV-005`), 4-Ring dispatch (`subagent-router`, `specialist-roles`, `crosstalk`, `fleet-ops`), Architectural Fitness (`agyis audit aff`) & Dual-Auditor governance, and living artifacts (`implementation_plan.md`, `project_ledger.md`, `roadmap.md`).

## 3. Pillar 2: The 12 Canonical Routing Workflows

Classify Ring 1 work and dispatch built-in `research` or `self` (`[AGYIS-ROLE: <role>]`, `agyis agents prompt <role>`):
- **A (`investigator`)**: Bugfix / RCA | **B (`planner`)**: New Feature Milestone | **C (`builder`)**: Single-Phase Task | **D (`architect`)**: Arch Overhaul
- **E (`investigator`)**: QA Heisenbug (anti-bypass) | **F (`architect`)**: Macro Regression | **G (`coordinator`)**: Parallel Research (`research`) | **H (`investigator`)**: Cleanroom Audit
- **I (`architect`)**: Golden Merge | **J (`auditor`+`reviewer`)**: Victory Council | **K (`custodian`)**: Milestone / Issue Sync | **L (`builder`/`investigator`)**: Adversarial Fuzzing

Full matrix: `harness/skills/subagent-router/references/workflow-routing-table.md` and [references/flight-control-diagrams.md](references/flight-control-diagrams.md).

## 4. Pillar 3: Dual-Plane Communication Contract

- **Plane 1 (Operator / Tiered Native UX)**:
  - **Desktop**: Emit `<agent-embed src="file:///.../status_board.html"></agent-embed>` via `agyis status --widget --artifact-dir <artifactDir> --write` (and `crosstalk_constellation.html` for multi-thread views) + clickable `[<title>](conversation://<id>)` and `[<artifact>](file://...)` pills.
  - **CLI / Headless**: Emit plain-Unicode tables + `agy --conversation <id>` hints (`agyis status --widget --surface cli`), suppressing HTML/`conversation://`.
  - Crystallize multi-file changes in `implementation_plan.md`, gate destructive ops, and escalate after two consecutive failures.
- **Plane 2 (Agent Channel & Reactive Wait)**: Subagents communicate via `send_message`/`post_message` (one-shot final reports, never addressing the operator directly without `ask_question`). After async dispatch, emit one update and STOP calling tools (or call `swarm_wait` with `mentions_only=true` when idle) — zero polling loops. Batch coordinator tool calls (`>= 2.5` tools/turn instead of `1.79` serial turns), use peer-to-peer handoffs without CC-ing `@coordinator` on intermediate steps, and retire `[done]` workers immediately once landed. Keep heavy verification (`--mutation`, full suite, `audit certify`) off the active swarm critical path (dedicated short-lived `custodian`/`verifier` after retiring/releasing builders, or async) — never freeze an active swarm behind a `>=240s` gate (`97.0%` KV-cache hit `<60s` drops to `86.2%` at `240–300s` and `61.6%` `>600s`; `267` `read_board` cold busts observed). All Ring 1 handoffs use `agyis_stage_transition_payload.json` (`harness.subagents.routing.build_stage_transition_payload()`).

## 5. Pillar 4: Compaction Lifecycle and Native Succession

At `>=90%` context (or `>120k` pre-orchestration), run `agyis checkpoint prep [--note "..."]` to refresh `.agents/artifacts/checkpoints/<cid>.md` AND write atomic `.wakeup_<cid>.json` (preserving live subagents across compaction with zero `/pause`), then `/compact` or hand off via Ring 2 `/crosstalk` (`agyis crosstalk handoff --new`) / `TypeName="self"` (`[AGYIS-ROLE: coordinator]`) / `swarm` `fork`. On post-compaction wake-up (`SessionStart` / `PreInvocation` consumes `.wakeup_<cid>.json` once), autonomously run `git status`, read the latest checkpoint + plan, run native tests, and continue without asking *"What was I doing?"* (see [references/cli-and-runtime-notes.md](references/cli-and-runtime-notes.md)).

## 6. Pillar 5: 3-Tier Storage Hierarchy and CLI Palette

- **Tier 1 (Living Artifacts)**: Durable plans/ledgers | **Tier 2 (Scratch)**: Ephemeral repro scripts (never committed) | **Tier 3 (Git Tree — AC5)**: Production code, docs, tests only.
- **Anti-Code-Monkey Gate**: Never fabricate delegate progress; verify heartbeats with `agyis subagents --liveness` before reporting status.
```bash
agyis cockpit status [--json]                        # Attention horizon, 4-Ring topology & active subagents
agyis cockpit route <A-L|crosstalk|fleet|cloud|remote-agent|harvest|code|prefix> [--json]
agyis cockpit verify [--allow-dirty]                 # Audit session against the 5 Flight Director invariants
agyis code {outline,symbol,slice,patch,refs,impacted} # Lazy SQLite+FTS5 code index ($0-token plane)
agyis audit prefix [--json] && agyis doctor --cache  # Turn-0 prefix (plugin + dual-load) & KV-cache audit
agyis fleet {cloud-status,offload,send,harvest}      # Headless Ring 4 status, auto-route, steer & Gate 2
agyis subagents --liveness [--json]                  # Deterministic delegate heartbeat inspection
agyis checkpoint [prep --note "..."|status|create|prune]
```
