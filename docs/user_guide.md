<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness — Canonical User & Operator Guide

**Target Audience**: Programmers, Vibecoders, Operators, and Teams Running Google Antigravity™  
**Version**: `2.0.3` (`2026-12-20`)  
**Supported Stack**: Antigravity Desktop `v2.42.0` (`v2.34+` compat; certified multi-hour swarm baseline incl. `2.41.2` `"Authentication expired"` mid-session fix & `2.41.0–2.41.1` DB/restart fixes) · `agy v1.6.1` · `IDE v2.10.0` · `REA v6.9.0` · CPython `>=3.12` (`3.14` via `uv`) · Gemini 4 (`512k`/`1M`)  
**Empirical Model Routing (`cc5e97c2`)**: **`Gemini Helium Medium`** is the top quota-efficiency workhorse; skip **`Gemini 4 Carbon`** (undisclosed `3x` Antigravity surcharge — `4x` Neon / `8x` Helium) and rely on **`Gemini 4 Neon (High / XHigh)`** for hard problems; Paid Pro **`3P`** shares a `$2.50/$5.00` pool.  
**Primary CLI Entrypoint**: `agyis`

---

## 1. Install & Verify Your Workstation

Install **Agyis Harness** globally as a zero-dependency CLI and Antigravity plugin, then audit your machine:

```bash
# Option A: Standalone zero-clone install (recommended for daily users)
uv tool install git+https://github.com/kuasha420/agyis-harness.git
agyis install --global

# Option B: Frozen release wheel from a local checkout (all surfaces)
./agyis install --global --wheel --all-surfaces

# Verify runtimes, hook runners, feature flags & database port 5432 collisions
agyis doctor
agyis doctor --heal          # Safe zero-sudo user-space healing (uv CPython 3.14 / >=3.12)
agyis doctor --rea           # Optional: audit Reverse Engineer Anything (REA v6.9.0) toolchain
agyis doctor --cua           # Optional: audit Cua Driver desktop QA prerequisites
agyis status --widget        # Live readiness, runway gauge, skills & active delegates
```

### How Agyis Layers Stay Clean (3-Tier Precedence)
1. **Workspace Local (`.agents/`)** — Highest precedence: project-specific stack rules (`AGENTS.md`), project-only skills, and local workspace CLI extensions (`agyis ext`).
2. **Workstation User (`~/.gemini/config/`, `~/.gemini/antigravity/`)** — Personal preferences, credentials, and standalone user skills.
3. **Global Agyis Plugin (`~/.gemini/config/plugins/agyis-harness/`)** — Ships **7** `hooks.json` blocks (**8** `doctor` runner checks), **Agyis Codex v2** (`PSL-INV-001`–`008` + on-demand `PSL-RE-001`), **34** modular skills (`12` `agyis-*` core/stack/test + `22` operational, all `<=130` lines), **0** custom `.md` agents, and **9** built-in role-pinned playbooks, backed by **30** logical CLI commands (**30** CLI subparsers).

---

## 2. Onboard Any Repository

Navigate to any repository — greenfield or multi-year brownfield — and run a single command:

```bash
cd /path/to/your-project

# Standard onboarding: auto-detects stack/role, purges build caches, migrates .agent/, deduplicates skills
agyis onboard .

# Isolate onboarding onto a feature branch and register in Antigravity Desktop
agyis onboard . --create-branch chore/agyis-onboard --ensure-project

# Target a monorepo subproject or explicit stack/role
agyis onboard . --subproject services/billing --lang typescript --role backend

# Preview safely with zero disk or git changes
agyis onboard . --dry-run --json
```

Useful day-two hygiene commands:
- `agyis onboard . --refresh`: Compact maintenance pass when updating an already-onboarded repo.
- `agyis project list` / `agyis project ensure . --update`: Keep Antigravity Desktop workspace registrations clean.
- `agyis skills --prune-duplicates` & `agyis rules --lint` / `--dedup`: Remove redundant workspace copies (~4,500 tokens/turn saved).
- `agyis clean --all`: Prune expired checkpoints, dead worktrees, merged ephemeral branches, and stale scratch files.

> Detailed human runbooks: **[Repository Onboarding & Agent Boundaries](runbooks/repo-onboarding.md)** · **[Git, Worktree & Dirty-Tree Hygiene](runbooks/git-and-worktree-hygiene.md)**

---

## 3. Pilot with Cockpit Director

**Agyis Cockpit** keeps your main conversation clean as an **Air Traffic Control Tower** so you stay focused on architecture, taste, and product decisions while specialist delegates build, review, commit, and verify in isolated contexts:

```bash
agyis cockpit status              # Runway gauge, git status, active delegates & checkpoints
agyis cockpit route feature       # Dispatch briefing for any of the 12 routes (A–L or alias)
agyis cockpit verify              # Check that the coordinator kept product code clean
agyis agents prompt reviewer      # Emit a Turn-0 [AGYIS-ROLE: reviewer] playbook prompt
agyis subagents --liveness        # Confirm real delegate heartbeats & context zones
```

