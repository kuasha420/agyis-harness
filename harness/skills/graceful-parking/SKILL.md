---
name: graceful-parking
description: >-
  Standardized zero-kill swarm parking and graceful resumption protocol. Use when pausing
  multi-agent execution under token pressure, compacting context, handling operator pause
  requests, or safely freezing delegate subagents without killing processes.
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Graceful Swarm Parking & Safe Resumption Runbook (Zero-Kill Invariant)

This operational runbook governs non-destructive execution suspension across root flight directors, coordinators, and delegate subagents.

## Table of Contents
1. [Zero-Kill Rationale and The Phantom Pause Failure Mode](#1-zero-kill-rationale-and-the-phantom-pause-failure-mode)
2. [Living Artifact Standard](#2-living-artifact-standard)
3. [Bilateral Handshake Protocol](#3-bilateral-handshake-protocol)
4. [Bilateral Resumption Protocol](#4-bilateral-resumption-protocol)
5. [Tiered Native UX and Surface Adaptation](#5-tiered-native-ux-and-surface-adaptation)

---

## 1. Zero-Kill Rationale and The Phantom Pause Failure Mode

### The Panic-Kill Anti-Pattern (Session `f2855e28`)
When approaching token limits or receiving an urgent pause directive from the operator, coordinators must **NEVER** invoke destructive termination primitives as a pause mechanism:
- `swarm(action='kill')` (permanent worker termination; deletes `share`/`branch` workspaces)
- `manage_task(Action='kill')`
- Shell `kill -9` / `pkill -9`

Calling panic-kill severs active evaluation loops mid-turn, deletes in-flight conversation context, and corrupts worktree progress ledgers.

### The Phantom Pause Anti-Pattern (Session `23c8e88c`)
Intermediate orchestrators frequently report back that the swarm is "paused" without ever dispatching pause directives to leaf workers. The unmanaged child workers continue running in the background, consuming API tokens and thrashing files.

**The Invariant**: An execution tree is NOT paused until every active leaf subagent has emitted an explicit `[PARK_ACK: <UUID>]` token.

---

## 2. Living Artifact Standard

Universal pause states are declared in Tier 1 Living Artifacts:
1. **Flag File (`.agents/artifacts/pause_gate.json`)**:
   Structured JSON flag evaluated in <1ms by lifecycle safety hooks:
   ```json
   {
     "status": "paused",
     "reason": "token_limit_fence",
     "mode": "teamwork",
     "timestamp": "2026-10-27T00:00:00Z",
     "initiator": "root_orchestrator"
   }
   ```
2. **State Ledger (`.agents/artifacts/PARKED_STATE.md` or `.agents/teamwork/PARKED_STATE.md`)**:
   Tracks the quiescence status and handoff pointers of every active subagent.

---

## 3. Bilateral Handshake Protocol

When initiating a graceful pause:

```mermaid
sequenceDiagram
    participant Operator
    participant Root as Root / Flight Director
    participant Orc as Orchestrator / Coordinator
    participant Worker as Leaf Worker Subagent

    Operator->>Root: Pause Directive / Token Fence
    Root->>Root: Write .agents/artifacts/pause_gate.json ("status": "pausing")
    Root->>Root: Initialize PARKED_STATE.md
    Root->>Orc: send_message(DIRECTIVE: PAUSE_EXECUTION)
    Orc->>Worker: send_message(DIRECTIVE: PAUSE_EXECUTION)
    Worker->>Worker: Finish atomic write & flush handoff.md
    Worker-->>Orc: send_message([PARK_ACK: <worker-uuid>])
    Orc->>Orc: Record worker ack & flush coordinator handoff
    Orc-->>Root: send_message([PARK_ACK: <orc-uuid>])
    Root->>Root: Verify all PARK_ACK tokens collected
    Root->>Root: Update pause_gate.json ("status": "paused") & PARKED_STATE.md
    Root-->>Operator: Emit Quiescence Briefing
```

### Execution Steps:
1. **Declare Pausing Gate**:
   Create `.agents/artifacts/pause_gate.json` with `"status": "pausing"`.
2. **Broadcast Pause Directives**:
   Transmit `DIRECTIVE: PAUSE_EXECUTION` to all active child subagents via `send_message`:
   ```markdown
   [DIRECTIVE: PAUSE_EXECUTION]
   Reason: Operator request / Token preservation fence.
   Instructions:
   1. Complete current atomic file write (do not begin new tasks).
   2. Flush pending state to your local handoff ledger.
   3. Settle into idle holding pattern.
   4. Reply with [PARK_ACK: <YOUR_UUID>] once quiesced.
   ```
3. **Collect Acknowledgment Tokens**:
   Inspect active swarm/subagent roster via `swarm(action='status')` (and `read_board` / `agyis subagents --liveness`). Await reactive receipt (`swarm_wait` or turn wakeup) of `[PARK_ACK: <UUID>]` from every child. If an intermediate orchestrator reports quiescence without acknowledging children, directly message the unacknowledged children.
4. **Finalize Parked State & Verify Quiescence**:
   Update `pause_gate.json` to `"status": "paused"` and finalize `PARKED_STATE.md`.
   Capture a carrier-grade working memory snapshot via `agyis checkpoint create`.
   Execute `agyis subagents --liveness` to deterministically verify that all active subagents report ⏸️ `PARKED` status before concluding.

---

## 4. Bilateral Resumption Protocol

To resume a quiescent swarm:
1. **Pre-flight Integrity & Liveness Check**:
   Verify worktrees with `git status -s`, inspect `.agents/artifacts/PARKED_STATE.md`, and verify quiescence with `agyis subagents --liveness`.
2. **Top-Down Resume Broadcast**:
   Message active subagents via `send_message`:
   ```markdown
   [DIRECTIVE: RESUME_EXECUTION]
   Reason: Work resumed by operator.
   Instructions:
   1. Read your latest handoff.md.
   2. Verify surrounding context and continue next planned milestone.
   ```
3. **Deactivate Pause Gate**:
   Remove `.agents/artifacts/pause_gate.json` (or `.pause_gate`) once agents acknowledge resumption.

### Cross-Session Warm Handoff (`/crosstalk`)
- When handing off a parked workspace into a fresh top-level thread or sibling project instead of resuming in-place, run `agyis crosstalk handoff --new --include-checkpoint --dry-run` (then `--send` after preflight review) and inspect `agyis crosstalk status`.

---

## 5. Tiered Native UX and Surface Adaptation

Emit quiescence and resumption briefings using surface-aware `harness.ux` primitives while keeping intra-session roles on built-in role-pinned dispatch (`TypeName="self"` / `"research"` + `[AGYIS-ROLE: <role>]`):

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | `<agent-embed src="file:///.../status_board.html"></agent-embed>` + `crosstalk_constellation.html` | Clickable `[<role> (<id>)](conversation://<id>)` + `[PARKED_STATE.md](file:///.../PARKED_STATE.md)` + `[pause_gate.json](file:///.../pause_gate.json)` | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Crisp plain-Unicode worker quiescence table | Plain `agy --conversation <id>` commands (no `<agent-embed>` noise) | `agyis status --widget --surface cli` |

- For multi-repo or multi-thread swarm parking views on Desktop, pair with `agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write`.
