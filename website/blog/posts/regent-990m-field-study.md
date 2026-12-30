+++
slug = "regent-990m-field-study"
title = "990.4M Tokens in 24 Hours: Agyis Regent in Action"
date = "2026-12-23"
author = "Arafat Zahan (@kuasha420)"
badge = "Field Study"
tags = ["Field Study", "Release", "Reverse Engineering", "Architecture"]
read_time = "10 min read"
meta_note = "Agyis Harness v2.1.0 to v2.1.3"
featured = false
era_lock = "regent"
immortal_relic = true
historical_freeze = true
lead = "Across a 76-hour wallclock arc (76.1h hiatus to v2.1.3; 70.4h metered telemetry window), Agyis Harness drove 1.341B combined sprint tokens at 92.27% KV cache hit, landed 36 cleanroom commits in 24h 15m, and surfaced 6 live bugs fixed the same evening."
description = "Audited 76-hour Regent field study: 1.341B combined sprint tokens at 92.27% KV cache hit, 990.4M call-level tokens in 24 hours (1.001B session-bucketed), 36 commits in 24h 15m, and 6 live bugs shipped in v2.1.3."
og_description = "1.341B combined Regent sprint tokens, 990.4M call-level 24h near-hit (1.001B session-bucketed), 36 verified commits in 24h 15m, 0.00% RE MCP error rate, and 6 live bugs fixed in v2.1.3."
twitter_description = "76-hour Agyis Regent endurance audit: 1.341B combined sprint tokens, 990.4M call-level 24h peak, 36 commits in 24h 15m, and 6 real bugs shipped in v2.1.3."
card_excerpt = "76-hour endurance audit: 1.341B combined sprint tokens at 92.27% KV cache hit, 36 cleanroom commits in 24h 15m, 0.00% RE MCP error rate, and 6 live bugs shipped in v2.1.3."
card_cta = "Read field study"
footer_legal_extra = "<em>Paladins</em> and <em>Paladins: Champions of the Realm</em> are registered trademarks of Hi-Rez Studios / Evil Mojo Games; Project Immortal is an independent, non-commercial fan initiative on indefinite hiatus."

[cover]
dark = "assets/art/art-regent-endurance.webp"
light = "assets/art/art-regent-endurance-light.webp"
alt_dark = "Obsidian and crimson precision chronometer optical rings representing the 990.4M-token Agyis Regent endurance study"
alt_light = "Porcelain and carmine precision chronometer optical rings representing the 990.4M-token Agyis Regent endurance study"
xray_native = false

[[stats]]
figure = "1.341B"
label = "Combined Regent sprint"
sub = "207 sessions · 92.27% KV hit"

[[stats]]
figure = "990.4M"
label = "Call-level 24h near-hit"
sub = "1.001B session-bucketed peak"

[[stats]]
figure = "36"
label = "Commits in 24h 15m"
sub = "198 files · +31,881 / -3,209 LOC"

[[stats]]
figure = "0.00%"
label = "RE MCP error rate"
sub = "-27x share · 0 spills"

[[crosslinks]]
href = "../../regent/"
tag = "Interactive"
title = "Regent v2.1.0 Showcase"
desc = "Explore the MCP Pruner Lab, 4-tier latency ladder, proof graph, and Cockpit preview."

[[crosslinks]]
href = "../regent-v2-1-field-note/"
tag = "Release"
title = "Regent v2.1.0 Field Note"
desc = "Read the 2,437-call RE MCP audit and architectural overhaul that built Regent."

[[crosslinks]]
href = "../project-immortal-cleanroom-re/"
tag = "Reverse Engineering"
title = "Project Immortal Cleanroom RE"
desc = "Trace the 355-session cleanroom RE foundation behind the private benchmark."

[[crosslinks]]
href = "../../telemetry/"
tag = "Observatory"
title = "Proof Telemetry Observatory"
desc = "Inspect SHA-256 verified JSON bundles covering eras, models, and cache dynamics."
+++

