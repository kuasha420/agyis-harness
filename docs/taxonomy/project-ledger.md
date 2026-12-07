<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness Project Ledger (`v1.2.11` — Compacted)

> **Archive (`0069329`)**: [`project-ledger-rc10-historical.md`](../archive/README.md#ledger) · **Baselines**: [`empirical-baselines.md`](empirical-baselines.md) · **ADRs (`001–035`)**: [`docs/adr/README.md`](../adr/README.md)

## 1. Current Release Baseline (`v1.2.11` — 2026-12-07)
- **Backlog Sweep & Horizon 2 Convergence (`v1.2.5`)**: Ranged streaming `/summarize` (`checkpoint_summarizer.py`, `agyis summarize`), Wave 3 UX polish across `16/16` skills + `doctor`/`telemetry.js` fixes, **Issue `#88`** (`verify --anti-synthetic`, `audit aff --tests`, `SM006` Assertion Evasion, `SM002` masking), HUD/hook/test decompositions (`hud_deck.js`/`hud_inspector.js`, `test_gui_*.py` 5-suite split), `.turbo/cache/` purge & fail-closed `--refresh --verify` rollback atop `v1.2.4` Hook Determinism and **`0` custom `.md` agents** / **`9` `1x` role playbooks**.
- **Verification**: **2,881 hermetic tests** across `151` `tests/test_*.py` + `4` `tests/e2e/test_*.py` modules (`155` total, `python3 -m harness.cli test`), **4** cleanroom specs (`agyis verify --spec`), `agyis verify --anti-synthetic`, `agyis audit sync-check` (`PASS`), and `agyis audit aff` (`100.0/100`, `PSL-INV-008`).
- **Surface Inventory**: **32** logical CLI commands (`33` parser entries incl. `summarize`, `crosstalk`, `project`, `release` & `changelogs` alias; `router` & `ladder` separate), **37** modular skills (incl. `summarize`, `onboard`, `specialist-roles`, `crosstalk`, `pause`, `resume` & `computer-use-ops`; `>100` L ToC, `<24,576` B cap), **0** shipped custom `.md` agents / **9** `1x`-quota role playbooks, **7** `hooks.json` blocks (**8** runner checks), **7** official specs, **4** runbooks.
- **Platform Targets**: Antigravity Desktop `v2.34.0+` (`v2.36.0` `conversation-view` selector parity), `agy v1.5.15`, `IDE v2.8.0`, `rea@6.9.0` (`255` MCP tools), CPython `>=3.12` (`3.14` recommended via `uv`), **Gemini 4** (`gemini-4-neon`, `gemini-4-hydrogen`, `512k`/`1M` scaled runway, `70%`/`90%`, scaled step horizon `80`/`160`/`320`).
- **Single-Source & Onboarding Hygiene**: `.agents/skills/` symlinks to `../../harness/skills/` (`~4,500` tok/turn saved; `0` `.agents/agents/*.md` files shipped); slim Prettier-clean `AGENTS.md` injection (`v1.0.x` post-fence strip), non-mutating `.agyis/test_manifest.json` generation, `agyis project {list,ensure --update}`, `engines`/`packageManager` preflight; hook state defaults to `/tmp/agyis_harness_state_{uid}` (`AGYIS_HARNESS_STATE_DIR`).

## 2. Compacted Milestone Chronology (Phases 1–37 -> `v1.2.6`)

| Release / Era | Date | Milestone Inflection Summary | Test Baseline |
| :--- | :---: | :--- | :---: |
| **Phases 1–35 (`rc0–rc10`)** | 2026-10-02–11-10 | Telemetry SSOT, hooks (`command-safety`, `anti-loop`, `compactor`, `anti-drift`, `token-proximity`, `pre-invocation`, `completion-fence`), 28-cmd CLI, 30 skills, 8 agents, `ADR-001`–`034`, symlink gate | `1,981` tests |
| **`v1.0.0-rc11` (Ph 36–37)** | 2026-11-15 | Modular ConnectRPC 60 FPS HUD, polyglot `onboard` (#106), 57 bug-bash fixes (`DEF-BB-001..057`), Knot Mesh decoupling (`gh:kuasha420/knot-mesh`), `ADR-035` | `2,356` tests |
| **`v1.0.0-rc12`–`rc14`** | 2026-11-22–23 | **29/29** `v2.34.0` / Gemini 4 / `rea@6.9.0` / ELF RE compat fixes (Epic `#118`), `overwriteResult`, `systemMessage`, Q5 shell guard, `ci.yml` + `uv.lock` wheel releases | `2,486` tests |
| **`v1.0.0` (GA Launch)** | 2026-11-25 | **Codex v2** (`PSL-INV-001`–`008` + `PSL-RE-001`), `<=20` `v2.34+` tools, `agy 1.5.15`, security/runtime hardening (`gui`, `re`, `telemetry`, `aff`, `cli`), full doc reconciliation | `2,441` tests |
| **`v1.1.0`–`v1.2.2`** | 2026-11-27–29 | Waves 1.1–2.6, `/crosstalk`, `0` custom `.md` agents (`#126`), native `/onboard` + `onboard_report.py`, `status --widget`, `project ensure --update`, `2.36.0` HUD | `2,768` tests (`138` modules) |
| **`v1.2.3`** | 2026-12-01 | **Onboard & Maintenance Parity Lock**: `readiness_checks.py`, pnpm v10/Turbo/Cargo/Python parity, `--refresh`/`--maintenance`, `--last-failure-trace`, `HEAD`/`--base-branch`, workspace `rules --lint`, AFF split | `2,783` tests (`140` modules) |
| **`v1.2.4`** | 2026-12-01 | **Hook Determinism, Subagent Role Pinning, Post-Compaction & Stop-Hook Fidelity**: `role_state_store.py`, `session_start_hook.py`, `compaction_advisory.py`, `crosstalk_baton.py`, native compaction stripping, transcript-reconciled `fence_tasks.py`/`fence_gates.py` | `2,803` tests (`141` modules) |
| **`v1.2.5`** | 2026-12-01 | **Backlog Sweep & Horizon 2 Convergence**: `/summarize`, Wave 3 UX (`16/16` skills), **Issue `#88`** (`verify --anti-synthetic`, `audit aff --tests`, `SM006`), HUD/hook/`test_gui.py` splits, `.turbo/cache/` & fail-closed `--refresh --verify` rollback | `2,848` tests (`150` modules) |
| **`v1.2.6`** | 2026-12-02 | **Cleanup & Streamlining Foundation**: Stage 1 truthfulness/IP scrub/dead-weight purge & skill purity, Stage 2 shared `harness/utils/` & `server/` hardening, Stage 5 `sync_check_site.py` SSOT + `_verify.yml` (`3.12`/`3.14`) CI unification | `2,831` tests (`150` modules: `146` + `4`) |
| **`v1.2.7`** | 2026-12-06 | **RE-Ops Safety, Warm Daemon & Classifier Hotfix (#152, #153)**: External/symlinked dirtyroom root & `workspace_dir` forwarding, warm daemon JSON-RPC ID matching + `decompile`/`priming` routing, `agyis re scan`, fail-closed `drift_guards.py` redirect expansion, `PSL-RE-001` post-compaction reminder, `safety_classifier.py`, `>=2` retry streak warnings, neutral Turn-0 prompts | `2,844` tests (`152` modules: `148` + `4`) |
| **`v1.2.8`** | 2026-12-06 | **Optional Cua Driver Desktop QA Integration**: `tool_checks_cua.py` (`agyis doctor --cua`/`--computer-use` + `--heal`, 4-surface `mcp_config.json`, OS display checks), surgical CUA MCP guards (`mcp_normalizer.py`, `anti_loop_hook.py`), `computer-use-ops` skill (`37` total), `auditor.md`/`builder.md`/`display-ops` updates, Antigravity `2.38.0-1` / `agy 1.5.25` compat checkpoint | `2,855` tests (`153` modules: `149` + `4`) |
| **`v1.2.9`** | 2026-12-06 | **Wayland-First Cua Driver MCP Defaults**: `CUA_DRIVER_RS_ENABLE_WAYLAND=1` auto-injected on Linux Wayland (`configure_cua_mcp_server`, `agyis doctor --cua --heal`) with `"0"` opt-out preservation, `is_wayland_environment()`, `get_cua_mcp_wayland_setting()`, Wayland diagnostic warnings, and `computer-use-ops` KWin/AT-SPI guidance | `2,858` tests (`153` modules: `149` + `4`) |
| **`v1.2.10`** | 2026-12-07 | **Diff-Aware Micro-Mutation Scoping & Stratified Sampling (Issue `#156`)**: `cli_flags.py` & `sampling.py` (`stratified_sample_mutants`), `--staged`, `--working-tree`, `--files`, `--max-mutants`, `--sample`, `--strict-cap`, and `--dry-run` on `agyis test --mutation`, plus fence/evasion/spec parity | `2,866` tests (`154` modules: `150` + `4`) |
| **`v1.2.11` (Current)** | 2026-12-07 | **Nested Sub-Package Discovery & Auto-Scaling Mutation Timeouts (Issues `#159`, `#160`)**: `discovery_subpkg.py` nested Node `cwd`/package-manager/multi-package chaining, `vitest --run` & `--dir`/`--cwd` fence support, Python `src/<pkg>/<subpkg>` resolution, `--timeout`/`AGYIS_MUTATION_TIMEOUT` & `max(10s, 3x baseline)` auto-scaling | `2,881` tests (`155` modules: `151` + `4`) |

## 3. PSL Invariant Codex v2 (`PSL-INV-001`–`008` + `PSL-RE-001`)
1. **`PSL-INV-001`–`003`**: Native exit-0 verification, hermetic `tempfile` tests, stale cache purge; observed-only claims & honest test scopes; zero error swallowing, `|| [ $? -eq 1 ]` probes, surgical `edit_file`, DB port rebind.
2. **`PSL-INV-004`–`006`**: `512k`/`1M` (`70%`/`90%`, `80`-step checkpoint) runway, anti-loop, reactive wait, symlink hygiene; blast-radius `implementation_plan.md`, confirmation gates, `<50`-line ledgers; `author != verifier`, zero coordinator thrash, `<=20` `v2.34+` tools.
3. **`PSL-INV-007`–`008` & `PSL-RE-001`**: Live SPA `/c/:id` & DOM purge; `ADR-014` boundaries, `agyis audit aff`, externalized `assets/`, bounded caches, DAG imports; on-demand `re-ops` cleanroom `.dirtyroom/` & `-noanalysis -readOnly` Ghidra cache.

## 4. Canonical Release Gate Commands & Horizon 2 Status
```bash
python3 -m harness.cli test && python3 -m harness.cli verify --spec && python3 -m harness.cli audit aff
python3 -m harness.cli doctor && python3 -m harness.cli agents validate --json && python3 -m harness.cli rules --lint
```
- **Closed Trackers**: Post-RC10 consolidation, RC11–RC14 `v2.34.0` compat, Codex v2 migration, and `install_workspace()` preset cleanup are complete.
- **Deferred Horizon 2**: Only `ADR-029` (Spatial Terminal Multiplexing) remains explicitly `Deferred` per [`docs/adr/README.md`](../adr/README.md).
