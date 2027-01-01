<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Empirical Telemetry Baselines (Reconciled Post-RC10)

Authoritative ground-truth metrics compiled strictly from `data/*.json`, read-only `data/telemetry.db`, and controlled Issue #83 Route A/B/C experiments. Supersedes standalone legacy taxonomy drafts frozen at commit `0069329` (indexed under [`docs/archive/README.md#taxonomy`](../archive/README.md#taxonomy)).

---

## 1. Corpus Snapshots & Cohort Denominators

| Cohort Source | Sessions (`N`) | Steps | Tool Calls | Tool Errors | Interventions | Preceding Tool Failed |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Pre-RC5 Audit (`360_telemetry_audit`) | 1,720 | 387,426 | 236,847 | — | 3,270 | 26 (`0.80%`) |
| Failure Classifier (`classified_failures.json`) | 1,734 | 389,329 | 178,747 | 4,132 (`2.31%`) | 3,008 (`1.73/sess`) | — |
| Intervention Summary (`operator_interventions_summary.json`) | — | — | — | — | 3,275 | 26 (`0.79%`) |
| Live DB Snapshot (`data/telemetry.db`, 2026-11-11) | 2,875 | 598,911 | 424,817 | 11,510 (`2.71%`) | 5,604 (`1.95/sess`) | 113 (`2.02%`) |
| Gate 0 Canonical Corpus (`website/data/*.json`, 2026-11-25) | 3,856 | 742,273 | 405,666 | 13,128 (`3.24%`) | 7,056 (`1.83/sess`) | — |
| Live Exported Corpus (`website/data/*.json`, 2026-12-15) | 4,815 | 865,799 | 462,965 | 14,830 (`3.20%`; `2.88%` adj.) | 7,777 (`1.62/sess`) | — |
| Synced Post-`v2.1.6` Telemetry DB (`data/telemetry.db`, 2026-12-25) | 5,766 | 997,903 | 611,111 | — | 8,579 (`1.49/sess`) | — |

> **Live Full-Corpus Snapshot (`website/data/*.json`, `2026-05-24`–`2026-12-15`)**: Across **`4,815` sessions** (`4,509` IDE sessions / `859,536` steps / `460,354` calls vs `306` CLI sessions / `6,263` steps / `2,636` calls; the `462,990` surface sum reflects session-header rollups vs `462,965` deduplicated tool-call rows in `overview.json`) spanning **15 eras** (`0_Pre-Harness` through `14_Post_v2.0.0-rc4_HEAD`), **`105` ultra-deep titan sessions** accounted for `263,475` steps (**`30.4%`** corpus share), while output compaction achieved **`62.31%`** `>2KB` savings (`158.9M` tokens) and **`6.63%`** `>32KB` read savings (`0` failure-preservation violations; verified live `v2.0.0-rc4` surface: `34` skills, `0` custom `.md` agents / `9` role playbooks, `7` hook blocks, `100.0/100` AFF across `263` files / `20` assets). Across `1,768` sessions with protobuf token telemetry, `11.89B` input+cache tokens achieved a **`92.11%`** prompt-cache hit rate. (Historical Gate 0 baseline `2026-11-25`: `3,856` sessions across `12 eras`, `742,273` steps, `405,666` deduplicated calls with `256,841` duplicate rows repaired, `92` titan sessions, `58.3%` `>2KB` savings.)

---

## 2. Context Saturation Cliff, Depth Buckets & Per-Call Refutation

Per-session errors rise sharply past 100k tokens and 200+ steps, whereas **per-call failure probability stays flat around `1.87%–2.80%`**, refuting claims of a 20x–40x per-call tool failure cliff. The session surge reflects cumulative trajectory exposure plus late-stage loop/steering collapse (`14.0x–32.0x` interventions):

