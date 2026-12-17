<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Powerloss Disaster Recovery Reference (5-Phase Sequence)

Deep crash-recovery reference supporting `/resume` (`harness/skills/resume/SKILL.md`), codifying the 5-phase non-destructive workspace recovery sequence derived from telemetry session `d93c71e7` following electrical power loss, desktop crashes, or sudden reboots.

## 1. Core Invariants & Banned Anti-Patterns

- **Zero Destructive Git Wipes**: NEVER run `git checkout .`, `git clean -fd`, or `git reset --hard` during disaster recovery.
- **No Premature Termination**: NEVER kill surviving agent tasks before running a non-destructive reactivity probe.
- **Snapshot-Before-Resurrection Guarantee**: Back up all uncommitted work, diffs, and agent directories before spawning any replacement worker.

## 2. The 5-Phase Crash Recovery Sequence

```mermaid
flowchart TD
    Reboot["System Reboot after Outage"] --> P1["Phase 1: Safe Disk & Lock Forensics"]
    P1 --> P2["Phase 2: Subagent & Task Discovery"]
    P2 --> P3["Phase 3: Non-Destructive Reactive Probe"]
    P3 --> Responsive{"Agent Responded?"}
    Responsive -- Yes --> ResumeCoord["Resume Active Handoff"]
    Responsive -- No --> P4["Phase 4: State Snapshot & Backup"]
    P4 --> P5["Phase 5: Resumption Briefing & Resurrection"]
```

### Phase 1: Safe Disk & Lock Forensics
1. Check for stale `.git/index.lock`; if the owning git process is confirmed dead, safely unlink `.git/index.lock`.
2. Inspect uncommitted files non-destructively via `git status -s` and `git reflog -n 5`.

### Phase 2: Subagent & Background Task Discovery
1. Inspect live tasks and subagents:
   - `manage_subagents(Action='list')` and `swarm(action='status')` (plus `read_board` if active).
   - `manage_task(Action='list')` for background processes.
   - `agyis subagents --liveness` to classify surviving subagents (`ACTIVE`, `STALE`, `PARKED`, `DEAD`).
2. Inspect disk ledgers and checkpoints:
   - `agyis checkpoint status` to verify pre-crash checkpoints.
   - Scan `.agents/teamwork/**/progress.md`, `handoff.md`, or `DISPATCH.md`.
   - Inspect `.system_generated/logs/transcript.jsonl` to find the last completed atomic step.

### Phase 3: Non-Destructive Reactive Probe
1. Ping surviving subagents via `send_message`:
   ```markdown
   [POWERLOSS_RECOVERY: Node recovered from outage]
   Please state your last completed atomic step and current working tree state.
   ```
2. Await reactive wakeup; do NOT terminate agents that may still be writing state.

### Phase 4: State Snapshot & Replacement Backup
If an agent is confirmed unreachable, `DEAD`, or unresponsive:
1. Create a timestamped backup directory:
   ```bash
   mkdir -p .agents/teamwork/backups/powerloss_$(date +%Y%m%d_%H%M%S)/
   ```
2. Snapshot uncommitted diffs and status:
   ```bash
   git diff > .agents/teamwork/backups/powerloss_<date>/git_diff_backup.patch
   git status -s > .agents/teamwork/backups/powerloss_<date>/git_status.txt
   ```
3. Copy the unresponsive agent's state directory into the backup folder.
4. Author `REPLACEMENT_BRIEF.md` detailing the interrupted phase/task ID, working tree state, passing/failing test suites, and next concrete actions.

### Phase 5: Resumption Briefing & Clean Resurrection
1. Spawn a replacement worker only after the snapshot and `REPLACEMENT_BRIEF.md` exist.
2. Run `agyis clean` to safely prune orphaned scratch debris without deleting active work.
3. Report the complete disaster recovery status to the operator before resuming execution.
