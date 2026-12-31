<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness — Developer & Architecture Guide

**Target Audience**: Harness Contributors, Maintainers, and Autonomous Agent Architects  
**Ecosystem**: **Agyis Harness** is the flagship deterministic runtime in the broader **Agyis** ecosystem.  
**Version**: `2.3.0-dev0` (`2026-12-31`)  
**Repository**: `agyis-harness` (Package module: `harness`)  

---

## 1. Core Architectural Philosophy: Product vs. Project Bifurcation (ADR-014)

Every module in `agyis-harness` preserves strict physical and logical isolation between **The Product** (distributed globally) and **The Project** (empirical lab, archives, and test suite):

```text
agyis-harness/
├── pyproject.toml            # Zero-dependency standard-library Python package (dependencies = [])
├── plugin.json               # Google Antigravity plugin manifest ("agyis-harness")
├── matrix.json               # 3-Tier Runtime Dependency Matrix (Languages, SWE CLI, Mesh)
├── hooks.json                # Declarative lifecycle hook registrations (5 blocks -> 8 Python modules / 9 member checks)
│
├── harness/                  # [THE PRODUCT] Distributable core package
│   ├── cli.py                # Unified 34-command `agyis` CLI dispatcher (`34` CLI subparsers incl. `automation`, `workflow`, `code`, `fleet`, `flags`, `upgrade`, `summarize`, `crosstalk`, and unified `release`)
│   ├── discovery.py          # Global/workspace resource discovery, `.agyis/test_manifest.json` (`discovery_manifest.py`) & root path resolution
│   ├── cleanroom/            # Specification, obligation ledger (rea@6.9.0), and reconstruction verifiers
│   ├── commands/             # Handler/helper modules + __init__.py backing 35 logical top-level subcommands
│   ├── delivery/             # Installer, harmonizer, `rules_inject.py`, `projects.py`, onboarder, release bumper, git topology, checkpoints
│   ├── doctor/               # Modular diagnostics & health check runners (incl. `SM002` comment/string masking & Qt/PySide6 exclusions)
│   ├── gui/                  # Watchtower :40624 Trajectory Playback server & v2.40.0+ stdio MCP App HUD (`mcp_app.py`, `assets/` via importlib.resources)
│   ├── harmonize/            # Legacy `.agent/` -> `.agents/` harmonization & `.agyis/test_manifest.json` probes (`test_runner.py`, `test_probes.py`)
│   ├── hooks/                # 5 hooks.json blocks (9 member hook modules; in-process composite PreToolUse/PostToolUse, PostInvocation, fail-safe runner, `#101` `inline_script_guard.py`, `#93` anti-clobber & `#67` semaphore)
│   ├── mutation/             # Atomic file mutation & backup/patch helpers
│   ├── re/                   # Cleanroom reverse-engineering & REA integration modules
│   ├── regent/               # Conversation-level Regent Governor engine (ADR-037: probe, signals, steer, succession, escalation, ROI)
│   ├── remote/               # ControlMaster SSH multiplexing & compact triage (<2KB)
│   ├── rules/                # Curated agent governance (Codex v2: PSL-INV-001..008 + PSL-RE-001; slim Prettier-clean `universal_agents.md`)
│   ├── runtime/              # Diagnostics, `feature_flags.py`, `engine_checks.py` (`engines`/`packageManager`), `healing.py`, hygiene checks, AFF
│   ├── skills/               # 32 modular skills (incl. `regent`, `fleet`, `fleet-monitor`, `fleet-ops`, `agyis-stack-standards`, `agyis-test-contracts`, `watchtower`, `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, `resume`, `computer-use-ops`; `<=130` L, `>100` L ToC, `<24,576` B cap; `.agents/skills/` symlinks)
│   ├── subagents/            # Role normalization (`roles.py`, 0 custom .md agents), routing (`routing.py`), liveness, truth, succession, spec & scaffolding
│   ├── telemetry/            # Session harvester, hub sync client & systemd user daemon
│   ├── ux/                   # Generative UI widget renderer & validated deep-link pills (`assets/` via importlib.resources)
│   └── utils/                # Shared helpers including state (`state.py`), plan parsing (`plan_parser.py`) & context metadata (`context.py`)
│
├── pipeline/                 # [THE PROJECT] Telemetry extraction & empirical classification lab
├── data/                     # [THE PROJECT] Local empirical SQLite telemetry store (`telemetry.db`)
├── docs/                     # [THE PROJECT] ADRs (`001–037`), 7 Official Specs, 4 RE Specs, 4 Runbooks, 2 Taxonomy, Archive Index (`0069329`)
└── tests/                    # [THE PROJECT] 292 <domain>/test_*.py + 9 e2e/test_*.py hermetic suites (301 modules, 3,906 tests)
```

### Key Non-Negotiable Architecture Rules
1. **Zero Mandatory External Dependencies (`PSL-INV-008`)**: `harness/` uses **strictly Python 3.12+ standard library** (CPython `3.14` recommended via `uv`). Never import `pytest`, `requests`, `pydantic`, or `pipeline/` inside `harness/` (enforced by `agyis audit aff`).
2. **Externalized Foreign Assets (`PSL-INV-008`)**: Place browser/UI JS and CSS assets under `harness/gui/assets/` and load via `importlib.resources`, never as raw multiline Python strings.
3. **Hermetic State Isolation (`harness/utils/state.py`, `PSL-INV-001`)**: Persistent runtime state defaults to `/tmp/agyis_harness_state_{uid}` and honors `AGYIS_HARNESS_STATE_DIR` (with lower-priority `PLUGIN_DATA` fallback). Tests must inject isolated `tempfile.TemporaryDirectory()` paths.
4. **On-Demand REA Skill Provisioning (`harness/runtime/healing.py`)**: Searches installed `rea-agents` packages, standalone `<config_dir>/skills/reverse-engineer-anything`, and `~/.gemini/config/plugins/agyis-harness/skills/reverse-engineer-anything` rather than vendoring upstream skills in-tree; full cleanroom RE rules (`PSL-RE-001`) load on demand via `harness/skills/re-ops/SKILL.md`.

---

## 2. Unified 34-Command CLI Architecture (`harness/cli.py`)

`harness/cli.py` registers **34** logical top-level subcommands (`34` CLI subparsers incl. `automation`, `workflow`, `code`, `fleet`, `flags`, `upgrade`, `summarize`, `crosstalk`, and unified `release`) backed by handler/helper modules in `harness/commands/`:

| Domain | Top-Level Subcommands (`34`) | Primary Backing Modules |
| :--- | :--- | :--- |
| **Diagnostics, Flags & Testing** | `doctor`, `test`, `status`, `flags` | `harness/commands/{doctor,test,status,flags}.py`, `harness/runtime/` |
| **Lifecycle Hooks** | `hook` | `harness/commands/hook.py`, `harness/hooks/runner.py` |
| **Cockpit & Routing** | `cockpit`, `checkpoint`, `subagents`, `crosstalk`, `summarize` | `harness/commands/{cockpit,checkpoint,subagents,crosstalk,summarize}.py`, `harness/subagents/routing.py` |
| **Workspace & Onboarding** | `init`, `harmonize`, `onboard`, `project`, `clean`, `ext` | `harness/commands/{init,harmonize,onboard,project,clean,ext}.py`, `harness/delivery/` |
| **Governance & Discovery** | `rules`, `skills`, `agents` | `harness/commands/{rules,skills,agents}.py`, `harness/subagents/` |
| **Telemetry & AFF Audits** | `audit`, `sync`, `auth` | `harness/commands/{audit,sync,auth}.py`, `harness/telemetry/` |
| **Cleanroom & Reverse Eng.** | `verify`, `re` | `harness/commands/{verify,re}.py`, `harness/cleanroom/`, `harness/re/` |
| **Delivery, GUI & Releases** | `install`, `uninstall`, `upgrade`, `gui`, `remote`, `release`, `automation`, `workflow`, `code`, `fleet` | `harness/commands/{install,upgrade,gui,remote,release,release_notes,changelog,automation,workflow,code,fleet}.py`, `harness/gui/` |

Authoritative flags, sub-actions, and platform boundaries live in [`cli-palette.md`](official-specs/cli-palette.md) and [`platform-surface-mapping.md`](official-specs/platform-surface-mapping.md).

---

## 3. Lifecycle Hooks Architecture (`hooks.json` & `harness/hooks/`)

Root [`hooks.json`](../hooks.json) declares **5** composite/lifecycle registration blocks executed via `python3 -m harness.hooks.runner <name>` or `agyis hook <name>`, dispatching **8** Python hook modules (**9** member checks) verified by `agyis doctor` (`check_hooks_health`):

| Registration ID | Event(s) | Dispatcher / Modules | Runner Target(s) |
| :--- | :--- | :--- | :--- |
| `agyis-pre-tool-use` | `PreToolUse` | `composite_dispatch.py` (`anti_drift`, `anti_loop`, `command_safety`, `completion_fence`, `token_proximity`) | `pre-tool-use` (in-process) |
| `agyis-post-tool-use` | `PostToolUse` | `composite_dispatch.py` (`output_compactor`, `completion_fence`) | `post-tool-use` (in-process) |
| `agyis-stop-verification-fence` | `Stop` | [`completion_fence_hook.py`](../harness/hooks/completion_fence_hook.py) | `verification-fence` |
| `agyis-compaction-advisory` | `PreInvocation`, `SessionStart` | [`pre_invocation_hook.py`](../harness/hooks/pre_invocation_hook.py) | `pre-invocation` |
| `agyis-post-invocation` | `PostInvocation` | [`post_invocation_hook.py`](../harness/hooks/post_invocation_hook.py) | `post-invocation` |

All hooks fail open on malformed stdin. Full protojson payload contracts, scaled thresholds (`256k` / **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`) `512k`** / `1M` windows at `70%` amber / `90%` red, window-scaled `80`/`160`/`320` soft checkpoint step horizon, nested `systemMessage` payloads, and `PostToolUse` `overwriteResult`), and state machine rules live in [`lifecycle-hooks.md`](official-specs/lifecycle-hooks.md) and [`platform-surface-mapping.md`](official-specs/platform-surface-mapping.md).

