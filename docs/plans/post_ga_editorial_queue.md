<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Post-`v2.2.0` GA Editorial Queue & Horizon Roadmap

> Companion tracking note for the `v2.2.0` "X-Ray" GA Consolidation Plan.
> The 3 GA companion Field Notes (`fleet-five-days-five-machines`, `guardrails-said-no-274-times`, `steering-1164-agent-hours`) ship alongside `v2.2.0` GA.

## 1. Queued Post-GA Field Notes (W1–W2)

| Target Window | Working Title | Core Narrative & Empirical Anchor |
| :--- | :--- | :--- |
| **Post-GA W1** | **Depth-2 Orchestration: When Subagents Start Hiring Their Own Subagents** | Compare 142-wide coordinator fan-out against the first 6 organic depth-2 delegation trees (`2.42%` error rate), focusing on bounded blast radius, wakeup latency, and human supervision load. |
| **Post-GA W2** | **The 226 Fake Errors Hiding in Our Own Telemetry** | Dissect how truncated tool outputs (`114` hits) and benign `grep`/`rg`/`diff` exit-1 probes (`112` hits) inflated raw tool error rates by `9.6%`, plus how `pipeline/classify_failures.py` separates actionable failures cleanly. |

## 2. Post-GA Engineering Priorities (`v2.2.1` → `v2.3`)

| Horizon | Track | Empirical Anchor & Target Fix |
| :--- | :--- | :--- |
| **`v2.2.1` (P1)** | `Commit Verification Required` Receipt UX | `114/274` (`41.6%`) of hook denials: emit exact 1-line copyable recovery command and auto-detect fresh diff-scoped receipts. |
| **`v2.2.1` (P1)** | `edit_file` Target-Miss & Overlap Reduction | `123` post-`v2.1.6` errors (`88` target-not-found, `20` overlap): pair `edit_guard` with line-range anchor hints when `read_file` was AST-folded. |
| **`v2.2.1` (P1)** | macOS `rg` Doctor Advisory & CLI Subcommand Help | `2x` `command not found: rg` on macOS + `4x` stale subcommand `ec=2`: add optional `rg` check in `agyis doctor`. |
| **`v2.2.1` (P1)** | `audit prefix` Self-Repo Budget Hygiene | Deduplicate self-repo symlink double-counting (`~2,460` tok) so `audit prefix` reports true Turn-0 overhead accurately. |
| **`v2.2.2` (P2)** | Depth-2 Subagent & MCP Resilience | `send_message` parent-ID guidance (`3x` misses), `manage_task` cross-CID guard (`2x`), `colab-mcp` timeout retry/handoff (`2x`). |
| **`v2.3` (Horizon)** | Portfolio Onboarding (`#174`) & `ADR-036` Reset | Roll `agyis onboard` across remaining PSL repos (preserving `agyis-labs/*` boundary); reset unlocked surfaces to Orbital Aegis on maintenance releases per `ADR-036`. |
