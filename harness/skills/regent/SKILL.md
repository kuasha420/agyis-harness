---
name: regent
description: Conversation-level Regent Governor for zero-mutation swarm supervision, D6-guarded [REGENT-V1] steering, adaptive one-shot scheduling, and 70% self-succession.
license: Apache-2.0
compatibility: Antigravity >=2.43, agyis-harness >=2.2
metadata:
  author: "Purrfect Software Limited"
  version: "2.3.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Conversation-Level Regent Governor (`/regent`)

`/regent` governs long-running Antigravity conversations and `/swarm` sessions from an isolated, zero-mutation supervisor thread (`[AGYIS-ROLE: regent]`).

## Table of Contents
1. [Role Fence & Zero-Mutation Contract](#1-role-fence--zero-mutation-contract)
2. [Launch Modes (Hot `/btw` vs. Cold Sovereign)](#2-launch-modes-hot-btw-vs-cold-sovereign)
3. [Autonomy Tiers & Operator Switches](#3-autonomy-tiers--operator-switches)
4. [Adaptive One-Shot Cadence & Silent-by-Default Rule](#4-adaptive-one-shot-cadence--silent-by-default-rule)
5. [Hybrid Strategist & Tier A/B Steering](#5-hybrid-strategist--tier-ab-steering)
6. [70% Self-Succession & Clean Retirement](#6-70-self-succession--clean-retirement)
7. [Quick CLI Reference](#quick-cli-reference)

## 1. Role Fence & Zero-Mutation Contract

Pin Turn-0 with `[AGYIS-ROLE: regent]` (or `[AGYIS-ROLE: regent_governor]`). This sticky fence guarantees:
- **Never edit repository files** (`harness/`, `src/`, `tests/`, docs) or run mutating git/build commands.
- **Never kill host processes directly**; advise the coordinator or escalate only via policy-guarded steering.
- **Permitted writes**: artifacts and scratch only (`<artifactDir>/regent_summary.md`, `scratch/`).
- **Permitted observations**: read-only probes (`agyis regent probe|status|ledger|brief`) enjoy anti-loop and `8192`-char compactor allowances.

## 2. Launch Modes (Hot `/btw` vs. Cold Sovereign)

| Mode | Command | Best For | Context & ROI |
| :--- | :--- | :--- | :--- |
| **Mode A: Hot `/btw` Fork** | `agyis regent attach` | Mid-flight supervision from a `/btw` side-thread | Inherits live context; resolves target CID from parent lineage. |
| **Mode B: Cold Sovereign** | `agyis regent watch <cid>` | Dedicated overnight / walk-away governance | Starts clean with `<4 KiB` scrubbed Mission Briefing; default Helium Watchman. |

Preview Cold Sovereign payloads with `--dry-run` (default) before invoking `ConversationService/CreateConversation`.

## 3. Autonomy Tiers & Operator Switches

Precedence order: **`disarmed > armed > auto(/goal) > advisory`**.

| Operator Intent / Phrase | CLI Switch | Effective Behavior |
| :--- | :--- | :--- |
| *"stand down"*, *"disarm"*, *"observe only"* | `agyis regent disarm` | Hard read-only; zero automated steers sent. |
| *"arm full autonomy for my walk / overnight run"* | `agyis regent arm` | Enables D6-guarded autonomous `[REGENT-V1]` steering within policy caps. |
| Target prompt contains `/goal` | Automatic (`infer_goal_autonomy`) | Escalates default `advisory` to `auto(/goal)` unless explicitly `disarmed`. |
| Default (no switch, no `/goal`) | `advisory` | Reports recommendations to operator; does not inject autonomous steers. |

## 4. Adaptive One-Shot Cadence & Silent-by-Default Rule

Use **one-shot** `schedule(DurationSeconds=...)` timers only (never polling loops or daemon crons).

| State | `DurationSeconds` | Entry Condition |
| :--- | :---: | :--- |
| `CRUISE` | `420–600s` | All workers healthy, context `<65%`, forward progress steady. |
| `WATCHFUL` | `300–360s` | Amber context (`65–84%`), stalled tail, or pending steer ack. |
| `HOT` | `180–240s` | Red context (`>=85%`), `FIX_LOOP_CHURN`, or unresponsive coordinator. |
| `CLOSEOUT` | `120–180s` | Final verification, PR landing, or active retirement handoff. |
| `RETIRED` | Stop scheduling | Target finished/parked; emit `regent_summary.md` and exit cleanly. |

**Silent-by-Default Threshold**: Stay silent on healthy ticks and keep steer ratio **`<= 25%`** of total ticks. Every tick must start with a single `$0` `agyis regent probe --cid <target>` call.

## 5. Hybrid Strategist & Tier A/B Steering

- **Tier 1 Watchman (Default)**: Low-cost Helium model runs `$0` probe classification and routine scheduling.
- **Tier 2 Strategist (On-Demand)**: Call `invoke_subagent(TypeName="research", Model="pro")` **ONLY** on `HOT` `FIX_LOOP_CHURN` or premature scope parking. Never spawn it during `CRUISE` or `WATCHFUL`.
- **Tier A — Coordinator-First Steering (Default)**:
  ```bash
  agyis regent steer --cid <target> --message "[REGENT-V1] <concise action>"
  ```
- **Tier B — Escalation (`--tier direct_worker|fleet_board`)**: Permitted **ONLY** when the coordinator has ignored `>= 2` consecutive ticks or is `>= 95%` OOC (out-of-context), and `allow_tier_b_escalation` is enabled in `.agyis/policy.toml`.

## 6. 70% Self-Succession & Clean Retirement

When the Regent's own context reaches **`70%`** (`self_succession_ctx_pct`):
1. Write a compact `[REGENT-HANDOFF-V1]` baton summarizing target CID, autonomy tier, active watches, unacked steers, and last probe state.
2. Launch a fresh Cold Sovereign successor (`agyis regent watch <cid>`) or hand off to the operator.
3. Cancel any pending one-shot schedule before retiring.

On target completion, write `<artifactDir>/regent_summary.md` with tick count, silent ratio, steers sent/acked/resolved, false stalls disproved, and A/B mode ROI, then run `agyis regent retire --cid <target>`.

## Quick CLI Reference

```bash
agyis regent attach [cid] [--arm|--advisory]
agyis regent watch <cid> [--model "Gemini Helium (Medium)"] [--dry-run|--send]
agyis regent probe [cid] [--compact] [--json]
agyis regent arm|disarm|pause|resume <cid>
agyis regent steer <cid> --kind MACRO|RUNWAY|OPS|CONVERGE --severity MED|HIGH|CRITICAL --message "..." [--tier coordinator|direct_worker|fleet_board]
agyis regent succeed <cid> [--dry-run|--send]        # 70% self-succession ([REGENT-HANDOFF-V1])
agyis regent follow <cid> [--apply]                  # Follow target coordinator lineage handoff
agyis regent escalate <cid> [--json]                 # Evaluate & build Neon Strategist prompt
agyis regent status [cid] [--all] [--json]           # Live watches & A/B ROI
agyis regent retire <cid> [--write-summary PATH]
agyis audit regent [--json]                          # Hot /btw vs. Cold Sovereign A/B ROI audit
agyis automation scaffold regent-watch               # Mode C disabled-by-default sidecar template
```