| Saturation / Depth Cohort | Sessions (`N`) | Avg Steps | Avg Tokens | Avg Errors / Sess | Avg Interv / Sess | Normalized Rate |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `<20k` tokens (`context_dynamics_summary.json`, `N=1,731`) | 1,032 | 153.8 | 6,473 | 1.26 (`1.0x`) | 1.22 (`1.0x`) | `0.82` errs / 100 steps |
| `20k–50k` tokens (`N=1,731`) | 544 | 232.1 | 32,186 | 2.26 (`1.8x`) | 1.10 (`0.9x`) | `0.97` errs / 100 steps |
| `50k–100k` tokens (`N=1,731`) | 113 | 431.5 | 65,168 | 4.29 (`3.4x`) | 3.01 (`2.5x`) | `0.99` errs / 100 steps |
| `100k–200k` tokens (`N=1,731`) | 28 | 632.6 | 133,418 | 11.14 (`8.8x`) | 9.54 (`7.8x`) | `1.76` errs / 100 steps |
| `200k+` tokens (`N=1,731`) | 14 | 2,707.5 | 651,307 | 57.79 (`45.9x`) | 39.00 (`32.0x`) | `2.13` errs / 100 steps |
| Depth `1–10` steps (`classified_failures.json`, `N=1,734`) | 19 | 4.7 | — | 0.00 | 0.63 | `4.26%` err/call (live DB `N=2,875`) |
| Depth `11–50` steps (`classified_failures.json`, `N=1,734`) | 249 | 31.6 | — | 0.26 | 0.45 | `1.87%` err/call (live DB `N=2,875`) |
| Depth `51–200` steps (`classified_failures.json`, `N=1,734`) | 1,066 | 110.9 | — | 1.44 | 0.35 | `2.80%` err/call (live DB `N=2,875`) |
| Depth `200+` steps (`classified_failures.json`, `N=1,734`) | 400 | 657.8 | — | 6.34 (`24.4x`) | 6.29 (`14.0x`) | `2.70%` err/call (live DB `N=2,875`) |

> **Contradiction Reconciled**: Earlier `N=348` draft prose citing `<50k: 0.8` and `200k+: 31.7` errors/session is superseded by `context_dynamics_summary.json` (`N=1,731`, `44,407,727` tokens) and live `data/telemetry.db` (`N=2,875`). Pre-RC5 DB snapshot (`<=2026-10-18T16:45:06Z`) also confirms flat per-call error rates (`2.07%` at `11–50` vs `2.69%` at `200+`).

---

## 3. Reconciled Contradictions: Reasoning Tiers & Plan-to-Walkthrough Fidelity

Earlier prose claiming `92%+` / `100%` reasoning accuracy (`3.63s` vs `9.26s`) and `75–85%` plan adherence is refuted by the raw audit caches:

| Reasoning Tier (`reasoning_benchmark_results.json`, `N=1,734`) | Sessions (`N`) | Heuristic Acc | Avg Steps | Avg Thinking Tok | Avg Wall-Clock |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `gemini-3.8-flash-low` | 252 | **`46.8%`** | 137.9 | 0 | 1,196.46s |
| `gemini-3.8-flash-high` | 635 | **`46.6%`** | 387.2 | 2,051 | 47,287.14s |
| `gemini-3.1-pro` | 847 | **`35.7%`** | 128.3 | 2,926 | 1,162.47s |

- **Plan-to-Walkthrough Fidelity (`data/artifacts_audit_summary.json`, `N=25` sessions, `45` artifacts)**: Audited `9` `implementation_plan.md` (`0` feedback requested), `2` `walkthrough.md`, and `1` paired session (`8542796b`: `1` planned vs `12` delivered, `0` overlapping files) = **`0.0%` fidelity**.

---

## 4. Failure Taxonomy, Model Clusters, Inventory & Compaction POC

