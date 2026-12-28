---
name: onboard
description: Guided 5-stage workspace onboarding (/onboard), visual preflight card, gotcha healing, and sanitized GitHub issue reporting.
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

# Guided Repository Onboarding & Issue Reporting (`/onboard`)

`/onboard` (`agyis onboard`) orchestrates safe, fork-aware repository onboarding across **Desktop (`antigravity`)** and **CLI (`antigravity-cli`)** surfaces, paired with a fail-closed **`permissioned-github` Privacy Shield**.

## Table of Contents
1. [5-Stage Workflow & Maintenance Fast-Path](#1-5-stage-workflow--maintenance-fast-path)
2. [Stage 1: Preflight & Stage 2: Visual Dry-Run Card](#2-stage-1-preflight--stage-2-visual-dry-run-card)
3. [Pre-`--verify` JSON Decision Gate](#3-pre---verify-json-decision-gate)
4. [Stage 3: Golden-Path Execution](#4-stage-3-golden-path-execution)
5. [Stage 4: Gotcha Troubleshooting](#5-stage-4-gotcha-troubleshooting)
6. [Stage 5: `permissioned-github` Issue Reporting Shield](#6-stage-5-permissioned-github-issue-reporting-shield)
7. [CLI Command Palette](#7-cli-command-palette)

---

## 1. 5-Stage Workflow & Maintenance Fast-Path

```mermaid
flowchart LR
    S1["1-2. Single-Shot Preflight + Card + ask_question"] --> G["Pre-Verify JSON Gate"]
    G --> S3["3. Golden-Path Apply"]
    S3 -->|"Error / Mismatch"| S4["4. Gotcha Troubleshooting"]
    S4 -->|"Harness Bug"| S5["5. permissioned-github Issue Shield"]
```

- **Fresh Onboarding**: Complete **Preflight + Visual Card** and `ask_question` before mutating branches, registries, or PRs unless explicit apply flags were given.
- **Maintenance / Refresh Fast-Path** (already-onboarded repo):
  ```bash
  agyis onboard . --refresh --verify --commit --json
  agyis rules --lint
  agyis project ensure . --update
  ```
  `--refresh` (`--maintenance`) reuses persisted `.agyis/config.json` `stack`/`role`/`"rea": true`, preserves unchanged `.agyis/test_manifest.json` timestamps, and emits compact diff-only stdout when clean.

---

## 2. Stage 1: Preflight & Stage 2: Visual Dry-Run Card

Run **one single-shot preflight command** to probe topology, stacks/roles, `package.json` engines, `.agyis/test_manifest.json`, and render the surface card together:

```bash
agyis onboard . --dry-run --widget --json --artifact-dir <artifactDir>
```

- **Desktop (`antigravity`)**: Embed the returned `<agent-embed src="file:///.../onboard_preflight.html"></agent-embed>` tag (`<= 450px` height) and clickable `file://` artifact pills.
- **CLI / Headless (`antigravity-cli`)**: Pass `--surface cli` (or omit `--widget` / use `--json`) for plain-Unicode output without HTML or `conversation://` noise.
- **Operator Confirmation (`ask_question`)**: Confirm branch (`--create-branch`), dirty handling (`--allow-dirty`), registry sync (`--ensure-project`), and `--verify`/`--commit`/`--pr`.
- Reserve `agyis onboard . --diagnose --json` for **Stage 4 failures/troubleshooting only**.

---

## 3. Pre-`--verify` JSON Decision Gate

Inspect the preflight JSON before passing `--verify` or `--commit` so you never burn turns on predictable failures:

| JSON Field | Gate Condition | Action Before `--verify` / `--commit` |
| :--- | :--- | :--- |
| `topology.is_dirty` | `true` | Ask operator to stash/commit or pass `--allow-dirty` (writes `.agents/artifacts/pre_onboard_safety.patch` only for tracked diffs) |
| `readiness_warnings` | Non-empty list | Surface warnings to operator and resolve missing runtime/port prerequisites |
| `engine_check.status` | `"ERROR"` or `"WARNING"` | Activate matching `node`/`pnpm`/`yarn` via Corepack / `pnpm env use --global <maj>` before `--verify` |
| `test_manifest.full_command` | `null` (`no_test_script`) | Expect `--verify` to skip cleanly (`skipped: true, reason: "no_test_script"`), or pass `-s` / `--no-verify` if tests live elsewhere |

---

## 4. Stage 3: Golden-Path Execution

```bash
agyis onboard . --create-branch chore/agyis-harness-onboarding --ensure-project --verify --commit
```

- Configures `.git/info/exclude` (including worktree `commondir`) for `.agents/artifacts/`, `.agyis/`, `.psl/`, and `scratch/`.
- Purges stale `.next/`, `.turbo/`, and `node_modules/.cache` unless `--no-cache-purge` is set.
- Migrates legacy `.agent/` (unless `--no-prune`), deduplicates plugin/standalone shadowed skills and redundant rules, preserves custom Makefile/`AGENTS.md` commands, and writes `.agyis/test_manifest.json`.
- Default `agyis onboard .` is non-rollback; pass `--verify` for strict clean-HEAD rollback (`rolled_back: true`) on verification failure.
- `--config-dir <dir>` overrides `AGYIS_GEMINI_CONFIG_DIR` / `~/.gemini/config`.
- `--remote-agent` writes `.agents/environment.json`; add `--emit-4b-hooks` for Surface 4B `.agents/hooks.json`.
- Branches default from `HEAD` unless `--base-branch <ref>` is set; `--pr` reuses an open PR for `--head <branch>`.

---

## 5. Stage 4: Gotcha Troubleshooting

Run `agyis onboard . --diagnose --json` on failure and apply targeted fixes from [references/gotchas-and-issue-reporting.md](references/gotchas-and-issue-reporting.md):

| Symptom | Fix |
| :--- | :--- |
| `Engine Check (ERROR)` on `node`/`pnpm` | `corepack enable && corepack prepare <pm>@<ver> --activate` or `pnpm env use --global <maj>` |
| `npx --no-install` fails during `--verify` | Install dependencies (`pnpm install --frozen-lockfile`) before re-running `--verify` |
| Duplicate skills / rule echoes | Run `agyis skills --prune-duplicates` and `agyis rules --dedup` |
| Stale `projects/*.json` `gitFolder` / branch | Run `agyis onboard . --update-project` or `agyis project ensure . --update` |
| `Database Port (5432)` collision | Run `python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env` |

---

## 6. Stage 5: `permissioned-github` Issue Reporting Shield

1. **Fail-Closed Visibility**: Auto-detects `gh repo view` and fails closed to `private` when offline/errored.
2. **Tier Policies**: `Private -> OSS` (`private`) scrubs `owner/repo` -> `[PRIVATE_REPO]`, remotes -> `[PRIVATE_REMOTE]`, paths, and secrets; `OSS -> OSS` (`oss`) keeps clean `owner/repo@<sha>` cross-links while stripping secrets/paths. Any `.dirtyroom/` reference hard-blocks (`exit 1`).
3. **Preview Before Submit**: Always run dry-run preview and confirm via `ask_question` before `--submit-issue`:
   ```bash
   agyis onboard . --report --mre --widget --artifact-dir <artifactDir> [--last-failure-trace "<trace>"]
   agyis onboard . --report --mre --submit-issue --target-repo kuasha420/agyis-harness --issue-title "chore(onboard): ..."
   ```

---

## 7. CLI Command Palette

- **Core Selection**: `agyis onboard [path]` with `-s/--stack/--lang <stack>`, `-r/--role <role>`, `--skills <a,b>`, `--subproject <rel>`, `--rea` (`"rea": true` in `.agyis/config.json`).
- **Branch & Safety**: `--create-branch [name]`, `--base-branch <ref>`, `--upstream-remote <rem>`, `--allow-dirty`, `--no-prune`, `--no-cache-purge`, `--config-dir <dir>`, `--remote-agent`, `--emit-4b-hooks`.
- **Gates & Delivery**: `--verify`, `--no-verify`, `--commit`, `--pr`, `--refresh` (`--maintenance`), `--ensure-project`, `--update-project`.
- **Preflight, UX & Reporting**: `--dry-run`, `--json`, `--widget`, `--surface {auto,desktop,cli}`, `--artifact-dir <dir>`, `--diagnose`, `--report`, `--mre`, `--visibility {private,oss}`, `--last-failure-trace <text>`, `--submit-issue`, `--issue-title <title>`, `--target-repo <owner/repo>`.

Deep remediation & shield matrix: [references/gotchas-and-issue-reporting.md](references/gotchas-and-issue-reporting.md).
