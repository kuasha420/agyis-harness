+++
slug = "self-rehab-v1-to-v2"
title = "Agyis Self-Rehab: v1 to v2 in 7.5 Days"
date = "2026-12-16"
author = "Arafat Zahan (@kuasha420)"
badge = "Rehabilitation"
tags = ["Rehabilitation", "Architecture"]
read_time = "5 min read"
featured = false
era_lock = "none"
immortal_relic = false
historical_freeze = true
lead = "We did not ship v2.0 on anyone else's repo before running it through our own mess first. Over 7.5 days and 47 atomic commits, we dragged Agyis from 86 god-functions and 93 fake-green warnings straight down to zero."
description = "How Agyis Harness rehabilitated its own Python runtime from 86 god-functions and 93 anti-synthetic warnings to 100/100 AFF and zero warnings in 47 commits over 7.5 days."
og_description = "47 atomic commits across 7.5 days: 86 god-functions to 0, 93 synthetic warnings to 0, 94.57% cache hit rate, and 19 pre-commit verification catches."
twitter_description = "100% public, auditable self-rehabilitation of agyis-harness from v1.2.13 to v2.0.0-rc4 in 47 commits."
card_excerpt = "Eating our own cooking in public: 86 god-functions and 93 synthetic warnings burned down to zero across 47 commits while cache hit climbed to 94.57%."
card_cta = "Read case study"

[cover]
dark = "assets/studio/rehab-after.webp"
alt_dark = "Clean, refactored workstation studio scene representing agyis-harness after v2 self-rehabilitation"
xray_native = false

[[stats]]
figure = "86 to 0"
label = "God-functions"

[[stats]]
figure = "93 to 0"
label = "Synthetic warnings"

[[stats]]
figure = "94.57%"
label = "Gen 5 cache hit"

[[stats]]
figure = "47"
label = "Commits in 7.5d"

[[crosslinks]]
href = "../../telemetry/#rehab-proof"
title = "Live Proof Workbench"
desc = "Scrub the interactive Without Agyis vs With Agyis prism wipe and inspect commits."

[[crosslinks]]
href = "../../cognitive/#crew"
title = "Meet Your Flight Crew"
desc = "Explore the nine role-pinned specialists behind the 1.82x verification ladder."

[[crosslinks]]
href = "../nextjs-production-rescue/"
title = "Next Case Study: 35h Next.js Rescue"
desc = "See the same gates rescue a 5-month vibecoded TypeScript and Prisma codebase."

[[crosslinks]]
href = "../"
title = "All Field Notes"
desc = "Browse v2.0.0 launch notes and cleanroom engineering dispatches."
+++

## The starting debt at v1.2.13 {#starting-debt}

By tag `v1.2.13`, Agyis already ran a 2,890-check suite across 156 modules, yet the code underneath had grown dense. Static scans found 86 god-functions exceeding 200 lines or cyclomatic complexity 50, peaking at a 756-line parser at complexity 162.

Our rule files had swelled to 28.4 KB across 309 lines loaded into every prompt. Seventeen workspace skills crossed 130 lines, 16 custom agent definitions created sync drift, and 93 anti-synthetic test warnings lingered in the suite.

:::compare style="duo" aria-label="Without Agyis vs With Agyis comparison"
### Without Agyis (v1.2.13)
86 god-functions (max 756L / CC 162), 93 synthetic warnings, 28.4 KB always-on rules, 1.19 cold cache resets per session, and 24.3% corrective turns.
---
### With Agyis (v2.0.0-rc4)
0 god-functions (max 192L / CC 50), 0 warnings, 100.0/100 AFF without a baseline in 0.13s, 0.28 cold resets per session, and 0.0% corrective turns in Gen 5.
:::

## Burning down the ratchet in 47 commits {#ratchet-burndown}

Instead of rewriting in one sweeping branch, we placed every structural violation under a one-way ratchet inside `agyis audit aff`. Any commit could shrink the list, never grow it, across 553 changed files (+47,227 / -25,982 LOC).

Across 7 days, 2 hours, and 29 minutes from December 8 to December 16, the ratchet dropped cleanly from 86 at `v1.2.13` to 59 at `rc0`, 19 at `rc2`, 12 in Wave 4A, 2 in Wave 4B, and 0 in Wave 4C. Every leaf module in `harness/` ended under 800 lines with an acyclic import graph, and 100% of domain packages passed 3,059 hermetic checks (the `rc4` tag snapshot).

We also cut always-on rules by 65.3% down to 9.95 KB and 92 lines, slimmed all 34 skills under 130 lines each (max 125 lines), and replaced all 16 custom agent files with 9 role-pinned playbooks on built-in subagents.

:::figure src="../../assets/studio/rehab-before.webp" alt="Cluttered legacy workspace representing coupled technical debt before architectural refactoring" width="1344" height="756" loading="lazy"
:::

> Across 245 conversations and 1.012B prompt and cache tokens, cache hit efficiency climbed monotonically from 86.88% in Gen 1 to 94.57% in Gen 5, cutting mid-session cold resets by 4.3x.

## What passing unit tests still missed {#verifier-catches}

Keeping Author separate from Verifier turned out to be the decisive difference. Our Gen 2 through Gen 5 campaign dispatched 133 independent verification passes (41 reviewer, 57 custodian, 35 auditor) against 73 builder passes, a 1.82x verification-to-build ratio that blocked bad changes 19 times before commit or release.

At `v2.0.0-rc2`, an independent Gate 2 audit rejected the candidate because recursive test discovery missed subdirectories. In Wave 4A, even with a 3,026-case suite passing green at that snapshot, independent review caught three P1 bugs in cycle detection, Turn-0 lineage classification, and subagent spawn attribution.

Staged mutation testing blocked all four Wave 4 releases on first attempt, catching 31 surviving mutants after unit tests passed (7 in Wave 4A, 9 in 4B, 12 in 4C, and 3 in 4D) until every vector hit 20/20 to 30/30 behavioral kills.

## 7.5 days without babysitting {#fleet-continuity}

Across the v2.0 campaign (Gen 2 through Gen 5 plus one autonomous systemd self-heal), 245 conversations executed 22,900 agent steps across just 105 human steering turns, averaging 218.1 steps per turn and peaking at 423.3 steps per turn in Gen 3.

Corrective babysitting fell from 24.3% of human turns before v2 (118 of 486) to 10.4% in the synced v2 fleet (8 of 77), reaching 0.0% across all 13 human turns in Gen 5. Four zero-leak `/crosstalk` handoffs carried context across generations, an overnight `/pause` held state for 8 hours 26 minutes with zero rework on `/resume`, and pre-compaction checkpoints saved in 44.84 ms.

## Audit every commit yourself {#public-evidence}

Because `agyis-harness` is Apache-2.0 open source, every tag from `v1.0.0` through `v2.0.0-rc4`, every ratchet step, and every test run can be checked directly against public git history and our telemetry bundles.

Instead of asking engineers to trust abstract benchmarks, every claim traces to a real commit SHA, a reproducible CLI gate, and an exported JSON summary. When a harness enforces strict boundaries on itself first, shipping reliable changes on external repos follows the exact same playbook.
