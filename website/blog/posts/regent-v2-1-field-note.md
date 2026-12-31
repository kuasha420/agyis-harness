+++
slug = "regent-v2-1-field-note"
title = "Agyis Harness v2.1.0 Regent: What We Fixed After 2,437 Real RE Calls"
date = "2026-12-21"
author = "Arafat Zahan (@kuasha420)"
badge = "Release"
tags = ["Release", "Reverse Engineering", "Architecture"]
read_time = "6 min read"
featured = false
era_lock = "regent"
immortal_relic = true
historical_freeze = true
lead = "Real reverse engineering broke our v2.0 harness in the funniest, most painful ways possible: bloated MCP JSON, total amnesia after compaction, and 4,157 lines of fragile UI injection. Regent is what we shipped once we read the logs and stopped lying to ourselves."
description = "Field note on Agyis Harness v2.1.0 Regent: cutting 60.2% of MCP bloat while keeping 2,335 assertions intact, deleting 4,157 lines of Electron CDP injection, and fixing post-compaction amnesia."
og_description = "60.2% overall and 80.1% inline MCP byte reduction, 104 of 278 spill loops gone, sub-5 ms Tier-1 CLI lookups, and 4,157 lines of CDP injection deleted."
twitter_description = "Lessons from 2,437 real RE MCP calls turned into lossless pruning, dirtyroom.db v2 hydration, policy gates, and a simpler Cockpit."
card_excerpt = "We trimmed 60.2% of MCP bloat without losing a single caveat, deleted 4,157 lines of brittle CDP injection, and killed the compaction amnesia loop."
card_cta = "Read field note"

[cover]
dark = "assets/studio/regent-forge-dark.webp"
light = "assets/studio/regent-forge-light.webp"
alt_dark = "Crimson-lit engineering forge studio scene representing Agyis Harness v2.1.0 Regent"
alt_light = "Daylight engineering forge studio scene representing Agyis Harness v2.1.0 Regent"
xray_native = false

[[stats]]
figure = "60.2%"
label = "MCP bytes cut"
sub = "80.1% inline reduction"

[[stats]]
figure = "104 / 278"
label = "Spill loops gone"
sub = "under 10 KiB ceiling"

[[stats]]
figure = "2,335 / 2,335"
label = "Assertions kept"
sub = "zero caveats dropped"

[[stats]]
figure = "-4,157"
label = "CDP lines deleted"
sub = "MCP App + Watchtower v2"

[[crosslinks]]
href = "../regent-990m-field-study/"
tag = "Field Study"
title = "990.4M Tokens in 24 Hours"
desc = "Read the 76-hour Regent endurance run, 36-commit blitz, and 6 live v2.1.3 bugfixes."

[[crosslinks]]
href = "../../regent/"
tag = "Interactive"
title = "Regent v2.1.0 Showcase"
desc = "Test the MCP Pruner Lab, 4-tier latency ladder, proof graph, and Cockpit preview."

[[crosslinks]]
href = "../project-immortal-cleanroom-re/"
tag = "Reverse Engineering"
title = "Project Immortal Cleanroom RE"
desc = "Read the 355-session RE campaign that surfaced every bottleneck Regent fixed."

[[crosslinks]]
href = "../../hud-re/"
tag = "Architecture"
title = "HUD & Cleanroom RE"
desc = "Inspect the quarantine boundary, 18-key obligation ledger, and CLI palette."
+++

## The 22.5 MB MCP tax nobody saw coming {#mcp-bloat}

When we shipped v2.0.0, our shell compactor already trimmed noisy terminal output. Then we put the harness through real reverse engineering on Project Immortal and hit a different bottleneck entirely: raw MCP JSON envelopes.

Across 2,437 recorded REA MCP calls, the server returned 22.5 MB of payload (22,517,787 bytes). Repeated schema blocks, analyzer option trees, and byte-by-byte JSON arrays regularly crossed the 10 KiB spill ceiling. That happened 278 times in the corpus, forcing extra file reads and burning context window before the agent even read the actual pseudocode.

In v2.1.0, our universal `PostToolUse` MCP pruner runs in lossless mode by default before a payload reaches the model. Across the same 2,437 calls, total output dropped to 8.95 MB, a 60.2% overall reduction and an 80.1% cut on inline payloads. We eliminated 104 of the 278 spill loops (37.4%), while high-noise tools like `binary_session` shrank by 99.1% and `read_bytes` by 88.5%.

The rule that mattered most was refusing to summarize away truth. We ran 2,335 semantic assertions against the pruned corpus, and all 2,335 passed. Dynamic vtable caveats, read-only mapping notes, and `intrinsic_substituted` advisory warnings stay intact on every call.

> Compression that drops a caveat is just a quieter way to hallucinate. Regent trims the wrapper JSON and keeps every proof anchor intact.

## Solving the 88.1% post-compaction amnesia loop {#compaction-amnesia}

The second surprise showed up when we audited repeated queries inside long RE sessions. Agents carried a 24.8% repeat-analysis tax overall, and after a context compaction event, 88.1% of lookups repeated addresses and symbols the session had already inspected.

Why? Because Ghidra stayed read-only and ephemeral session notes vanished every time the context window rolled over. In Regent, we introduced a writable SQLite overlay at `.dirtyroom/dirtyroom.db` (v2 schema) with WAL-atomic tables for `annotations`, `structs`, `struct_fields`, `unknowns`, and `working_set`. Whenever an agent queries a symbol like `0x140042a10` via CLI or pruned MCP, the overlay decorates the result without mutating the underlying Ghidra project.

