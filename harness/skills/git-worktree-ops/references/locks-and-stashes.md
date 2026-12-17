<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Git Worktree Locks, Stashes & Cleanup Reference

Extended operational recipes supporting `git-worktree-ops`.

## 1. Worktree Creation, Locking & Pruning
```bash
git worktree list --porcelain
git worktree add -b feat/isolated-task ../worktrees/isolated-task HEAD
git worktree add ../worktrees/fix-branch fix-branch
git worktree add --detach ../worktrees/inspect-commit <commit-hash>

git worktree lock --reason "Active subagent testing run" ../worktrees/isolated-task
git worktree unlock ../worktrees/isolated-task
git worktree remove ../worktrees/isolated-task           # or --force to discard WIP
git worktree prune -v
```

## 2. Stale `.git/index.lock` Recovery
```bash
if ! pgrep -f "git " >/dev/null 2>&1; then
    rm -f .git/index.lock
else
    echo "Warning: active git process detected; do not remove index.lock."
fi
```

## 3. Worktree-Scoped Stashes & Merged Branch Cleanup
```bash
git stash push -u -m "wip: subagent worktree checkpoint"
git stash list
git stash pop

git branch --merged
git branch -d feat/isolated-task
```
