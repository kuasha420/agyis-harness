+++
slug = "immortal-4-77b-fleet-qa"
title = "4.77B Tokens After Regent: Fleet Emergence, Agentic QA, and the Cleanroom Gauntlet"
date = "2027-01-01"
author = "Arafat Zahan (@kuasha420)"
badge = "Field Study"
tags = ["Field Study", "Reverse Engineering", "Architecture"]
meta_note = "Agyis Harness v2.1.3 to v2.3.0-dev0 · Flights 046–058"
featured = true
era_lock = "xray"
immortal_relic = true
historical_freeze = true
lead = "After Regent proved one workstation could burn 990.4M tokens in 24 hours without context rot, we kept pushing the same private cleanroom testbed for eight more days. 482 sessions, 4.77B tokens at 96.25% KV cache hit, 480 commits, and a 5-OS fleet later, every blind spot in automated QA had a name, a price tag, and a fix."
description = "Post-Regent 8-day field study (Flights 046–058): 4.77B tokens (+thought) across 482 sessions at 96.25% KV hit, 480 commits (+406.5K LOC), 59/59 L4 archetypes, 55/55 live-certified maps, 5-OS fleet orchestration, and $4.19 total cloud QA spend."
og_description = "4.77B tokens after Regent, 96.25% KV cache hit, 480 commits across 13 flights, 59/59 L4 archetypes, 55/55 live maps, and under $0.02 in cloud QA spend across Flights 054–058."
twitter_description = "Flights 046–058: 4.77B tokens at 96.25% KV hit, 480 commits, 59/59 archetypes, 55/55 cooked maps, 5-OS fleet emergence, and $4.19 total cloud QA spend."
card_excerpt = "Eight days after Regent: 4.77B tokens at 96.25% KV hit, 480 commits across 13 flights, a 5-OS cross-machine fleet, and tiered cognitive QA for $4.19 total."
card_cta = "Read field study"
footer_legal_extra = "<em>Paladins</em> and <em>Paladins: Champions of the Realm</em> are registered trademarks of Hi-Rez Studios / Evil Mojo Games; Project Immortal is an independent, non-commercial fan initiative on indefinite hiatus."

[cover]
dark = "assets/studio/immortal-xray-bench-dark.webp"
light = "assets/studio/immortal-xray-bench-light.webp"
alt_dark = "Overhead dark editorial studio bench with anodized cleanroom divider, optical verification loupe, and multi-machine braided interconnects"
alt_light = "Daylight editorial studio bench on pale limestone with frosted aluminum cleanroom divider, optical calibration prism, and braided interconnects"
xray_native = true

[[stats]]
figure = "4.77B"
label = "Post-Regent tokens"
sub = "96.25% KV hit · 482 sessions"

[[stats]]
figure = "480"
label = "Commits (13 flights)"
sub = "+406.5K LOC · 2,008 tests"

[[stats]]
figure = "59 / 55"
label = "Archetypes / live maps"
sub = "100% L4 · 944/944 cards"

[[stats]]
figure = "$4.19"
label = "Total cloud QA spend"
sub = "<$0.02 across Flights 054–058"

[[crosslinks]]
href = "../regent-990m-field-study/"
tag = "Field Study"
title = "990.4M Tokens in 24 Hours: Regent"
desc = "The Dec 23 endurance baseline that ended at Flight 045 and kicked off this 8-day run."

[[crosslinks]]
href = "../fleet-five-days-five-machines/"
tag = "Field Study"
title = "5 Machines, 999 Sessions, 9 Rate Limits"
desc = "Cross-OS /fleet soak telemetry across Linux, macOS Apple Silicon, and Windows 11."

[[crosslinks]]
href = "../xray-v2-2-field-note/"
tag = "Release"
title = "Agyis Harness v2.2 X-Ray"
desc = "Overview of flagship /fleet orchestration, silent hooks, and zero-waste tooling."

[[crosslinks]]
href = "../../telemetry/"
tag = "Observatory"
title = "Proof Telemetry Observatory"
desc = "Inspect the SHA-256 verified JSON bundles behind Agyis era and cache metrics."
+++