- **12 Canonical Workflow Routes (`A–L`)**: Route bug investigations (`rca`), new features (`feature`), single-phase builds (`builder`), multi-module overhauls (`overhaul`), golden merges, fuzzing, and dual-auditor victory sign-off (`victory`).
- **6-Stage Verification Ladder (`Author != Verifier`)**: `Planner -> Builder -> Reviewer -> Custodian -> Auditor -> Archival`. Builders never certify their own diffs; read-only reviewers and victory auditors verify independently before work promotes.
- **9 Built-In Role-Pinned Playbooks (`0` Custom `.md` Agents)**: Roles (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm_orchestrator`) load progressively from `specialist-roles` on built-in `self` / `research` subagents — zero `.agents/agents/*.md` sync drift across `v2.34+`–`v2.41+`.

> Full operational contract: **[Cockpit Flight Director Living Contract](official-specs/cockpit-director.md)** · **[Built-In Role Playbooks](official-specs/custom-agents.md)**

---

## 4. Guardrails You Notice (Automatically Enforced)

Agyis enforces **Agyis Codex v2** (`PSL-INV-001`–`008`) deterministically outside the model's context window so you spend zero prompt tokens nagging the agent:

- **No More Context Floods**: Succeeding terminal dumps `>2KB` and file reads `>32KB` are compacted cleanly while **errors and non-zero exits stay 100% verbatim** so debugging never loses a single traceback line.
- **No Benign Shell Panics or Broken Subshells**: Interactive pagers (`PAGER=cat`), empty-match `grep`/`diff` probes (`|| [ $? -eq 1 ]`), SSH timeouts, user `PATH` shims, and hermetic `uv` CPython `>=3.12` (`3.14`) are handled automatically.
- **No Infinite Loops or Log Polling**: Identical repeated tool calls (`>=3`) and background task-log polling loops are blocked in favor of Antigravity's native reactive wakeups.
- **No Accidental File Clobbering**: Unresolved git conflict markers, catastrophic full-file shrinks, and non-monotonic deletes in `CHANGELOG.md` or ledgers are caught before touching disk.
- **Real Verification Before "Done!"**: Agents cannot declare completion with unverified edits. Run `agyis test` (or `--diff` / `--mutation --staged`) to clear code edits, `agyis verify --spec` for cleanroom specs, and `agyis verify --anti-synthetic` + `agyis audit aff --tests` to catch tautological tests and architecture drift.
- **Scaled Context Runway (`512k` / `1M` / `256k`)**: Advisories scale proportionally (`70%` amber / `90%` red; soft checkpoint step horizon `80` / `160` / `320`) so long Gemini 4 sessions converge gracefully instead of hitting a sudden cliff.

*Ephemeral hook state lives safely outside your repo at `/tmp/agyis_harness_state_{uid}` (override via `AGYIS_HARNESS_STATE_DIR` or lower-priority `PLUGIN_DATA`). Full wire schema: **[Lifecycle Hooks Contract](official-specs/lifecycle-hooks.md)**.*

---

## 5. Inspect Context with Trajectory Debug View (`agyis gui`)

See live token utilization, burn velocity, compaction checkpoints, and subagent trees directly while you work:

```bash
# Always-on localhost Trajectory Debug View (Antigravity Desktop)
agyis gui --install-launcher      # Opt-in desktop launcher override (--remote-debugging-port=0)
# Restart Antigravity completely from your desktop launcher after installing the override
agyis gui --service install       # Optional: auto-unlock Trajectory Debug View systemd service
agyis gui                         # Open Trajectory Debug View (--toggle, --devtools, --no-popup)

# Antigravity v2.40.0+ stdio MCP App sidebar preview (ui://agyis/hud.html)
agyis gui --mcp
```

> **Feature-Flag Boundary**: Localhost **Trajectory Debug View** (`agyis gui`) is **always ON** across every channel. The `v2.40.0+` sidebar MCP App (`agyis gui --mcp`) is governed by the `interactive_cockpit_mcp` feature flag — **ON** by default on `rc`/`dev` channels and **OFF** by default on `stable` GA (`agyis flags enable interactive_cockpit_mcp` to opt in on `stable`).

---

## 6. Long Sessions & Marathon Continuity

Run multi-hour or multi-day builds without losing state to compaction, quota limits, or breaks:

```bash
# Zero-pause pre-compaction prep: refreshes checkpoint markdown + atomic .wakeup_<cid>.json
agyis checkpoint prep --note "Finish Wave 5C docs, then run Gate 2 audit"

# Summarize any session or checkpoint range (add --tokens for Fleet Token-ROI & cache hit)
agyis summarize --checkpoint latest --tokens

# Sanitized cross-thread or cross-project baton handoff (use --reset-custody for a fresh wave)
agyis crosstalk handoff --new --title "Wave 6" --summary "..." --task "..." --send
agyis crosstalk handoff --to <project> --reset-custody --dry-run
```

- **Zero-Kill Overnight `/pause` & `/resume`**: Suspend live agent fleets cleanly with `/pause` (`pause_gate.json` + `[PARK_ACK]`) and reattach hours later with `/resume` — zero lost edits or dead subagent rework.
- **Zero-Leak Batons**: `/crosstalk` automatically scrubs secrets, tokens, and local home paths before creating successor threads and never exposes conversation deletion.

---

## 7. Cleanroom Reverse Engineering (`16` `agyis re` Subcommands)

For opt-in binary analysis and cleanroom reconstruction under `PSL-RE-001` (`re-ops`), Agyis isolates all proprietary artifacts inside `.dirtyroom/` and accelerates Ghidra queries via disk caching, warm MCP daemon routing, and zero-copy direct mounts:

```bash
agyis doctor --rea                          # Audit JDK 21+, Ghidra, REA v6.9.0, objdump & tshark
agyis re init . --project TargetApp         # Scaffold quarantined .dirtyroom/ & dirtyroom symlink
agyis re patch-rea --apply                  # Enable zero-copy Ghidra direct mount (-noanalysis -readOnly)
agyis re pre-analyze ./target.bin           # One-time headless analysis + SQLite symbol index
agyis re daemon start && agyis re prime --top 25
agyis re find "Auth"                        # <2ms SQLite symbol/string/RTTI search
agyis re scan --bytes "48 8B ?? 00"         # Bounded byte, ModRM displacement & vtable scanner (16th subcommand)
agyis re decompile HandleAuth               # Tier 1 cache (<5ms) -> Tier 2 daemon (<0.8s) -> Tier 3 CLI
agyis verify --spec && agyis verify         # Verify cleanroom docs/specs/ & REA 6.9.0 obligation ledger
```

> Complete `16`-subcommand workflow (`status`, `init`, `patch-rea`, `pre-analyze`, `find`, `decompile`, `scan`, `pcap`, `disasm`, `xrefs`, `addr`, `cache`, `daemon`, `seed`, `prime`, `clean`): **[Dirty-Room Operations Runbook](runbooks/dirtyroom-operations.md)**

---

## 8. Feature Flags, Safe Upgrades & Optional Telemetry

### Feature Flags (`agyis flags`)
Manage post-2.0 preview tracks deterministically across `stable`, `rc`, and `dev` channels (`AGYIS_FEATURE_<NAME>` > `AGYIS_FEATURES` > workspace `.agyis/config.json` > global `~/.config/agyis/config.json` > channel default):

```bash
agyis flags list                                          # Inspect effective states & sources
agyis flags enable interactive_cockpit_mcp --scope global # Opt into MCP sidebar HUD on stable
agyis flags disable watchtower_v2 --scope workspace       # Override for a single repo
agyis flags reset interactive_cockpit_mcp                 # Return to channel default
```

### Safe Upgrades & Instant Rollbacks (`agyis upgrade`)
```bash
agyis upgrade --check            # Check verified GitHub releases (SHA256SUMS.txt) or clean dev git checkout
agyis upgrade                    # Upgrade on active channel (--channel auto|stable|rc|dev, --plugins)
agyis upgrade --rollback         # Instant rollback to prior known-good version in upgrade_history.json
agyis upgrade --auto             # Non-interactive upgrade (skips active sessions <600s or dirty checkouts)
agyis upgrade --service install  # Optional daily background upgrade systemd user timer
```

### Local & Optional Self-Hosted Telemetry
Local transcript extraction (`agyis audit extract`) and fleet token-ROI audits (`agyis audit fleet-tokens`) work 100% offline. If you run an optional self-hosted/team telemetry hub, see **[Telemetry Setup, Daemon & Fleet Sync](runbooks/telemetry-and-fleet.md)** (`agyis auth login --gh`, `agyis sync --service install`).

---

## 9. Quick Troubleshooting & Reference Map

| Symptom | Fast Fix |
| :--- | :--- |
| **Stop hook blocks completion** | Run `agyis test` (or native repo tests) to clear code edits; run `agyis verify --spec` after `docs/specs/` edits. |
| **Python / runtime warnings** | Run `agyis doctor --heal` to provision hermetic CPython `3.14` (`>=3.12`) via `uv`. |
| **Port `5432` DB collision** | Run `detect_port_collision.py --find-free --rebind --env .env` ([onboarding runbook](runbooks/repo-onboarding.md#6-database-port-5432-collision-check-prisma-p1000)). |
| **High per-turn prompt bloat** | Run `agyis skills --prune-duplicates` and `agyis rules --dedup`. |
| **Stale worktrees or checkpoints** | Run `agyis clean --checkpoints --worktrees` ([git hygiene runbook](runbooks/git-and-worktree-hygiene.md)). |
| **MCP sidebar HUD says disabled** | Use always-on `agyis gui` for localhost Trajectory Debug View, or run `agyis flags enable interactive_cockpit_mcp`. |

**Explore More**: **[Documentation Hub](README.md)** · **[Consolidated 30-Command CLI Palette](official-specs/cli-palette.md)** · **[Developer Guide](developer_guide.md)** · **[Lifecycle Hooks](official-specs/lifecycle-hooks.md)** · **[Platform Surfaces](official-specs/platform-surface-mapping.md)** · **[Testing Contracts](official-specs/testing-contracts.md)** · **[Empirical Baselines](taxonomy/empirical-baselines.md)** · **[ADR Registry](adr/README.md)**
