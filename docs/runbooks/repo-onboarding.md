---
title: Repository Onboarding, Agent Boundaries & Cross-Repo PR Runbook
description: Human operator runbook for onboarding repositories with agyis onboard, maintaining 3-tier agent/skill boundaries, handling forks and cross-repo PRs, and checking port 5432 collisions.
version: 2.2.0-rc14
last_updated: 2026-12-31
target_audience: [developer, operator, architect]
related_adrs: [ADR-014, ADR-015, ADR-026, ADR-027, ADR-030, ADR-031B]
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Repository Onboarding, Agent Boundaries & Cross-Repo PR Runbook

This human operator runbook establishes **`agyis onboard`** as the universal path for onboarding repositories to **Agyis Harness**, enforcing clean global-vs-workspace agent and skill boundaries, submitting PRs across forks, and resolving port `5432` Docker collisions.

> **Autonomous Agent Reference**: Automated `.agent/` migration mechanics, agent frontmatter validation (`ANTIGRAVITY_PLATFORM_TOOLS`), and low-level SQL/Docker diagnostics are handled by the [`agyis-harmonize`](../../harness/skills/agyis-harmonize/SKILL.md), [`agent-builder`](../../harness/skills/agent-builder/SKILL.md), and [`db-ops`](../../harness/skills/db-ops/SKILL.md) skills alongside [`custom-agents.md`](../official-specs/custom-agents.md).

---

## 1. Prerequisites & GitHub Scopes

| Requirement | Minimum Version | Verification Command | Notes |
| :--- | :--- | :--- | :--- |
| **Python** | CPython >= 3.12 (`3.14` recommended) | `python3 --version` | Standard library only; `uv` auto-provisions hermetic CPython `>=3.12` if system Python is older. |
| **Git** | 2.38+ | `git --version` | Safe worktree and exclude support. |
| **GitHub CLI (`gh`)** *(Optional)* | 2.30+ | `gh auth status` | Optional; needed only for remote permission checks, `--pr`, and `--submit-issue`. |
| **Agyis Harness** | `2.2.0-rc14` | `agyis doctor` | Installed via [`INSTALL.md`](../../INSTALL.md) (`~/.local/bin/agyis`) or `./agyis`. |

For cross-organization PRs or fork provisioning, ensure `repo` and `read:org` scopes are active:

```bash
gh auth refresh -h github.com -s repo,read:org
```

---

## 2. Golden Path Onboarding (`agyis onboard`)

`agyis onboard` runs an atomic 10-phase workflow: remote topology probe, dirty-tree safety patch export, branch isolation, build cache purge, 4-phase legacy `.agent/` archiving and pruning, decoupled language + architectural role skill provisioning, port `5432` check, single-source skill deduplication, verification, and optional headless PR delivery.

```mermaid
flowchart TD
    Start["agyis onboard [path]"] --> Probe["1. Remote Topology & Branch Probe"]
    Probe --> Safety["2. Dirty-Tree Patch Export (--allow-dirty)"]
    Safety --> Branch["3. Isolated Branch (chore/agyis-harness-onboarding)"]
    Branch --> Cache["4. Build Cache Purge (.next, .turbo, node_modules/.cache)"]
    Cache --> Harm["5. 4-Phase Legacy .agent/ -> .agents/ Archive & Prune"]
    Harm --> Skills["6. Decoupled Language + Role Skill Provisioning"]
    Skills --> DB["7. Port 5432 Audit (backend / fullstack)"]
    DB --> Dedup["8. Single-Source Skill Deduplication (~4,500 tok/turn saved)"]
    Dedup --> Verify["9. Native Test Verification"]
    Verify --> PR["10. Fork-Aware PR Submission (--pr)"]
```

### Common Operator Invocations