:::notice aria-label="Hiatus, compliance, and telemetry scope notice"
**Hiatus, Compliance &amp; Telemetry Scope Notice (`PSL-INV-008`):** On `2026-12-20`, the public Project Immortal repository, hosted documentation, and all public distribution were taken offline and placed on **indefinite hiatus** following private publisher notice, for as long as the official *Paladins: Champions of the Realm* live servers remain operational and playable. If you love *Paladins*, keep playing on and supporting the official live servers. Every post-sunset run documented here took place strictly offline in a private, non-distributed cleanroom benchmark testbed (`publish = false`) used to stress-test **Agyis Harness** (`Apache-2.0`). All hostnames are anonymized to OS class (`linux-desktop`, `linux-laptop`, `linux-handheld`, `macos-arm64`, `windows-11`). Zero raw paths, IP addresses, emails, session UUIDs, proprietary code, binaries, filenames, memory offsets, opcodes, symbol names, character or map names, or copyrighted assets appear in this report.
:::

## Abstract {#abstract}

The Dec 23 Regent field study ended with a clean milestone and an open question. One Linux workstation had pushed `1,009.76M` tokens (`1,012.38M` with reasoning tokens) across `123` sessions, landed `37` benchmark commits ending at Flight 045, and surfaced six harness bugs that shipped as `v2.1.3`. It left us with `2` playable archetypes, `1` test range, `0` declarative QA scenarios, and a nagging suspicion: *running hard on one machine for 24 hours is one thing; pushing a cleanroom multiplayer reconstruction all the way to full-roster, multi-map, cross-OS parity is a completely different test.*

After a clean `25.29`-hour pause, we resumed on `2026-12-24` and kept going through `2027-01-01` (`UTC+06`). Across **13 consecutive flights (`046` through `058`)**, the private testbed consumed **`4,765.46M` tokens (`in+cache+out`)** (**`4,776.18M` / `4.77B+` including reasoning tokens**) across **`482` sessions**, **`84,547` steps**, and **`51,981` tool calls** at a **`96.25%` KV cache hit rate**. It landed **`480` commits on `main`** (`1,287` files changed, `+406,479` / `-10,915` LOC), grew the acyclic 5-crate Rust workspace from `272` to **`1,087` `.rs` files**, and expanded combined test markers from `523` to **`2,008`** (`1,450` Rust + `558` Python).

More importantly, the topology changed underneath us. Single-machine `/swarm` grew organically into a **5-node, 3-OS fleet** (`4` telemetry-metered Antigravity machines plus `1` native `windows-11` DirectX 11 verification node), supervised live at the end by a **conversation-level Regent Governor** (`v2.3.0-dev0`). And blind green unit tests gave way to a tiered **Cognitive AV QA pipeline** that certified `59/59` archetypes and `55/55` cooked arena maps for **`$4.19` total cloud API spend** (with **under `$0.02`** spent across Flights 054 through 058 combined).

> Scale didn't break the compiler first. Scale broke our assumptions about what "green" means.

## 1. The Eight-Day Arc {#four-act-arc}

:::phases aria-label="Four-act post-Regent progression across Flights 046 to 058"
ACT I · FLIGHTS 046–048
Human Reality Check
2 → 6 archetypes · focus-free KWin QA · SQLite FTS5 catalog.
---
ACT II · FLIGHTS 049–052
Big 50 &amp; Final 9
6 → 59/59 L4 roster · first 3-node /fleet · $4.02 QA spend.
---
ACT III · FLIGHTS 053–056
55 Maps &amp; 5-OS Mesh
55/55 live maps · 944/944 cards · native Windows 11 DX11 LAN.
---
ACT IV · FLIGHTS 057–058
Regent Governor &amp; Siege
tc netem harsh soak · 3-map 0→4 Siege · LAN POV isolation.
:::

The clean boundary between chapters is easy to verify. The final Dec 23 Regent benchmark commit landed on `2026-12-23T16:55:31+06:00` (`3dbdebf`), and the final metered session of that era ended at `2026-12-23T10:54:01Z`. The first post-Regent session started at `2026-12-24T12:11:38Z`, a zero-overlap gap of `25.29` hours.

Every time we thought the next bottleneck would be raw Rust throughput, the real world threw a different problem at us:

