+++
slug = "fleet-five-days-five-machines"
title = "5 Machines, 999 Sessions, 9 Rate Limits: Five Days Inside a Self-Hosted Fleet"
date = "2026-12-30"
author = "Arafat Zahan (@kuasha420)"
badge = "Field Study"
tags = ["Field Study", "Architecture"]
read_time = "7 min read"
featured = false
era_lock = "xray"
immortal_relic = false
historical_freeze = true
lead = "Five days running one agent harness across Linux desktop, laptop, handheld, Windows 11, and macOS Apple Silicon: 999 sessions, 1,164.3 agent-hours, 95.69% KV cache hit, just 9 rate limits, and the real cross-OS bugs we caught and fixed before GA."
description = "Empirical 5-day soak study of a 3-OS, 5-machine Agyis Harness /fleet: 999 sessions, 7.23B tokens at 95.69% KV cache hit, 98.2% Gemini-first routing with 9 quota 429s, and post-mortems of every cross-OS bug fixed before v2.2.0 GA."
og_description = "999 sessions, 1,164.3 agent-hours, 95.69% KV cache hit across every single node, and just 9 quota 429s (0 on all 4 remote machines)."
twitter_description = "5 days, 5 machines, 3 operating systems, 999 sessions, 7.23B tokens, and only 9 rate limits. Honest telemetry from the v2.2.0 X-Ray soak."
card_excerpt = "Empirical telemetry from 5 machines across Linux, macOS Apple Silicon, and Windows 11: 999 sessions, 95.69% KV cache hit, and 0 rate limits on all 4 remotes."
card_cta = "Read field study"

[cover]
dark = "assets/art/art-fleet-soak.webp"
light = "assets/art/art-fleet-soak-light.webp"
alt_dark = "Five optical prism nodes linked by phosphor cyan laser filaments on a dark radiographic rail representing the 5-machine fleet soak"
alt_light = "Five translucent optical glass prisms linked by teal refracted beams on a white clinical lightbox representing the 5-machine fleet soak"
xray_native = true

[[stats]]
figure = "999"
label = "Soak sessions (5d)"
sub = "5 machines · 3 OS classes"

[[stats]]
figure = "95.69%"
label = "Fleet KV cache hit"
sub = ">95.1% on every node"

[[stats]]
figure = "9"
label = "Total quota 429s"
sub = "0 on all 4 remotes"

[[stats]]
figure = "165/205"
label = "Remote slugs recovered"
sub = "Hub v2.2.0 backfill"

[[crosslinks]]
href = "../xray-v2-2-field-note/"
tag = "Release"
title = "Agyis Harness v2.2 X-Ray"
desc = "Overview of flagship /fleet, silent zero-waste hooks, and 22.66 ms code indexing."

[[crosslinks]]
href = "../guardrails-said-no-274-times/"
tag = "Field Study"
title = "The 274 Guardrail Denials"
desc = "Every pre-tool hook block across 81,464 calls, including 17 false denials fixed mid-soak."

[[crosslinks]]
href = "../steering-1164-agent-hours/"
tag = "Field Study"
title = "Steering 1,164 Agent-Hours"
desc = "How 587 human interventions cluster inside root orchestrators instead of subagents."

[[crosslinks]]
href = "../../telemetry/"
tag = "Observatory"
title = "Proof Telemetry Observatory"
desc = "Inspect the SHA-256 verified 6,978-session export behind these numbers."
+++

:::notice aria-label="Privacy and anonymization note"
**Privacy Note (`PSL-INV-008`):** Every machine hostname in this study is anonymized strictly to its OS class (`linux-desktop`, `linux-laptop`, `linux-handheld`, `windows-11`, `macos-arm64`). Non-public repositories appear only under generic labels (`web-app-a`, `creative-studio-b`, `game-app-a`). Raw prompts, local paths, IP addresses, and credentials are excluded.
:::

## Five days across three operating systems {#soak-overview}

Most agent harnesses are benchmarked on one clean Linux box for twenty minutes. Between `2026-12-25T16:56Z` and `2026-12-30`, we pointed **Agyis Harness `v2.2.0`** at five real machines across three operating systems and lived inside the resulting **`/fleet`** for five consecutive days.

During that 5-day soak, the fleet executed **`999` sessions** (`826` autonomous subagents = `82.7%`, `173` root orchestrators), **`135,415` steps**, **`81,464` tool calls**, and **`1,164.3` cumulative agent-hours**. It moved **`7.23B` total tokens** (`309.1M` uncached input, `6,870.3M` cache read, `30.5M` output, `17.3M` thought) at a **`95.69%` KV cache hit rate**. That puts the full all-time exported corpus at **`6,978` sessions**, **`1,150,955` steps**, **`626,682` tool calls** (`2.86%` adjusted error rate), and **`29.01B+` tokens**.

> When every machine keeps its own cache warm above 95.1% and 98.2% of sessions stay Gemini-first, quota stops being a daily fire drill. Across 135,415 steps, all four remote nodes combined logged zero HTTP 429s.

## Per-machine breakdown {#per-machine}

:::svg-include path="includes/fleet-5node-chart.svg" caption="Five-day post-v2.1.6 soak across all five OS-class fleet machines: sessions, KV cache hit ratio (90% to 100% scale), and HTTP 429 quota hits."
:::

