<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness — Canonical User & Operator Guide

### **Build at the speed of thought. Stay in the pilot's seat.**

**Target Audience**: Programmers, Vibecoders, Operators, and Teams Running Google Antigravity™  
**Ecosystem**: **Agyis Harness** is the flagship deterministic runtime in the broader **Agyis** ecosystem.  
**Version**: `2.3.0-dev0` (`2026-12-31`)  
**Supported Stack**: Antigravity Desktop `v2.43.1` (`v2.34+` compat; Workspace Trust, Custom Themes `/theme`, Read-Only MCP Auto-Approval & `antigravity-file://` file entrypoints) · `agy v1.6.4` · `IDE v2.10.0` · `REA v6.9.0` · CPython `>=3.12` (`3.14` via `uv`) · Gemini 4 & Helium (`512k`/`1M`)  
**Empirical Model Routing (`cc5e97c2`)**: **`Gemini Helium Medium`** is the top quota-efficiency workhorse; skip **`Gemini 4 Carbon`** (undisclosed `3x` Antigravity surcharge — `4x` Neon / `8x` Helium) and rely on **`Gemini 4 Neon (High / XHigh)`** for hard problems; Paid Pro **`3P`** shares a `$2.50/$5.00` pool.  
**Primary CLI Entrypoint**: `agyis`

---

## 1. Install & Verify Your Workstation

Install **Agyis Harness** globally as a zero-dependency CLI and Antigravity plugin, then audit your machine.

**Option A — Guided Agent Install (recommended)**: paste this into Antigravity, Claude Code, Codex, or OpenCode:

```text
Install and set up Agyis Harness from https://github.com/kuasha420/agyis-harness following INSTALL.md.
```

**Option B — Terminal 1-Liner** (POSIX fail-closed installer, verifies `SHA256SUMS.txt` and auto-manages CPython `>=3.12` via `uv`):

```bash
curl -fsSL https://kuasha420.github.io/agyis-harness/install.sh | sh

# Or manual uv fallback (zero curl | sh)
uv tool install --python ">=3.12" git+https://github.com/kuasha420/agyis-harness.git
agyis install --global --all-surfaces

# Option C: Frozen release wheel from a local checkout (all surfaces)
./agyis install --global --wheel --all-surfaces

# Verify runtimes, hook runners, feature flags & database port 5432 collisions
# If agyis is missing from PATH: uv tool update-shell or export PATH="$HOME/.local/bin:$PATH"
agyis doctor                 # Core required: python >=3.12 (via uv), uv, git; matrix.json tools are optional
agyis doctor --heal          # Safe zero-sudo healing (uv CPython 3.14 / >=3.12); keeps agyis-sync.service opt-in
agyis doctor --rea           # Optional: audit Reverse Engineer Anything (REA v6.9.0) toolchain
agyis doctor --cua           # Optional: audit Cua Driver desktop QA prerequisites
agyis status --widget        # Live readiness, runway gauge, skills & active delegates
```

`agyis install` performs a non-destructive merge of `mcp_config.json`, `hooks.json`, and `AGENTS.md` with `.pre-agyis.<ts>.bak` backups (preserving `0600` permissions on `mcp_config.json`).

> **Reload Antigravity Desktop** (`Cmd/Ctrl+Shift+P` → **Reload Window**, or restart Desktop) after install so newly installed hooks, skills, themes, sidecar, and MCP tools load.

