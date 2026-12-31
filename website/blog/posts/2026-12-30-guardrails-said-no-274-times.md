+++
slug = "guardrails-said-no-274-times"
title = "The 274 Times Our Own Guardrails Said No (Including the 17 Times They Were Wrong)"
date = "2026-12-30"
author = "Arafat Zahan (@kuasha420)"
badge = "Field Study"
tags = ["Field Study", "Architecture"]
read_time = "6 min read"
featured = false
era_lock = "xray"
immortal_relic = false
historical_freeze = true
lead = "Across 81,464 real tool calls in the v2.2.0 soak, our own pre-tool hooks hit DENY 274 times (0.34%). Here is every real save, every minor bruise, and the 17 times a friendly hint accidentally slammed the door shut."
description = "Radical-honesty audit of all 274 pre-tool hook denials across 81,464 tool calls during the Agyis Harness v2.2.0 soak, separating intentional saves from 17 false cognitive-hint denials fixed mid-soak."
og_description = "274 pre-tool hook denials across 81,464 calls (0.34%): 114 commit gates, ~45 anti-loop breaks, 4 fleet_land kill saves, and 17 false denials fixed to 0."
twitter_description = "Auditing all 274 times our own guardrails blocked our own agents, including the 17 times a hint accidentally returned DENY."
card_excerpt = "Every single one of the 274 pre-tool hook denials across 81,464 calls: commit gates, anti-loop breakers, fleet_land saves, and 17 bugs we fixed mid-soak."
card_cta = "Read field study"

[cover]
dark = "assets/studio/cover-guardrails-274.webp"
alt_dark = "Editorial studio plate illustrating deterministic guardrail gates halting stray tool calls"
xray_native = true

[[stats]]
figure = "274"
label = "Total hook denials"
sub = "0.34% of 81,464 calls"

[[stats]]
figure = "114"
label = "Commit gate checks"
sub = "41.6% of all blocks"

[[stats]]
figure = "4"
label = "fleet_land kill saves"
sub = "+2 zero-kill parking"

[[stats]]
figure = "17 -> 0"
label = "False hint denials"
sub = "Fixed Dec 26 mid-soak"

[[crosslinks]]
href = "../fleet-five-days-five-machines/"
tag = "Field Study"
title = "5 Machines, 999 Sessions"
desc = "See the full 5-day multi-OS soak behind these 81,464 tool calls."

[[crosslinks]]
href = "../steering-1164-agent-hours/"
tag = "Field Study"
title = "Steering 1,164 Agent-Hours"
desc = "Why humans spend their words in root orchestrators while subagents run hands-off."

[[crosslinks]]
href = "../xray-v2-2-field-note/"
tag = "Release"
title = "Agyis Harness v2.2 X-Ray"
desc = "How silent append-only hooks kept cache hit at 95.69% with zero hook busts."

[[crosslinks]]
href = "../../telemetry/"
tag = "Observatory"
title = "Proof Telemetry Observatory"
desc = "Browse the live 7,080-session exported dataset and SHA-256 manifest."
+++

:::notice aria-label="Audit scope and privacy"
**Audit Scope (`PSL-INV-008`):** Counts cover all pre-tool hook denials recorded across 5 anonymized OS-class machines during the post-`v2.1.6` soak (`2026-12-25T16:56Z` to `2026-12-30`). Worktree hashes, private repo names, and raw command payloads are stripped; only sanitized hook categories appear below.
:::

## If a guardrail never fires, it is just wallpaper {#why-audit-denials}

Every agent framework brags about safety rails. Almost nobody dumps the log of what those rails actually blocked, or owns up to how many times they blocked the wrong thing.

Over our 5-day `v2.2.0` soak (`999` sessions, `81,464` tool calls), Agyis Harness pre-tool hooks returned `DENY` exactly **`274` times**: **`0.34%`** of all calls, spread across `linux-desktop` (`189`), `linux-laptop` (`44`), `linux-handheld` (`24`), `windows-11` (`11`), and `macos-arm64` (`6`).

At `0.34%`, hooks mostly stay out of your way. The only question worth asking is whether those `274` blocks saved us from real pain or just burned turns.

## Where all 274 blocks came from {#denial-taxonomy}

:::svg-include path="includes/guardrail-denials-chart.svg" caption="All 274 pre-tool hook denials across 81,464 tool calls, separated into intentional safety saves versus the 17 false denials caught and squashed mid-soak."
:::

