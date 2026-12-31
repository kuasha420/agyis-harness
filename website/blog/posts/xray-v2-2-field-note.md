+++
slug = "xray-v2-2-field-note"
title = "Agyis Harness v2.2 X-Ray: Flagship /fleet and Zero-Waste Context"
date = "2026-12-30"
author = "Arafat Zahan (@kuasha420)"
badge = "Release"
tags = ["Release", "Architecture"]
read_time = "5 min read"
featured = true
era_lock = "xray"
immortal_relic = false
historical_freeze = false
lead = "Stop juggling five SSH tabs and copy-pasting patches between machines. v2.2 X-Ray wraps Linux, macOS Apple Silicon, and Windows 11 into one <code>/fleet</code> control plane inside Antigravity, battle-tested across 7,080 sessions (1.17M steps, 636K tool calls) at a 95.69% KV cache hit."
description = "v2.2 X-Ray unifies Linux, macOS Apple Silicon, and Windows 11 inside one /fleet control plane, backed by 7,080 exported sessions, 95.69% KV cache hit, and 22.66 ms warm code lookups."
og_description = "Native Fleet Board sidecar, 9 fleet_* MCP tools, 40 ms peer wakeups, 95.69% KV cache hit across 5 machines, and -32.1% edit failures in the v2.2 soak."
twitter_description = "Flagship /fleet across Linux, macOS Apple Silicon, and Windows 11, validated across 7,080 sessions, 1.17M steps, and 95.69% KV cache hit."
card_excerpt = "One /fleet control plane across Linux, macOS Apple Silicon, and Windows 11. Real Fleet Board UI, 95.69% KV cache hit, and -32.1% edit errors across 7,080 sessions."
card_cta = "Read field note"

[cover]
dark = "assets/studio/fleet-workstation-dark.webp"
light = "assets/studio/fleet-workstation-light.webp"
alt_dark = "Multi-machine engineering desk at night running Linux, macOS Apple Silicon, and Windows 11 nodes"
alt_light = "Daylight multi-machine engineering desk running Linux, macOS Apple Silicon, and Windows 11 nodes"
xray_native = true

[[stats]]
figure = "7,080"
label = "Exported sessions"
sub = "1.17M steps · 636K calls"

[[stats]]
figure = "95.69%"
label = "Soak KV cache hit"
sub = "999 sessions · 5 machines"

[[stats]]
figure = "-32.1%"
label = "Edit error rate"
sub = "22.66 ms code index"

[[stats]]
figure = "/fleet"
label = "9 MCP tools + CLI"
sub = "40 ms wake · $0 idle"

[[crosslinks]]
href = "../fleet-five-days-five-machines/"
tag = "Field Study"
title = "5 Machines, 999 Sessions"
desc = "Five-day multi-OS soak across Linux, macOS Apple Silicon, and Windows 11 with 9 quota 429s."

[[crosslinks]]
href = "../guardrails-said-no-274-times/"
tag = "Field Study"
title = "The 274 Guardrail Denials"
desc = "Every pre-tool hook block across 81,464 calls, including 17 false denials fixed mid-soak."

[[crosslinks]]
href = "../steering-1164-agent-hours/"
tag = "Field Study"
title = "Steering 1,164 Agent-Hours"
desc = "How 587 human interventions concentrate inside root orchestrators while subagents execute."

[[crosslinks]]
href = "../../xray/"
tag = "Interactive"
title = "X-Ray & Flagship /fleet"
desc = "Explore the 4-Ring Fleet Board, 3-layer read compactor, and 300s cache cliff."
+++

## One /fleet across every machine on your desk {#flagship-fleet}

The moment you own a desktop, a laptop, a handheld, and a couple of cloud sandboxes, single-host `/swarm` hits a brick wall. You start copy-pasting diffs over SSH, losing track of which machine has quota left, and babysitting five separate terminal tabs.

We built **`/fleet`** because we got sick of doing that manually. Type `/fleet` and **Linux, macOS Apple Silicon, and Windows 11** snap into a single control plane inside Antigravity. You get 9 `fleet_*` MCP tools with 1:1 CLI twins (`fleet_add`, `fleet_init_session`, `fleet_kill`, `fleet_land`, `fleet_model`, `fleet_plan`, `fleet_post`, `fleet_read`, `fleet_status`), a native **Fleet Board** sidecar (`sidecar://agyis-harness/fleet_board/`) showing live Topology and hardware bars, and automatic placement with `node="auto"`.

Workers can spin up nested `/swarm` teams, sleep at **$0 idle tokens**, and wake peers in **40 ms** through `PeerWakeupRelay`. Authors edit inside isolated remote worktrees (`workspace: "share"`). When their branch is green, `fleet_land` ships it back to your desk for Gate 2 verification and a GPG-signed merge. Remote hosts and cloud sandboxes never touch your keys.

