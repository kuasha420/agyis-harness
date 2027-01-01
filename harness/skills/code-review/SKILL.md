---
name: code-review
description: Delta-focused code review and PR comment resolution using git diff -U3 to prevent full-repo re-reading loops.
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

# Delta-Focused Code Review & Feedback Protocol

This skill codifies the delta-focused review workflow derived from high-performing repositories in our empirical dataset (such as CLI-first TypeScript and web application repositories), where focused line-level reviews reduced human interventions by 10x compared to whole-repo re-reading. Run subagent reviews via built-in `self` pinned with `[AGYIS-ROLE: reviewer]` (`agyis agents prompt reviewer`, `specialist-roles/references/reviewer.md`).

## Table of Contents
1. [Core Principles](#1-core-principles)
2. [Review Invocations](#2-review-invocations)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

---

## 1. Core Principles

1. **Delta Focus Over Full Re-Reads**:
   - When reviewing changes or addressing PR feedback, inspect ONLY the changed files and specific modified line ranges (`git diff -U3`).
   - NEVER call `read_file` on entire 1,000-line files when review comments target a 5-line function.
2. **Review Delay Fence**:
   - In active PR cycles, wait for automated test runners and linters to complete before attempting fixes. Do not race against active CI pipelines.
3. **Surgical Contiguous Corrections**:
   - Use `edit_file` to apply focused contiguous edits addressing specific feedback items.
4. **Mandatory Post-Fix Verification**:
   - After addressing review comments, immediately run the project test suite (`agyis test`, `pnpm test`, `pytest`, etc.) to prove the fix introduces zero regressions.
5. **Delta-Aware Macro Smell Sensing (`PSL-INV-008`)**:
   - While maintaining strict delta focus on modified lines (`git diff -U3`), reviewers must actively evaluate whether an incoming diff compounds existing structural debt or introduces macro architectural smells:
     * **Foreign Language Monoliths**: Does the diff append more inline HTML/CSS/JS/SQL strings to an already monolithic string template instead of extracting to `assets/`?
     * **Cross-Boundary Coupling**: Does the diff introduce illegal cross-layer or cross-package imports (e.g. core distributable code importing experimental pipelines, or cleanroom leaking dirtyroom)?
     * **Unbounded State Caching**: Does the diff introduce dictionary or collection caches without explicit capacity bounds, LRU eviction, or TTL limits?
     * **Compounding Complexity**: Does the diff add complexity to an existing God Component (>800 lines or >25 top-level definitions) without submodule decomposition?
   - If any macro smell is compounded, Hammer flags the line in the defect ledger with concrete refactoring recommendations before approving the diff.
6. **Swarm Review Choreography, Model Tiering & Wakeup Hygiene (Horizon 1D)**:
   - **Model-Speed Tiering**: Default first-pass `reviewer` to `Helium` (`~7.8s/turn`, `27%` thought — `~2x` faster/turn than `Neon` at `14.3s/turn`); reserve `Neon` for final adversarial `auditor` or escalated loops (respect explicit operator model selection on `/swarm`).
   - **4-Min KV-Cache TTL**: Never freeze an active swarm behind a `>=240s` gate (`--mutation`, full suite, `audit certify`) during review rounds (`97.0%` cache hit `<60s` drops to `86.2%` at `240–300s` and `61.6%` `>600s`; `267` `read_board` cold busts observed) — defer heavy gates off the active critical path to a short-lived `custodian`/`verifier` after releasing builders or run asynchronously.
   - **Wakeup Hygiene**: In `/swarm`, hand off verdicts peer-to-peer without CC-ing `@coordinator` on intermediate steps, park with `mentions_only=true`, and retire immediately upon `[done]` once landed.

---

## 2. Review Invocations

### Inspect Current Workspace Diffs
```bash
# View summary of modified files
git status -s

# Inspect compact unified diff of unstaged changes
git diff -U3

# Inspect compact unified diff of staged changes
git diff --cached -U3
```

### Review Resolution Checklist
1. Identify exact line numbers and variables referenced in the review comment.
2. View targeted line slice using `read_file(Path=..., StartLine=X, EndLine=Y)`.
3. Apply surgical replacement via `edit_file`.
4. Run project test suite: `agyis test` (or native test runner: `pnpm test`, `pytest`, `cargo test`).
5. Stage and commit specifically with: `fix(<component>): resolve review feedback on <target>`.

### Cross-Session Handoff (`/crosstalk`)
When passing review findings or PR defect ledgers to another repository or fresh thread, use `agyis crosstalk handoff --to <repo>` (confirming Visual Preflight Shield before `--send`) or `agyis crosstalk send <cid>` to keep diffs and tokens redacted across boundaries.

---

## 3. Tiered Native UX and Surface Adaptation

Deliver code review briefings and defect ledgers using surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[Reviewer (<id>)](conversation://<id>)` + `[file](file:///...)` diff line links | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Crisp plain-Unicode defect table (`Severity \| File \| Line \| Fix`) | Plain `agy --conversation <id>` hints (suppressing HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