```bash
# Preview every action safely without touching disk or git
agyis onboard . --dry-run --json

# Standard local onboarding (non-verify / non-rollback by default; generates .agyis/test_manifest.json & slim AGENTS.md)
agyis onboard . --create-branch chore/agyis-harness-onboarding

# Strict clean-HEAD verification (rolls back cleanly if native verification fails)
agyis onboard . --verify --create-branch chore/agyis-harness-onboarding

# Configure Ring 4 Antigravity Cloud Remote Agents (.agents/environment.json + optional Surface 4B hooks)
agyis onboard . --remote-agent --emit-4b-hooks

# Onboard and register workspace in <config_dir>/projects/*.json for Antigravity desktop discovery
agyis onboard . --create-branch chore/agyis-harness-onboarding --ensure-project
agyis project {list,ensure}

# Explicit language + architectural role (supports monorepo subprojects)
agyis onboard . --lang typescript --role frontend --create-branch --pr
agyis onboard . --subproject services/billing --role backend --create-branch --pr

# Preserve existing uncommitted edits into .agents/artifacts/pre_onboard_safety.patch
# (plus wip-safety-pre-onboard.patch backward-compat alias)
agyis onboard . --allow-dirty --create-branch
```

For fresh greenfield repositories or legacy migration-only runs:

```bash
agyis init [path] -s python -r cli            # Greenfield scaffold
agyis harmonize [path] --prune-legacy --backup # Legacy .agent/ -> .agents/ only
```

*(Targeting the `agyis-harness` repository itself or an auxiliary clone automatically skips onboarding to prevent recursive self-modification.)*

---

## 3. Build Cache Invalidation & Single-Source Skill Hygiene

Stale framework caches (`.next/`, `.turbo/`, `node_modules/.cache/`) cause phantom build or TypeScript failures after branch switching or rebases. `agyis onboard` purges untracked caches by default (`--purge-caches`; opt out only with `--no-cache-purge`) while preserving any `git ls-files`-tracked paths inside candidate directories. To purge manually before running native tests:

```bash
rm -rf .next/ .turbo/ node_modules/.cache/ apps/*/.next/ apps/*/.turbo/ packages/*/.turbo/
```

### 3-Tier Skill Boundary (`~4,500` Tokens/Turn Saved)

Copying standard harness skills into a client repository's `.agents/skills/` wastes roughly **4,500 prompt tokens per turn** because Antigravity exposes both global plugin skills and workspace skills simultaneously.

| Tier | Location | Purpose |
| :--- | :--- | :--- |
| **Tier 1: Global Plugin** | `~/.gemini/config/plugins/agyis-harness/skills/` | Standard 31 harness capabilities (`summarize`, `onboard`, `specialist-roles`, `computer-use-ops`, `fleet`, `fleet-monitor`, `db-ops`, `remote-ops`, `code-review`, stack/test skills). |
| **Tier 2: Project Specialist** | `<workspace>/.agents/skills/` | Bespoke repository-only workflows or domain codegen. |
| **Tier 3: User Standalone** | `~/.gemini/config/skills/` | Personal cross-workspace user skills. |

Prune shadowed duplicates and clean rule echoes across any repository:

```bash
agyis skills --prune-duplicates --dry-run
agyis skills --prune-duplicates
agyis rules --lint
agyis rules --dedup
```

---

## 4. Human Workspace & Zero-Custom-Agent Boundary Controls

