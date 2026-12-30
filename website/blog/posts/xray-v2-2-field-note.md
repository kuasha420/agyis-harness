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
lead = "v2.2 X-Ray turns every machine on your desk and your cloud sandboxes into one coordinated <code>/fleet</code> inside Antigravity. Proven across 6,978 exported sessions (1.15M steps, 29.01B+ tokens), silent hooks hit 95.69% KV cache hit, cut edit errors by 32.1%, and kept 98.2% of soak runs Gemini-first."
description = "v2.2 X-Ray unifies Linux, macOS Apple Silicon, and Windows 11 inside one /fleet control plane, backed by 6,978 exported sessions, 95.69% KV cache hit, and 22.66 ms warm code lookups."
og_description = "Native Fleet Board sidecar, 9 fleet_* MCP tools, 40 ms peer wakeups, 95.69% KV cache hit across 5 machines, and -32.1% edit failures in the v2.2 soak."
twitter_description = "Flagship /fleet across Linux, macOS Apple Silicon, and Windows 11, validated across 6,978 sessions, 1.15M steps, and 95.69% KV cache hit."
card_excerpt = "Coordinate Linux, macOS Apple Silicon, and Windows 11 through /fleet and 9 fleet_* MCP tools, proven across 6,978 sessions at 95.69% KV cache hit."
card_cta = "Read field note"

[cover]
dark = "assets/art/art-xray-showcase.webp"
light = "assets/art/art-xray-showcase-light.webp"
alt_dark = "Radiographic optical tomography plate representing Agyis Harness v2.2 X-Ray"
alt_light = "Clinical lightbox optical tomography plate representing Agyis Harness v2.2 X-Ray"
xray_native = true

[[stats]]
figure = "6,978"
label = "Exported sessions"
sub = "1.15M steps · 29.01B+ tok"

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

## Meet /fleet: one team across every machine you own {#flagship-fleet}

Single-host `/swarm` hits a wall the moment you own a desktop, a laptop, a GPU rig, and cloud sandboxes. You end up juggling terminals, copying patches, and guessing which machine still has quota left.

Type `/fleet` and everything snaps into one control plane across **Linux, macOS Apple Silicon, and Windows 11**. You get 9 `fleet_*` MCP tools with 1:1 CLI twins (`fleet_add`, `fleet_init_session`, `fleet_kill`, `fleet_land`, `fleet_model`, `fleet_plan`, `fleet_post`, `fleet_read`, `fleet_status`), a native **Fleet Board** sidecar (`sidecar://agyis-harness/fleet_board/`) showing live Topology and hardware bars, and smart placement with `node="auto"`. Workers can lead nested `/swarm` teams, park at **$0 idle tokens**, and wake peers in **40 ms** via `PeerWakeupRelay`.

Authors edit in isolated remote worktrees (`workspace: "share"`). When a branch is ready, `fleet_land` brings it back to your desk for Gate 2 verification and GPG-signed merge. Remote hosts and cloud sandboxes never touch your keys.

:::figure dual xray-native dark="../../assets/art/art-xray-fleet.webp" dark_fallback="../../assets/art/art-xray-fleet.jpg" light="../../assets/art/art-xray-fleet-light.webp" light_fallback="../../assets/art/art-xray-fleet-light.jpg" alt_dark="4-Ring Fleet Beamline radiographic diagram spanning Ring 1 Inward through Ring 4 Cloud Burst" alt_light="Clinical lightbox 4-Ring Fleet Beamline diagram spanning Ring 1 Inward through Ring 4 Cloud Burst" width="1344" height="756" loading="lazy"
The 4-Ring Fleet Beamline links Inward sessions, zero-SSH Crosstalk, LAN Fleet workstations, and cleanroom-gated Cloud Bursts.
:::

## Proven across 6,978 exported sessions {#empirical-proof}

The freshly exported post-backfill corpus covers **`6,978` sessions**, **`1,150,955` steps**, **`626,682` tool calls** (`2.86%` adjusted error rate after separating `1,762` benign exit-1 probes and `514` truncated-output false errors), **`9,286` interventions**, and **`137` Titans** (`29.01B+` tokens, `93.59%` all-time KV cache hit).

During the 5-day post-`v2.1.6` soak (`999` sessions across 5 live machines), fleetwide KV cache hit reached **`95.69%`** (`>95.1%` on every machine), autonomy hit **`230.69` steps/intervention** (`+33.8%` vs Regent), **`edit_file` error rate dropped `-32.1%`**, and `98.2%` Gemini-first routing kept quota 429s down to **`9`** (`0` on all 4 remote machines). Repeat `agyis audit extract` runs also dropped from `2m25s` to **`0.38s` (381x faster)**.

## Stop paying to re-read the same files {#read-and-code}

Before v2.2, `read_file` made up most of our tool output volume, and nearly one in three reads pulled back an unchanged file. A pure-stdlib 3-layer compactor fixes that with zero LLM cost: unchanged reads shrink to a dedup stub (**-99.52%**), changed files send a compact unified diff (**-97.79%**), and unsliced code files over 16 KB fold into an AST outline (**-83.19%**; `475` live `AGYIS:AST_FOLD` markers during the soak).

Explicit line slices pass through raw, and a back-to-back re-read always gives you the full file. Pair that with `agyis code`, a local SQLite+FTS5 index that answers outline, symbol, reference, and slice queries in **`22.66 ms`** warm.

## Release-era themes that respect history (ADR-036) {#release-eras}

Each major release gets a clear visual era without erasing the ones before it. All 6 paired Desktop themes ship inside `themes/`.

- **Orbital Aegis:** The neutral baseline that unlocked surfaces reset to during maintenance releases.
- **Crimson Regent (v2.1):** Permanently locked on `/regent/` and its field notes.
- **Phosphor X-Ray (v2.2):** The default across unlocked pages and permanently locked on `/xray/` and this note.

## Read the three v2.2.0 GA companion field studies {#companion-studies}

- **[5 Machines, 999 Sessions, 9 Rate Limits](../fleet-five-days-five-machines/):** Full per-machine telemetry and cross-OS bug post-mortems.
- **[The 274 Times Our Own Guardrails Said No](../guardrails-said-no-274-times/):** Every pre-tool hook block, including the 17 false denials fixed mid-soak.
- **[How Humans Actually Steer 1,164 Agent-Hours](../steering-1164-agent-hours/):** Root orchestrator vs subagent steering and intervention length profiles.

## Try X-Ray in two minutes {#try-it}

```sh
/fleet
agyis fleet onboard
agyis fleet status
agyis code outline harness/hooks/read_ledger.py
agyis audit prefix
```

{.mono-status} Standalone `agyis fleet onboard` supports Linux, macOS Apple Silicon &amp; Windows 11 with zero `knot-mesh` requirement (fail-open LAN mDNS/Bonjour + SSH diagnostics). Backed by `4,031` hermetic tests across `314` modules.