### How Agyis Layers Stay Clean (3-Tier Precedence)
1. **Workspace Local (`.agents/`)** — Highest precedence: project-specific stack rules (`AGENTS.md`), project-only skills, and local workspace CLI extensions (`agyis ext`).
2. **Workstation User (`~/.gemini/config/`, `~/.gemini/antigravity/`)** — Personal preferences, credentials, and standalone user skills.
3. **Global Agyis Plugin (`~/.gemini/config/plugins/agyis-harness/`)** — Ships **5** `hooks.json` blocks (**8** Python modules / **9** member checks), **Agyis Codex v2** (`PSL-INV-001`–`008` + on-demand `PSL-RE-001`), **31** modular skills (`5` `agyis-*` core/stack/test + `26` operational, all `<=130` lines), **1** sidecar (`fleet_board`), **0** custom `.md` agents, **9** built-in role-pinned playbooks, and **6** opt-in Desktop themes across **3** paired eras (`Orbital Aegis`, `Crimson Regent`, `Phosphor X-Ray`), backed by **34** logical CLI commands (**34** CLI subparsers).

---

## 2. Onboard Any Repository

Navigate to any repository — greenfield or multi-year brownfield — and run a single command:

```bash
cd /path/to/your-project

# Standard onboarding (non-rollback by default): auto-detects stack/role, purges build caches, migrates .agent/, deduplicates skills
agyis onboard .

# Isolate onboarding onto a feature branch, register in Antigravity Desktop, or run strict clean-HEAD verification
agyis onboard . --create-branch chore/agyis-onboard --ensure-project
agyis onboard . --verify                  # Strict clean-HEAD rollback on verification failure
agyis onboard . --allow-dirty             # Proceed on dirty tree (saves tracked diff patch)

# Configure Ring 4 Cloud Remote Agents (.agents/environment.json + optional Surface 4B hooks)
agyis onboard . --remote-agent --emit-4b-hooks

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
- **9 Built-In Role-Pinned Playbooks (`0` Custom `.md` Agents)**: Roles (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm_orchestrator`) load progressively from `specialist-roles` on built-in `self` / `research` subagents — zero `.agents/agents/*.md` sync drift across `v2.34+`–`v2.43+`.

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

## 5. Inspect Context & Fleet with Trajectory Debug View & Watchtower v2 (`agyis gui`)

See live token utilization, burn velocity, compaction checkpoints, subagent trees, and multi-host fleet telemetry directly while you work:

```bash
# Standalone localhost Trajectory Playback & Watchtower v2 server (default: http://127.0.0.1:40624)
agyis gui                         # Launch standalone server (/ playback, /watchtower observatory)
agyis gui --server --json         # Emit JSON startup status for automation
agyis gui --watchtower --json     # Emit bounded watchtower.v2 JSON snapshot (incl. fleet_cloud)

# Antigravity v2.40.0+ stdio MCP App sidebar preview (ui://agyis/hud.html)
agyis gui --mcp                   # Optional: --brain-dir <path>, --mcp-dev-html <path>
```

