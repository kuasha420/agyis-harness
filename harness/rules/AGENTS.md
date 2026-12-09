<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

<!-- Inherits Universal Invariants from Global Plugin: PSL-INV-001 through PSL-INV-008 (plus on-demand PSL-RE-001) -->

# Empirical Agent Rules: Agyis Harness Guidelines

These operational rules govern cognitive behavior and human-in-the-loop alignment for **agyis-harness** (formerly `psl-agy-harness`). Deterministic environment guarantees (CPython >= 3.12 with `3.14` recommended via `uv`, pager normalization, surgical grep/diff exit sanitization, output compaction, and compaction runway advisories) are enforced transparently by harness hooks.

---

## 1. Explicit Project Command Dictionary (The Victory Pattern)
*Explicit CLI palettes yield 10x lower human intervention rates:*

```bash
# 🧪 Verification & Testing (Hermetic, 2,895 tests, sub-second modules)
./agyis test                                   # Run complete project test suite (~24s full suite, <1.0s modules)
python3 -m harness.cli test                    # Run complete project test suite
agyis verify --spec                            # Verify cleanroom specifications in docs/specs/**
agyis verify --anti-synthetic                  # Audit test suite for anti-synthetic smells (SM001-SM006)
agyis verify                                   # Formally verify typed cleanroom obligations against evidence
python3 -m unittest discover -s tests -v        # Standard unittest runner

# 🩺 Environment Diagnostics, Auto-Healing & Port Collision
agyis doctor                                   # Audit 3-tier runtime matrix, AFF & port 5432 collisions
agyis doctor --heal                            # Safe zero-sudo user-space repair
agyis doctor --cua                             # Audit optional Cua Driver desktop QA & 4-surface MCP config (--heal registers)
agyis status [--widget]                        # Print harness health, hooks, horizon, telemetry & <agent-embed> board
python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env # Auto-rebind DB port collision

# 🚀 Turnkey Workspace Onboarding & Scaffolding
agyis onboard [path] [flags]                   # Golden path onboarding (--diagnose, --report, --submit-issue, --widget)
agyis onboard . --create-branch chore/onboard  # Onboard target repository in isolated git branch
agyis onboard . --allow-dirty                  # Proceed safely on dirty tree with pre-onboard safety patch
agyis onboard . --skills db-ops,remote-ops     # Explicitly provision specialist skills override
agyis onboard . --ensure-project               # Onboard and idempotently register/upgrade workspace in projects/*.json
agyis project list                             # List workspaces registered in <config_dir>/projects/*.json
agyis project ensure [path] [--update] [--dry-run] # Register or upgrade workspace in Antigravity desktop registry
agyis init [path] [-s <stack>] [-r <role>]     # Initialize workspace project with stack skills & tagged rules
agyis harmonize [path] [--dry-run|--apply]     # Harmonize legacy .agent/ directories into modern .agents/

# 🪝 Lifecycle Hooks Dispatcher
python3 -m harness.cli hook command-safety     # PreToolUse terminal safety, #93 anti-clobber & #67 memory/concurrency semaphore
python3 -m harness.cli hook anti-loop          # PreToolUse redundant call breaker
python3 -m harness.cli hook compactor          # PostToolUse 2KB/32KB output compactor
python3 -m harness.cli hook anti-drift         # PreToolUse plan boundary, #93 anti-clobber & auditor write guard
python3 -m harness.cli hook token-proximity-guard # PreToolUse attention horizon token guard (256k/512k/1M)
python3 -m harness.cli hook pre-invocation     # PreInvocation runway & scaled step horizon (80/160/320) advisory
python3 -m harness.cli hook completion-fence   # Stop gate verification fence (code_dirty/spec_dirty & native subagent truth)

# 📊 Empirical Telemetry Laboratory & Background Daemon
./agyis sync                                   # Audit & synchronize active session into telemetry.db
agyis sync --service install                   # Install background telemetry systemd user daemon (ADR-030)
agyis sync --service status                    # Check background telemetry sync daemon status
agyis sync --service start                     # Start background telemetry sync daemon
agyis sync --service stop                      # Stop background telemetry sync daemon
./agyis audit deep                             # Dissect titan sessions (>=1k steps) & trajectories
./agyis audit volume                           # Analyze tool & command volume distributions
./agyis audit prune --days <N> [--vacuum]      # Prune older telemetry sessions & reclaim disk space (Phase 22)
python3 -m harness.cli audit all               # Run full extraction, classification & summary (source checkout)
python3 -m harness.cli audit extract           # Ingest ~/.gemini/antigravity transcripts to telemetry.db
python3 -m harness.cli audit classify          # Categorize trajectories into WHAT_WORKED / WHAT_FAILED
python3 -m harness.cli audit inventory         # Catalog plugins, skills, hooks & MCP servers
agyis audit certify                            # Run full suite, AFF & doctor audit, issue signed audit_verdict.json
agyis audit verdict                            # Inspect active out-of-band auditor clearance status (Gate 2)
agyis audit aff                                # Audit architectural fitness, boundary violations & structural debt
agyis audit sync-check                         # Audit manifest versions, live test counts, tools & empirical baselines

# 🧩 Skills, Rules & Built-In Role Playbooks
agyis skills                                   # List installed modular skills & triggers (37 skills incl. summarize, onboard, specialist-roles, computer-use-ops)
agyis skills --prune-duplicates                # Prune redundant workspace skills shadowing global plugin
agyis skills --prune-duplicates --dry-run      # Preview duplicate skill pruning without mutating disk
agyis rules --lint                             # Lint agent rule files for duplicates & rule echoes
agyis rules --dedup                            # Harmonize & deduplicate redundant rule declarations
agyis agents                                   # List 9 built-in role-pinned playbooks (0 shipped custom .md agents)
agyis agents prompt <role>                     # Emit [AGYIS-ROLE: <role>] Turn-0 prompt for built-in self/research/run_workflow
agyis subagents [--json]                       # Live active subagents status table & context health gauges
agyis subagents --liveness [--stale-threshold N] # Sub-second delegate heartbeat liveness inspection & state audit

# 🖥️ Electron GUI DevTools & Trajectory Debugging (ADR-014)
agyis gui                                      # Unlock Trajectory Debug View via live CDP WebSocket
agyis gui --devtools                           # Inspect DevToolsActivePort and print Chrome Inspect URLs
agyis gui --no-popup                           # Prime DevTools flags and hotkeys (F12, Ctrl+Shift+T) without auto-popup
agyis gui --toggle                             # Toggle Trajectory Debug View open/closed
agyis gui --service restart                    # Manage/restart background Trajectory HUD systemd unit
agyis gui --install-launcher                   # Install desktop launcher primed with Antigravity DevTools flags

# 🛫 Cockpit Flight Director & Subagent Router (PSL-SPEC-2026-COCKPIT-DIRECTOR-001)
agyis cockpit status                           # Print flight deck health, tokens, active subagents & git state
agyis cockpit route <letter|alias>             # Print dispatch briefing & transition payload (e.g. agyis cockpit route A / rca)
agyis cockpit verify [--allow-dirty]           # Audit active session against the 5 flight director invariants
agyis checkpoint [status|generate|create|verify|prune] # Carrier-grade pre-compaction state capture & succession (ADR-031A, ADR-033)
agyis summarize [--cid <id>] [--checkpoint N|latest|all] [--range start..end] # Ranged streaming checkpoint/step summarizer (/summarize)
agyis router <letter|alias>                    # Dynamic subagent router CLI alias (e.g. agyis router victory)
agyis ladder <letter|alias>                    # Backwards-compatible router CLI alias (e.g. agyis ladder builder)
agyis crosstalk {list,search,status,inspect,widget,handoff,send,archive} # Cross-project & horizontal baton handoff (/crosstalk)

# 🧹 Multi-Branch Workspace, Release Automation, Clean & Cache Hygiene
agyis release bump <ver> [--dry-run|--apply]   # Atomic SemVer release bump across manifests, lockfile, OG card, site & docs
agyis release check [--include-site]           # Verify release SemVer & SSOT parity across manifests, OG SVG, changelog & site
agyis clean [--all] [--checkpoints] [--worktrees] [--dist] # Purge stale checkpoints, worktrees, scratchpads & opt-in dist/ (ADR-031A, ADR-031B)
rm -rf .next/ .turbo/ node_modules/.cache      # Invalidate stale build caches prior to verification gates
python3 -c "from harness.delivery import purge_build_caches; purge_build_caches('.')" # Standalone cache purge

# 🛠️ Workstation & Remote Modular Skills (37 Skills)
# summarize:        Ranged streaming checkpoint & step summarizer (--checkpoint, --range, redaction, adaptive Desktop/CLI UX)
# onboard:          Guided 5-stage repo onboarding, visual preflight card & fail-closed permissioned-github issue reporter
# specialist-roles: 9 built-in role-pinned specialist playbooks + [AGYIS-ROLE: <role>] prompts on self/research/run_workflow
# crosstalk:        Cross-conversation & cross-project baton handoff, Desktop/CLI discovery, Generative UI widgets & D6 guards
# cockpit-director: Air Traffic Control Tower runbook, root flight deck pairing, 12 routing workflows, compaction thresholds
# subagent-router:  Dynamic subagent routing, 12 workflows, 4 execution modes (Ladder, Fan-Out, Teamwork, Boost), swarm PRs
# pause / resume:   Zero-kill /pause quiescence handshake (pause_gate.json, PARKED_STATE.md) & live-first /resume 3-branch triage
# computer-use-ops: Desktop computer-use QA & GUI automation runbook for cua-driver (>= 0.35.2) via Antigravity MCP
# storage-ops:      Bounded disk triage (`du -h -d 1`), pacman cache (`paccache -r`), journalctl vacuum, Docker prune, Btrfs, ntfs3
# audio-ops:        PipeWire/WirePlumber user diagnostics (`wpctl status`), sink recovery, bluetoothctl, loudnorm, VLC split-package
# display-ops:      Wayland probe (`kscreen-doctor -o`), portal restart (no -9), Electron Ozone/PipeWire flags, Sunshine KMS capture
# sec-forensics:    Ephemeral RO triage (`docker run --rm -v /:/host:ro`), cloud key revocation, remote script streaming, PDF
# media-ops:        yt-dlp stream acquisition ladder (`--impersonate chrome`), ffmpeg flips/rotations, hardware acceleration probe
# db-ops:           Non-interactive psql/sqlite3 CLI, connection pool saturation, locks, WAL checkpoints, Docker DB triage
# git-worktree-ops: Isolated worktree lifecycle, branch cleanup, orphan prune, stash hygiene, index.lock recovery
# re-ops:           Cleanroom RE (PSL-RE-001), agyis re lifecycle, direct-mount Ghidra, 4-vector verification & escalation

# 🌐 Remote Operations & Cloud Triage (ADR-027)
agyis remote exec <target> "<cmd>"             # Multiplexed SSH with login-shell promotion
agyis remote script <target> <file>            # Stdin script streaming (zero disk footprint)
agyis remote script <target> <file> --stage    # Staged execution with trap cleanup
agyis remote triage <target>                   # Compact (<2KB) multi-component health report
agyis remote socket status                     # List active OpenSSH ControlMaster sockets
agyis remote socket cleanup                    # Remove active ControlMaster sockets

# 🔬 REA & Cleanroom Reconstruction Tooling (ADR-028, PSL-RE-001)
rea --version                                  # Report REA CLI version (6.9.0 / 255 MCP tools)
rea mcp doctor                                 # Audit REA stdio MCP catalog & checksums
rea providers --json                           # List available disassembler engines (opt-in deep probe)
agyis verify                                   # Formally verify typed cleanroom obligations against evidence
rea evaluate-coverage                          # Calculate reconstruction coverage against obligation ledger
agyis verify --spec                            # Verify cleanroom specifications in docs/specs/**
agyis doctor --rea                             # Audit REA providers, JDK 21+, Ghidra & MCP registration (or --re)
agyis doctor --rea --heal                      # Safe zero-sudo auto-healing & REA skill provisioning
agyis re cache [status|clear]                  # Inspect & purge decompiler query cache (<5ms responses, Issue #113)
agyis re daemon [status|start|stop]            # Manage persistent REA bridge supervisor daemon (Issue #113)
agyis re patch-rea [--apply|--revert|--check]  # Manage direct-mount acceleration patch & zero-copy bypass
agyis re addr <address> [--binary <bin>] [--json] # Inspect & translate VA <-> RVA <-> File Offset with symbol resolution
agyis re xrefs <target> [--type all|code|data] [--json] # Dual-mode cross-reference scan (SQLite cache + binary scan)
agyis re scan [--bytes|--pattern <hex>|--disp <off>|--vtable <va|class>] [--limit <N>] [--json] # Bounded binary pattern/disp/vtable scan
agyis re decompile <proc|addr> [--binary <bin>]   # Decompile procedure or interior address with auto-resolution (warm daemon routed)
```