Across compaction boundaries, a compact `.wakeup_<cid>.json` manifest capped under 1.5 KB (1,536 bytes) restores the active binary, the top 30 analyzed virtual addresses, open unknowns, and the live subagent roster automatically. The agent wakes up remembering where it left off instead of starting from zero.

## Sub-5 ms local lookups beat 180 s cold starts {#four-tier-latency}

Waiting three minutes for a cold headless Ghidra run to answer a simple cross-reference question kills momentum. Regent formalizes a four-tier latency ladder so agents touch the JVM only when the local cache genuinely lacks an answer:

- **Tier 1 (<5 ms, 4 ms p50):** Local CLI commands (`agyis re read`, `scan`, `xrefs`, `vtable`, `find`) query SQLite directly with zero MCP overhead and roughly 120 tokens per lookup.
- **Tier 2 (9 ms p50):** Unified disk cache hits for previously decompiled functions, populated automatically by `PostToolUse` teeing.
- **Tier 3 (620 ms p50):** Warm persistent bridge daemon lookups over `rea_mcp.sock` that avoid repeated JVM spin-up.
- **Tier 4 (3.8 s p50):** Read-only direct-mount Ghidra (`-noanalysis -readOnly`) paired with `agyis re sync-db`, compared against a 180 s cold analysis baseline.

On top of the speed gain, routing routine reads through the local CLI and read-only autopilot cut CLI error rates by 95.2% and MCP error rates by 80.6% while keeping `.dirtyroom/` strictly quarantined from git and cleanroom specs.

## Deleting 4,157 lines of brittle Electron CDP injection {#deleting-cdp}

Some of our best work in v2.1.0 was deletion. In v2.0, our Trajectory HUD injected scripts straight into the desktop shell over Electron CDP. Every upstream UI layout tweak risked breaking selectors, forcing defensive patching just to keep a panel alive.

In Wave 1 and Wave 6, we deleted 4,157 lines of CDP injection code and graduated two cleaner surfaces to default-ON: the **Regent Cockpit** stdio MCP App (`agyis gui --mcp`, serving `ui://agyis/hud.html` and a compact non-scrolling card) and the standalone read-only **Watchtower v2** dashboard on `localhost:40624`.

Both surfaces read from a single shared data module with strict CSRF checks, Content Security Policy headers, and HTTP 405 responses on any mutation attempt. We also bundled two opt-in Crimson Regent themes (dark and light) for developers who want matching desktop and CLI visuals without touching upstream window internals.

## Policy config, anti-deadlock valves, and $0 local scoring {#policy-and-local-llm}

Long autonomous runs fail in subtle ways when rules live only inside prompt markdown. Regent adds three small, practical guardrails that stay out of your way until you need them:

- **`.agyis/policy.toml`:** A single stdlib `tomllib` configuration file covering `mcp_pruner`, `re`, `post_invocation`, `subagents`, and `local_llm` rules with strict schema validation.
- **Bounded `PostInvocation` valve:** Our fifth lifecycle hook runs verification checks automatically after tool turns, capped by a 2-attempt anti-deadlock valve so a flaky check never traps an agent in an endless loop.
- **$0 local Gemma 4 26B helper:** Offloading trajectory grading (`agyis audit score --recent 10`) and large decompilation summaries (`agyis re summarize 0x140042a10`) to a local model writes structured notes straight into `dirtyroom.db` without burning paid API quota.

We also wired explicit model routing defaults after auditing token cost ratios: Helium Medium handles surgical build waves at 1x baseline, while higher-reasoning tiers stay reserved for architecture plans and Gate 2 audits.

## Without Regent vs with v2.1 Regent {#before-after}

:::compare style="quarantine" aria-label="Without Regent versus With v2.1 Regent comparison"
### Without Regent
- 22.5 MB raw RE MCP payloads and 278 spills over 10 KiB
- 24.8% repeat-analysis tax; 88.1% post-compaction repeat lookups
- 180 s cold Ghidra baseline for unindexed symbol queries
- 4,157 lines of brittle Electron CDP DOM injection
- Ad-hoc markdown rules with no bounded retry valve
---
### With v2.1 Regent
- 8.95 MB pruned (-60.2% total, -80.1% inline); 2,335 / 2,335 assertions kept
- `dirtyroom.db v2` overlay + <1.5 KB `.wakeup_<cid>.json` hydration
- 4 ms p50 Tier-1 local CLI; 9 ms cache; 620 ms daemon; 3.8 s direct mount
- Default-ON MCP App Cockpit + read-only `localhost:40624` Watchtower v2
- `.agyis/policy.toml`, 2-attempt valve, and $0 local Gemma 4 26B scoring
:::

## Verify every number yourself {#audit-it}

Everything in v2.1.0 Regent is open source under Apache 2.0 and locked to reproducible gates. Before tagging, the full release passed 3,222 hermetic tests across 208 modules, scored 100.0/100 on `agyis audit aff --strict-no-baseline` with zero import cycles and zero baseline exemptions, and cleared strict plugin validation with no findings.

If you want to inspect the pruned payloads, latency tiers, and overlay contracts interactively, start in the Regent showcase below, or trace how the underlying telemetry corpus led us here.
