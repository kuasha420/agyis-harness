<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness for Google Antigravity™ (`agyis-harness`)

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Platform](https://img.shields.io/badge/Platform-Google_Antigravity_v2.34-4285F4.svg)](https://antigravity.google)
[![Models](https://img.shields.io/badge/Models-Gemini_4_Ready_(512k%2F1M)-8E75B2.svg)](docs/specs/antigravity_v2_34_compatibility_inventory.md)
[![Version](https://img.shields.io/badge/Version-v1.2.11-brightgreen.svg)](https://github.com/kuasha420/agyis-harness/releases/tag/v1.2.11)
[![CI](https://github.com/kuasha420/agyis-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/kuasha420/agyis-harness/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/Tests-2881_Hermetic_Passing-brightgreen.svg)](docs/official-specs/testing-contracts.md)
[![AFF](https://img.shields.io/badge/AFF-100%2F100-brightgreen.svg)](docs/taxonomy/project-ledger.md)
[![Website](https://img.shields.io/badge/Website-GitHub_Pages-1B4DFF.svg)](https://kuasha420.github.io/agyis-harness/)

> **The enterprise extension harness and developer CLI for Google Antigravity™ — ready for the Gemini 4 Model Family (`gemini-4-neon`, `gemini-4-hydrogen`, `512k`/`1M` scaled runway) and the Antigravity stack (`Desktop v2.34.0+` · `agy v1.5.15` · `IDE v2.8.0` · `REA v6.9.0`).**  
> Eliminates context cliffs, runaway loops, terminal command panics, and prompt bloat through deterministic lifecycle hooks (`PSL-INV-001`–`008` + on-demand `PSL-RE-001`), hermetic runtime guarantees, an in-situ Trajectory Debug HUD, and turnkey repository onboarding.

🌐 **Live Website:** [kuasha420.github.io/agyis-harness](https://kuasha420.github.io/agyis-harness/) · 🎨 **Brand Kit:** [Orbital Aegis Brand Assets](https://kuasha420.github.io/agyis-harness/brand/)

---

> [!IMPORTANT]
> **Unified CLI Nomenclature**: The primary CLI executable is **`agyis`**. The legacy command `psl` is maintained as a backward-compatible alias with an active deprecation lifecycle. All workflows, scripts, and documentation use `agyis`.

> [!WARNING]
> **Quota Architecture Advisory (`1x` Standard Rate vs. `2.6–4x` Custom-Agent Tax — [Discussion #126](https://github.com/kuasha420/agyis-harness/discussions/126))**:
> Agyis Harness ships **`0` custom `.md` agent definitions** (replacing `.agents/agents/*` and plugin `agents/*` files with **`9` progressive-disclosure role playbooks** in the `specialist-roles` skill). Upstream confirmed in [`google-antigravity/antigravity-cli#1890`](https://github.com/google-antigravity/antigravity-cli/issues/1890) (`@yaoshengzhe`, `2026-11-27T21:40:52Z`) that custom agents and their subagents consume a higher **`2.6–4x`** Gemini quota rate per token, compounding `429` safety/retry loops ([`#1886`](https://github.com/google-antigravity/antigravity-cli/issues/1886), [`#1876`](https://github.com/google-antigravity/antigravity-cli/issues/1876), [`#1660`](https://github.com/google-antigravity/antigravity-cli/issues/1660)), while built-in agents (`self`, `research`, `browser`, `image-generator`) stay at **`1x`** — advising: *"For the standard rate, run without `--agent` and put your instructions in rules (`AGENTS.md`/`GEMINI.md`) or skills."*
> - **Full Empirical Analysis & Ecosystem Discussion**: Read the full telemetry audit, DX critique, wasted-compute findings, and migration path in [**Discussion #126**](https://github.com/kuasha420/agyis-harness/discussions/126) alongside [`#1890`](https://github.com/google-antigravity/antigravity-cli/issues/1890), [`#1886`](https://github.com/google-antigravity/antigravity-cli/issues/1886), [`#1876`](https://github.com/google-antigravity/antigravity-cli/issues/1876), and [`#1660`](https://github.com/google-antigravity/antigravity-cli/issues/1660).
> - **Local Workstation Empirical Telemetry**: In flagship session `9bbbcf1e`, **`129` of `152`** subagents (`15,472` of `17,566` child steps = **`88.1%`**) ran as `agyis_*` custom plugin agents at `2.6–4x`; across `conversation_summaries.db`, **`1,226`** custom runs (`130,064` steps across `agyis_*`, `swarm_orchestrator`, and legacy `harness_*`/aliases) burned **`~338k–520k`** standard-step quota equivalents — exceeding all `260,459` default conversation steps combined.
> - **Zero-Custom-Agent Replacement (`1x` Quota + Hook Enforcement)**: Dispatch built-in `invoke_subagent(TypeName="research" | "self", Prompt="[AGYIS-ROLE: <role>] ...")`, `run_workflow(type_name="self")`, or `/crosstalk`, backed by [`harness/skills/specialist-roles/`](harness/skills/specialist-roles/SKILL.md) + `agyis agents prompt <role>`, while `PreInvocation` (`role_pinning.py`) and `PreToolUse` (`drift_guards.py`) enforce sticky role pins and read-only / Q5 shell write guards deterministically.

---

## 🛡️ Why Agyis? Deterministic Invariants

Antigravity agents powered by the **Gemini 4 model family (`gemini-4-neon`, `gemini-4-hydrogen`)** as well as Gemini 3.8 / 3.1 models deliver strong tool reasoning, but long-horizon autonomous sessions still hit harness-level friction. Agyis solves these issues in **deterministic code, not prompt tokens** (see [`docs/taxonomy/empirical-baselines.md`](docs/taxonomy/empirical-baselines.md) and [`antigravity_v2_34_compatibility_inventory.md`](docs/specs/antigravity_v2_34_compatibility_inventory.md)):

| Friction Point | What Breaks in Raw Agent Sessions | How Agyis Deterministically Solves It |
| :--- | :--- | :--- |
| **Output Flooding** | Long command dumps saturate context toward the degradation cliff (`45.9x` error / `32.0x` intervention surge in `200k+` trajectories). | **Smart `PostToolUse` Compactor (`overwriteResult`)** compacts succeeding `run_command` outputs `>2KB` and `read_file` outputs `>32KB` while keeping failing commands (`exitCode != 0` / `error`) **100% verbatim** (`58.3%` `>2KB` output savings in the `3,856`-session Gate 0 corpus; `39.69%` volume / `21.31%` context saved in the `N=1,734` pre-GA audit). |
| **Terminal False Panics** | `run_command` errors (`4.54%` failure rate across `101,940` calls; `20.11%` of Exit `1` probes in the `3,856`-session Gate 0 corpus / `19.24%` in the `N=1,734` pre-GA audit from benign `grep`/`diff` probes) plus pager/shim hangs. | **Command Safety Guard** normalizes eager/lazy MCP args, enforces `PAGER=cat` & `SYSTEMD_PAGER=cat`, promotes fragile multi-line inline scripts, and guards `/swarm` pause states. |
| **Runaway Loops** | Agents repeat failing tool calls or identical searches (`21,410` loop candidates observed across `1,734` sessions). | **Anti-Loop Breaker** tracks canonical `v2.34` tools (`read_file`, `write_file`, `edit_file`, `swarm`, `run_workflow`), denies 3+ identical consecutive calls, and blocks background log-polling loops. |
| **Premature Completion** | Agents declare tasks "complete" with failing tests, unverified specs, or read-only roles mutating files via shell. | **Phase-Aware Completion Fence & Q5 Shell Guard** halts termination until native tests (`code_dirty`) or cleanroom specs (`spec_dirty`) verify, and blocks mutating shell commands for review/planning/auditor roles. |
| **Prompt Token Bloat** | Workspaces duplicate global skills in `.agents/skills/`, wasting ~4,500 tokens on every turn. | **Single-Source Skill & Rule Deduplication** purges shadowed skills and duplicate global rules across the 3-tier hierarchy, keeping workspaces ultra-lean. |
| **Runtime & Stack Drift** | Host pyenv/conda shims run outdated Python, and Antigravity `v2.34` removed default CDP DevTools ports. | **Hermetic `uv` CPython >= 3.12 (3.14 Recommended) Injection + Opt-In CDP Launcher (`agyis gui --install-launcher`)** keeps runtimes and the live ConnectRPC Trajectory HUD working seamlessly. |

---

## ⚡ The 5-Minute Developer Happy Path

Get from zero to fully protected Antigravity agent workflows in five steps:

```text
[1. Install] ──> [2. Diagnose] ──> [3. Onboard Repo] ──> [4. Verify] ──> [5. Daily Workflow]
 agyis install     agyis doctor        agyis onboard .       agyis test       hooks + tests + fence
```

### Step 1: Install Workstation Plugin & CLI

Deploy the reference harness plugin into Antigravity extension surfaces and install `agyis` into `~/.local/bin`:

```bash
# Option A: Frozen Release Wheel Install across All Surfaces (Recommended)
git clone https://github.com/kuasha420/agyis-harness.git
cd agyis-harness
./agyis install --global --wheel --all-surfaces

# Optional: Enable Opt-In CDP Launcher & Auto-Unlock Trajectory HUD Service
agyis gui --install-launcher
# Tip: Restart Antigravity completely from your desktop launcher after `--install-launcher`
# so the single-instance Electron process binds `--remote-debugging-port=0` and emits `DevToolsActivePort`.
agyis gui --service install

# Option B: Standalone Zero-Clone Install (uv tool)
uv tool install git+https://github.com/kuasha420/agyis-harness.git
agyis install --copy --all-surfaces
```

### Step 2: Verify Workstation Health & Auto-Heal

Audit your host environment against the 3-tier runtime matrix (Python >= 3.12 with `3.14` recommended, Node >= 20, `engines`/`packageManager` constraints, `git`, `gh`, `ripgrep`), **8** hook runner checks, and port `5432` collisions:

```bash
# Audit workstation runtimes, hooks, symlinks, and database port collisions
agyis doctor

# Safe, zero-sudo user-space repair if tools or runtimes are missing
agyis doctor --heal
```

### Step 3: Turnkey Workspace Onboarding (`Universal Golden Path`)

Navigate to **any** software repository and onboard it with a single command:

```bash
cd /path/to/my-project

# Standard golden path: auto-detects stack/role, purges cache, deduplicates skills
agyis onboard .

# Or onboard in an isolated feature branch:
agyis onboard . --create-branch chore/agyis-onboard
```

### Step 4: Verify Hermetic Tests & Check Status

```bash
# Run complete test suite (~24s full suite; sub-second unit/contract components)
agyis test

# Inspect active hooks, cognitive attention horizon, and live subagents
agyis status
```

### Step 5: Daily Workflow & Agent Execution

Once onboarded, your development lifecycle with Google Antigravity is protected automatically:

1. **Transparent Hook Protection**: Every tool invocation is safeguarded by **7** `hooks.json` registration blocks (**8** runner targets verified by `doctor`), covering Antigravity `v2.34.0+` native tools (`write_file`, `edit_file`, `read_file`, `swarm`, `run_workflow`, `call_mcp_tool`, `mcp_.*`).
2. **Hermetic Virtualenv Auto-Promotion**: Running `agyis` inside a repository containing `.venv/` automatically executes within `.venv/bin/python`.
3. **Surgical Contiguous Edits**: Agents edit code using targeted single-block replacements (`edit_file`, matching the `99.25%` historical success rate of contiguous edits across `14,729` calls).
4. **Completion Fence Clearance**: Running `agyis test` clears `code_dirty`; running `agyis verify --spec` clears `spec_dirty` across `docs/specs/`.
5. **Skill Hygiene & Deduplication**: Run `agyis skills --prune-duplicates` and `agyis rules --dedup` to eliminate redundant prompt overhead (`PSL Invariant Codex v2`: **8** core invariants `PSL-INV-001`–`008` + on-demand `PSL-RE-001`).
6. **Dynamic Scaled Compaction**: Scales automatically across **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`, `512k`/`1M`)** and **`256k`** context windows (`70%` amber / `90%` red; window-scaled soft checkpoint step horizon `256k -> 80`, `512k -> 160`, `1M -> 320`), emitting live `PreInvocation` `systemMessage` directives and CID-scoped checkpoints (`agyis checkpoint create`).

---

## 📦 Turnkey Workspace Onboarding (`agyis onboard`)

The flagship **`agyis onboard`** engine is the **Universal Golden Path** (`ADR-031B`) for onboarding internal, client, or open-source repositories. It replaces multi-step manual setup with an atomic 10-phase pipeline:

```mermaid
flowchart TD
    Start["agyis onboard [path]"] --> Probe["1. Remote Topology Probe\n(Direct collaborator vs external fork)"]
    Probe --> Safety["2. Dirty-Tree Safety Check\n(Export .agents/artifacts/pre_onboard_safety.patch)"]
    Safety --> Branch["3. Feature Branch Isolation\n(Checkout chore/agyis-harness-onboarding)"]
    Branch --> Cache["4. Build Cache Invalidation\n(Purge .next/, .turbo/, node_modules/.cache)"]
    Cache --> Harm["5. 4-Phase Legacy Pruning\n(Deprecate .agent/ -> .agents/ with checksums)"]
    Harm --> Skills["6. Decoupled Skill Provisioning\n(Language runtime + architectural role)"]
    Skills --> DB["7. Database Port Collision Audit\n(Inspect port 5432 for backend/fullstack)"]
    DB --> Dedup["8. Single-Source Skill Deduplication\n(Prune shadowed skills: ~4,500 tok/turn saved)"]
    Dedup --> Verify["9. Native Clean-Room Verification\n(Run project test suite)"]
    Verify --> PR["10. Resilient PR Delivery (Optional)\n(Headless fork-aware push & gh pr create)"]
```

### Common Onboarding Invocations

```bash
agyis onboard .                                       # Auto-detect stack/role, generate .agyis/test_manifest.json, slim AGENTS.md & dedup skills
agyis onboard . --create-branch chore/onboard-harness # Onboard on an isolated feature branch
agyis onboard . --ensure-project                      # Also register workspace in <config_dir>/projects/*.json for Antigravity desktop
agyis onboard . --lang typescript --role frontend     # Explicit language + architectural role
agyis onboard . --subproject services/billing --role backend # Scoped monorepo subproject
agyis onboard . --dry-run --json                      # Safe preview without disk/git mutation or branch falsification
agyis onboard . --allow-dirty --create-branch         # Preserve dirty tree into pre_onboard_safety.patch
agyis onboard . --create-branch --pr                  # End-to-end onboarding with headless PR delivery
```

> Full human operator runbook: 👉 **[docs/runbooks/repo-onboarding.md](docs/runbooks/repo-onboarding.md)**

---

## 🛠️ Consolidated 32-Command CLI Palette

The unified `agyis` CLI registers **32** logical top-level subcommands (`33` parser entries including `summarize` and `changelogs` alias; `router` and `ladder` separately — see [`docs/official-specs/cli-palette.md`](docs/official-specs/cli-palette.md)):

```bash
# 🚀 Workspace Onboarding & Hygiene
agyis onboard [path] [flags]     # Atomic onboarding (--diagnose, --report, --submit-issue, --ensure-project, --update-project)
agyis project {list,ensure}      # List or idempotently register/upgrade workspaces (--update) in <config_dir>/projects/*.json
agyis init [path] [-s <stack>]   # Initialize workspace rules, skills & cleanroom ledgers
agyis harmonize [path] [--dry-run] # Migrate legacy .agent/ configs into .agents/
agyis clean [--all] [--caches] [--checkpoints] [--worktrees] # Purge stale caches, checkpoints & worktrees

# 🩺 Diagnostics, Auto-Healing & Status
agyis doctor [--heal]            # Audit 3-tier runtime matrix, 8 hook runner checks & port 5432
agyis doctor --rea               # Deep REA provider & cleanroom tooling audit (or --re)
agyis status [--widget]          # Dashboard: health, active hooks, attention gauge, skills & <agent-embed> board

# 🧪 Verification & Cleanroom Testing
agyis test [-v]                  # Run hermetic test suite (sub-second component benchmarks)
agyis verify [--spec] [--anti-synthetic] # Verify 4 cleanroom RE specs, rea@6.9.0 ledgers & anti-synthetic smells

# 🧩 37 Modular Skills, 9 Role Playbooks (0 Custom Agents) & Rules
agyis skills [--sync]            # Inspect/sync 37 skills (incl. summarize, onboard, specialist-roles, crosstalk, pause, resume, computer-use-ops; >100 L ToC, <24,576 B cap)
agyis skills --prune-duplicates  # Prune duplicate workspace skills shadowing global plugin
agyis rules [--lint] [--dedup]   # Audit and deduplicate global/workspace agent rules
agyis agents [list|prompt <role>|validate] # List 9 1x-quota role playbooks, emit [AGYIS-ROLE: <role>] prompts & audit legacy specs
agyis subagents [--json]         # Live active subagent & /swarm context health & liveness (--liveness)

# 🛫 Cockpit Flight Direction & Routing
agyis cockpit status             # Cockpit dashboard: scaled 512k/1M tokens, subagents, plan & git
agyis cockpit route <A-L|alias>  # Structured dispatch briefing across 12 canonical workflows
agyis router / agyis ladder      # Dynamic subagent router subcommands (alias: ladder)
agyis checkpoint [status|generate|create|verify|prune] # CID-scoped pre-compaction succession
agyis summarize [--cid <id>] [--checkpoint N|latest|all] [--range start..end] # Ranged streaming checkpoint/step summarizer (/summarize)
agyis crosstalk {list,search,status,inspect,widget,handoff,send,archive} # Cross-project & horizontal baton handoff (/crosstalk)

# 🔬 Dirtyroom RE & Extensible Commands
agyis re {status,init,patch-rea,pre-analyze,find,decompile,pcap,disasm,xrefs,addr,cache,daemon,seed,prime,clean} # 15-subcommand PE/ELF Cleanroom RE suite
agyis ext {list,run,init}        # Project-specific workspace extension commands (.agents/commands/)

# 🪝 Deterministic Lifecycle Hooks Engine
agyis hook command-safety        # Terminal sanitization, eager MCP normalization & swarm pause guard
agyis hook anti-loop             # Redundant tool call breaker & reactive wait hook
agyis hook compactor             # PostToolUse overwriteResult compactor (>2KB cmd / >32KB read_file)
agyis hook completion-fence      # Stop gate verification fence (code_dirty vs spec_dirty, continuationActive)
agyis hook anti-drift            # Plan boundary, native /plan lock & Q5 read-only role shell guard
agyis hook token-proximity-guard # Dynamic scaled token urgency monitor (256k / 512k / 1M windows)
agyis hook pre-invocation        # Role pinning, checkpoint horizon & systemMessage compaction advisory

# 🌐 Remote Operations & Fleet Telemetry
agyis remote exec <host> "<cmd>" # Multiplexed SSH execution with login-shell promotion
agyis remote script <host> <file> # Zero-disk stdin script streaming
agyis remote triage <host>       # Compact (<2KB) multi-system health report
agyis sync                       # Bi-directional telemetry synchronization
agyis sync --service {install,status,start,stop,uninstall} # Background sync systemd user daemon
agyis auth <login|status|logout> # GitHub organization telemetry authentication
agyis audit [stage]              # Empirical telemetry mining, AFF (`aff --tests`), DB integrity & Gate 2 (`certify`)

# 📦 Release Automation, GUI & Deployment
agyis release bump <ver> [--dry-run|--apply] # Atomic SemVer bump across manifests, lockfile, OG card, site & docs
agyis release check [--include-site] # Verify SemVer release parity across manifests, OG SVG, changelog & site
agyis release-notes              # Conventional commit parser & structured release notes
agyis changelog                  # Keep-a-Changelog generator (`changelogs` alias)
agyis gui [--install-launcher] [--service {install,restart}] [--devtools] [--no-popup] [--toggle] # Live CDP Trajectory HUD
agyis install [--wheel] [--all-surfaces] [--rea] # Install frozen wheel & sync surfaces
agyis uninstall                  # Clean plugin uninstallation without collateral damage
```

---

## 🪝 Deterministic Lifecycle Guards (`7` Blocks / `8` Runner Checks)

Agyis declares **7** registration blocks in [`hooks.json`](hooks.json) (symlink to [`harness/hooks/hooks.json`](harness/hooks/hooks.json)) backed by **8** runner targets verified by `agyis doctor` (default state path `/tmp/agyis_harness_state_{uid}`, overridable via `AGYIS_HARNESS_STATE_DIR` / `PSL_HARNESS_STATE_DIR`):

1. **`psl-command-safety-guard` (`PreToolUse`)**: Injects certified CPython >= 3.12 (`3.14` recommended via `uv`), enforces `PAGER=cat` & `SYSTEMD_PAGER=cat`, normalizes `call_mcp_tool` & eager `mcp_*` arguments, guards `swarm{action:"kill"}` during pause states, adds SSH timeouts + user PATH shims, promotes inline scripts via POSIX quote-aware scanning (`#101`), runs the **#93 Anti-Clobber Guard** (conflict-marker, catastrophic contraction, and append-only `##` monotonic protection), and enforces the **#67 Memory Guard & Cross-Worktree Concurrency Semaphore** (`matrix.json` `system_thresholds`).
2. **`psl-anti-loop-guard` (`PreToolUse`)**: Covers `read_file`/`view_file`, `write_file`/`edit_file`, `swarm`, and `run_workflow`; breaks 3+ identical consecutive tool calls and blocks status/log polling loops.
3. **`psl-output-compactor` (`PostToolUse`)**: Emits `{"overwriteResult": compacted}` on succeeding `run_command` outputs `>2KB` and `read_file`/`view_file` outputs `>32KB`, while preserving failing commands (`exitCode != 0` or `error`) **100% verbatim** (`{}`).
4. **`psl-stop-verification-fence` (`PreToolUse`, `PostToolUse`, `Stop`)**: Tracks decoupled `code_dirty` vs `spec_dirty` via `verification-fence` and `post-verification-fence`; inspects `hookEventName` and `payload["error"]`, honors `StopHookArgs.continuationActive`, verifies native `invoke_subagent` / `run_workflow` / swarm dispatch Stop-Gate truth, and clears on `agyis test` or `agyis verify --spec`.
5. **`psl-anti-drift-guard` (`PreToolUse`)**: Enforces plan boundaries (uppercase `Path`/`Content`/`Replacement`), `#93` anti-clobber & append-only checks, Native Plan-Mode Lock (`ADR-031A`), read-only Auditor write-blocks, and the Q5 read-only shell mutation guard for Turn-0 pinned roles (`[AGYIS-ROLE: reviewer|planner|coordinator|auditor|investigator]`).
6. **`psl-token-proximity-guard` (`PreToolUse`)**: Monitors active-checkpoint token accumulation with dynamic scaling across **`256k` / `512k` / `1M`** context windows in read-only SQLite URI mode (honoring `ANTIGRAVITY_APP_DATA_DIR`).
7. **`psl-compaction-advisory` (`PreInvocation`, `SessionStart`)**: Pins session roles, tracks the window-scaled soft checkpoint step horizon (`256k -> 80`, `512k -> 160`, `1M -> 320`), auto-saves CID-scoped `.agents/artifacts/checkpoints/<conv_id>.md`, and emits `v2.34.0` nested `systemMessage` advisories (`ADR-033`).

> Full schema & event contract: 👉 **[docs/official-specs/lifecycle-hooks.md](docs/official-specs/lifecycle-hooks.md)**

---

## 🏛️ Architecture: 3-Tier Precedence & Component Inventory

```text
[Layer 3: Workspace Local] (<project-root>/.agents/) ── HIGHEST PRECEDENCE
         │ (Project-only skills, bespoke rules & local commands; zero custom .md agents)
         ▼
[Layer 2: Workstation User] (~/.gemini/config/, ~/.gemini/antigravity/)
         │ (User preferences & developer credentials)
         ▼
[Layer 1: Global Plugin] (~/.gemini/config/plugins/agyis-harness/) ── DEFAULT FALLBACK
           (7 hooks.json blocks, 37 modular skills incl. summarize, onboard, computer-use-ops & 9 role playbooks, 0 custom .md agents, certified runtimes)
```

- **Codex v2 Governance (`8` + `1`)**: **8** core universal invariants (`PSL-INV-001`–`008` in `GLOBAL_AGENTS.md` / `harness/rules/`) plus the on-demand `PSL-RE-001` cleanroom RE pack housed in `harness/skills/re-ops/SKILL.md`.
- **Modular Skills (`37`)**: Every `harness/skills/*/SKILL.md` over `100` lines carries a `## Table of Contents` and stays below `24,576` bytes (including `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, `resume`, `graceful-parking`, `powerloss-resume`, and `computer-use-ops`); workspace skills mirroring plugin skills must be symlinks or pruned.
- **Role Playbooks (`9`) & Zero Custom `.md` Agents (`0`)**: All specialist engineering roles (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm_orchestrator`) execute at **`1x` standard quota** via built-in `self` / `research` / `run_workflow` / `/crosstalk` + `[AGYIS-ROLE: <role>]` Turn-0 pinning (`specialist-roles` + `agyis agents prompt <role>`), enforced by `role_pinning.py` and `drift_guards.py` ([`docs/runbooks/repo-onboarding.md`](docs/runbooks/repo-onboarding.md#4-human-workspace--agent-boundary-controls)).
- **On-Demand REA Skill Healing**: `harness/runtime/healing.py` checks `rea-agents` packages and `~/.gemini/config/plugins/agyis-harness/skills/reverse-engineer-anything` rather than vendoring upstream skills in-tree.

---

## 📊 Ground Truth: Empirical Telemetry Foundation

Agyis Harness is grounded in reconciled empirical audits (`data/*.json`, `website/data/*.json`, and read-only `data/telemetry.db` — canonical Gate 0 snapshot `2026-05-24`–`2026-11-25`: **3,856 sessions (`3,552` IDE / `304` CLI), 742,273 steps, 405,666 deduplicated tool calls (`256,841` duplicate rows repaired), 13,128 tool errors (`3.24%`), 7,056 interventions (`1.83/sess`), 92 titan sessions (`236,861` steps / `31.9%`), 12 chronological eras, `58.3%` `>2KB` output compaction savings (`0` failure-preservation violations)**):

> **Corpus Provenance**: The audited Gate 0 corpus (`3,856` sessions spanning `2026-05-24`–`2026-11-25`) combines `3,460` founder multi-device personal captures (`@kuasha420` + `local`) and `396` voluntary, client-side-redacted Purrfect Software Limited (PSL) team submissions routed via the open-source `server/` code in this repository; `agyis-harness` performs zero third-party SaaS analytics or background upload without explicit operator opt-in and GitHub authentication.

<details>
<summary><strong>Click to expand reconciled empirical baseline metrics</strong></summary>

| Metric | Cohort Source | Reconciled Empirical Finding |
| :--- | :--- | :--- |
| **Tool Error Hotspots** | `classified_failures.json` (`N=1,734`) | `4,132` errors across `178,747` calls (`2.31%`); `run_command` accounts for `4.54%` failure rate (`4,629 / 101,940`) vs `0.75%` for `replace_file_content` (`110 / 14,729`). |
| **Benign Exit 1 Probes** | `classified_failures.json` (`N=1,734`) | Across `3,217` Exit `1` failures, `619` (`19.24%`) were empty `grep`/`diff` probes and `472` (`14.67%`) Python tracebacks. |
| **Loop & Thrashing Candidates** | `classified_failures.json` (`N=1,734`) | `21,410` repeated-call loop candidates (`view_file` `15,780`, `grep_search` `2,145`, `replace_file_content` `1,241`). |
| **Tool-Failure Disconnect** | `operator_interventions_summary.json` (`N=3,275`) | Only `26` interventions (`0.79%`) followed a failed tool call (`>99.2%` followed technically passing calls due to cognitive drift). |
| **Context Saturation Surge** | `context_dynamics_summary.json` (`N=1,731`) | `200k+` sessions average `57.79` errors (`45.9x`) and `39.00` interventions (`32.0x`) vs `<20k`, while per-call error rate stays flat (`1.87%–2.80%` in `N=2,875`). |
| **2KB Compaction Savings** | `volume_distributions.json` (`237,583` calls) | Saves **`39.69%`** output volume (`~22.44M` tokens, `0` error-truncation violations) and **`21.31%`** session context. |

Full reconciled tables and Issue #83 Route A/B/C scorecards:
- 📑 **[docs/taxonomy/empirical-baselines.md](docs/taxonomy/empirical-baselines.md)**
- 📑 **[Archived Taxonomy Index (`0069329`)](docs/archive/README.md#taxonomy)** · **[360 Telemetry Audit (2026-10, frozen at `0069329`)](docs/archive/README.md#reports)**

</details>

---

## 🧪 Verification & Testing Contract

All **2,881** unit, integration, and contract tests across **155 modules** (`151` `tests/test_*.py` + `4` `tests/e2e/test_*.py`) run hermetically with zero external network dependencies and zero live `~/.gemini/config/config.json` mutation:

```bash
./agyis test                         # Full hermetic suite (~24s; sub-second component modules)
python3 -m harness.cli verify --spec # Verify 4 cleanroom RE specifications in docs/specs/
python3 -m harness.cli verify --anti-synthetic # Audit tests for anti-synthetic smells (SM001-SM006)
python3 -m harness.cli audit aff --tests # Enforce Product/Project isolation, DAG acyclicity & test AFF (100/100)
python3 -m harness.cli audit sync-check --include-site # Verify manifest, live test counts, tool catalog & site parity
python3 -m harness.cli agents --json      # Inspect 9 1x-quota role playbooks (0 custom .md agents shipped)
python3 -m harness.cli rules --lint  # Verify agent rules & zero echo duplication
```

- **Hermetic Isolation**: Tests honor `AGYIS_HARNESS_STATE_DIR` / `PSL_HARNESS_STATE_DIR` (default `/tmp/agyis_harness_state_{uid}`) and use temporary directories (`docs/official-specs/testing-contracts.md`).
- **Cleanroom Specs (`4` specs)**: `docs/specs/` permits declarative cleanroom RE specifications only (including the 29-entry Antigravity `v2.34.0` compatibility inventory); `agyis verify --spec` enforces zero executable code inside `docs/specs/` and clears `spec_dirty`.

---

## 🗺️ Master Roadmap & Architectural Horizons

- **Horizon 0 & 1 (Completed — `v1.0.0` GA -> `v1.2.11` Uplift)**: Empirical taxonomy (`3,856`-session Gate 0 corpus), **PSL Invariant Codex v2** (`PSL-INV-001`–`008` + `PSL-RE-001`), **7** lifecycle hook blocks (**8** runner checks), **32**-command CLI suite (`33` parser entries incl. `summarize`, `crosstalk`, `project`, `release` & `changelogs`), **37** modular skills (incl. `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, `resume` & `computer-use-ops`), **0** shipped custom `.md` agents / **9** skill & prompt-template role playbooks (`1x` standard quota via built-in `self`/`research`, superseding the `8` custom `.md` personas per [`antigravity-cli#1890`](https://github.com/google-antigravity/antigravity-cli/issues/1890)), strict `exa.hooks_pb` wire compatibility, Option-B checkpoint ConnectRPC Trajectory HUD (`v2.36.0` `conversation-view` parity, `max_inline=8`/`8 MB` bounds, `systemd 262` `--service restart`) & `:40624` playback parity, Orbital Aegis 5-route Light/Dark `2.5D` showcase, ELF/PE cleanroom RE tooling, **29/29** Antigravity `v2.34.0` / Gemini 4 compatibility drifts resolved, hardened sync-daemon/COPY/launcher stability (`#119`–`#121`), CPython `3.14` recommended runtime, slim Prettier-clean `AGENTS.md` injection (`v1.0.x` post-fence strip), non-mutating `.agyis/test_manifest.json` + privacy-shielded `/onboard` issue reporting (`onboard_report.py`, `onboard_preflight.html`), Wave 2 `agyis status --widget`, `agyis project {list,ensure --update}`, post-compaction root coordinator continuity, ranged streaming `/summarize`, Wave 3 UX polish (`16/16` skills), Issue `#88` (`verify --anti-synthetic`, `audit aff --tests`, `SM006`), optional Cua Driver (`cua-driver >= 0.35.2`) desktop QA integration, and CI/release wheel publishing.
- **Horizon 2 (Post-`v1.2.11`)**: Deferred `ADR-029` Spatial Terminal Multiplexing, Cross-Node Swarm & Publication, and RE & Audit Hardening.

👉 **[roadmap.md](roadmap.md)** | **[CHANGELOG.md](CHANGELOG.md)** | **[docs/taxonomy/project-ledger.md](docs/taxonomy/project-ledger.md)** | **[docs/adr/README.md](docs/adr/README.md)**

---

## 📚 Documentation Index

- **Guides**:
  - [Canonical User & Operator Guide](docs/user_guide.md)
  - [Developer & Architecture Guide](docs/developer_guide.md)
- **Human Operator Runbooks (`4`)**:
  - [Repository Onboarding, Agent Boundaries & Cross-Repo PRs](docs/runbooks/repo-onboarding.md)
  - [Telemetry Setup, Background Daemon & Fleet Sync](docs/runbooks/telemetry-and-fleet.md)
  - [Git, Worktree & Dirty-Tree Hygiene](docs/runbooks/git-and-worktree-hygiene.md)
  - [Dirtyroom & Cleanroom RE Operations](docs/runbooks/dirtyroom-operations.md)
- **Official Specifications (`7`)**:
  - [Consolidated 32-Command CLI Palette](docs/official-specs/cli-palette.md)
  - [Deterministic Lifecycle Hooks Contract](docs/official-specs/lifecycle-hooks.md)
  - [Cockpit Flight Director & Routing Spec](docs/official-specs/cockpit-director.md)
  - [Zero-Custom-Agent & Role Playbook Architecture](docs/official-specs/custom-agents.md)
  - [Antigravity Platform Surface Mapping](docs/official-specs/platform-surface-mapping.md)
  - [Opt-in REA & Cleanroom Architecture](docs/official-specs/rea-antigravity-architecture.md)
  - [Hermetic Testing Contracts](docs/official-specs/testing-contracts.md)
- **Cleanroom RE Specifications (`4` specs, verified via `agyis verify --spec`)**:
  - [Antigravity Platform Compatibility & Drift Inventory (`v2.34.0` — 29/29 Resolved)](docs/specs/antigravity_v2_34_compatibility_inventory.md)
  - [Antigravity Compaction Reverse Engineering](docs/specs/antigravity_compaction_reverse_engineering.md)
  - [Antigravity GUI DevTools Unlocking](docs/specs/antigravity_gui_devtools_unlocking.md)
  - [Antigravity UI Token Surfacing Reverse Engineering](docs/specs/antigravity_ui_token_surfacing_reverse_engineering.md)
- **Architecture, Baselines & Archives**:
  - [Master ADR Registry (`ADR-001`–`ADR-035`)](docs/adr/README.md)
  - [Empirical Telemetry Baselines](docs/taxonomy/empirical-baselines.md) · [Active Project Ledger](docs/taxonomy/project-ledger.md)
  - [Frozen Archive Index (`0069329`, 48 docs)](docs/archive/README.md): [Historical RC10 Ledger](docs/archive/README.md#ledger) · [Archived Taxonomy](docs/archive/README.md#taxonomy) · [Archived Research](docs/archive/README.md#research) · [Rebrand Discussion](docs/archive/README.md#discussions)

---

## 📜 License & Governance

Licensed under the **Apache License, Version 2.0** ([LICENSE](LICENSE)) under the **CSP-IP Framework**.  
Copyright © 2026 Arafat Zahan (@kuasha420)  
Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)  
Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)