caption[id=guardrails-table-caption]: Pre-tool hook denial breakdown (post-v2.1.6 soak, 5 machines)
| Guardrail Category | Count | Share | Outcome | What It Actually Caught |
| --- | ---: | ---: | --- | --- |
| `Commit Verification Required` | 114 | 41.6% | Saved us | 69 full-suite test, 38 micro-mutation, 4 staged unverified, 3 push/PR gates |
| `[AGYIS ANTI-LOOP]` | ~45 | ~16.4% | Saved us | Cyclic `call_mcp_tool`, `swarm_wait` to `read_board`, and `manage_task` polling |
| `[AGYIS SHELL GUARD]` | ~43 | ~15.7% | Saved us | Read-only `auditor`/`reviewer` roles attempting mutating shell commands |
| `[AGYIS COGNITIVE HINT]` | 17 | 6.2% | **Bug (fixed)** | Inline Python `SyntaxError` auto-promotion returned `DENY` instead of advisory |
| `[AGYIS ANTI-CLOBBER]` | 15+ | ~5.5% | Saved us | Catastrophic `write_file` contractions inside isolated worktrees |
| `[AGYIS WRITE GUARD]` | 4 | 1.5% | Saved us | `custodian` edit restrictions preserving read-only code custody |
| `fleet_land` Kill Gate | 4 | 1.5% | Saved us | Premature worker kills before `share` worktree commits landed |
| `[AGYIS SWARM VALIDATION]` | 2 | 0.7% | Saved us | Worker names exceeding the 24-character protocol limit |
| `[AGYIS COMMAND SAFETY]` | 2 | 0.7% | Saved us | Zero-Kill Swarm Parking preventing accidental loss of live workers |

> A good guardrail feels mildly annoying when you rush a commit, and massively relieving the moment it stops an agent from killing a worker before its branch lands.

## The saves that paid for the whole system {#saved-us}

The biggest slice (`114` blocks, `41.6%`) was **`Commit Verification Required`**. That sounds noisy until you look at what it stopped: `69` tries to commit without running the full test suite, `38` micro-mutation checks, `4` staged-but-unverified commits, and `3` push/PR mutations. Across `1,164.3` autonomous agent-hours, enforcing test receipts at the commit boundary is why `4,060` hermetic tests stay green.

Right behind it came the quiet lifesavers:

- **`[AGYIS ANTI-LOOP]` (~45 blocks):** When a subagent falls into a polling loop (`manage_task` checks or bouncing between `swarm_wait` and `read_board`), it burns context without moving anything forward. Breaking those loops automatically saved thousands of dead steps.
- **Role separation (`~43` Shell Guard + `4` Write Guard):** When a read-only `reviewer` or `auditor` forgets its lane and tries to patch a file mid-audit, the hook says no. Author stays separate from verifier.
- **Zero-data-loss gates (`15+` Anti-Clobber, `4` `fleet_land` kill saves, `2` Zero-Kill Swarm Parking):** Four times during the soak, a coordinator tried to kill a remote `share` worker whose commits had not landed back on the desk yet. All four times, the gate caught it and saved the branch.

## The 17 times a friendly hint acted like a brick wall {#false-friction}

Between December 25 and December 26, **`[AGYIS COGNITIVE HINT]`** blocked **`17`** completely innocent tool calls across `linux-desktop` and `linux-handheld`.

The bug was painfully obvious once we read the trace. The hook tried to inspect inline Python commands for auto-promotion opportunities. Whenever a snippet threw a Python `SyntaxError` during AST parsing, the hook logged *"auto-promotion skipped"* as a hint, **but returned a hard `DENY` instead of failing open**.

:::compare style="duo" aria-label="Before and after the Dec 26 cognitive hint fix"
### Before Fix (Dec 25 to 26)
- `17` false denials across 2 machines
- Advisory message returned `DENY`
- Agents retried harmless commands unnecessarily
---
### After Fix (Dec 26 to GA)
- **`0`** false cognitive-hint denials
- Parse failures fail open with zero block
- Verified silently across the remaining soak
:::

That mistake locked in a simple rule for `v2.2.x`: **only hard safety, custody, and verification-fence hooks are allowed to return `DENY`**. Advisory hints must fail open even when their own parser trips.

## Tighter UX without softer safety {#next-tuning}

Auditing the denials also flagged an easy win for `v2.2.1`: since `Commit Verification Required` causes `41.6%` of all blocks, agents occasionally burn an extra turn guessing which receipt command satisfies the gate. Printing an exact one-line copyable command and auto-detecting fresh diff-scoped receipts keeps the gate just as strict while cutting pointless retry turns.

Paired with our telemetry cleanup (separating `1,796` benign exit-1 probes and `526` truncated-output false errors from real failures across the `7,080`-session corpus), we now grade our own guardrails with the exact same skepticism we bring to model outputs.