- **Act I (Dec 24–25, Flights 046–048):** Unit tests, mutation checks, and telemetry-only automated QA passed green three times in a row, and live human playtesting immediately caught passed-through shields, missing respawn bodies, silent invisible loads, and a `25.003`-second reliable-packet disconnect correlated to `3 ms` of respawn timing. We paused for a forensic retrospective, stripped out `27,951` rows of false-positive catalog noise, and designed a perceptual QA pipeline.
- **Act II (Dec 25–27, Flights 049–052):** A reusable archetype factory pushed the roster from `6` to `16` to `50` (`+106` commits in Flight 050 alone, dropping inventory recovery noise from `72,000+` to `0` and client crashes from `3` to `0`). Then the first 3-node Ring 3 `/fleet` built the final `9` exotic-kit archetypes in parallel across `desktop`, `laptop`, and `handheld` (`69` leaf files, `+23,261` LOC), followed by a 12-member live certification sweep that brought all **`59/59` archetypes (`295/295` ability slots)** to `L4` with `0` crashes for `$0.0201`.
- **Act III (Dec 29–30, Flights 053–056):** An overnight `/swarm` jumped Playable-Core parity from **`69.8%` to `94.0%`**, wired all `290` remaining loadout card stubs (`944/944`, `0` stubs) and `288/288` talents, extracted **`55/55` cooked arena maps**, and shipped a cleanroom Havok NavMesh parser and A* pathfinder. Flight 054 sharded live spawn certification `19 + 18 + 18 = 55` across three physical Linux hosts (`55/55 PASS` for `+$0.000733`). Flight 055 expanded to a 5-OS mesh (`macos-arm64` + `windows-11`), and Flight 056 delivered the first native Windows 11 DirectX 11 live 3D objective match over physical LAN alongside restored portraits (`p = 0.010` to `0.987`).
- **Act IV (Dec 30–31, Flights 057–058):** Wave 0 added `sccache`, `mold`, `cargo-nextest`, and a `20 GiB` tmpfs build cache. Flight 057 built a mathematical NavMesh-vs-collision gate across `53` checked maps (`116,685` samples, **`0` deep hits**, `<0.03%` shallow edge grazes), survived harsh synthetic Wi-Fi impairment (`4%` loss, `35 ms` jitter, `2%` reorder both ways for `320.67s` Linux and `352.19s` Win11 DX11, `0` disconnects), and hit Track B `27/27` (`100%` L4) under live Regent Governor supervision. After an operator playtest caught stuck shop prompts, missing capture rings, duplicate bots, and leaked damage numbers, Flight 058 shipped `0→4` flagship Siege parity across `3` objective maps and verified **opposite First Blood polarity** over 2-device physical LAN (`p = 0.9690` / `0.9772`), while honestly keeping `3` visual P1s marked `partial`.

## 2. Lifetime-to-Post-Regent Telemetry Reconciliation {#telemetry-reconciliation}

Re-querying the live local SQLite telemetry store (`agyis-sync.service`) reproduced the Dec 23 published Regent phase (`2026-12-21T07:37Z` to `2026-12-23T11:50Z`) with **`100.00%` exact parity**: `123` sessions (`2` root / `121` sub), `19,431` steps, `12,132` tool calls, `466` raw errors, `1,009.76M` `in+cache+out` (`1,012.38M` `+thought`), and `92.80%` KV cache hit. Using the same strict direct workspace filter (excluding `23` transitive child sessions spawned in non-testbed repos), here is the full lifetime ledger:

caption[id=era-reconciliation-caption]: Lifetime Project Immortal telemetry reconciled against the Dec 23 Regent study
| Era | Window (UTC) | Sessions (Root / Sub) | Steps | Tool Calls | Raw Err % | In + Cache + Out | + Thought | KV Hit % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Pre-Regent** *(184 legacy sessions unmetered)* | `&lt;= 2026-12-21T07:37Z` | 382 (200 / 182) | 98,758 | 60,522 | 3.20% | 3,060.52M | 3,070.35M | 92.09% |
| **Regent Endurance** *(Dec 23 study)* | `12-21T07:37Z .. 12-23T13:15Z` | 123 (2 / 121) | 19,431 | 12,132 | 3.84% | 1,009.76M | 1,012.38M | 92.80% |
| **Post-Regent Multi-Machine** *(this study)* | `12-24T12:11Z .. 12-31T22:16Z` | **482** (36 / 446) | **84,547** | **51,981** | **3.30%** | **4,765.46M** | **4,776.18M** | **96.25%** |
| Project Immortal Lifetime Total | `2026-10-27 .. 2026-12-31` | 987 (238 / 749) | 202,736 | 124,635 | 3.30% | 8,835.74M | 8,858.91M | 94.42% | {.is-subtotal}

