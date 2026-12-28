<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness Documentation Hub

### **Build at the speed of thought. Stay in the pilot's seat.**

Welcome to the **Agyis Harness** documentation for **Google Antigravity™** (`v2.2`, targeting Antigravity Desktop `v2.43.1` / `v2.34+` compat, `agy v1.6.4`, `IDE v2.10.0`, `REA v6.9.0`, Gemini 4 & Helium `512k`/`1M`). **Agyis Harness** is the flagship deterministic runtime in the broader **Agyis** ecosystem.

Choose your starting point by role or task:

---

## 1. Start Here (Daily Users & Operators)

| Guide | Best For |
| :--- | :--- |
| **[Guided Agentic Install (`INSTALL.md`)](../INSTALL.md)** | Copy-paste agentic 6-phase setup contract, fail-closed POSIX `install.sh` verifier, and opt-in daemon/fleet prompts. |
| **[Canonical User & Operator Guide](user_guide.md)** | Installing Agyis, onboarding repositories, piloting with Cockpit Director, Trajectory Debug View (`agyis gui`), long-session checkpoints, feature flags, and safe upgrades/rollbacks. |
| **[Repository Quickstart (`README.md`)](../README.md)** | 30-second setup, Cockpit Director overview, dual case-study proof, and Top 10 daily commands. |
| **[Project Roadmap](../roadmap.md)**, **[`v2.2.0` X-Ray Plan](plans/v2_2_0_xray_theme_plan.md)**, **[`v2.1.0` Plan](plans/v2_1_0_plan.md)** & **[Changelog](../CHANGELOG.md)** | Release milestones, completed horizons, theme architecture plan, and version-by-version changes. |

---

## 2. Cockpit Director & Human Operator Runbooks (`1` Contract + `4` Runbooks)

Step-by-step operational procedures for running agent fleets, onboarding codebases, syncing telemetry, and operating cleanroom reverse-engineering workspaces:

| Document | Scope |
| :--- | :--- |
| **[Cockpit Flight Director Contract](official-specs/cockpit-director.md)** | Air Traffic Control Tower model, `12` workflow routes (`A–L`), `6`-stage verification ladder, `checkpoint prep`, and `/crosstalk` continuity. |
| **[Repository Onboarding & Agent Boundaries](runbooks/repo-onboarding.md)** | `agyis onboard`, 3-tier skill/rule boundaries, fork-aware PR delivery, and port `5432` database collision checks. |
| **[Git, Worktree & Dirty-Tree Hygiene](runbooks/git-and-worktree-hygiene.md)** | Zero-loss dirty-tree triage, parallel subagent worktrees, stale `.git/index.lock` recovery, and build cache purging. |
| **[Telemetry Setup, Daemon & Fleet Sync](runbooks/telemetry-and-fleet.md)** | Local SQLite extraction, optional self-hosted hub authentication, `agyis sync --service`, and multi-device SSH verification. |
| **[Dirty-Room & Cleanroom RE Operations](runbooks/dirtyroom-operations.md)** | `.dirtyroom/` scaffolding, Ghidra direct-mount acceleration, Tier 2 warm daemon, `agyis re scan`, and `PSL-RE-001` quarantine. |

---

## 3. Contributors & Harness Architects

| Document | Scope |
| :--- | :--- |
| **[Developer & Architecture Guide](developer_guide.md)** | Product (`harness/`) vs. Project (`pipeline/`, `tests/`, `docs/`) bifurcation (`ADR-014`), zero-dependency Python `>=3.12` standards, hook architecture, MCP App HUD, and AFF gates. |
| **[Master ADR Registry (`ADR-001`–`ADR-036`)](adr/README.md)** | Self-contained architectural decision ledger linking active specifications and frozen historical rationale. |
| **[Testing Contracts & Verification](official-specs/testing-contracts.md)** | Hermetic `tempfile` isolation, `<1.0s` unit benchmarks, anti-synthetic gates (`SM001`–`SM006`), and staged micro-mutation contracts. |

---

## 4. Official Technical Specifications (`7`)

Authoritative machine and runtime contracts enforced by the CLI, hooks, and CI gates:

- **[Consolidated 34-Command CLI Palette](official-specs/cli-palette.md)** — Exact syntax, subcommands, flags, and exit codes across all `34` logical `agyis` commands.
- **[Lifecycle Hooks Contract (`hooks.json`)](official-specs/lifecycle-hooks.md)** — Strict camelCase protojson I/O, `5` hook blocks (`9` member checks), `overwriteResult` compaction, anti-clobber, completion fences, and `.wakeup_<cid>.json`.
- **[Cockpit Flight Director & Routing Spec](official-specs/cockpit-director.md)** — Track C operational contract, `12` workflow routes, Dual-Plane communication, and compaction succession.
- **[Built-In Role-Pinned Playbooks & Legacy Validator](official-specs/custom-agents.md)** — Zero shipped custom `.md` agents, `9` progressive-disclosure `specialist-roles` playbooks, and legacy frontmatter auditing.
- **[Antigravity Platform Surface Mapping](official-specs/platform-surface-mapping.md)** — CLI (`agy v1.6.4`), Desktop (`v2.43.1`), Python SDK, stdio MCP App (`ui://agyis/hud.html`), hooks, and empirical gap analysis.
- **[REA & Cleanroom Architecture](official-specs/rea-antigravity-architecture.md)** — `rea@6.9.0` (`255` MCP tools), `16`-subcommand `agyis re` pipeline, and `PSL-RE-001` obligation ledgers.
- **[Hermetic Testing Contracts](official-specs/testing-contracts.md)** — Project-internal and workspace verification standards.

---

## 5. Cleanroom RE Specifications (`4`, Verified via `agyis verify --spec`)

Declarative, zero-code specifications under `docs/specs/`:

- **[Antigravity Platform Compatibility & Drift Inventory (`v2.34.0`)](specs/antigravity_v2_34_compatibility_inventory.md)**
- **[Antigravity Compaction Reverse Engineering](specs/antigravity_compaction_reverse_engineering.md)**
- **[Antigravity GUI DevTools Unlocking](specs/antigravity_gui_devtools_unlocking.md)**
- **[Antigravity UI Token Surfacing Reverse Engineering](specs/antigravity_ui_token_surfacing_reverse_engineering.md)**

---

## 6. Empirical Baselines, Project Ledger & Archives

- **[Empirical Telemetry Baselines](taxonomy/empirical-baselines.md)** — Reconciled metrics across `4,815` sessions (`15 eras`, `865,799` steps, `92.11%` cache hit across `11.89B` tokens).
- **[Active Project Ledger](taxonomy/project-ledger.md)** — Compacted `<50`-line release baseline and milestone chronology.
- **[Frozen Historical Archive Index (`0069329`)](archive/README.md)** — Historical RC10 ledger, early taxonomy drafts, and frozen standalone ADRs.

---

*Google Antigravity™ is a trademark of Google LLC. Agyis Harness is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Google LLC.*
