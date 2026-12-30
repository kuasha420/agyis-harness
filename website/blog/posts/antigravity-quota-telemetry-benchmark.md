+++
slug = "antigravity-quota-telemetry-benchmark"
title = "Antigravity Quota & Caching Decoded: Full 5-Tier Empirical Baseline"
date = "2026-12-24"
author = "Arafat Zahan (@kuasha420)"
badge = "Field Study"
tags = ["Field Study", "Architecture", "Release"]
read_time = "11 min read"
featured = false
era_lock = "none"
immortal_relic = false
historical_freeze = true
lead = "Why opaque percentage bars fuel community confusion, what 30 controlled live arms across Pro Trial, Paid Pro, and Ultra 20x actually cost down to the sixth decimal place, and how 75,544 real steps separate true cache behavior from idle TTL myths."
description = "Full empirical transparency on Google Antigravity account limits and quota burn: exact measured dollar caps for Pro Trial ($15/$60), Paid Pro ($30/$120 Gemini, $2.50/$5 3P), and Ultra 20x ($600/$2,400 Gemini, $25/$50 3P), inferred Ultra 5x, unbenchmarked Starter (Free/Plus), the silent 3x Carbon surcharge, and 75,544-step KV cache telemetry."
og_description = "Exact measured dollar quota buckets across Pro Trial, Paid Pro, and Ultra 20x (asymmetric 20x Gemini vs 10x 3P Claude), the 3.0x Carbon surcharge, and 75,544-step prompt-cache telemetry."
twitter_description = "Hard numbers for Antigravity quotas: Pro Trial ($15/$60), Paid Pro ($30/$120 Gem, $2.50/$5 3P), Ultra 20x ($600/$2,400 Gem, $25/$50 3P), Carbon 3x surcharge, and 5-min cache TTL."
card_excerpt = "Hard numbers across Pro Trial ($15/$60), Paid Pro ($30/$120 Gem, $2.50/$5 3P), inferred Ultra 5x, and Ultra 20x ($600/$2,400 Gem, $25/$50 3P), plus the 3.0x Carbon surcharge and 75,544-step cache audit."
card_cta = "Read field study"

[cover]
dark = "assets/art/art-trajectory-optics.webp"
light = "assets/art/art-trajectory-optics-light.webp"
alt_dark = "Obsidian and crimson optical spectrum metering rings representing full-spectrum Antigravity quota telemetry"
alt_light = "Porcelain and carmine optical spectrum metering rings representing full-spectrum Antigravity quota telemetry"
xray_native = false

[[stats]]
figure = "$600 / $2,400"
label = "Ultra 20x Gemini cap"
sub = "5h / wk · 20.0x Paid Pro"

[[stats]]
figure = "$25 / $50"
label = "Ultra 20x 3P Claude cap"
sub = "5h / wk · 10.0x Paid Pro"

[[stats]]
figure = "95.56%"
label = "Desktop KV hit (<60s)"
sub = "75,544 transitions audited"

[[stats]]
figure = "3.0x"
label = "Carbon quota surcharge"
sub = "$12 / $0.60 / $60 effective"

[[crosslinks]]
href = "../regent-990m-field-study/"
tag = "Field Study"
title = "990.4M Tokens in 24 Hours"
desc = "See how these routing economics scaled across 1.341B combined sprint tokens at 92.27% KV hit."

[[crosslinks]]
href = "../../telemetry/"
tag = "Observatory"
title = "Proof Observatory"
desc = "Inspect the SHA-256 verified telemetry bundles across 4,815 real sessions."

[[crosslinks]]
href = "../../regent/"
tag = "Interactive"
title = "Regent v2.1.0 Showcase"
desc = "Explore the Watchtower v2 Cockpit, MCP Pruner Lab, and four-tier latency ladder."

[[crosslinks]]
href = "../regent-v2-1-field-note/"
tag = "Release"
title = "Regent v2.1.0 Field Note"
desc = "How lossless MCP pruning and wakeup hydration cut waste before quota even enters the picture."
+++

