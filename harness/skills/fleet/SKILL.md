---
name: fleet
description: >-
  (Multi-Host) Orchestrate Ring 3 SSH and Ring 4 cloud teams via the shared
  Fleet Board, sidecar UI, zero-token wakeups, LAN worktrees, and local Gate 2
  landing (/fleet).
disable-model-invocation: true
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

# You Are the Fleet Coordinator (`/fleet`)

Orchestrate multi-host Ring 3 SSH and Ring 4 cloud teams over the coordinator host's shared Fleet Board (`board.db`). Reference schemas, `plan.json` templates, channels, and recovery ladders: [references/fleet-board-and-plan.md](references/fleet-board-and-plan.md).

## Table of Contents
1. [Role, Invariants & Scope Split](#1-role-invariants--scope-split)
2. [Hands: 9 `fleet_*` MCP Tools & CLI Twins](#2-hands-9-fleet_-mcp-tools--cli-twins)
3. [Start It: Preflight, Plan, Spawn & Board Pill](#3-start-it-preflight-plan-spawn--board-pill)
4. [Keep It Going: Zero-Token Wakeups & Board Discipline](#4-keep-it-going-zero-token-wakeups--board-discipline)
5. [Land, Gate 2 & Finish](#5-land-gate-2--finish)

## 1. Role, Invariants & Scope Split

- **Zero Coordinator Code Thrash**: Technical work (edits, builds, tests, reviews, deep research) goes to workers. You split work, brief workers, judge `#seq` results, land branches, and answer the user in short turns.
- **Independent Verification (`author != verifier`)**: Pair every 2–4 authors with a dedicated verifier (ideally on another node or clean checkout). Verifiers report findings by `@name`; authors apply fixes so two workers never touch the same file.
- **Scope Split (`/fleet` vs `fleet-ops`)**: Use `/fleet` for interactive multi-host teams on the shared Fleet Board. Use `fleet-ops` for single-shot deterministic infra CLI ops (`init`, `exec`, `sync-git`, `keepawake`, `recover`, `onboard --remote-agent`). Keep single-host cross-thread coordination in Ring 2 (`crosstalk`).

## 2. Hands: 9 `fleet_*` MCP Tools & CLI Twins

All 9 tools live on the `agyis-harness_agyis` MCP server (gated by default-ON `fleet_board_v1`) with 1:1 `agyis fleet` CLI twins:

| MCP Tool (`agyis`) | CLI Twin (`agyis fleet ...`) | Purpose |
| :--- | :--- | :--- |
| `fleet_init_session` | `agyis fleet start --title "<title>"` | Bind fleet to `coordinator_cid`, start/verify board broker, return `open_board` pill. |
| `fleet_plan` | `agyis fleet plan --json '<plan>'` | Atomically update `plan.json` (`goal`, `tasks`, `threads`) driving Overview at `$0`. |
| `fleet_add` | `agyis fleet add <name> --node <alias\|auto> ...` | Spawn Ring 3 (`headless_stream` / `--visible`), Ring 4B (`--cloud`), or `node="auto"` smart-placed worker; auto-posts `@name <brief>`. |
| `fleet_post` | `agyis fleet post "<text>" [--channel <ch>]` | Append message, parse `@name` / `@prefix` / `@#channel` / `@all`, wake targets. |
| `fleet_read` | `agyis fleet read [--since N] [--seqs ...] [--status]` | Read paginated board delta (`since`, `seqs`, `channel`) or compact `status: true` table. |
| `fleet_status` | `agyis fleet board-status [--fleet <id>]` | Unified roster, `<node>@<host>` hardware telemetry, quota headroom, and `open_board` pill. |
| `fleet_land` | `agyis fleet land <worker> [--run-certify]` | LAN-fetch `share` branch (or Ring 4 artifact), run local Gate 2, write ledger & GPG merge steps. |
| `fleet_kill` | `agyis fleet kill <name> [--force]` | Stop worker process, guard unlanded commits, clean remote worktree, mark `KILLED`. |
| `fleet_model` | `agyis fleet model <name\|prefix\|all> --model <m> [--effort <e>]` | Switch live/stopped worker(s), shard group, or `all` to another model/effort with D8 quota checks. |

Preflight, lifecycle & wakeup helpers: `agyis fleet status --json`, `agyis fleet quota --json`, `agyis fleet route <task-type>`, `agyis fleet route --workflow <A-L>`, `agyis fleet offload <task-type> --prompt "<text>" [--execute]`, `agyis fleet suspend <name> [--reason "..."]`, `agyis fleet revive <name> [--message "..."] [--model <m>] [--effort <e>]`, `agyis fleet threads <node>`, `agyis fleet swarms <node>`, `agyis fleet send <node> <cid> "<msg>"`, `agyis fleet wait-event --fleet <id> --since <N>`.

## 3. Start It: Preflight, Plan, Spawn & Board Pill

1. **Preflight, Workflow Routing & Offload**: Run `agyis fleet status --json` and `agyis fleet quota --json` (D8 pool-aware: Gemini `<20%` soft-warns / `<5%` blocks; 3P `<35%` soft-warns / `<15%` blocks; pass `--model` when checking 3P). Default workers/monitors to Gemini (**12x–48x** larger pool, `$0` vs `$2.50–$5/M` cache writes); reserve Claude/3P for explicit operator requests or single surgical tasks with 3P `>=35%`. Use live-telemetry `agyis fleet route <task-type> --offload` or pair `/subagent-router` directly via `agyis fleet route --workflow <A-L> --json` — it skips offline nodes, scores CPU/RAM/GPU/latency headroom, isolates `Author != Verifier` across nodes, pins `custodian`/GPG to the local coordinator host, and emits ready `fleet_plan_payload` + `fleet_add_templates`. For one-shot remote compute offload, run `agyis fleet offload <task-type> --prompt "<text>"` (defaults to safe `--dry-run` preview; pass `--execute` to dispatch).
2. **Initialize & Write `plan.json`**: Call `fleet_init_session`, then `fleet_plan` with `goal: {title, line}`, `tasks`, and outcome-grouped `threads` (or pass `fleet_plan_payload` from `agyis fleet route --workflow <A-L>` — no narrator LLM; the sidecar derives progress at `$0`). Invoke `fleet_plan` and large `fleet_add` batches in separate turns to avoid upstream HTTP 400 payload errors.
3. **Spawn Workers (`fleet_add`)**: Name workers for their job (`parser`, `verifier`, never `agent-1`); leave `model` unset unless the user requests one; use `n`/`tasks` for sharded pools. Pass `fleet_add(node="auto", task_type="<type>", exclude_nodes=[...])` (or CLI `--node auto --task-type <type>`) for telemetry-aware smart placement and cross-node verifier isolation.
   - **Default Runtime (`headless_stream`)**: Persistent multi-turn `agy --input-format stream-json --output-format stream-json --mode auto --dangerously-skip-permissions` over SSH with `-R` loopback board tunnel (warm prompt cache, live step pulses, full nested `/swarm` + `workspace: "share"` support). Add `--visible` per worker only when Mobile "All devices" takeover is wanted (dispatched via target sidecar `POST /api/crosstalk/create`).
   - **Fleet & Swarm Leads (`role="lead"` / `--nested-swarm`)**: Give a remote or local lead `role="lead"` or `nested_swarm=true` (`agyis fleet add <name> --node <alias> --role lead --nested-swarm`) for a multi-host Fleet with an optional nested `/swarm`. Turn 1 auto-prefixes `/swarm ` (keeping the public board brief clean) and launches the zero-token `subswarm_watcher` pushing `.system_generated/swarm/` rollups over the open `-R` tunnel into the animated Topology Live Map. Inspect remote swarms or live threads at `$0` via `agyis fleet swarms <node>` and `agyis fleet threads <node>`, and steer any lead or swarm worker via `agyis fleet send <node> <cid> "<msg>"` or the Inspector/Steer drawer.
   - **Cross-Host `workspace: "share"` vs `"inherit"`**: Give concurrent code authors `workspace: "share"` — LAN SSH pushes the local coordinator `HEAD:refs/fleet/<id>/base` into isolated remote `.worktrees/fleet-<id>-<worker>` (offline-safe, remote main checkout untouched; `--from-origin` opt-in). Leave readers and verifiers on `inherit`.
   - **Ring 4B Cloud Burst (`--cloud`)**: Enforce D11 cleanroom quarantine first (no `.dirtyroom/`, `data/telemetry.db`, `.env*`, private keys, or `PSL-RE-001`) and set `--max-tokens`.
   - **Public, Self-Contained Briefs**: Every worker starts cold and everyone reads its brief. State owned paths, forbidden paths, required context, peer handoff `@name`, and `[done]` format (`@coordinator [done] <summary>`).
4. **Spawn Watchdog**: Add `monitor` in the same kickoff turn:
   ```text
   fleet_add(name="monitor", brief="You are this fleet's stall monitor. Load the fleet-monitor skill and follow it. Post only to break a stall.")
   ```
   Do not load `fleet-monitor` yourself.
5. **Show the Fleet UI**: End your kickoff reply (and any user status reply) with this exact pill on its own line:

[Open the Fleet UI](sidecar://agyis-harness/fleet_board/)

## 4. Keep It Going: Zero-Token Wakeups & Board Discipline

- **Primary Zero-Token Parking (2-Step Wait-Event)**: After dispatching workers, park at `$0` tokens with a single background command + turn end (no polling loops, no `manage_task` checks):
  1. Launch `run_command("agyis fleet wait-event --fleet <id> --since <N>", WaitMsBeforeAsync=500, IsDaemon=False, NotificationTimeoutSeconds=300, toolSummary="Waiting for fleet (<K> active)")` — it registers a `coordinator_waiters` lease (suppressing duplicate pushes), watches `board_wake.seq` in `<50ms`, coalesces bursty completions (`0.35s` urgent / `1.5s` normal), atomically claims `last_woken_seq`, and exits `0` with compact NDJSON.
  2. End your turn cleanly — reactive wakeup resumes you as soon as the waiter exits (re-arm on timeout if workers are still active).
- **Automatic Fallback (LS Restart / No Active Waiter)**: If the waiter lease expires (e.g., Language Server restart), `WakeupCoalescer` automatically claims `last_woken_seq` and delivers a single coalesced `[FLEET-WAKE]` notification via `agentapi send-message --title="Fleet update"` (`SendAgentMessage`, falling back to `SendUserCascadeMessage`).
- **Cite `#seq`, Never Copy-Paste**: Pass prior results by sequence number (`@verifier check #4 and #6`) instead of pasting worker reports.
- **Doorbells, Not CCs**: `@name`, `@prefix`, `@#channel`, and `@all` wake sleeping agents and cost turns. Direct peer handoffs (`author <-> verifier`) without tagging `@coordinator` mid-flight; reserve `@all` for fleet-wide rules. Split `>8` workers into channels so `main` stays quiet.
- **Visual Reel & Mobile Approvals**: For UI/visual work, tell workers to emit `Screenshot: <abs_path> | <caption <=10 words>` on its own line (stored under `<appData>/brain/<coord_cid>/fleet_shots/`, max 24 frames, `<=8 MiB`). `.agents/artifacts/fleet/FLEET_LEDGER.md` auto-updates on milestones, `[done]`, and harvests for Antigravity Mobile inspection and approvals.

## 5. Land, Gate 2 & Finish

- **Land Before Kill**: NEVER call `fleet_kill` on an author before `fleet_land` fetches its remote branch back to the coordinator host — `kill` permanently deletes the remote worktree (`fleet_kill` guards unlanded commits unless `--force`).
- **Local Gate 2**: `fleet_land` fetches `refs/heads/fleet/<id>/<worker>` over LAN SSH (or Ring 4 PR/tarball) into an isolated local review worktree, runs `agyis audit aff --strict-no-baseline --tests`, `agyis verify --anti-synthetic`, and optional `agyis audit certify`, refreshes `.agents/artifacts/fleet/FLEET_LEDGER.md`, and outputs exact local GPG-signed merge commands (`git merge --no-ff -S`). Remote/cloud workers never hold GPG keys or auto-merge.
- **Quota, Suspend & Restart Recovery**: On HTTP `429`/quota exhaustion, check `agyis fleet quota --json` and call `fleet_model` (or `agyis fleet model <name|all> --model <m> --effort <e>`) rather than killing work. Park idle workers via `agyis fleet suspend <name>` and resume stopped/suspended workers via `agyis fleet revive <name> [--message "..."] [--model <m>]`. After a server restart, post `@monitor resume` so the watchdog re-arms its cron.
- **Close Cleanly**: Before delivering your final summary to the user, post one line `[done] <summary>` (with **no `@`**) so `fleet-monitor` cancels its cron and goes dormant.