- **Tool Error Hotspots (`classified_failures.json`, `N=1,734`)**: `run_command` (`101,940` calls, `4,629` fails / `4.54%`); `view_file` (`70,039`, `717` / `1.02%`); `replace_file_content` (`14,729`, `110` / `0.75%`). Repeated-call loop candidates total `21,410` (`view_file` `15,780`, `grep_search` `2,145`, `replace_file_content` `1,241`).
- **Exit Code Breakdown (`classified_failures.json`)**: Across `3,217` Exit 1 calls, `619` (`19.24%`) were benign `grep`/`diff` zero-match probes, `472` (`14.67%`) Python tracebacks, and `119` (`3.7%`) syntax errors (`26` Python `<=3.11` f-string backslash errors, `0.81%`). Top structural exits: `2` (`492`), `127` (`204`), `255` (`101`).
- **Tool-Failure Disconnect (`operator_interventions_summary.json`, `N=3,275`)**: `OPERATOR_GUIDANCE` (`2,025`), `CONFIRMATION` (`470`), `STEERING` (`288`), `CONTINUATION` (`225`), `CREDENTIALS` (`202`), `BOOST_ORCHESTRATION` (`33`), `ERROR_RECOVERY` (`26`). Only `26` (`0.79%`) followed a failed tool (`>99.2%` followed technically passing calls).
- **Model Failure Clusters (`model_failure_clusters.json`, `12` models, `88` clusters, `314` steering corrections)**: `gemini-3.8-flash-high` (`482` sess, `158,833` steps, `73,456` calls) logged `0.91%` tool error vs `Gemini 3` (`86` sess, `25,953` calls, `5.03%`) and `gemini-3.6-flash-high` (`16` sess, `1,908` calls, `7.55%`).
- **CoT Perseveration (`N=348` traces)**: `24,163` thinking traces (`15,122,859` chars); session `8d6608ca` (`10,717` steps) spent **`85.5%`** (`1,829 / 2,138`) of traces repeating *"Prioritizing Tool Usage..."* (`281` errors, `201` interventions).
- **Ultra-Deep Titan Sessions (`ultra_deep_sessions_analysis.json`, `N=1,734`)**: `51` titans (`>=1,000` steps) accounted for `132,543` steps (`34.0%` of `389,329` corpus steps), `61,045` calls, `1,103` errors, and `1,342` interventions (`TYPE_A_SURVIVOR`: `21`, `TYPE_B_SYSTEMS_BREAKTHROUGH`: `14`, `TYPE_C_THRASHING_TRAP`: `16`). Live DB has `77` titans.
- **2KB Output Compactor (`volume_distributions.json`, `237,583` calls / `226.2M` out chars)**: Platform truncated `23,483` (`9.88%`) and preserved `6,084` error calls. Compaction saves **`39.69%`** output volume (`89,774,815` chars / `~22.44M` tokens across `43,884` calls; `0` failure-preservation violations) and **`21.31%`** session context (`context_dynamics_summary.json`: `37,855,309` chars across `25,311` steps). POC (`N=348`): `21.29%` (`~6.9M` tok), `<0.25ms` (`241.3 us` at 50KB), `84.5%–96.9%` at `>=10KB`.
- **Customization & Rule Calibration (`customization_inventory.json` & `project_configs_audit.json`, `N=30`)**: `5` MCP servers (`283` tools) consume `263,759` schema tokens vs `1,330` skill-injection tokens (`16` skills: `9` builtin, `7` custom; `41,779` full). Unified rules keep friction low (`agyis-harness`: `N=279`, `3.11%` err, `0.27` interv/sess; `<baseline-cli-repo>`: `N=17`, `2.62%` err, `1.94` interv/sess) vs `<client-repo-web>` (`N=6`, `6.27%` err, `39.17` interv/sess).

---

## 5. Controlled Route A / B / C Experiment Scorecard (Issue #83, AC1–AC9)

