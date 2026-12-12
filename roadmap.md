<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# 🗺️ Agyis Harness: Master Product Vision, Contracts & Roadmap
**Project**: Agyis Harness for Google Antigravity™ (`agyis-harness`)  
**Publisher**: Purrfect Software Limited (PSL)  
**License**: Apache-2.0  
**Repository**: `kuasha420/agyis-harness`  
**Last Updated**: 2026-12-12 (`v2.0.0-rc1`)  

---

## 1. Product Vision & Core Architectural Contracts

`agyis-harness` is a dual-purpose runtime built strictly on official **Google Antigravity™** surfaces (`plugin.json`, lifecycle hooks, MCP, rules):
1. **The Empirical Laboratory** (`pipeline/`, `data/telemetry.db`, [`empirical-baselines.md`](docs/taxonomy/empirical-baselines.md)): Automated telemetry mining and statistical ground truth across production trajectories.
2. **The Reference Extension Harness** (`harness/`): Zero-dependency standard-library runtime enforcing deterministic protections rather than relying on prompt rules alone.

### Non-Negotiable Contracts
- **Code Enforces, Prompts Guide Cognition**: Runtime PATH/Python `>=3.12` (`3.14` recommended via `uv`) injection, `PAGER=cat`, `grep`/`diff` exit-1 sanitization, 2KB output compaction (`39.69%` output volume / `21.31%` context saved), loop breaking, and completion fences live in code hooks; **Codex v2** (`GLOBAL_AGENTS.md` / `AGENTS.md`) governs cognitive discipline via **8** core invariants (`PSL-INV-001`–`008`) plus the on-demand `PSL-RE-001` cleanroom RE pack.
- **3-Tier Coexistence**: Layer 3 Workspace Local (`.agents/`) > Layer 2 User Environment (`~/.gemini/config/`, `~/.gemini/antigravity/`) > Layer 1 Global Plugin (`~/.gemini/config/plugins/agyis-harness/`).
- **Product vs. Project Bifurcation (`ADR-014`)**: Distributable `harness/` never imports from or bundles `pipeline/`, `data/`, `tests/`, or `docs/` (`agyis audit aff`).
- **Hermetic State & Single-Source Hygiene**: Hook state persists under `/tmp/agyis_harness_state_{uid}` (`AGYIS_HARNESS_STATE_DIR` / `PSL_HARNESS_STATE_DIR` override); `.agents/skills/` mirrors `../../harness/skills/` via symlinks (`~4,500` tokens/turn saved), and **`0` custom `.md` agents** are shipped (`9` built-in role-pinned playbooks in `specialist-roles` backed by `role_pinning.py`/`drift_guards.py`, eliminating `.agents/agents/*.md` sync drift, `v2.34+`–`v2.38+` tool-ceiling churn, and context bloat).

---

## 2. Active Attention-Horizon & Guardrail Constants (`ADR-033`, `ADR-035`)