:::notice aria-label="Hiatus and compliance notice"
**Hiatus &amp; Compliance Notice:** On `2026-12-20`, the public Project Immortal repository, hosted documentation, and all public distribution were taken offline and placed on **indefinite hiatus** following private publisher notice, for as long as the official *Paladins: Champions of the Realm* live servers remain operational and playable. If you love *Paladins*, keep playing on and supporting the official live servers. Every post-sunset run documented here took place strictly offline in a private, non-distributed cleanroom benchmark testbed (`publish = false`) used to stress-test **Agyis Harness** (`Apache-2.0`). Per our unnamed-only external citation policy, this report contains zero proprietary code, binaries, memory offsets, opcodes, symbol names, or copyrighted assets.
:::

## Abstract {#abstract}

When a fan preservation project goes into public hiatus so live servers are never split (and so any legal question stays reserved for a day when preservation would actually matter), you have two options. You can shut the terminal down, or you can pour that same engineering stubbornness into something open-source, deterministic, and built to outlast any single game.

**Agyis Harness `v2.1` ("Regent")** was that quiet protest. Five hours after placing Project Immortal on indefinite hiatus on `2026-12-20`, we turned the exact bottlenecks exposed by months of legacy C++/Unreal cleanroom engineering into an 8-wave autonomous swarm sprint, shipped Regent `v2.1.0`, and pointed it straight back at the hardest private cleanroom systems benchmark on our workstation.

Across the full 76-hour wallclock Regent arc (`76.1h` from hiatus to `v2.1.3`; `70.4h` metered telemetry window building Regent, running a 31-hour private endurance benchmark, auditing every protobuf byte, and shipping `v2.1.3`), **Agyis Harness and the private Project Immortal testbed consumed `1,340.87M` tokens (`1.345B` with reasoning tokens) across `207` sessions and `27,313` steps at a `92.27%` KV cache hit rate** (`1,569.73M` / `1.574B` across all `240` workstation sessions and `30,901` steps; `37` total benchmark commits, `+32,993` / `-3,881` LOC).

