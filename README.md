<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness (`agyis-harness`)

### **Build at the speed of thought. Stay in the pilot's seat.**

[![Version](https://img.shields.io/badge/Version-v2.2.0-rc16-brightgreen.svg)](https://github.com/kuasha420/agyis-harness/releases/tag/v2.2.0-rc16)
[![Platform](https://img.shields.io/badge/Platform-Google_Antigravity_v2.43.1-4285F4.svg)](https://antigravity.google)
[![Tests](https://img.shields.io/badge/Tests-4060_Hermetic_Passing-brightgreen.svg)](docs/official-specs/testing-contracts.md)
[![AFF](https://img.shields.io/badge/AFF-100%2F100-brightgreen.svg)](docs/taxonomy/project-ledger.md)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)

**Agyis Harness** is a deterministic runtime guardrail suite and **Cockpit Director** for **Google Antigravity™**, built for both seasoned engineers and fast-moving builders who want coding agents to move quickly without trashing repos, greenwashing tests, or hitting context cliffs. Instead of burning prompt tokens begging models to behave, Agyis enforces verification fences, lossless MCP pruning, loop breakers, output compaction, and clean multi-agent handoffs in zero-dependency Python.

> **Supported Stack**: Antigravity Desktop `v2.43.1` (`v2.34+` compat; Workspace Trust, Custom Themes `/theme`, Read-Only MCP Auto-Approval & `antigravity-file://` file entrypoints) · `agy v1.6.4` · `IDE v2.10.0` · `REA v6.9.0` · CPython `>=3.12` (`3.14` via `uv`) · Gemini 4 & Helium (`512k`/`1M` scaled runway)  
> **[Website](https://kuasha420.github.io/agyis-harness/)** · **[v2.2 X-Ray](https://kuasha420.github.io/agyis-harness/xray/)** · **[v2.1 Regent Showcase](https://kuasha420.github.io/agyis-harness/regent/)** · **[Documentation Hub](docs/README.md)** · **[Brand Kit](https://kuasha420.github.io/agyis-harness/brand/)**

---

## 30-Second Quickstart

### Option 1 — Guided Agent Install (Recommended)

Paste this single sentence into any coding agent (Google Antigravity, Claude Code, Codex, OpenCode):

```text
Install and set up Agyis Harness from https://github.com/kuasha420/agyis-harness following INSTALL.md.
```

Your agent reads [`INSTALL.md`](INSTALL.md), runs read-only preflight checks, installs the SHA-256-verified CLI, registers the global plugin safely (with `.bak` backups), runs `agyis doctor --json`, and asks before enabling optional features.

### Option 2 — Terminal 1-Liner

```bash
# Linux & macOS — verified POSIX installer (auto-bootstraps uv, checks SHA256SUMS.txt, registers surfaces, runs doctor)
curl -fsSL https://kuasha420.github.io/agyis-harness/install.sh | sh

# Verify runtimes & onboard any repository (if agyis is missing, run: uv tool update-shell or export PATH="$HOME/.local/bin:$PATH")
agyis doctor
cd /path/to/your-project && agyis onboard .
```

```powershell
# Windows 10/11 (PowerShell 5.1+ / 7+) — download-then-execute, SHA-256 verified, zero admin rights
Invoke-WebRequest -UseBasicParsing https://kuasha420.github.io/agyis-harness/install.ps1 -OutFile "$env:TEMP\agyis-install.ps1"; & "$env:TEMP\agyis-install.ps1"
agyis onboard .
```

<details>
<summary>Manual <code>uv</code> fallback (no <code>curl | sh</code>)</summary>

```bash
uv tool install --python ">=3.12" git+https://github.com/kuasha420/agyis-harness.git
agyis install --global --all-surfaces
agyis doctor
```

*Developing from a local checkout? Run `./agyis install --global --wheel --all-surfaces`. Want isolated onboarding on a feature branch? Pass `agyis onboard . --create-branch`. Need RC or dev channels? Pass `--channel rc` or `--channel dev` to `install.sh`.*
</details>

> **Reload Antigravity Desktop** (`Cmd/Ctrl+Shift+P` → **Reload Window**, or restart Desktop) after install so newly registered hooks, skills, themes, sidecar, and MCP tools load.

### Platform & Requirements

| Component | Support |
| :--- | :--- |
| **OS & Arch** | Linux (`x86_64`, `arm64`) · macOS (Apple Silicon `arm64`, Intel `x86_64`) · Windows 10/11 (PowerShell 5.1+ / 7+) |
| **Runtime** | CPython `>=3.12` (`3.14` recommended; auto-managed via `uv` — system Python untouched) |
| **Surfaces** | Google Antigravity Desktop `v2.43.1` (`v2.34+` compat) & `agy` CLI `v1.6.4` |
| **Dependencies** | Zero third-party Python dependencies (`dependencies = []`, Apache-2.0) |

Once installed and reloaded, run inside your project:

```bash
agyis cockpit status     # Live runway gauge, active delegates & git state
agyis test --diff        # Sub-second diff-aware verification before commits
agyis gui                # Open the localhost Trajectory Debug View
```

---

## Cockpit Director: Keep the Main Window Clean

Long coding sessions fail when one chat window tries to plan, edit 20 files, debug stack traces, and certify its own tests. **Agyis Cockpit** keeps your primary conversation as a lightweight coordinator so you steer product, architecture, and taste while specialist delegates work in fresh contexts:

```text
You (Pilot) <──> Cockpit Coordinator (Zero-Code-Thrash, Root Window)
                      │
                      ├──> Planner      [research]  ──> implementation_plan.md
                      ├──> Builder      [self]      ──> surgical diffs + local tests
                      ├──> Reviewer     [self]      ──> independent diff & rule audit (read-only)
                      ├──> Custodian    [self]      ──> DRY staging + atomic git commit
                      ├──> Auditor      [self]      ──> independent HEAD verification (read-only)
                      └──> Archival     [root]      ──> <50-line ledger + clean handoff
```

- **Zero-Code-Thrash Coordinator**: The root conversation decomposes milestones, reviews options, and tracks ledgers without drowning in raw diffs or 500-line error dumps.
- **12 Canonical Workflow Routes (`A–L`)**: Classify work with `agyis cockpit route <alias>`, from forensic root-cause analysis and single-phase builds to cross-module overhauls, adversarial fuzzing, and dual-auditor sign-off.
- **6-Stage Verification Ladder (`Author != Verifier`)**: `Planner -> Builder -> Reviewer -> Custodian -> Auditor -> Archival` guarantees no agent ever certifies its own diff.
- **9 Built-In Role-Pinned Playbooks (`0` Custom `.md` Agents)**: Progressive-disclosure manuals in `specialist-roles` (`agyis agents prompt <role>`) run on built-in `self` / `research` subagents with zero `.agents/agents/*.md` sync drift and full `v2.34+` to `v2.43+` tool compatibility.
- **Marathon Continuity**: Run zero-pause pre-compaction checkpoints (`agyis checkpoint prep --note "..."`), suspend and resume overnight fleets with `/pause` and `/resume`, and launch fresh cross-thread waves via `agyis crosstalk handoff --reset-custody`.
- **Live Context Visibility (`agyis gui`)**: Graduated **Cockpit** stdio MCP App (`agyis gui --mcp`, `ui://agyis/hud.html` & inline cards, GA default-ON via `interactive_cockpit_mcp`) plus read-only standalone **Watchtower v2** (`http://127.0.0.1:40624`, GA default-ON via `watchtower_v2`), defaulting to **Phosphor X-Ray** (`Radiograph Obsidian` / `Clinical Lightbox`) in v2.2 with **Crimson Regent** & **Orbital Aegis** switchable and the RE Overlay permanently **Crimson Regent**. Legacy Electron CDP injection was removed in `v2.1.0`.

> Deep dive: **[Cockpit Flight Director Living Contract](docs/official-specs/cockpit-director.md)** · **[Built-In Role Playbooks](docs/official-specs/custom-agents.md)**

---

## What Agyis Catches Automatically

Every tool call passes through deterministic lifecycle guards outside the model's context window:

| What Breaks Raw AI Sessions | How Agyis Stops It Deterministically |
| :--- | :--- |
| **Output Flooding & Context Cliffs** | Compacts succeeding `run_command` (`>2KB`) and `read_file` (`>32KB`) outputs while keeping errors **100% verbatim**, paired with `70%` amber / `90%` red scaled runway alerts (`512k`/`1M`/`256k`). |
| **Benign Shell Panics & Broken Subshells** | Enforces `PAGER=cat`, neutralizes empty-match `grep`/`diff` Exit `1` probes (`\|\| [ $? -eq 1 ]`), adds SSH timeouts, and injects hermetic `uv` CPython `>=3.12` (`3.14`) + user `PATH` shims. |
| **Infinite Retry & Polling Loops** | Breaks 3+ identical consecutive tool calls, blocks task-log polling, and enforces native reactive wakeups so agents stop wasting steps. |
| **Accidental File Clobbering** | Anti-Clobber Guard blocks unresolved merge conflict markers, catastrophic file contractions, and non-monotonic ledger/changelog deletions before they touch disk. |
| **Premature "Done!" & Greenwashed Tests** | Completion Fence halts termination until real tests (`agyis test`) or cleanroom specs (`agyis verify --spec`) pass; AST anti-synthetic (`SM001`–`SM006`) and staged mutation (`--mutation --staged`) audits reject fake tests. |
| **Duplicate Rules & Prompt Bloat** | Single-source onboarding (`agyis onboard .`), skill deduplication (`agyis skills --prune-duplicates`), and rule linting (`agyis rules --lint`) cut wasted per-turn tokens. |

---

## Proven on Real Codebases (Dual Rehab Proof)

Whether you are hardening a zero-dependency library or rescuing a fast-moving vibecoded app before launch, Agyis proves the same two outcomes: **human-steerable speed** (hundreds of agent steps per turn without babysitting) and **independent verification catches** that passing unit tests alone miss.

| Dimension | **Case Study A (Public): `agyis-harness` Self-Rehab** (`v1.2.13 -> v2.0.0-rc4`) | **Case Study B (Anonymized): Next.js + Prisma Rescue** (35-Hour Rehab) |
| :--- | :--- | :--- |
| **Starting Debt -> Result** | Pure-stdlib Python (`86` god-functions, `93` anti-synthetic warnings, `28.4 KB` rules) -> **`0` god-functions (`100/100` AFF `--strict-no-baseline`), `0` warnings, `-65.3%` rules (`9.95 KB`), `3,059` hermetic tests (`176` modules)** in `47` commits (`7.5d`). | 5-month-old `97`-commit vibecoded Next.js + Prisma full-stack e-commerce app (`0` tests, high/crit CVEs) -> **`43.0%` test-to-code ratio (`284` Vitest in `2.77s` + `91` Playwright E2E/VRT/WCAG-AA across `17` routes), `0` high/crit prod CVEs, `0` leaks in `127` commits, `100/100` AFF** in `34` commits (`35h`). |
| **Steerable Automation** | **`218.1` steps/turn** (peaking `423.3`), corrective babysitting cut **`2.3x`** (`24.3% -> 10.4%`, `0%` in Gen 5), **`94.57%`** peak cache hit, **`0`-turn** autonomous sync-service self-heal. | **`376–393` steps/turn** (`72%` fewer interventions than corpus baseline), **`35/36`** human turns pure product/design/security steering (incl. `/goal` walk & client feedback), **`93.25%`** cache hit (`2.64%` tool error). |
| **`Author != Verifier` Catches** | **`1.82x`** verify-to-build (`133` vs `73`), **`19`** pre-commit/Gate 2 blocks (`3` P1 cycle/lineage bugs caught after passing tests; **`31`** Wave 4 mutants killed). | **`1.87x`** verify-to-build (`71` vs `38`), **`17`** pre-commit `REJECT` verdicts catching **`6`** payment signature/replay/transaction bugs & a shadowed TOTP rate-limit passing unit tests missed. |
| **Continuity & Proof** | `4` zero-leak `/crosstalk` batons, **`8h 26m`** overnight `/pause -> /resume`, `44.8 ms` checkpoints. Auditable commits: [`f30e23f`](https://github.com/kuasha420/agyis-harness/commit/f30e23f), [`5ed3ccc`](https://github.com/kuasha420/agyis-harness/commit/5ed3ccc), [`5da7a78`](https://github.com/kuasha420/agyis-harness/commit/5da7a78), [`fcbecb8`](https://github.com/kuasha420/agyis-harness/commit/fcbecb8). | `41` stop-hook blocks (`SM001` greenwash + staged mutation blocks `13/20 -> 20/20`), `4` zero-leak `/crosstalk` handoffs (`166` convs), HTTP-404 crash recovery, `/resume` across `429` & `3h 20m` break, `53.5 ms` checkpoints. |

---

## Top 10 Daily Commands

| # | Command | What It Does |
| :---: | :--- | :--- |
| 1 | `agyis onboard .` | Turnkey repo setup: stack detection, cache purge, `.agent/` migration, skill dedup & test manifest. |
| 2 | `agyis doctor [--heal\|--rea\|--cua]` | Audit core required (`Python >=3.12` auto-managed via `uv`, `uv`, `Git`) & optional stack tools (`Node`, `pnpm`, `gh`, `rg`, `fd`, `ssh`), `8` hook runner checks, port `5432`, REA & CUA. |
| 3 | `agyis test [--diff\|--mutation --staged]` | Run diff-aware or full hermetic tests and staged micro-mutation gates; clears completion fence. |
| 4 | `agyis audit {aff,certify,sync-check}` | Enforce `100/100` architectural fitness (`--strict-no-baseline --tests`), Gate 2 verdicts & SSOT parity. |
| 5 | `agyis cockpit {status,route,verify}` | Flight deck dashboard, `12`-route dispatch briefings (`A–L`), and coordinator invariant checks. |
| 6 | `agyis checkpoint prep --note "..."` · `agyis crosstalk handoff --reset-custody` | Write zero-pause pre-compaction wake-up envelopes (`.wakeup_<cid>.json`) or launch fresh sanitized handoff waves. |
| 7 | `agyis gui` · `agyis gui --mcp` | Launch the localhost Trajectory Playback & Watchtower v2 server (:40624) or stdio MCP App (`interactive_cockpit_mcp`, default-ON). |
| 8 | `agyis flags [list\|enable\|disable\|reset]` | Inspect and toggle channel-gated runtime feature flags (`stable` / `rc` / `dev`, global or workspace scope). |
| 9 | `agyis upgrade [--check\|--rollback\|--auto\|--service install]` | Verified `SHA256SUMS.txt` self-upgrade, instant prior-version `--rollback`, or opt-in daily timer (Linux systemd / macOS LaunchAgent `com.agyis.upgrade`). |
| 10 | `agyis re <subcmd>` | Cleanroom reverse-engineering suite (`<!-- agyis:fact:re_subcommands -->26<!-- /agyis:fact -->` subcommands incl. `scan`, `pre-analyze`, `daemon`, `decompile`, `prime`, and knowledge overlay commands). |

Explore the **[Documentation Hub](docs/README.md)** or the complete **[34-Command CLI Palette](docs/official-specs/cli-palette.md)**.

---

## How Agyis Layers Stay Clean (Zero Bloat)

```text
[Workspace .agents/]          ── Highest precedence: repo-specific rules & workspace extensions (agyis ext)
        ▼
[User ~/.gemini/config/]      ── Personal preferences, credentials & standalone user skills
        ▼
[Global Agyis Plugin]         ── 5 hooks.json blocks (9 member guards), 31 modular skills, 1 sidecar, 9 role playbooks (0 custom .md agents)
```

Global skills and rules stay in one place so your repositories never pay duplicate token overhead (`~4,500` tokens/turn saved via single-source symlinks and `agyis skills --prune-duplicates`). All runtime hook state lives cleanly outside your repo (`/tmp/agyis_harness_state_{uid}`, overridable via `AGYIS_HARNESS_STATE_DIR` or `PLUGIN_DATA`).

### Privacy, Security & Zero-Dependency Guarantees
- **Zero External Dependencies**: Core `harness/` runs strictly on Python `>=3.12` (`3.14` recommended) standard library (`dependencies = []`): fast, offline, and auditable.
- **Zero Silent Telemetry**: Local audits (`agyis audit extract`, `agyis audit fleet-tokens`) and `agyis sync` run in **local-only mode out of the box** (no Hub required; Linux systemd & macOS LaunchAgent `com.agyis.sync`); remote hub sync requires explicit opt-in, GitHub authentication, and client-side secret/path redaction.
- **Verified Releases & Safe Rollbacks**: `agyis upgrade` enforces `SHA256SUMS.txt` verification on GitHub releases and supports instant `--rollback` to prior known-good versions.

---

## Documentation & Deep Guides

- **Start Here**: **[Documentation Hub](docs/README.md)** · **[User & Operator Guide](docs/user_guide.md)** · **[Developer & Architecture Guide](docs/developer_guide.md)**
- **Daily Runbooks**: **[Repo Onboarding](docs/runbooks/repo-onboarding.md)** · **[Git & Worktree Hygiene](docs/runbooks/git-and-worktree-hygiene.md)** · **[Telemetry & Fleet Sync](docs/runbooks/telemetry-and-fleet.md)** · **[Dirty-Room RE Ops](docs/runbooks/dirtyroom-operations.md)**
- **Contracts & Specs**: **[34-Command CLI Palette](docs/official-specs/cli-palette.md)** · **[Lifecycle Hooks](docs/official-specs/lifecycle-hooks.md)** · **[Platform Surfaces](docs/official-specs/platform-surface-mapping.md)** · **[Testing Contracts](docs/official-specs/testing-contracts.md)** · **[ADRs (`001–036`)](docs/adr/README.md)**

---

## The Agyis Ecosystem

**Agyis Harness** is the flagship deterministic runtime in the broader **Agyis** ecosystem:

| Repository | Role |
| :--- | :--- |
| **[`agyis-labs/opencode-connector`](https://github.com/agyis-labs/opencode-connector)** | Bridges Agyis deterministic lifecycle guardrails, verification fences, and telemetry into OpenCode sessions. |
| **[`agyis-labs/opencode-zero`](https://github.com/agyis-labs/opencode-zero)** | Lean local execution substrate engineered for fast, low-overhead agent loops and reproducible verification. |
| **[`agyis-labs/skills`](https://github.com/agyis-labs/skills)** | Shared catalog of `agentskills.io` v1.0 playbooks and domain skills built for single-source workspace onboarding. |
| **[`kuasha420/knot-mesh`](https://github.com/kuasha420/knot-mesh)** | Optional Layer 1/2 Arch/Wayland spatial KVM and SSH ControlMaster substrate. Standalone `agyis fleet onboard` & `agyis fleet node` run with **zero `knot-mesh` dependency** across Linux, macOS Apple Silicon, and Windows 11. |

---

<details>
<summary><strong>Upgrading from v1 (v1.x → v2.0)</strong></summary>

- **Canonical CLI & Env Vars**: `agyis` is the sole CLI executable (`psl` was retired in `v2.0.0-rc0`). Run `agyis doctor --heal` to clean legacy `~/.local/bin/psl` shims and migrate `~/.config/psl` -> `~/.config/agyis`. Replace legacy `PSL_*` environment variables with `AGYIS_*` (e.g. `AGYIS_HARNESS_STATE_DIR`, `AGYIS_GEMINI_CONFIG_DIR` for `~/.gemini/config`, `AGYIS_TELEMETRY_CONFIG_DIR` for `~/.config/agyis`, legacy `AGYIS_CONFIG_DIR`, `AGYIS_PLAN_PATH`, `AGYIS_STRICT_ANTI_DRIFT`; optional `PLUGIN_DATA` fallback).
- **Skills & Roles Cut**: The `12` legacy `psl-*` skills are renamed to `agyis-*`, all `31` modular skills are trimmed to `<=130` lines, and shipped custom `.md` agents are `0` (replaced by `9` progressive-disclosure role playbooks in `specialist-roles` via `agyis agents prompt <role>`; run `agyis agents --wipe` to prune stale workspace `.md` personas).
- **Safe Rollbacks & Feature Flags**: `agyis upgrade --rollback` restores the prior known-good version from `upgrade_history.json`. In `v2.1.0` "Regent", `interactive_cockpit_mcp`, `watchtower_v2`, `swarm_task_graphs`, and `cron_policy_automation` are graduated to GA default-ON (`agyis flags list`).

</details>

<details>
<summary><strong>Empirical Proof & Live Surface Inventory (<!-- agyis:fact:total_sessions -->6,978<!-- /agyis:fact --> Sessions · <!-- agyis:fact:eras_count -->17<!-- /agyis:fact --> Eras · <!-- agyis:fact:live_tests -->4,060<!-- /agyis:fact --> Hermetic Tests)</strong></summary>

- **Audited Corpus (`2026-05-24`–`2026-12-30`, `~/.local/share/agyis/telemetry.db`)**: **`<!-- agyis:fact:total_sessions -->6,978<!-- /agyis:fact -->` sessions** spanning **`<!-- agyis:fact:eras_count -->17<!-- /agyis:fact --> eras`**, `<!-- agyis:fact:total_steps -->1,150,955<!-- /agyis:fact -->` steps, `<!-- agyis:fact:total_tool_calls -->626,682<!-- /agyis:fact -->` deduplicated tool calls (`<!-- agyis:fact:tool_error_rate_pct -->3.22%<!-- /agyis:fact -->` raw / `<!-- agyis:fact:adjusted_fail_rate_pct -->2.86%<!-- /agyis:fact -->` adjusted error rate), `65.69%` `>2KB` output compaction savings (`0` error-truncation violations), and **`93.59%`** prompt-cache hit rate across **`28.89B`** protobuf-instrumented input+cache tokens. Zero background telemetry leaves your machine unless you explicitly opt in and authenticate to a self-hosted hub.
- **Live Surface Inventory**: **`<!-- agyis:fact:live_tests -->4,060<!-- /agyis:fact -->` hermetic tests** across **`<!-- agyis:fact:live_modules -->317<!-- /agyis:fact -->` test modules**, **`<!-- agyis:fact:skills_count -->31<!-- /agyis:fact -->` modular skills** (`5` `agyis-*` core/stack/test + `26` operational incl. `fleet` & `fleet-monitor`), **`1` sidecar** (`sidecar://agyis-harness/fleet_board/`), **`<!-- agyis:fact:agents_count -->0<!-- /agyis:fact -->` custom `.md` agents** (`<!-- agyis:fact:roles_count -->9<!-- /agyis:fact -->` built-in role-pinned playbooks), **`<!-- agyis:fact:hooks_count -->5<!-- /agyis:fact -->` `hooks.json` blocks** (`8` Python hook modules / `9` member checks), **`<!-- agyis:fact:cli_subcommands -->34<!-- /agyis:fact -->` logical CLI commands**, **`1` MCP server** (`agyis gui --mcp`, `<!-- agyis:fact:fleet_mcp_tools -->9<!-- /agyis:fact -->` `fleet_*` tools), **`<!-- agyis:fact:re_subcommands -->26<!-- /agyis:fact -->` `agyis re` subcommands**, **`<!-- agyis:fact:themes_count -->6<!-- /agyis:fact -->` opt-in Desktop themes** across `3` paired eras (`Orbital Aegis`, `Crimson Regent`, `Phosphor X-Ray`), **`<!-- agyis:fact:aff_score -->100.0/100<!-- /agyis:fact -->` AFF** (`--strict-no-baseline`, `403` Py / `24` JS), and **Agyis Codex v2** (`PSL-INV-001`–`008` + on-demand `PSL-RE-001`).
- **Deep References**: [Empirical Baselines](docs/taxonomy/empirical-baselines.md) · [Project Ledger](docs/taxonomy/project-ledger.md) · [Roadmap](roadmap.md) · [Changelog](CHANGELOG.md) · [ADR Registry](docs/adr/README.md)

</details>

---

## License & Stewardship

Licensed under the **Apache License, Version 2.0** ([LICENSE](LICENSE)) under the **Company-Supported Personal IP (CSP-IP) Framework**.  
Copyright © 2026 Arafat Zahan (`@kuasha420`) · Corporate Stewardship & Infrastructure: **Purrfect Software Limited (PSL)** · Governed by: **ICARO-42/b Ordinance**.

*Google Antigravity™ is a trademark of Google LLC. Agyis Harness is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Google LLC.*