:::figure dual xray-native dark="../../assets/ui/fleet-board-board-dark.webp" dark_fallback="../../assets/ui/fleet-board-board-dark.jpg" light="../../assets/ui/fleet-board-board-light.webp" light_fallback="../../assets/ui/fleet-board-board-light.jpg" alt_dark="Live Agyis Harness Fleet Board sidecar in dark mode showing active workers and message board" alt_light="Live Agyis Harness Fleet Board sidecar in light mode showing active workers and message board" width="1344" height="756" loading="lazy"
Live Fleet Board message board: every active worker, host assignment, and handoff thread unobstructed inside the sidecar pane.
:::

:::figure dual xray-native dark="../../assets/ui/fleet-board-topology-dark.webp" dark_fallback="../../assets/ui/fleet-board-topology-dark.jpg" light="../../assets/ui/fleet-board-topology-light.webp" light_fallback="../../assets/ui/fleet-board-topology-light.jpg" alt_dark="Real Fleet Board Topology view in dark mode connecting Linux, macOS Apple Silicon, and Windows 11 nodes" alt_light="Real Fleet Board Topology view in light mode connecting Linux, macOS Apple Silicon, and Windows 11 nodes" width="1344" height="756" loading="lazy"
Live Fleet Board Topology: every machine, role, and peer link visible inside one sidecar pane.
:::

## Receipts from 7,080 real sessions {#empirical-proof}

We do not run toy benchmarks and call it a day. The freshly exported post-backfill corpus covers **`7,080` sessions**, **`1,168,351` steps**, **`636,416` tool calls** (`2.86%` adjusted error rate after separating `1,796` benign exit-1 probes and `526` truncated-output false errors), **`9,382` interventions**, and **`138` Titans** (`29.01B+` tokens, `93.59%` all-time KV cache hit).

During the 5-day post-`v2.1.6` soak (`999` sessions across 5 live machines), fleetwide KV cache hit stayed at **`95.69%`** (`>95.1%` on every single box), autonomy jumped to **`230.69` steps/intervention** (`+33.8%` vs Regent), **`edit_file` error rate dropped `-32.1%`**, and `98.2%` Gemini-first routing kept quota 429s down to **`9`** (`0` on all 4 remote machines). Repeat `agyis audit extract` runs also plunged from `2m25s` to **`0.38s` (381x faster)**.

## Stop paying to re-read files that never changed {#read-and-code}

Before v2.2, `read_file` was quietly eating most of our tool-output budget, and nearly one in three reads pulled back a file nobody had touched. We fixed that with a pure-stdlib 3-layer compactor that runs with zero LLM cost:

- **Unchanged reads:** collapse to a dedup stub (**-99.52%** bytes).
- **Changed files:** emit a tight unified diff (**-97.79%** bytes).
- **Unsliced code over 16 KB:** fold into an AST outline (**-83.19%**; `475` live `AGYIS:AST_FOLD` markers fired during the soak).

Explicit line slices pass straight through raw, and a back-to-back re-read always gives you the full file. Pair it with `agyis code`, a local SQLite+FTS5 index answering outline, symbol, reference, and slice queries in **`22.66 ms`** warm.

## Release-era themes that keep history intact (ADR-036) {#release-eras}

Every major release ships with its own visual era so old field notes stay anchored in the moment they were written. All 6 paired Desktop themes live inside `themes/`.

- **Orbital Aegis:** Neutral baseline that unlocked surfaces return to on maintenance releases.
- **Crimson Regent (v2.1):** Permanently locked on `/regent/` and its field notes.
- **Phosphor X-Ray (v2.2):** Active default across unlocked pages and permanently locked on `/xray/` and this post.

## Go deeper: the three v2.2.0 GA war stories {#companion-studies}

- **[5 Machines, 999 Sessions, 9 Rate Limits](../fleet-five-days-five-machines/):** Per-machine telemetry and every cross-OS bug we squashed before GA.
- **[The 274 Times Our Own Guardrails Said No](../guardrails-said-no-274-times/):** Every pre-tool hook block, including the 17 false denials we fixed mid-soak.
- **[How Humans Actually Steer 1,164 Agent-Hours](../steering-1164-agent-hours/):** Why steering clusters in root orchestrators while subagents run hands-off.

## Try X-Ray in two minutes {#try-it}

```sh
/fleet
agyis fleet onboard
agyis fleet status
agyis code outline harness/hooks/read_ledger.py
agyis audit prefix
```

{.mono-status} Standalone `agyis fleet onboard` works on Linux, macOS Apple Silicon &amp; Windows 11 with zero `knot-mesh` requirement (fail-open LAN mDNS/Bonjour + SSH diagnostics). Backed by `4,060` hermetic tests across `317` modules.