caption[id=fleet-nodes-caption]: Post-v2.1.6 soak metrics by anonymized OS class (2026-12-25T16:56Z to 2026-12-30)
| OS Class | Sessions (Sub) | Steps | Tool Calls | Raw Err % | Tokens | KV Hit % | 429s | Agent-Hrs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `linux-desktop` | 794 (694) | 116,898 | 70,288 | 2.69% | 6,354.9M | 95.74% | 9 | 1,072.0 |
| `linux-laptop` | 74 (52) | 7,008 | 4,154 | 4.07% | 363.5M | 95.45% | 0 | 50.5 |
| `linux-handheld` | 55 (22) | 4,066 | 2,461 | 4.71% | 191.2M | 95.30% | 0 | 10.5 |
| `windows-11` | 51 (45) | 4,647 | 2,821 | 4.64% | 180.7M | 95.19% | 0 | 16.8 |
| `macos-arm64` | 25 (13) | 2,799 | 1,744 | 3.15% | 137.0M | 95.31% | 0 | 14.4 |
| **Fleet Total** | **999 (826)** | **135,415** | **81,464** | **2.90%** | **7.23B** | **95.69%** | **9** | **1,164.3** | {.is-subtotal}

The gap in raw error rate between `linux-desktop` (`2.69%`) and the remote nodes (`3.15%` to `4.71%`) is not random noise. Remote nodes absorbed our hardest cross-OS portability tests (Windows Store Python stubs, PowerShell quoting, missing `rg` on macOS). Every one of those failures showed up in telemetry as actionable signal instead of disappearing into an unlogged SSH session.

## Why only 9 rate limits? {#quota-economics}

In the preceding Regent `v2.1.x` window (`Dec 17` to `Dec 25`), `751` sessions generated `62` quota 429s (`7.3/day`). In the `v2.2.0` soak, `999` sessions generated just **`9` quota 429s** (`1.8/day`, **`-85.5%`**):

- **Gemini-first routing:** `981` of `999` sessions (`98.2%`) ran on Gemini (`95.85%` of total token volume), with **Gemini Neon** carrying `72.93%` (`5,271.1M` tokens, `95.96%` cache hit) and **Gemini Helium** carrying `22.63%` (`1,635.7M` tokens, `94.84%` cache hit).
- **Selective 3P escalation:** Only `18` sessions (`1.8%`, `4.15%` token share) touched Claude/3P, earning a `96.61%` cache hit with `0` 429s.
- **Zero hook cache busts:** Silent append-only hooks plus `475` live `AGYIS:AST_FOLD` markers kept prefixes stable enough that throughput jumped to **`1,445.08M` tokens/day** (`2.23x` vs Regent, `14.25x` vs pre-v2.1.6) while `edit_file` failure rate dropped **`-32.1%`**.
- **Reliable `fleet_*` control plane:** Across **`937`** live `fleet_*` MCP calls, **`917` succeeded (`97.87%`)**, including **`100.00%`** on `fleet_land` (`35`), `fleet_post` (`134`), `fleet_plan` (`31`), and `fleet_init_session` (`23`).

## What broke across 3 OSes (and how we fixed it before GA) {#cross-os-postmortems}

Shipping a multi-OS fleet only earns trust if you publish the warts you hit along the way. Here are the concrete bugs our 5-day soak caught and resolved before cutting `v2.2.0` GA:

:::compare style="quarantine" aria-label="Soak defects versus GA fixes"
### Caught During the 5-Day Soak
- **Unquoted `fleet exec` splitting:** Passing `sh -c 'export PATH=...; cmd'` could split into bare `export`, risking leaked env vars in stdout.
- **Windows `schtasks` 72-hour kill:** Default scheduled-task settings left `\Agyis\TelemetrySync` stuck in `ready` without restart-on-failure.
- **Windows Store Python alias:** Remote workers hit `Microsoft\WindowsApps` stubs (`5x`) and missing `.venv\Scripts\pytest.exe` (`4x`).
- **Hub `v2.0.0` schema drop:** `0 / 205` remote sessions carried `workspace_slug` after sync because the production Hub dropped the field.
- **Slow repeat extracts:** `agyis audit extract` re-parsed every transcript on disk (`~145s` per run).
---
### Verified Fixes Landed for v2.2.0 GA
- **OS-aware quoting:** `shlex.join(tokens)` on POSIX and PowerShell single-quote escaping on Windows (`SAFE_OK` verified live with zero env leak).
- **Hardened task XML:** Added `<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>` and `<RestartOnFailure>` with direct Python execution.
- **PATH prioritization:** `win_probes.py` now prepends `uv`-managed Python and `.venv\Scripts` ahead of `WindowsApps`.
- **Hub `v2.2.0` + backfill:** Live redeploy and fleetwide `--backfill` recovered **`165 / 205` remote `workspace_slug`s** and sanitized **`822` leaked `model_display_name` rows**.
- **Incremental extract:** Preloading `(file_size_bytes, source_kind)` to skip unchanged append-only transcripts by size and source rank cut repeat `agyis audit extract` from **`2m25s` to `0.38s` (381x faster)**.
:::

A few smaller polish items stayed on our `v2.2.1` list rather than holding GA hostage: an optional `rg` check in `agyis doctor` for fresh `macos-arm64` machines, `'local'` node alias normalization (now live), and tighter one-line guidance for commit-verification receipts.

## Campaigns that ran inside the soak {#campaigns}

The soak was not synthetic benchmarking. Real work ran across the fleet every day: **`agyis-harness`** (`270` sessions, `38,313` steps, `247.7` hrs), **`Project Immortal`** cleanroom RE (`240` sessions, `43,238` steps, `277.2` hrs), **`knot-mesh`** (`57` sessions, `54.0` hrs), plus anonymized workloads including `creative-studio-b` (`54` sessions), `web-app-a` (`45` sessions), and `game-app-a` (`38` sessions, `270.0` hrs). The harness built, audited, and shipped itself while serving every other repo on the desk.