meta: All token figures reflect exact integer sums divided by `1e6`. Post-Regent raw errors: `1,715 / 51,981` (`3.30%`). Of those `1,715` errors, `913` returned `exit_code = 1` (e.g., `grep` misses and test assertions); excluding `exit_code = 1` gives an upper-bound adjusted rate of `1.54%` (`802 / 51,981`), though genuine `cargo test` failures live inside that `913` subset, so `3.30%` remains our honest headline.

### Apples-to-Apples 24-Hour Peak Comparison

Because the synced SQLite telemetry store holds **per-session** token totals rather than per-call protobuf timestamps, our rolling 24-hour peak must be reported strictly as **session-bucketed by `start_time`**:

- **Post-Regent rolling 24h peak (session-bucketed):** **`1,545.61M` (`1.546B`)** `in+cache+out` (`1,549.25M` `+thought`) across `164` sessions, `27,692` steps, and `17,582` tool calls (`2026-12-24T23:04:02Z` to `2026-12-25T22:55:26Z`).
- **Apples-to-apples vs. Regent:** Compared against Regent's own session-bucketed 24h peak (`1,001.39M`), that is **`+54.3%` higher volume** while lifting KV cache hit by **`+3.48 pp`** (`92.80%` to **`96.28%`**). We explicitly do *not* equate `1,545.61M` to Regent's call-level protobuf peak (`990.43M`).
- **Second billion-token day (4 machines):** On `2026-12-31` (`UTC+06`), the testbed crossed the 1B line again at **`1,007.63M` `in+cache+out`** (`1,009.32M` `+thought`) across `62` sessions and all **`4` telemetry-metered machines**, hitting a **`97.30%` KV cache hit rate**.

### Duty Cycle, Concurrency & Context Discipline

