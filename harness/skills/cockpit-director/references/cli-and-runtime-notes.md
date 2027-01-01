<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Cockpit Director Extended CLI, Succession & Runtime Notes

Extended CLI recipes, post-compaction wake-up checklist, and Antigravity `v2.43+` (`agy v1.6.4`) runtime alignment supporting `cockpit-director`.

## 1. Autonomous Post-Compaction Continuation Checklist
When waking up in a compacted session or successor context, **never** ask the operator *"What was I doing?"*:
1. Run `git status` to verify in-flight modifications survived intact.
2. Read `.agents/artifacts/checkpoints/<cid>.md` (or legacy `compaction_checkpoint_latest.md`), `implementation_plan.md`, and any injected `[AGYIS WAKE-UP ENVELOPE]` restored from `.wakeup_<cid>.json` (which preserves active subagent CIDs with zero `/pause`).
3. Run the repository's native verification command (`agyis test`, `pytest`, `pnpm test`, `cargo test`) to assert baseline health.
4. Autonomously resume the current pending phase and retain healthy/amber subagents listed in `live_subagents`.

## 2. 4-Ring Routing Boundary & Pre-Orchestration Slimming
- **Ring 1 — Inward (Single Session / Workspace)**: `invoke_subagent` (`TypeName="research"` or `"self"` + Turn-0 `[AGYIS-ROLE: <role>]`), `/swarm` (`swarm{action:"add"}`), `workflow barrier DAG`, and `run_workflow` (`type_name="self"`), routed via `subagent_router_hook` (Reasoning-Sandwich on both `invoke_subagent` and `swarm{action:"add"}`), with read-only MCP anti-loop allowances (mutating tokens in readonly-prefixed subtools rejected), paired with `$0`-token `agyis code` and `agyis audit prefix` (including active plugin rules + self-repo dual-load).
- **Ring 2 — Workstation (Single Host, Strictly Zero-SSH)**: `/crosstalk` (`agyis crosstalk {list,handoff,send}`) for horizontal context succession (`--new`), cross-project sanitized `[CROSSTALK-V1]` batons (`--to <repo>`), Desktop+CLI discovery, D6 hop/cycle/secret/`.dirtyroom/` guards, and mid-flight steering (`send`).
- **Ring 3 — Local Fleet (3 Paired Physical Devices)**: Flagship `/fleet` MCP (`fleet_init_session`, `fleet_add` with `node="auto"`/`task_type`/`nested_swarm`/`workspace="share"`, `fleet_post`, `fleet_read`, `fleet_status`, `fleet_plan`, `fleet_land` diff-aware Gate 2 AFF, `fleet_kill`) for interactive multi-host teams, and `fleet-ops` CLI `agyis fleet {status,dispatch,offload,send,fanout,handoff,quota,sync-git,keepawake,recover,route}` for single-shot infra ops over ControlMaster SSH with optional nested `/swarm`, direct `PeerWakeupRelay`, live mid-turn CLI token streaming, bounded zero-post `waiting` auto-resume, `[blocker]`/`[need-human]` escalation, `--mode auto` (`visible`/`headless`), shared quota gate, WAL `jobs.db`, and `[CROSSTALK-V1]` baton reuse.
- **Ring 4 — Cloud Burst (Dual-Surface Remote Agents + `/ultra`)**: Surface 4A Native App/Mobile/Web (frontmatter-based 24 KiB `agyis onboard --remote-agent` -> `.agents/environment.json`; headless read-only SQLite + CLI discovery via `agyis fleet cloud-status [--repo .] [--json]`) + Surface 4B Programmatic (`gemini-api agent run --body` via `agyis fleet dispatch --cloud` with `max_total_tokens` fence) + hardened local Gate 2 & GPG merge (`agyis fleet harvest <pr|job-id>` with cleanroom smuggling gate, tarball/patch security, and diff-aware AFF).
- **Pre-Orchestration Slimming (`> 120k`, `#162`, `#171`)**: If root context exceeds `120k` before launching a multi-stage ladder, dispatch an upfront `[AGYIS-ROLE: builder]` while root `< 65k` or run `agyis checkpoint prep --note "..."` + `/compact` / `/crosstalk` first (`.wakeup_<cid>.json` preserves live subagent CIDs across `/compact` without writing `pause_gate.json`). Reuse warm `[AGYIS-ROLE: reviewer]` within `< 4 min` idle; spawn fresh delta-only `reviewer` (`~55k`) when prior context `> 150k` & idle `>= 4–5 min`; verify cache ROI with `agyis audit fleet-tokens` and `agyis audit prefix`.