Inside the peak rolling 24-hour window (`2026-12-22 16:20 +06` to `2026-12-23 16:15 +06`), strict call-level protobuf accounting landed at **`990,427,815` tokens** (`993.04M` with reasoning tokens; `1,001.39M` on Watchtower's session-start 24h formula): **0.96% shy of one billion tokens in a single day**, while landing **`36` verified cleanroom benchmark commits (`198` files, `+31,881` / `-3,209` LOC)** in `24 hours and 15 minutes`.

Build at the speed of thought. Stay in the pilot's seat. Read the receipts.

## 1. Two Audiences, One Craft {#two-audiences}

If you arrived here from **Reddit** or the **Tempest Discord** after seeing the hiatus notice on GitHub: the public repo is asleep for as long as the official live servers remain online. We do not want to split an active community or fight a legal battle before preservation actually matters. What stayed wide awake is the craft behind it. Cleanroom protocol analysis, deterministic state-machine verification, and strict quarantine boundaries turned out to be the toughest possible proving ground for autonomous coding infrastructure.

If you arrived here for **agentic systems engineering**: this is what happens when you stop treating an LLM as an uninstrumented chat box, wrap its context window in deterministic hooks and bounded SQLite overlays, measure every cold KV cache re-prefill down to the protobuf call, and stress-test the harness on a real multi-crate Rust systems workload until six subtle bugs break out into the open.

## 2. Full Regent Sprint Token Utilization (Agyis + Project Immortal) {#token-ledger}

Before zooming into the 24-hour peak, here is the complete, unvarnished token ledger across the entire `70.4h` metered three-phase Regent telemetry window (`2026-12-20 14:50 UTC` to `2026-12-23 13:15 UTC`), audited directly from `agyis-sync.service`'s live local SQLite telemetry store:

caption[id=token-ledger-caption]: Three-phase Regent sprint token ledger (2026-12-20 14:50Z to 2026-12-23 13:15Z)
| Regent Arc Phase &amp; Workspace | Sessions (Root / Sub) | Steps | Input (Uncached) | Cache Read | Output | Thought | In + Cache + Out | + Thought | KV Hit % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Phase 1: Regent v2.1.0 Build Sprint** *(Dec 20 14:50Z .. Dec 21 07:37Z, 16.8h)* | 48 (0 / 48) | 4,198 | 21.26M | 135.58M | 1.13M | 0.36M | **157.96M** | 158.32M | 86.45% |
| `agyis-harness` *(46 swarm workers)* | 46 (0 / 46) | 3,983 | 20.27M | 126.99M | 1.08M | 0.35M | 148.34M | 148.69M | 86.23% | {.is-child}
| Legacy harness mirror *(2 workers)* | 2 (0 / 2) | 215 | 0.98M | 8.59M | 0.05M | 0.01M | 9.62M | 9.63M | 89.71% | {.is-child}
| **Phase 2: Post-Regent Endurance Run** *(Dec 21 07:37Z .. Dec 23 11:50Z, 52.2h)* | 184 (30 / 154) | 26,047 | 90.01M | 1,287.03M | 5.38M | 3.86M | **1,382.42M** | 1,386.27M | **93.46%** |
| **Project Immortal** *(private benchmark + worktrees)* | **123** (2 / 121) | **19,431** | 72.42M | 933.41M | 3.93M | 2.63M | **1,009.76M** | **1,012.38M** | 92.80% | {.is-child}
| **Agyis Harness** *(dogfooding + v2.1.1 / v2.1.2)* | 31 (7 / 24) | 3,266 | 9.25M | 143.82M | 0.77M | 0.58M | 153.84M | 154.42M | **93.96%** | {.is-child}
| Other concurrent workstation repos *(6 projects)* | 30 (21 / 9) | 3,350 | 8.34M | 209.80M | 0.68M | 0.65M | 218.82M | 219.47M | 96.18% | {.is-child}
| **Phase 3: Retro Deep-Dive &amp; v2.1.3 Release** *(Dec 23 11:50Z .. 13:15Z, 1.4h)* | 8 (1 / 7) | 656 | 1.30M | 27.89M | 0.15M | 0.13M | **29.35M** | 29.48M | **95.53%** |
| **Agyis Harness** *(6 bugfixes + Gate 2 + release)* | 7 (1 / 6) | 633 | 1.24M | 27.53M | 0.15M | 0.12M | 28.92M | 29.05M | 95.70% | {.is-child}
| Combined: Agyis Harness Total (Phases 1 to 3) | 84 (8 / 76) | 7,882 | 30.76M | 298.35M | 2.00M | 1.05M | 331.11M | 332.16M | 90.65% | {.is-subtotal}
| Combined: Project Immortal Benchmark Total | 123 (2 / 121) | 19,431 | 72.42M | 933.41M | 3.93M | 2.63M | 1,009.76M | 1,012.38M | 92.80% | {.is-subtotal}
| Combined: Agyis + Project Immortal Sprint Total | 207 (10 / 197) | 27,313 | 103.18M | 1,231.76M | 5.93M | 3.68M | 1,340.87M | 1,344.54M | 92.27% | {.is-subtotal}
| Full Workstation Grand Total (All Repos) | 240 (31 / 209) | 30,901 | 112.57M | 1,450.49M | 6.67M | 4.35M | 1,569.73M | 1,574.08M | 92.80% | {.is-subtotal}

Two operational numbers stand out immediately:

1. **Building Regent cost `157.96M` tokens (`$53.20` est. Gemini + `$3.10` 3P)** across 48 swarm workers in `16.8` hours. Putting Regent to work on the private benchmark immediately pushed **over `1.01B` tokens (`1,009.76M` `in+cache+out`, `1,012.38M` `+thought`)** through just `2` root sessions steering `121` specialist subagents (`$0.00` 3P pool spend).
2. **Cache discipline scaled upward under load:** KV cache hit climbed from `86.45%` during the swarm build (where sleeping workers crossed the 4-minute KV TTL cliff) to **`93.46%`** across the `184`-session endurance run and **`95.70%`** during the `v2.1.3` surgical hardening sprint.

## 3. The 76-Hour Wallclock Timeline {#wallclock-timeline}

:::phases aria-label="Four-phase Regent endurance arc"
PHASE 0 · DEC 20 15:08
Public Hiatus
Repo privatized; benchmark posture (`ad72f9a`).
---
PHASE 1 · 16.8H
Regent v2.1.0 Build
48 swarm workers · 158.0M tokens · -4,157 CDP LOC.
---
PHASE 2 · 52.2H (31.1H BLITZ)
Endurance Run
123 sessions · 37 commits · 990.4M in 24h.
---
PHASE 3 · 1.4H
Retro &amp; v2.1.3
6 bugs fixed · 3,292 tests · 100/100 AFF.
:::

caption[id=wallclock-caption]: 76-hour wallclock milestones and receipts (76.1h hiatus to v2.1.3, UTC+06)
| Phase | Wallclock Window (UTC+06) | Duration | Milestone &amp; Receipt |
| --- | --- | ---: | --- |
| **0. Public Hiatus** | `2026-12-20 15:08` | t = 0 | Commit `ad72f9a`: disabled public distribution (`publish = false`), took hosted docs offline, and pivoted the private workspace to cleanroom standby and unnamed Agyis benchmark posture. |
| **1. Regent v2.1.0 Build** | `2026-12-20 20:50` &rarr; `2026-12-21 13:37` | 16.8h | `48` `/swarm` workers across Waves 0 to 7 (`4,198` steps, `157.96M` tokens, est. `$53.20` Gemini). Deleted `4,157` LOC of Electron CDP injection; shipped lossless MCP pruner, `dirtyroom.db` v2 overlay, Watchtower v2, and Regent Cockpit MCP App. |
| **2. Post-Regent Endurance Run** | `2026-12-21 13:37` &rarr; `2026-12-23 17:50` | 52.2h | `184` fleet sessions (`26,047` steps, `1,382.42M` tokens, `93.46%` cache hit, est. `$394.21` Gemini / `$0.00` 3P). Inside the `31.1h` benchmark blitz (`Dec 22 09:50` to `Dec 23 16:55`): `123` sessions, **`37` commits** (`205` files, `+32,993` / `-3,881` LOC). |
| **3. Empirical Retro &amp; v2.1.3** | `2026-12-23 17:50` &rarr; `2026-12-23 19:15` | 1.4h | Protobuf and SQLite forensics surfaced `6` production bugs; disjoint role-pinned builders implemented fixes, independent Gate 2 auditor certified `GO`, staged micro-mutation gate hit `20/20`, `3,292 / 3,292` tests passed, and `v2.1.3` passed post-restart verification cleanly. |

## 4. The 1-Billion-Token 24-Hour Near-Hit {#billion-near-hit}

During the peak rolling 24-hour stretch (**`2026-12-22 16:20:13 +06` to `2026-12-23 16:15:54 +06`**, `23.93` wallclock hours), the workstation came within `0.96%` of breaking one billion call-level tokens in a single day.

Because fleet token totals vary slightly depending on whether you sum timestamped protobuf calls or bucket complete sessions by `start_time`, we report all three directly observed measurements side by side:

caption[id=accounting-lens-caption]: Peak rolling 24-hour token accounting across three measurement lenses
| Accounting Lens | Rolling 24h Peak | Delta vs. 1,000,000,000 | Observed Breakdown |
| --- | ---: | ---: | --- |
| **Strict Call-Level (step-indexed protobufs)** | 982,995,329 *(+tht: 985.60M)* | -17.00M (98.30%) | `5,179` calls · `92.91%` cache hit (`909.73M` cached, `69.43M` uncached, `3.83M` out, `2.61M` thought) |
| **Full Call-Level (all `gen_metadata` calls)** | **990,427,815** *(+tht: 993.04M)* | **-9.57M (99.04%)** | `5,202` calls · `126` sessions · `861` active minutes (`14.35h`) · `92.87%` cache hit (`916.22M` cached, `70.37M` uncached, `3.84M` out, `2.61M` thought) | {.is-subtotal}
| **Session-Bucketed 24h Peak (Watchtower formula)** | **1,001,392,065** *(+tht: 1,003.95M)* | **+1.39M (100.14%)** | `119` sessions starting `Dec 22 15:46 +06` to `Dec 23 15:39 +06` *(live `/watchtower` snapshot read `911.7M` a few hours later as the opening surge rolled out)* |

### Hourly Call-Level Burn Curve (UTC+06, in + cache + out)

:::svg-include path="includes/burn-curve-990m.svg" caption="Hourly call-level token burn (millions, `in + cache + out`) across the 25 wallclock hour buckets spanning `2026-12-22 16:00 +06` to `2026-12-23 16:00 +06`. Highlighted bars mark hours above `65M` tokens."
:::

**Peak-window anatomy:**

- **Sustained active compute:** `861` distinct active inference minutes (`14.35` hours of live agent execution inside `23.93` wallclock hours), with only two zero-burn rest hours (`21:00` and `05:00` `+06`).
- **Peak single hour:** `2026-12-22 17:00 +06` at **`73.40M` tokens** (`262` calls), followed by `07:00 +06` (`67.16M`) and `02:00 +06` (`66.98M`).
- **Workload split inside the 24h window:** **`95.97%`** (`950.50M` tokens) went into the private cleanroom benchmark and its git worktrees; **`3.68%`** (`36.44M`) went into `agyis-harness` itself for live mid-flight patching.

> Stopping at `990.4M` strict call-level tokens (`99.04%` of a billion) is a better symbol than crossing a round number. Raw burn is easy to fake if you trash your KV cache. Sustaining `92.87%` cache reuse across `126` sessions and `5,202` calls without context rot is the real moat, and leaving `9.57M` on the table keeps us hungry to ship twice as much verified code per million tokens in `v2.2`.

## 5. Deadpan Research-Report Patchlog: What Landed in 24 Hours {#patchlog-24h}

Between `2026-12-22 16:40 +06` and `2026-12-23 16:55 +06` (**`24 hours, 15 minutes`**), the private cleanroom benchmark cleared three consecutive flights (**Flights 043, 044, and 045**), landing **`36` commits across `198` files (`+31,881` insertions / `-3,209` deletions)**.

Per our unnamed-only external citation policy, the landed milestones are documented below in abstract research-report form:

### 5.1 Combat Authority &amp; Resource State Synchronization

- **Frontline defensive barrier resource bar desync:** Tracked down and resolved a synchronization race where a client-side energy sync frame overwrote server-authoritative barrier regeneration. Isolated the shield subsystem into a standalone combat module, enforced the invulnerability health-floor invariant during ultimate activation, and cleared stale barrier stop-flash states.
- **Projectile authority &amp; continuous-beam calibration:** Replaced client-assumed projectile arcs with server-authoritative parabolic and straight-line trajectory resolution, calibrated short-range continuous thermal weapon tick behavior, wired alternate-fire mode switching, and standardized charge-ability impact damage (`400`-unit baseline) with multi-charge talent support.
- **Tactical audio and callout parity:** Wired server-side ultimate voice-line broadcast parity and live quick-chat tactical callout routing across connected sessions.

### 5.2 Playable Archetype Roster &amp; Mid-Session Swap Lifecycle

- **Second playable archetype brought online end-to-end (hitscan assault unit):** Implemented full runtime execution for a hitscan rifle archetype: sprint movement state and visual-effect flash parity, cookable area-of-effect ordnance with cook-timer and owner fire-mode guards, a multi-strike artillery ultimate with staged energy-drain semantics (`40 + 20 × 3`) and audio triggers, hip-fire damage-modifier talent (`+30%`), and deterministic magazine reset on respawn.
- **Mid-session archetype swapping &amp; cosmetic hydration:** Repaired entity-channel ordering and player-controller RPC sequencing during live archetype swaps, allocated fresh dynamic entity channels rather than reusing torn-down channels, flushed stale client flash queues across swaps, and added cosmetic and catalog hydration masks.
- **Full death-to-respawn lifecycle:** Built a complete `3.0`-second elimination and respawn state machine with actor collision toggling and death-ragdoll physics parity, removing a redundant client-restart RPC that previously disrupted respawn recovery.

### 5.3 Multi-Entity Training Arena Simulation

- **13-entity training arena parity:** Populated the complete interactive simulation arena: a multi-target courtyard dummy cluster, an allied frontline unit, dual moving ranged targets with toggleable firing behavior, and four interactive arena pads with rendered powerup visual orbs.
- **Movement &amp; transport stability:** Resolved wall-slide collision edge cases and socket receive-queue backpressure under sustained multi-entity tick loads.

### 5.4 Encrypted Session Transport, Loadouts &amp; Progression

- **Post-login encrypted framing:** Implemented hybrid key-exchange and stream-cipher trailer/chunk decryption for post-login control channels, split the wire-framing layer, capped marshaled payload chunks at `450` bytes to stay cleanly under transport limits, and enforced strict table-header separation on group-framed lobby metadata.
- **Loadouts, modifiers &amp; 23-item progression shop:** Wired boot-time catalog hydration, inventory-driven modifier unlocking, 12-row inventory indexing, loadout slot ID resolution, and a persistent 23-item in-match progression shop with an undo queue.
- **Lobby-to-arena UI flow:** Completed the two-mode lobby navigation flow (Play &rarr; Training &rarr; Arena) with solo-party limit population, localized card strings, and a `4,500 ms` settle-delay guard preventing main-menu deadlocks during automated skip-invite transitions.

### 5.5 Execution Harness &amp; Fail-Closed Verification

- **Live launcher &amp; runtime observability:** Promoted live launcher controls into `agyis` extension commands with `--no-auto-launch` support, added Steam/Proton process matching and clean process teardown to the capture watcher, and instrumented per-ability RPC telemetry.
- **Fail-closed verification pipeline:** Added a fail-closed oracle patch-verification pipeline for archetype definitions, closed carry-over P2 items from Flight 044, recorded cold-backup vault hygiene, and sealed Flight 045 into a milestone ledger queuing Flight 046.

## 6. Pre-Regent vs. Post-Regent Empirical Proof {#empirical-proof}

Auditing all `184` post-Regent sessions (`26,047` steps, `1,377.0M` prompt tokens, `100.0%` SQLite row dedup parity) against the pre-Regent `v2.0` baseline verified Regent's core architectural bets:

caption[id=empirical-proof-caption]: Pre-Regent v2.0 baseline versus Post-Regent v2.1.2 empirical benchmark pillars
| Benchmark Pillar | Pre-Regent (v2.0, N=9) | Post-Regent (v2.1.2, N=123) | Delta |
| --- | ---: | ---: | ---: |
| **RE MCP Output Share &amp; Spills** | 24.22% (4.56 MB, 979 calls) | **0.90%** (0.42 MB, 55 calls, 0 spills) | **-27x share** |
| **Active RE MCP Error Rate** | 3.37% (33 / 979) | **0.00%** (0 / 55) | **-100%** |
| **Tier-1 CLI Flag Friction (`exit=2`)** | 3.72% (9 / 242) | **0.13%** (1 / 745) | **-96.4%** |
| **Cross-Compaction Repeat MCP Queries** | 115 repeat calls | **0 repeat calls** | **-100%** |
| **Context Saturation (`>=500k` tokens)** | 44.4% (4 / 9; med 482k) | **1.6%** (2 / 123; med 178k, -63.0%) | **-42.8 pp** |
| **Hook-Induced KV Cache Busts (Fleet)** | 8.95M tokens (61 events, Pre-v2.0) | **0.22M tokens** (3 events) | **-97.5%** |
| **Compaction Rate (Fleet)** | 18.8% (13 / 69; 14 subagent CPs) | **4.2%** (7 / 167; 1 / 154 subagents) | **-4.5x** |

:::compare style="quarantine" aria-label="Without Regent versus With Regent v2.1.3 comparison"
### Without Regent
- 24.22% RE MCP output share (4.56 MB across 979 calls)
- 3.37% active RE MCP error rate and 115 cross-compaction repeats
- 44.4% context saturation (&gt;=500k tokens; median 482k)
- 8.95M tokens burned by 61 hook-induced KV cache busts
- 18.8% fleet compaction rate across long sessions
---
### With Regent v2.1.3
- 0.90% RE MCP output share (-27x) with 0 spills across 55 calls
- 0.00% RE MCP error rate and 0 cross-compaction repeat queries
- 1.6% context saturation (-42.8 pp; median 178k, -63.0%)
- 0.22M hook cache bust tokens (-97.5%) and 92.87% 24h KV reuse
- 4.2% fleet compaction rate (-4.5x) plus all 6 load-exposed bugs patched
:::

### The Model-Routing Discovery

Breaking the `184` post-Regent sessions down by model and thinking tier surfaced a counterintuitive result that directly reshapes our routing defaults for `v2.2`:

caption[id=model-routing-caption]: Post-Regent 184-session breakdown by model and thinking tier
| Model &amp; Thinking Tier | Sessions | Steps | Cache Hit % | Non-Cached Tok / Step | Tool Err % | `edit_file` Err % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Gemini Helium (High)** | 93 | 12,675 | 93.19% | **3,627** | 3.47% | 2.91% (19 / 652) |
| **Gemini Helium (XHigh)** | 30 | 5,870 | 92.87% | **4,799** (+32.3%) | **4.11%** | **8.10%** (29 / 358) |
| **Gemini Neon (XHigh)** | 19 | 4,368 | **94.75%** | 3,741 | **3.03%** | 2.94% (7 / 238) |
| **Gemini Neon (High)** | 24 | 1,941 | 92.97% | **3,053** | 4.53% | **1.09%** (1 / 92) |
| **Gemini Hydrogen (High)** | 7 | 894 | 96.76% | 1,897 | 3.57% | 8.00% (2 / 25) |

More thinking budget is not automatically better for surgical code edits. `Helium XHigh` burned **`+32.3%` more non-cached tokens per step** than `Helium High` while suffering **`2.78x` worse `edit_file` target-mismatch errors** (`8.10%` vs. `2.91%`). Because `88.9%` (`104 / 117`) of `invoke_subagent` calls omitted `Model` or passed `inherit`, child builders silently inherited the root session's heavier tier.

## 7. Six Real Bugs Exposed Under Load &amp; Shipped in v2.1.3 {#six-bugs-v2-1-3}

An empirical harness earns trust by publishing its own bruises alongside its wins. Driving `990M` tokens through Regent in 24 hours surfaced six concrete defects, all fixed via role-pinned builders, certified by an independent Gate 2 auditor, hardened to **`20/20` staged mutants killed**, verified across **`3,292 / 3,292` hermetic tests** (`100.0/100` architectural fitness), and shipped as **`v2.1.3`** the same evening:

1. **P0: `uint64` SQLite `OverflowError` in `agyis re disasm` (+ decimal-only `--len`):** Disassembly lines containing unsigned 64-bit immediates (`>= 2^63`) crashed overlay lookups and pushed subagents back into **`808` raw `objdump` calls**. Fixed with signed-64-bit VA bounds validation and base-0 hex/decimal parsing (`0x60`) across `re read`, `re disasm`, and `re scan`.
2. **P0: `PostInvocation / PAYLOAD GUARD` infinite re-firing on subagents:** Subagent turns without a subsequent `USER_INPUT` reset `fired_triggers`, re-firing on the same old `>4 KB` `send_message` up to **`18x`** on one child. Fixed by persisting guard step/signature state across invocations.
3. **P0: `PostInvocation / CLEANROOM GATE` cross-subagent storm:** Repo-wide `git status` scans fired **`109` redundant alerts** against read-only investigators. Fixed by scoping the gate strictly to sessions whose own transcript mutated `docs/specs/` plus `(file, mtime_ns, size)` deduplication.
4. **P1: `PostInvocation / RE MATERIALIZATION` false positives on non-RE repos:** Any leftover `.dirtyroom/` folder triggered **`89 / 525` (`17.0%`)** false nudges on non-RE workspaces. Fixed by requiring active RE tool signals (handling Antigravity's JSON-quoted `tool_calls[].args`) with cross-turn latching.
5. **P1: Compound `/compact and ...` wakeup consumption gap:** Compound compaction prompts bypassed `.wakeup_<cid>.json` consumption. Fixed and verified live when this very retrospective session ran `/compact and wait for restart` and woke up with `[AGYIS WAKE-UP ENVELOPE]` intact and `compacted_checkpoint_ack: 1`.
6. **P2: Telemetry `ERROR_RECOVERY` false-positive inflation (`31.49%`):** `extractor.py` latched onto earlier recovered errors (including benign pre-tool hook rewrites), mislabeling celebratory user messages as `ERROR_RECOVERY`. Fixed with recovery-aware classification.

## 8. Forward Progress: Why 990.4M Is a Floor, Not a Ceiling {#forward-progress}

Two empirical bottlenecks from this run define the exact roadmap for **Agyis Harness `v2.2`**:

1. **Eliminate the new #1 KV cache leak (`short_gap_swarm_message`: `15.31M` tokens):** With hook-induced cache busts cut by `97.5%`, sub-4-minute inter-agent message bursts (`15.31M`) and short-gap pure-tool cache misses (`8.83M`) now drive **`24.14M` (`56.3%` of all `42.87M` mid-session cold re-prefills)**, with the remaining `0.22M` hook busts bringing total `short_gap` to `24.36M` (`56.8%`).
2. **Tame `read_file` context dominance (`78.46%` of tool output):** Now that shell output (`18.94%`) and RE MCP envelopes (`0.90%`) are tightly bounded, raw file reads (`49.92 MB` of `63.62 MB`) dominate context volume. Targeted symbol-slice reads, automated compaction choreography (ending manual `/compact` micromanagement before prefill spikes), and automatic worker model down-shifting are the next high-ROI levers.

To the **Paladins community** arriving from Reddit and the Tempest Discord: thank you for caring about games enough to care about engineering. Queue up on the official live servers while they are running, and know that the engineering discipline sparked by that world is alive, thriving, and open source under Apache 2.0.

To the **agentic systems builders**: `1.341B` combined Regent sprint tokens, `990.4M` in 24 hours at `92.87%` KV cache reuse, `0.00%` RE MCP error rate, and `36` verified systems commits are not the product of a clever system prompt. They come from deterministic hooks, bounded state, empirical telemetry, and reading your own failure logs until `v2.1.3` is green.

The 1-billion-token line sits `9.57` million tokens ahead. Next time we cross it, we will do twice as much real engineering for half the waste.

:::trademark
*Paladins* and *Paladins: Champions of the Realm* are registered trademarks of Hi-Rez Studios / Evil Mojo Games. Project Immortal is an independent, non-commercial fan initiative currently on indefinite hiatus and is not affiliated with, endorsed by, or sponsored by Hi-Rez Studios or Evil Mojo Games. Agyis Harness is independent open-source agentic runtime infrastructure released under Apache License 2.0.
:::
