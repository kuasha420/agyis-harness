---
name: agyis-test-harmonize
description: Diff-aware test harmonization (test:diff/affected/pkg/full), DOM mounting upgrades, anti-synthetic gates, and .agyis/test_manifest.json.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.0
metadata:
  author: "Purrfect Software Limited"
  version: "2.0.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Dedicated Project Test Harmonization Protocol (`agyis-test-harmonize`)

Audits and upgrades workspace test manifests into the **Diff-Aware Affected Testing Architecture** (`agyis test --harmonize`) while eliminating synthetic tautological tests (`SM001`–`SM006`). See [Lifecycle & Anti-Synthetic Details](references/lifecycle-and-anti-synthetic.md) and [Templates & Manifest Schema](references/templates-and-manifest.md).

## Table of Contents
1. [Dual-Mode Harmonization and Five Script Tiers](#1-dual-mode-harmonization-and-five-script-tiers)
2. [Polyglot Manifests and Anti-Synthetic Gates](#2-polyglot-manifests-and-anti-synthetic-gates)
3. [Harmonization Manifest, UX, and Verification](#3-harmonization-manifest-ux-and-verification)

## 1. Dual-Mode Harmonization and Five Script Tiers

Trigger when a repo lacks `test:diff`/`test:affected`/`test:pkg`, burns turns on slow macro suites, imports UI components without DOM mounting (`happy-dom`/`jsdom`), or fakes VRT via `fs.existsSync`.
- **Dry-Run Default**: `agyis harmonize test [--dry-run --json]` previews unified diffs and gap catalogs with zero disk mutation.
- **Safe Apply**: `agyis harmonize test --apply` (or `--yes`) writes a pre-mutation backup patch to `.agyis/backups/test_harmonize_<ts>.patch`, preserves all existing custom scripts and formatting, and writes `.agyis/test_manifest.json`.

| Tier | Script | Scope & Contract |
| :--- | :--- | :--- |
| **Tier 1A** | `test:diff` | Uncommitted diffs (`git diff HEAD`), sub-second (`<1.0s`) related run for agent turns. |
| **Human** | `test:watch` | Interactive file watcher (agents guarded via `--no-watch`). |
| **Tier 1B** | `test:affected` | Feature/bugfix blast radius (unit, integration, DOM mounting, affected VRTs). |
| **Tier 2A** | `test:pkg` | Monorepo package slice (`--filter <pkg>`). |
| **Tier 2B** | `test:full` | Unfiltered full repo suite (clean cache) for commit/PR gates. |

## 2. Polyglot Manifests and Anti-Synthetic Gates

- **Polyglot Injection**: Node/TS (`package.json`, `pnpm-workspace.yaml` -> `vitest related --run` / `jest --findRelatedTests`), Rust (`Cargo.toml`, `.cargo/config.toml`), and Python (`pyproject.toml`, `pytest.ini`, `Makefile` -> `pytest --picked -q`). Templates: [references/templates-and-manifest.md](references/templates-and-manifest.md).
- **Anti-Synthetic Smells (`SM001`–`SM006`)**:
  - `SM001`/`SM004`/`SM005`: Replace brittle `MagicMock`/`vi.fn` mock chains with stateful fakes or `tempfile.TemporaryDirectory()` (boundary adapters `socket`/`subprocess`/`docker`/`pty` exempt).
  - `SM002`: Require `'happy-dom'`/`'jsdom'` + `@testing-library/react` (`render(<Component />)`).
  - `SM003`: Require `await expect(page).toHaveScreenshot(...)` + `@axe-core/playwright` (`injectAxe`, `checkA11y`).
  - `SM006` (`ASSERTION_EVASION`): Enforced by `agyis verify --anti-synthetic`, `agyis doctor --anti-synthetic`, and `completion_fence_hook` (and `agyis audit aff --tests` for `<50ms` Mock Density Index).

## 3. Harmonization Manifest, UX, and Verification

`.agyis/test_manifest.json` records `stack`, `role`, `framework`, `package_manager`, `backup_patch`, tier scripts, `human_loop` guards, and `ui_mounting` for `agyis test` and `completion_fence_hook`. Reports adapt via `harness.ux` (Desktop `<agent-embed>` + `file://` pills via `agyis onboard . --widget` / `agyis status --widget`; CLI `--surface cli` plain-Unicode tables).
```bash
agyis harmonize test --dry-run && agyis harmonize test --apply
agyis test --diff && agyis verify --anti-synthetic && agyis doctor --anti-synthetic && agyis audit aff --tests
```
