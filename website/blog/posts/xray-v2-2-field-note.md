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
lead = "v2.2 X-Ray turns every machine on your desk and your cloud sandboxes into one coordinated <code>/fleet</code> inside Antigravity. Underneath it, silent hooks cut repetitive file reads, halve edit failures, and keep every cache warm."
description = "v2.2 X-Ray turns every machine on your desk and your cloud sandboxes into one coordinated /fleet inside Antigravity, backed by silent zero-waste context hooks."
og_description = "Native Fleet Board sidecar, 9 fleet_* MCP tools, 40 ms peer wakeups, local Gate 2 custody, and silent hooks with 0 cache busts."
twitter_description = "Flagship /fleet across Linux, macOS Apple Silicon, and Windows 11, plus silent hooks that cut repetitive reads and halve edit failures."
card_excerpt = "Coordinate every machine you own through /fleet and a native Fleet Board sidecar, backed by silent hooks with 0 cache busts and 22.66 ms code lookups."
card_cta = "Read field note"

[cover]
dark = "assets/art/art-xray-showcase.webp"
light = "assets/art/art-xray-showcase-light.webp"
alt_dark = "Radiographic optical tomography plate representing Agyis Harness v2.2 X-Ray"
alt_light = "Clinical lightbox optical tomography plate representing Agyis Harness v2.2 X-Ray"
xray_native = true

[[stats]]
figure = "/fleet"
label = "Native sidecar board"
sub = "9 MCP tools + CLI"

[[stats]]
figure = "40 ms"
label = "Peer wakeup relay"
sub = "$0 idle token park"

[[stats]]
figure = "0 busts"
label = "Hook cache misses"
sub = "10,945 soak calls"

[[stats]]
figure = "-48.4%"
label = "Fewer edit failures"
sub = "22.66 ms code index"

[[crosslinks]]
href = "../../xray/"
tag = "Interactive"
title = "X-Ray & Flagship /fleet"
desc = "Explore the 4-Ring Fleet Board, 3-layer read compactor, and 300s cache cliff."

[[crosslinks]]
href = "../../brand/"
tag = "Identity"
title = "Brand & Era Archive"
desc = "Download X-Ray marks and preview all three release eras side by side."

[[crosslinks]]
href = "../regent-v2-1-field-note/"
tag = "Release"
title = "Regent v2.1.0 Field Note"
desc = "See how Crimson Regent cut MCP bloat by 60.2% while keeping every proof intact."
+++

## Meet /fleet: one team across every machine you own {#flagship-fleet}

Single-host `/swarm` hits a wall the moment you own a desktop, a laptop, a GPU rig, and cloud sandboxes. You end up juggling terminals, copying patches, and guessing which machine still has quota left.

Type `/fleet` and everything snaps into one control plane. You get 9 `fleet_*` MCP tools with 1:1 CLI twins (`fleet_add`, `fleet_init_session`, `fleet_kill`, `fleet_land`, `fleet_model`, `fleet_plan`, `fleet_post`, `fleet_read`, `fleet_status`), a native **Fleet Board** sidecar (`sidecar://agyis-harness/fleet_board/`) showing live Topology and hardware bars, and smart placement with `node="auto"`. Workers can lead nested `/swarm` teams, park at **$0 idle tokens**, and wake peers in **40 ms** via `PeerWakeupRelay`.

Authors edit in isolated remote worktrees (`workspace: "share"`). When a branch is ready, `fleet_land` brings it back to your desk for Gate 2 verification and GPG-signed merge. Remote hosts and cloud sandboxes never touch your keys.

:::figure dual xray-native dark="../../assets/art/art-xray-fleet.webp" dark_fallback="../../assets/art/art-xray-fleet.jpg" light="../../assets/art/art-xray-fleet-light.webp" light_fallback="../../assets/art/art-xray-fleet-light.jpg" alt_dark="4-Ring Fleet Beamline radiographic diagram spanning Ring 1 Inward through Ring 4 Cloud Burst" alt_light="Clinical lightbox 4-Ring Fleet Beamline diagram spanning Ring 1 Inward through Ring 4 Cloud Burst" width="1344" height="756" loading="lazy"
The 4-Ring Fleet Beamline links Inward sessions, zero-SSH Crosstalk, LAN Fleet workstations, and cleanroom-gated Cloud Bursts.
:::

## Stop paying to re-read the same files {#read-and-code}

Before v2.2, `read_file` made up most of our tool output volume, and nearly one in three reads pulled back an unchanged file. A pure-stdlib 3-layer compactor fixes that with zero LLM cost: unchanged reads shrink to a dedup stub (**-97.7%**), changed files send a compact unified diff, and unsliced code files over 16 KB fold into an AST outline (**-87%**).

Explicit line slices pass through raw, and a back-to-back re-read always gives you the full file. Pair that with `agyis code`, a local SQLite+FTS5 index that answers outline, symbol, reference, and slice queries in **22.66 ms** warm.

## Zero hook cache busts and half the edit failures {#warm-cache-and-edits}

Across 10,945 live calls, v2.2 hooks caused **0 KV-cache busts** because they stay strictly append-only. Native reads stay hash-free too, avoiding an 8% to 38% token tax on models already trained on string replacement.

When an edit fails, `edit_guard` catches the broken syntax silently and injects only the failing lines. Clean edits emit zero tokens. That cut edit failures from **1.59% to 0.82% (-48.4%)**, while Reasoning-Sandwich routing stopped subagents from burning `xhigh` quota by accident.

## Release-era themes that respect history (ADR-036) {#release-eras}

Each major release gets a clear visual era without erasing the ones before it. All 6 paired Desktop themes ship inside `themes/`.

- **Orbital Aegis:** The neutral baseline that unlocked surfaces reset to during maintenance releases.
- **Crimson Regent (v2.1):** Permanently locked on `/regent/` and its field notes.
- **Phosphor X-Ray (v2.2):** The new default across unlocked pages and permanently locked on `/xray/` and this note.

## Try X-Ray in two minutes {#try-it}

```sh
/fleet
agyis fleet onboard
agyis fleet status
agyis code outline harness/hooks/read_ledger.py
agyis audit prefix
```

{.mono-status} Standalone `agyis fleet onboard` supports Linux, macOS Apple Silicon &amp; Windows 11 with zero `knot-mesh` requirement (fail-open LAN mDNS/Bonjour + SSH diagnostics).