---

## 4. Built-In Role-Pinned Playbooks, Cockpit Director & Subagent Router

- **0 Custom `.md` Agents / 9 Role Playbooks (Built-In Dispatch)**: To eliminate `.agents/agents/*.md` sync drift, preserve `v2.34+`–`v2.43+` tool compatibility, and enable progressive-disclosure skill loading, Agyis ships `0` custom `.md` personas (role normalization lives in [`harness/subagents/roles.py`](../harness/subagents/roles.py)). All `9` roles (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm_orchestrator`) live in [`harness/skills/specialist-roles/`](../harness/skills/specialist-roles/SKILL.md), rendered via `agyis agents prompt <role>` and pinned onto built-in `self` / `research` by `role_pinning.py` + `drift_guards.py`.
- **Cockpit & Routing**: Root sessions follow [`cockpit-director.md`](official-specs/cockpit-director.md) via `agyis cockpit` (including `agyis cockpit route`), with checkpoints serialized via `agyis checkpoint`.
- **Legacy Validator & Boundary Enforcement**: Frontmatter tool allowlists (`CANONICAL_PLATFORM_TOOLS` / `ANTIGRAVITY_PLATFORM_TOOLS`) for legacy workspace custom `.md` auditing and deprecation notices are governed by [`custom-agents.md`](official-specs/custom-agents.md) and [`repo-onboarding.md`](runbooks/repo-onboarding.md).

---

## 5. GUI HUD, Cleanroom Specs & Extensible Workspace CLI

- **Dual-Mode Trajectory HUD (`agyis gui` & `agyis gui --mcp`)**:
  - **Localhost Trajectory Debug View (`agyis gui`, Always ON)**: Standalone Watchtower `:40624` HTTP playback server implemented in [`harness/gui/server.py`](../harness/gui/server.py) serving modular assets under `harness/gui/assets/` (`playback_shell.html`, `playback_boot.js`, `hud_*.js`). Electron CDP DOM injection and launcher management were removed in `v2.1.0` in favor of the standalone `:40624` server and stdio MCP App ([`harness/gui/mcp_app.py`](../harness/gui/mcp_app.py)).
  - **Antigravity `v2.40.0+` Stdio MCP App (`agyis gui --mcp`)**: Implemented in [`harness/gui/mcp_app.py`](../harness/gui/mcp_app.py), serving `ui://agyis/hud.html` (`text/html;profile=mcp-app`), inline `ui://agyis/card.html`, and `antigravity-file://` `.rekb`/`.ghidramap` file-viewer handoff over JSON-RPC 2.0 stdio; graduated GA default-ON via `interactive_cockpit_mcp`. Defaults to **Phosphor X-Ray** (`Radiograph Obsidian` / `Clinical Lightbox`) in v2.2 with **Crimson Regent** & **Orbital Aegis** switchable, and `.re-accent-scope` RE Overlay permanently **Crimson Regent** (`ADR-036`; **6** opt-in Desktop themes across **3** paired eras in `themes/`). Certified against `v2.43.1` / `agy v1.6.4` (incl. Auto-mode read-only MCP auto-approval, `max_subagent_depth=5`, JSONC configs & `0600` staged `mcp_config.json`). Empirical model routing (`cc5e97c2`): prefer **`Gemini Helium Medium`** as the top quota-efficiency workhorse; skip **`Gemini 4 Carbon`** (undisclosed `3x` Antigravity surcharge — `4x` Neon / `8x` Helium) and rely on **`Gemini 4 Neon (High / XHigh)`** for hard problems; track Paid Pro **`3P`** against the `$2.50/$5.00` pool cap when pinning workers.
- **Cleanroom Verification (`agyis verify`)**: Validates **4** cleanroom RE specifications (including `antigravity_v2_34_compatibility_inventory.md`; verified via `agyis verify --spec`) in `docs/specs/` (zero executable code permitted inside `docs/specs/`), and verifies typed `.agents/ledger/{obligation_ledger.json,obligations.json}` coverage via `agyis verify` (`rea@6.9.0` schema, `ADR-028`, `PSL-INV-002`, `PSL-RE-001`).
- **Dirtyroom Acceleration (`agyis re`) & Extensions (`agyis ext`)**: `.dirtyroom/` Ghidra `-noanalysis -readOnly` queries stay isolated under `PSL-RE-001` ([`rea-antigravity-architecture.md`](official-specs/rea-antigravity-architecture.md)); workspace extensions run inside `.agents/commands/` under `ADR-034`.

---

## 6. Verification Standards, AFF Gate & Contributor Rules

```bash
./agyis test                         # Full hermetic suite (sub-second component modules)
agyis test --diff                    # Diff-aware tests vs working tree (--affected, --pkg)
agyis audit aff --tests              # Layer boundaries, DAG acyclicity, external assets & test AFF
agyis doctor                         # 3-tier runtime matrix, 8 hook runner checks, port 5432, symlinks
agyis verify --anti-synthetic        # Detect tautological / synthetic tests (SM001-SM006)
agyis verify --spec                  # Cleanroom specs (4 specifications in docs/specs/)
agyis agents validate --json         # Validate legacy workspace .md schemas & audit custom files
agyis rules --lint                   # Agent rule echo & formatting audit
uv lock --check                      # Ensure uv.lock stays synced with pyproject.toml for CI
agyis audit certify                  # Out-of-band Gate 2 certification (audit_verdict.json)
```

### Contributor Rules
1. **Surgical Contiguous Edits (`PSL-INV-003`)**: Prefer `edit_file` over whole-file rewrites on source files.
2. **Product vs. Project Separation (`ADR-014`)**: Keep empirical data in `data/`, the frozen archive index in [`docs/archive/README.md`](archive/README.md), and scratch artifacts outside `harness/`.
3. **Hermetic Verification (`PSL-INV-001`)**: Add or update hermetic tests under `tests/` (`tempfile.TemporaryDirectory()`, zero network calls) and see [`testing-contracts.md`](official-specs/testing-contracts.md), [`empirical-baselines.md`](taxonomy/empirical-baselines.md), [`project-ledger.md`](taxonomy/project-ledger.md), [`docs/adr/README.md`](adr/README.md), and [`docs/runbooks/git-and-worktree-hygiene.md`](runbooks/git-and-worktree-hygiene.md).
4. **Plugin Icon Variant Sync (Desktop + Mobile)**: `assets/logo.svg` is the canonical vector SSOT and is referenced directly by `plugin.json` (`"logo": "assets/logo.svg"`). Keep `website/assets/logo.svg` and rasterized brand PNG exports aligned with `assets/logo.svg` per the **Plugin Icon & Packaging Contract** in [`platform-surface-mapping.md`](official-specs/platform-surface-mapping.md).

---

*Google Antigravity™ is a trademark of Google LLC. Agyis Harness is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Google LLC.*
