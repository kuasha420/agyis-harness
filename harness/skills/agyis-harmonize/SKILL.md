---
name: agyis-harmonize
description: Inspect, diagnose, and migrate legacy .agent/ layouts and workflows into modular .agents/ skills and Agyis harness rules.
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

# Agyis Workspace Harmonization Protocol (`agyis-harmonize`)

This skill provides deterministic instructions for inspecting, diagnosing, and harmonizing legacy Google Antigravity configurations across internal and external repositories (TypeScript monorepos, CLI utilities, web frontends, and systems tooling) into the unified Agyis 3-tier architecture.

## Table of Contents
1. [When to Use](#1-when-to-use)
2. [Harmonization Lifecycle](#2-harmonization-lifecycle)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

---

## 1. When to Use

Trigger this skill whenever:
- A project contains a legacy `.agent/` directory (singular) instead of modern `.agents/` (plural).
- A project has deprecated `.agent/workflows/` or loose workflow files that should become modular skills.
- Legacy configuration notices are reported during workspace initialization.
- Project rules in `AGENTS.md` need to be aligned with the tagged Agyis marker while preserving domain rules.

---

## 2. Harmonization Lifecycle

### Phase 1: Inspection & Diagnosis
Run a non-destructive audit of the workspace configuration using the native Agyis CLI (`agyis harmonize` defaults to dry-run mode unless `--apply` or `--yes` is supplied):

```bash
# Audit workspace configuration status
agyis status

# Test harmonization in dry-run mode (default)
agyis harmonize [path] --prune-legacy --backup --dry-run
```

### Phase 2: Automated Harmonization & Deterministic Pruning
Antigravity and Agyis harness standardize on `.agents/` for workspace-local customizations (Layer 3). Rather than executing manual shell copy loops, pass `--apply` with the unified CLI command:

```bash
agyis harmonize [path] --apply --prune-legacy --backup
```

**Automated Guarantees (ADR-031B)**:
1. **Asset Migration**: Legacy workflows are migrated safely into `.agents/skills/<name>/SKILL.md` (Agyis uses built-in role-pinned dispatch with `0` custom `.md` agents — do not scaffold `.agents/agents/*.md`).
2. **Pre-Pruning Backup**: Legacy contents are archived to `.agents/archive/legacy-agent-backup-<timestamp>.tar.gz`.
3. **Deterministic 2-Step Pruning**:
   - Executes `git rm -rf .agent` for git-tracked files.
   - Filesystem sweep cleans untracked debris via `shutil.rmtree()`.
   - Invariant assertion confirms `.agent` directory no longer exists on disk.
4. **Git Ignore Automation**: Ensures `.agents/archive/` is automatically ignored in git.

### Phase 3: Tagged Rules Harmonization (`AGENTS.md`)
Agyis manages empirical invariants via a tagged block, ensuring project-specific domain rules (such as custom PR delays or branch policies) remain untouched:

```markdown
<!-- Added by AGYIS-HARNESS -->
... Agyis Universal Invariants ...
<!-- End AGYIS-HARNESS -->
```

1. **Preserve Existing Domain Rules**:
   Inspect `AGENTS.md`. If project-specific instructions exist, keep them intact outside the markers.
2. **Synchronize via CLI**:
   Run `agyis harmonize [path] --apply` or `agyis install --workspace` (or `agyis init [path]`) to update the tagged `AGENTS.md` block idempotently (`agyis skills --sync` syncs skills only).

### Phase 4: Verification & Coexistence Audit
Verify that the workspace is fully harmonized:

```bash
# 1. Audit active skills and specialist agents
agyis skills
agyis agents

# 2. Check workspace runtime status
agyis status

# 3. Verify clean git status (zero runtime debris)
git status -s
```

---

## 3. Tiered Native UX and Surface Adaptation

Emit harmonization plans and post-apply summaries through surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[AGENTS.md](file:///.../AGENTS.md)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode migration diff summary (`Phase \| Asset \| Action`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
