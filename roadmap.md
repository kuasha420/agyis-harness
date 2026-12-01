<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# 🗺️ Agyis Harness: Master Product Vision, Contracts & Roadmap
**Project**: Agyis Harness for Google Antigravity™ (`agyis-harness`)  
**Publisher**: Purrfect Software Limited (PSL)  
**License**: Apache-2.0  
**Repository**: `kuasha420/agyis-harness`  
**Last Updated**: 2026-12-01 (`v1.2.5`)  

---

## 1. Product Vision & Core Architectural Contracts

`agyis-harness` is a dual-purpose runtime built strictly on official **Google Antigravity™** surfaces (`plugin.json`, lifecycle hooks, MCP, rules):
1. **The Empirical Laboratory** (`pipeline/`, `data/telemetry.db`, [`empirical-baselines.md`](docs/taxonomy/empirical-baselines.md)): Automated telemetry mining and statistical ground truth across production trajectories.
2. **The Reference Extension Harness** (`harness/`): Zero-dependency standard-library runtime enforcing deterministic protections rather than relying on prompt rules alone.

### Non-Negotiable Contracts
- **Code Enforces, Prompts Guide Cognition**: Runtime PATH/Python `>=3.12` (`3.14` recommended via `uv`) injection, `PAGER=cat`, `grep`/`diff` exit-1 sanitization, 2KB output compaction (`39.69%` output volume / `21.31%` context saved), loop breaking, and completion fences live in code hooks; **Codex v2** (`GLOBAL_AGENTS.md` / `AGENTS.md`) governs cognitive discipline via **8** core invariants (`PSL-INV-001`–`008`) plus the on-demand `PSL-RE-001` cleanroom RE pack.
- **3-Tier Coexistence**: Layer 3 Workspace Local (`.agents/`) > Layer 2 User Environment (`~/.gemini/config/`, `~/.gemini/antigravity/`) > Layer 1 Global Plugin (`~/.gemini/config/plugins/agyis-harness/`).
- **Product vs. Project Bifurcation (`ADR-014`)**: Distributable `harness/` never imports from or bundles `pipeline/`, `data/`, `tests/`, or `docs/` (`agyis audit aff`).
- **Hermetic State & Single-Source Hygiene**: Hook state persists under `/tmp/agyis_harness_state_{uid}` (`AGYIS_HARNESS_STATE_DIR` / `PSL_HARNESS_STATE_DIR` override); `.agents/skills/` mirrors `../../harness/skills/` via symlinks (`~4,500` tokens/turn saved), and **`0` custom `.md` agents** are shipped (`9` `1x`-quota role playbooks in `specialist-roles` avoid the `2.6–4x` custom-agent quota tax in `antigravity-cli#1890`).

---

## 2. Active Attention-Horizon & Guardrail Constants (`ADR-033`, `ADR-035`)

