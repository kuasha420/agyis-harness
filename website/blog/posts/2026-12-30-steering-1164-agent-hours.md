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
lead = "Mapping 587 real human interventions across 173 root orchestrators and 826 autonomous subagents: why autonomy jumped to 230.69 steps per nudge (+33.8% vs Regent), why steering clusters at the helm, and the 60x length gap between defect reviews and 'keep going'."
description = "Empirical analysis of 587 human interventions across 999 sessions (1,164.3 agent-hours) during the Agyis Harness v2.2.0 soak: root orchestrators vs autonomous subagents, failure triggers, and prompt-length distributions."
og_description = "587 interventions across 1,164.3 agent-hours: 230.69 steps/intervention (+33.8% vs Regent), 82.7% autonomous subagents, and a 60x prompt-length gap."
twitter_description = "Where humans actually spend their words across 1,164 agent-hours: 173 root orchestrators absorb the steering while 826 subagents run hands-off."
card_excerpt = "587 real human interventions mapped across 173 roots and 826 subagents: 230.69 steps/nudge, run_command triggers, and 1,201-char defect reviews."
card_cta = "Read field study"

[cover]
dark = "assets/art/art-human-steering.webp"
light = "assets/art/art-human-steering-light.webp"
alt_dark = "Single luminous central crystal helm prism directing dozens of radiating phosphor cyan beams along a dark radiographic rail"
alt_light = "Central faceted glass helm prism on a graduated steel plate fanning coherent cyan-teal optical beams across a white lightbox"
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
desc = "Explore the full 6,978-session exported corpus and 9,286 historical interventions."
+++

:::notice aria-label="Privacy note on human prompts"
**Zero Raw Prompts (`PSL-INV-008`):** No user prompt text appears in this article or in the underlying public telemetry bundles. All steering analysis relies strictly on anonymized session counts, step indices, character lengths, tool names, and intervention categories.
:::

## One helm, many beams {#helm-and-beams}

When people picture running 1,000 agent sessions in five days, they imagine drowning in chat tabs, babysitting dozens of workers at once. Our telemetry says the opposite happened.

Across the 5-day `v2.2.0` soak (`999` sessions, `135,415` steps, `1,164.3` agent-hours), a human intervened exactly **`587` times**. That works out to **`230.69` steps per intervention** (`+33.8%` more autonomous than Regent's `172.41`, and **`+97.9%`** vs the pre-v2.1.6 baseline of `116.54`).

Why? Because humans almost never talk to subagents directly. They talk to the **root orchestrator** and let the orchestrator coordinate the workers.

## Root orchestrators vs. autonomous subagents {#steering-distribution}

:::svg-include path="includes/steering-profile-chart.svg" caption="Left: session share (173 roots vs 826 subagents) and tree depth across 999 soak sessions. Right: average character length of classified human interventions."
:::

The numbers show a stark division of labor:

- **`173` root orchestrators (`17.3%` of sessions)** absorbed the human steering load (~`3.39` interventions per root session).
- **`826` autonomous subagents (`82.7%` of sessions)** ran largely hands-off, reporting back through structured boards and diffs rather than asking the user for micro-instructions.
- **Flagship fan-out:** The single largest `agyis-harness` orchestrator ran **`3,664` parent steps**, took **`65` human nudges**, and spawned **`142` direct children** (`16,475` child steps) with only a **`2.36%`** child tool error rate.
- **Emerging depth-2 trees:** While `820` workers ran at depth `1`, we logged our first **`6` organic depth-2 nested subagents** (4 on anonymized `web-app-a`, 2 on `creative-studio-b`), pointing to our next orchestration study.

> High-autonomy engineering does not remove the human from the loop. It moves the human out of the leaf workers and up into the pilot's seat where architectural taste actually compounds.

## What actually pulls a human back in {#failure-triggers}

When a human intervened immediately after a tool failure (`201` tracked transitions), one tool dominated the picture:

caption[id=trigger-tools-caption]: Tool immediately preceding a post-failure human intervention
| Preceding Failing Tool | Interventions | Share | Why Humans Step In |
| --- | ---: | ---: | --- |
| `run_command` | 151 | 75.1% | Test failures, env mismatches, or cross-OS shell quirks |
| `read_file` | 24 | 11.9% | Missing paths or unexpectedly large/folded files |
| `call_mcp_tool` | 8 | 4.0% | Schema mismatches or remote board connectivity |
| `write_file` | 5 | 2.5% | Anti-clobber or path-boundary questions |
| `swarm` / `read_board` / `swarm_wait` | 8 | 4.0% | Coordination stalls or worker lifecycle timing |
| `edit_file` | 2 | 1.0% | Rare post-v2.2 (`-32.1%` edit failure rate!) |

Look at the bottom row. Even across `7,497` `edit_file` calls during the soak, `edit_file` preceded only **`2`** post-failure human interventions. Cutting edit failures by `-32.1%` kept editing invisible, so human attention stayed focused on shell execution and product judgment.

## A 60x gap in how humans write to agents {#prompt-lengths}

Classified intervention lengths expose two completely different modes of human steering:

- **`QUOTA_RECOVERY` (`2,667` chars avg, `n=5`):** Long, high-context handoff messages written when recovering or re-anchoring a stalled plan after hitting a limit.
- **`DEFECT_CORRECTION` (`1,201` chars avg, `n=22`):** Detailed, surgical code reviews specifying exactly what broke, what invariant matters, and what done looks like.
- **`CONTINUATION` (`44` chars avg, `n=9`):** Terse green-light nudges. Sixty times shorter than a recovery prompt.

That `60x` spread is the real signature of human-in-the-loop engineering at scale. Spend your characters where architectural judgment changes the outcome; let hooks, subagents, and a `95.69%` warm KV cache handle the rest.

## What this shapes next {#what-next}

Two Post-GA Field Notes are queued directly from this dataset: **Depth-2 Orchestration** (comparing `142`-wide fan-outs against nested worker trees) and **The 226 Fake Errors Hiding in Our Own Telemetry** (how truncated outputs and benign exit-1 probes inflated raw failure counts before our `v2.2.0` classifier fix).