| Metric (`N=3` Independent Routes) | Route A (`subagent-ladder`) | Route B (`teamwork-preview`) | Route C (Hybrid: Ladder + Boost + Swarm) |
| :--- | :---: | :---: | :---: |
| Net Diff (`total` / `harness/` / `tests/`) | `+852` / `+389` / `+463` (`28` tests) | `+4,068` / `+845` / `+2,357` (`268` tests) | **`+1,153`** / `+491` / `+562` (`36` tests) |
| Subagents / Steps / Total Tokens | `9` / `659` / `24.0M` (`191.0` tok/L) | `36` / `3,525` / `153.6M` (`260.0` tok/L) | **`49` / `4,075` / `~62.6M` (`54.3` tok/L)** |
| Mutation Kill / Battery / Full Suite | `80.95%` / `4.11s` / `13.61s` (`1,406`) | `76.00%` / `100.65s` / `15.46s` (`1,641`) | **`76.00%` / `5.21s` / `13.92s` (`1,414`)** |
| Hook Latency / Residual Gaps / Cleanroom | `<0.05ms` / `4` edge gaps / Sealed | `<1.0ms` / bifurcated hook / Sealed | **`0.0078ms` / `0` gaps / `0/83` DB accesses** |

> **Pink Elephant Cleanroom Verification**: Across `14` SQLite DBs / `3,416` swarm steps in Route C, `<exp-worktree-teamwork-83>` appeared in `83` passive context traces with **`0` active tool accesses** (`100.0%` cleanroom isolation).

---

## 6. Fleet Token-ROI & Prompt-Cache TTL Baseline (`v2.0.0-rc2`, Issue `#171`)