### Holistic Watchtower Refresh (`/watchtower` & Regent Cockpit)
Both the read-only `:40624/watchtower` web observatory (`Alt+1–6`) and the Regent Cockpit MCP App sidebar (`ui://agyis/hud.html`, `Alt+1–7`) share the refreshed layout, live Topology rollups, and Regent design tokens:
- **`Pulse & DAG` (`data-tab="fleet"`) vs `Fleet & Cloud` (`data-tab="fleet_cloud"`)**: In the wire DOM attributes, `data-tab="fleet"` maps to **`Pulse & DAG`** (focused on `$0`-token live triage `P0`/`P1`/`P2`/`Retired`, Barrier DAG, and Local Subagents & Sessions), while `data-tab="fleet_cloud"` maps to **`Fleet & Cloud`** (surfacing the unified Fleet-of-Swarms Topology / Live Map Summary, Shared Quota & 3P `300s`-TTL / `fork` cold-prefill governance, Ring 3 physical nodes in `fleet_nodes.json` with `scaleX()` CPU/RAM/DSK micro-bars, and Ring 4A/4B Cloud Jobs + Operator Ledger Gate 2 outcomes in `jobs.db`).
- **6 Top KPI Tiles (KPI #6 `Active Sessions`)**: `Conversations`, `RE Named`, `Open Unknowns`, `MCP Saved`, `Obligations`, and **`Active Sessions`** (`fleet_active_count` — conversations/subagents active within `900s`).
- **Live Read-Only `board_summary` + `sub_swarms` Rollup**: Strictly read-only, fail-open rollups of persistent WAL `board.db` (`active_fleets`, `working_members`, `latest_fleet_title`) and local Desktop/CLI `.system_generated/swarm/` state (`active_subswarms`, `active_subworkers`, per-swarm chips) — zero synthetic devices or jobs.
- **Persistent `Open Fleet Board` Header Pill**: Pinned in both `:40624/watchtower` and Regent Cockpit headers with a live status dot and `<F>F · <S>S` (plus `<online>/<total>` nodes) badge linking directly to `sidecar://agyis-harness/fleet_board/`.
- **Phosphor X-Ray Default, Era Switcher & Motion**: In v2.2 "X-Ray", Watchtower v2 and Cockpit default to **Phosphor X-Ray** (**Radiograph Obsidian** dark / **Clinical Lightbox** `data-theme="light"`), with **Crimson Regent** and **Orbital Aegis** switchable (while the RE Overlay remains permanently **Crimson Regent** per `ADR-036`), full `prefers-reduced-motion: reduce` support, zero-`innerHTML` DOM construction, and the playful **Vibe / Focus Load** gauge (`calm`/`elevated`/`singularity` pinnable tooltip card) intact.

> **Feature-Flag Boundary**: Both localhost **Trajectory Debug View** (`agyis gui`) and the `v2.40.0+` sidebar MCP App (`agyis gui --mcp`) are **GA default-ON** across channels (`interactive_cockpit_mcp` and `watchtower_v2`, overridable via `agyis flags disable <flag>`).

---

## 6. Fleet-of-Swarms & Cross-Host Steering (`/fleet`)

Orchestrate multi-device Ring 3 SSH nodes and Ring 4 cloud agents from a shared coordinator-hosted Fleet Board (`board.db`), delegate nested `/swarm` leads on remote hosts, and steer live conversations across hosts with D6-sanitized batons:

### Onboard Ring 3 Nodes (Zero `knot-mesh` Required)

Standalone Ring 3 SSH onboarding works across **Linux, macOS Apple Silicon, and Windows 11** with **zero `knot-mesh` dependency**, transport-aware dispatch (`headless_stream` vs `visible`), and fail-open LAN mDNS/Bonjour + SSH diagnostics:

```bash
agyis fleet onboard                                     # Auto-probe local anchor & discover SSH/Tailscale peers
agyis fleet node discover                               # Inspect candidate peers without mutating fleet.json
agyis fleet node {add,list,remove,enable,disable,refresh} # Manage nodes without editing fleet.json manually
```

```bash
# 1. Start a Fleet Board session (emits the persistent Open Fleet Board UI pill)
agyis fleet start --title "Wave 10 Multi-Host Sprint" --repo /path/to/repo

# 2. Spawn a remote nested /swarm lead (role="lead" implies nested_swarm; pushes local swarm rollups over -R tunnel)
agyis fleet add backend-lead --node node-a --role lead --nested-swarm --workspace share \
  --brief "Coordinate parser and test slices on node-a and report @coordinator [done]."

# 3. Discover live native local swarms & Desktop/CLI conversation threads on any node ($0 tokens)
agyis fleet swarms node-a --active-only --json
agyis fleet threads node-a --surface all --limit 25 --json

# 4. Steer an existing remote lead or swarm worker via D6-sanitized [CROSSTALK-V1] sidecar baton
agyis fleet send node-a <cid> "Focus on the failing parser fixture first." --dry-run
agyis fleet send node-a <cid> "Focus on the failing parser fixture first." --include-checkpoint

# 5. Stream a sanitized SSH-stdin handoff baton (new remote thread or steer existing --to-cid)
agyis fleet handoff node-a --brief "Resume cleanroom verification on <host>." --include-checkpoint --mode auto
agyis fleet handoff node-a --to-cid <cid> --brief "Attach updated spec artifact and re-run Gate 2."
```

- **Nested Leads (`role="lead"` / `nested_swarm`)**: Assigning `role="lead"` (or `--nested-swarm`) auto-prefixes Turn 1 with `/swarm ` while keeping the public board brief clean, and starts the zero-token `subswarm_watcher` so remote `.system_generated/swarm/` rollups stream straight into the Fleet & Swarm Summary UI and Watchtower `Fleet & Cloud` tab.
- **Persistent `Open Fleet Board` Workflow**: Launch or inspect the native Fleet Board Aux Pane (`sidecar://agyis-harness/fleet_board/`) at any time from the persistent `Open Fleet Board` header pill in Watchtower v2 (`:40624`) or Regent Cockpit, or from the `Open the Fleet UI` pill printed by `agyis fleet start` and `agyis fleet board-status`.

---

## 7. Long Sessions & Marathon Continuity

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

## 8. Cleanroom Reverse Engineering (`16` `agyis re` Subcommands)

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

## 9. Feature Flags, Safe Upgrades & Optional Telemetry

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
agyis upgrade --rollback         # Instant rollback from persistent ~/.local/share/agyis/upgrade_history.json
agyis upgrade --auto             # Non-interactive upgrade (skips active sessions <600s or dirty checkouts)
agyis upgrade --service install  # Optional daily background upgrade timer (Linux systemd / macOS LaunchAgent com.agyis.upgrade)
```
*(Dev-symlink installs warn explicitly if your local git branch or channel diverges from the requested upgrade target.)*

### Local & Optional Self-Hosted Telemetry
Local transcript extraction (`agyis audit extract`), fleet token-ROI audits (`agyis audit fleet-tokens`), and `agyis sync` all run in **local-only mode out of the box** (no Hub required). On Linux, `agyis sync --service install` writes, enables, and immediately starts `agyis-sync.service`; on macOS, it installs and starts LaunchAgent `com.agyis.sync` (with headless `user/<uid>` fallback). For optional self-hosted/team hub sync, see **[Telemetry Setup, Daemon & Fleet Sync](runbooks/telemetry-and-fleet.md)** (`agyis auth login --gh`).

---

## 10. Quick Troubleshooting & Reference Map

| Symptom | Fast Fix |
| :--- | :--- |
| **Stop hook blocks completion** | Run `agyis test` (or native repo tests) to clear code edits; run `agyis verify --spec` after `docs/specs/` edits. |
| **Python / runtime warnings** | Run `agyis doctor --heal` to provision hermetic CPython `3.14` (`>=3.12`) via `uv`. |
| **Port `5432` DB collision** | Run `detect_port_collision.py --find-free --rebind --env .env` ([onboarding runbook](runbooks/repo-onboarding.md#6-database-port-5432-collision-check-prisma-p1000)). |
| **High per-turn prompt bloat** | Run `agyis skills --prune-duplicates` and `agyis rules --dedup`. |
| **Stale worktrees or checkpoints** | Run `agyis clean --checkpoints --worktrees` ([git hygiene runbook](runbooks/git-and-worktree-hygiene.md)). |
| **MCP sidebar HUD says disabled** | Use always-on `agyis gui` for localhost Trajectory Debug View, or run `agyis flags enable interactive_cockpit_mcp`. |

**Explore More**: **[Documentation Hub](README.md)** · **[Consolidated 34-Command CLI Palette](official-specs/cli-palette.md)** · **[Developer Guide](developer_guide.md)** · **[Lifecycle Hooks](official-specs/lifecycle-hooks.md)** · **[Platform Surfaces](official-specs/platform-surface-mapping.md)** · **[Testing Contracts](official-specs/testing-contracts.md)** · **[Empirical Baselines](taxonomy/empirical-baselines.md)** · **[ADR Registry](adr/README.md)**

---

*Google Antigravity™ is a trademark of Google LLC. Agyis Harness is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Google LLC.*
