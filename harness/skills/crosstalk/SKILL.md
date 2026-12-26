---
name: crosstalk
description: Cross-conversation, cross-project, and horizontal succession (/crosstalk) with Desktop/CLI discovery, sanitized batons, and D6 guards.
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

# Native Cross-Conversation & Horizontal Succession Protocol (`/crosstalk`)

`/crosstalk` (`agyis crosstalk`) bridges top-level Antigravity conversations across **Desktop (`antigravity`)**, **CLI (`antigravity-cli`)**, and **registered workspace projects** (`<config_dir>/projects/*.json`) with sanitized baton handoffs, read-only SQLite + RPC discovery, and surface-adaptive UX.

## Table of Contents
1. [Intent Inference and Live Discovery](#1-intent-inference-and-live-discovery)
2. [Tiered Visual UX and Surface Adaptation](#2-tiered-visual-ux-and-surface-adaptation)
3. [Dispatch Priority, D6 Safety Guards, and 4-Way Routing](#3-dispatch-priority-d6-safety-guards-and-4-way-routing)
4. [CLI Palette and Protocol References](#4-cli-palette-and-protocol-references)

## 1. Intent Inference and Live Discovery

| Intent | Trigger Signal | Canonical Command |
| :--- | :--- | :--- |
| **Horizontal Succession** | `70%–90%` runway (`512k`/`1M`), `80+` steps, or fresh-thread request | `agyis crosstalk handoff --new --title "..." --summary "..." --task "..."` |
| **Cross-Project Bridge** | Moving specs, bugs, or contracts to another repo (`Private -> OSS`) | `agyis crosstalk handoff --to <repo> --summary "..." --task "..."` |
| **Discovery & Inspection** | Locating prior Desktop/CLI threads or hydrating truncated steps | `agyis crosstalk list` / `search "<q>"` / `inspect <cid> --steps 20` |
| **Mid-Flight Steering** | Incremental update or unblock signal to an active peer thread | `agyis crosstalk send <cid> "<message>"` |
| **Soft-Archive Hygiene** | Non-destructive thread cleanup (`UpdateConversation` only) | `agyis crosstalk archive <cid>` (`--unarchive` to restore) |

- **Live Discovery First**: Run `agyis crosstalk status --json` to inspect `.agents/artifacts/crosstalk/inbound_<cid>.json`, hop count, and detected surface (`SessionStart` auto-consumes unconsumed inbound batons once). Discover via read-only SQLite (`conversation_summaries.db` FTS5) + live RPC; if loopback returns `sandbox_blocked`, fall back to SQLite + `agy --conversation <id>` without retry loops.

## 2. Tiered Visual UX and Surface Adaptation

- **Tier 1 (Same-Project Read-Only)**: Emit inline clickable pill `[Thread Title](conversation://<id>)` (`harness.ux.conversation_pill`) without widget clutter (plus `customization://` / `sidecar://` pills when relevant).
- **Tier 2 (Multi-Candidate, Succession, Cross-Project, or `Private -> OSS`)**: Render a flush monochrome `<agent-embed>` widget (`<= 450px`) via `agyis crosstalk widget --kind preflight|constellation --artifact-dir <artifactDir> --write`. Review dry-run redaction counters (`secrets_redacted`, `paths_anonymized`, `visibility_crossing`, `hop/max_hops`) and confirm via `ask_question` before `--send`.
- **CLI / Headless Auto-Fallback**: Suppress `<agent-embed>` HTML and `conversation://` noise automatically, emitting plain-Unicode tables and `agy --conversation <id>` commands.

## 3. Dispatch Priority, D6 Safety Guards, and 4-Way Routing

- **Dry-Run Default & Transports**: `handoff` previews dry-run by default (`--ensure-project` registers new repos; `strict=True` forced on `Private -> OSS`); `--send` calls `CreateConversation` (`[CROSSTALK-V1]`) and writes `.agents/artifacts/crosstalk/{inbound,outbound}_<cid>.json`. `send` prioritizes `agentapi` over `SendUserCascadeMessage`.
- **Mandatory D6 Safety Guards**: Enforce 1-based `--hops >= 1` and `MAX_CROSSTALK_HOPS = 2` (`HARD_MAX_CROSSTALK_HOPS = 3`) to bound autonomous multi-hop ping-pong/runaway loops; pass `--reset-custody` (`--reset-hop`) when an operator explicitly authorizes a fresh custody wave (`hop=1`, active cross-project cycle reset, audit lineage preserved, `"custody_reset": true`). Block self-targets, lineage cycles, secrets/CSRF/paths, and any `.dirtyroom/` reference (`dirtyroom_leakage`, `PSL-RE-001`). Never expose `DeleteConversation` (soft-archive only).
- **Zero-Polling & Native Routing Boundary (Rings 1–3)**: Never poll `list`/`inspect`/`status` in loops.
  - **`invoke_subagent`**: Vertical child specialist (`research`/`self` + `[AGYIS-ROLE: <role>]`, `Workspace: "share"`/`"inherit"`).
  - **`/swarm` (`swarm`/`run_workflow`)**: Single-host coordinated multi-worker DAG + blackboard inside an active campaign.
  - **`conversations`**: Native Desktop read-only thread lookup.
  - **`/crosstalk` (`agyis crosstalk`)**: Ring 2 single-host peer discovery across Desktop/CLI/repos, succession (`--new`), cross-project batons (`--to`), and steering (`send`).
  - **`/fleet` (`fleet_*` MCP / `agyis fleet`)**: Ring 3 multi-device SSH Fleet Board with LAN `workspace: "share"` worktrees, zero-token wakeups, and local Gate 2 `fleet_land` (pair with `fleet-ops` for single-shot infra CLI ops and Ring 4 `harvest`).

## 4. CLI Palette and Protocol References

```bash
agyis crosstalk status --json
agyis crosstalk list --project <slug> --surface all --limit 15
agyis crosstalk search "<query>" --json && agyis crosstalk inspect <cid> --steps 20
agyis crosstalk handoff --new --title "Continue" --summary "..." --task "..." --dry-run --json
agyis crosstalk send <cid> "Update" --dry-run && agyis crosstalk archive <cid>
```
- **Wire Schemas & RPC Contracts**: [references/protocol-and-transports.md](references/protocol-and-transports.md)
- **Extended CLI & Transport Notes**: [references/cli-and-routing.md](references/cli-and-routing.md)