Dynamically scaled across **`256k`**, **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`) `512k`**, and **`1M`** context windows (`70%` amber / `90%` red, window-scaled soft checkpoint step horizon `256k -> 80`, `512k -> 160`, `1M -> 320` via `get_scaled_step_horizon()`) and executed by `token_proximity_guard.py` + `pre_invocation_hook.py` (emitting `v2.34.0+` nested `systemMessage` payloads):

| Zone | Scaled Token Runway / Checkpoint Step Horizon | Runtime Behavior |
| :--- | :--- | :--- |
| **Healthy** | `<70%` scaled window (`<358k` on `512k`, `<180k` on `256k`) and `<80`/`160`/`320` window-scaled checkpoint steps | Nominal execution; zero warning overhead |
| **Amber Warning** | `70%–89.9%` scaled window (`358k–460k` on `512k`) or `>=80`/`160`/`320` window-scaled active-checkpoint steps | Single-shot ANSI warning / non-blocking `systemMessage` checkpoint horizon advisory |
| **Red Alert / Compaction** | `>=90%` scaled window (`>=460k` on `512k`, `>=230k` on `256k`) | De-spammed `systemMessage` compaction directive, CID-scoped `.agents/artifacts/checkpoints/<conv_id>.md` succession (`agyis checkpoint`), milestone ledger handoff |

---

## 3. Completed Baseline (`v1.2.5` Uplift — Backlog Sweep & Horizon 2 Convergence)

Phases 0.5 through **`v1.0.0` GA** and the **`v1.1.x`–`v1.2.5` Uplift** (`Horizon 0` empirical ground truth & `3,856`-session Gate 0 corpus, `Horizon 1` core foundation, `v1.0.0-rc11` bug bash & modular ConnectRPC HUD, **29/29** Antigravity `v2.34.0+` / `agy v1.5.15` / `IDE v2.8.0` / `rea@6.9.0` compatibility fixes across `rc12`–`rc13`, continuous CI & wheel release publishing in `rc14`, **PSL Invariant Codex v2** `PSL-INV-001`–`008` + `PSL-RE-001` in `v1.0.0` GA, `v1.1.0`–`v1.1.1` `v2.35.2` `exa.hooks_pb` wire compatibility, SQLite lineage role pinning, Option-B checkpoint HUD / `:40624` playback parity, Orbital Aegis Light/Dark `2.5D` 5-route site, `/pause` + `/resume` skills, unified `agyis release`, `v1.1.2` CPython `3.14` uplift & non-mutating `.agyis/test_manifest.json` onboarding, `v1.2.0` `/crosstalk` native succession & `harness/ux/` widgets/pills, `v1.2.1` zero-custom-agent `1x`-quota `specialist-roles` playbooks & Hero Advisory `#126`, `v1.2.2` native `/onboard` skill + `onboard_report.py` privacy-shielded issue reporting + Wave 2 `agyis status --widget` + `agyis project ensure --update` + `v2.36.0` HUD, `v1.2.3` Onboard & Maintenance Parity Lock, `v1.2.4` Hook Determinism, Subagent Role Pinning, Post-Compaction & Stop-Hook Fidelity, and `v1.2.5` Backlog Sweep & Horizon 2 Convergence delivering `/summarize`, Wave 3 UX polish across 16/16 skills, Issue `#88` anti-synthetic `SM006` + `audit aff --tests`, HUD/hook decompositions, `test_gui.py` 5-suite split, `.turbo/cache/` purge & fail-closed `--refresh --verify` rollback) are complete:
- **Verified Surface**: **32** logical CLI subcommands (`33` parser entries including `summarize`, `crosstalk`, `project`, `release` & `changelogs` alias; `router` & `ladder` separate), **36** modular skills (including `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, and `resume` alongside `graceful-parking` and `powerloss-resume`; `>100` L ToC, `<24,576` B cap), **0** shipped custom `.md` agents / **9** skill-backed `1x`-quota role playbooks (`19` canonical tools `<=20` ceiling), **7** `hooks.json` blocks (**8** `doctor` hook checks), **4** cleanroom RE specifications (including the 29-entry `v2.34.0` drift inventory), **7** official specs, and **4** human runbooks.
- **Verified Quality Gate**: **2,831** hermetic tests (`146` `tests/test_*.py` + `4` `tests/e2e/test_*.py` modules = `150` total), **AFF** architectural fitness gate (`agyis audit aff`, `PSL-INV-008`), **4** cleanroom RE specifications (`agyis verify --spec`), SSOT parity audit (`agyis audit sync-check`), continuous CI (`.github/workflows/ci.yml`), and zero live `config.json` mutation.
- **Release History**: [`CHANGELOG.md`](CHANGELOG.md)
- **Full Historical Ledger (Phases 1–35)**: [`0069329:docs/archive/ledger/project-ledger-rc10-historical.md`](docs/archive/README.md#ledger)
- **Active Post-RC10 Summary & ADRs**: [`docs/taxonomy/project-ledger.md`](docs/taxonomy/project-ledger.md) · [`docs/adr/README.md`](docs/adr/README.md) (`ADR-001`–`ADR-035`)

---

## 4. Post-`v1.2.5` Horizon 2 Priorities

| Priority Track | Scope & Target Deliverables | Acceptance Gate |
| :--- | :--- | :--- |
| **1. `ADR-029` Spatial Terminal Multiplexing** *(Deferred)* | Implement Confluence-mode spatial terminal multiplexing and out-of-band GitHub Discussion coordination (`swarm-council`) per [`docs/adr/README.md`](docs/adr/README.md). | Hermetic router/swarm tests + ADR status promoted from `Deferred` to `Accepted`. |
| **2. Cross-Node Swarm & Publication** | Remote worker telemetry routing and verification across multi-node SSH fleets (`worker-a`, `worker-b`, `worker-c`), decoupled worker visual cockpits, and multi-node telemetry sync (`kuasha420/agyis-harness`). | `agyis sync` / `agyis remote triage` verified across worker nodes; strict plugin validation clean. |
| **3. RE & Audit Hardening** | Sustain cleanroom `docs/specs/` verification (`4` cleanroom RE specifications; verified via `agyis verify --spec`), pre-analyzed Ghidra cache ergonomics (`PSL-RE-001`), `100.0/100` AFF fitness (`PSL-INV-008`), SSOT parity (`agyis audit sync-check`), and Gate 2 certification (`agyis audit certify` / `verdict`). | `agyis verify --spec`, `agyis agents validate --json`, `agyis audit aff`, and `agyis audit sync-check` pass with exit `0`. |

---

## 5. Locked Release & Horizon 3 Roadmap (`v1.2.0` -> `v1.2.5`+)

| Release / Track | Locked Scope & Target Deliverables | Gate / Verification Target |
| :--- | :--- | :--- |
| **`v1.2.0` (Completed)** | `/crosstalk` Native Cross-Project & Horizontal Succession Protocol: `harness/ux/` Generative UI widgets & deep-link pills, `crosstalk` discovery/baton/steering engine (`crosstalk.py`, `crosstalk_db.py`, `redaction.py`, `projects.py`), `SessionStart` + advisory guards & `fence_dispatch.py`, `agyis crosstalk` CLI, `crosstalk` skill + `presets.py`, and `succession.py` `/crosstalk` alignment. | Hermetic CLI/UX/hook tests, `agyis audit aff` (`100.0/100`), `agyis rules --lint`, `agyis agents validate --json`, `agyis audit sync-check --include-site`, full suite exit `0`. |
| **`v1.2.1` (Completed)** | Zero-Custom-Agent `1x` Quota Architecture, `specialist-roles` Playbooks & Hero Advisory `#126`: remove all shipped custom `.md` agents (`0` custom `.md` files), deliver `9` progressive-disclosure `1x` role playbooks (`specialist-roles`) + `agyis agents prompt` / `--wipe`, wrapper DB lineage fallback & strict surface pruning, Website Hero Notice linking [`Discussion #126`](https://github.com/kuasha420/agyis-harness/discussions/126), and full `v1.2.1` release parity. | `agyis agents validate --json`, `agyis audit aff` (`100.0/100`), `agyis rules --lint`, `agyis verify --spec`, `agyis release check --include-site`, full hermetic suite exit `0`. |
| **`v1.2.2` (Completed)** | `/onboard` (`35` modular skills, `onboard_report.py` `--diagnose`/`--report`/`--mre`/fail-closed `private` shield/`.dirtyroom/` hard block/`permissioned-github` `--submit-issue`, `onboard_preflight.html`) + Wave 2 Tiered UX (`agyis status --widget` `status_board.html`, `NO_COLOR=1` alignment, `SessionStart` desc, `cockpit-director`/`pause`/`resume`/`graceful-parking`/`milestone-handoff`) + `project ensure --update`, `v1.0.x` post-fence strip, `systemd 262`/`--service restart`/`--no-popup`/`max_inline=8`/`v2.36.0` HUD, `PLUGIN_DATA` lineage & post-compaction root coordinator continuity. | Hermetic onboarding/GitHub redaction/status/GUI/hook tests, `agyis audit aff` (`100.0/100`), `agyis release check --include-site`, full suite (`2,768` tests) exit `0`. |
| **`v1.2.3` (Completed)** | **Onboard & Maintenance Parity Lock**: readiness preflight checks (`readiness_checks.py` for missing `node_modules`/Python venv/stale Husky v4 hooks), pnpm v10 neutral engine probe fallback, native Python/Cargo/Makefile/Go/no-manifest MREs, workspace `.agents/rules/` + `AGENTS.md` scanning in `rules --lint`, `-s`/`-r`/`role="none"` propagation & `.agyis/config.json` persistence, non-watch `test:ci`/`test:run` ranking + synthetic `yarn test` elimination + `--verify` unconfigured-file guard, pnpm v10/Turbo/Cargo `[workspace]` & Python `unittest`/`ui_mounting` accuracy, `--refresh`/`--maintenance` + `--last-failure-trace`, `HEAD` branching + `--base-branch` validation + PR reuse, tracked `.agyis/config.json` staging, `Makefile`/`.agents/commands/` preservation, streamlined single-shot `/onboard`, and AFF split (`onboard_helpers.py`, `onboard_summary.py`, `readiness_checks.py`). | Hermetic readiness/refresh/gate/discovery tests, `agyis audit aff` (`100.0/100`), `agyis rules --lint`, `agyis release check --include-site`, `agyis audit sync-check --include-site`, full suite (`2,783` tests / `140` modules) exit `0`. |
| **`v1.2.4` (Completed)** | **Hook Determinism, Subagent Role Pinning, Post-Compaction & Stop-Hook Fidelity**: sticky role state persistence & sanitization (`role_pinning.py`, `role_state_store.py`, `role_lineage.py`), parent-transcript tail & workspace CID resolution (`lineage.py`, `sqlite_reader.py`), native `<CONTEXT_SUMMARY>` compaction stripping (`sqlite_step_parser.py`), `SessionStart` + cooldown/red-zone advisory & post-compaction persona continuity (`pre_invocation_hook.py`, `session_start_hook.py`, `compaction_advisory.py`, `role_prompts.py`), window-scaled token-proximity cadence (`token_proximity_guard.py`), crosstalk baton envelope separation (`crosstalk.py`, `crosstalk_baton.py`), anti-drift delegation continuity (`anti_drift_hook.py`, `drift_guards.py`), and transcript-reconciled completion/stop gates (`completion_fence_hook.py`, `fence_tasks.py`, `fence_gates.py`, `fence_dispatch.py`, `fence_classifiers.py`). | Hermetic role-pinning/compaction/fence/crosstalk tests, `agyis audit aff` (`100.0/100`), `agyis rules --lint`, `agyis verify --spec`, `agyis release check --include-site`, `agyis audit sync-check --include-site`, full suite (`2,803` tests / `141` modules) exit `0`. |
| **`v1.2.5` (Active)** | **Backlog Sweep & Horizon 2 Convergence**: Track B ranged streaming `/summarize` skill (`harness/skills/summarize/SKILL.md` + `checkpoint_summarizer.py` + `agyis summarize`, `36` skills / `32` logical CLI subcommands / `33` subparsers) + Track C Wave 3 UX polish (`16/16` skills, `doctor` alignment/single `--heal`/`psl_doctor` cleanup/`SIGPIPE`/`RE` badges, `drift_validators.py`, `telemetry.js` `#tool-dist-svg`) + Track D HUD/hooks/tech debt (`hud_deck.js`/`hud_inspector.js` split, playback/1-based checkpoints, `evaluate_pre_invocation` & `read_db_trajectory_state` split, `anti_loop` >512-char, multiline `_INLINE_FILE_WRITE_RE`, `aff_extract` JS comment strip, `test_gui.py` 5-suite split, **Issue `#88`** `verify --anti-synthetic` + `audit aff --tests` + `SM006`/`SM002`) + Track E (`.turbo/cache/` purge & fail-closed `--refresh --verify` rollback). | Modular AFF compliance (`100.0/100`), `agyis verify --anti-synthetic`, `agyis audit aff --tests`, `agyis release check --include-site`, `agyis audit sync-check --include-site`, full suite (`2,848` tests / `150` modules) exit `0`. |
| **Horizon 3 (`v1.3.0+`, Locked Research)** | **Issue `#91`** + `mcp-app-development` SEP-1865 `aux_pane`/`global` Cockpit App; `swarm_board` `remote_board.json` cross-node view; `google-antigravity-sdk` `LiteRTAgentConfig` Gemma 4 `26B` local scorer; `automation` cron templates; `PostInvocation` `force_continue` + `.toml` policy portability; `ADR-029` Spatial Multiplexing. | Approved ADR/spec promotion & hermetic contract tests prior to implementation. |
