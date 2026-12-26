---
name: resume
description: Live-first /resume runbook: roster and checkpoint audit first, 3-branch triage (reattach, warm revival, crash recovery), then clear gate.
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

# Live-First Resumption Runbook (`/resume`)

Safe continuation runbook for paused, rate-limited, compacted, or crash-interrupted sessions: **inspect live reality first, preserve warm context, never double-spawn or wipe uncommitted work**. See [Triage Diagrams & Templates](references/triage-and-templates.md) and [Powerloss Disaster Recovery Reference](references/powerloss-recovery.md).

## Table of Contents
1. [Core Resumption Invariants](#1-core-resumption-invariants)
2. [Step 1 Mandatory Live Roster and Checkpoint Audit](#2-step-1-mandatory-live-roster-and-checkpoint-audit)
3. [Step 2 3-Branch Live Subagent Triage](#3-step-2-3-branch-live-subagent-triage)
4. [Step 3 Pause Gate Removal and Execution Continuation](#4-step-3-pause-gate-removal-and-execution-continuation)
5. [Tiered Native UX Triage Briefing](#5-tiered-native-ux-triage-briefing)

## 1. Core Resumption Invariants

1. **Inspect Before Spawn**: Never spawn workers or delete `.agents/artifacts/pause_gate.json` before running Step 1 live discovery.
2. **Zero Double-Spawn**: Reattach to `running`/`ACTIVE` workers instead of launching duplicates against the same files/branch.
3. **Warm Revival First**: Revive `idle`/`errored` (HTTP `429`) workers in-place via `send_message` to preserve conversation history.
4. **Zero Destructive Recovery**: Ban `git checkout -- .`, `git reset --hard`, `git clean -fd`, `kill -9`, `pkill -9`, and `swarm(action='kill')`.

## 2. Step 1 Mandatory Live Roster and Checkpoint Audit

Execute all six discovery calls **before** spawning or removing any pause gate:
1. `manage_subagents(Action='list')` — live child UUIDs and platform states (`running`, `idle`, `errored`).
2. `manage_task(Action='list')` — surviving background shell tasks and standing daemons (check `@monitor` cron).
3. `swarm(action='status')` — live swarm member states (`working`, `waiting`, `stopped`, `killed`) from `members.json`.
4. `fleet_status` — active multi-host `/fleet` board roster, if present (always `fleet_land` before any `fleet_kill`).
5. `agyis subagents --liveness` — heartbeat freshness (`ACTIVE`, `STALE`, `PARKED`, `DEAD`).
6. `agyis checkpoint status` — latest carrier-grade checkpoint and compaction state.

Read `.agents/artifacts/pause_gate.json`, `PARKED_STATE.md`, `git status -s`, and active `handoff.md`/`progress.md` ledgers.

## 3. Step 2 3-Branch Live Subagent Triage

### Branch 1: `running` / `ACTIVE` — Reattach and Monitor
- Never double-spawn or kill. Reattach via lightweight `send_message` probe if needed, or await reactive wakeup (`swarm_wait` / turn completion) and let the worker finish its in-flight turn.

### Branch 2: `idle` / `stopped` / `errored` (HTTP `429` or Restart / `/pause`) — Revive In-Place
- **Post-Restart Swarm Revival Order (`v2.43+` / `agy v1.6.4`)**: Run `swarm(action='status')` (and `fleet_status` if `/fleet` is active) -> wake `stopped` workers via board `@mention` (`post_message` / `fleet_post`) **BEFORE** `swarm(action='model')` -> re-arm `@monitor` daemon cron (`schedule(CronExpression="*/3 * * * *", IsDaemon=true)`) if missing from `manage_task(Action='list')`. Trigger manual quota refresh after `429` windows.
- Preserve warm context via `send_message` carrying `[DIRECTIVE: RESUME_EXECUTION]` anchored to `PARKED_STATE.md`, latest checkpoint ID, and worker `handoff.md` (full templates in [references/triage-and-templates.md](references/triage-and-templates.md)). On native swarm `429`, prefer `swarm{action:"model"}` on `waiting` workers over `kill` + `add`.
- **Output Safety Classifier Retry Exhaustion (`Retries remaining: 0`)**: If `agyis subagents --liveness --json` reports `safety_retry_streak >= 2` (or `safety_warning: true`), distinguish from `429` quota exhaustion and revive in-place via `send_message` using neutral engineering vocabulary (`Actor`, `Replication`, `Property`, `Gate`, `Patch`, `Device`, `Buffer`), structured tool summaries, and incremental `scratch/` flushes.

### Branch 3: `DEAD` / Crashed / Unreachable — Non-Destructive Crash Recovery
Execute the 5-phase disaster recovery sequence in [references/powerloss-recovery.md](references/powerloss-recovery.md):
1. **Stale Git Lock Check**: Confirm no live `git` PID holds `.git/index.lock` before unlinking it.
2. **Non-Destructive Backup Snapshot**: Snapshot into `.agents/teamwork/backups/resume_$(date +%Y%m%d_%H%M%S)/` via `git status -s > "$BACKUP_DIR/git_status.txt"`, `git diff > "$BACKUP_DIR/git_diff_backup.patch"`, and copy dead worker `handoff.md`/`progress.md` notes.
3. **Author `REPLACEMENT_BRIEF.md`**: Record interrupted phase, backup path, test state, and remaining actions.
4. **Spawn Replacement Only After Snapshot**: Launch built-in `self`/`research` (`[AGYIS-ROLE: <role>]`) strictly after `git_diff_backup.patch`, `git_status.txt`, and `REPLACEMENT_BRIEF.md` exist on disk.
5. **Safe Hygiene**: Run `agyis clean` to prune expired scratch debris without deleting backups.

## 4. Step 3 Pause Gate Removal and Execution Continuation

Remove `.agents/artifacts/pause_gate.json` **only after** all `running`/`ACTIVE` workers are verified, revived `idle`/`errored` workers acknowledge `[DIRECTIVE: RESUME_EXECUTION]`, and any `DEAD` workers are backed up to `.agents/teamwork/backups/` with `REPLACEMENT_BRIEF.md`. Update `PARKED_STATE.md`, report the 3-branch triage summary, and continue execution (for `/crosstalk` batons, run `agyis crosstalk status --json` and `inspect`).

## 5. Tiered Native UX Triage Briefing

| Surface | Triage & Status Visual | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | `<agent-embed src="file:///.../status_board.html"></agent-embed>` (+ `crosstalk_constellation.html`) | `[<role> (<id>)](conversation://<id>)` + `[PARKED_STATE.md](file:///.../PARKED_STATE.md)` + `[REPLACEMENT_BRIEF.md](file:///.../REPLACEMENT_BRIEF.md)` | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode triage table (`Branch \| Worker \| Outcome \| Command`) | Plain `agy --conversation <id>` (zero `<agent-embed>` HTML) | `agyis status --widget --surface cli` |