---

## 2. Product vs. Project Bifurcation (ADR-014)
- **The Product (`harness/`)**:
  - The distributable extension harness plugin and CLI toolchain.
  - Zero-dependency, hermetic, clean contracts (`matrix.json`, `hooks.json`, CLI).
  - NEVER place scratch files, one-off scripts, or local telemetry databases inside `harness/`.
- **The Project (`pipeline/`, `data/`, `tests/`, `docs/`)**:
  - The development repository, empirical telemetry laboratory (`data/telemetry.db`), research taxonomy ledgers, and test suites.

---

## 3. Clean-Room Testing & Verification Contract (ADR-015, PSL-INV-001)
1. **Mandatory Automated Verification**:
   - Never declare a task "complete", "fixed", or "verified" without executing `python3 -m harness.cli test` and asserting exit code 0.
2. **Sub-Second Benchmark Invariant**:
   - Individual unit and contract test modules must execute in sub-second benchmark latency (<1.0 second benchmark, <0.02s–0.75s). Slow operations, unbounded sleeps, or unneeded whole-filesystem sweeps are strictly prohibited in verification loops.
3. **Hermetic Isolation**:
   - Tests must never access the network or depend on external daemon services.
   - All state-persisting components must support `AGYIS_HARNESS_STATE_DIR` and use `tempfile.TemporaryDirectory()`.