Audited read-only (`?mode=ro`) via `harness.trajectory.protobuf` across **7 fleets / 178 conversation DBs** (`0.782s` total; `0.230s` for `f60ab0c4`'s 59 DBs):

| Metric | `f60ab0c4` (`rc2`, 59 convs) | `e34ed423` (`skills`, 7 convs) | `3e0a0744` (`rc0/rc1`, 93 convs) |
| :--- | ---: | ---: | ---: |
| LLM Calls (`usage > 0`) | `1,452` (`350` root / `1,102` sub) | `232` | `2,594` |
| Total Input (`uncached + cache`) | `185,958,285` (`92.1%` hit) | `45,406,138` (`92.1%` hit) | `385,415,259` (`88.6%` hit) |
| Input Uncached | `14,674,427` | `3,582,741` | `43,904,189` |
| Mid-Session Cold `cache=0` (`call > 0`) | `34` / `6,278,335` (`42.8%` uncached) | `10` / `2,197,442` (`61.3%` uncached) | `111` / `25,804,675` (`58.8%` uncached) |
| Non-Cached Total (`uncached + out + think`) | `15,834,247` (`0.42x` think/out) | `4,068,714` (`0.73x` think/out) | `46,223,006` (`0.59x` think/out) |

- **KV Cache Idle-Time TTL Cliff**: `<60s`: **`99.1%`** hit · `60s–240s`: **`93.7%`** hit · `240s–300s`: **`68.0%`** hit (`32.0%` miss) · `>=600s`: **`12.5%`** hit (`87.5%` miss, `9,076,842` tokens).
- **Model-Switch Re-Prefill Cost (`f60ab0c4`)**: `16/34` mid-cold events (**`3,336,869` tokens = `53.1%`**) were mid-session model toggles (`10` at `<4m` `6s–52s` gaps), `29.8%` were `>=4m` idle TTL, and `17.1%` were `<4m` same-model.
- **Role Fixed Overhead (`TokenBreakdown` matching units, `f60ab0c4`)**: `auditor` (`n=12`, `4–7` calls) = **`80.7%–92.8%`** (median `85.1%–85.8%`); `custodian` (`n=15`) = **`48.0%–90.6%`** (median `67.3%–74.1%`); `builder` median **`22.1%–22.7%`**. Lean built-ins: `image-generator` `5,259–5,268`, `browser` `13,255–13,679`, `research` `27,328–32,290`.

---

## 7. `v2.2 X-Ray` Synced Corpus (<!-- agyis:fact:total_sessions -->7,080<!-- /agyis:fact --> Sessions) & Paired Benchmarks (`v2.1.6` vs. `v2.2`)

Synced local telemetry (`~/.local/share/agyis/telemetry.db` via `AGYIS_TELEMETRY_DB`, `2026-05-24`–`2026-12-30`) spans **`<!-- agyis:fact:total_sessions -->7,080<!-- /agyis:fact -->` sessions** across **16 eras**, **`<!-- agyis:fact:total_steps -->1,168,351<!-- /agyis:fact -->` steps**, **`<!-- agyis:fact:total_tool_calls -->636,416<!-- /agyis:fact -->` tool calls** (`<!-- agyis:fact:adjusted_fail_rate_pct -->2.86%<!-- /agyis:fact -->` adjusted error rate after separating `1,796` benign exit-1 and `526` truncated-output false errors), and **`<!-- agyis:fact:total_interventions -->9,382<!-- /agyis:fact -->` interventions**. In the trailing 14-day pre-RC window (`117,277` calls / `375.22 MB` output), `read_file` alone accounted for **`72.08%`** (`270.48 MB` across `36,787` calls). Across `2,641` local conversation DBs (`2,614` with usage across Desktop/CLI/IDE), Gemini logged `17.73B` prompt tokens (`92.77%` all / `93.49%` same-model warm; `9.73%` Turn-0 hit) and 3P Claude logged `49.14M` prompt tokens (`83.99%` all / `92.08%` same-model warm; `44.0%` Turn-0 hit; `8,883`-tok tool floor; `0/435` `<300s` vs `18/18` `>300s` Vertex TTL cliff).

Paired Waves 0–5 empirical proof comparing `v2.1.6` (`11d98db`) against merged `v2.2` (`2d184d7`):

| Benchmark Dimension | `v2.1.6` (`11d98db`) | `v2.2` (`2d184d7`) | Delta / Verified Latency |
| :--- | :--- | :--- | :--- |
| **3-Layer `read_file` Compactor** (`5` files, `134,849 B`) | `134,849 B` (`0.0%` saved; `<=32KB` raw) | L3 AST **`22,668 B`** · L1 dedup **`647 B`** · L2 diff **`2,987 B`** | **`-83.19%`** (`10.62ms`) · **`-99.52%`** (`1.19ms`) · **`-97.79%`** (`2.66ms`); force-hydrate `1.53ms`; `25KB` explicit slice raw (`1.64ms`) |
| **Hook Noise (`PreInvocation` / Post-`/compact` / T4)** | Unpinned `1,125 B` · Pinned `961 B` · Cadence `1,275 B` · Compact `2,322 B` (RE misfire) · T4 `191 B` | Unpinned **`0 B`** · Pinned **`133 B`** · Cadence **`0 B`** · Compact **`273 B`** (`0` RE misfires) · T4 **`0 B`** | **`-100%`** unpinned/cadence/T4 · **`-86.2%`** pinned · **`-88.2%`** post-`/compact` |
| **`edit_guard` & `subagent_router_hook`** | Absent | Pass `{}` (`0.157ms`), syntax catch (`0.117ms`), mismatch advisory (`0.445ms`); router med **`0.008ms`** | `$0` tokens on pass; explicit/browser untouched |
| **Skills & Turn-0 `audit prefix`** | `35` skills (`10,841 B` / `~2,710` tok FM) | **`<!-- agyis:fact:skills_count -->32<!-- /agyis:fact -->` skills** (incl. `fleet` & `fleet-monitor`) | `0` duplicate skill registrations; `audit prefix` **`71.21ms`** (`55.2%` of 20k budget) |
| **`agyis code` SQLite+FTS5 (`669` files)** | Absent | Cold `3,425.91ms` (`1,223` `test_map` edges, `8.31 MB`), warm **`22.66ms`**, `symbol` **`2.85ms`**, `outline` **`0.49ms`** | `impacted` `34.32ms` (`31` src / `110` tests) |
| **Ring 3–4 `$0`-Token Gates** | Absent | Live `fleet quota` `exit 0` (`4` pools, `allow`, `7.76s`); `check_cloud_cleanroom` `8.42ms` (`TRACKED_DIRTYROOM` blocked); `onboard --remote-agent --dry-run` `2.91ms` | Fail-closed RE cleanroom + live quota verification |
