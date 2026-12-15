<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Cockpit Director Extended CLI, Succession & Runtime Notes

Extended CLI recipes, post-compaction wake-up checklist, and Antigravity `v2.40.0` runtime alignment supporting `cockpit-director`.

## 1. Autonomous Post-Compaction Continuation Checklist
When waking up in a compacted session or successor context, **never** ask the operator *"What was I doing?"*:
1. Run `git status` to verify in-flight modifications survived intact.
2. Read `.agents/artifacts/checkpoints/<cid>.md` (or legacy `compaction_checkpoint_latest.md`), `implementation_plan.md`, and any injected `[AGYIS WAKE-UP ENVELOPE]` restored from `.wakeup_<cid>.json` (which preserves active subagent CIDs with zero `/pause`).
3. Run the repository's native verification command (`agyis test`, `pytest`, `pnpm test`, `cargo test`) to assert baseline health.
4. Autonomously resume the current pending phase and retain healthy/amber subagents listed in `live_subagents`.

## 2. 4-Way Native Routing Boundary & Pre-Orchestration Slimming
- **`invoke_subagent`**: Vertical specialist inside current session (`TypeName="research"` or `"self"` + `[AGYIS-ROLE: <role>]`, `Workspace: "share"`/`"inherit"`).
- **`/swarm` (`run_workflow`)**: Multi-worker parallel DAG + blackboard (`type_name="self"`).
- **`conversations` (Native)**: Read-only Desktop thread lookup when available.
- **`/crosstalk` (`agyis crosstalk`)**: Horizontal context succession (`--new`), cross-project sanitized baton handoff (`--to <repo>`), Desktop+CLI discovery, and mid-flight steering (`send`).
- **Pre-Orchestration Slimming (`> 120k`, `#162`, `#171`)**: If root context exceeds `120k` before launching a multi-stage ladder, dispatch an upfront `[AGYIS-ROLE: builder]` while root `< 65k` or run `agyis checkpoint prep --note "..."` + `/compact` / `/crosstalk` first (`.wakeup_<cid>.json` preserves live subagent CIDs across `/compact` without writing `pause_gate.json`). Reuse warm `[AGYIS-ROLE: reviewer]` within `< 4 min` idle; spawn fresh delta-only `reviewer` (`~55k`) when prior context `> 150k` & idle `>= 4–5 min`; verify cache ROI with `agyis audit fleet-tokens`.

## 3. Extended Flight Control CLI Palette
```bash
agyis cockpit status [--json]
agyis status --widget --artifact-dir <artifactDir> --write
agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write
agyis subagents --liveness [--stale-threshold 180] [--json]
agyis cockpit route <letter|alias> [--json]
agyis cockpit verify [--allow-dirty]
agyis audit aff && agyis audit fleet-tokens
agyis checkpoint [prep --note "..." --cid <id>|status|create|prune --keep 3]
agyis clean [--all]
```

## 4. Antigravity `v2.40.0` / `agy 1.5.30` Runtime Notes
- **`swarm_pane` & `plan.json` / `channels/`**: `agyis subagents --liveness` inspects `.system_generated/swarm/plan.json` (`workers`, `members`, `agents`, `nodes`, `tasks`, `threads`, `channels`) and `.system_generated/swarm/channels/`.
- **`swarm{action:"model"}` & `native_swarm_sizing`**: Switch a `waiting` worker's model via `swarm{action:"model"}` instead of `kill` + `add`; coordinators remain bound by `PSL-INV-006` Zero-Code-Thrash.
- **`run_workflow` & `ANTIGRAVITY_SOURCE_METADATA`**: `run_workflow` exposes `a.conversation_id` on agent handles; `parse_antigravity_source_metadata()` provides SSOT extraction of `conversation_id`, `root_conversation_id`, `step_index`, and `tool_name`.