4. **Mandatory Build Cache Invalidation**:
   - Prior to executing verification gates (`python3 -m harness.cli test`, `pnpm test`, `cargo test`) in multi-branch PR rebase, migration, or onboarding workflows, stale build caches (`.next/`, `.turbo/`, `node_modules/.cache`) MUST be purged to prevent phantom build artifact regressions.

---

## 4. Live Reality Over Static Fakes & Dynamic Lifecycle Contract (PSL-INV-007)
1. **Zero Static Snapshot Faking**:
   - Diagnostic tools and in-situ HUDs must never bake point-in-time runtime state or hardcoded mock fixtures. They must provide live dynamic query APIs or real-time event synchronization.
2. **SPA Route Sensitivity & Split-View Tracking**:
   - In-situ browser tools operating within Antigravity must inspect active SPA routes (`/c/:id`, split views) and hotkey triggers, dynamically switching context to the currently active conversation.
3. **Mandatory Stale DOM, Style & Singleton Invalidation**:
   - Re-injection or mounting of updated HUD components must purge stale DOM nodes, styles, and listeners (`#agyis-trajectory-hud`, `#agyis-trajectory-hud-styles`) to ensure code and data changes apply immediately without application reboots.
4. **Dynamic Traversal Testing Requirement**:
   - Multi-session switching, API failure fallbacks, and DOM replacement contracts must be formally tested. Single-fixture visual passes are strictly prohibited.