## 3. Extended Flight Control CLI Palette
```bash
agyis cockpit status [--json]
agyis cockpit route <A-L|inward|crosstalk|fleet|cloud|remote-agent|harvest|code|prefix> [--json]
agyis cockpit verify [--allow-dirty]
agyis status --widget --artifact-dir <artifactDir> --write
agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write
agyis subagents --liveness [--stale-threshold 180] [--json]
agyis code {outline,symbol,slice,patch,refs,impacted,lsp-diag}
agyis audit aff && agyis audit prefix && agyis audit fleet-tokens
agyis fleet {status,dispatch,offload,send,fanout,wait,handoff,quota,sync-git,keepawake,recover,route,cloud-status,harvest}
agyis onboard --remote-agent [--emit-4b-hooks]
agyis checkpoint [prep --note "..." --cid <id>|status|create|prune --keep 3]
agyis clean [--all]
```

## 4. Antigravity `v2.43+` / `agy v1.6.4` Runtime Notes
- **`swarm_pane` & `members.json` / `plan.json` / `channels/`**: `agyis subagents --liveness` inspects `.system_generated/swarm/members.json` (`v2.41.0+`, keeping `killed: false` workers `PARKED` past `4h`) alongside legacy `plan.json` (`workers`, `members`, `agents`, `nodes`, `tasks`, `threads`, `channels`) and `channels/`.
- **Multi-Hour Swarm Baseline (`v2.41+` / `v2.43+`)**: Incorporates mid-session `"Authentication expired"` recovery, DB/restart fixes, and `step_type=15` model-invocation step horizon counting. Never archive paused swarm threads (`agyis crosstalk archive`).
- **`swarm{action:"model"}` & `native_swarm_sizing`**: Wake `stopped` workers via board `@mention` before switching models via `swarm{action:"model"}` instead of `kill` + `add`; coordinators remain bound by `PSL-INV-006` Zero-Code-Thrash.
- **`run_workflow` & `ANTIGRAVITY_SOURCE_METADATA`**: `run_workflow` exposes `a.conversation_id` on agent handles; `parse_antigravity_source_metadata()` provides SSOT extraction of `conversation_id`, `root_conversation_id`, `step_index`, and `tool_name`.
- **Native `/swarm` Cognition Baseline (Horizon 1D)**:
  - **4-Min KV-Cache TTL Choreography**: Run heavy verification (`--mutation`, full suite, `audit certify`) off the active swarm critical path (dedicated short-lived `custodian`/`verifier` after retiring/releasing builders, or async while builders progress) — never freeze an active swarm behind a `>=240s` gate (`97.0%` cache hit `<60s` vs `86.2%` at `240–300s`, `61.6%` `>600s`; `267` `read_board` cold busts observed).
  - **Model-Speed Tiering (Gemini-First)**: Default `builder`, `custodian`, `browser/QA`, and first-pass `reviewer` to `Helium` (`~7.8s/turn`, `27%` thought vs `Neon` `14.3s/turn`); reserve `Neon` for `planner/architect`, `re/forensics`, final adversarial `auditor`, and escalated loops. **NEVER** put `Neon` or `Claude/3P` on `swarm:monitor` (`1,430 kTok/min` avg); respect explicit operator model selection.
  - **Wakeup & Batching Hygiene**: Enforce `mentions_only=true` on idle workers, retire immediately upon `[done]` once landed, route peer-to-peer handoffs without CC-ing `@coordinator` on intermediate steps, and batch coordinator calls (`>= 2.5` tools/turn instead of `1.79` serial turns).
