<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# 🗺️ Agyis Harness: Master Product Vision, Contracts & Roadmap
**Project**: Agyis Harness for Google Antigravity™ (`agyis-harness`)  
**Publisher**: Purrfect Software Limited (PSL)  
**License**: Apache-2.0  
**Repository**: `kuasha420/agyis-harness`  
**Last Updated**: 2026-12-17 (`v2.0.0`) — `develop @ b66d604`  

---

## 1. Product Vision & Core Architectural Contracts

`agyis-harness` is a dual-purpose runtime built strictly on official **Google Antigravity™** surfaces (`plugin.json`, lifecycle hooks, MCP, rules):
1. **The Empirical Laboratory** (`pipeline/`, `data/telemetry.db`, [`empirical-baselines.md`](docs/taxonomy/empirical-baselines.md)): Automated telemetry mining and statistical ground truth across production trajectories.
2. **The Reference Extension Harness** (`harness/`): Zero-dependency standard-library runtime enforcing deterministic protections rather than relying on prompt rules alone.

### Non-Negotiable Contracts
- **Code Enforces, Prompts Guide Cognition**: Runtime PATH/Python `>=3.12` (`3.14` recommended via `uv`) injection, `PAGER=cat`, `grep`/`diff` exit-1 sanitization, 2KB output compaction (`39.69%` output volume / `21.31%` context saved), loop breaking, and completion fences live in code hooks; **Codex v2** (`GLOBAL_AGENTS.md` / `AGENTS.md`) governs cognitive discipline via **8** core invariants (`PSL-INV-001`–`008`) plus the on-demand `PSL-RE-001` cleanroom RE pack.
- **3-Tier Coexistence**: Layer 3 Workspace Local (`.agents/`) > Layer 2 User Environment (`~/.gemini/config/`, `~/.gemini/antigravity/`) > Layer 1 Global Plugin (`~/.gemini/config/plugins/agyis-harness/`).
- **Product vs. Project Bifurcation (`ADR-014`)**: Distributable `harness/` never imports from or bundles `pipeline/`, `data/`, `tests/`, or `docs/` (`agyis audit aff`).
- **Hermetic State & Single-Source Hygiene**: Hook state persists under `/tmp/agyis_harness_state_{uid}` (`AGYIS_HARNESS_STATE_DIR` override); `.agents/skills/` mirrors `../../harness/skills/` via symlinks (`~4,500` tokens/turn saved), and **`0` custom `.md` agents** are shipped (`9` built-in role-pinned playbooks in `specialist-roles` backed by `role_pinning.py`/`drift_guards.py`, eliminating `.agents/agents/*.md` sync drift, `v2.34+`–`v2.38+` tool-ceiling churn, and context bloat).

---

## 2. Active Attention-Horizon & Guardrail Constants (`ADR-033`, `ADR-035`)