---

## 5. Architectural Fitness & Sovereign Boundaries Contract (PSL-INV-008)
1. **Automated Architectural Fitness Gates**:
   - Production software systems must satisfy automated architectural fitness functions (`agyis audit aff` / `python3 -m harness.cli audit aff` in `<0.25s`, `100.0/100` score). Fitness functions must continuously evaluate module boundary compliance, dependency acyclicity, and structural complexity metrics.
2. **Zero Cross-Layer Boundary Breaches**:
   - Systems must maintain strict physical and logical layer boundaries (e.g. ADR-014 Product vs. Project bifurcation, cleanroom vs. dirtyroom membrane). Lower-level or distributable core libraries (`harness/`) must never import from higher-level experimental pipelines (`pipeline/`), scratchpads, or application drivers, nor leak proprietary IP or secrets.
3. **Zero Unseparated Foreign Language Monoliths**:
   - Non-native programming languages, markup, styles, or queries (e.g. multi-hundred-line JavaScript, HTML templates, CSS stylesheets, SQL queries) must NOT be embedded as raw multiline string constants inside core application code. Non-native assets must be cleanly decoupled into dedicated external files under `assets/` and loaded dynamically via package resource mechanisms (`importlib.resources`).
4. **Bounded State & Cache Capacity**:
   - In-memory data structures, trajectory caches, session mappings, and AST parses must have explicit capacity limits (maximum item counts, LRU eviction, or TTL expiration). Unbounded dictionary or list growth in persistent runtime processes is strictly prohibited.
5. **Dependency Cycle Prohibition**:
   - Import graphs must form a Directed Acyclic Graph (DAG). Circular dependencies across modules or packages are strictly prohibited and must be eliminated via dependency inversion or interface segregation.
