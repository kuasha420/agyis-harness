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
lead = "Across 81,464 real tool calls during the v2.2.0 soak, Agyis Harness pre-tool hooks said no 274 times (0.34%). Here is the unvarnished taxonomy of every save, every friction point, and the 17 times a 'hint' accidentally acted like a wall."
description = "Radical-honesty audit of all 274 pre-tool hook denials across 81,464 tool calls during the Agyis Harness v2.2.0 soak, separating intentional saves from 17 false cognitive-hint denials fixed mid-soak."
og_description = "274 pre-tool hook denials across 81,464 calls (0.34%): 114 commit gates, ~45 anti-loop breaks, 4 fleet_land kill saves, and 17 false denials fixed to 0."
twitter_description = "Auditing all 274 times our own guardrails blocked our own agents, including the 17 times a hint accidentally returned DENY."
card_excerpt = "Full taxonomy of 274 pre-tool hook denials across 81,464 tool calls: commit gates, anti-loop breakers, fleet_land saves, and 17 false denials fixed mid-soak."
card_cta = "Read field study"

[cover]
dark = "assets/art/art-guardrails-274.webp"
light = "assets/art/art-guardrails-274-light.webp"
alt_dark = "Layered dark glass optical diffraction gate intercepting a stray amber ray while allowing coherent phosphor cyan beams to pass cleanly"
alt_light = "Translucent aperture blades on a white clinical lightbox filtering out a stray warm ray while letting crisp cyan-teal beams pass"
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
desc = "Browse the live 6,978-session exported dataset and SHA-256 manifest."
+++

:::notice aria-label="Audit scope and privacy"
**Audit Scope (`PSL-INV-008`):** Counts cover all pre-tool hook denials recorded across 5 anonymized OS-class machines during the post-`v2.1.6` soak (`2026-12-25T16:56Z` to `2026-12-30`). Worktree hashes, private repo names, and raw command payloads are stripped; only sanitized hook categories appear below.
:::

## Guardrails that never fire are decoration {#why-audit-denials}

Every agent framework promises safety rails. Almost nobody publishes the log of what those rails actually blocked in production, or admits how often they blocked the wrong thing.

During our 5-day `v2.2.0` soak (`999` sessions, `81,464` tool calls), Agyis Harness pre-tool hooks returned `DENY` exactly **`274` times**: **`0.34%`** of all calls, distributed across `linux-desktop` (`189`), `linux-laptop` (`44`), `linux-handheld` (`24`), `windows-11` (`11`), and `macos-arm64` (`6`).

At `0.34%`, hooks stay nearly invisible during normal work. The real question is whether those `274` blocks saved us from expensive mistakes or wasted agent turns.

## Taxonomy of all 274 denials {#denial-taxonomy}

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

> A good guardrail feels slightly annoying when you rush a commit and profoundly relieving when it stops an agent from deleting a worktree or killing a worker before its patch lands.

## What saved real work {#saved-us}

The single largest category (`114` blocks, `41.6%`) was **`Commit Verification Required`**. That sounds loud until you see what it prevented: `69` attempts to commit without running the full test suite, `38` micro-mutation checks, `4` staged-but-unverified commits, and `3` push/PR mutations. In an autonomous fleet running `1,164.3` agent-hours, enforcing test receipts at the commit boundary is how `4,031` hermetic tests stay green.

Right behind it came two quiet workhorses:

- **`[AGYIS ANTI-LOOP]` (~45 blocks):** When a subagent falls into a polling loop (`manage_task` checks or repeated `swarm_wait` / `read_board` bounces), it burns context without moving the needle. Breaking those cycles automatically saved thousands of dead steps.
- **Role separation (`~43` Shell Guard + `4` Write Guard):** When a read-only `reviewer` or `auditor` forgets its role contract and tries to patch a file mid-audit, the hook politely refuses. Author stays distinct from verifier.
- **Zero-data-loss gates (`15+` Anti-Clobber, `4` `fleet_land` kill saves, `2` Zero-Kill Swarm Parking):** Four times during the soak, a coordinator tried to kill a remote `share` worker whose commits had not been landed yet. All four times, the gate stopped the kill and saved the branch.

## The 17 times our own hint became a wall {#false-friction}

Between December 25 and December 26, **`[AGYIS COGNITIVE HINT]`** denied **`17`** legitimate tool calls across `linux-desktop` and `linux-handheld`.

The root cause was embarrassingly simple. The hook tried to inspect inline Python commands for auto-promotion opportunities. When a command contained a snippet that triggered a Python `SyntaxError` during AST parsing, the hook logged *"auto-promotion skipped"* as a hint, **but returned a hard `DENY` instead of failing open**.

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

That single failure also sharpened our design rule for `v2.2.x`: **only hard safety, custody, and verification-fence hooks may return `DENY`**. Advisory hints must fail open even when their own parser trips.

## Tuning friction without softening safety {#next-tuning}

Auditing our own denials also caught a clear UX opportunity for `v2.2.1`: because `Commit Verification Required` accounts for `41.6%` of all blocks, agents occasionally spend an extra turn guessing which receipt command satisfies the gate. Adding an exact one-line copyable recovery command and auto-detecting fresh diff-scoped receipts will keep the gate just as strict while cutting retry turns.

Combined with our telemetry cleanup (separating `1,762` benign exit-1 probes and `514` truncated-output false errors from real failures across the `6,978`-session corpus), we now measure our own guardrails with the same skepticism we apply to model outputs.
