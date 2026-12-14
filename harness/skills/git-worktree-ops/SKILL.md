---
name: git-worktree-ops
description: Multi-branch Git worktree creation, removal, orphan pruning, stale index.lock recovery, and stash hygiene without corruption.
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

# Agyis Git Worktree Operations: Isolated Trees & Index Hygiene Runbook

Tool-native runbook for multi-branch Git worktree isolation, orphan pruning, stale `index.lock` recovery, and worktree-scoped stash hygiene. See [Locks, Stashes & Cleanup Reference](references/locks-and-stashes.md).

## Table of Contents
1. [Worktree Invariants and Lifecycle](#1-worktree-invariants-and-lifecycle)
2. [Index Locks, Stashes, and Companion Skills](#2-index-locks-stashes-and-companion-skills)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

## 1. Worktree Invariants and Lifecycle

- **No Concurrent Branch Checkout**: Never check out the same branch in two worktrees; create a dedicated branch (`-b`) or use `--detach` for read-only inspection.
- **Never Raw `rm -rf` Active Worktrees**: Always delete via `git worktree remove` (or immediately follow manual deletion with `git worktree prune`) so `.git/worktrees/` metadata never orphans.
```bash
git worktree list --porcelain                                        # Inspect active worktrees
git worktree add -b feat/isolated-task ../worktrees/isolated-task HEAD
git worktree add --detach ../worktrees/inspect-commit <commit-hash>
git worktree remove ../worktrees/isolated-task                       # Clean removal (--force discards WIP)
git worktree prune -v                                                # Prune stale .git/worktrees entries
```

## 2. Index Locks, Stashes, and Companion Skills

- **Stale `.git/index.lock` Recovery**: Confirm no active `git` process is running (`! pgrep -f "git " >/dev/null 2>&1`) before unlinking `.git/index.lock`.
- **Worktree-Scoped Stash & Merged Branches**: Stashes (`git stash push -u -m "wip: ..."`, `git stash list`, `git stash pop`) scope cleanly per worktree; remove merged branches via `git branch -d <branch>` after decommissioning (see [references/locks-and-stashes.md](references/locks-and-stashes.md)).
- **Optional Cross-Platform Companion**: For general-purpose POSIX git and worktree workflows outside Antigravity-specific harness runs, `agyis-labs/skills` (`do-the-git-thing`, `agentskills.io` v1.0) is available as an optional companion skill.

## 3. Tiered Native UX and Surface Adaptation

Present parallel worktree topology and branch-handoff state via `harness.ux`:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[Worker (<id>)](conversation://<id>)` + `[worktree](file:///.../worktrees)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode worktree table (`Branch \| Path \| HEAD`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