Across `178.07` wall-clock hours (`7.42` days), the union of non-overlapping session intervals covered `149.61` active hours (**`84.0%` duty cycle**) and `456.54` summed agent-hours (**`3.05x`** average concurrency, peaking at **`13` simultaneous sessions** on `2026-12-29` and **`4` concurrent metered machines** on `2026-12-30`). Median peak context held steady at **`178,154` tokens** (virtually identical to Regent's `178k` median), with only `28` of `482` sessions (`5.8%`) ever reaching `>= 500k`.

:::svg-include path="includes/immortal-post-regent-burn.svg" class="burn-curve-figure" caption="Daily session-bucketed post-Regent token burn (`in+cache+out`, millions, UTC) across Dec 24–31, 2026, showing active telemetry-metered machine counts (`1n`/`3n`/`4n`), the Dec 25 UTC burn peak (`1,520.0M`; `1.546B` rolling 24h peak), and KV cache hit discipline (peaking at `97.20%` on the `919.3M` Dec 30 UTC 4-machine day)."
:::

## 3. Thirteen Flights in Numbers: From 2 Prototypes to 59/59 L4 {#flight-progression}

Every flight closed with a signed milestone ledger and zero skipped CI gates (`check_modularity.py <= 600` LOC, `check_anti_synthetic.py`, `check_state_name_shadows.py`, and `100.0/100` architectural fitness). Ledger-to-ledger commit brackets on `main` sum to exactly **`480` commits** (`393` non-merge, `87` merges).

:::svg-include path="includes/immortal-flight-progression.svg" class="burn-curve-figure" caption="Cleanroom testbed capability ramp from the Flight 045 cutoff (`3dbdebf`) through Flight 058 (`9546346`): playable archetypes (`2 → 59/59`), live-certified cooked maps (`1 → 55/55`), and combined Rust + Python test markers (`523 → 2,008`)."
:::

caption[id=flight-progression-caption]: Summary of Flights 046–058 sealed between 2026-12-24 and 2027-01-01 (UTC+06)
| Flight | Date (+06) | Commits (nm / m) | Key Unlocked Milestone &amp; Verification Receipt |
| --- | --- | ---: | --- |
| **046** | `Dec 24` | 7 (7 / 0) | Focus-free isolated Wayland QA (`libei` EIS + `28 ms` capture); `88/88` mutants killed; barrier bodyblock fixes. |
| **047** | `Dec 25` | 43 (38 / 5) | Archetype registry seam (`2 → 6` playable); shop upgrade/sell; read-only spectator lens; `12/12` isolated live QA. |
| **048** | `Dec 25` | 21 (14 / 7) | Zero-config encrypted transport auto-DH; multi-block decompression; SQLite FTS5 catalog (`27,132` entities, `0.22–0.47 ms`). |
| **049** | `Dec 25` | 56 (37 / 19) | `27,951 → 0` catalog false positives; reusable archetype factory (`6 → 16` playable); deployable spawn crash fix. |
| **050** | `Dec 26` | 106 (105 / 1) | **Cognitive QA Infra v2** (`0.17s` CIT/MT, audio DSP, visual CV, 4-stage judge); `16 → 50` playable; `4` maps; `$4.00` spend. |
| **051** | `Dec 27` | 23 (23 / 0) | **First 3-node `/fleet`**: `50 → 59/59` (`100%` roster, `+23,261` LOC); Ranked/TDM/KOTH (`6` maps); first LAN E2E. |
| **052** | `Dec 28` | 47 (47 / 0) | **`59/59` L4 live cert** (`295/295` ability slots, `0` crashes); SSOT Dot Matrix &amp; verdict ledger; `$0.0201` sweep. |
| **053** | `Dec 29` | 21 (21 / 0) | Playable-Core `69.8% → 94.0%`; **`55/55` maps**; **`944/944` cards** (`0` stubs); Havok NavMesh A*; `2`-client PvP cert. |
| **054** | `Dec 29` | 13 (10 / 3) | Track C `14/14` (`100%`); **`55/55` maps live-certified** (`19+18+18`, `0` fails, `+$0.0007`); 3-device physical LAN E2E. |
| **055** | `Dec 30` | 27 (15 / 12) | 2-device Wi-Fi soak (`211.42s`, `0` jitter spikes); native `windows-11` Winsock2 parity; honest `94.4% → 93.6%` downgrade. |
| **056** | `Dec 31` | 38 (26 / 12) | Portraits (`p = 0.010 → 0.987`); 3D combat bots; **first native `windows-11` DX11 live 3D Siege**; 3-OS LAN soak. |
| **057** | `Dec 31` | 48 (31 / 17) | 55-map collision/KillZ (`116,685` samples, `0` deep hits); **Track B `27/27` L4**; harsh `tc netem` soak (`320.67s` / `352.19s`). |
| **058** | `Jan 01` | 30 (19 / 11) | Flagship Siege `0→4` across `3` maps; capture-point ring HUD (`33/33`); **2-device LAN POV isolation**; `94` ledger verdicts. |
| Total Post-Regent (`3dbdebf..9546346`) | `8.36d` | 480 (393 / 87) | `1,287` files · `+406,479 / -10,915` LOC · `1,450` Rust + `558` Python tests · `$4.190097` QA spend | {.is-subtotal}

meta: Bracket counts come from `git rev-list` between consecutive milestone ledger additions on `main`. Flight 046 landed its ledger mid-flight, so trailing Flight 046 commits appear inside Flight 047's bracket; the sum (`480`) is exact.

Two subtle bugs deserve special mention because they show how quickly real-load testing exposes shortcuts:

1. **Fixed audio bank pool exhaustion:** Preloading `50` archetypes inside the test range overflowed the legacy client's fixed soundbank pool (`99` load failures and `-96.0 dBFS` silence). Capping the default preload to `16` dropped failures to `0` immediately.
2. **State-constant shadowing &amp; reliable-queue storms:** Thirteen duplicate local player-state constants caused `3` live fatal client crashes until a CI lint banned them permanently. Later, under 9-bot Siege bursts over Wi-Fi, pre-sequenced events evicted out of the outbox and triggered `25.0`-second reliable-packet disconnect storms, eliminated by an ACK-clocked reliable queue (`cap=128`) and move coalescing.

## 4. Model Routing: 100% Gemini Pool &amp; The Rise of Helium Medium {#model-routing}

The Dec 23 Regent study spotted a surprising flaw: `Helium XHigh` burned `+32.3%` more non-cached tokens per step than `Helium High` while hitting `2.78x` worse edit-mismatch errors. We changed our defaults for this run, and every single token in the post-Regent cohort stayed inside the **100% Gemini pool** (`$0.00` 3P / Claude spend):

caption[id=model-routing-caption]: Post-Regent 482-session breakdown by Gemini model and thinking tier
| Model &amp; Thinking Tier | Sessions | Steps | In + Cache + Out | Thought | KV Hit % | Non-Cached / Step | Raw Err % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Gemini Neon (High)** | 123 | 27,341 | 1,682.52M | 4.54M | 96.44% | 2,441.5 | 3.27% |
| **Gemini Neon (XHigh)** | 43 | 18,755 | 1,484.23M | 2.87M | **96.88%** | 2,677.6 | **2.36%** |
| **Gemini Helium (Medium)** | **176** | 22,084 | 905.20M | 1.62M | 95.45% | **2,022.3** | 3.55% |
| **Gemini Helium (High)** | 105 | 13,229 | 587.05M | 1.34M | 95.75% | 2,216.7 | 4.23% |
| **Gemini Helium (XHigh)** | 12 | 1,228 | 56.19M | 0.21M | 95.02% | 2,670.6 | 4.75% |
| **Gemini Neon (Medium)** | 20 | 1,725 | 48.14M | 0.14M | 93.57% | 1,993.2 | 1.89% |
| **Gemini Hydrogen (Med/Low/High)** | 3 | 185 | 2.13M | 0.01M | 83.89%–89.33% | 1,373.1–2,044.9 | 0.00%–11.11% |
| Total (100% Gemini Pool) | 482 | 84,547 | 4,765.46M | 10.72M | 96.25% | n/a | 3.30% | {.is-subtotal}

meta: `Non-Cached / Step` equals `(input + output) / steps`. Zero 3P / Claude sessions ran inside this cohort.

The routing correction worked cleanly. **Helium Medium** (`176` sessions, `905.20M`) replaced Helium High as the workhorse builder tier at `2,022.3` non-cached tokens per step, shrinking **Helium XHigh** from `16.3%` of sessions in the Dec 23 study to just **`2.5%` (`12` sessions)**. Meanwhile **Neon (High + XHigh)** absorbed **`66.5%`** of all tokens (`3,166.75M`) at `96.44%` to `96.88%` KV hit and the lowest sustained error rate (`2.36%` on XHigh).

Tool habits shifted too. Inside `18,315` `run_command` calls, agents invoked `agyis re` **`1,921` times** (`3.59%` raw error rate) while cutting raw `objdump` down to **`410` calls** across `4x` more sessions (half the raw `808` spike we saw before `v2.1.3` fixed 64-bit integer bounds). Fleet orchestration ran entirely over MCP (`488` `fleet_*` calls, `0` errors on `fleet_land` and `fleet_init_session`), while `read_file` still dominated context volume at **`112.68 MB` of `187.84 MB` total tool output** (`60.0%`).

## 5. Fleet Emergence: Four Metered Machines, One DX11 Node, Zero Blind Merges {#fleet-emergence}

:::figure dual xray-native dark="../../assets/studio/immortal-fleet-in-action-dark.webp" dark_fallback="../../assets/studio/immortal-fleet-in-action-dark.jpg" light="../../assets/studio/immortal-fleet-in-action-light.webp" light_fallback="../../assets/studio/immortal-fleet-in-action-light.jpg" alt_dark="Dark editorial studio workstation depicting the five-node cross-OS fleet desk: a four-display linux-desktop anchor flanked by a macos-arm64 mini, a linux-laptop hypervisor hosting windows-11 DX11 verification, and a linux-handheld APU" alt_light="Daylight editorial studio workstation depicting the five-node cross-OS fleet desk: a four-display linux-desktop anchor flanked by a macos-arm64 mini, a linux-laptop hypervisor hosting windows-11 DX11 verification, and a linux-handheld APU" width="1344" height="756" loading="lazy" caption="Physical 5-node cross-OS fleet topology: four telemetry-metered Antigravity hosts (`linux-desktop` 4-display anchor, `macos-arm64` mini, `linux-laptop` hypervisor, and `linux-handheld` 8T APU) plus the native `windows-11` DirectX 11 verification node hosted on `linux-laptop`."
:::

Seven Project Immortal fleet runs (`50` board members, `327` board messages, `24` harvested landings, `18` retained remote branches, and `21` local subagent branches) turned a solo workstation into a heterogeneous cross-OS mesh.

Crucially, we distinguish **`4` telemetry-metered Antigravity machines** (`linux-desktop`, `linux-laptop`, `linux-handheld`, `macos-arm64`) from **`1` native `windows-11` DirectX 11 verification node** (a GPU-passthrough VM hosted on `linux-laptop` that executed Winsock2 and live 3D rendering certification without running an Antigravity agent session inside the VM), making **`5` physical/virtual OS nodes total**:

caption[id=fleet-nodes-caption]: Post-Regent telemetry by anonymized OS class and surface (4 metered machines + 1 DX11 verification node)
| OS Class | Surface | Sessions (Root / Sub) | Steps | In + Cache + Out | Share % | KV Hit % | Raw Err % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `linux-desktop` (24T anchor) | IDE | 423 (12 / 411) | 74,301 | 4,144.02M | 86.96% | 96.14% | 3.32% |
| `linux-desktop` (24T anchor) | CLI | 29 (4 / 25) | 4,385 | 210.15M | 4.41% | 96.52% | 2.98% | {.is-child}
| `linux-laptop` (16T VM host) | CLI | 6 (6 / 0) | 1,857 | 146.27M | 3.07% | 97.34% | 3.91% |
| `linux-handheld` (8T APU) | CLI | 5 (5 / 0) | 1,685 | 143.45M | 3.01% | **98.13%** | 3.12% |
| `linux-handheld` (8T APU) | IDE | 11 (1 / 10) | 822 | 16.06M | 0.34% | 89.22% | 1.08% | {.is-child}
| `macos-arm64` (cleanroom QA) | CLI | 8 (8 / 0) | 1,497 | 105.50M | 2.21% | 97.11% | 3.95% |
| `windows-11` (RTX 3050 DX11) | Verify node | n/a *(no AGY agent)* | n/a | n/a | n/a | n/a | n/a |
| Total Metered (4 AGY Nodes + 1 DX11) | IDE 87.3% / CLI 12.7% | 482 (36 / 446) | 84,547 | 4,765.46M | 100.00% | 96.25% | 3.30% | {.is-subtotal}

meta: Remote Antigravity fleet nodes contributed `30` sessions (`411.28M` tokens, `8.63%` of total), with `linux-handheld` CLI hitting the highest cache reuse on the mesh (`98.13%`).

Running real heterogeneous hardware immediately taught us four rules no single-box benchmark ever exposes:

- **Hardware-aware compute fences:** Because `linux-laptop` hypervised the `windows-11` VM with only `~3.4 GiB` of host RAM free, its brief banned compiling Rust while the VM ran. On `linux-handheld`, a monitor caught a worker pinned at step `483` (`401k` tokens, `load=8.93`, 15m) re-running mutation loops on a 15W APU; the coordinator intervened immediately to move heavy compiles off the handheld.
- **Capability-aware routing:** `macos-arm64` excelled as a fast cleanroom Python builder and adversarial `Author != Verifier` code auditor (catching `NEEDS_FIX` defects before merge), while Rust compilation and Linux test verification routed automatically to Linux peers.
- **Silent-monitor circuit breakers:** When a monitor drifted silently (`lag=1`, `64` silent steps, `194,698` silent tokens), the coordinator tripped a stale-cursor hard cap and killed the loop before it wasted context.
- **Live Regent Governor supervision (`v2.3.0-dev0`):** During Flight 057, a separate read-only Governor conversation supervised the coordinator for `1h 36m` (`14` adaptive ticks, `3` `/crosstalk` steers): unsticking two reverse-engineering workers waiting on a nonexistent capture in `5` minutes, rotating two verifiers approaching the `512k` ceiling (`94.7%` and `87.9%`) so fresh `-2` incarnations cracked four mysteries in `6` minutes, and purging `3` orphaned virtual compositors to drop VRAM from `53%` to `33%` before a clean `GOAL_COMPLETE` seal at `69.5%` coordinator context.

## 6. Tiered Cognitive QA: Catching What Green Tests Miss {#cognitive-qa}

:::figure dual xray-native dark="../../assets/studio/immortal-cognitive-qa-dark.webp" dark_fallback="../../assets/studio/immortal-cognitive-qa-dark.jpg" light="../../assets/studio/immortal-cognitive-qa-light.webp" light_fallback="../../assets/studio/immortal-cognitive-qa-light.jpg" alt_dark="Macro dark studio study of a three-stage anodized aluminum calibration instrument with teal chamfer and amber safety interlock" alt_light="Macro daylight studio study of a brushed silver three-stage calibration instrument on pale travertine stone" width="1344" height="756" loading="lazy" caption="Three-stage verification philosophy: deterministic telemetry and DSP/CV checks at $0, warm local multimodal triage at $0, and surgical cloud multimodal judgment reserved strictly for visual/perceptual pass-fail calls, totaling $4.19 across all 13 flights."
:::

Our biggest lesson from Acts I through IV is simple: **a 100% green unit test suite can still ship an invisible player, a silent weapon, a missing capture ring, and leaked enemy damage numbers.**

:::compare style="duo" aria-label="Blind green tests versus tiered cognitive and perspective-normalized QA"
### Blind Green Tests (Flight 045 Baseline)
- Unit tests and mutation kills pass while rendered players load invisible and mute
- Single-perspective headless probes miss leaked damage numbers and wrong-team First Blood polarity
- Full-box desktop grabs steal focus and collide with the operator's mouse and keyboard
- Manual human triage notices regressions hours after a batch of merges has already landed
- Unbounded cloud VLM polling burns budget on healthy frames and identical log lines
---
### Tiered Cognitive &amp; POV-Normalized QA (Flights 046–058)
- Stage 0 deterministic `LogOracle`, audio DSP onsets, and visual CV catch silence and crashes at `$0`
- Stage 1 local VLM triage (when VRAM allows) filters routine frames at `$0` before cloud escalation
- Stage 2 multimodal judge scores real pixels (`0.010 → 0.987` portraits, `0.9488` victory banner, `0.9772` POV isolation)
- Focus-free virtual Wayland compositors (`libei` + `28 ms` capture + null audio sink) run unattended in parallel
- Physical 2-device LAN checks verify opposite team polarity and `94` honest ledger verdicts (`<$0.02` across F054–F058)
:::

Adding the cost discipline surprised even us. The initial `50/50` archetype sweep in Flight 050 spent **`$4.00`** of a `$95.00` monthly cap. Once Stage 0 deterministic checks, audio DSP, and tight Stage 2 multimodal prompts settled in, incremental cloud QA spend collapsed to **pocket change**: **`$0.0201`** for all 9 exotic archetypes in Flight 052B, **`+$0.000733`** for all 55 cooked maps in Flight 054, **`~$0.0029`** in Flight 056, **`~$0.003`** in Flight 057, and **`$0.0104`** in Flight 058, bringing cumulative spend across all 13 flights to **`$4.190097`**.

Just as important was epistemic honesty. Agents stopped trying to paint every red cell green: Flight 055 downgraded a gateway RPC suite from `94.4%` to `93.6%` after proving a client-local NULL dereference; Flight 058 kept **3 visual P1s explicitly `partial`** (an invisible 3D payload mesh, mid-round post-death mount state, and an objective-mode recap overlay) rather than fudging a pass.

## 7. What We Carried Back Into Agyis Harness {#harness-takeaways}

:::takeaway stat="4.77B · $4.19 · 96.25%"
Every rough edge this cleanroom gauntlet exposed became a first-class fix in **Agyis Harness `v2.2` and `v2.3.0-dev0` (`ADR-037`)**: banning unbounded marathon RE probes, lifting the compactor cap to `8,192` chars for read-only probes, eliminating anti-loop false denials on coordinator board calls, adding stale-cursor circuit breakers for silent monitors, pinning `regent_governor` read-only supervision roles, and tracking `HOT_WORKERS` context utilization before workers hit the `512k` ceiling.
:::

Human playtesting still won the final word. Automated QA cleared `59/59` archetypes and `55/55` maps, yet operator playtests after Flight 048 and Flight 057 caught the exact feel and perspective defects that forged our best verification gates. That balance (**autonomous speed backed by honest metrics, cross-node skeptics, and a human in the pilot's seat**) is the real takeaway of `4.77B` tokens.

Everything built inside **Agyis Harness** is open source under `Apache-2.0`. The private cleanroom testbed remains asleep to the public while the official live servers are running.

:::trademark
*Paladins* and *Paladins: Champions of the Realm* are registered trademarks of Hi-Rez Studios / Evil Mojo Games. Project Immortal is an independent, non-commercial fan initiative currently on indefinite hiatus and is not affiliated with, endorsed by, or sponsored by Hi-Rez Studios or Evil Mojo Games. Agyis Harness is independent open-source agentic runtime infrastructure released under Apache License 2.0.
:::
