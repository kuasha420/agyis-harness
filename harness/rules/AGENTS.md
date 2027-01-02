<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

<!-- Inherits Universal Invariants from Global Plugin: PSL-INV-001 through PSL-INV-008 (plus on-demand PSL-RE-001) -->

# Empirical Agent Rules: Agyis Harness Repo Delta

Repository-specific rules for **agyis-harness**. Universal invariants (`PSL-INV-001`–`PSL-INV-008` + `PSL-RE-001`) are inherited from `GLOBAL_AGENTS.md`; run `agyis --help` or `agyis <cmd> --help` for full CLI flags and `agyis skills` for the live skill catalog.

## 1. High-Signal Verification & Operations Palette
| Area | Commands |
| :--- | :--- |
| **Test & Verify** | `./agyis test`, `python3 -m harness.cli test`, `agyis verify [--spec\|--anti-synthetic]` |
| **Fitness & SSOT** | `agyis audit aff --tests`, `agyis audit sync-check --include-site`, `agyis release check --include-site` |
| **Health & Hygiene** | `agyis doctor [--heal\|--rea\|--cua]`, `agyis status [--widget]`, `agyis rules --lint`, `agyis clean --all` |
| **Onboarding & Sync** | `agyis onboard [path]`, `agyis project ensure .`, `agyis sync`, `agyis skills --prune-duplicates` |
| **Orchestration** | `agyis agents prompt <role>`, `agyis cockpit status`, `agyis cockpit route <alias>`, `agyis checkpoint [status\|prep\|prune]` |
| **Cross-Thread & RE** | `agyis summarize`, `agyis crosstalk {list,handoff,send}`, `agyis remote triage <host>`, `agyis re <subcmd>` |

Runtime target: CPython `>=3.12` (`3.14` pinned in `.python-version` via `uv`).

## 2. Product vs. Project Bifurcation (ADR-014)
- **Product (`harness/`)**: Distributable zero-dependency plugin, CLI, hooks (`hooks.json`), runtime matrix (`matrix.json`), skills, and externalized `assets/` (loaded via `importlib.resources`). Never import from `pipeline/` or place scratch files, personal paths, or `telemetry.db` inside `harness/`.
- **Project (`pipeline/`, `data/`, `tests/`, `docs/`, `website/`)**: Empirical telemetry laboratory (`data/telemetry.db`), test suites, specs/ADRs, and static site bundles.

## 3. Hermetic Testing & Benchmark Contract (ADR-015)
- Run `./agyis test` or `python3 -m harness.cli test` after the final edit and observe exit `0` before declaring work complete. Default parallel invocation is `pytest -n auto --dist loadfile` (`<10s` full / `<4s` `--unit` target), with unit and contract test modules under the **<1.0 second** benchmark (`<0.02s–0.75s`), strictly offline/hermetic with `AGYIS_HARNESS_STATE_DIR` and `tempfile.TemporaryDirectory()`.
- Tag suites with `@pytest.mark.{unit,integration,cleanroom,slow}`. Reuse shared helpers in `tests/helpers/` and call `require_node()` for JS/DOM VM tests (**always hard-fail** locally and in CI when `node` is missing — no silent `skipTest`).
- Purge stale build caches (`.next/`, `.turbo/`, `node_modules/.cache`) via `harness.delivery.purge_build_caches('.')` before multi-branch rebase or onboarding gates.

## 4. Repo-Specific HUD & Fitness Gates (`PSL-INV-007`, `PSL-INV-008`)
- **Trajectory HUD (`harness/gui/assets/hud.js`)**: Re-injection must purge stale DOM/style singletons (`#agyis-trajectory-hud`, `#agyis-trajectory-hud-styles`) and dynamically track Antigravity SPA routes (`/c/:id`, split views) per `PSL-INV-007`.
- **Architectural Fitness (`agyis audit aff`)**: Must maintain `100.0/100` in `<0.25s` — zero `harness/ -> pipeline/` breaches, zero unseparated foreign-language string monoliths, bounded in-memory caches, and a strictly acyclic import graph. AFF v3 cohesion rule: do **not** artificially split modules under `800L` (WARN `>1,000L`, FAIL `>2,000L`).
- **Certify & Release**: Run `agyis audit certify` for signed Gate 2 verdicts and `agyis release bump <ver> --apply` for atomic SemVer updates across manifests, `uv.lock`, OG card, docs, and `website/`.