Agyis ships **`0` custom `.md` agent personas** in Layer 1 (role normalization lives in `harness/subagents/roles.py`) to eliminate `.agents/agents/*.md` sync drift, preserve `v2.34+`–`v2.43+` tool compatibility, and enable progressive-disclosure skill loading. All `9` specialist roles (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm_orchestrator`) run through the global `specialist-roles` skill + `agyis agents prompt <role>` on built-in `self` / `research` (enforced deterministically by `role_pinning.py` and `drift_guards.py`), and must **never** be copied into client repositories as custom `.md` files.

| Precedence Layer | Location | Governance Rule |
| :--- | :--- | :--- |
| **Layer 3 (Highest): Workspace Local** | `<workspace>/.agents/agents/<name>.md` | Avoid creating custom `.md` files unless non-Gemini or offline workflows strictly require them (prevents sync drift and tool-allowlist drift); prefer workspace skills in `.agents/skills/`. |
| **Layer 2: User Global** | `~/.gemini/config/agents/<name>.md` | Optional workstation-wide legacy overrides only (`agyis agents validate` audits & warns). |
| **Layer 1: Global Plugin** | `~/.gemini/config/plugins/agyis-harness/skills/specialist-roles/` | Canonical `9` role playbooks distributed cleanly via progressive-disclosure skill references (`0` custom `.md` agents shipped). |

Verify which tier resolves each agent in your workspace:

```bash
agyis agents
```

---

## 5. Fork Topology & Cross-Repository PR Workflows

Repositories across organizations fall into four git remote topologies:

| Topology | `origin` | Secondary Remote | Push Target | PR Target & `--head` |
| :--- | :--- | :--- | :--- | :--- |
| **Direct Collaborator** | Canonical repo (`ADMIN`/`WRITE`) | *(None)* | `origin` | `origin` (`<branch>`) |
| **External Collaborator** | Canonical repo (`READ`) | `fork` (`WRITE`) | `fork` | `origin` (`<user>:<branch>`) |
| **Inverted Cloned Fork** | Personal fork (`WRITE`) | `upstream` (`CANONICAL`) | `origin` | `upstream` (`<user>:<branch>`) |
| **Dual-Remote Mirror** | Canonical repo | `mirror` / `<internal-org>` | `origin` & `mirror` | Canonical first, then mirror |

Check repository permissions and create forks non-interactively (always pass `--clone=false` so `gh repo fork` never hangs on a clone prompt):

```bash
USER=$(gh api user --jq .login)
gh repo view <owner>/<repo> --json viewerPermission,defaultBranchRef

# Create fork headlessly if viewerPermission is READ / TRIAGE / NONE
gh repo fork <owner>/<repo> --clone=false --remote=true --remote-name=fork

# Sync branch with upstream main and open a cross-repo PR
git fetch upstream
git checkout -B chore/my-feature upstream/main
git push -u fork chore/my-feature
gh pr create --repo <owner>/<repo> --base main --head "${USER}:chore/my-feature" \
  --title "chore: descriptive PR title"
```

When mirroring changes to an internal staging fork (`<internal-org>/<mirrored-repo>`), push to `mirror` after opening the canonical PR and cite the canonical PR URL. On offline or non-GitHub hosts (GitLab, Gitea, cgit), `agyis onboard` falls back to pushing `origin` and prints the manual merge-request instructions.

---

## 6. Database Port 5432 Collision Check (Prisma `P1000`)

On multi-project workstations, a foreign Docker container (e.g., `<backend-db-container>`) frequently holds host port `5432`, causing unrelated projects (e.g., `<client-web-repo>`) to fail local migrations or tests with Prisma `P1000`.

Check and rebind `.env` automatically using the zero-dependency helper shipped in `db-ops`:

```bash
# Audit port 5432 ownership across Docker and host sockets
python3 harness/skills/db-ops/scripts/detect_port_collision.py --check --json

# Rebind POSTGRES_PORT and DATABASE_URL in .env to a free port in 5432..5442
python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env
```

---

## 7. Post-Onboarding Operator Checklist

- [ ] Legacy `.agent/` directory is absent (`test ! -d .agent`) and any pre-migration backup in `.agents/archive/` is gitignored.
- [ ] Build caches (`.next/`, `.turbo/`, `node_modules/.cache/`) were purged prior to running verification tests.
- [ ] `agyis skills --prune-duplicates --dry-run` reports zero shadowed global skills in `.agents/skills/`.
- [ ] `<workspace>/.agents/agents/` contains zero copied custom `.md` agents causing sync or tool-allowlist drift (`agyis agents`).
- [ ] `AGENTS.md` preserves existing repo rules alongside `<!-- Added by AGYIS-HARNESS -->` delimiters (`agyis rules --lint`).
- [ ] Backend/fullstack services pass `detect_port_collision.py --check`.
- [ ] Project-native tests pass cleanly before opening or merging the onboarding PR.