Dynamically scaled across **`256k`**, **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`) `512k`**, and **`1M`** context windows (`70%` amber / `90%` red, window-scaled soft checkpoint step horizon `256k -> 80`, `512k -> 160`, `1M -> 320` via `get_scaled_step_horizon()`) and executed by `token_proximity_guard.py` + `pre_invocation_hook.py` (emitting `v2.34.0+` nested `systemMessage` payloads):

| Zone | Scaled Token Runway / Checkpoint Step Horizon | Runtime Behavior |
| :--- | :--- | :--- |
| **Healthy** | `<70%` scaled window (`<358k` on `512k`, `<180k` on `256k`) and `<80`/`160`/`320` window-scaled checkpoint steps | Nominal execution; zero warning overhead |
| **Amber Warning** | `70%–89.9%` scaled window (`358k–460k` on `512k`) or `>=80`/`160`/`320` window-scaled active-checkpoint steps | Single-shot ANSI warning / non-blocking `systemMessage` checkpoint horizon advisory |
| **Red Alert / Compaction** | `>=90%` scaled window (`>=460k` on `512k`, `>=230k` on `256k`) | De-spammed `systemMessage` compaction directive, CID-scoped `.agents/artifacts/checkpoints/<conv_id>.md` succession (`agyis checkpoint`), milestone ledger handoff |

---

## 3. Completed Baseline (`v2.0.0` — General Availability Release)

Phases 0.5 through **`v1.0.0` GA**, **`v1.1.x`–`v1.2.13`**, **`v2.0.0-rc0`–`rc4`**, and **`v2.0.0` GA** are complete:
- **Verified Surface**: **30** logical CLI subcommands (`30` CLI subparsers including `flags`, `upgrade`, `summarize`, `crosstalk`, `project`, and unified `release`), **34** modular skills (including `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, `resume`, and `computer-use-ops`; `<=130` L, `>100` L ToC, `<24,576` B cap, `agentskills.io` v1.0 frontmatter), **0** shipped custom `.md` agents / **9** skill-backed built-in role-pinned playbooks (`19` canonical tools `<=20` ceiling), **7** `hooks.json` blocks (**8** `doctor` hook checks), `mcpServers: 1` (`agyis gui --mcp`), Antigravity `v2.41.2` (`v2.34+` compat) / `agy 1.5.32` / `IDE v2.10.0` parity, **4** cleanroom RE specifications (including the `v2.34.0`–`v2.40.0` drift inventory), **7** official specs, and **4** human runbooks.
- **Verified Quality Gate**: **3,069** hermetic tests (`176` recursive `tests/<domain>/test_*.py` modules), **AFF** architectural fitness gate (`agyis audit aff --strict-no-baseline`, `100.0/100`, `0` baseline entries, `PSL-INV-008`), `agyis verify --anti-synthetic` (`0` warnings, `0` hard rejections), **4** cleanroom RE specifications (`agyis verify --spec`), SSOT parity audit (`agyis audit sync-check`), continuous CI (`.github/workflows/ci.yml`), and zero live `config.json` mutation.
- **Release History**: [`CHANGELOG.md`](CHANGELOG.md)
- **Full Historical Ledger (Phases 1–35)**: [`0069329:docs/archive/ledger/project-ledger-rc10-historical.md`](docs/archive/README.md#ledger)
- **Active Post-RC10 Summary & ADRs**: [`docs/taxonomy/project-ledger.md`](docs/taxonomy/project-ledger.md) · [`docs/adr/README.md`](docs/adr/README.md) (`ADR-001`–`ADR-035`)

---

## 4. Post-`v2.0.0` Horizon 2 Priorities

| Priority Track | Scope & Target Deliverables | Acceptance Gate |
| :--- | :--- | :--- |
| **1. `ADR-029` Spatial Terminal Multiplexing** *(Deferred)* | Implement Confluence-mode spatial terminal multiplexing and out-of-band GitHub Discussion coordination (`swarm-council`) per [`docs/adr/README.md`](docs/adr/README.md). | Hermetic router/swarm tests + ADR status promoted from `Deferred` to `Accepted`. |
| **2. Cross-Node Swarm & Publication** | Remote worker telemetry routing and verification across multi-node SSH fleets (`worker-a`, `worker-b`, `worker-c`), decoupled worker visual cockpits, and multi-node telemetry sync (`kuasha420/agyis-harness`). | `agyis sync` / `agyis remote triage` verified across worker nodes; strict plugin validation clean. |
| **3. RE & Audit Hardening** | Sustain cleanroom `docs/specs/` verification (`4` cleanroom RE specifications; verified via `agyis verify --spec`), pre-analyzed Ghidra cache ergonomics (`PSL-RE-001`), `100.0/100` AFF fitness (`PSL-INV-008`), SSOT parity (`agyis audit sync-check`), and Gate 2 certification (`agyis audit certify` / `verdict`). | `agyis verify --spec`, `agyis agents validate --json`, `agyis audit aff`, and `agyis audit sync-check` pass with exit `0`. |

---

## 5. Locked Release & Horizon 3 Roadmap (`v2.0.0-rc0`–`rc4` -> `v2.0.0` GA -> Horizon 3 `v2.1.0+`)

| Release / Track | Locked Scope & Target Deliverables | Gate / Verification Target |
| :--- | :--- | :--- |
| **`v2.0.0-rc0` (Completed)** | **v2.0 Architecture Cut (`Stage 1–3`)**: AFF v2 one-way complexity ratchet (`LOC <= 200`, `CC <= 50` via `.agyis/aff_baseline.json` & `--strict-no-baseline`), zero-shim cohesive packages (`harness/release/`, `harness/crosstalk/`, `harness/test_smells/`, `harness/trajectory/compaction_checkpoint.py`, `harness/harmonize/workspace.py`, `harness/subagents/tool_registry.py`), strict ADR-014 `agyis audit` separation, `agyis-*` hook block IDs & `AGYIS_*` brand cut, Stage 3A removal of dropped aliases (`psl`, `agyis ladder`, `changelogs`, `--experimental-rea`), and `31` logical CLI subcommands across `2,895` tests (`158` modules). | `agyis release check --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --tests`, `agyis verify --spec`, `agyis verify --anti-synthetic`, `agyis rules --lint`, full suite (`2,895` tests / `158` modules) exit `0`. |
| **`v2.0.0-rc1` (Completed)** | **Self-Upgrade, `2.39.0` Parity, Hook/Telemetry Fixes & AFF Ratchet (`59 -> 50`)**: `agyis upgrade` (`--check`, `--channel`, `--version`, `--plugins`, `--dry-run`, `--no-restart`, `--json`) + `SHA256SUMS.txt` release verification & `agyis doctor --heal` legacy `~/.config/psl` / `psl-*` shim migration; Antigravity `2.39.0` parity (`plan.json` `"tasks"`/`"threads"`, `LAZY_MCP_TOOLS`, `BUILTIN_SUBAGENT_TYPES` incl. `image-generator`, `client_surface='ide'` plan-mode lock exemption); Gate 2 commit-binding & clean-tree reconciliation, root `ROLE_FORENSIC_AUDITOR` hijack guard, quote-aware shell/commit detection, compactor line-snapping & `8KB` diff threshold, telemetry extractor v2 (credential false-positive fix, collaborative vs corrective HITL, paginated/multi-hunk loop separation), ambient `*.d.ts`/`MERGE_HEAD` mutation exclusions, SSOT docs/site parity (`32` CLI subcommands), and AFF baseline ratchet (`59 -> 50`). | `agyis release check --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --json` (`100.0/100`, `50` baseline entries), `agyis verify --spec`, `agyis verify --anti-synthetic`, `agyis rules --lint`, full suite (`2,943` tests / `162` modules) exit `0`. |
| **`v2.0.0-rc2` (Completed)** | **Audit Pipeline v2, MCP App HUD, `2.40.0` Parity, Upgrade Rollback & Stage 4A–C Ratchet (`50 -> 19`)**: Audit Pipeline v2 & Gemini 4 lineage/telemetry (`8cb724f`); dual-mode CDP + Antigravity `2.40.0` stdio MCP App HUD `agyis gui --mcp` (`5cab835`, `mcpServers: 1`); `2.40.0` / `agy 1.5.30` hook `overwrite` & `ConversationService` HTTP+JSON (`ad36c91`); passive `24h` update notifier + opt-in `agyis-upgrade.timer` + `--rollback` + `install --symlink --source-dir` (`a62c648`); Stage 4A–C recursive `tests/<domain>/test_*.py` + anti-synthetic `93 -> 11` (`131a652`, `21972ef`); AFF baseline ratchet `50 -> 19` (`8d0cffa`, `3ffea2e`, `e36ca40`, `a92a350`). | `agyis release check --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff` (`100.0/100`, `19` baseline entries), `agyis verify --spec`, `agyis verify --anti-synthetic` (`11` warnings), `agyis rules --lint`, full suite (`2,974` tests / `165` modules) exit `0`. |
| **`v2.0.0-rc3` (Completed)** | **Spotless GA Gate, Stage 4D, Feature Flags & External Audit Hardening (`250850c..fcbecb8`)**: **Issue `#171`** (`250850c`: fleet token-ROI audit & Cache-TTL routing); **Issue `#172`** (`ae5a57d`: Generative UI `brain/*.html` & `$HOME` stop-hook exemptions); **Stage 4D** (`4e5350e`, `68c6420`, `9685139`, `ade7029`: `-65.3%` rules diet, `37 -> 34` skills `<=130L` with `agentskills.io` v1.0 metadata, `12` `psl-* -> agyis-*` renames, `harness/agents/` shim retirement, CLI `32 -> 29`, `#137` cleanup); `agyis-sync.service` `HOME` pin (`5da7a78`); **Issue `#162`** (`b550bd6`: `agyis checkpoint prep` + `.wakeup_<cid>.json`); **Feature Flags** (`8d0e626`: leaf `feature_flags.py`, `agyis flags`, `30` CLI cmds, `agyis doctor` audit); **Waves 4A–4C** (`#173`, `f30e23f`, `d5b8a1c`, `5ed3ccc`: `parent_conversation_id` 2-cycle fix `16 -> 0`, AFF `19 -> 0` `--strict-no-baseline` `100.0/100`, anti-synthetic `11 -> 0`); **Wave 4D** (`#175`, `#176`, `fcbecb8`: manifest/TS `agyis audit certify`/`aff` & `agyis crosstalk handoff --reset-custody`). | `uv lock --check`, `agyis release check --version v2.0.0-rc3 --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --strict-no-baseline --tests --json` (`100.0/100`, `0` baseline), `agyis verify --anti-synthetic` (`0` hard rejections, `0` warnings), `agyis verify --spec`, `agyis rules --lint`, `agy plugin validate --strict --json` (`0` findings), full suite (`3,059` tests / `176` modules) exit `0`. |
| **`v2.0.0-rc4` (Completed)** | **CI-Deterministic Replay Fix & Clean Pre-Release Verification Cut (`236bc41`+)**: Fixed CI-only `test_historical_fstring_failures_replay` assertion in `tests/hooks/test_command_safety.py` for `cid == "default"` (`<state_dir>/scratch/default/exec_<hash>.py`), verified extracted scratch scripts on disk, added explicit `default`-CID + hermetic `HOME` coverage, and cut clean `v2.0.0-rc4` release artifacts atop `v2.0.0-rc3`. | `uv lock --check`, `agyis release check --version v2.0.0-rc4 --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --strict-no-baseline --tests --json` (`100.0/100`, `0` baseline), `agyis verify --anti-synthetic` (`0` hard rejections, `0` warnings), `agyis verify --spec`, `agyis rules --lint`, `agy plugin validate --strict --json` (`0` findings), full suite (`3,059` tests / `176` modules) exit `0`. |
| **`v2.0.0` GA (Completed — Current)** | **General Availability Release (`b66d604`+)**: `interactive_cockpit_mcp` GA channel gate (`OFF` on `stable` / `ON` on `rc` & `dev`) + `/v2/` Pages redirect (Wave 5A); `4,815`-session Orbital Aegis `v2.0` website & `Field Notes` `/blog/` (4 dispatches, Obsidian/Porcelain dual polarity, Clear-View Hero HUD, Project Immortal RE, Orbital Cursor ring; Waves 5B, 5D–5L); human-first `README.md` / `docs/` revamp (Wave 5C); Antigravity `v2.41.2` (`agy 1.5.32`) CDP `setproctitle`/`sidecar_sdk` detection, same-origin HTTP LS & `:40624` `hud_stream.js` `baseUrl` isolation, cyclic `parent_id` guard, `PLANNER_RESPONSE` (`step_type=15`) `checkpoint_invocations` horizon, `0`-token UI-only notices, and `swarm_members.py` `members.json` `>4h`/`stopped` liveness. | `uv lock --check`, `agyis release check --version v2.0.0 --include-site`, `agyis audit sync-check --include-site`, `agyis audit aff --strict-no-baseline --tests` (`100.0/100`, `264` Py / `20` JS, `0` baseline), `agyis verify --anti-synthetic` (`0` hard rejections, `0` warnings), `agyis verify --spec`, `agyis rules --lint`, `agy plugin validate --strict --json` (`0` findings), full suite (`3,069` tests / `176` modules) exit `0`. |
| **Horizon 3 (`v2.1.0+`, Next — Locked Research)** | **Issue `#174`** (Wave 2 Portfolio Onboarding Rollout post-`v2.0.0` GA, split from `#137`); **Issue `#132`** (Watchtower v2 observatory & interactive Cockpit App controls building on `rc2`'s `agyis gui --mcp` HUD — RC-gated via `watchtower_v2` / `interactive_cockpit_mcp`); **Issue `#91`** (Teamwork Task Graphs & Boost Tournament Adapter building on `rc2`'s `swarm_pane` `plan.json`/`channels` — gated via `swarm_task_graphs`); **Issue `#133`** (Cross-Node Swarm Board, Mesh Telemetry Sync & Gemma 4 `26B` Local Scorer — synergy with `agyis-labs/opencode-connector` `audit.v2` JSONL & `opencode-zero` once mature, RC-gated via `opencode_audit_v2_ingestor`); **Issue `#134`** (Automation Cron Templates, `PostInvocation` `force_continue`, TOML Policy — gated via `cron_policy_automation`); **Issue `#135`** (`ADR-029` Spatial Terminal Multiplexing & Swarm Council); **Issue `#166`** (`NO-GO (blocked-upstream)` — empirical custom `.md` agent definition check blocked upstream). | Approved ADR/spec promotion & hermetic contract tests prior to implementation. |

---

## 6. Ecosystem Contracts Watchlist (`agyis-labs/*`)
Pure monitoring / contract-only boundary for `v2.0.0` GA (untouched by `agyis onboard`; opt-in `pipeline/` JSONL ingestor deferred to `v2.1.0` `#133`):

| Repository | Tracked Contracts & Signals | `v2.0.0` GA Boundary |
| :--- | :--- | :--- |
| **`agyis-labs/opencode-connector`** | `[CROSSTALK-V1]`, `audit.v2` JSONL, Phase 3 `steer`/`mcp` | Monitor only; opt-in `pipeline/` JSONL ingestor deferred to `v2.1.0` (`#133`) |
| **`agyis-labs/opencode-zero`** | `v0.1.0`, `$0` catalog & failover routing | Monitor only; post-GA mesh/failover synergy once mature (`#133`) |
| **`agyis-labs/skills`** | `agentskills.io` v1.0 frontmatter spec, `do-the-git-thing` | Spec reference for Stage 4D frontmatter; untouched by `agyis onboard` |
| **Boundary Invariant** | Zero `harness/` coupling (`ADR-014`) | Contract-only watchlist; no `agyis onboard` or runtime dependency changes |
