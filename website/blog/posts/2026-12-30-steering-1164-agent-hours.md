+++
slug = "steering-1164-agent-hours"
title = "How Humans Actually Steer 1,164 Agent-Hours (Hint: Not in the Subagents)"
date = "2026-12-30"
author = "Arafat Zahan (@kuasha420)"
badge = "Field Study"
tags = ["Field Study", "Architecture"]
read_time = "6 min read"
featured = false
era_lock = "xray"
immortal_relic = false
historical_freeze = true
lead = "We mapped 587 real human nudges across 173 root orchestrators and 826 autonomous subagents. Autonomy jumped to 230.69 steps per intervention (+33.8% vs Regent) because humans stopped talking to leaf workers and stayed at the helm."
description = "Empirical analysis of 587 human interventions across 999 sessions (1,164.3 agent-hours) during the Agyis Harness v2.2.0 soak: root orchestrators vs autonomous subagents, failure triggers, and prompt-length distributions."
og_description = "587 interventions across 1,164.3 agent-hours: 230.69 steps/intervention (+33.8% vs Regent), 82.7% autonomous subagents, and a 60x prompt-length gap."
twitter_description = "Where humans actually spend their words across 1,164 agent-hours: 173 root orchestrators absorb the steering while 826 subagents run hands-off."
card_excerpt = "587 real human interventions mapped across 173 roots and 826 subagents: 230.69 steps/nudge, why run_command still pulls you back, and a 60x prompt-length gap."
card_cta = "Read field study"

[cover]
dark = "assets/studio/cover-human-steering.webp"
alt_dark = "Editorial studio plate representing human-in-command steering across a fleet of autonomous agents"
xray_native = true

[[stats]]
figure = "230.69"
label = "Steps / intervention"
sub = "+33.8% vs Regent"

[[stats]]
figure = "82.7%"
label = "Subagent share"
sub = "826 sub · 173 roots"

[[stats]]
figure = "75%"
label = "run_command trigger"
sub = "151 / 201 post-fail"

[[stats]]
figure = "60x"
label = "Prompt length gap"
sub = "2,667 vs 44 chars"

[[crosslinks]]
href = "../fleet-five-days-five-machines/"
tag = "Field Study"
title = "5 Machines, 999 Sessions"
desc = "The 5-day multi-OS soak that produced these 999 sessions and 1,164.3 agent-hours."

[[crosslinks]]
href = "../guardrails-said-no-274-times/"
tag = "Field Study"
title = "The 274 Guardrail Denials"
desc = "How automated pre-tool hooks absorbed routine safety checks so humans stayed high-level."

[[crosslinks]]
href = "../xray-v2-2-field-note/"
tag = "Release"
title = "Agyis Harness v2.2 X-Ray"
desc = "Overview of /fleet orchestration, silent hooks, and zero-waste context."

[[crosslinks]]
href = "../../telemetry/"
tag = "Observatory"
title = "Proof Telemetry Observatory"
desc = "Explore the full 7,080-session exported corpus and 9,382 historical interventions."
+++

:::notice aria-label="Privacy note on human prompts"
**Zero Raw Prompts (`PSL-INV-008`):** No user prompt text appears in this article or in the underlying public telemetry bundles. All steering analysis relies strictly on anonymized session counts, step indices, character lengths, tool names, and intervention categories.
:::

## One helm, dozens of quiet beams {#helm-and-beams}

When people hear "1,000 agent sessions in five days," they picture frantically alt-tabbing through 40 chat panes, babysitting confused workers all afternoon. Our telemetry says the exact opposite happened.

Across the 5-day `v2.2.0` soak (`999` sessions, `135,415` steps, `1,164.3` agent-hours), a human stepped in just **`587` times**. That works out to **`230.69` steps per intervention** (`+33.8%` more autonomous than Regent's `172.41`, and **`+97.9%`** above the pre-v2.1.6 baseline of `116.54`).

The secret is boring and obvious once you see it: humans almost never chat with subagents. They steer the **root orchestrator** and let it coordinate the rest of the crew.

## Root orchestrators vs. autonomous subagents {#steering-distribution}

:::svg-include path="includes/steering-profile-chart.svg" caption="Left: session share (173 roots vs 826 subagents) and tree depth across 999 soak sessions. Right: average character length of classified human interventions."
:::

The split in labor is dramatic:

- **`173` root orchestrators (`17.3%` of sessions)** absorbed almost all human steering (~`3.39` nudges per root session).
- **`826` autonomous subagents (`82.7%` of sessions)** ran largely hands-off, reporting back via structured board posts and diffs instead of asking the user to micromanage every edit.
- **Biggest fan-out:** The single largest `agyis-harness` orchestrator ran **`3,664` parent steps**, took **`65` human nudges**, and spawned **`142` direct children** (`16,475` child steps) with only a **`2.36%`** child tool error rate.
- **First depth-2 trees:** While `820` workers ran at depth `1`, we logged our first **`6` organic depth-2 nested subagents** (4 on anonymized `web-app-a`, 2 on `creative-studio-b`).

> Real autonomy does not remove the human from the loop. It pulls you out of the leaf workers and puts you in the pilot's seat where architectural taste actually compounds.

## What still pulls a human back into the terminal {#failure-triggers}

Whenever a human intervened right after a tool failure (`201` tracked transitions), one tool owned three-quarters of the chart:

caption[id=trigger-tools-caption]: Tool immediately preceding a post-failure human intervention
| Preceding Failing Tool | Interventions | Share | Why Humans Step In |
| --- | ---: | ---: | --- |
| `run_command` | 151 | 75.1% | Test failures, env mismatches, or cross-OS shell quirks |
| `read_file` | 24 | 11.9% | Missing paths or unexpectedly large/folded files |
| `call_mcp_tool` | 8 | 4.0% | Schema mismatches or remote board connectivity |
| `write_file` | 5 | 2.5% | Anti-clobber or path-boundary questions |
| `swarm` / `read_board` / `swarm_wait` | 8 | 4.0% | Coordination stalls or worker lifecycle timing |
| `edit_file` | 2 | 1.0% | Rare post-v2.2 (`-32.1%` edit failure rate!) |

Look at that last row. Across `7,497` `edit_file` calls during the entire soak, `edit_file` triggered only **`2`** post-failure human interventions. Cutting edit failures by `-32.1%` made file editing practically invisible, leaving your brain free for shell environments and product calls.

## The 60x gap between a review and "keep going" {#prompt-lengths}

When we grouped human nudges by character length, two completely different modes jumped right off the screen:

- **`QUOTA_RECOVERY` (`2,667` chars avg, `n=5`):** Dense, high-context handoffs written to re-anchor a stalled plan after hitting a limit.
- **`DEFECT_CORRECTION` (`1,201` chars avg, `n=22`):** Sharp, specific code reviews calling out exactly what broke, which invariant matters, and what done looks like.
- **`CONTINUATION` (`44` chars avg, `n=9`):** Short green-light nudges. Sixty times shorter than a recovery prompt.

That `60x` spread is what human-in-the-loop engineering actually feels like at scale. Spend your keystrokes where judgment changes the product; let hooks, subagents, and a `95.69%` warm KV cache chew through the rest.

## What we are measuring next {#what-next}

Two Post-GA Field Notes are queued straight from this dataset: **Depth-2 Orchestration** (comparing `142`-wide fan-outs against nested worker trees) and **The 226 Fake Errors Hiding in Our Own Telemetry** (how truncated outputs and benign exit-1 probes inflated raw failure counts before our `v2.2.0` classifier fix).
