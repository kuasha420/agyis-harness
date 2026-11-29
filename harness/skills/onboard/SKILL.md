---
name: onboard
description: >-
  Guided 5-stage workspace onboarding and permissioned-github issue reporting workflow (/onboard).
  Use when onboarding new or legacy repositories into Agyis Harness, previewing onboarding plans
  with the compact visual preflight card, troubleshooting Node/pnpm/registry/hook gotchas, or
  diagnosing and filing sanitized Private-to-OSS or OSS-to-OSS issues against kuasha420/agyis-harness.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Guided Repository Onboarding & Issue Reporting Protocol (`/onboard`)

`/onboard` (`agyis onboard`) orchestrates safe, fork-aware, non-destructive repository onboarding into Agyis Harness across **Desktop (`antigravity`)** and **CLI (`antigravity-cli`)** surfaces, paired with a fail-closed **`permissioned-github` Privacy Shield** for diagnostic issue reporting.

## Table of Contents
1. [5-Stage `/onboard` Workflow Overview](#1-5-stage-onboard-workflow-overview)
2. [Stage 1: Preflight and Stack Inference](#2-stage-1-preflight-and-stack-inference)
3. [Stage 2: Visual Dry-Run Card and Confirmation Gate](#3-stage-2-visual-dry-run-card-and-confirmation-gate)
4. [Stage 3: Golden-Path Execution](#4-stage-3-golden-path-execution)
5. [Stage 4: Gotcha Troubleshooting](#5-stage-4-gotcha-troubleshooting)
6. [Stage 5: `permissioned-github` Issue Reporting Shield](#6-stage-5-permissioned-github-issue-reporting-shield)
7. [CLI Palette and References](#7-cli-palette-and-references)

---

## 1. 5-Stage `/onboard` Workflow Overview

```mermaid
flowchart LR
    S1["1. Preflight & Stack Inference"] --> S2["2. Visual Dry-Run Card + ask_question"]
    S2 --> S3["3. Golden-Path Execution"]
    S3 -->|"Error / Mismatch"| S4["4. Gotcha Troubleshooting"]
    S4 -->|"Harness Bug / Repro"| S5["5. permissioned-github Issue Shield"]
```

Never mutate branches, project registries, or GitHub state before completing **Stage 1 (Preflight)** and **Stage 2 (Confirmation)** unless the operator explicitly passed non-interactive apply flags.

---

## 2. Stage 1: Preflight and Stack Inference

Inspect topology, runtime engines, and workspace state non-destructively before applying edits:

1. **Dry-Run Topology & Stack Probe**:
   ```bash
   agyis onboard . --dry-run --json
   ```
   - `GitTopologyProbe` checks remotes (`origin`, `upstream`, `fork`), active base branch, worktree status, and dirty working tree files.
   - `detect_workspace_stacks` and `detect_workspace_role` infer languages (`typescript`, `python`, `rust`, `go`, `shell`) and architectural roles (`backend`, `fullstack`, `desktop_gui`, `infra`, `re`, `cleanroom`), plus monorepo subprojects.
   - `check_package_engines` audits `package.json` `engines` and `packageManager` against installed `node`, `pnpm`, and `yarn` binaries.
   - `run_onboard_test_manifest_sync` previews `.agyis/test_manifest.json` without mutating `package.json`.
   - `resolve_workspace_rea_enabled` honors `--rea` or existing `.agyis/config.json` (`experimental_rea: true`).
2. **Environment & Hygiene Diagnostics**:
   ```bash
   agyis onboard . --diagnose --json
   ```
   - Aggregates `agyis --version`, Python runtime, OS/systemd summary, `engine_checks`, `duplicate_skills`, `hooks_health`, `GitTopologyProbe`, and `.agyis/test_manifest.json` summary without ever enumerating `.dirtyroom/` paths.

---

## 3. Stage 2: Visual Dry-Run Card and Confirmation Gate

Surface the planned onboarding delta to the operator cleanly based on the active surface:

1. **Desktop Surface (`antigravity`)**:
   Render the compact monochrome `<agent-embed>` card (`<= 450px` height, host CSS tokens, clickable `file://` workspace artifact pills):
   ```bash
   agyis onboard . --dry-run --widget --artifact-dir <artifactDir>
   ```
   Embed the returned `<agent-embed src="file:///.../onboard_preflight.html"></agent-embed>` tag and `file://` pill strip in your response.
2. **CLI / Headless Surface (`antigravity-cli`)**:
   Use `--widget --surface cli` (or `agyis onboard . --dry-run`) to render the crisp plain-Unicode preflight summary without HTML or `conversation://` noise.
3. **Explicit Confirmation (`ask_question`)**:
   Before executing mutating stages, confirm:
   - Target branch (`chore/agyis-harness-onboarding` or custom `--create-branch`),
   - Dirty-tree handling (`--allow-dirty` safety patch `.agents/artifacts/pre_onboard_safety.patch`),
   - Antigravity project registration (`--ensure-project` / `--update-project`),
   - Verification & PR delivery (`--verify`, `--commit`, `--pr`).

---

## 4. Stage 3: Golden-Path Execution

Execute onboarding in an isolated branch with verification and zero git pollution:

1. **Standard Golden Path**:
   ```bash
   agyis onboard . --create-branch chore/agyis-harness-onboarding --ensure-project --verify --commit
   ```
   - Configures `.git/info/exclude` (including worktree `commondir` support) so `.agents/artifacts/`, `.agyis/`, `.psl/`, and `scratch/` never pollute `git status`.
   - Purges stale `.next/`, `.turbo/`, and `node_modules/.cache` build caches (preserving git-tracked caches) unless `--no-cache-purge` is set.
   - Harmonizes legacy `.agent/` directories, deduplicates plugin-shadowed skills (`enforce_single_source_skills`) and redundant rule headings (`enforce_single_source_rules`), and writes `.agyis/test_manifest.json`.
   - Registers or idempotently upgrades the workspace in `<config_dir>/projects/*.json` (`--ensure-project` passes `update=True`; `--update-project` is an explicit alias).
2. **Fork-Aware PR Delivery (`--pr`)**:
   - Add `--pr` only after native verification passes and the operator confirms push/PR delivery.
   - `create_pull_request` automatically pushes to `fork` (creating it if viewer lacks upstream write permissions) and opens a PR against `pr_target_repo` / `pr_base_branch`.
3. **Monorepo Subproject & Dirty Tree Flags**:
   - Use `--subproject <relpath>` for localized monorepo subprojects.
   - Use `--allow-dirty` on dirty working trees to capture `.agents/artifacts/pre_onboard_safety.patch` before mutating.

---

## 5. Stage 4: Gotcha Troubleshooting

When preflight, `--verify`, or project registration surfaces warnings or errors, apply the targeted fix from [references/gotchas-and-issue-reporting.md](references/gotchas-and-issue-reporting.md):

| Symptom | Root Cause | Immediate Fix |
| :--- | :--- | :--- |
| `Engine Check (ERROR)` on `node`/`pnpm` | `package.json` `engines` or `packageManager` mismatch | Run `corepack enable && corepack prepare <pm>@<ver> --activate` or `pnpm env use --global <maj>` |
| `npx` hangs or fails during `--verify` | `run_onboard_verification` blocks downloads via `npx --no-install` | Install local devDependencies (`pnpm install --frozen-lockfile`) before re-running `--verify` |
| Duplicate skills / rule echo warnings | Workspace `.agents/` shadows global plugin skills or repeats `AGENTS.md` rules | Run `agyis skills --prune-duplicates` and `agyis rules --dedup` |
| Legacy `projects/*.json` missing `gitFolder` / stale branch | Pre-v1.2.2 bare `folderUri` or multi-root precedence | Run `agyis onboard . --update-project` (or `agyis project ensure . --update`) |
| `Database Port (5432)` collision | Another container/service holds DB port | Run `detect_port_collision.py --find-free --rebind --env .env` (`db-ops`) |

---

## 6. Stage 5: `permissioned-github` Issue Reporting Shield

When onboarding uncovers a genuine `agyis-harness` defect, collect diagnostics and preview a redacted GitHub issue **before** submitting anything:

1. **Fail-Closed Visibility Detection**:
   - `detect_target_visibility` runs `gh repo view <owner/repo> --json isPrivate` and **fails closed to `private`** whenever `gh` is missing, offline, errored, or no GitHub remote exists.
   - Override explicitly only when verified (`--visibility oss` or `--visibility private`).
2. **Visibility Crossing Policies**:
   - **`Private -> OSS` (`private`)**: Scrubs detected `owner/repo` -> `[PRIVATE_REPO]`, git remote URLs -> `[PRIVATE_REMOTE]`, runs `sanitize_crosstalk_payload(..., strict=True)`, and surfaces exact counters (`secrets_redacted`, `paths_anonymized`, `blocked_refs`).
   - **`OSS -> OSS` (`oss`)**: Preserves clean `owner/repo@<short_sha>`, branch, and public links with `Observed during onboarding of <owner/repo> (<sha>) on <branch>`, while still stripping secrets, home dirs, `.env`, and `*.pem`/`*.key`.
   - **`.dirtyroom/` Hard Block (`PSL-RE-001`)**: If `.dirtyroom/` appears anywhere in attached diagnostics, failure trace, or MRE, issue generation and `--submit-issue` **hard-block with `dirtyroom_leakage` (exit code `1`)**.
3. **Dry-Run Preview + MRE + `ask_question` Gate**:
   ```bash
   agyis onboard . --report --mre --widget --artifact-dir <artifactDir>
   ```
   - `--mre` synthesizes a standalone, non-proprietary `tempfile.TemporaryDirectory()` reproduction snippet.
   - Always inspect the redacted body, visibility badge, and shield counters, then obtain explicit operator approval via `ask_question` before passing `--submit-issue`:
   ```bash
   agyis onboard . --report --mre --submit-issue --target-repo kuasha420/agyis-harness --issue-title "chore(onboard): ..."
   ```

---

## 7. CLI Palette and References

| Command | Purpose |
| :--- | :--- |
| `agyis onboard [path] --dry-run --json` | Non-mutating topology, stack, engine, and manifest preflight |
| `agyis onboard [path] --dry-run --widget --artifact-dir <dir>` | Render compact Onboarding Preflight card + `file://` artifact pills |
| `agyis onboard [path] --create-branch --ensure-project --verify --commit` | Golden-path isolated onboarding with project registration & verification |
| `agyis onboard [path] --update-project` | Idempotently register or upgrade existing `projects/*.json` entry |
| `agyis onboard [path] --diagnose [--json]` | Collect version, runtime, doctor, topology, and manifest diagnostics |
| `agyis onboard [path] --report [--mre] [--visibility private\|oss]` | Preview redacted `gh issue create` payload & counters (`dry_run=True` default) |
| `agyis onboard [path] --report --submit-issue` | Submit preflight-cleared issue to `kuasha420/agyis-harness` |

Deep troubleshooting & privacy shield rules: [references/gotchas-and-issue-reporting.md](references/gotchas-and-issue-reporting.md).
