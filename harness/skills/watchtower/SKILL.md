---
name: watchtower
description: On-demand Watchtower v2 fleet triage, Local Gemma LiteRT $0 macro verdicts, Regent Cockpit HUD, and D6-guarded auto-heal (/watchtower).
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.1
metadata:
  author: "Purrfect Software Limited"
  version: "2.1.2"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Watchtower v2 Fleet Observatory & Auto-Heal (`/watchtower`)

`/watchtower` equips agents to inspect live Antigravity fleet health (`P0`/`P1`/`P2`/`Retired`), synthesize `$0`-cost Local Gemma LiteRT macro verdicts, surface the Regent Cockpit HUD, and run D6-guarded `/crosstalk` auto-heal on demand.

## Table of Contents
1. [When to Use `/watchtower` & MCP Tool Matrix](#1-when-to-use-watchtower--mcp-tool-matrix)
2. [Holistic Watchtower Refresh & Live Rollups](#2-holistic-watchtower-refresh--live-rollups)
3. [Reliable Lazy-MCP Invocation Protocol](#3-reliable-lazy-mcp-invocation-protocol)
4. [D6-Guarded Auto-Heal & Local Gemma LiteRT](#4-d6-guarded-auto-heal--local-gemma-litert)
5. [CLI Palette & Protocol Reference](#5-cli-palette--protocol-reference)

## 1. When to Use `/watchtower` & MCP Tool Matrix

Invoke Watchtower on demand for fleet triage, failed `systemd --user` checks, `telemetry.db` lag, disk pressure, 24h token/cache-hit/Vibe/Psychosis telemetry, active repos/worktrees, Ring 3/4 fleet rollups, or Cockpit UI inspection.

| MCP Tool (`agyis-harness_agyis`) | Parameters | Purpose |
| :--- | :--- | :--- |
| `get_watchtower_state` | `refresh: false\|true` | Zero-token live triage (`P0`/`P1`/`P2`/`Retired`), failed `systemd --user` units, `telemetry.db` lag, disk pressure, 24h tokens/cache-hit, Vibe/Psychosis scores, `fleet_cloud` (`board_summary` + `sub_swarms` + Ring 3/4), and auto-heal ledger. |
| `run_watchtower_brief` | `refresh: false\|true`, `backend: "auto"\|"litert"\|"local_openai"\|"gemini_api"\|"heuristic"` | Synthesize & persist a `$0`-cost personalized Local Gemma LiteRT, warm local OpenAI, opt-in Gemini API Free Tier Gemma 4, or deterministic macro verdict into `macro_verdict.json`. |
| `open_trajectory_hud` | `tab: "fleet"\|"fleet_cloud"\|"trajectory"\|"re"\|"mcp"\|"obligations"\|"policy"`, optional `cid` | Surface the Regent Cockpit / Watchtower UI on the exact tab requested. |
| `show_mcp_savings_card` | optional `cid` | Emit a compact inline conversation card summarizing MCP output pruning savings. |
| `show_obligation_card` | optional `workspace` | Emit a compact inline conversation card summarizing REA obligation ledger coverage. |

## 2. Holistic Watchtower Refresh & Live Rollups

- **Separated Observatory Tabs (`Alt+1–6` on `:40624` / `Alt+1–7` in Regent Cockpit)**:
  - **`Pulse & DAG`** (`data-tab="fleet"`): Zero-token live triage feed (`P0`/`P1`/`P2`/`Retired`), Workflow Barrier DAG, and Local Subagents & Sessions (`/api/watchtower/fleet`).
  - **`Fleet & Cloud`** (`data-tab="fleet_cloud"`): Unified Fleet & Swarm Summary, Shared Quota & 3P `300s`-TTL / `fork` cold-prefill governance, Ring 3 physical nodes (`fleet_nodes.json` with CPU/RAM/DSK micro-bars), and Ring 4A/4B jobs + local Gate 2 ledger (`/api/v2/watchtower/state`).
- **KPI #6 (`Active Sessions`)**: Top summary bar (`Conversations`, `RE Named`, `Open Unknowns`, `MCP Saved`, `Obligations`, **`Active Sessions`**) surfaces `fleet_active_count` (conversations/subagents active within `900s`).
- **Read-Only `board_summary` + `sub_swarms` Rollup**: Strictly read-only, fail-open ingestion of persistent WAL `board.db` (`active_fleets`, `working_members`, `latest_fleet_title`) and local Desktop/CLI `.system_generated/swarm/` rollups (`active_subswarms`, `active_subworkers`, per-swarm chips) — zero synthetic devices or jobs.
- **Persistent `Open Fleet Board` Header Pill**: Pinned in both `:40624/watchtower` and Regent Cockpit headers with a live status dot and `<F>F · <S>S` (plus `<online>/<total>` nodes) badge linking to `sidecar://agyis-harness/fleet_board/`.
- **Porcelain Carmine Light Theme, Motion & Regent Spirit**: Header toggle switches between default **Obsidian Crimson** (`#0B0709`, dark) and **Porcelain Carmine** (`#FAF5F6`, `data-theme="light"`), honoring `prefers-reduced-motion: reduce`, zero-`innerHTML` DOM rendering, and keeping the playful **Vibe** & **AI Psychosis** (`calm`/`elevated`/`singularity` pinnable card) Regent identity intact.

## 3. Reliable Lazy-MCP Invocation Protocol

1. **Read Schema Before Calling**: Read `<appDataDir>/mcp/agyis-harness_agyis/<tool>.json` first so arguments match the exact schema, then invoke:
   ```text
   call_mcp_tool(ServerName="agyis-harness_agyis", ToolName="<tool>", Arguments={...})
   ```
2. **Cache-First Cadence**: Prefer `refresh: false` on first inspection to reuse the 60s cached slow scan plus 5s live strip (`live`, `macro`, `dispatches`). Pass `refresh: true` only after remediating a fault or verifying fresh state.
3. **Zero Polling (`PSL-INV-004`)**: Never poll Watchtower MCP tools or CLI snapshots in loops. Perform one bounded inspection, act or report, and wait for operator input or reactive wakeup.
4. **Graceful Offline / Disabled-Flag Fallback**: If MCP is unreachable or flag-gated, fall back cleanly to the installed CLI or enable the required flags:
   ```bash
   agyis gui --watchtower --json
   agyis gui --watchtower --gemma-brief --json
   agyis flags enable watchtower_v2 && agyis flags enable interactive_cockpit_mcp
   ```

## 4. D6-Guarded Auto-Heal & Local Gemma LiteRT

- **Strict Auto-Heal Allowlist**: Autonomous dispatch accepts **ONLY** `tier == "p0"` AND `kind in ("health", "env")` AND `remediation.eligible == True` (e.g. failed critical `systemd --user` unit, `telemetry.db` stall, low disk space). All `repo` WIP and `thread` items are hard-rejected.
- **Dry-Run First & Operator Confirmation**: Always run a D6 dry-run preflight first and inspect `secrets_redacted`, `paths_anonymized`, `blocked_categories`, and `hop/max_hops` before confirming with the operator to run `--send` or `--arm`:
  ```bash
  agyis crosstalk autoheal --dry-run --json
  agyis crosstalk autoheal --item <id> --dry-run --json
  ```
- **Circuit Breaker & Ledger Hygiene**: `dispatch_policy.json` defaults to `armed=False` (`dry_run`), with 2h cooldown (`cooldown_s: 7200`), 3/day cap (`max_daily_per_id: 3`), and `max_hops: 2`. Dispatched P0s auto-reconcile to `RESOLVED` once cleared.
- **`$0`-Cost Local Gemma LiteRT Hierarchy**: `run_watchtower_brief` (`backend="auto"`) selects in order:
  1. **Warm Local OpenAI Loopback** (`litert-lm serve` at `http://127.0.0.1:9379/v1` or Ollama / llama.cpp at `http://127.0.0.1:11434/v1` when running — avoids cold init and VRAM contention).
  2. **Local Gemma LiteRT CLI** (`gemma4-e4b` / `gemma4-26b` `.litertlm` via `litert-lm` + `AGYIS_LITERT_MODEL_PATH` or `.agyis/policy.toml` `[local_llm].litert_model_path`) — zero cloud tokens, offline on-device synthesis.
  3. **Deterministic `$0` Heuristic Fallback** — guaranteed structured `macro_verdict.json` when no local runtime is installed.
  - **Opt-In Cloud Gemma 4 (`backend="gemini_api"`)**: Explicitly invokes `gemini-api` CLI for `gemma-4-26b-a4b-it` / `gemma-4-31b-it` with `--store=false`. **Never auto-selected** (Gemini Developer API serves Gemma 4 on Free Tier only, where Google may use prompts/outputs to improve products).

## 5. CLI Palette & Protocol Reference

```bash
agyis gui --watchtower --json                         # Live watchtower.v2 JSON snapshot
agyis gui --watchtower --gemma-brief --json           # Synthesize & persist $0 macro_verdict.json
agyis gui --watchtower-service status                 # Opt-in agyis-watchtower.service (:40624)
agyis crosstalk autoheal --dry-run --json             # Mandatory D6 preflight for health/env P0s
agyis crosstalk autoheal --send --json                # Operator-confirmed one-shot dispatch
agyis crosstalk autoheal --arm | --disarm | --pause | --resume
agyis flags status                                    # Verify watchtower_v2 & interactive_cockpit_mcp
```

Detailed MCP call payloads, `watchtower.v2` / `macro_verdict.json` schemas, D6 policy transitions, and Local Gemma LiteRT setup: [references/mcp-and-autoheal.md](references/mcp-and-autoheal.md).