Dynamically scaled across **`256k`**, **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`) `512k`**, and **`1M`** context windows (`70%` amber / `90%` red, window-scaled soft checkpoint step horizon `256k -> 80`, `512k -> 160`, `1M -> 320` via `get_scaled_step_horizon()`) and executed by `token_proximity_guard.py` + `pre_invocation_hook.py` (emitting `v2.34.0+` nested `systemMessage` payloads):

| Zone | Scaled Token Runway / Checkpoint Step Horizon | Runtime Behavior |
| :--- | :--- | :--- |
| **Healthy** | `<70%` scaled window (`<358k` on `512k`, `<180k` on `256k`) and `<80`/`160`/`320` window-scaled checkpoint steps | Nominal execution; zero warning overhead |
| **Amber Warning** | `70%–89.9%` scaled window (`358k–460k` on `512k`) or `>=80`/`160`/`320` window-scaled active-checkpoint steps | Single-shot ANSI warning / non-blocking `systemMessage` checkpoint horizon advisory |
| **Red Alert / Compaction** | `>=90%` scaled window (`>=460k` on `512k`, `>=230k` on `256k`) | De-spammed `systemMessage` compaction directive, CID-scoped `.agents/artifacts/checkpoints/<conv_id>.md` succession (`agyis checkpoint`), milestone ledger handoff |

---

## 3. Completed Baseline (`v2.0.0-rc1` — Self-Upgrade, `2.39.0` Parity, Hook/Telemetry Fixes & AFF Ratchet `59 -> 50`)

Phases 0.5 through **`v1.0.0` GA** and the **`v1.1.x`–`v1.2.10` Uplift** (`Horizon 0` empirical ground truth & `3,856`-session Gate 0 corpus, `Horizon 1` core foundation, `v1.0.0-rc11` bug bash & modular ConnectRPC HUD, **29/29** Antigravity `v2.34.0+` / `agy v1.5.15` / `IDE v2.8.0` / `rea@6.9.0` compatibility fixes across `rc12`–`rc13`, continuous CI & wheel release publishing in `rc14`, **PSL Invariant Codex v2** `PSL-INV-001`–`008` + `PSL-RE-001` in `v1.0.0` GA, `v1.1.0`–`v1.1.1` `v2.35.2` `exa.hooks_pb` wire compatibility, SQLite lineage role pinning, Option-B checkpoint HUD / `:40624` playback parity, Orbital Aegis Light/Dark `2.5D` 5-route site, `/pause` + `/resume` skills, unified `agyis release`, `v1.1.2` CPython `3.14` uplift & non-mutating `.agyis/test_manifest.json` onboarding, `v1.2.0` `/crosstalk` native succession & `harness/ux/` widgets/pills, `v1.2.1` zero-custom-agent built-in role-pinned `specialist-roles` playbooks & Hero Advisory `#126`, `v1.2.2` native `/onboard` skill + `onboard_report.py` privacy-shielded issue reporting + Wave 2 `agyis status --widget` + `agyis project ensure --update` + `v2.36.0` HUD, `v1.2.3` Onboard & Maintenance Parity Lock, `v1.2.4` Hook Determinism, Subagent Role Pinning, Post-Compaction & Stop-Hook Fidelity, `v1.2.5` Backlog Sweep & Horizon 2 Convergence, `v1.2.6` Cleanup & Streamlining Foundation, `v1.2.7` RE-Ops Safety, Warm Daemon & Classifier Hotfix covering Issues `#152` and `#153`, `v1.2.8` Optional Cua Driver Desktop QA Integration, `v1.2.9` Wayland-First Cua Driver MCP Defaults, and `v1.2.10` Issue `#156` Diff-Aware Micro-Mutation Scoping & Stratified Sampling) are complete:
- **Verified Surface**: **32** logical CLI subcommands (`32` CLI subparsers including `upgrade`, `summarize`, `crosstalk`, `project`, `release` & `router`), **37** modular skills (including `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, `resume`, and `computer-use-ops` alongside `graceful-parking` and `powerloss-resume`; `>100` L ToC, `<24,576` B cap), **0** shipped custom `.md` agents / **9** skill-backed built-in role-pinned playbooks (`19` canonical tools `<=20` ceiling), **7** `hooks.json` blocks (**8** `doctor` hook checks), **4** cleanroom RE specifications (including the `v2.34.0`–`v2.39.0` drift inventory), **7** official specs, and **4** human runbooks.
- **Verified Quality Gate**: **2,943** hermetic tests (`158` `tests/test_*.py` + `4` `tests/e2e/test_*.py` modules = `162` total), **AFF** architectural fitness gate (`agyis audit aff`, `PSL-INV-008`), **4** cleanroom RE specifications (`agyis verify --spec`), SSOT parity audit (`agyis audit sync-check`), continuous CI (`.github/workflows/ci.yml`), and zero live `config.json` mutation.
- **Release History**: [`CHANGELOG.md`](CHANGELOG.md)
- **Full Historical Ledger (Phases 1–35)**: [`0069329:docs/archive/ledger/project-ledger-rc10-historical.md`](docs/archive/README.md#ledger)
- **Active Post-RC10 Summary & ADRs**: [`docs/taxonomy/project-ledger.md`](docs/taxonomy/project-ledger.md) · [`docs/adr/README.md`](docs/adr/README.md) (`ADR-001`–`ADR-035`)

---

## 4. Post-`v2.0.0-rc1` Horizon 2 Priorities

| Priority Track | Scope & Target Deliverables | Acceptance Gate |
| :--- | :--- | :--- |
| **1. `ADR-029` Spatial Terminal Multiplexing** *(Deferred)* | Implement Confluence-mode spatial terminal multiplexing and out-of-band GitHub Discussion coordination (`swarm-council`) per [`docs/adr/README.md`](docs/adr/README.md). | Hermetic router/swarm tests + ADR status promoted from `Deferred` to `Accepted`. |
| **2. Cross-Node Swarm & Publication** | Remote worker telemetry routing and verification across multi-node SSH fleets (`worker-a`, `worker-b`, `worker-c`), decoupled worker visual cockpits, and multi-node telemetry sync (`kuasha420/agyis-harness`). | `agyis sync` / `agyis remote triage` verified across worker nodes; strict plugin validation clean. |
| **3. RE & Audit Hardening** | Sustain cleanroom `docs/specs/` verification (`4` cleanroom RE specifications; verified via `agyis verify --spec`), pre-analyzed Ghidra cache ergonomics (`PSL-RE-001`), `100.0/100` AFF fitness (`PSL-INV-008`), SSOT parity (`agyis audit sync-check`), and Gate 2 certification (`agyis audit certify` / `verdict`). | `agyis verify --spec`, `agyis agents validate --json`, `agyis audit aff`, and `agyis audit sync-check` pass with exit `0`. |

---

## 5. Locked Release & Horizon 3 Roadmap (`v2.0.0-rc0` -> `v2.0.0-rc1` -> `v2.0.0-rc2` -> `v2.0.0-rc3 / GA`)

| Release / Track | Locked Scope & Target Deliverables | Gate / Verification Target |
| :--- | :--- | :--- |
| **`v2.0.0-rc0` (Completed)** | **v2.0 Architecture Cut (`Stage 1–3`)**: AFF v2 one-way complexity ratchet (`LOC <= 200`, `CC <= 50` via `.agyis/aff_baseline.json` & `--strict-no-baseline`), zero-shim cohesive packages (`harness/release/`, `harness/crosstalk/`, `harness/test_smells/`, `harness/trajectory/compaction_checkpoint.py`, `harness/harmonize/workspace.py`, `harness/subagents/tool_registry.py`), strict ADR-014 `agyis audit` separation, `agyis-*` hook block IDs & `AGYIS_*` brand cut, Stage 3A removal of dropped aliases (`psl`, `agyis ladder`, `changelogs`, `--experimental-rea`), and `31` logical CLI subcommands across `2,895` tests (`158` modules). | `agyis release check --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --tests`, `agyis verify --spec`, `agyis verify --anti-synthetic`, `agyis rules --lint`, full suite (`2,895` tests / `158` modules) exit `0`. |
| **`v2.0.0-rc1` (Active)** | **Self-Upgrade, `2.39.0` Parity, Hook/Telemetry Fixes & AFF Ratchet (`59 -> 50`)**: `agyis upgrade` (`--check`, `--channel`, `--version`, `--plugins`, `--dry-run`, `--no-restart`, `--json`) + `SHA256SUMS.txt` release verification & `agyis doctor --heal` legacy `~/.config/psl` / `psl-*` shim migration; Antigravity `2.39.0` parity (`plan.json` `"tasks"`/`"threads"`, `LAZY_MCP_TOOLS`, `BUILTIN_SUBAGENT_TYPES` incl. `image-generator`, `client_surface='ide'` plan-mode lock exemption); Gate 2 commit-binding & clean-tree reconciliation, root `ROLE_FORENSIC_AUDITOR` hijack guard, quote-aware shell/commit detection, compactor line-snapping & `8KB` diff threshold, telemetry extractor v2 (credential false-positive fix, collaborative vs corrective HITL, paginated/multi-hunk loop separation), ambient `*.d.ts`/`MERGE_HEAD` mutation exclusions, SSOT docs/site parity (`32` CLI subcommands), and AFF baseline ratchet (`59 -> 50`). | `agyis release check --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --json` (`100.0/100`, `50` baseline entries), `agyis verify --spec`, `agyis verify --anti-synthetic`, `agyis rules --lint`, full suite (`2,943` tests / `162` modules) exit `0`. |
| **`v2.0.0-rc2` (Planned)** | **Mutation & Telemetry Depth**: Cross-worktree verification concurrency polish, multi-device telemetry sync resilience, and expanded diff-aware mutation language coverage. | `agyis audit aff --strict-no-baseline` progress, `agyis audit sync-check --include-site`, full suite exit `0`. |
| **`v2.0.0-rc3 / GA` (Planned)** | **Final GA Stabilization & Doc Consolidation**: Consolidate `docs/runbooks/repo-onboarding.md` and `subagent-ladder` / `subagent-router` naming parity, finalize AFF baseline burn-down, and tag `v2.0.0` GA. | `agyis release check --include-site`, `agyis audit sync-check --include-site`, `agyis audit certify`, full suite exit `0`. |
| **Horizon 3 (`v2.1.0+`, Locked Research)** | **Issue `#91`** + `mcp-app-development` SEP-1865 `aux_pane`/`global` Cockpit App; `swarm_board` `remote_board.json` cross-node view; `google-antigravity-sdk` `LiteRTAgentConfig` Gemma 4 `26B` local scorer; `automation` cron templates; `PostInvocation` `force_continue` + `.toml` policy portability; `ADR-029` Spatial Multiplexing. | Approved ADR/spec promotion & hermetic contract tests prior to implementation. |
