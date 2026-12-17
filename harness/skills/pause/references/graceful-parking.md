<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Graceful Swarm Parking & Bilateral Handshake Reference

Deep background and diagrams supporting `/pause` (`harness/skills/pause/SKILL.md`), codifying non-destructive execution suspension across root flight directors, coordinators, and leaf subagents.

## 1. Failure Modes: Panic-Kill & Phantom Pause

### The Panic-Kill Anti-Pattern (Session `f2855e28`)
When approaching token limits or receiving an urgent pause directive, coordinators must **NEVER** invoke destructive termination primitives as a pause mechanism:
- `swarm(action='kill')` (permanent worker termination; deletes `share`/`branch` workspaces)
- `manage_task(Action='kill')`
- Shell `kill -9` / `pkill -9`

Panic-kill severs active evaluation loops mid-turn, deletes in-flight conversation context, and corrupts worktree progress ledgers.

### The Phantom Pause Anti-Pattern (Session `23c8e88c`)
Intermediate orchestrators frequently report the swarm as "paused" without dispatching pause directives to leaf workers. Unmanaged children keep running, burning API tokens and thrashing files.

**The Invariant**: An execution tree is NOT paused until every active leaf subagent emits an explicit `[PARK_ACK: <UUID>]` token.

## 2. Living Artifact Standard

Universal pause states live in Tier 1 Living Artifacts:
1. **Flag File (`.agents/artifacts/pause_gate.json`)** — evaluated in `<1ms` by lifecycle safety hooks:
   ```json
   {
     "status": "paused",
     "reason": "token_limit_fence",
     "mode": "teamwork",
     "timestamp": "2026-10-27T00:00:00Z",
     "initiator": "root_orchestrator"
   }
   ```
2. **State Ledger (`.agents/artifacts/PARKED_STATE.md` or `.agents/teamwork/PARKED_STATE.md`)** — tracks quiescence status, active conversation IDs, worktrees, and handoff pointers for every active subagent.

## 3. Bilateral Handshake Sequence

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

### Standard Pause Directive Payload
```markdown
[DIRECTIVE: PAUSE_EXECUTION]
Reason: Operator request / Token preservation fence.
Instructions:
1. Complete current atomic file write (do not begin new tasks).
2. Flush pending state to your local handoff ledger.
3. Settle into idle holding pattern.
4. Reply with [PARK_ACK: <YOUR_UUID>] once quiesced.
```

If an intermediate orchestrator reports quiescence without acknowledging leaf children, message the unacknowledged leaf children directly via `send_message`, then verify with `agyis subagents --liveness` that all report `PARKED`.

## 4. Bilateral Resumption & Warm Handoff (`/crosstalk`)

1. **In-Place Resumption**: Follow `/resume` (`harness/skills/resume/SKILL.md`) — audit live roster first (`manage_subagents`, `manage_task`, `agyis subagents --liveness`, `agyis checkpoint status`), broadcast `[DIRECTIVE: RESUME_EXECUTION]` via `send_message`, and delete `.agents/artifacts/pause_gate.json` only after verified readiness.
2. **Cross-Session Warm Handoff (`/crosstalk`)**: To continue a parked workspace in a fresh top-level thread or sibling project instead of resuming in-place, run `agyis crosstalk handoff --new --include-checkpoint --dry-run` (then `--send` after preflight review) and inspect `agyis crosstalk status`. For multi-repo views on Desktop, pair with `agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write`.
