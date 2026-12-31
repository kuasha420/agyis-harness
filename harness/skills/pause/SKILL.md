---
name: pause
description: Zero-kill /pause execution suspension runbook with pause_gate.json, live roster quiescence handshakes, PARKED_STATE.md, and checkpoints.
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

# Graceful Execution Suspension Runbook (`/pause`)

Non-destructive suspension runbook for active sessions, multi-agent trees, and background tasks prior to `/resume`. For Panic-Kill / Phantom Pause rationale, Mermaid handshake diagrams, and bilateral resumption details, see [Graceful Parking Reference](references/graceful-parking.md).

## Table of Contents
1. [Zero-Kill Invariant and Pause Artifacts](#1-zero-kill-invariant-and-pause-artifacts)
2. [4-Step Pause Execution Sequence](#2-4-step-pause-execution-sequence)
3. [Quiescence Verification and Tiered Native UX](#3-quiescence-verification-and-tiered-native-ux)

## 1. Zero-Kill Invariant and Pause Artifacts

- **Zero-Kill Invariant**: Pausing is a quiescence handshake, NEVER a kill. Ban `swarm(action='kill')`, `fleet_kill` (always run `fleet_land` before `fleet_kill` when tearing down), `manage_task(Action='kill')`, `kill -9`, `pkill -9`, and destructive git wipes (`git reset --hard`, `git clean -fd`).
- **Never Archive Paused Swarm Threads (`2.41+`)**: NEVER run `agyis crosstalk archive` (or UI archive) on a paused swarm coordinator or worker conversation — `2.41+` clears background tasks on archived conversations across restarts.
- **Zero-Phantom-Pause**: Never declare the tree paused until every active leaf worker flushes handoff state and returns `[PARK_ACK: <UUID>]`.
- **Living Artifacts (`PAUSE_GATE_FILES`)**:
  - `.agents/artifacts/pause_gate.json` — machine-readable `<1ms` safety hook flag transitioning `"status": "pausing"` -> `"status": "paused"`.
  - `.agents/artifacts/PARKED_STATE.md` (or `.agents/teamwork/PARKED_STATE.md`) — branch, dirty summary, worker UUID roster, `[PARK_ACK: <UUID>]` receipts, task IDs, and checkpoint pointer.

## 2. 4-Step Pause Execution Sequence

1. **Step 1 — Declare Pausing Gate**: Write `.agents/artifacts/pause_gate.json` with `"status": "pausing"`, `reason`, `mode`, UTC `timestamp`, and `initiator`; initialize `PARKED_STATE.md`.
2. **Step 2 — Inspect Full Live Roster**: Enumerate every worker and daemon before broadcasting:
   - `manage_subagents(Action='list')`
   - `swarm(action='status')`
   - `fleet_status` (if a multi-host `/fleet` session is active)
   - `manage_task(Action='list')`
   - `agyis subagents --liveness`
   Log every worker UUID, `[AGYIS-ROLE: <role>]`, worktree, and task ID into `PARKED_STATE.md`.
3. **Step 3 — Broadcast & Collect Reactive Acks**: Send `[DIRECTIVE: PAUSE_EXECUTION]` via `send_message` to every active worker (finish atomic write, flush `handoff.md`/`progress.md`, stop mutating, reply `[PARK_ACK: <UUID>]`). Await reactive wakeup (`swarm_wait` or turn wakeup — no polling loops). Message unacknowledged leaf workers directly; record already `idle`/`errored` (`429`) workers without killing so `/resume` revives them in-place.
4. **Step 4 — Finalize Gate, Ledger & Checkpoint**:
   - Update `.agents/artifacts/pause_gate.json` to `"status": "paused"` and finalize `PARKED_STATE.md` (`git status -s`, ack table, exact `/resume` next step).
   - Capture carrier-grade working memory via `agyis checkpoint create` and confirm with `agyis checkpoint status`.

## 3. Quiescence Verification and Tiered Native UX

Run `agyis subagents --liveness` to verify all tracked workers report `PARKED` (or recorded `idle`/`errored`) and hand off cleanly to `/resume` (or warm cross-thread handoff via `agyis crosstalk handoff --new --include-checkpoint --dry-run`). When `pause_gate.json` is `"paused"`/`"pausing"`, `SessionStart` (`v2.43+`) automatically emits a compact `metadata.user_markdown` reminder banner.

| Surface | Status / Roster Display | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | `<agent-embed src="file:///.../status_board.html"></agent-embed>` (+ `crosstalk_constellation.html`) | `[<role> (<id>)](conversation://<id>)` + `[PARKED_STATE.md](file:///.../PARKED_STATE.md)` + `[pause_gate.json](file:///.../pause_gate.json)` | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode quiescence table (`Worker \| Role \| Ack \| State`) | Plain `agy --conversation <id>` (zero `<agent-embed>` noise) | `agyis status --widget --surface cli` |