:::notice aria-label="Empirical transparency and measurement boundary"
**Empirical Transparency Notice:** Every dollar figure below is tagged by epistemic basis: **Measured** (calibrated directly via settled IEEE-754 float64 `agy usage --json` brackets against raw local SQLite protobuf `gen_metadata` across 30 live arms on `2026-12-17`, `2026-12-20`, and `2026-12-24`), **Inferred** (extrapolated mathematically from verified adjacent tiers and explicitly marked as unprobed), or **Unbenchmarked** (documented in official [Antigravity Plans](https://antigravity.google/docs/plans) without a live local probe). Official quota allocations remain subject to change by Google to manage system capacity.
:::

## 1. Why We Measured the Bars Instead of Guessing {#methodology}

Every week, developer threads argue over why one user burns 6% of their Antigravity 5-hour quota in a single prompt while another runs multi-agent swarms for hours. Most of that confusion happens because the UI exposes rounded percentages while billing runs on a cost-weighted API dollar ledger underneath.

The official CLI command `agy usage --json` returns double-precision `remaining_fraction` values (16 significant digits) across four separate buckets: `gemini-5h`, `gemini-weekly`, `3p-5h`, and `3p-weekly`. Meanwhile, every Desktop IDE (`v2.41.2-1` and `v2.42.0-1`) and CLI (`agy 1.5.32` and `1.6.1`) conversation writes exact backend `UsageMetadata` protobuf records (`input_tokens`, `cache_read_tokens`, `output_tokens`, `thought_tokens`, and `estimatedTokensUsed`) to local SQLite.

By running identical, read-only 3-turn analysis tasks sequentially inside one process with settled before/after snapshots (plus reconciling every overlapping parent IDE call by step timestamp), we solved the exact underlying dollar caps and per-model multipliers across three live account tiers and cross-checked every structural finding against `1,947` historical workstation conversation databases (`75,544` same-model transitions under 60 seconds).

## 2. The Complete 5-Tier Antigravity Quota Spectrum {#five-tier-spectrum}

Combining our three controlled live benchmarks (**Pro Trial** on `2026-12-17`, **Paid Google AI Pro** on `2026-12-20`, and **Google AI Ultra 20x** on `2026-12-24`) with the official plan structure in [antigravity.google/docs/plans](https://antigravity.google/docs/plans) gives the full five-tier picture:

caption[id=tier-matrix-caption]: Complete 5-tier Antigravity dollar quota cap matrix (Measured vs Inferred vs Unbenchmarked)
| Account Tier &amp; Pool | Basis | Retail / mo | Cadence | 5h Cap ($) | Weekly Cap ($) | Wk / 5h | vs Paid Pro | Peak API / mo |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| **Antigravity Starter (Free / Plus)**<br>*Helium &amp; Hydrogen only* | **Unbenchmarked** | $0 / $4.99 | Weekly only | N/A | Unmeasured | N/A | &lt;0.5x | Unmeasured |
| **Pro Trial: Gemini Pool**<br>*Measured 2026-12-17 (7 arms; no 3P)* | **Measured** | $0 promo | 5h + Weekly | **$15.00** | **$60.00** | 4.00x | 0.50x | $260 |
| **Paid Pro: Gemini Pool**<br>*Measured 2026-12-20 (7 Gemini arms + IDE)* | **Measured** | $19.99 | 5h + Weekly | **$30.00** | **$120.00** | 4.00x | **1.00x** | $520 |
| **Paid Pro: 3P Pool (Claude 5.5)**<br>*Measured 2026-12-20 (3 Claude arms)* | **Measured** | *(included)* | 5h + Weekly | **$2.50** | **$5.00** | **2.00x** | **1.00x** | $21.65 | {.is-child}
| **Ultra 5x: Gemini Pool**<br>*Extrapolated from verified 1x to 20x line* | **Inferred** | $99.99 | 5h + Weekly | ~$150.00 | ~$600.00 | 4.00x | 5.0x | ~$2,598 |
| **Ultra 5x: 3P Pool (Claude 5.5)**<br>*Bracket: 2.5x proportional to 5.0x literal* | **Inferred** | *(included)* | 5h + Weekly | ~$6.25-$12.50 | ~$12.50-$25.00 | 2.00x | 2.5x-5.0x | ~$54-$108 | {.is-child}
| **Ultra 20x: Gemini Pool**<br>*Measured 2026-12-24 (9 arms + 3 IDE calls)* | **Measured** | $199.99 | 5h + Weekly | **$600.00** | **$2,400.00** | **4.00x** | **20.0x** | **$10,392** | {.is-subtotal}
| **Ultra 20x: 3P Pool (Claude 5.5)**<br>*Measured 2026-12-24 (4 Claude arms)* | **Measured** | *(included)* | 5h + Weekly | **$25.00** | **$50.00** | **2.00x** | **10.0x** | **$216.50** | {.is-subtotal}

> Google AI Ultra 20x is genuinely 20.0x Paid Pro on Gemini ($600 per 5h / $2,400 per week, worth over $10,390/mo in API tokens at full weekly saturation). On third-party Claude 5.5, however, Ultra 20x scales by only 10.0x ($25 per 5h / $50 per week), widening the Gemini-to-3P pool ratio to 24x per 5 hours and 48x per week.

Two structural rules hold across every paid tier we measured:

- **Weekly-to-5h multipliers differ by pool:** Gemini grants **4.00x** the 5-hour cap per week (four full 5-hour sprints per week), while the 3P pool grants only **2.00x** (two 5-hour sprints exhaust the entire weekly Claude budget).
- **Reset clocks start lazily per pool:** Neither the 5-hour nor the 7-day clock starts ticking until the first request hits that pool. During our Ultra 20x run, `gemini-5h` started at `11:21:02Z` while `3p-5h` stayed at `100%` with no reset timestamp until the first Claude call at `11:39:37Z`.

## 3. Effective Per-Model Billing &amp; The Silent 3x Carbon Surcharge {#model-rates}

Every Gemini pool call bills `thinking_tokens` **1:1 at the output token rate** (5x uncached input, 100x cache read). Across both Paid Pro and Ultra 20x, all standard models matched published API weights to five significant digits, with one major exception: **Gemini 4 Carbon carries an undisclosed 3.0x quota surcharge** relative to its standard Developer API rate (`$4 / $0.20 / $20` on `ai.google.dev` vs `$12 / $0.60 / $60` inside Antigravity).

caption[id=model-rates-caption]: Empirically verified Antigravity effective billing rates per 1M tokens
| Model Family | Pool | Uncached In | Cache Write | Cache Read | Out + Thought | Billing Multiplier &amp; UI Estimator |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **Gemini Helium** | Gemini | $1.50 | *implicit ($1.50)* | $0.075 | $7.50 | 1.0x API; UI overestimates +32% to +33% |
| **Gemini Hydrogen** | Gemini | $1.50 | *implicit ($1.50)* | $0.075 | $7.50 | 1.0x API; UI overestimates +33% to +41% |
| **Gemini Neon** | Gemini | $3.00 | *implicit ($3.00)* | $0.150 | $15.00 | 1.0x API (2x Helium/Hydrogen); UI +32% to +33% |
| **Orchestrator (Neon &amp; Carbon)** | Gemini | *per invoked call* | *implicit* | *per call* | *per call* | Read-only turns stayed 9/9 on Neon ($3/$0.15/$15) |
| **Gemini Carbon (Med &amp; High)** | Gemini | **$12.00** | *implicit ($12.00)* | **$0.600** | **$60.00** | **3.0x API surcharge** (4x Neon, 8x Helium) |
| **Claude Sonnet 5.5** | 3P | $2.00 | **$2.50** (~91%) | $0.100 | $10.00 | Vertex 1.25x cache write; UI underestimates -15% to -16% |
| **Claude Opus 5.5** | 3P | $4.00 | **$5.00** (~91%) | $0.200 | $20.00 | Vertex 1.25x cache write; UI underestimates -15% to -16% |

Notice the subtle orchestration result we observed on Ultra 20x: selecting `Orchestrator (Carbon)` (`gemini-pro-orchestrator`) did **not** flat-bill Carbon's 3.0x surcharge. On our read-only investigative prompt, all 9 calls executed on `Gemini Neon (High)` and billed at Neon's exact `$3.00 / $0.15 / $15.00` rate. Antigravity meters each individual call by the underlying model that actually ran.

## 4. Controlled 13-Arm Ultra 20x Benchmark Receipts (agy 1.6.1) {#ultra-benchmark}

All 13 arms ran sequentially inside one driver process on `2026-12-24` (`11:23:33Z` to `11:44:24Z`) with `0.00000%` cross-pool leakage. Pre-benchmark parent Desktop calls (`$0.566972`) independently implied **`$599.9882` 5h / `$2,399.65` weekly**. Across all 9 Gemini arms (`$3.760737`) plus 3 reconciled Desktop overlap calls (`$0.089098`) totaling `$3.849835`, observed pool burn was `0.641632%` (5h) and `0.160402%` (weekly), solving to **`$600.0066` 5h / `$2,400.12` weekly** (a `-0.000007%` residual).

caption[id=ultra-arms-caption]: 13-arm controlled Google AI Ultra 20x benchmark (standardized 3-turn read-only fleet_tokens.py task)
| Arm (agy 1.6.1) | Pool | Calls | Turn-0 Act (Est) | Unc In / Cache | &gt;0 Hit % | Out / Thought | API $ | 5h Delta | Implied 5h | Tasks / 5h (Wk) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `helium_medium` | Gem | 5 | 25,793 (34,155) | 37.9K / 101.4K | 89.3% | 1,029 / 473 | $0.0758 | 0.01263% | $600.04 | **~7,918** (~31.7K) |
| `hydrogen_medium`* | Gem | 5 | 26,501 (35,254) | 39.1K / 105.9K | 89.4% | 1,214 / 1,441 | $0.0865 | 0.01442%* | $600.01* | **~6,934** (~27.7K) |
| `helium_xhigh` | Gem | 9 | 25,790 (34,155) | 49.6K / 227.6K | 90.5% | 1,748 / 2,727 | $0.1251 | 0.02084% | $600.27 | ~4,799 (~19.2K) |
| `neon_medium` | Gem | 5 | 25,799 (34,155) | 37.7K / 103.9K | 89.7% | 1,262 / 1,261 | $0.1665 | 0.02776% | $599.88 | ~3,603 (~14.4K) |
| `neon_high` | Gem | 5 | 25,788 (34,154) | 38.7K / 104.2K | 89.0% | 1,388 / 1,998 | $0.1825 | 0.03041% | $600.10 | ~3,288 (~13.1K) |
| `orchestrator_neon` | Gem | 9 | 26,752 (35,581) | 50.6K / 231.1K | 90.7% | 1,634 / 1,972 | $0.2406 | 0.04010% | $599.95 | ~2,494 (~10.0K) |
| `orchestrator_carbon`* | Gem | 9 | 26,747 (35,581) | 50.6K / 230.7K | 90.6% | 1,624 / 2,028 | $0.2413 | 0.04021%* | $599.93* | ~2,487 (~9.9K) |
| `carbon_medium` | Gem | 9 | 25,791 (34,155) | 76.2K / 187.5K | 78.8% | 1,456 / 546 | **$1.1471** | 0.19118% | $600.01 | ~523 (~2,092) |
| `carbon_high` | Gem | 9 | 25,797 (34,155) | 83.7K / 219.9K | 79.2% | 1,634 / **4,357** | **$1.4954** | 0.24924% | **$600.00** | ~401 (~1,605) |
| `claude_sonnet_med` | 3P | 5 | 38,301 (32,324) | 46.7K / 159.1K | **95.0%** | 1,603 / 0 | $0.1469 | 0.58761% | $25.00 | ~170 (~340) |
| `claude_sonnet_high` | 3P | 5 | 38,289 (32,323) | 35.3K / 170.5K | **95.0%** | 1,600 / 0 | $0.1195 | 0.47805% | $25.00 | ~209 (~418) |
| `claude_opus_med` | 3P | 5 | 38,289 (32,323) | 46.9K / 159.2K | **94.9%** | 1,704 / 0 | $0.2966 | 1.18652% | $25.00 | **~84** (~169) |
| `claude_opus_high` | 3P | 5 | 38,288 (32,322) | 36.7K / 172.1K | **94.2%** | **3,036** / 0 | $0.2751 | 1.10049% | $25.00 | ~91 (~182) |
meta: * Adjusted for exact timestamp-matched parent Desktop overlap calls (`$0.025732` during `hydrogen_medium` and `$0.063367` during `orchestrator_carbon`); raw observed 5h deltas were `0.01871%` and `0.05078%`.

## 5. Why Claude Feels Tight Even on Ultra 20x {#claude-3p-proof}

Paradoxically, Claude 5.5 delivered the **highest** short-run prefix cache hit rate in the entire benchmark (`94.2%` to `95.0%` consecutive hit, plus an `11,383`-token Turn-0 shared-prefix cache hit when a second session started within 60 seconds). Yet users routinely hit 3P walls far faster than Gemini walls for four compounding reasons:

1. **A 24x smaller 5h pool (and 48x smaller weekly pool):** On Paid Pro, 3P is `$2.50` 5h / `$5.00` weekly. On Ultra 20x, 3P rises `10x` to `$25.00` 5h / `$50.00` weekly while Gemini jumps `20x` to `$600.00` 5h / `$2,400.00` weekly.
2. **Only two 5h windows per week:** The `2.00x` weekly/5h ratio means burning two full 5-hour Claude sessions locks out 3P for the rest of the 7-day cycle.
3. **Vertex 1.25x cache writes plus 1.48x heavier tokenization:** Identical workspace prompts tokenize to `38,289` tokens on Claude vs `25,791` on Gemini (`1.48x` heavier), while Antigravity's UI estimator understates Claude by `-16%` (`32,323` est vs `38,289` actual). Roughly `89.5%` to `92.1%` of uncached input bills at the `1.25x` 5-minute cache-write rate (`$2.50` Sonnet / `$5.00` Opus).
4. **Zero-free-parameter cap proof:** Subtracting `Medium - High` eliminates the shared `3,698`-token post-breakpoint tail completely: `Sonnet (Med - High)` gives `$0.027387 / 0.109559% = $24.9979` 5h (`$49.9985` wk), and `Opus (Med - High)` gives `$0.021511 / 0.086033% = $25.0026` 5h (`$50.0053` wk).

## 6. Debunking Four Community Myths (75,544-Step Telemetry) {#caching-myths}

Before our Ultra 20x run, we audited `1,947` raw local SQLite conversation databases (`1,619` Desktop IDE + `306` CLI) to test viral claims that Antigravity Desktop breaks KV caching on every internal loop or that `/compact` permanently destroys cache hits:

:::compare style="quarantine" aria-label="Community myths versus empirical evidence"
### Common Community Assumptions
- "Desktop invalidates the KV cache on every internal tool loop."
- "Turn-0 fixed overhead is 46K to 56.8K tokens and CLI/ACP eliminates it."
- "Running `/compact` leaves caching broken for the rest of the session."
- "`agy --output-format json` output tokens exclude thinking tokens."
---
### Empirical Protobuf Evidence
- Across `75,544` same-model steps (&lt;60s), Desktop hits **95.56%** aggregate (97.15% median, 1.04% cold), outperforming CLI (92.40%).
- Actual Desktop Turn-0 median is **24,729** tokens; the 46K claim comes from UI estimator overcount (+33% to +41%) plus user skills/rules (54.4% of overhead).
- Across `333` `step_type=23` compactions, `T+1` goes cold (70.9% overall, 96% recent) while cutting context 256K to 34K (-88%), then rebounds to **68.9% at T+2** and **81.0% at T+3**.
- On both `agy 1.5.32` and `1.6.1`, CLI JSON `usage.output_tokens` equals `db_out + db_thought` on **13/13** arms (and reports cumulative totals on `-r` resume).
:::

**What actually causes "15 to 20 prompts over 3 days" quota burn?** The backend implicit-cache TTL curve. Across all same-model transitions without compaction, cold `cache=0` misses stay near zero under 30 seconds (`0.65%` at 0-10s; `1.04%` at 10-30s), climb modestly at 1-4 minutes (`7.3%` to `11.8%`), then fall off a steep 5-minute cliff: **`23.7%` cold at 4-5 min, `38.3%` at 5-10 min, `66.9%` at 10-30 min, and `94.6%` cold past 30 min**. Pacing one prompt every 15 minutes re-prefills the full context window almost every turn.

## 7. Practical Quota Playbook &amp; Agyis Harness Wiring {#playbook}

Every measured and inferred tier in this report is now wired directly into `harness/trajectory/quota_pricing.py`, `agyis status`, `agyis audit fleet-tokens`, and the Watchtower v2 / MCP App Cockpit pricing panel:

- **Set your active tier explicitly:** Export `AGYIS_QUOTA_TIER=ultra_20x` (or `paid_pro`, `ultra_5x`, `pro_trial`, `starter`) so CLI and fleet-token audits report exact 5-hour pool utilization percentages for your plan.
- **Use Gemini Helium (Medium) as the workhorse:** Priced identically to Hydrogen (`$1.50 / $0.075 / $7.50`), Helium Medium emitted 3x to 4x fewer thinking tokens on identical tasks (~7,900 tasks per 5h on Ultra 20x, ~432 on Paid Pro).
- **Reserve Carbon and Opus for high-leverage passes:** Carbon High burns `8.2x` faster than Neon High (`19.7x` faster than Helium Medium) because of its 3.0x surcharge and 8.0x thinking expansion. Keep 3P Claude Opus/Sonnet for targeted architecture reviews or tie-breakers rather than bulk swarm workers.
- **Batch turns inside 4 minutes &amp; prune Turn-0 bloat:** Keeping follow-up prompts inside the 4-minute implicit-cache window avoids the 5-minute TTL cliff, while trimming unused `SKILL.md` files and oversized rules cuts every cold Turn-0 and post-`/compact` `T+1` re-prefill. Run `agyis audit inventory` to inspect your exact local Turn-0 customization footprint.
