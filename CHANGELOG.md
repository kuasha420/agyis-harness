<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Changelog

All notable changes to the `agyis-harness` project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

*No changes.*

---

## [2.2.1] - 2027-01-01

Curated patch release atop **`v2.2.0` "X-Ray"** bundling the experimental **Conversation-Level Regent Governor (`ADR-037`)** behind `stage="dev"` (`default_ga=False`, `default_rc=False`), **Horizon 1** parallel pytest / bounded mutation / commit-receipt fence / P1 UX upgrades, live fleet soak fixes **`#201`–`#204`**, **4-OS CI & SSOT mechanism-only** test hardening, and native `/swarm` cognition playbooks.

### Features & Architecture
- **Regent Governor (`ADR-037`, experimental `stage="dev"`)**: Wave 1 + Wave 2 conversation-level governor CLI, probe engine, `[REGENT-V1]` steering ledger, and Watchtower UI (gated off by default on GA/RC channels via `regent_governor`).
- **Horizon 1 Infra & P1 UX**: Parallel `pytest-xdist` runner default (`1B`), bounded mutation probing with `--all-mutants`/`--unittest` and OSS gate (`1C`), diff-receipt auto-detection and completion fence hardening, and `prefix_audit`/doctor UX fixes.
- **Field Note #12**: Published `4.77B` post-Regent fleet & cognitive QA field note.

### Bug Fixes & Hardening
- **Fleet Soak Fixes (`#201`–`#204`)**: Resolved live fleet board/revive/waiter/model-alias issues and verifier follow-ups (`#201`, `#202`, `#203`, `#204`) with regression coverage in `tests/fleet/test_v221_fleet_soak_fixes.py`.
- **4-OS CI & SSOT Mechanism Fixes**: Unified `pytest-xdist` across Linux/Arch/macOS/Windows, replaced `os.fork()` with threads, budgeted remaining Windows wait timeouts, and refactored SSOT tests to mechanism-only assertions.
- **Discovery Guard**: Excluded private `tests/_*.py` and non-test Python helpers from fallback test targets.

### Documentation & Skills
- **Horizon 1D `/swarm` Playbooks**: Added native `/swarm` cognition playbooks across `cockpit-director`, `code-review`, `specialist-roles`, and `subagent-router`.

---

## [2.2.0] - 2027-01-01

Curated General Availability release of **Agyis Harness `v2.2.0` "X-Ray"** — **400+ commits** since `v2.1.6`, delivering flagship multi-machine `/fleet` orchestration, surgical KV-cache & code-index efficiency, full 3-OS native parity, the **Phosphor X-Ray** release-era theme (`ADR-036`), a completely revamped builder-first website, and a SHA-256 verified `7,080`-session empirical telemetry SSOT. (Historical `v2.2.0-rc0`–`rc16` entries are preserved below.)

### Flagship Multi-Machine `/fleet` & Native `/swarm` Parity
- Pure-stdlib `sidecar://agyis-harness/fleet_board/` server backed by WAL `board.db` and `9` `fleet_*` MCP tools, with zero-RAM suspend/revive and nested `/swarm` leads.
- Interactive Hive, Board, Members, Overview, and Raw UI with external browser pop-out (`#197`) and SSE pool + `/btw` fallback hardening (`#196`).
- Ultra-low-latency `PeerWakeupRelay`, stale monitor cursor watchdog & silent burn cap (`#198`), requested vs. effective model fidelity tracking (`#199`), and coordinator/board `relay_latency_ms` telemetry with `--fleet`/`--fleet-id` CLI parity (`#200`).
- Standalone `agyis fleet onboard` / `agyis fleet node` discovery (`#190`) and `agy`/optional binary preflight checks (`#187`).

### Surgical Token Efficiency & `agyis code` Index
- 3-layer `read_file` compactor (`-83.19%` / `-97.79%` / `-99.52%`) and silent nominal hooks (`0` hook-caused KV-cache busts across `10,945` soak calls).
- Skills diet (`35 -> 31` modular skills `<=130` L, `audit prefix` `71.2ms`) and Gemini-first pool-aware quota gating.
- Zero-dependency SQLite + FTS5 `agyis code` index (`22.66ms` warm lookup) across `34` CLI subcommands.

### Full 3-OS Native Parity & 30-Second Guided FTUE
- Fail-closed SHA-256 `install.sh`, native PowerShell 5.1+/7+ `install.ps1`, and `INSTALL.md` agentic setup contract.
- Native macOS `arm64` `launchd` + CPython bootstrap (`PR #188`), native Windows 10/11 OpenSSH + Task Scheduler + CP1252 hardening (`PR #191`), and 4-OS Python 3.14 CI matrix (`ubuntu-latest`, `archlinux:latest`, `macos-latest`, `windows-latest`).
- Telemetry Hub v2 (`idx_tool_calls_uniq` 250,000x index, incremental size/rank transcript extraction, `--pull-self`).

### Phosphor X-Ray Theme (`ADR-036`), Website Revamp & `7,080`-Session Telemetry SSOT
- `6` paired Desktop themes across `3` eras (`Orbital Aegis`, `Crimson Regent`, `Phosphor X-Ray`).
- Revamped builder-first website with real Fleet Board & HUD UI captures, studio hardware photography, Omni 1.2 Flash studio loops, and pure-stdlib microblog (`11` Field Notes).
- SHA-256 verified `7,080`-session telemetry SSOT (`1,168,351` steps / `636,416` tool calls / `2.86%` adjusted error rate).

### Verification
- `4,060` hermetic tests across `317` modules, `AFF 100.0/100` (`403` Py / `24` JS, `0` cycles, `0` baseline entries), `0` anti-synthetic warnings/rejections, and `agy plugin validate --strict` `0` findings.

---

## [2.2.0-rc16] - 2026-12-31

### Fixed
- Fix cross-OS `test_fleet_peer_relay.py` async telemetry write race (`_wait_until` waiting on persisted `relay_latency_ms` + `ci_budget` scaling for macOS/Windows runners).

---

## [2.2.0-rc15] - 2026-12-31

### Features & Architecture
- feat(fleet): stale monitor cursor watchdog & silent burn cap (#198)
- feat(fleet): requested vs. effective model fidelity tracking (#199)
- feat(fleet): coordinator/board `relay_latency_ms` telemetry & `--fleet`/`--fleet-id` CLI parity (#200)

---

## [2.2.0-rc14] - 2026-12-31

### Fixed
- Fix macOS SSE keepalive CI timing margin and cross-OS fleet test CI timing budgets (`78792c58`, `tests/fleet/test_dual_mode_wait_wakeup.py`).

---

## [2.2.0-rc13] - 2026-12-31

### Features & Architecture
- feat(site): unify Wave 2 live hydration, shared partials, copy cohesion & doc SSOT parity
- feat(blog): publish 3 v2.2.0 GA companion field studies with paired X-Ray art and inline SVGs
- feat(blog): add pure-stdlib microblog engine, shared partials, and migrate all 8 Field Notes
- feat(ssot): add xray exporter, sync_ssot, corpus coherence & historical freeze

### Bug Fixes & Hardening
- fix(fleet,gui,hooks): harden Fleet Board SSE & /btw fallback (#196), add external browser pop-out (#197), and raise fleet read compactor cap
- fix(gate2): protect inline code spans, de-overlap SVG footer, externalize SVG styles, and sync tests
- fix(blog): replace em-dash in Atom feed title with pipe for sync-test compliance
- fix(blog): match landed incremental extract key (file_size_bytes, source_kind)
- fix(telemetry): skip unchanged append-only transcripts by size and rank
- fix(p0-core): address verifier feedback (disjoint false-error buckets, zero SM004 warnings)
- fix(p0-core): resolve fleet exec quoting, schtasks 72h limit, win python PATH, incremental extract, model sanitizer, truncated errors, and hub v2.2

### Maintenance & Release
- chore(data): export fresh 6,978-session post-backfill v2.2 corpus, surfaces, and xray.json
- refactor(microblog): move nav_keys and era_switcher config into blog.toml

---

## [2.2.0-rc12] - 2026-12-30

### Bug Fixes & Hardening
- fix(fleet): address Windows CI review feedback in db_sig and WAL test
- fix(fleet): use fstat and shm wal-index counters in db_sig for Windows NTFS
- fix(fleet-board): drop stale inflight poll on conversation switch and sync lastCfgCid
- fix(telemetry): guard Darwin SSLContext fallback on missing cafile and accept context in mocks
- fix(fleet-board): scope sidecar UI and API strictly to active conversation
- fix(fleet): raise Windows probe timeouts, parallelize win_node_probe, enrich OpenSSH auth error
- fix(soak): inject macOS SSL_CERT_FILE/SSLContext and resolve Windows WORKGROUP SID

### Documentation & Usability
- docs(ssot): reconcile unified test count (4,012 tests / 309 modules)
- docs(ssot): reconcile unified test count (4,011 tests / 309 modules)
- docs(ssot): reconcile unified test count (4,009 tests / 309 modules)
- docs(skills): add project-scoped agyis-release-rollout skill

### Maintenance & Release
- test(macos): use Path.as_posix() for Windows compatibility in SSL mock

---

## [2.2.0-rc11] - 2026-12-30

### Maintenance & Release
- test(ci): migrate remaining hardcoded wall-clock budgets to ci_budget

---

## [2.2.0-rc10] - 2026-12-30

### Features & Architecture
- feat(fleet): add full Windows OpenSSH PowerShell parity across fleet and remote runner

### Bug Fixes & Hardening
- fix(fleet): raise PeerWakeupRelay.stop default timeout to 2.0s and retry Win32 temp cleanup
- fix(fleet): compact zero-dollar PS launchers, UTF-8 Python bridge, untagged onboarding discovery, and win32 test parity
- fix(fleet): cast DeflateStream CompressionMode and gate --version on exit 0 for PS 5.1
- fix(fleet): address Stage 3 review findings for probe size, zero-iex URL, python stub, and git guards
- fix(stdio,mcp,theme): reconfigure MCP stdin, sanitize unmapped ASCII fallbacks, expand CP1252 tests
- fix(stdio,theme,install): harden Windows CP1252 console encoding and UTF-8 fallback
- fix(install): address Stage 3 review findings for PS 5.1 fallback, POSIX -f/-x, and XDG_BIN_HOME
- fix(install): unwrap PS 5.1 RC release arrays and prefer uv agyis binary over stale PATH shims

### Documentation & Usability
- docs(ssot): reconcile unified test and module counts (4,006 tests / 309 modules / 399 Py)

### Maintenance & Release
- test(windows): add macos tags to mac-mini fixture and scale install subprocess timeouts via ci_budget
- test(xdist): widen xdist_multiplier=4.0 on two 5ms/50ms micro-SLAs under 24-worker load
- test(telemetry): give TestAuditPrune Win CI xdist 4.0s headroom
- test(ci): fix Windows CI /tmp chdir, stat-skip window, and migrate remaining SLA assertions
- test(fleet): isolate test_capabilities_preflight_windows from live fleet_nodes.json snapshot
- test(fleet): poll newline-terminated NDJSON after fleet_post under xdist load
- ci(tests): add ci_budget helper, enable pytest-xdist, fix APFS cache flake, and retire Python 3.12 CI

---

## [2.2.0-rc9] - 2026-12-30

### Native Windows 10/11 Compatibility & Parity (PR #191)
- Pure-stdlib `msvcrt`/`fcntl` file locking (`file_lock.py`) and 64-bit Win32 process liveness (`proc.py`)
- NTFS junction-safe delivery & Git symlink-stub support (`fs_links.py`, `installer.py`, `surfaces.py`, `surface_merge.py`)
- Windows `hooks.json` direct+nested entry adaptation (`copy_install.py`), PowerShell `command_safety_hook`, and `cmd.exe`-safe quoting (`discovery_py_imports.py`)
- Win32 pipe/LSP/Watchtower/registry parity (`board_stream.py`, `fleet_board.py`, `lsp_bridge.py`, `surface_checks.py`, `projects.py`)

### Native PowerShell Installer & Task Scheduler
- Fail-closed UTF-8 BOM PowerShell 5.1+/7+ `install.ps1` + byte-identical `website/install.ps1` mirror with `-Channel <stable|rc|dev>`, download-then-execute All-OS Quickstart (`website/index.html`, `README.md`, `INSTALL.md`), and acyclic Windows Task Scheduler lifecycle (`schtasks.py` + `schtasks_services.py`)

### 4-OS CI Matrix & Reliability Hardening
- Added `windows-latest` (PS 5.1 AST + byte-identity + `pytest` + live `agyis.cmd --version` & clean `hooks.json` smoke check) and `archlinux:latest` CI jobs alongside Ubuntu (`3.12`/`3.14`) and macOS (`3.12`/`3.14`)
- Hardened `subswarm_watcher.py` with SQLite file change-counter/WAL-salt detection & busy-retry guard
- Eliminated Git 2.56 `maintenance.lock` `copytree` races & shared-CI timing flakes (including CI jitter budgets in `test_e2e_safety_net.py`)

### Verification
- `3,976` hermetic tests across `306` modules, `AFF 100.0/100` (`396` Py / `24` JS, `0` defects), `0` anti-synthetic rejections/warnings, `agy plugin validate --strict` `0` findings

---

## [2.2.0-rc8] - 2026-12-28

### Maintenance & Release
- test(ci): stabilize macOS APFS timing & racy-mtime checks

---

## [2.2.0-rc7] - 2026-12-28

### Bug Fixes & Hardening
- fix(macos): skip HTTPServer getfqdn stall & harden cross-platform CI tests

### Maintenance & Release
- test(fleet): add CI runner jitter budget to wake sentinel latency test

---

## [2.2.0-rc6] - 2026-12-28

### Features & Architecture
- feat(ftue): guided 30s install, cold-start hardening & clean-room CI pyramid
  - Phase A: non-destructive surface merge + .bak backups (0600), --wheel packaged fallback, uninstall libpsl/self-plugin safety, persistent upgrade rollback history, dev-symlink branch/channel/dirty hygiene, PYTHONPATH propagation & hook hardening, AGYIS_GEMINI_CONFIG_DIR separation, Desktop reload guidance.
  - Phase B: blood-lang.org-style Agent | Terminal dual-tab quickstart (website/index.html, README.md), root INSTALL.md agentic setup contract, fail-closed POSIX SHA-256 install.sh + website/install.sh mirror, docs/package parity fixes.
  - Phase C: optionalized non-core matrix.json tools, hermetic uv Python doctor recognition, opt-in agyis-sync.service heal, local-only sync default, macOS launchd user/<uid> fallback + PYTHONPATH, Watchtower/Cockpit de-hardcoding, POSIX $1 SSH login-shell wrapper, fail-open LAN mDNS/Bonjour + SSH failure diagnostics.
  - Phase D: Tier-1 env -i clean-room FTUE subprocess suite, real loopback HTTP upgrade/rollback E2E, quickstart parity gate, macos-latest CI matrix + plutil -lint + systemd check, E2E HOME & ANTIGRAVITY_* isolation.

### Documentation & Usability
- docs(website): unify onboarding guides, README, specs & v2.2 website copy
  - Onboarding & Docs: add non-TTY --yes guidance to INSTALL.md; add missing §§31-34 (automation, workflow, code, fleet) and live flags/stages to cli-palette.md; document standalone agyis fleet onboard/node, local-only sync, macOS LaunchAgents (com.agyis.sync user/<uid> fallback, com.agyis.upgrade), core-vs-optional doctor, AGYIS_GEMINI_CONFIG_DIR/AGYIS_TELEMETRY_CONFIG_DIR, and non-destructive merge across README.md, user_guide.md, onboard/SKILL.md, and runbooks; retire stale Drive logo mirror in platform-surface-mapping.md; fix broken links in v2_1_0_plan.md.
  - Website: bump ?v=2.1.0 -> ?v=2.2.0-rc5 across all 16 HTML pages; wire dynamic #qs-mode-hint + WAI-ARIA aria-controls + reload notice + v2.2 Field Note link in #quickstart; fix hud-re copy payload & expand RE_SUBCOMMANDS (16 -> 26); update 8 -> 9 fleet_* MCP tools, 34/29 -> 31 skills (+ dynamic cognitive search placeholder), 3-Device Fleet -> Multi-Node Fleet with agyis fleet onboard, 3,125 -> 3,906 in app.js, Phosphor X-Ray emblem & manifest colors, and synced noscript fallbacks.

---

## [2.2.0-rc5] - 2026-12-28

### Standalone Automated Fleet Node Onboarding (Issue #190)
- Added pure-stdlib `harness/fleet/node_onboarding.py` with `Include`-safe `~/.ssh/config` and fail-open `tailscale status --json` peer discovery, parallel hardware/capability probing, deterministic Linux/macOS Apple Silicon/CUDA/handheld auto-tagging, shallow git repo discovery, auto-anchor `0600` manifest bootstrap, non-destructive CRUD, and shell-quoted read-only `next_steps`/`bootstrap_command` guidance (`65cb3017`)
- Added dual-surface CLI (`harness/commands/fleet_nodes.py`): interactive TTY wizard `agyis fleet onboard` and `agyis fleet node {discover,add,list,remove,enable,disable,refresh}` with strict non-blocking `--json`/`--yes`/`--dry-run` agent compatibility (`65cb3017`)
- Extended `harness/fleet/status.py` host probes with `OS`, `ARCH`, and `AGYIS_CLI` version detection across Linux and macOS (`65cb3017`)

### Verification
- `3,846` hermetic tests across `294` modules (`20/20` staged micro-mutants killed), `AFF 100.0/100` (`387` Py / `24` JS, `MDI 0.105`)

---

## [2.2.0-rc4] - 2026-12-28

### macOS / Apple Silicon Parity (PR #188)
- Native macOS `launchd` LaunchAgent lifecycle (`com.agyis.sync`, `com.agyis.watchtower`, `com.agyis.upgrade`) via pure-stdlib `plistlib`/`launchctl` (`0226ffcb`)
- Apple Python 3.9 -> CPython `>=3.12` re-exec bootstrap (`harness/py_bootstrap.py`) across CLI, hooks, launchers, and Fleet Board sidecar (`0226ffcb`)
- Apple Silicon hardware probes (`vm_stat`+`sysctl` RAM, `AGXAccelerator`/`system_profiler` GPU, `caffeinate` keepawake, `/Applications/Antigravity.app` bundle version, `/private/{tmp,var}` drift alias defense, and non-overlapping `vm_stat` memory guard) (`0226ffcb`, `3f8ac7b9`)
- Execution-time pure-stdlib `unittest` fallback for hosts without `pytest`, plus `/opt/homebrew/bin` & `/usr/local/bin` in remote SSH `REMOTE_PATH_EXPORT` (`0226ffcb`, `3f8ac7b9`)

### Governance Gates, Telemetry & CLI UX Hardening (PR #189)
- Remediated false-green governance gates (`agyis cockpit verify` exit gating & subagent parity, `agyis audit aff --tests` `.agents/` scan, `agyis audit db-integrity` non-zero exit on `NEEDS_REPAIR`) (`de334cb8`)
- Added per-command extension `timeout` support, sanitized `workspace_slug` + `quota_429_count` telemetry across client/hub (including stale-pull `MAX` merge), grouped compact `agyis skills` provenance output, and workspace-generic `agyis cockpit route` templates (`de334cb8`, `3f8ac7b9`)
- Fixed Python 3.14 SQLite `EXPLAIN QUERY PLAN` `INDEX idx_tool_calls_uniq` compatibility (`af91e42e`)

### Fleet Capability Preflight & Doctor Readiness (Issue #187)
- Added per-node POSIX `sh` `agy`/`agentapi` probes and derived `supported_transports` in `agyis fleet status --json` (`3f8ac7b9`)
- Added transport-aware routing (`--transport` on `agyis fleet route`, `route_task`, `resolve_auto_node`) and fail-fast preflight before worktree provisioning/member upsert across MCP `fleet_add`, CLI `agyis fleet add`, `FleetBoardDriver`, and `dispatch_task` (suggesting `--visible` on Desktop-only hosts) (`3f8ac7b9`)
- Added `~/.gemini/antigravity/bin/agentapi` + `~/.local/bin/agentapi` fallbacks across `crosstalk`, `board_server_routes`, `visible_dispatch`, and `surface_checks` (`3f8ac7b9`)
- Added `Fleet Readiness` (`agy` Desktop-only notice / fleet-configured warning) and `Optional Runtimes` (`agentapi`, `gemini-api`, `litert-lm`, `gpg`) probes to `agyis doctor` (`3f8ac7b9`)

### Verification
- `3,829` hermetic tests across `293` modules (`20/20` staged micro-mutants killed), `AFF 100.0/100` (`385` Py / `24` JS, `MDI 0.105`)

---

## [2.2.0-rc3] - 2026-12-28

### Telemetry Hub v2 & SQLite Performance
- O(N log N) Postgres `ROW_NUMBER()` dedup (`a5bffe93`)
- Full elimination of legacy `DEFAULT_DB` split-brain defaults (`569a161b`)
- 250,000× `idx_tool_calls_uniq` covering-index fix in `upsert_tool_call_rows` (`17d59710`)
- `PLUGIN_DATA` ↔ `/tmp` sync status bridge (`4498cfc4`)
- `migrate_db` UTC timestamp normalization & post-merge auto-repair (`afb95c6e`)
- Bounded `--pull-self --pull-interval 60.0` cross-device watch daemon (`824a9303`)

### Ring 3 Lifecycle, Isolation & Watchtower Signal Hygiene
- Fail-closed cross-repo worktree guard & repo-basename resolution (`83b168c5`)
- P0 `[done]` driver/SSH/process-group teardown + `agyis fleet close` CLI + silent worker EOF `[stall]` escalation (`4fac5642`)
- Watchtower completed native sub-swarm detection, 30-min live 3P Cache TTL cutoff, and stale empty-fleet filtering (`cebf9c21`)

### Native `/swarm` Parity (Phases 1–3)
- Dual-mode zero-token `wait-event --register-lease` + atomic `last_woken_seq` CAS + real coalescer timer & `SendAgentMessage` fallback (`1304b186`)
- Self-polling inline MCP App Fleet card `show_fleet_card` / `app_load_fleet_card` (`0d2879dc`)
- Multi-worker `0 st` watcher disambiguation + wired Sidecar UI `Kill`/`Steer` + Overview auto-threads + `250ms` SSE debounce (`e287c0f7`)
- Zero-RAM `--resume` worker suspend/revive + `fleet_model` MCP/CLI + Sidecar UI Model/Suspend/Revive/Logs controls (`c4d88000`..`69e0c565`)

### Verification
- `3,810` hermetic tests across `291` modules, `AFF 100.0/100` (`379` Py / `24` JS, `MDI 0.102`)

---

## [2.2.0-rc2] - 2026-12-27

### Features & Architecture
- feat(quota): enforce Gemini-first pool-aware quota gating and router advisories
- feat(telemetry-hub): harden ADR-030 v2 schema, subagent lineage sync, --backfill, and hub capability probe
- feat(telemetry): unify default telemetry.db on canonical XDG path (P1-2)

### Bug Fixes & Hardening
- fix(skills): tighten agyis-audit-toolkit SKILL.md under 120-line budget
- fix(p1): anti-loop precision and state dir TTL/GC retention (P1-4, P1-7)
- fix(telemetry): upgrade in-flight NULL tool_calls in place to prevent duplicates
- fix(fleet,skills): stop live members on coordinator closeout (P1-3) and sync audit-toolkit CLI stages (P1-6)
- fix(doctor): gate hub HTTP probe off in fast path and isolate REA doctor tests
- fix(telemetry): support v2 capabilities list, preserve local origin_developer, stub doctor probes
- fix(fleet): use LOCAL_NODE_ALIASES case-insensitively in mcp_tools is_local
- fix(hooks): never emit wire reason on non-blocking PreToolUse decisions
- fix(fleet): resolve local sentinel aliases, guard deleted CWD, add HTTP 400 guardrail

### Maintenance & Release
- chore(docs,tests): sync SSOT test counts to 3,728 across 279 modules
- style(hive): omit bare trailing 0 when tokens_used is 0 and append tok unit
- style(ui): AAA scrollbar, focus-ring, dual-pool quota, workspace, and hive polish
- chore(docs,tests): sync SSOT test counts to 3,694 across 272 modules
- test(telemetry-hub): make ADR-030 sync tests stdlib-hermetic and guard Starlette imports
- test(crosstalk): align allow+reason wire assertion with P0-3 fix
- test(telemetry-hub): exercise cmd_sync against in-process hub to eliminate SM004 echo assertion

---

## [2.2.0-rc1] - 2026-12-27

### Bug Fixes & Hardening
- fix(packaging,doctor,hooks): bundle sidecars in wheel, quiet empty hooks.json warn, preserve inline_exec CWD

---

## [2.2.0-rc0] - 2026-12-27

### Features & Architecture
- feat(theme,website,docs): ship Phosphor X-Ray release-era theme, ADR-036, art suite & /fleet-first X-Ray launch polish
  - Codify ADR-036 (Release-Era Theme Lifecycle & Permanent Route Locks) in docs/adr/README.md, docs/plans/v2_2_0_xray_theme_plan.md, roadmap.md, and project-ledger.md
  - Ship 6 paired Desktop themes (Orbital Aegis, Crimson Regent, Phosphor X-Ray), 8 SVG wallpapers (incl. <6% chatColumn radiograph hairlines), 3 CLI templates, and updated wheel force-include
  - Switch Watchtower v2, Trajectory HUD, MCP App HUD, and Fleet Board fallbacks to Phosphor X-Ray default while keeping Crimson Regent & Orbital Aegis switchable and .re-accent-scope permanently Crimson Regent
  - Generate and integrate bespoke Nano Banana X-Ray art suite (dark/light optical tomography, dark/light 4-Ring Fleet beamline, translucent fluorite 3D shield emblem, 2.5D parallax SVGs), archived era marks, and updated Phosphor X-Ray OG card
  - Launch multi-era website default (Phosphor X-Ray), permanent Crimson Regent locks (/regent/, Regent Field Notes), permanent Phosphor X-Ray locks (/xray/ Panel 01 /fleet + 2.5D parallax, /fleet-first v2.2 Field Note), Brand Multi-Era Archive, and universal X-Ray nav parity
- feat(website): refresh X-Ray with v2.2 soak data, Fleet-of-Swarms preset, and mobile QA fixes
- feat(cockpit): align 4-Ring cockpit-director and rings.py with v2.2 parity
- feat(fleet-board): fix Overview done-while-waiting UX, alert auto-resolution, and blocker surfacing
- feat(fleet): add bounded auto-resume nudge controller and stall escalation
- feat(hooks): extend subagent router to swarm add and relax readonly MCP anti-loop
- feat(fleet): stream live mid-turn tokens & step activity via multi-pod isolated watcher
- feat(fleet): harden Ring 4 Gate 2 harvest cleanroom, tarball/patch safety, and jobs.db verdict persistence
- feat(fleet-board): upgrade Raw tab into interactive JSON inspector
- feat(fleet): Wave 14 live-telemetry routing, A-L workflow planner, auto-node & offload CLI
- feat(fleet): ultra-low-latency adaptive peer relay, direct peer observability, and fast-path coalescer
- feat(fleet): add leaf PeerWakeupRelay for direct sidecar-to-MCP peer wakeups
- feat(fleet): wire PeerWakeupRelay into FleetBoardDriver and MCP fleet_post
- feat(watchtower): holistic Watchtower refresh (Pulse & DAG, live Fleet-of-Swarms summary, Light theme, zero-innerHTML cohesion)
- feat(fleet): enable nested /swarm leads (--mode auto, subswarm_watcher -R push, agyis fleet swarms) and fix PATH append
- feat(fleet): build zero-token animated Fleet-of-Swarms Hive UI, SSE live ticks, keyed DOM diff, and steer drawer
- feat(fleet): add subswarm reader, SSE /api/events, /api/crosstalk/{swarms,create}, UI steer action, and synthetic snapshot guard
- feat(fleet): extend sidecar bridge for /api/crosstalk/{swarms,create} and sidecar-first --visible dispatch
- feat(fleet): add cross-host steering (agyis fleet send/threads/handoff --to-cid) via sidecar bridge
- feat(fleet): add operator-token /api/crosstalk/{send,threads} on sidecar and anchor hw lookup
- feat(v2.2-w6): native pure-Python sidecar://agyis-harness/fleet_board/ server
- feat(v2.2-w6): stream-json SSH driver, reactive wakeups & 8 fleet_* MCP tools
- feat(v2.2-w6): native Fleet Board UI assets, Watchtower link, sidecar installer & local logo
- feat(v2.2-w6): WAL fleet_board, mentions, LAN worktree landing and CLI
- feat(v2.2-w6): add /fleet coordinator and fleet-monitor watchdog skills
- feat(v2.2-w4): Watchtower Fleet & Cloud MCP App tab and mobile text fallback
- feat(v2.2-w5): interactive KV-Cache and 4-Ring Fleet X-Ray web showpiece
- feat(v2.2-w4): 4-Ring cockpit-director, fleet-ops skill & stack/test skill consolidation
- feat(v2.2-w2): prefix audit, swarm barrier, 3P 300s-TTL HUD & opt-in LiteRT
- feat(v2.2-w1): subagent model router, edit guard, 4B wire_compat & hooks dispatch
- feat(v2.2-w1): 3-layer read compactor, AST folder, tool & MCP pruners
- feat(v2.2-w4): Ring 3 local fleet and Ring 4 dual-surface remote agents
- feat(v2.2-w3): pure-stdlib SQLite+FTS5 agyis code index and CLI
- feat(v2.2-w0): silence nominal hooks, explicit Turn-0 role pinning, strict RE gating
- feat(v2.2-w0): policy v2 schema and skill duplication fix

### Bug Fixes & Hardening
- fix(website): align Ring 3 CLI and fleet MCP syntax in xray.js
- fix(ux): guard lineage graph hops/prototype keys/cap and preserve host body theme
- fix(cockpit): use positional message syntax for agyis fleet send
- fix(code): reject internal dir symlinks pre-resolve, guard killpg pid>0, and parse generic Rust trait impls
- fix(llm): address audit blockers for NUL bytes, JSON scan, tag escape, and error anonymization
- fix(ux): harden light-mode detection, WCAG contrast, compact height, and lineage SVG
- fix(llm): match real litert-lm 0.21 CLI contract and harden opt-in D9 summarizers
- fix(code): harden slice/patch symlink traversal, Rust lifetime/raw-string parsing, and LSP pgid cleanup
- fix(fleet,harvest): harden base_branch SHA resolution, double-slash normalization, and split gate tests
- fix(fleet-board): eliminate ledger parser ReDoS, guard brief @all and traversal
- fix(hooks): reject mutating tokens inside readonly-prefixed MCP subtools
- fix(fleet): guard blocker kinds, quote stall tags, and exempt canonical role names in auto_resume
- fix(fleet,harvest): make Gate 2 AFF diff-aware and add concise failure summaries
- fix(fleet): harden claimed_cids isolation, activity int64 bounds, pb caps, and watcher retry
- fix(fleet-ui): eliminate quadratic backtracking in stripMdInline link regex
- fix(fleet): remediate Ring 4 harvest audit defects (symlinks, non-ASCII cleanroom, .git, patch modes, shlex)
- fix(fleet,onboard): harden Ring 4 cleanroom quoting, 4B input validation, symlink bounds, and int64 parsing
- fix(fleet,onboard): align Ring 4B gemini-api contract, headless 4A discovery, and Turn-0 cloud budget
- fix(fleet-ui): resolve live soak shimmer clip, dual-GPU wrap, markdown & live tokens
- fix(gui): isolate HUD from host Tailwind cascade, detect Antigravity Light/Dark theme, and harden MCP App SEP-1865 contrast
- fix(hooks): restore subst paren/case depth, denylist exec wrappers, and tighten sed/perl -i regex
- fix(hooks): harden drift shell guard against audit bypasses and cap parser recursion
- fix(hooks): polish inline python promotion, coordinator shell guard, and swarm anti-loop cycles
- fix(gui): polish Trajectory HUD 3P TTL & Fork bar wrap, Light/Dark WCAG AA+, pure DOM tooltip, and reinject timer
- fix(prefix,skills): audit active plugin rules and transparent skill dedup breakdown
  - Scan active (non-disabled) global plugin rules (<cfg>/plugins/<plugin>/rules/*.md
  - Harden skill_dedup.detect_duplicate_skills and enforce_single_source_skills:
  - Expose self_repo_dual_load_count, plugin_collision_count, and
- fix(fleet): raise lspci probe timeout to 0.6s, boost explicit offload bonus to +40, and populate offload reasons
- perf(tests): keep test_fleet_board_assets strictly under 0.70s
- fix(fleet): wave 15 audit fixes - relay safety-net/drain-cap/lstat, :memory: guard, quota_fut fail-open
- fix(fleet): guard NaN/Inf/corrupt nodes, bare exclude_nodes, and virtual-only offload cloud routing
- fix(fleet): seed lastHostBg before manual theme writes to prevent MutationObserver revert
- fix(fleet): resolve Wave 13 Fleet Board UI QA bugs and eliminate /api/fleet sub-swarm duplication
- perf(fleet): wave 15 quota TTL cache, concurrent status, bg node refresh, WAL stat fast-skip
- fix(watchtower): resolve Wave 13 P0-P2 visual/UX QA defects and standalone Fleet HTTP fallback
- fix(fleet-ui): wave 12.1 hive ring1 routing, pod liveness, collapsed board cards, hot asset reload
- fix(hooks,test): enforce ASCII hex tree_sig validation and exclude --branch from pkg receipts
- fix(fleet-ui): gate direct_peer edge classification on non-coordinator endpoints and explicit targets
- fix(fleet): exclude @all broadcasts from direct_peer targets and relay telemetry
- fix(onboard,hooks): make corepack hint hermetic and add tree-sig commit test receipts
- fix(fleet-ui): fix blank Hive SVG patchClass, active fleet auto-follow, GPU liveness, and direct peer comms
- fix(fleet): fix P1-1 cursor-seed/Turn-1 ordering and P1-2 durable cursor advancement
- fix(fleet): auto-stop PeerWakeupRelay when backing DB vanishes and log errors at debug
- fix(fleet): harden subswarm_reader with O_NOFOLLOW, S_ISREG, and 256 KiB JSON cap
- fix(fleet): harden subswarm_watcher against symlink/unbounded reads and tighten driver test wall time
- fix(watchtower): preserve active tab on refresh, close home_dir=None board.db isolation, keep convo selector on global Trajectory
- fix(fleet,doctor): wire anchor hw fallback in Members UI and harden broker/hygiene checks
- fix(fleet): harden sidecar_crosstalk_bridge and remote_steer against symlink, token-header, timeout, and subdir ledger edges
- fix(fleet,doctor): normalize plan.json objects in board UI and allow guarded UMD in node hygiene
- fix(fleet): resolve wake_targets in detached supervisor and terminate on readiness timeout
- fix(fleet): address audit findings — ControlMaster bypass, detached CLI supervisor, tilde cd, spawn cleanup, and EOF shutdown
- fix(fleet): enforce DB-bound coordinator_cid on /api/board/wake and suppress brief [done] pill
- fix(fleet): wire auto-launch, broker discovery, tunnel port, stream reader, remote HTTP client, and MCP wakeups
- fix(fleet): add board_client/wakeups, sidecar LS wake, unified fleet_nodes, and board UX polish
- fix(fleet): keep remote .worktrees clean, prepend remote SSH PATH, and fix LAN harvest title
- fix(fleet): convert board UI assets to classic scripts and swarm_board CSP (P0-1)
- fix(tests): isolate TestReaDoctorFastPath with hermetic config_dir
- fix(v2.2-w6): fail-closed UI-only auth on /api/action & /api/frame and surface 422 error
- fix(v2.2-w6): address auditor findings (DESC unread scan, visible error propagation, remote_bind_port URL)
- fix(v2.2-w6): dedup stall alerts, harden SSH attach quoting & guard null theme/mentions_json
- fix(v2.2-w6): address auditor findings (since=0 paging, cross-channel @all, plan --json, UTF-8 ledger cap)
- fix(v2.2-soak): address verifier audit (ADR-015 timing, leading --, lspci gsub)
- fix(v2.2-soak): AMD/DRM GPU probe fallback and fleet exec trailing flag parsing
- fix(v2.2-soak): read_board small-fetch passthrough and fleet status probe accuracy/latency
- fix(v2.2-w5): align xray.js CLI flags and edit_guard wire tags with merged v2.2
- fix(v2.2-w4): align fleet manifest schema, 4-stage recover & fleet/code CLI flags (#109)
- fix(v2.2-w4): resolve all 7 auditor-2 defects in visible dispatch, quota, 4B hooks, handoff, wait, and harvest
- fix(v2.2-w0): align reverse-symlink & alt-agents dedup parity and --target-dir sync

### Documentation & Usability
- docs(fleet): bring fleet-board-and-plan to Wave 8-10 parity
- docs(watchtower): bring Watchtower skill and user guide to Wave 8-10 parity

### Maintenance & Release
- docs,refactor(cognitive,brand): align Swarm x Fleet terminology and v2.2 Agyis brand guide
  - Benchmark all 31 skills, rules, docs, manifests, CLI help, Fleet Board UI,
  - Establish conflict-free Swarm (Ring 1) x Fleet (Ring 3/4) cohesion across
  - Remove legacy knot-mesh/adjacent-project prose jargon (Anchor, Hive, Pod,
  - Fix sync_check.py CLI subparser inventory (32 -> 34 including code & fleet),
- chore(ssot): sync Track C test and module counts
- chore(ssot): sync Stage 2 test and module counts
- chore(ssot): reconcile cloud harvest gate assertion and Track B test counts
- chore(ssot,tests): sync Track A test/module counts and isolate TestCLIDiffIntegration from host code_index.db
- chore(v2.2-w13-w15): sync SSOT test counts
- chore(v2.2-w12.1): sync SSOT test counts
- chore(v2.2-w12): sync SSOT test counts
- test(fleet): add hermetic Wave 8-10 docs-parity contract test
- test(fleet): add hermetic PeerWakeupRelay unit & integration suite
- chore(v2.2-w9-w10): sync SSOT test counts
- test(fleet): verify handoff --to-cid preserves role_hint, artifacts, and hop lineage
- chore(v2.2-w8): sync SSOT test counts (3,512 tests / 250 modules)
- chore(v2.2-w7): sync SSOT test counts (3,502 tests / 249 modules)
- chore(v2.2-w6): reconcile Wave 6 SSOT sync-check parity for flagship /fleet
- chore(v2.2-w5): reconcile SSOT sync-check parity, website routes & empirical baselines

---

## [2.1.6] - 2026-12-25

### Bug Fixes & Hardening
- fix(test-smells): recognize PIL context-manager aliases and Rust branch panic!/unreachable!
  - python_smell_visitor.py & smell_models.py: add getpixel to VRT_DIFF_INDICATORS, pre-collect PIL image aliases across Assign/AnnAssign/With/AsyncWith (e.g. 'with Image.open(...) as saved:') via bounded 2-pass _collect_local_image_vars before BFS walk, tighten recursive _is_pil_image_call
  - rust_smell_scanner.py: add O(n) _has_branch_panic_assert recognizing panic!/unreachable! inside match/if/else branches (with identifier boundary guard) while continuing to flag bare top-level panic!()
  - tests/hooks/test_issue184_hardening.py: add positive/negative regression coverage for both fixes (73/73 in 0.462s, 3,313/3,313 OK, 2/2 staged mutants killed)

---

## [2.1.5] - 2026-12-25

### Features & Architecture
- feat(hooks,verify,llm): implement #184 hardening and #183 LiteRT multimodal flags
  - inline_script_guard.py: ephemeral /tmp inline_exec LRU/TTL storage + pre-flight ast.parse()
  - harness/test_smells/: manifest/crate/scripts/.agents/commands/tests discovery, Rust RS-SM001..003 scanner, image-scoped PIL VRT indicators, SM000 low-coverage warning, by_language counts
  - anti_loop_classifiers.py & anti_loop_hook.py: named swarm add/kill keying and >=3 same-subcommand crosstalk poll threshold
  - role_prompts.py, compaction_advisory.py, pre_invocation_steps.py: role_state_<cid>.json preservation and monotonic max_step_seen cadence
  - output_compactor_hook.py: 8192-char tier for read-only agyis subcommands (excl. doctor --heal) and preserved headings/verdicts with length guard
  - post_invocation_hook.py & drift_auditor.py: ctx>=40% gate for T4 RE materialization and scratch-scoped mkdir/redirection under allow_scratch=True
  - crosstalk.py, crosstalk_baton.py, session_start_hook.py, command_safety_hook.py: origin_model SessionStart advisory (no target_model fallback) and <=24-char swarm(add) pre-validation
  - harness/llm/litert.py: optional --attachment, --vision-backend, and --audio-backend CLI flags with fail-closed attachment routing
  - Synced live test counts (3,301 -> 3,313), added tests/hooks/test_issue184_hardening.py (10/10 in 0.291s), and killed 20/20 staged mutants

### Bug Fixes & Hardening
- fix(hooks,verify,llm): address Stage 3 Hammer review findings (D1-D4, N1-N3)
  - D1 (rust_smell_scanner.py): include '{' in attribute cut so nested fn helpers inside #[test] do not inherit #[test]
  - D2 (drift_auditor.py): block control-flow prefix mkdir bypasses (if/while/until/!), strip leading ./ in scratch root checks, distinguish None vs empty scratch_roots fail-closed
  - D3 (litert.py): route auto + explicit llm_client + attachments directly to ready LiteRT and skip HTTP probe when attachments are present
  - D4 (docs/website): align live module/file counts (218 modules / 209+9, 318 Py AFF files) across modified docs and site
  - N1-N3: remove dead SWARM_LIFECYCLE_MUTATION_ACTIONS/_is_swarm_lifecycle_mutation, scope doctor --heal lookahead to single command segment, anchor _SWARM_WORKER_NAME_RE with \Z
  - Expanded tests/hooks/test_issue184_hardening.py (10/10 in 0.285s, 3,313/3,313 full suite OK, 13/13 staged mutants killed)

---

## [2.1.4] - 2026-12-25

### Highlights (v2.1.4 — Antigravity `v2.43.1` Compat, Watchtower Strict P0, Hooks & 990.4M Regent Field Study)
- **Scope**: Aligns the harness with **Antigravity `v2.43.1` / `agy v1.6.4` / IDE `v2.10.0`** (MCP App `antigravity-file://` viewer + security hardening, short 4-less Gemini `512k` context rules, `52` native slash-command suppressions, fast non-GUI surface version probes in `agyis doctor`, shared string-aware JSONC parser & `0600` atomic `mcp_config.json` writes), ships **Watchtower v2 Strict P0 triage & Fleet View upgrades**, hardens **hooks, micro-mutation routing & Antigravity Mobile plugin icons**, and publishes **5-tier Ultra 20x quota pricing** alongside the **`990.4M`-token Regent empirical field study** on `website/` across `10` commits since `v2.1.3` (`03a20a0`).
- **Verification Baseline**: **`3,301` hermetic tests** across **`217`** recursive `tests/<domain>/test_*.py` modules (`208` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`316` Python files / `18` JS assets, `0` cycles, `0` baseline entries), **`0/0` anti-synthetic rejections/warnings**, **`4` cleanroom RE specs**, **`5` `hooks.json` blocks**, **`32` logical CLI subcommands**, **`35` modular skills**, **`14` Regent Cockpit MCP tools**, **`2` opt-in Desktop themes**, and **`agy plugin validate . --strict --json` clean (`findings: []`)**.

### Antigravity `v2.43.1` / `agy v1.6.4` / IDE `v2.10.0` Compatibility & Security Hardening (`2ce5fd1`, `9f223e2`)
- **MCP App `file` Entrypoint (`antigravity-file://`) & Security Bounds**: Added host-resource `antigravity-file://` handling in `view_re_artifact` and `mcp_app_hud.html` with strict `.rekb`/`.ghidramap` validation on both `name` and `resourceUri` (single-sourced `ALLOWED_RE_ARTIFACT_EXTS`), `512 KiB` pre/post-decode UTF-8/base64 bounds, `resources/read` deduplication, monotonic request-sequence ordering, `isError` state cleanup, `re_artifact` tab preservation across bootstrap, stdin streaming for Node DOM harnesses, and DOM-mounted JS tests.
- **Model Context & Slash-Command Parity**: Added short 4-less Gemini model display-name context-window rules (`512k` for `Gemini Neon`/`Carbon`/`Hydrogen`/`Argon`) and expanded `NATIVE_SYSTEM_SLASH_COMMANDS` to `52` commands with a zero-skill-collision contract test.
- **Fast Non-GUI Surface Probes in `agyis doctor`**: Aligned `agyis doctor` default workspace detection with `Path.cwd().resolve()`, added fast non-GUI Antigravity Desktop/CLI/IDE surface version probes & report rendering, and added the `_fast_doctor_probes()` hermetic stub (`9f223e2`) keeping `tests/runtime/test_doctor.py` at `~0.60s` (`< 1.0s` ADR-015 benchmark).
- **Shared JSONC Parser & Atomic `mcp_config.json` Hardening**: Added shared string-aware stdlib JSONC parser (`harness/utils/jsonc.py`, deduplicating `discovery_subpkg.py` and adopted across `mcp_normalizer.py`, `hygiene_checks.py`, `tool_checks_cua.py`, and `tool_checks_rea.py`) and enforced `0600` atomic writes on `mcp_config.json`.

### Watchtower v2, Strict P0 Triage & Fleet View Upgrades (`75c0a44`, `bc522e5`, `b68fd00`)
- **Strict P0 Triage & Fleet View UI (`75c0a44`)**: Enforced Strict P0 triage, hydrated live session metadata, accelerated transcript scans, and upgraded Fleet View UI.
- **24h Token Rollover Formatting (`bc522e5`)**: Rolled over 24h token formatting from `M` to `B`/`T` in Watchtower & HUD.
- **Workspace Normalization, Skill Dedup & Safety Metrics (`b68fd00`)**: Normalized workspace paths across telemetry/inventory/Watchtower, deduplicated frozen-wheel plugin skills, and added `safety_blocks_24h`.

### Hooks, Micro-Mutation Routing & Antigravity Mobile Plugin Icon (`d85a261`, `5077609`, `00e632b`)
- **Hook Reason Isolation & Swarm Anti-Loop Budget (`d85a261`)**: Isolated blocking `PreToolUse` reasons and added swarm observation anti-loop budget.
- **Python-Backed JS Asset Mutation Routing & CPU SLA (`5077609`)**: Routed Python-backed JS assets to targeted Python tests and hardened CPU SLA assertions.
- **Antigravity Mobile Plugin Icon (`00e632b`)**: Switched `plugin.json` logo to Google-hosted `lh3` mirror for Antigravity Mobile over Remote Control and documented icon sync.

### 5-Tier Ultra 20x Quota Pricing & `990.4M` Regent Empirical Field Study (`edae4dc`, `b152f14`)
- **Quota Pricing & Website Field Study**: Wired 5-tier Ultra 20x quota pricing (`b152f14`) and published the `990.4M`-token Regent empirical field study, dual-polarity art, and Standby Relic Easter Egg on `website/` (`edae4dc`, `b152f14`).

---

## [2.1.3] - 2026-12-23

### Highlights (v2.1.3 — Post-Regent Empirical Hardening & Warm LLM Routing)
- **Scope**: Delivers **6 empirical bugfixes** surfaced by the 184-session Regent retrospective across RE overlay/CLI ergonomics, `PostInvocation` hook loop/false-positive guards, compound `/compact` `.wakeup` hydration, and telemetry `ERROR_RECOVERY` classification, alongside post-`v2.1.2` warm `local_openai` / opt-in `gemini_api` Gemma 4 routing (`8d79a41`) and Python test discovery/mutation routing fixes (`ab7ac3b`, `0fa1b83`).
- **Verification Baseline**: **`3,292` hermetic tests** across **`217`** recursive `tests/<domain>/test_*.py` modules (`208` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`315` Python files / `18` JS assets, `0` cycles, `0` baseline entries), **`0/0` anti-synthetic rejections/warnings**, **`4` cleanroom RE specs**, **`5` `hooks.json` blocks**, **`32` logical CLI subcommands**, **`35` modular skills**, **`14` Regent Cockpit MCP tools**, **`2` opt-in Desktop themes**, and **`agy plugin validate . --strict --json` clean (`findings: []`)**.

### Empirical Post-Regent Bugfixes (184-Session Retrospective)
- **RE Overlay & CLI Ergonomics**:
  - Guarded `lookup_annotations_batch` and `decorate_text_with_overlay` against SQLite signed INT64 `OverflowError` when encountering 64-bit unsigned hex literals (`>= 2^63`) in `agyis re disasm`, and validated VA bounds on overlay writes (`harness/re/knowledge.py`).
  - Accepted both hex and decimal literals (`int(x, 0)`) on `agyis re read --len/--length`, `agyis re disasm --bytes/--len/--length`, and `agyis re scan --window` (`harness/re/cli_parsers.py`).
- **PostInvocation Hook Hardening (`harness/hooks/post_invocation_hook.py`)**:
  - Persisted `last_payload_guard_sig` / `last_payload_guard_step_idx` across `turn_key` transitions to eliminate subagent `PAYLOAD GUARD` re-fire loops.
  - Scoped `CLEANROOM GATE` to sessions whose transcript touched `docs/specs/` with cross-turn unchanged-file deduplication while preserving the same-turn 2-attempt anti-deadlock valve.
  - Required an active RE signal (with JSON-quoted `ServerName` normalization, PascalCase `Arguments` support, and cross-turn `re_active` latching) before emitting `RE MATERIALIZATION` so non-RE repositories receive zero false positives.
- **Compaction Wakeup Hydration (`harness/hooks/pre_invocation_hook.py`, `harness/hooks/pre_invocation_steps.py`)**:
  - Detected unacknowledged post-compaction resumes *before* the native `/compact` slash-command short-circuit so compound `/compact and ...` prompts consume `.wakeup_<cid>.json` instead of overwriting it, with `state_dir` fallback in `pre_invocation_steps.py`.
- **Telemetry Intervention Classifier (`harness/telemetry/extractor.py`)**:
  - Prevented `classify_intervention` from false-flagging recovered turns (`last_tool_failed=False`) as `ERROR_RECOVERY` when the user prompt contains praise, confirmation, or collaborative steering without an explicit error-recovery cue.

### Previously Landed Post-`v2.1.2` Improvements (Included in `v2.1.3`)
- **Warm `local_openai` Serve, Opt-In `gemini_api` Gemma 4 Backend & Scorer Calibration (`8d79a41`)**:
  - Preferred warm loopback `local_openai` servers (e.g. `litert-lm serve` on `:9379`) before spawning cold `litert-lm` CLI subprocesses in `auto` mode to avoid 8 GiB VRAM contention.
  - Added strictly opt-in `gemini_api` backend (`harness/llm/gemini_api.py`) for hosted Gemma 4 26B-A4B / 31B via `gemini-api` CLI (`--stream=false --store=false`, `>=4096` thinking headroom, bounded HTTP 429/503 retries, Free Tier privacy notices), exposed via `--backend`/`--model` across `agyis gui --gemma-brief`, `agyis audit score`, `agyis re summarize`, `policy.toml` `[local_llm].gemini_api_model`, Watchtower MCP `run_watchtower_brief`, and HUD fleet pills.
  - Calibrated `_SCORER_SYSTEM_PROMPT` anchors for local 4B models and documented empirical Helium effort routing (`low`/`medium`/`high`).
- **Python Test Discovery & Mutation Routing (`ab7ac3b`, `0fa1b83`)**:
  - Switched leading-dot and non-importable directories to `unittest discover` (`ab7ac3b`).
  - Routed nested Python modules to sibling/ancestor Python tests instead of Cargo (`0fa1b83`).

---

## [2.1.2] - 2026-12-21

### Highlights (v2.1.2 — Auto-Heal UI, Shared `$0` Local Gemma LiteRT Stack, `/watchtower` Skill & `#179`/`#180`)
- **Scope**: Closes **#179** (Node ESM hygiene in `hud_fleet.js` -> `0` `agyis doctor` warnings) and **#180** (non-onboarded repo micro-mutation gate exemption, O(1) build-bundle exclusions, and slow monolithic baseline auto-scaling), adds interactive **Fleet & DAG Auto-Heal UI controls** + high-contrast active tier fix, promotes a **shared `$0`-cost Local Gemma LiteRT stack** (`harness/llm/litert.py`) across Watchtower MCP, RE (`agyis re summarize`), and Audit (`agyis audit score`), and ships the modular **`/watchtower` skill** (`35` modular skills).
- **Verification Baseline**: **`3,280` hermetic tests** across **`217`** recursive `tests/<domain>/test_*.py` modules (`208` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`313` Python files / `18` JS assets, `0` cycles, `0` baseline entries), **`0/0` anti-synthetic rejections/warnings**, **`0` `agyis doctor` warnings**, **`5` `hooks.json` blocks**, **`32` logical CLI subcommands**, **`35` modular skills**, **`14` Regent Cockpit MCP tools**, **`2` opt-in Desktop themes**, and **`agy plugin validate . --strict --json` clean (`findings: []`)**.

### Fixes
- **ESM Hygiene in `hud_fleet.js` (Closes #179)**: Removed the CommonJS UMD `module.exports` footer from `harness/gui/assets/hud_fleet.js` (`window.AgyisHudFleet` / `globalThis.AgyisHudFleet` retained), clearing the `agyis doctor` `Node Script Hygiene` warning (`0 Warnings`).
- **Non-Onboarded Micro-Mutation Gate & Build Bundle Exclusions (Closes #180)**:
  - Added `is_repo_onboarded_for_mutation()` (with linked Git worktree `commondir` primary-root and intermediate monorepo subpackage ancestor discovery via `iter_repo_onboarding_roots()`) so external repositories without `/onboard` (`.agyis/`) rely on native test verification (`TIER_RANKS["pkg"]`) instead of blocking `git commit`/`git push` on slow monolithic mutation runs.
  - Added `is_generated_build_artifact()` (`dist/`, `build/`, `out/`, `.next/`, `.nuxt/`, `.output/`, `.svelte-kit/`, `coverage/`, `node_modules/`, `target/`, `*.min.{js,mjs,cjs}`, `*.bundle.*`, `*.chunk.*`, `*.cjs`) with O(1) file-header short-circuiting in `_iter_diff_added_lines()` and a `2,000`-char minified single-line cap, eliminating multi-minute CPU stalls on committed build bundles.
  - Added slow-suite baseline guardrail (`SLOW_BASELINE_THRESHOLD_SEC = 10.0`) emitting immediate unbuffered ETA notices and auto-scaling default `--max-mutants` when `.agyis/test_manifest.json` is absent.
- **Active-Tier Contrast Fix**: Pinned high-contrast Crimson Regent (`#dc143c`/`#fff7f8`) and reversible Aegis Blue (`#2557ff`/`#eef4ff`) active chip styles on `.wt-tier-btn.active` in `mcp_app_hud.html` and `watchtower_v2.css`.

### Added
- **Shared `$0`-Cost Local Gemma LiteRT Stack (`harness/llm/litert.py`)**: Pure-stdlib runtime detector (`detect_local_gemma_runtime`) and JSON router (`run_local_gemma_json`: on-device `litert-lm` / `gemma4-26b` -> loopback OpenAI-compatible `LocalLlmClient` -> deterministic domain fallback) shared across **Watchtower MCP** (`harness/watchtower/local_intel.py`, `run_watchtower_brief`, `agyis gui --gemma-brief`), **RE** (`harness/re/summarize.py`), and **Audit** (`harness/llm/scorer.py`).
- **Fleet & DAG Auto-Heal UI & Personalized Gemma Brief**:
  - Added scoped `--item <id>` support to `harness/crosstalk/autoheal.py` / `agyis crosstalk autoheal` and extracted `harness/gui/mcp_app_watchtower.py` exposing `app_watchtower_autoheal` (`visibility: ["app"]`) and `run_watchtower_brief` (`visibility: ["model", "app"]`, `14`-tool Regent Cockpit catalog).
  - Upgraded `mcp_app_hud.html` with a live Auto-Heal policy bar (`D6 Dry-Run`, `Arm`/`Disarm`, `Pause`/`Resume`), inline D6 feedback strip, per-item `Dry-Run` + two-click `⚡ Auto-Heal` buttons strictly gated to eligible `health`/`env` P0s, and a collapsible `$0` Local Gemma personalized operator brief (`operator_coaching`, `recommendations`, inline `item_hints`).
  - Upgraded read-only `:40624` `hud_fleet.js` with `Auto-Heal Eligible` pills, `Copy Heal CLI` actions (strictly zero `POST`), and live personalized Gemma brief rendering over SSE.
- **`/watchtower` Modular Skill (`harness/skills/watchtower/`)**: Added `SKILL.md` (`78` lines), `references/mcp-and-autoheal.md`, `.agents/skills/watchtower` symlink, and `ops`/`workflow`/`continuity` preset registrations so agents invoke Watchtower MCP tools reliably on demand.

---

## [2.1.1] - 2026-12-21

### Highlights (v2.1.1 — Workstation Watchtower v2 & Post-Regent Polish)
- **Scope**: Ships **Workstation Watchtower v2 (Phases 1–4)** (`#132`, `#133`, `#134`) — zero-token bounded transcript/pulse engine, read-only SSE & MCP App integration, live Fleet HUD UI, D6-guarded `agyis crosstalk autoheal`, and opt-in `agyis-watchtower.service` (`0` new top-level CLI subcommands) — alongside **Post-Regent Polish** (`audit_test_fitness` warm latency optimization and `agyis re disasm` inline symbol decoration).
- **Verification Baseline**: **`3,257` hermetic tests** across **`214`** recursive `tests/<domain>/test_*.py` modules (`205` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`310` Python files / `18` JS assets, `0` cycles, `0` baseline entries), **`0/0` anti-synthetic rejections/warnings**, **`5` `hooks.json` blocks** (`8` Python modules / `9` member checks), **`32` logical CLI subcommands**, **`34` modular skills**, **`2` opt-in Desktop themes**, and **`agy plugin validate . --strict --json` clean (`findings: []`)**.

### Workstation Watchtower v2 (Phases 1–4)
- **Zero-Token Watchtower Engine & Scanners (`harness/watchtower/{metrics,scanners,engine}.py`)**: Added bounded LRU `(mtime_ns, size)` transcript scanner, 5s zero-cost live pulse, Vibe Score, AI Psychosis Index, `[CROSSTALK-V1]` `Gen N` lineage collapse & superseded ancestor suppression, 45m active-WIP grace vs stale WIP, optional read-only OpenCode scanner, and host health probes (`telemetry.db` ingestion lag, failed critical `systemd --user` units, home disk pressure).
- **Server SSE & MCP App**: Added read-only `GET /api/v2/watchtower/{state,stream,pulse}` (SSE `text/event-stream` with loopback CORS and clean disconnect/shutdown) and read-only `get_watchtower_state` MCP tool (bounded `< 950 KiB`).
- **Fleet HUD UI**: Added `harness/gui/assets/hud_fleet.js` (SSE + fallback, stacked/split responsive UI, tier filters, Macro Verdict strip, `Gen N` & `↗ Heal` pills, 24h Compute+Sleep SVG, Vibe Score, AI Psychosis click-to-pin tooltip) and upgraded `mcp_app_hud.html` `#panel-fleet` under strict CSP (preserving Crimson Regent default and reversible Aegis Blue palette).
- **D6-Guarded Auto-Heal & Opt-In Systemd**: Added `harness/crosstalk/autoheal.py` (strict `health`/`env` P0 allowlist, mandatory fail-closed `strict=True` dry-run preflight, default `dry_run`, cooldown/daily cap/pause circuit breaker, auto-reconcile `RESOLVED`) and `harness/gui/systemd.py` (`agyis-watchtower.service` with `Nice=10`, `MemoryHigh=128M`, `MemoryMax=256M`), wired under `agyis crosstalk autoheal` and `agyis gui --watchtower`/`--watchtower-service` (`0` new top-level CLI subcommands).

### Post-Regent Polish
- **`audit_test_fitness` Warm Latency Optimization**: Switched scanning to `os.scandir` with thread-safe bounded LRU gitignore and stat-digest caches guarded against TOCTOU/racy-mtime hazards, cutting warm scan latency to `~5 ms` locally (fixing the `ubuntu-latest` Python 3.12 `< 50 ms` CI flake in `tests/cli/test_issue88_assertion_evasion.py:352`).
- **`agyis re disasm` Inline Symbol Decoration**: Added inline symbol decoration for unprefixed hex VAs (`2040:`, x86/ARM64 call/branch targets including `cbz`/`tbz`, RIP-relative `# <hex>` comments) with raw opcode byte & immediate immunity, plus resolved binary display name when `--binary` is omitted.
- **`guard_package_manager_cmd` Non-Watch Runner Guard**: Updated `_NON_WATCH_BODY_RE` in `harness/discovery_manifest.py` so `package.json` scripts wrapping Python or other non-JS/non-watch runners (`python`/`python3`, `pytest`, `unittest`, `agyis`, `cargo`, `go test`, `make`) are not rewritten with `-- --no-watch` during JS mutation checks.

---

## [2.1.0] - 2026-12-21

### Highlights (v2.1.0 "Regent" — Waves 0–7)
- **Scope**: Ships the full **Regent** milestone across **Waves 0–7**: universal lossless `PostToolUse` MCP pruning, active `PreToolUse` REA autopilot with read-only `auto_approve`, quarantined `.dirtyroom/dirtyroom.db` v2 overlay with `<=1.5 KiB` compaction auto-hydration, Tier-1 `re` acceleration (`read`, `scan v2`, `vtable`, x64 RIP-relative `xrefs`, `sync-db`, streaming `pcap v2`/`diff`, `chmod 444` vault), `.agyis/policy.toml` + bounded `PostInvocation` hook + `automation`/`workflow` CLIs + dual-role Gemma 4 26B local-LLM scorer, graduated **Crimson Regent Cockpit** MCP App & read-only `:40624` Watchtower v2, zero-token `metadata.user_markdown` strips, opt-in Crimson Regent Desktop/CLI themes, and the Obsidian-Crimson / Porcelain-Carmine website redesign with the `/regent/` 4-interactive-showcase route.
- **Verification Baseline**: **`3,222` hermetic tests** across **`208`** recursive `tests/<domain>/test_*.py` modules (`199` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`304` Python files / `17` JS assets, `0` cycles, `0` baseline entries), **`0/0` anti-synthetic rejections/warnings**, **`5` `hooks.json` blocks** (`8` Python modules / `9` member checks), **`32` logical CLI subcommands**, **`34` modular skills**, **`2` opt-in Desktop themes**, and **`agy plugin validate . --strict --json` clean (`findings: []`)**.

### Breaking Changes & Migration Notes
- **Electron CDP Injection Removed (Wave 1)**: Legacy Electron CDP injection (`harness/gui/cdp.py`) is removed in favor of the graduated stdio MCP App (`agyis gui --mcp`, `ui://agyis/hud.html`) and standalone read-only Watchtower v2 (`http://127.0.0.1:40624`).
- **Stage Transition Payload Rename (`P2-W-6`, Wave 1)**: `psl_stage_transition_payload.json` is renamed to `agyis_stage_transition_payload.json`. `harness/subagents/truth.py` retains a **1-release read-only fallback** with a deprecation warning in `v2.1.0` (scheduled for removal in `v2.2.0`).
- **SSH `ControlPath` Namespace Rename (Wave 1)**: OpenSSH ControlMaster sockets moved from `~/.cache/psl/ssh/cm_%C` to `~/.cache/agyis/ssh/cm_%C` (`0700`). Existing idle sockets expire naturally via `ControlPersist=10m`; `agyis doctor --heal` reports stale legacy directories.
- **Withdrawn Tracks**: Issue `#135` / `ADR-029` (Spatial Terminal Multiplexing & Swarm Council) and the cross-node mesh / `opencode_audit_v2_ingestor` stub flag are withdrawn/removed in `v2.1.0`, superseded by Antigravity native `/swarm`, `#91` `run_workflow` templates, and single-hub `agyis sync`.

### Waves 0–7 Summary
- **Wave 0 — Telemetry Dedup & `v2.42` Drift Fixes**: Coalesce-safe `tool_calls` dedup, error snippet cleanup, `agyis audit deduplicate`, hub SQLite/PG dedup upgrade (`storage_dedup.py`), `v2.42` runtime drift fixes, Helium routing rules, `auto_approve` decision ranking, nested `rootCid` handling, and `plugin validate` gate integration.
- **Wave 1 — CDP Removal, Contract Cleanups & Refactoring**: Removed legacy Electron CDP injection while preserving Watchtower `:40624` and MCP App; renamed `psl_*` payloads/SSH `ControlPath`; withdrew `ADR-029`/mesh and pruned v1 shims; unified `gate_state`/`wire_compat`, `re` guards/env, and systemd helpers; split `anti_loop_classifiers` and `discovery_git`.
- **Wave 2 — Universal Lossless MCP Pruner & Active `PreToolUse` REA Autopilot**: Added universal `PostToolUse` MCP pruner with lossless-default REA sanitizer and `was_pruned` accounting for spilled outputs; repaired **5** output compactor bugs with an RE `8 KiB` budget and 1-strike safety breaker; added active `PreToolUse` REA autopilot, VA resolver, and read-only `auto_approve` wired through `composite_dispatch.py`.
- **Wave 3 — Quarantined RE Overlay, Unified Cache & Compaction Hydration**: Added quarantined `.dirtyroom/dirtyroom.db` v2 knowledge overlay (`annotations`, `structs`, `struct_fields`, `unknowns`, `working_set`) and CLI; unified Tier-1 atomic LRU cache with daemon handle caching and priming timeout; added `<=1.5 KiB` Regent RE working-set `.wakeup` auto-hydration across compaction; added `agyis verify --sync` declarative `REA 6.9.0` obligation ledger promotion and overlay auto-decoration.
- **Wave 4 — Tier-1 RE Acceleration & Immutable Capture Vault**: Added sub-millisecond `agyis re read` with shared RE CLI helpers; `scan v2` (`--access`/`--imm`/`--intersect`), `vtable`, and x64 RIP-relative `xrefs`; headless Ghidra `export_symbols.py` and `agyis re sync-db`; differential streaming `pcap v2` / `diff` and `chmod 444` immutable capture vault; multi-VA/aliases/vault guard with scoped `dirtyroom.env` auto-loading.
- **Wave 5 — Policy, Bounded `PostInvocation`, Automations, Workflows & Local-LLM Scorer**: Added stdlib `tomllib` `.agyis/policy.toml` loader and strict schema validation; active bounded `PostInvocation` hook (`hooks.json` block `5`) with a **2-attempt anti-deadlock valve**; disabled-by-default Antigravity `sidecar.json` cron templates and `agyis automation` CLI (`31`); `#91` `run_workflow` `.py.tmpl` library, atomic barrier ledger, and `agyis workflow` CLI (`32`); dual-role stdlib **Gemma 4 26B** local-LLM client (`agyis audit score`, `agyis re summarize`, and `pipeline/` `LiteRTAgentConfig` adapter); graduated `#91`/`#134` flags.
- **Wave 6 — Crimson Regent Cockpit, Watchtower v2, Zero-Token UX & Desktop Theme**: Graduated `interactive_cockpit_mcp` and `watchtower_v2` to GA default-ON; introduced shared read-only `harness/gui/watchtower_data.py` backing both the 11-tool stdio MCP App (`ui://agyis/hud.html` + non-scrolling `ui://agyis/card.html`, `io.modelcontextprotocol/ui` filtering, MCP `annotations`, fixed `toggle-aux-pane`) and hardened RO `:40624` Watchtower v2 (`Sec-Fetch-Site`/Referer CSRF guard, CSP, `405` on mutations); added zero-token `metadata.user_markdown` (`systemMessage: ""`) Regent session & 50 KiB MCP milestone strips; bundled opt-in WCAG-AA **Crimson Regent** Dark/Light Desktop themes (`themes/crimson-regent-{dark,light}.json` + ambient SVG wallpapers), CLI theme template, and enriched `plugin.json`.
- **Wave 7 — Obsidian-Crimson Website Redesign & `/regent/` Showcase**: Migrated CSS tokens, optics JS, manifest, SVGs, and bespoke hero/showcase/OG art plates to **Obsidian-Crimson** (dark) / **Porcelain-Carmine** (light); added sanitized `pipeline/export_regent_metrics.py` (`website/data/regent.json`, `8` bundles locked in `manifest.json`) and the 4-interactive-showcase `/regent/` route across a 7-route primary nav (`11` total HTML routes) with Pages CI and test lockstep while preserving the `4,815`-session empirical corpus.

---

## [2.0.3] - 2026-12-20

### Highlights (v2.0.3 Telemetry Calibration, Test Hygiene & v2.1.0 Plan)
- **Scope**: Ships empirical `cc5e97c2` telemetry calibration (`T1–T4`), Cluster B3 test hygiene (`P2-T-2..4` + `<1.0s` ADR-015 benchmarks), `truth.py`/`audit_v2_helpers.py` polish, Antigravity `v2.42.0` / `agy 1.6.1` target refresh, and the `v2.1.0` roadmap plan across **`3,125` hermetic tests** (`183` recursive `tests/<domain>/test_*.py` modules: `174` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`269` Python files / `20` JS assets, `0` cycles, `0` baseline entries), and **`0/0` anti-synthetic warnings/rejections**.

### Telemetry, Quota Pricing & HUD (`T1–T4`)
- **Post-Compaction Cold-Cause Bucket (`T1`)**: Added `short_gap_post_compaction` attribution aligned to `step_type=23` boundaries (`harness/telemetry/extractor_steps.py`, `harness/trajectory/fleet_tokens.py`, `harness/trajectory/fleet_tokens_helpers.py`) while preserving exact `short_gap` sum invariants.
- **Empirical Quota Pricing & Inventory Audit (`T2`, `T3`)**: Added `harness/trajectory/quota_pricing.py` (empirical `cc5e97c2` model/tier rates, `CARBON_3X_SURCHARGE`, Paid Pro pool math, and `compute_est_to_actual_ratio`) and `harness/trajectory/customization_inventory.py` (`agyis audit inventory` offline Turn-0 customization token estimator with symlink dedup and `eager: true` MCP warnings). Surfaced quota estimates in `agyis status` (`harness/commands/status.py`, `harness/commands/audit.py`).
- **HUD `idle_ttl` Badge (`T4`)**: Added `>=240s` idle TTL gap detection and `cache_miss_reason: "cache_ttl_expired"` surfacing in `harness/gui/assets/{hud,hud_inspector,hud_rpc}.js`. Guarded `prevLlmTsMs` updates with `(inTok > 0 || cacheTok > 0 || hasAuthUsage)` so 0-token stub `PLANNER_RESPONSE` rows never mask a real TTL gap.

### Test Hygiene & Benchmarks (Cluster B3)
- **Helper Dedup & Guard Cleanup**: Extracted shared hermetic helpers under `tests/helpers/{env,git,http,protobuf}.py`, removed redundant assertions/guards across `47` test files, and optimized `test_website_routes_and_sync.py` and `test_frozen_wheel_packaging.py` for `<1.0s` ADR-015 compliance.

### Polish, Target Refresh & v2.1.0 Roadmap
- **Subagent Pause & Exit-1 Predicate Polish**: Aligned `harness/subagents/truth.py` (`status in ("pausing", "paused")`) with `command_safety_hook.py` and tightened `pipeline/audit_v2_helpers.py` `';pager=cat '` normalization.
- **Platform Targets & `v2.1.0` Plan**: Refreshed target references to Antigravity `v2.42.0` / `agy 1.6.1` across docs, updated `docs/official-specs/cli-palette.md` (`audit inventory`), and added `docs/plans/v2_1_0_plan.md`.
- **GUI & Site Version Parity**: Bumped `harness/gui/assets/mcp_app_hud.html` `appInfo.version` and `website/index.html` hero release anchor to `2.0.3`.

---

## [2.0.2] - 2026-12-20

### Highlights (v2.0.2 Hardening & Cache Optimization Release)
- **Wave Summary & Scope**: Ships Wave A1–A5 runtime/hook/telemetry/test hardening, Hammer P2 polishes, Cluster B1 (`P2-CI-2,3,5,7`) CLI/pipeline/branding cleanup, and Cluster B2 (`P2-W-4,5`) website CSS/asset pruning across **`3,118` hermetic tests** (`181` recursive `tests/<domain>/test_*.py` modules: `172` + `9` E2E), **`100.0/100` AFF `--strict-no-baseline`** (`266` Python files / `20` JS assets, `0` cycles, `0` baseline entries), **`0/0` anti-synthetic warnings/rejections**, and **`4` composite `hooks.json` blocks** (consolidating `PreToolUse` `5 -> 1` and `PostToolUse` `2 -> 1` subprocesses while keeping all `8` member hook modules verified).

### Performance & Hook Hardening (Wave A1, A4, A5)
- **Authoritative `pause_gate.json` Zero-Kill Fix (A1)**: Updated `is_pause_gate_active()` in `harness/hooks/command_safety_hook.py` and `_is_globally_parked()` in `harness/subagents/liveness.py` so an explicit non-paused `pause_gate.json` `status` (e.g. `"resumed"`) returns `False` immediately without falling through to `PARKED_STATE.md`, and restricted `PARKED_STATE.md` fallback matching to line-anchored status fields (`_PARKED_STATUS_LINE_RE`). Added `.strip()` normalization in `mcp_normalizer.py`.
- **Role-Pinning Cadence & Step-0 Cache Stability (A4)**: Relaxed `DEFAULT_ROLE_PINNING_CADENCE` from `10 -> 20` in `harness/hooks/role_state_store.py` (preserving `AGYIS_ROLE_PINNING_CADENCE` override) and narrowed `defer_fallback_step0` to `child_fallback` only so root sessions pin immediately at Step 0 instead of deferring to Turn 1.
- **In-Process Composite Tool Hook Dispatch (A5)**: Added `harness/hooks/composite_dispatch.py` to execute `PreToolUse` (`5 -> 1` subprocess: `command-safety -> anti-drift -> anti-loop -> verification-fence -> token-proximity`) and `PostToolUse` (`2 -> 1` subprocess: `compactor -> post-verification-fence`) in a single Python process with exact regex matcher parity, per-hook fail-open isolation, deterministic `deny` short-circuiting, stripped-arg `overwrite` sync, `AGYIS_STRICT_PERMISSION_PASSTHROUGH` preservation, and uncompacted `PostToolUse` input forwarding. Kept all legacy individual runner aliases intact and expanded composite members in `harness/runtime/hygiene_checks.py` (`(ValueError, ImportError, SyntaxError, OSError)` guard).

### Telemetry Diagnostics & Hermetic Tests (Wave A2, A3)
- **Hermetic `systemd` Test Isolation (A2)**: Audited all `18` `systemd`-referencing test suites; fixed live `~/.config/systemd/user` leaks in `tests/telemetry/test_sync_service.py` (with sentinel regression test) and `tests/cli/test_cli_sync_auth_remote.py`, and hardened `tests/release/test_upgrade_automation_and_install_ux.py` and `tests/delivery/test_onboard_report.py` (`_probe_systemd_summary` mocked).
- **MCP Eager-Fallback Guard & 3-Way `short_gap` Split (A3)**: Added `MCP_EAGER_FALLBACK_THRESHOLD = 5000` detection and 3-way `short_gap` attribution (`short_gap_swarm_message`, `short_gap_hook`, `short_gap_pure_tool`, preserving exact `cold_causes["short_gap"]` sum invariants and guarding nullable `steps.idx`) in `harness/trajectory/fleet_tokens.py`, surfaced in both `agyis status` (`--json` + text) and `agyis audit fleet-tokens`.
- **Status A5 Parity**: Added `pre-tool-use` and `post-tool-use` descriptions in `harness/commands/status.py` and aligned `tests/cli/test_cli.py` and `tests/cli/test_status.py` with the `4` live `hooks.json` targets.

### CLI, Pipeline, Branding & Website Cleanup (Cluster B1 & B2)
- **CLI & Spec Hygiene (`P2-CI-2`, `P2-CI-3`, `P2-CI-7`)**: Pruned dead `agyis agents` flags (`--override`, `--no-dedup`, `--bundle`, `--scope`, `--model`; also dropped stale `--bundle` ref in `docs/official-specs/custom-agents.md`), wired `verify --test-path` on `harness/cli_parsers_core_ext.py`, and swept residual `PSL` product branding across `harness/remote/`, `server/{auth,storage}.py` (preserving fail-fast `P1-CI-5` legacy env validation), `harness/rules/AGENTS.md`, and 5 skills.
- **Pipeline Exit-1 Predicate Accuracy (`P2-CI-5`)**: Tightened `build_benign_exit_1_predicate` in `pipeline/audit_v2_helpers.py` (separator normalization, `--exit-code` exclusion, `git grep`, `PAGER=cat `, quoted leading tokens, `/git diff`/`/git grep`) and fixed `SyntaxError`/`Traceback` double-subtraction in `pipeline/classify_failures.py`.
- **Website CSS & Asset Pruning (`P2-W-4`, `P2-W-5`)**: Pruned `94` strictly unused CSS classes (`137` dead rules, `27` dead selectors, `11` empty `@media` blocks; `website/styles.css` `-939` lines / `-19,875` bytes) plus `3` duplicate rule blocks, and deleted `5` unreferenced raster marks under `website/brand/raster/`.
- **GUI Version Parity**: Bumped `harness/gui/assets/mcp_app_hud.html` `appInfo.version` to `2.0.2`.

---

## [2.0.1] - 2026-12-17

### Breaking Changes
- **Breaking (Telemetry Hub Server Env Vars & v1.x Upgrade — `P1-CI-5`)**: Legacy `PSL_*` server environment variables now fail fast at startup/auth validation with no silent fallback (`PSL_GITHUB_ORG` -> `AGYIS_GITHUB_ORG`, `PSL_GITHUB_TEAM` -> `AGYIS_GITHUB_TEAM`, `PSL_CORS_ORIGINS` -> `AGYIS_CORS_ORIGINS`, `PSL_AUTH_CACHE_MAX_ENTRIES` -> `AGYIS_AUTH_CACHE_MAX_ENTRIES`, `PSL_HUB_TEST_AUTH` -> `AGYIS_HUB_TEST_AUTH`). Existing v1.x deployments upgrading to `v2.0.1` must also pin `POSTGRES_DB=psl_telemetry` / `POSTGRES_USER=psl_admin` in `.env` (or dump/restore into `agyis_telemetry` / `agyis_admin`), migrate `/opt/psl/telemetry-hub` -> `/opt/agyis/telemetry-hub` (or override `DEPLOY_DIR`), and switch `psl-telemetry-hub.service` -> `agyis-telemetry-hub.service` (see `server/README.md`).

### Highlights (v2.0.1 Hardening Release — `40/40` Shipped Items across Wave A & Wave B)
- **Wave Summary & Scope**: Ships all `40` prioritized hardening fixes (`20 P1` + `4 TEL` + `16` curated Tier C1 `P2` items) across `3,097` hermetic tests (`179` recursive `tests/<domain>/test_*.py` modules), `100.0/100` AFF `--strict-no-baseline` (`265` Python files / `20` JS assets, `0` cycles, `0` baseline entries), and `0/0` anti-synthetic warnings/rejections. The remaining `10` high-churn/breaking Tier C2 `P2` items (including `psl_stage_transition_payload.json`) are deferred to `v2.0.2`/`v2.1.0`.

### Bug Fixes & Hardening
- **Telemetry Extraction, Lineage & Sync (`TEL-1`–`TEL-4`, `P1-RT-1`, `P2-RT-3`, `P2-RT-4`)**:
  - Streamed all sibling `gen_metadata` and `steps` rows with `fetchmany(256)` (`TEL-1`, removing `LIMIT 500`/`1000` clipping while preserving newest-first preference), deduplicated rewound append-only `step_index` transcript rows (`latest` wins), and treated `gen_metadata` as the authoritative disjoint source for visible `total_output_tokens` vs `total_thought_tokens` with downward re-harvest correction (`TEL-2`).
  - Auto-detected and rewrote legacy `agyis-sync.service` units missing explicit `Environment=AGYIS_TELEMETRY_DB=` (`TEL-3`); guarded parent-edge persistence against self-references, cycles, reverse edges, and timestamp-inverted pointers, added bounded (`max_hops=16`) recursive `workspace_path` inheritance across ingestion and query paths, and introduced idempotent `harness.telemetry.lineage_repair` (`--dry-run` / apply) (`TEL-4`).
  - Guarded `local_dirty = 0` sync push updates with pre-POST `(total_steps, file_size_bytes, end_time)` snapshot predicates (`P1-RT-1`), batched `.ignored_empty_transcripts` disk flushes with `OSError` warning logging (`P2-RT-3`), and surfaced config/credentials parse errors in `watch_and_sync()` (`P2-RT-4`).
- **Hooks, Role Pinning, GUI & Runtime (`P1-RT-2`–`P1-RT-5`, `P2-RT-1`, `P2-RT-2`, `P2-RT-5`–`P2-RT-7`, `P2-CI-4`)**:
  - Normalized ISO-8601 task message timestamps and preserved `transcript_cleared` on `OSError` (`P1-RT-2`), threaded `state_dir` through `_evaluate_commit_gate` (`P1-RT-3`), safely coerced `null`/bool/non-numeric sticky checkpoints and returned `ROLE_DEEP_EXECUTION` (`child_fallback`) on child errors (`P1-RT-4`).
  - Cleared step inspector detail on 0-step conversation switches (`P1-RT-5`), added 30s `REQUEST_TTL_MS` eviction for in-flight MCP HUD RPC requests (`P2-RT-1`), and bumped `mcp_app_hud.html` `appInfo.version` to `2.0.1`.
  - Preserved exception details in doctor auto-healing (`P2-RT-2`), searched all `app_dirs` in fleet token transcript discovery (`P2-RT-5`), warned and failed closed on non-boolean feature-flag overrides (`P2-RT-6`), preserved `max(loc)`/`max(cc)` on duplicate AFF `qualname`s (`P2-RT-7`), and counted pytest `0 passed, N error` failures in `agyis audit certify` (`P2-CI-4`).
- **Delivery, Upgrade, Crosstalk & Remote Hardening (`P1-CI-1`–`P1-CI-4`, `P2-CI-1`, `P2-CI-6`, `P2-CI-8`)**:
  - Preferred `UV_TOOL_BIN_DIR` / `XDG_BIN_HOME` / `~/.local/bin/agyis` over stale `PATH` binaries (`P1-CI-1`), fixed `dev_symlink` no-op detection, clean-tree enforcement, and branch-preserving rollback (`P1-CI-2`), separated immutable `audit_project_lineage` from cycle-checked `project_lineage` on `--reset-custody` (`P1-CI-3`), and preserved cached update metadata on transient network failures with a 30-minute error backoff (`P1-CI-4`).
  - Surfaced non-zero `systemctl` errors and broken symlinks in upgrade systemd unit management (`P2-CI-1`), replaced silent exception swallows with `_logger.warning(...)` across delivery and remote runners (`P2-CI-6`), and enforced explicit `https://` release URL checks alongside an anchored prerelease regex in `.github/workflows/release.yml` (`P2-CI-8`).

### Documentation, Website & Test Suite
- **Hermetic Test Isolation & Sub-Second Benchmarks (`P1-T-1`–`P1-T-5`, `P2-T-1`)**: Fixed `AGYIS_CONFIG_DIR`/`AGYIS_DATA_DIR` isolation leaks across E2E, `test_crosstalk_delivery.py`, and `test_rea_cleanroom.py`; isolated `ANTIGRAVITY_APP_DATA_DIR` across hook/cockpit/upgrade suites and adopted `git fast-import` in `test_changelog.py` (bringing 9/10 slow modules strictly under `1.0s`); and restored exact contract assertions (`0` `SM004`/`SM006` issues).
- **Website Performance, SEO, Telemetry & Doc Parity (`P1-W-1`–`P1-W-5`, `P2-W-1`–`P2-W-3`, `P2-W-7`)**: Refreshed `website/data/` surface inventory (`--surfaces-only`, preserving the `4,815`-session empirical `totals`), removed `"psl-agy-harness"` slug residuals, gated QA text-box scanning and eliminated idle `rAF` / background-tab `setInterval` CPU burn in `website/app.js`, added `<link rel="canonical">` across all 10 routes + `twitter:*` tags on `brand/`, pinned Docs URLs to `main`, aligned image/lightbox dimensions (`1920x1086`, `1024x1024`), harmonized blog metadata, reconciled `v2.0.0-rc4` (`3,059`) and `-65.3%` rules-diet figures, updated pre-refactor `tests/` and spec links across `docs/official-specs/` and `docs/specs/`, and cleaned placeholder `file://` URI syntax in `lifecycle-hooks.md`.

---

## [2.0.0] - 2026-12-17

### Highlights (v2.0.0 GA — Built atop `v2.0.0-rc0..rc4` and `v1.2.13`)
- **GA Quality & Security Architecture**: `3,069/3,069` hermetic tests (`176` recursive `tests/<domain>/test_*.py` modules), `100.0/100` AFF `--strict-no-baseline` (`264` Python files / `20` JS assets, `0` cycles, `0` grandfathered baseline entries), `0/0` anti-synthetic warnings/rejections, `0` shipped custom `.md` agents / `-65.3%` rules token diet / `34` single-source skills (`<= 130` lines, `agentskills.io` v1.0) / `9` built-in role-pinned playbooks, `30` logical CLI subcommands including `agyis flags` channel gates (`interactive_cockpit_mcp` OFF on `stable` GA / ON on `rc` & `dev`), `agyis checkpoint prep` + atomic `.wakeup_<cid>.json` envelopes, and `agyis crosstalk handoff --reset-custody`.
- **Antigravity `2.41.2` (`agy 1.5.32`) Runtime & Hook Hardening**: Chromium space-joined `setproctitle` argv / `sidecar_sdk/register_loader.js` / `ELECTRON_RUN_AS_NODE=1` CDP process detection (`0` false positives), same-origin HTTP LanguageServer endpoint discovery & `:40624` `hud_stream.js` `baseUrl` isolation, cyclic `parent_id` guard in Trajectory HUD lineage resolution, `PLANNER_RESPONSE` (`step_type=15`) invocation-based checkpoint horizon (`checkpoint_invocations`), `0`-token UI-only notices (`systemMessage=""` with `user_markdown`), `swarm_members.py` `members.json` `>4h` / `stopped` worker liveness, and `/pause`+`/resume` `2.41.0–2.41.2` guardrails.
- **Human-First Orbital Aegis `v2.0` Website & Documentation Revamp**: `4,815`-session empirical telemetry (`11.89B` input+cache tokens, `92.11%` prompt-cache hit rate), Clear-View Hero Cinema Windshield + Docked 2-Row Cockpit Console + Antigravity-inspired dual-polarity Orbital Cursor ring, real sanitized `Trajectory Debug View` captures (`agyis gui`), Project Immortal cleanroom RE proof, Pilot's Seat `"Meet your flight crew"` (`#crew`), `Field Notes` (`/blog/`) with 4 dispatches (GA launch dispatch + 3 empirical case studies), Orbital Aegis themed footer, Obsidian & Porcelain dual polarity, and revamped `README.md` / `docs/`.

---

## [2.0.0-rc4] - 2026-12-16

### Highlights (v2.0.0 Release Candidate 4)
- **CI-Deterministic `default`-CID Safe Scratch Replay Fix**: Updated `test_historical_fstring_failures_replay` in `tests/hooks/test_command_safety.py` to match safe workspace or state-scoped `scratch/(?:[^/\s]+/)?exec_<hash>.py` promotion targets, verify extracted scripts exist on disk, explicitly exercise the CI `cid == "default"` (`<state_dir>/scratch/default/exec_<hash>.py`) fallback path across both CI and local workstations, and isolate `TestCommandSafety` with a hermetic `HOME` fixture (`3,059` tests across `176` modules).
- **Clean Pre-Release Verification Cut**: Cut `v2.0.0-rc4` atop `v2.0.0-rc3` (`236bc41`) with `uv.lock`, manifests, OG cards, docs, and static site synchronized and passing all strict release, AFF (`100.0/100`, `0` baseline), anti-synthetic (`0` rejections, `0` warnings), and plugin validation gates.

---

## [2.0.0-rc3] - 2026-12-16

### Highlights (v2.0.0 Release Candidate 3)
- **Fleet Token-ROI Audit & Cache-TTL Routing (`#171`, `250850c`)**: Added `agyis audit fleet-tokens`, `summarize --tokens`, Cache-TTL delta routing, and safe external-repo scratch extraction.
- **Stop-Hook Generative UI & Non-Project CWD Exemption (`#172`, `ae5a57d`)**: Exempted Generative UI `brain/*.html` (`artifactDirectoryPath`) artifacts and non-project `$HOME` CWDs from the stop-hook test gate.
- **Stage 4D Rules/Skills Token Diet & CLI Surface Consolidation (`4e5350e`, `68c6420`, `9685139`, `ade7029`)**: Applied `-65.3%` rules token diet, consolidated `37 -> 34` skills all `<= 130L` with `agentskills.io` v1.0 metadata, renamed `12` `psl-* -> agyis-*` skills with legacy duplicate pruning, retired the `harness/agents/` shim in favor of `harness/subagents/roles.py`, pruned CLI surface `32 -> 29` (`+1` `flags` -> `30`), and cleaned residual `#137` mocks.
- **Telemetry Sync Daemon Hardening (`5da7a78`)**: Pinned `HOME` `WorkingDirectory` and `AGYIS_TELEMETRY_DB` in `agyis-sync.service`.
- **Pre-Compaction Housekeeping & One-Shot Wake-Up Envelope (`#162`, `b550bd6`)**: Added `agyis checkpoint prep` and atomic `.wakeup_<cid>.json` envelopes preserving live subagents across `/compact`.
- **Channel-Aware Feature Flag System & `agyis flags` CLI (`8d0e626`)**: Added leaf `harness/runtime/feature_flags.py`, `agyis flags` (`30` CLI commands), and `agyis doctor` feature-flag audit.
- **Spotless GA Gate (Waves 4A–4C — `#173`, `f30e23f`, `d5b8a1c`, `5ed3ccc`)**: Fixed `parent_conversation_id` 2-cycles & repaired `16 -> 0` DB cycle pairs, burned AFF complexity baseline `19 -> 0` (`--strict-no-baseline`, `100.0/100`), and burned anti-synthetic warnings `11 -> 0` (`0` hard rejections, `0` warnings).
- **External Audit & Crosstalk Hardening (Wave 4D — `#175`, `#176`, `fcbecb8`)**: Added manifest/stack-aware test execution & multi-framework count parsing in `agyis audit certify`, JS/TS source discovery in `agyis audit aff`, and `agyis crosstalk handoff --reset-custody` / `--hops >= 1` validation UX.

---

## [2.0.0-rc2] - 2026-12-13

### Highlights (v2.0.0 Release Candidate 2)
- **Audit Pipeline v2 & Gemini 4 Telemetry (`8cb724f`)**: Added Gemini 4 (`pro`/`flash`/`ultra`) & `3.8-flash` `512k` context-window rules, parent/subagent lineage schema & backfill, 6-tier step buckets, canonical model clustering, and benign exit-1 separation.
- **Dual-Mode Trajectory HUD & Antigravity `2.40.0` MCP App (`5cab835`)**: Added pure-stdlib JSON-RPC 2.0 stdio MCP App server (`agyis gui --mcp`), `ui://agyis/hud.html` (`aux_pane` `hideFloatingComposer` + `global`, `default-src 'none'`), and `mcp_config.json` `0600` provisioning alongside the `Ctrl+Shift+T` CDP HUD.
- **Native `2.40.0` / `agy 1.5.30` Hook & Transport Upgrades (`ad36c91`)**: Added conditional `PATH` / omitted-`decision` `overwrite` safety normalization, tightened `edit_file`/`read_file` anti-loop detection, Stop `terminationReason`/`continuationActive` + `metadata.user_markdown` badges, `swarm_pane` `plan.json` & `channels` liveness, and shared `ConversationService` HTTP+JSON transport in `crosstalk` & `summarize`.
- **Auto-Upgrade Automation & `install --symlink` UX (`a62c648`)**: Added passive `24h`-cached update notifier (`AGYIS_NO_UPDATE_CHECK`), opt-in `agyis-upgrade.timer` (`agyis upgrade --service`) with active-session safety guards, bounded `10`-entry upgrade history + `--rollback`, and `install --symlink --source-dir` with checkout auto-detection.
- **Test Suite Reckoning (Stage 4A–C) (`131a652`, `21972ef`)**: Reorganized tests into recursive `tests/<domain>/test_*.py` subpackages (`165` modules) with `tests/helpers/`, eliminated `sys.path.insert` / broad `except Exception` / mesh host fixtures, and burned anti-synthetic warnings from `93 -> 11` (`0` hard rejections, `0` new pragmas).
- **AFF Ratchet Burn-Down (`8d0cffa`, `3ffea2e`)**: Decomposed `25` functions (`44 -> 19` grandfathered, `<= 20` target, `0` shrinkable, `100.0/100`).

---

## [2.0.0-rc1] - 2026-12-12

### Highlights (v2.0.0 Release Candidate 1)
- **Zero-Deadlock Staged Mutation Gate (`#170`)**: Excluded `*.d.ts`, `MERGE_HEAD`, `vitest.config.*`, and `tsconfig.json` from ambient/mutation scoping, added depth-4 nested manifest discovery, set `PYTHONDONTWRITEBYTECODE=1` with a live mutation progress bar, and isolated `test_*` source modules.
- **Hook, Role Pinning & Output Compactor Hardening**: Prevented root `ROLE_FORENSIC_AUDITOR` hijacking on parent sessions, hardened quote/brace/redirect-safe shell guards, added `\n` line-snapping and an `8 KB` diff compactor threshold, and enforced clean-tree commit-bound `AuditVerdict` & orchestrator Gate 2 reconciliation (preserving non-orchestrator stop fence dirty state on clean git trees).
- **Auto-Upgrade Foundation**: Added `SHA256SUMS.txt` release manifests, channel-aware `agyis upgrade` (`--check`, `--channel`, `--version`, `--plugins`, `--dry-run`, `--no-restart`, `--json`) wheel installer & cloned plugin updater, `agyis doctor --heal` daemon/legacy `psl` config migration & Oct-5 shim cleanup, and `daemon.py` config reload + empty-transcript lag accounting.
- **Antigravity `2.39.0` Core Alignment**: Aligned `plan.json` `"tasks"`/`"threads"` parsing, `LAZY_MCP_TOOLS`, `BUILTIN_SUBAGENT_TYPES` (including `image-generator`), `client_surface='ide'` plan-mode lock exemption, and the in-place `v2.39.0` compatibility inventory (`32` logical CLI subcommands).
- **Live Telemetry Extractor v2 & AFF Ratchet Burn-Down**: Added `classify_intervention` Collaborative HITL vs Corrective separation and arg/hunk-aware loop detection, and burned down the `.agyis/aff_baseline.json` complexity ratchet from `59 -> 50` at `100.0/100` architectural fitness (`2,943` hermetic tests across `162` modules).

---

## [2.0.0-rc0] - 2026-12-09

### Highlights (v2.0.0 Release Candidate 0 — Stage 3A–3D)
- **Stage 3A — Brand Cut, ADR-014 & Legacy Purge (`#137`, `#138`)**: Enforced strict ADR-014 `agyis audit` separation (`harness/telemetry/` portable JSONL `extract_runner` graduated from `pipeline/`), completed the `AGYIS_*` brand cut (renaming `hooks.json` `psl-*` blocks to `agyis-*`, dropping `PSL_*` env/dir fallbacks and legacy `psl`/`psl-doctor`/`experimental-rea`/`scaffold.py` shims with stale `psl*` shim cleanup), and added `local_dirty` sync tracking (`#138`).
- **Stage 3B — Clean v2 Package Topology**: Extracted `harness/release/`, `harness/crosstalk/`, `harness/test_smells/`, `harness/trajectory/`, `harness/harmonize/`, and `harness/subagents/` with zero backward-compatibility shims.
- **Stage 3C — God-Function & Ceiling Module Decompositions**: Decomposed remaining god-functions and module-line ceiling modules across `hooks`, `runtime`, `re`, `test_smells`, `delivery`, `gui`, `commands`, `telemetry`, `mutation`, `harmonize`, `skills`, `cli`, and `trajectory`.
- **Stage 3D — AFF v2 One-Way Complexity Ratchet**: Activated AFF v2 strict complexity/maintainability ratchet with `.agyis/aff_baseline.json` (`100.0/100` architectural fitness score) alongside PEP 440 pre-release normalization in `harness/release/sync_check.py`.

### Bug Fixes & Hardening
- fix(server,hooks,delivery): bound auth denial cache, fail-closed CUA gate parsing & expose `LEGACY_CUSTOM_AGENT_FILES`
- fix(telemetry): add `local_dirty` sync flag, shared `PENDING_PUSH_WHERE_SQL` & extractor dirty tracking (Closes `#138`)
- perf(mutation,discovery,hooks): Python import-graph test resolution, fail-fast probes & cross-agent repo mutation receipt
- fix(aff,gui,cua-ops): worktree-scoped AFF cache, co-located JS/TS discovery, playback payload parity & KDE `kwin-capture` hint (Closes `#136`)

### Maintenance & Release
- refactor(hooks,runtime,re,test_smells,delivery): decompose Wave 3C-3 ceiling modules and top remaining god-functions
- refactor(gui,delivery,commands,telemetry,mutation): decompose Wave 3C-2 god-functions and ceiling modules
- refactor(harmonize,delivery,skills,cli,trajectory): decompose Wave 3C-1 god-functions and ceiling modules
- refactor(trajectory,harmonize,subagents,test_smells): complete Stage 3B clean v2 package topology with zero shims
- refactor(release,crosstalk): extract `harness/release` and `harness/crosstalk` packages with zero shims
- refactor(hooks,env,server): rename `hooks.json` `psl-*` to `agyis-*`, drop `PSL_*` env & legacy dir fallbacks, rename hub service
- refactor(cli,doctor,subagents): close `#137`, drop legacy `psl`/`psl-doctor`/`experimental-rea`/`scaffold.py` & add stale `psl*` shim cleanup
- refactor(audit,telemetry): graduate portable JSONL `extract_runner` and enforce strict ADR-014 `agyis audit` separation

---

## [1.2.13] - 2026-12-09

*No changes.*

---

## [1.2.12] - 2026-12-08

### Fixed (#162, #163, #164)
- fix(discovery): support polyglot Rust+Python `.py` test discovery and routing (`read_pyproject_pytest_testpaths`, `resolve_python_testpaths_candidates`, sibling `tests/` discovery, and `resolve_python_fallback_cmd` consulting `.agyis/test_manifest.json` / `pytest` before falling back to `cargo test`; `#163`)
- fix(hooks): prevent Pillar-2 root-session `FORENSIC_AUDITOR` hijacking (`forbid_root_auditor = not is_child` in `role_state_store.py`), honor `is_exempt_file()` inside `check_auditor_write_block()`, and preserve proportionate `16,000` head + `16,000` tail chars (`READ_FILE_HEAD_CHARS`/`READ_FILE_TAIL_CHARS`) when compacting `read_file`/`view_file` > 32 KB (`#164`)
- fix(hooks): add fail-open pre-`/compact` checkpoint refresh (`_refresh_checkpoint_on_compact`) and post-compaction stale/missing checkpoint warnings (`_is_checkpoint_stale`, `AGYIS_CHECKPOINT_MAX_AGE_MINS`) in `pre_invocation_hook.py` and `role_prompts.py` (`#162`)

### Changed (#165)
- refactor(roles,cli,ux,docs,website): normalize built-in role-pinned dispatch (`self`/`research` + `[AGYIS-ROLE: <role>]`) as the canonical architectural standard after upstream reverted the `#1890` custom-agent quota surcharge, removing custom-agent quota-math wording and updating `--allow-custom-agent`, `dispatch_mode`, `roles_dispatch_mode`, `#sb-dispatch-badge`, skills, rules, docs, and refreshing `website/` (`index.html`, `cognitive/`, `hud-re.js`, and `website/data/`) (`tests/test_v1212_polyglot_p2_and_compact.py`, `2,890` tests / `156` modules)

---

## [1.2.11] - 2026-12-07

### Added (#160)
- feat(mutation,cli): add `--timeout SECONDS` CLI flag on `agyis test --mutation` (with `AGYIS_MUTATION_TIMEOUT` env fallback), `60.0s` default baseline timeout, and `max(10.0s, baseline_elapsed * 3.0)` auto-scaled per-mutant timeout (`harness/mutation/cli_flags.py`, `probe_safety.py`, `probe_operators.py`, `micro_probe.py`, `probe_diff.py`, `harness/commands/test.py`)

### Fixed (#159, #160)
- fix(discovery,hooks): add nested JS/TS sub-package resolution (`harness/discovery_subpkg.py`) walking up to the nearest owning `package.json`, respecting its package manager (`pnpm`/`yarn`/`npm`/`bun`) and lockfiles, executing with `cwd=<subdir>` and subdir-relative test paths, guarding watch-mode `vitest` scripts with `--run`, and recognizing `--dir`/`--cwd` in completion fence classifiers (`harness/hooks/fence_classifiers.py`)
- fix(discovery,mutation): add Python `src/<pkg>/<subpkg>/*.py` exact-stem-first and `tests/test_<subpkg>.py` targeted test resolution, plus `(exec_cwd, clean_cmd)` baseline cache keys (`tests/test_mutation_subpkg_timeout_v1211.py`, `2,881` tests / `155` modules)

---

## [1.2.10] - 2026-12-07

### Added — Issue #156 (Diff-Aware Micro-Mutation Scoping & Stratified Sampling)
- feat(mutation,cli): add `harness/mutation/cli_flags.py` and `harness/mutation/sampling.py` (`stratified_sample_mutants`) with `--staged` (`--cached`), `--working-tree`, `--files`, `--max-mutants`, `--sample {stratified,none}`, `--strict-cap`, and `--dry-run` preview support on `agyis test --mutation`
- fix(mutation,hooks,doctor): tighten diff scoping, operator/safety bounds, completion-fence state/gate handling, and assertion-evasion diagnostics (`tests/test_mutation_scoping_v1210.py`, `2,866` tests / `154` modules)
- docs(specs): update `docs/official-specs/cli-palette.md` and `docs/official-specs/testing-contracts.md` with `agyis test --mutation` scoping and stratified sampling contracts

---

## [1.2.9] - 2026-12-06

### Added — Wayland-First Cua Driver MCP Defaults (`CUA_DRIVER_RS_ENABLE_WAYLAND=1`)
- feat(cua,doctor): auto-inject `CUA_DRIVER_RS_ENABLE_WAYLAND=1` in `configure_cua_mcp_server()` and `agyis doctor --cua --heal` on Linux Wayland sessions (`is_wayland_environment()`, `get_cua_mcp_wayland_setting()`), while preserving existing `env` keys and respecting explicit `"0"` user opt-out
- feat(doctor): detect Linux Wayland sessions in `check_cua_display_prerequisites()` (`is_wayland`) and warn in `check_cua_tooling(cua=True)` when `CUA_DRIVER_RS_ENABLE_WAYLAND` is unset in `mcp_config.json` (reporting `Wayland: Enabled` / `Wayland: Opted-out` when configured)
- docs(skills,specs): document `CUA_DRIVER_RS_ENABLE_WAYLAND=1`, AT-SPI semantic action preference on KWin/Wayland, and `"0"` opt-out in `computer-use-ops/SKILL.md` and `docs/specs/antigravity_v2_34_compatibility_inventory.md`

---

## [1.2.8] - 2026-12-06

### Added — Optional Cua Driver Desktop QA Integration (`cua-driver >= 0.35.2`)
- feat(doctor,runtime): add `harness/runtime/tool_checks_cua.py` and `agyis doctor --cua` / `--computer-use` (+ `--heal`) to audit optional `cua-driver >= 0.35.2`, OS display/accessibility prerequisites (Wayland/X11/macOS/Windows), and 4-surface `mcp_config.json` registration
- feat(skills): add `computer-use-ops` skill (`37` total modular skills), update `specialist-roles` (`auditor.md`, `builder.md`) with visual desktop QA workflows, and cross-link `display-ops`

### Fixed — Surgical Hook Guards & Compatibility
- fix(hooks): split hyphenated MCP server names in `mcp_normalizer.py`, enforce read-only vs mutating CUA safety guards for `pause_gate.json`, `/plan`, and read-only roles (allowing `builder` and `auditor`), and relax `anti_loop_hook.py` frequency thresholds for read-only CUA observations
- docs(specs): record verified Antigravity `2.38.0-1` (`Electron 44.9.1`) and `agy 1.5.25` compatibility checkpoint in `docs/specs/antigravity_v2_34_compatibility_inventory.md`

---

## [1.2.7] - 2026-12-06

### Fixed — Issue #153 (Cleanroom RE Ergonomics, Warm Daemon & Hook Safety)
- fix(re): resolve external and symlinked dirtyroom roots in `get_dirtyroom_root()` and `mcp_normalizer`, and forward `workspace_dir` through `command_safety_hook`
- fix(re,daemon): match JSON-RPC request IDs and enforce bounded timeouts in the warm REA daemon, and route `priming` and `agyis re decompile` through the warm daemon when running
- feat(re): add bounded `agyis re scan [--bytes|--pattern <hex>|--disp <off>|--vtable <va|class>]` for section/function binary scanning
- fix(hooks): fail-closed shell variable redirect expansion in `drift_guards.py` and add post-compaction `PSL-RE-001` workspace reminder

### Fixed — Issue #152 (Safety Classifier, Retry Streak Advisories & Neutral Prompts)
- feat(trajectory): add `harness/trajectory/safety_classifier.py` to separate safety, quota, and hook-denial classifications, integrated into `analyze_live_session` and `classify_failures`
- feat(hooks,liveness): emit `>=2` retry streak warnings across `liveness`, `health`, and `pre_invocation_hook`
- chore(skills,prompts): align `re-ops`, `specialist-roles`, `resume`, `psl-audit-toolkit`, and `ROLE_PLAYBOOKS["investigator"]` Turn-0 prompts on neutral terminology and structured output hygiene

### Maintenance & Release
- chore(deps,ci): roll up safe dependabot actions and dev dependency updates (#151)

---

## [1.2.6] - 2026-12-02

### Stage 1 — Truthfulness, Public IP Scrub & Dead-Weight Purge
- fix(metrics,docs): fix `+1`-byte trailing-`\n` SHA-256 bug in `pipeline/export_website_metrics.py`, sync `website/data/manifest.json` & `website/telemetry/index.html`, replace refuted `4/4` reasoning table in `docs/official-specs/custom-agents.md`, and reconcile `README.md` & `docs/taxonomy/empirical-baselines.md`
- chore(ip-scrub,skills): scrub `purrfectsoft` / `Knot Mesh` / `knot` / `steamdeck` / `rog-ally` leaks from non-`server/` product surfaces, enforce Product-Skill Purity across `harness/skills/**` via `sync_check.py`, fix `harness/skills/pause/SKILL.md` YAML & `GROUP_PRESETS`, and clean `.gitignore` + tracked `matrix.json` symlink
- chore(cleanup): delete 26 dead `scripts/*`, `harness/hooks/{state,exec_wrap}.py`, `pipeline/benchmark_reasoning.py`, `tests/test_output_compactor_hook.py` (+27 duplicate runs), stale `v1.0.0` root docs, and root `GLOBAL_AGENTS.md` (single physical SSOT in `harness/rules/GLOBAL_AGENTS.md`)

### Stage 2 — Shared Core Utilities & `server/` Hardening
- refactor(utils): add pure-stdlib `harness/utils/{sqlite,git}.py`, upgrade `harness/utils/{context,state,theme}.py` (`get_config_dir`, `atomic_write_bytes`, `utc_now_iso`, `fg_escape`, `emit_cli_error`), and migrate callers across `harness/`
- fix(server,tests): harden `server/auth.py` (LRU-bounded `_TOKEN_CACHE`, fail-closed `PSL_GITHUB_ORG`) and `server/app.py` (lazy `_lifespan`, fail-closed CORS), scrub corporate/VPS defaults from `server/{Dockerfile,docker-compose.yml,deploy.sh,psl-telemetry-hub.service}`, and add `tests/test_utils_core.py` + `TestServerHardeningUnit` schema-parity tests

### Stage 5 — Docs, Website SSOT & CI/CD Unification
- feat(sync,website): add `harness/delivery/sync_check_site.py` (`build_website_surfaces_payload()`, raw-byte `manifest.json` / `overview.json` / `surfaces.json` parity), expand `sync_check.py` (doc surface-count parity + `GLOBAL_AGENTS.md` SSOT guard), hydrate `website/cognitive/cognitive.js` from `website/data/surfaces.json`, and update `v1.2.5` -> `v1.2.6` docs/site parity (`SessionStart`, `36` skills, CLI flags, scaled `80/160/320` step horizons)
- ci(workflows): unify CI & Release via `.github/workflows/_verify.yml` (Python `3.12` + `3.14` matrix), upgrade `pages.yml`, and deduplicate `bug_report.yml` (`2,831` hermetic tests across `150` modules: `146` `tests/test_*.py` + `4` `tests/e2e/test_*.py`)

---

## [1.2.5] - 2026-12-01

### Features & Architecture
- feat(summarize,skills,cli): add ranged streaming checkpoint & step summarizer (`/summarize` skill in `harness/skills/summarize/SKILL.md` with `.agents/skills/summarize` symlink, `harness/trajectory/checkpoint_summarizer.py`, and `harness/commands/summarize.py`, expanding to `36` modular skills and `32` logical CLI subcommands / `33` subparsers) supporting SQLite, `.pb`, and `transcript.jsonl` with selective `transcript_full.jsonl` hydration, secret/path redaction, and Desktop `<agent-embed>` / CLI adaptive UX (Track B)
- feat(ux,skills,cli): ship Wave 3 tiered UX polish across `16/16` remaining modular skills (`agent-builder`, `audio-ops`, `code-review`, `db-ops`, `display-ops`, `git-worktree-ops`, `media-ops`, `psl-audit-toolkit`, `psl-harmonize`, `psl-test-harmonize`, `re-ops`, `remote-ops`, `sec-forensics`, `specialist-roles`, `storage-ops`, `subagent-router`), align `agyis doctor` single `--heal` and `psl_doctor` alias cleanup, fix `SIGPIPE` / `RE` badges and `harness/hooks/drift_validators.py`, and fix `#tool-dist-svg` rendering in `website/telemetry/telemetry.js` (Track C)
- feat(verify,doctor,aff): close **Issue `#88`** with `agyis verify --anti-synthetic`, `agyis audit aff --tests` (`MDI` & smell fitness metrics), `SM006` Assertion Evasion detection (`harness/doctor/assertion_evasion.py`, `harness/doctor/smell_models.py`, `harness/doctor/test_smells.py`), and `SM002` masking improvements (Track D)
- refactor(gui,hooks,aff,tests): decompose `evaluate_pre_invocation` (`harness/hooks/pre_invocation_hook.py`) and `read_db_trajectory_state` (`harness/trajectory/sqlite_reader.py`), extract `harness/gui/assets/{hud_deck,hud_inspector}.js` from `hud_rpc.js`, and modularize `tests/test_gui.py` into 5 focused suites (`test_gui_cdp.py`, `test_gui_cli.py`, `test_gui_hud_data_model.py`, `test_gui_hud_layout_and_checkpoints.py`, `test_gui_parity_and_hardening.py`) preserving `100.0/100` AFF fitness (`PSL-INV-008`)

### Bug Fixes & Hardening
- fix(gui,hooks): harden HUD payload injection, playback cleanup, status badges, and 1-based checkpoint indexing (`harness/gui/trajectory_hud.py`, `harness/gui/assets/playback_boot.js`), preserve `>512`-char command error context in `harness/hooks/anti_loop_hook.py`, handle multiline `_INLINE_FILE_WRITE_RE` payloads in `harness/hooks/drift_guards.py`, strip JS comments in `harness/runtime/aff_extract.py`, and resolve Node/git/redaction test flakes (Track D)
- fix(onboard,cache): purge `.turbo/cache/` subpaths in `harness/delivery/cache.py` and enforce fail-closed `agyis onboard --refresh --verify` rollback when run without `--allow-dirty` (Track E; `Issue #91` and Horizon 3 remain scoped for `v1.3.0`)

### Documentation & Tests
- docs(release): reconcile `README.md`, `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md`, `docs/{user_guide,developer_guide}.md`, `docs/adr/README.md`, `docs/runbooks/repo-onboarding.md`, `docs/official-specs/{cli-palette,cockpit-director,testing-contracts,platform-surface-mapping}.md`, `harness/rules/AGENTS.md`, `harness/skills/{psl-stack-python,subagent-router}/`, `website/**/*.html`, `website/cognitive/cognitive.js`, `website/data/{overview,manifest}.json`, and `v1.2.5` Open Graph cards (`2,848` hermetic tests across `150` modules, `32` logical CLI subcommands / `33` subparsers, `36` modular skills, `0` shipped custom `.md` agents)

---

## [1.2.4] - 2026-12-01

### Features & Architecture
- refactor(hooks,delivery,aff): extract bounded leaf submodules `harness/hooks/role_state_store.py`, `harness/hooks/session_start_hook.py`, `harness/hooks/compaction_advisory.py`, and `harness/delivery/crosstalk_baton.py` from `harness/hooks/role_pinning.py`, `harness/hooks/pre_invocation_hook.py`, and `harness/delivery/crosstalk.py` with backward-compatible re-exports to preserve `100.0/100` AFF fitness (`PSL-INV-008`)

### Bug Fixes & Hardening
- fix(hooks,role-pinning): harden deterministic role pinning, sticky `role_state_<cid>.json` persistence, and CID/parent-lineage resolution across `harness/hooks/role_pinning.py`, `harness/hooks/role_state_store.py`, `harness/hooks/role_lineage.py`, `harness/trajectory/lineage.py` (`_read_transcript_tail_steps`, `_find_recent_parent_transcripts`), and `harness/trajectory/sqlite_reader.py` (`read_active_workspace_cid`)
- fix(hooks,compaction): detect and strip native `# Resuming from a compaction` / `<CONTEXT_SUMMARY>` blocks (`has_native_compaction_summary`, `strip_compaction_summary_text` in `harness/trajectory/sqlite_step_parser.py`), enforce post-compaction persona continuity (`build_post_compaction_persona_prompt` in `harness/hooks/role_prompts.py`), gate cooldown/red-zone advisories and `SessionStart` baton consumption (`harness/hooks/pre_invocation_hook.py`, `harness/hooks/session_start_hook.py`, `harness/hooks/compaction_advisory.py`), and align window-scaled `token_proximity_guard.py` cadence (`_resolve_guard_conv_id`, `_should_emit_token_gauge`)
- fix(hooks,fences): preserve coordinator `has_delegated` state on subagent/swarm dispatch (`mark_role_state_delegated` in `harness/hooks/drift_guards.py` wired via `harness/hooks/anti_drift_hook.py`), refine crosstalk handoff checks in `harness/hooks/fence_dispatch.py`, tighten shell `patch` mutation detection (`harness/hooks/fence_classifiers.py`), and reconcile transcript command verification/mutation evidence (`resolve_turn_id`, `sync_transcript_test_evidence` in `harness/hooks/fence_tasks.py`) across `harness/hooks/completion_fence_hook.py` and `harness/hooks/fence_gates.py`

### Documentation & Tests
- docs(release): reconcile `README.md`, `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md`, `docs/{user_guide,developer_guide}.md`, `docs/runbooks/repo-onboarding.md`, `docs/official-specs/{cli-palette,cockpit-director,testing-contracts,platform-surface-mapping}.md`, `harness/rules/AGENTS.md`, `harness/skills/{psl-stack-python,subagent-router}/`, `website/**/*.html`, and `v1.2.4` Open Graph cards (`2,803` hermetic tests across `141` modules, `35` modular skills, `0` shipped custom `.md` agents)

---

## [1.2.3] - 2026-12-01

### Features & Architecture
- feat(onboard,runtime): add environment readiness preflight checks (`harness/runtime/readiness_checks.py`) detecting missing `node_modules`, missing Python virtualenvs, and stale Husky v4 hooks, add pnpm v10 neutral engine probe fallback (`harness/runtime/engine_checks.py`), and expand `onboard_report.py` MRE synthesis (`synthesize_mre_snippet`) for native Python, Cargo, Makefile, Go, and no-manifest repositories
- feat(onboard,cli): add `agyis onboard --refresh` / `--maintenance` and `--last-failure-trace`, propagate `-s` / `-r` / `role="none"` with `.agyis/config.json` persistence (`harness/commands/init.py`, `harness/commands/onboard.py`), preserve custom `Makefile` targets and `.agents/commands/` workflows (`harness/delivery/workspace_probe.py`), and streamline `/onboard` into a single-shot workflow (`harness/skills/onboard/SKILL.md`)
- refactor(onboard,aff): decompose `harness/commands/onboard.py` and `harness/runtime/hygiene_checks.py` into `harness/commands/onboard_helpers.py`, `harness/commands/onboard_summary.py`, and `harness/runtime/readiness_checks.py` to sustain `100.0/100` AFF modular fitness (`PSL-INV-008`)

### Bug Fixes & Hardening
- fix(test,discovery): eliminate synthetic `yarn test` fallback while guarding unconfigured test files on `--verify`, rank non-watch `test:ci` / `test:run` scripts first (`harness/harmonize/test_probes.py`, `harness/harmonize/test_runner.py`), inherit pnpm v10 / Turbo subpackage package-manager commands and Cargo `[workspace]` scoping (`harness/discovery_manifest.py`), and improve Python `unittest` runner resolution and `ui_mounting.detected_frontend` accuracy (`harness/discovery.py`)
- fix(onboard,git): anchor default `--create-branch` to `HEAD` with explicit `--base-branch` validation, reuse existing PRs and exit non-zero on gate failure (`harness/commands/onboard_gates.py`), stage tracked `.agyis/config.json` updates (`harness/delivery/workspace.py`), and scan workspace `.agents/rules/` + `AGENTS.md` in `agyis rules --lint` (`harness/delivery/rules_inject.py`)

### Documentation & Tests
- docs(release): reconcile `README.md`, `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md`, `docs/{user_guide,developer_guide}.md`, `docs/runbooks/repo-onboarding.md`, `docs/official-specs/{cli-palette,cockpit-director,testing-contracts,platform-surface-mapping}.md`, `docs/adr/README.md`, `website/**/*.html`, and Open Graph cards (`2,783` hermetic tests across `140` modules, `35` modular skills, `0` shipped custom `.md` agents)

---

## [1.2.2] - 2026-11-29

### Features & Architecture
- feat(onboard,skills): add native `/onboard` skill (`harness/skills/onboard/SKILL.md`, `references/gotchas-and-issue-reporting.md`, `.agents/skills/onboard`, `GROUP_PRESETS`, expanding modular skills to `35` alongside `0` shipped custom `.md` agents / `9` `1x` role playbooks), visual preflight widget (`harness/ux/onboard_widget.py`, `harness/ux/assets/onboard_preflight.html`), and diagnostic issue reporter (`harness/delivery/onboard_report.py`) supporting `--diagnose`, `--report`, `--mre` (`synthesize_mre_snippet`), fail-closed `private` visibility scrubbing, `.dirtyroom/` `dirtyroom_leakage` hard block, and `permissioned-github` `--submit-issue`
- feat(ux,status,skills): deliver Wave 2 Tiered UX (`harness/commands/status.py`, `harness/ux/status_widget.py`, `harness/ux/assets/status_board.html`) with `agyis status --widget` (`--surface`, `--artifact-dir`, `--write`), `NO_COLOR=1` alignment, `SessionStart` hook descriptions (`_load_live_hooks_summary()`), and Desktop `<agent-embed>` vs CLI plain-Unicode updates across `cockpit-director`, `milestone-handoff`, `pause`, `resume`, and `graceful-parking`
- feat(project,cli): extract `harness/cli_parsers_project.py` (`harness/cli_parsers_core.py`, `harness/cli_parsers_ops.py`) and add `agyis project ensure --update` (plus `agyis onboard --update-project`), upgrading legacy bare `folderUri` entries to `gitFolder`, refreshing `defaultBranch`, and enforcing single-folder precedence (`_prefer_single_folder`) on path/name resolution (`harness/delivery/projects.py`)

### Bug Fixes & Hardening
- fix(gui,systemd): emit unquoted `WorkingDirectory` for `systemd 262`, add `agyis gui --service restart` (`harness/gui/systemd.py`), refine `--no-popup` lightweight stub injection (`harness/commands/gui.py`), bound `load_conversation_trajectory()` inline subagents (`MAX_INLINE_SUBAGENTS = 8`, `MAX_INLINE_SUBAGENT_BYTES = 8 * 1024 * 1024` in `harness/gui/trajectory_hud.py`), and prioritize `div[data-testid="conversation-view"][data-cascade-id]` over subagent buttons in Antigravity `v2.36.0` (`harness/gui/assets/{hud,hotkey}.js`)
- fix(rules,hooks): strip previously relocated legacy `v1.0.x` boilerplate after `<!-- End AGYIS-HARNESS -->` (`_strip_legacy_relocated_from_after` in `harness/delivery/rules_inject.py`), honor `PLUGIN_DATA` CID-scoped sticky role lookups across `drift_guards.py` and `role_lineage.py`, and preserve post-compaction root coordinator (`ROLE_FLIGHT_DIRECTOR` / `ROLE_SWARM_ORCHESTRATOR`) continuity in `harness/hooks/role_pinning.py` and `harness/hooks/pre_invocation_hook.py`

### Documentation & Website
- docs(release): reconcile `README.md`, `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md`, `docs/{user_guide,developer_guide}.md`, `docs/runbooks/repo-onboarding.md`, `docs/official-specs/{cli-palette,platform-surface-mapping,testing-contracts}.md`, `docs/adr/README.md`, `harness/rules/AGENTS.md`, `harness/skills/{psl-stack-python,subagent-router,specialist-roles}/`, `website/**/*.html`, `website/cognitive/cognitive.js`, `website/data/overview.json`, and `v1.2.2` Open Graph cards (`2,768` hermetic tests across `138` modules, `31` logical subcommands / `32` subparsers, `35` modular skills, `0` shipped custom `.md` agents)

---

## [1.2.1] - 2026-11-29

### Architecture & Quota Optimization (`1x` Standard Rate)
- feat(skills,roles): eliminate all shipped custom `.md` agent definitions (`harness/agents/agyis_*.md`, `.agents/agents/agyis_*.md`, and root `agents` symlink -> `0` shipped custom `.md` agents) in favor of progressive-disclosure role playbooks under `harness/skills/specialist-roles/` (`SKILL.md` + `9` `references/*.md` covering `architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm-orchestrator`, symlinked via `.agents/skills/specialist-roles`, expanding modular skills to `34`) and `harness/subagents/prompt_templates.py` (`agyis agents prompt <role>`) rendering Turn-0 `[AGYIS-ROLE: <role>]` prompts executed on built-in `self`, `research`, `run_workflow`, and `/crosstalk` at the **`1x` standard quota rate** (see [`Discussion #126`](https://github.com/kuasha420/agyis-harness/discussions/126) alongside upstream `google-antigravity/antigravity-cli#1890`, `#1886`, `#1876`, `#1660`, grounded in workstation telemetry showing `129/152` subagents / `88.1%` child steps in session `9bbbcf1e` and `1,226` runs / `130,064` steps burning `~338k–520k` standard equivalents across `conversation_summaries.db`)
- feat(cli,agents): add `agyis agents --wipe` (`_audit_stale_agent_files`, `_wipe_stale_agent_files` in `harness/commands/agents.py`) to detect and remove legacy quota-burning `.md` agent files and obsolete surface `agents` symlinks, plus `--allow-custom-agent-4x-quota` deprecation gating on `agyis agents create`

### Bug Fixes & Hardening
- fix(hooks,lineage): defer wrapper `db_agent_name` (`self`, `research`) fallback in `harness/hooks/role_lineage.py::resolve_hook_role_and_agent` so sticky CID role state (`_load_cid_sticky_state` / `role_state_<cid>.json`), Turn-0 `[AGYIS-ROLE: ...]` markers, and `check_pillar_3_explicit_role` override generic wrapper defaults (`harness/hooks/role_pinning.py`)
- fix(hooks,guards): filter `_WRAPPER_AGENT_NAMES` (`self`, `research`) in `harness/hooks/drift_guards.py` (`_extract_explicit_raw_role` and `check_auditor_write_block`) so built-in `self` permits authorized execution while respecting pinned specialist write guards (`custodian`, `investigator`, `planner`, `reviewer`, `auditor`) and `research` enforces read-only auditor protection
- fix(delivery,surfaces): tighten `harness/delivery/surfaces.py` (`enforce_single_source_agents_impl`, `is_obsolete_config_agents_symlink`, `_LEGACY_QUOTA_AGENT_FILES`), `harness/delivery/copy_install.py`, `harness/delivery/installer.py`, and `harness/commands/agents.py` scoping to prune only known legacy Agyis `.md` files and obsolete `config_dir / "agents"` surface symlinks, remove orphaned `target / "agents"` trees cleanly while preserving installed `target / "harness" / "agents" / "__init__.py"`, protect source checkouts via `is_relative_to(resolved_source)`, and keep third-party plugins and non-legacy user `.agents/agents/*.md` files untouched

### Documentation, Rules & Website
- docs(website,rules,skills): add high-visibility `.hero-notice` (`1x Quota Notice`) and `.btn-secondary` CTA linking [`Discussion #126`](https://github.com/kuasha420/agyis-harness/discussions/126) and `antigravity-cli#1890` to `website/index.html` & `website/styles.css` (with regression coverage in `tests/test_website_routes_and_sync.py`), update `README.md` `[!WARNING]` Quota Architecture Advisory, refactor orchestration/review/handoff/agent-builder skills (`cockpit-director`, `subagent-router`, `subagent-ladder`, `agent-builder`, `crosstalk`, `milestone-handoff`, `psl-audit-toolkit`, `code-review`, `pause`, `resume`), align `GLOBAL_AGENTS.md`, `harness/rules/{GLOBAL_AGENTS,AGENTS,universal_agents}.md`, `docs/{user_guide,developer_guide}.md`, `docs/runbooks/repo-onboarding.md`, `docs/official-specs/{custom-agents,cockpit-director,cli-palette,platform-surface-mapping,lifecycle-hooks,testing-contracts}.md`, `docs/adr/README.md`, `docs/specs/antigravity_v2_34_compatibility_inventory.md`, `docs/taxonomy/project-ledger.md`, defer `/onboard` + pilot + Wave 2/3 tracks to `v1.2.2+` in `roadmap.md`, and bump `v1.2.1` manifests, `uv.lock`, `website/`, and Open Graph cards (`2,737` hermetic tests across `135` modules, `31` logical subcommands / `32` subparsers, `34` modular skills, `0` shipped custom `.md` agents)

---

## [1.2.0] - 2026-11-28

### Features & Architecture
- feat(crosstalk,delivery): add cross-conversation and horizontal context succession engine (`harness/delivery/crosstalk.py`, `harness/delivery/crosstalk_db.py`, `harness/delivery/projects.py::resolve_project_target`) supporting `[CROSSTALK-V1]` baton envelopes, read-only SQLite FTS5/lineage discovery across `antigravity`, `antigravity-cli`, and `antigravity-ide` with selective `transcript_full.jsonl` hydration, Connect HTTP+JSON `product.v1.ConversationService` / `SendUserCascadeMessage` / `agentapi` (`language_server agentapi send-message`), hop bounds (`MAX_CROSSTALK_HOPS = 2`, `HARD_MAX_CROSSTALK_HOPS = 3`), self/cycle blocking, and Tier-1 `.agents/artifacts/crosstalk/` baton ledgers with `.git/info/exclude` coverage (`harness/delivery/constants.py`)
- feat(ux,cli,skills): add reusable native UX foundation (`harness/ux/pills.py`, `harness/ux/widgets.py`, externalized `harness/ux/assets/crosstalk_{preflight,constellation}.html`) with validated `conversation://`, `customization://`, and `sidecar://` pills, ref-verified outcomes, and Desktop `<agent-embed>` vs CLI table fallbacks (`is_desktop_surface`); register `agyis crosstalk {list,search,status,inspect,widget,handoff,send,archive}` (`harness/commands/crosstalk.py`, `harness/cli_parsers_crosstalk.py`, expanding CLI to `31` logical subcommands / `32` subparsers) and provision the `crosstalk` modular skill (`harness/skills/crosstalk/SKILL.md`, `references/protocol-and-transports.md`, `.agents/skills/crosstalk`, `GROUP_PRESETS`, expanding skills to `33`)
- feat(hooks,session-start): wire native `SessionStart` lifecycle hook (`harness/hooks/hooks.json`, `harness/hooks/runner.py`, `harness/hooks/pre_invocation_hook.py::evaluate_session_start`, `harness/hooks/wire_compat.py::build_system_message_step`) for one-shot `inbound_<cid>.json` baton consumption with `injectSteps[0].systemMessage.metadata.user_markdown` handover banners and automatic `role_hint` pinning (`harness/hooks/role_lineage.py`, `harness/hooks/role_pinning.py`)

### Bug Fixes & Hardening
- fix(hooks,aff): extract `harness/hooks/fence_dispatch.py` from `fence_gates.py` to keep Stop-gate dispatch evaluators cleanly under the AFF module limit (`100.0/100`), add advisory-only D6 crosstalk guards in `anti_loop_hook.py` (`_is_crosstalk_poll`), `command_safety_hook.py` (`evaluate_crosstalk_command_advisory`), and `drift_guards.py` (`check_crosstalk_role_guard`), and wrap `language_server` binaries with the `agentapi` subcommand in `steer_conversation()` (`_build_agentapi_send_cmd`)
- fix(redaction,subagents): add `sanitize_crosstalk_payload()` in `harness/telemetry/redaction.py` to scrub secrets, CSRF tokens, `.env`/`*.pem`/`*.key` blocks, and hard-block `.dirtyroom/` outbound references (`dirtyroom_leakage`), and align `harness/subagents/succession.py` away from `TypeName='self'` onto `/crosstalk` horizontal succession (`agyis crosstalk handoff --new`) and explicit specialist archetypes

### Documentation & Website
- docs(release): reconcile `README.md`, `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md`, `docs/user_guide.md`, `docs/developer_guide.md`, `docs/official-specs/{cli-palette,cockpit-director,platform-surface-mapping,testing-contracts}.md`, `docs/runbooks/repo-onboarding.md`, `docs/adr/README.md`, `harness/rules/AGENTS.md`, `harness/agents/agyis_auditor.md`, `harness/skills/{subagent-router,psl-stack-python,crosstalk}/SKILL.md`, `website/**/*.html`, `website/data/{overview,manifest}.json`, `website/cognitive/cognitive.js`, and `v1.2.0` Open Graph cards (`2,732` hermetic tests across `135` modules, `31` logical subcommands / `32` subparsers, `33` modular skills)

---

## [1.1.2] - 2026-11-27

### Features & Architecture
- feat(project,cli): add `agyis project {list,ensure}` and `agyis onboard --ensure-project` (`harness/delivery/projects.py`, `harness/commands/project.py`, expanding CLI to `30` logical subcommands / `31` subparsers) to inspect and idempotently register workspaces in `<config_dir>/projects/*.json` with normalized URI deduplication across `gitFolder` and bare `folderUri` entries
- feat(rules,harmonize): extract `harness/delivery/rules_inject.py` and slim `harness/rules/universal_agents.md` to strip YAML frontmatter, omit redundant global `PSL-INV-*` copies, filter `agyis verify` / `agyis audit aff` lines by workspace stack/specs, relocate custom headings outside `<!-- End AGYIS-HARNESS -->`, enforce Prettier-clean Markdown, and rewrite bare/nested `.agent/` paths to `.agents/` (`#53`, `#70`, `#106`)
- feat(test,discovery): extract `harness/discovery_manifest.py` and `harness/harmonize/test_probes.py` to auto-generate `.agyis/test_manifest.json` during `agyis onboard` without mutating `package.json` (`mutate_package_json=False`), detect Cargo `[workspace]` and `[tool.uv.workspace]` monorepos, preserve `package.json` indentation & Unicode (`ensure_ascii=False`), and detect `@playwright/test` + `axe-core` / `vitest-axe` (`#58`, `#81`, `#106`, `#120`)
- feat(runtime): uplift recommended Python runtime target to **CPython `3.14`** (`.python-version`, `pyproject.toml`, `harness/runtime/matrix.json`, `harness/runtime/healing.py`, keeping `requires-python = ">=3.12"`), and add `harness/runtime/engine_checks.py` for `package.json` `engines` and `packageManager` version preflight in `agyis doctor` & `agyis onboard`

### Bug Fixes & Hardening
- fix(hooks): extract `harness/hooks/inline_script_guard.py` with a POSIX shell quote scanner handling `'\''` splices, double quotes, ANSI-C `$'...'` literals, and embedded triple-quoted Python payloads without corrupting inline-to-scratch promotion (`#101`)
- fix(hooks,status): add `resolve_display_velocity_tier()` in `harness/trajectory/health.py` (wired into `status.py` and `token_proximity_guard.py`) to gate premature `- CRITICAL` burn-rate alerts below `25%` context fill, and parse flat `PreInvocation`/`Stop` `hooks.json` entries in `_load_live_hooks_summary()` so `agyis status` renders non-blank hook command names
- fix(plan,cockpit): exclude zero-checkbox static prose `*PLAN*.md` docs from `find_active_plan()` in `harness/utils/plan_parser.py` and surface clear `source_type` diagnostics in `agyis cockpit status` (`#94`)
- fix(discovery,test): honor `packageManager` / `yarn.lock` (`yarn test` instead of `"npm test"`), suppress `-- --no-watch` on `turbo`, `node --test`, `tsx`, `playwright`, `jest`, compound shell chains, and non-watch scripts (`guard_package_manager_cmd`), emit `status: "no_executable_runner"` (exit `1`) instead of false `0 tests` Python `unittest` passes on non-Python repos lacking a runner, and add `agyis test --allow-no-tests` explicit opt-out
- fix(cache,onboard,verify): guard `purge_workspace_build_caches()` with `git ls-files` so tracked assets inside `.next/`/`.turbo/` are preserved, keep `topology.current_branch` truthful in `onboard --dry-run` (exposing `planned_branch`), inherit `.agyis/config.json` `experimental_rea` / `rea_enabled`, enforce strict `--verify` before `--commit`, and recognize `.agents/ledger/obligations.json` alongside `obligation_ledger.json` and `manifest.json`
- fix(doctor,skills,aff): downgrade `.pyenv`/shim warnings to `[INFO]` when hermetic `uv` Python satisfies `min_version`, deduplicate workspace skills and `provision_workspace_rea()` against standalone `<config_dir>/skills/`, harden `check_rea_tooling` `--version` timeouts/fallback, mask JS/TS literals/comments in `SM002`, exclude PySide6/PyQt framework symbols in `python_smell_visitor.py`, set `anti_synthetic_score: "not_applicable"` on non-frontend repos, and ignore `public/`, `dist-scripts/`, `out/`, and gitignored paths in `aff.py` & `hygiene_checks.py`

### Documentation & Website
- docs(release): reconcile `README.md`, `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md`, `docs/user_guide.md`, `docs/developer_guide.md`, `docs/official-specs/{cli-palette,testing-contracts}.md`, `docs/adr/README.md`, `docs/runbooks/repo-onboarding.md`, `harness/rules/AGENTS.md`, `harness/agents/agyis_auditor.md`, `harness/skills/{subagent-router,psl-stack-python}/SKILL.md`, `website/**/*.html`, `website/cognitive/cognitive.js`, and Open Graph cards for `v1.1.2` (`2,695` hermetic tests across `131` modules, `30` logical subcommands / `31` subparsers)

---

## [1.1.1] - 2026-11-27

### Features & Architecture
- feat(release,ci,docs): add unified agyis release bump/check CLI, sync-check uplift & SSOT convergence
- feat(skills): add paired /pause and /resume skills with live-first 3-branch triage
- feat(hooks): add anti-clobber guard (#93), memory/concurrency semaphore (#67), scaled horizon & subagent stop-gate truth

---

## [1.1.0] - 2026-11-27

### Features & Architecture
- feat(telemetry,audit): add Gate 0 DB integrity repair & deduplication (`harness/telemetry/integrity.py`, `integrity_dedup.py`), sync watermarks, keyset cursor pagination, sibling DB & protobuf models, Git Era x Model analyzer (`pipeline/analyze_eras.py`), privacy-safe website exporter (`pipeline/export_website_metrics.py`), and explicit local-corpus provenance disclosures across the `3,856`-session (`2026-05-24`–`2026-11-25`) Gate 0 telemetry baseline (Wave 1.1 / G0.1)
- feat(re,cli): promote stable `--rea` flag alongside `--re` (`doctor --re` / `--rea`), add `agyis clean --caches`, wire `agyis onboard` verification gates (`harness/commands/onboard_gates.py`), and harden background sync watch/service lifecycle (Wave 1.1)
- feat(hooks,subagents,aff): add Antigravity `v2.35.2` strict `exa.hooks_pb` wire compatibility (`harness/hooks/wire_compat.py`), SQLite lineage role pinning (`harness/hooks/role_lineage.py`, `harness/trajectory/lineage.py`), `19` `CANONICAL_PLATFORM_TOOLS` + `2` `ROOT_PLAN_MODE_TOOLS` (`30` total `ANTIGRAVITY_PLATFORM_TOOLS`) registry, MCP argument normalization (`harness/hooks/mcp_normalizer.py`), split AFF checks (`harness/runtime/aff.py`, `aff_extract.py`) with bounded JS cache enforcement, and `agyis audit sync-check [--include-site]` (`harness/delivery/sync_check.py`) (Wave 1.2)
- feat(theme,gui): launch Orbital Aegis cross-surface CLI theme (`harness/utils/theme.py`), `v2.35.2` hooks UI parity, `:40624` playback shell (`playback_boot.js`, `playback_shell.html`, `trajectory_catalog.py`), and modular `hud_stream.js` & `hud_utils.js` assets loaded via `importlib.resources` (Wave 1.3–1.4)
- feat(cli,subagents): optimize `agyis` CLI startup with PEP 562 lazy command imports (`harness/cli.py`, `harness/commands/__init__.py`) and bound `agyis subagents --liveness` transcript tail reads to `64KB` (Wave 1.4)

### Bug Fixes & Hardening
- fix(gui,hud): stabilize live ConnectRPC Trajectory HUD `CHECKPOINT` selection via Option-B disjoint checkpoint window partitioning (`0..c0-1`, `c_k..c_{k+1}-1`), `resolveCheckpointForStep` reverse-scan preservation, unified search/filter/scroll/focus snapshots, `__agyis_context_bar` `v2.35.2` global namespace isolation, and `:40624` playback parity (Wave 1.3–1.4)
- refactor(checkpoint): standardize trajectory, hook, subagent, rule, skill, agent, documentation, and landing-page terminology from `epoch` to `checkpoint` (`SOFT_CHECKPOINT_STEP_ADVISORY = 80`, `[AGYIS CHECKPOINT HORIZON ADVISORY]`, `[CHECKPOINT HORIZON]`, `checkpoints` / `checkpoint_index` / `checkpoint_steps`, and `compaction_checkpoint_<ts>.md`), preserving Unix wall-clock timestamps and historical backwards-compatibility read fallbacks (Wave 1.4)
- fix(telemetry): harden `agyis-sync.service` against deleted/transient CWD `[Errno 2]` errors (`_is_transient_dir`), add slim transcript step projection (`_project_transcript_step`) & bounded cache/RSS trimming (`_trim_process_memory`, `_seed_mtime_cache`), auto `try_restart_service` on global install, and report `daemon_version` drift in `agyis doctor` (`check_telemetry_daemon`) (Wave 2.6, `#121`)
- fix(delivery): harden `DeliveryMode.COPY` with symlink-safe removal (`_remove_existing_path`) and prune stale `dist/` / `*.dist-info/` artifacts in `harness/delivery/copy_install.py` (Wave 2.6, `#119`)
- fix(test,launcher): resolve local CWD repository checkouts in global `agyis test` (`_delegate_to_cwd_checkout`) and prefer repo `.venv/bin/python` in `harness/commands/test.py` and `harness/delivery/bin_launcher.py` (Wave 2.6, `#120`)

### Documentation & Website
- feat(website,ci): expand Orbital Aegis GitHub Pages showcase to 5 routes (`index`, `telemetry`, `cognitive`, `hud-re`, `brand`), publish 6 PII-audited Gate 0 telemetry JSON bundles (`website/data/`) with `1200x900` studio PNG/WebP artwork, split `.github/workflows/pages.yml` into race-free build/deploy jobs, and update `og-image` for `v1.1.0` (Wave 2 & Wave 3)
- feat(website): implement zero-FOUC unified Light/Dark design system (`light-dark()`, WCAG AA `--accent-solid` controls, polarity-adaptive SVG chart tokens), `2.5D` surface elevation & pointer/scroll motion under `prefers-reduced-motion`, and responsive QA across all 5 routes (Wave 2.5)
- docs(release): reconcile `README.md` (with empirical corpus provenance disclosure), `roadmap.md`, `CHANGELOG.md`, `docs/taxonomy/project-ledger.md` (`<50` lines), user/developer guides, official specs, runbooks, ADR registry, and GitHub issue templates for `v1.1.0` (`2,572` hermetic tests across `119` modules) (Wave 3)

---

## [1.0.0] - 2026-11-25

### Features & Architecture
- feat(codex-v2): adopt **PSL Invariant Codex v2** (`PSL-INV-001`–`008` core invariants + on-demand `PSL-RE-001` cleanroom RE domain pack in `re-ops`), deduplicate `GLOBAL_AGENTS.md` / `harness/rules/*` / `.agents/rules/AGENTS.md`, and symlink `.agents/agents/*` cleanly
- feat(agents,gemini-4): enforce the `<=20` canonical `v2.34+` tool ceiling (`CANONICAL_PLATFORM_TOOLS`) across `harness/subagents/{spec,validator}.py` and all 8 `agyis_*.md` personas, and align context runway docs and health models for **Gemini 4 (`gemini-4-neon`, `gemini-4-hydrogen`, `512k`/`1M`)** and `agy v1.5.15`
- feat(delivery,re,gui): migrate `install_workspace()` completely onto the decoupled language + role resolver, harden `harness/gui/server.py` (traversal guard, cache lock, `ANTIGRAVITY_APP_DATA_DIR`), `harness/telemetry/{config,client,db}.py`, `harness/re/*` (`ELF`/`PE`, `GhidraReleasePolicy`, daemon cleanup, SQLite schema), and `harness/cleanroom/obligation.py` strict `rea@6.9.0` schema

### Bug Fixes & Hardening
- fix(hooks,cli): remediate Slice 1–3 audit findings across `command_safety_hook.py`, `anti_loop_hook.py`, `output_compactor_hook.py`, `completion_fence_hook.py`, `anti_drift_hook.py`, `runner.py`, `audit certify` (`audit_architectural_fitness` + real test execution), `enforce_single_source_rules`, and `cmd_test` project runner routing
- test(hermetic,aff): pass `2,441` hermetic tests across `108` modules in `~24s` (`0` anti-synthetic hard rejections), reach `100.0/100` AFF in `~0.035s` with `audit.py` exemption removed, and sanitize/elevate `scripts/`, `pipeline/`, and `PROJECT.md`
- docs(launch): reconcile `README.md`, `roadmap.md`, `docs/user_guide.md`, `docs/developer_guide.md`, `docs/adr/README.md`, compacted `docs/taxonomy/project-ledger.md` (`<50` lines), all `7` `docs/official-specs/*`, `4` `docs/runbooks/*`, `4` `docs/specs/*`, `TEST_INFRA.md`, and `TEST_READY.md` for `v1.0.0` GA public launch

---

## [1.0.0-rc14] - 2026-11-23

### CI, Packaging & Documentation
- ci(release): synchronize `uv.lock` with `pyproject.toml`, replace stale bare `verify` gate in `.github/workflows/release.yml` with `agents validate --json`, and restore automated wheel (`.whl`) and source distribution (`.tar.gz`) release artifact publication
- ci(workflow): add continuous `.github/workflows/ci.yml` (`push` to `main`, `pull_request`, `workflow_dispatch`) with full git history/tags (`fetch-depth: 0`, `fetch-tags: true`), lockfile check, symlink & cleanroom spec checks, schema/AFF gates, full hermetic test suite, and isolated wheel smoke test
- test(packaging): add `test_uv_lock_matches_pyproject_version` and `test_ci_workflow_present_and_hardened` in `tests/test_rule_bifurcation_and_packaging.py` to prevent future lockfile or CI contract drift
- docs(entrypoints): refresh `README.md`, `roadmap.md`, `docs/user_guide.md`, `docs/developer_guide.md`, and `docs/taxonomy/project-ledger.md` for Gemini 4 (`512k`/`1M`), Antigravity `v2.34.0` compatibility, live CI badge, and `v1.0.0-rc14` release packaging

---

## [1.0.0-rc13] - 2026-11-23

### Features & Architecture
- feat(hooks): complete Antigravity `v2.34.0` lifecycle hooks compatibility across all remaining Stream 2 drifts (`DRIFT-P0-02`, `DRIFT-P0-03`, `DRIFT-P1-08`, `DRIFT-P2-01`, `DRIFT-P2-02`, closing Epic `#118` — **29/29 verified drifts resolved**):
  - Expand `harness/hooks/hooks.json` matchers (preserving root `hooks.json` symlink) and PreToolUse extractors for canonical `v2.34.0` tools (`write_file`, `edit_file`, `read_file`, `swarm`, `run_workflow`, `call_mcp_tool`, `mcp_.*`) and uppercase `Path`/`Content`/`Replacement` argument keys
  - Implement Q5 read-only shell mutation guard (`_is_mutating_shell_command`) in `anti_drift_hook.py` with indexed quote masking and path-traversal rejection for read-only/planning/review roles while allowing safe quoted reads, `agyis_investigator` `scratch/` writes, and `agyis_custodian` git commits
  - Normalize eager `mcp_*` tools to flat argument overwrites and guard `swarm{action:"kill"}` during pause gates in `command_safety_hook.py`
  - Support `hookEventName`, `payload["error"]`, nested dict `error`/`isError`/`status` detection, and omitted-exit-code success in `runner.py`, `completion_fence_hook.py`, `fence_classifiers.py`, and `fence_tasks.py`; narrow REA 6.8/6.9 ledger dispositions to `("active", "out-of-scope")`
  - Wire `PostToolUse` `{"overwriteResult": compacted}` in `output_compactor_hook.py` for `>2KB` succeeding `run_command` and `>32KB` `read_file`/`view_file` calls while preserving failing outputs and `<=32KB` reads 100% verbatim
  - Fix `_velocity_from_telemetry_db` in `token_proximity_guard.py` against live `telemetry.db` schema (`steps.content_length + thinking_length` and `sessions.file_size_bytes`)
  - Migrate all `pre_invocation_hook.py` advisories from deprecated `ephemeralMessage` to nested `systemMessage.systemMessage` (`0` hits in `harness/`), honor `StopHookArgs.continuationActive` in `fence_gates.py`, and support `ANTIGRAVITY_APP_DATA_DIR` in `fence_state.py` & `role_pinning.py`
- test(hooks): add dedicated hermetic regression suite `tests/test_hooks_v2_34_compat.py` and migrate all 5 pre-invocation test suites to `systemMessage`

---

## [1.0.0-rc12] - 2026-11-22

### Features & Architecture
- feat(gui,re,verify): Antigravity `v2.34.0` & `rea@6.9.0` compatibility across CDP/HUD/RE/cleanroom (`DRIFT-P0-06`, `P1-11..13`, `P2-05`, `P3-02`):
  - Add live Antigravity PID `--remote-debugging-port` diagnostics and opt-in `agyis gui --install-launcher` (`harness/gui/launcher.py`)
  - Upgrade `hud_rpc.js` / `hotkey.js` / `hud.js` for `agy_session_csrf_token` fallback, `trajectoryVerbosity: 3`, singular `executorMetadata`, `TokenType 8–10`, `CortexStepType.GENERIC (132)`, split routes `/c/<id1>+<id2>?focused=<id2>`, and DOM remount
  - Add Linux ELF64/ELF32 section/VA/RVA/offset & `objdump -T/-t` support in `agyis re addr/xrefs/preanalyze` and align `ReviewedObligation` / `verify` with `rea@6.9.0`
- feat(subagents,cockpit,skills): migrate `ANTIGRAVITY_PLATFORM_TOOLS`, `validator.py`, `scaffold.py`, and all 8 `agyis_*.md` agents to canonical `v2.34.0` tools (`read_file`, `write_file`, `edit_file`, `swarm`, `run_workflow`, `finish`, granting `run_command` to `agyis_reviewer`/`planner`/`coordinator`), `/swarm` liveness & rehydration, and CID-scoped `cockpit verify` (`DRIFT-P0-04`, `P1-01`, `P1-02`, `P1-05`, `P1-14`, `P2-03`, `P3-03`)
- feat(trajectory): fix `ModelUsageStats` `thought`/`output` field swap, add `TokenType 8–10` & recursive `TokenGroup`, handle `step_type` `132`/`101` & `fn=29` `modified_tool_call`, add `flock` `presence/*.lock` & `/swarm` lineage, `transcript_full.jsonl` & `args.Path` parsing, `ANTIGRAVITY_APP_DATA_DIR` (`agy` CLI), `512k`/`1M` Gemini model windows, and decouple `sync.py` from `pipeline/*` (`DRIFT-P1-02..07`, `P1-14`, `P2-01`, `P2-06`)

### Bug Fixes & Hardening
- fix(delivery,clean,onboard,doctor,rules): isolate `PluginInstaller` `config_dir`/`surfaces` & hermetic `test_delivery.py` (`DRIFT-P0-01`); guard `agyis clean` against active/dirty worktrees and scan `.agents/artifacts/checkpoints/` (`DRIFT-P0-05`); deduplicate `GLOBAL_AGENTS.md` in `copy_install.py` & modernize coexistence/surface sync (`DRIFT-P1-09`); gate `onboard --dry-run` against `gh repo fork`, fix skill pruning, and prevent `.agents/commands/*` shadowing core CLI subcommands (`DRIFT-P1-10`); wire real `doctor --heal` checks (`DRIFT-P2-04`) and clean `plugin.json` (`DRIFT-P3-01`)
- fix(re): implement PE32/PE32+ & ELF address inspection (`agyis re addr`), dual-mode cross-references (`agyis re xrefs`), smart procedure resolution (`agyis re decompile`), and hermetic test isolation

---

## [1.0.0-rc11] - 2026-11-15

### Features & Architecture
- feat(remote): decouple Knot Mesh specifics to gh:kuasha420/knot-mesh
  - Extract mesh-ops skill to gh:kuasha420/knot-mesh (runtime/skills/mesh-ops)
  - Extract display_bridge.py / screens subcommand to knot-mesh display carousel
  - Generalize drift_validators.py to accept agyis status and agyis remote triage as telemetry proofs
  - Decouple skills presets and update test suites (2,354 tests passing, 100.0/100 AFF score)
- feat(onboarding, gui): implement bug bash Q1 real-project onboarding, harmonization decoupling, and Q4 HUD streaming enhancements
- feat(gui): integrate cleanroom modular trajectory HUD with live ConnectRPC streaming and subagent traversal
- feat(onboard,harmonize): support non-monorepo polyglot projects (Issue #106)
- feat(telemetry): decouple cleanroom session extractor, lag health diagnostics, and audit upsert
- feat(trajectory): consolidate trajectory reader, protobuf decoder, context health & checkpoint succession onto SSOT
- feat(hygiene): enforce in-tree skill symlink deduplication gate

### Bug Fixes & Hardening
- fix(test): enable stdio buffering by default to eliminate negative assertion noise
- fix(remote): swallow service probe errors, export parsed sections, and cd to staged dir (DEF-BB-055..057)
  - DEF-BB-055: Add error swallowing to docker ps and pm2 service probes with trailing true guarantee in build_triage_probe
  - DEF-BB-056: Extract parse_sections and return parsed sections dict in run_triage for structured JSON consumption
  - DEF-BB-057: Prepend cd to temporary staged directory in stage_script to isolate script working directory and prevent scratch leakage
  - Add regression tests in tests/test_remote_runner.py (all 20 passing hermetically)
- fix(remediation): trim trajectory_hud to <=790 lines, restore hud_rpc while loop, and mount genuine production code in phase 2 tests
- fix(remote): remediate Frontier 2 defects DEF-BB-047 through DEF-BB-051
- fix(gui): remediate Frontier 1 defects DEF-BB-041 through DEF-BB-046
- fix(hooks,telemetry): remediate adversarial fuzzing & WAL concurrency defects (DEF-BB-028..035, DEF-BB-052..054)
- fix(cleanroom,re): remediate REA 6.8.0 schema drift, Ghidra SLA, and CLI delegations (DEF-BB-036..040)
  - DEF-BB-036: Align cleanroom obligation ledger schema with REA 6.8.0:
    - Disallow top-level $schema (deprecated in REA 6.8.0)
    - Extend EvidenceBundle with captures, environments, scenarios, unknowns
    - Require manifest.bindings as list of dicts instead of dict
    - Validate reviewed_obligations disposition enum (active, blocked, out-of-scope)
    - Update scaffolded obligation ledger template accordingly
  - DEF-BB-037: Enforce PSL-INV-009 §1 & §2 Ghidra SLA benchmarks:
    - Prohibit decompilation of binaries >10MB without prior headless Ghidra pre-analysis
    - Enforce 15.0s timeout SLA on decompiler executions to detect cache bypass
  - DEF-BB-038: Standardize CLI command aliases and fix Ghidra path compatibility:
    - Support 'preanalyze' alias alongside 'pre-analyze' in 'agyis re'
    - Create non-dot symlink alias (dirtyroom) to circumvent Ghidra ProjectLocator '.' rejection
    - Point REA_GHIDRA_PROJECT_DIR to non-dot path
  - DEF-BB-039: Streamline REA delegation in verify CLI:
    - Delegate to 'rea build-reconstruction-obligation-ledger' with 30s timeout
    - Fall back cleanly to native cleanroom verification on missing CLI or timeout
    - Update fence classifiers for active and out-of-scope obligation dispositions
  - DEF-BB-040: Detect Ghidra 12.2 and inject OpenJDK 27:
    - Add is_ghidra_12_2_installed detector scanning standard install locations
    - Prefer /usr/lib/jvm/java-27-openjdk when Ghidra 12.2 is detected
    - Patch REA GhidraReleasePolicy.js for Ghidra 12.2 compatibility
- fix(harness): resolve bug bash defects across CLI palette, lifecycle hooks, and REA cache
  - DEF-BB-004: Add --json flag support to agyis status CLI with structured telemetry, hooks, and token metrics.
  - DEF-BB-005: Detect general python3 script invocations in command safety hook to inject hermetic uv CPython >= 3.12.
  - DEF-BB-013: Neutralize interactive systemd pagers (systemctl, journalctl, udevadm) via SYSTEMD_PAGER=cat.
  - DEF-BB-014: Block destructive rm on home directories (~, $HOME) and destructive git commands (reset --hard, checkout -- ., clean -fd).
  - DEF-BB-015: Add test_output_compactor_hook.py alias suite for pattern discovery.
  - DEF-BB-016: Expand mnemonic routing aliases for 'fix' (Route A), 'discovery' (Route G), and 'custodian' (Route K).
  - DEF-BB-017: Expand subagent role resolution keys in anti-drift auditor write block.
  - DEF-BB-018: Expand flight director role resolution keys in anti-drift coordinator write guard.
  - DEF-BB-023: Fallback to workspace dirtyroom cache for external large binaries in REA MCP hook.
- fix(gui): enhance trajectory HUD with dynamic ConnectRPC discovery, subagent tab routing, and timeline zoom controls
- fix(gui): calibrate HUD context metrics to authoritative model usage and fix session title extraction
- fix(gui): calibrate active context tokens to authoritative usage and dynamically populate session dropdown
  - Fix activeTokensSum blowing up to rawSegmentsSum when character heuristic estimates exceed authoritative model usage; now uses selectedEpochTotal as authoritative context size and scales step slices bidirectionally.
  - Dynamically prepend cur.conversation_id to effectiveConvoList when missing from initial static conversation list, preventing `<select id="agyis-convo-select">` from falsely displaying the first conversation.
- fix(gui): eliminate HUD double token reporting and resolve false-positive subagent liveness
  - Remove redundant ${activeTokensSum} / ${totalActiveCapacity} tokens line from HUD context legend, making the top Active Context: ... / 256,000 max the single source of truth.
  - Filter type annotations and generic IDs (_EXCLUDED_CIDS) and prevent run_command outputs from registering phantom spawned subagents in extract_spawned_subagents.
  - Disentangle brain directory matching from role-name matching in probe_subagent_liveness, and apply a 4-hour max age cutoff when not show_all so ancient sessions do not fail invariant checks.
- fix(gui): align ConnectRPC metadata streams, guard checkpoint detection & escape subagent pills
- fix(hooks): route epoch steps through SSOT, detect parent senders & scope compaction advisories
- fix(trajectory): harden checkpoint classification, epoch step SSOT, bounded scan & status provenance
- fix(gui): decouple HUD assets, track SPA routes dynamically, and score per-epoch breakdowns
- fix(hooks): route lifecycle hooks through trajectory SSOT and replace step hard-caps with soft advisories

### Documentation & Usability
- docs(ledger): record Phase 36 cleanroom trajectory HUD & SSOT stock parity integration
- docs(rc10): synchronize ADR index, RE compaction specs, lifecycle hook spec, and roadmap
- docs(rc10): freeze 48 archive docs at 0069329 and leave index trail in docs/archive/README.md
- docs(rc10): consolidate ADRs, specs, runbooks & taxonomy, remediate runtime gaps, scrub PII, and enforce skill ToCs
- docs(rc10): modernize universal_agents template and align specs, ADRs, personas, skills & runbooks
- docs(rc10): archive historical artifacts, consolidate guides, and align specs & ADRs

### Maintenance & Release
- refactor(runtime): enforce PSL-INV-011 module size bounds, modernize SM003/UTF-8 mutator, and parallelize fast-path doctor

---

## [1.0.0-rc10] - 2026-11-10

### Features & Architecture
- feat(context): propagate dynamic maxContextTokens and fix hud.js epoch boundaries
- feat(cli): align checkpoint create/prune subcommands and add opt-in clean --dist
- feat(release): harden release-notes and add native Keep-a-Changelog engine
- feat(mcp): Resilient schema key normalization & aliasing in MCP gateway bridge (#103)
- feat(hooks): Transparent scratch promotion, 250-char threshold, and run_command argument sanitization (#101, #102, #104)
- feat(telemetry): systemd daemon health inspection in doctor and exponential jitter gateway backoff (#55)
- feat(gui): align context window bar with native Upc algorithm and exact inference usage metadata
- feat(gui): decouple in-situ HUD SPA into assets and resolve audit defect ledger
  - extracted 2,666-line client SPA into harness/gui/assets/hud.js loaded via importlib.resources
  - relocated transcript extraction into harness/telemetry/extractor.py resolving ADR-014 packaging breach
  - fixed subagent colon parsing for plugin namespaces (psl-agy-harness:builder)
  - hardened telemetry daemon with post-commit mtime cache, capacity limits, and WAL mode
  - removed hardcoded paths and guarded 32-bit PE header parsing in RE commands
  - fixed HUD token fallback calculation inflation and aligned hotkey toggle sync
- feat(arch): codify 4-pillar AFF gate, macro smell sensing, and PSL-INV-011
  - upgraded all 8 agent personas and dynamic archetype scaffold
  - elevated subagent router Stage 4 to macro architectural audit and git commit gate
  - added delta-aware macro smell sensing to code review and milestone handoff
  - codified PSL-INV-011 Universal Architectural Fitness Invariant across all rule files
- feat(aff): native architectural fitness function and macro governance engine
  - zero-dependency AST import boundary, cycle, and structural smell analyzer
  - registered agyis audit aff/macro/fitness CLI commands
  - integrated architectural fitness diagnostics into agyis doctor
  - 21 hermetic unit and contract tests in tests/test_architectural_fitness.py
- feat(gui): auto-focus latest epoch, step, and last 50-step page on toggle
  - Implement centralized syncToLatestState() helper in trajectory HUD template
  - Auto-select latest epoch (state.activeEpochIndex = epochs.length - 1) on toggle and load
  - Auto-select latest step (state.selectedIndex = steps.length - 1) on toggle and load
  - Auto-navigate tablePage to totalPages - 1 to display the latest 50 steps
  - Ensure style.display = "flex" runs before scrollIntoView() to prevent silent scroll no-ops
  - Wire syncToLatestState() into initial mount, ConnectRPC resolution, fallbacks, and hotkeys
  - Add comprehensive unit tests in tests/test_gui.py asserting order and state invariants
- feat(gui): granular context slices, native tool step unpacking, and checkpoint parity
  - Parse system prompt XML sections into 15 granular context bar slices
  - Partition tool definitions into Filesystem, Terminal, Subagents, and Automation slices
  - Unpack native ConnectRPC tool payloads: runCommand, viewFile, codeAction diffs, invokeSubagent, checkpoint
  - Render compaction milestone card with tokens reclaimed metric and epoch jump handler
  - Suppress TTFT/streaming bar on non-model steps (USER_INPUT, CHECKPOINT, SYSTEM)
  - Add unit tests in tests/test_gui.py asserting cleanroom parity and sub-second latency
- feat(gui): direct native ConnectRPC trajectory HUD and daemon deprecation
- feat(gui): dynamic 4-row context bar, checkpoint scoping, and prettified step inspector
- feat(gui): implement authoritative 256k context capacity, Atc dynamic sizing, and compaction summary parity
- feat(gui): implement dynamic trajectory server and codify PSL-INV-010 anti-vibe invariant
- feat(gui): upgrade in-situ trajectory debug HUD to 2.26.0 parity and add systemd CLI service manager
- feat(gui): reimplement in-situ trajectory debug HUD from reverse-engineered 2.24.0 architecture
- feat(plugin): add SVG plugin logo and register in plugin.json
- feat(upstream): support lastUserInput hook payload, teamwork slash command, colon agent variants, and print-timeout
- feat(doctor): context-aware forensic reverse-engineering & dirtyroom diagnostics (Fixes #100)
  - Add harness/runtime/re_checks.py with fast-path binary probes (<0.001s which, bounded 0.2s version extraction)
  - Implement is_re_workspace() auto-detecting .dirtyroom/ and docs/specs/ cleanroom policies
  - Support profile selection via dirtyroom.env (static-cleanroom vs dynamic-game-harness)
  - Audit Ghidra analyzeHeadless, OpenJDK 21+, objdump, REA patch (PSL-INV-009), dirtyroom.db, tshark, gpu-screen-recorder, ydotoold, xdotool
  - Integrate into run_doctor() and register --re flag on doctor CLI
  - Implement heal_forensic_toolchain() in harness/runtime/healing.py for zero-sudo REA patch & dirtyroom db auto-healing
  - Author comprehensive hermetic tests in tests/test_re_doctor.py (20 tests, sub-second benchmark)
- feat(re): add native disasm and xrefs subcommands to agyis re

### Bug Fixes & Hardening
- fix(gui): harden CDP target hydration, skip data URIs, and restore hotkey re-render
- fix(liveness): skip trailing ephemeral messages and classify terminal system messages as completed
- fix(quality-gates): decompose completion fence, harden liveness/cockpit, and clean ledger
- fix(gui): Trajectory HUD model fallbacks, multi-schema tokens, system previews, and syntax-highlighted JSON (#105)
- fix(gui): resolve double keydown cancelation on F12 and eliminate unbounded subagent pre-bundling slowness
- fix(telemetry): guard unique index deduplication in schema and use WAL connection factory in extractor
- fix(gui): correct cumulative context token accounting and resolve maximize titlebar clipping
- fix(gui): unify keydown listener, fix stylesheet order, and enable detached trajectory server
- fix(gui): eliminate template substitution token collision in trajectory HUD payload
- fix(telemetry): harvest local transcripts in daemon and prevent unbounded memory leak
- fix(hygiene): exclude .dirtyroom from node script hygiene audit and git tracking
- fix(upstream): remediate 24kb skill truncation, rule frontmatter validation, and cdp gui devtools
- fix(re): support legacy class_name/demangled_name schema and integer addresses in cmd_find

### Documentation & Usability
- docs(changelog): update Unreleased entries with gui hydration fix
- docs(changelog): update Unreleased entries with liveness fix
- docs(changelog): update Unreleased entries for RC10 preparation

### Maintenance & Release
- test(ci): align ladder heartbeat benchmark assertion with documented 0.20s SLA for virtualized runners
- chore(release): bump version to 1.0.0-rc10 and stamp CHANGELOG
- build(release): harden release CI workflow, packaging assets, and uv lockfile

---

## [1.0.0-rc9] - 2026-11-03

### Features & Architecture
- feat(re,ext,cockpit): bump to v1.0.0-rc9 with cleanroom RE toolsuite, CLI extensions, and token harmonization

### Bug Fixes & Hardening
- fix(agents): mandate native REA tooling and ban ad-hoc python disassemblers in agyis_investigator
  - Codify Tool-Native Reverse Engineering Invariant (PSL-INV-004 §3) in agyis_investigator
  - Enforce native REA CLI and MCP commands for binary reverse engineering (ELF, PE, Mach-O)
  - Strictly prohibit hand-rolled Python binary parsers, offset scrapers, and ad-hoc disassemblers
  - Add validation gate in harness/subagents/validator.py requiring investigator prompts to declare REA invariant
  - Scaffold investigator agents with REA invariant in harness/subagents/scaffold.py
  - Fix test_compaction_checkpoint isolation to avoid host environment leakage

---

## [1.0.0-rc8] - 2026-10-28

### Features & Architecture
- feat(hygiene): codify universal gitignore & exclude patterns for cockpit, router & agent artifacts
- feat(subagents): Dynamic MCP Tool Scoping & Multi-Line Shell Script Hygiene Hook (#97)
- feat(cleanroom): native REA integration, runtime healing, and typed obligation schemas (#96)
  - Node semver compatibility ladder & pnpm user-space auto-healing
  - JDK 21+ discovery ladder & zero empty-string JAVA_HOME guarantee
  - Non-interactive rea setup --yes safety injection
  - Strict REA 6.8.0 typed obligation schemas and completion fence integration
  - agyis verify --scaffold and REA 6.8.0 CLI delegation
  - Hermetic sub-second test suite (tests/test_rea_cleanroom.py)

### Documentation & Usability
- docs(taxonomy): record Phase 32 completion in project ledger (#97)
- docs(ledger): record Phase 31 completion in project ledger (#96)

### Maintenance & Release
- chore(release): bump version to v1.0.0-rc8 and record Phase 33 in project ledger
- chore(hygiene): purge root operational artifacts, test documents, and prompt handovers (AC5)
- test(command-safety): update replay test for PSL-INV-002 §4 inline script hygiene (#97)

---

## [1.0.0-rc7] - 2026-10-27

### Features & Architecture
- feat(telemetry): real-time attention horizon & token burn rate velocity gauges (Issue #68)
- feat(cli): holistic active conversation detection and subagent scoping (#95)
  - Centralized context engine (harness/utils/context.py) resolving ANTIGRAVITY_CONVERSATION_ID, ANTIGRAVITY_SOURCE_METADATA, and ANTIGRAVITY_BRAIN_DIR
  - Scoped subagent liveness and 24h expiration TTL on PARKED_STATE.md resolving the global pause trap
  - CLI flags --all / -a and --session for subagents command
  - Auto-defaulting active conversation in checkpoint and cockpit commands
  - Comprehensive unit test coverage and <0.05s SLA benchmark
- feat(subagents): dual-gate out-of-band auditor verification fence (Issue #66)
  - Implements Gate 2 (Out-of-band Auditor Verification Fence) in completion_fence_hook.py.
  - Adds AuditVerdict dataclass, validate_audit_verdict(), and generate_audit_verdict() in harness/subagents/verdict.py.
  - Implements agyis audit certify and agyis audit verdict CLI commands.
  - Implements Role Fencing Matrix (Solo bypass, Worker exempt, Coordinator strict Gate 2 with 2-block anti-deadlock safety valve).
  - Updates auditor agent personas and explicit command dictionaries.
  - Adds unit tests in tests/test_audit_verdict.py and tests/test_completion_fence_hook.py.
- feat(subagents): operationalize persona truth enforcement & anti-code-monkey invariant (#72)
- feat(subagents): implement delegate liveness CLI and cognitive wiring (Issue #78 / Epic #74)
- feat(resilience): implement zero-kill pause gate and powerloss disaster recovery (#65, #76, #75)
  - Expand command safety hook matcher in hooks.json for run_command, manage_task, and manage_subagents.
  - Implement check_pause_safety and is_pause_gate_active in command_safety_hook.py to intercept and block destructive terminations (kill, kill_all, cancel, kill -9) when pause gate is active.
  - Author graceful-parking skill with bilateral handshake, PARK_ACK tokens, state serialization, and non-destructive parking.
  - Author powerloss-resume skill with 5-phase crash recovery (status probe, lock recovery, git triage, daemon check, test verification) avoiding destructive git resets/clean.
  - Register 'resilience' and 'continuity' presets in GROUP_PRESETS in harness/skills/__init__.py.
  - Add comprehensive hermetic unit tests covering zero-kill safety guards, pause gate parsing, and resilience skills discovery/presets.
- feat(rules): implement single-source rule deduplication engine & canonical invariant anchors (#70, #71)
  - Codified 8 Canonical Invariants (PSL-INV-001 through PSL-INV-008)
  - Implemented enforce_single_source_rules() and lint_rule_echo() in harness/delivery/surfaces.py
  - Added agyis rules CLI command with --dedup and --lint
  - Integrated rule deduplication into agyis onboard (step 12b)
  - Pruned redundant universal sections from workspace rules (~1,630 tokens/turn saved)
  - Anchored agent personas to cite canonical invariant identifiers
  - Added hermetic unit tests in tests/test_rule_bifurcation_and_packaging.py
- feat(telemetry): database compaction & historical raw argument pruning policy (#56)
- feat(hygiene): agent & cockpit file management hygiene, checkpoint retention & subagent telemetry bridge (#90)
- feat(skills): dedup subagent-ladder via skills import and symlink agent skills (#92)
- feat(skills): codify 'cockpit-director' & dynamic 'subagent-router' with flight director CLI tooling (#92)
- feat(subagents): implement horizontal succession protocol and self alias ladder (#77)
- feat(hooks): automate pre-compaction serialization trigger at 230k tokens (#77)
- feat(cli): add agyis checkpoint command palette (#77)
- feat(delivery): productize carrier-grade compaction checkpoint serializer (#77)
- feat(subagent-ladder): implement stage-aware sequential heartbeat crons and telemetry (#84)
- feat(subagent-ladder): enforce thrashing-activated dynamic horizon fence during remedy turns (#86)
- feat(subagent-ladder): codify full-pipeline role-pinning prompts across ladder stages (#85)
- feat(agents): harmonize test suite, anti-drift investigator guard, and cli references (#87)
- feat(subagent-ladder): harmonize skill runbook with 12-workflow routing and investigation branch (#87)
- feat(agents): rename specialist agents to agyis_* prefix, introduce agyis_investigator and alias bridge (#87)
- feat(hooks): expand role normalization engine for agyis specialist fleet (#87)
- feat(hooks): carrier-grade hardening against adversarial concurrency, schema fuzzing, token bursts, and binary noise (#83)
- feat(hooks): implement 3-pillar dynamic monolith classifier and cognitive state flush (#83)
- feat(hooks): codify compaction advisory runner aliases, custodian role, and dynamic runway (Issue #83)
- feat(hooks): implement universal 230k-token compaction advisory via PreInvocation hook (#83)
- feat(epic-51): synthesize phase 3.1 golden merge candidate with rigorous anti-synthetic verification
- feat(safety-net): synthesize Phase 3.1 golden merge candidate (Epic #51)
- feat(testing): implement Epic #51 Phase 1 & 2 (P0 fence triad, diff-aware runner, psl-test-harmonize)
  - Repair living telemetry DB scalar coupling in tests/test_audit_report.py
  - Implement Diff-Aware Affected Testing Architecture in agyis test (--diff, --affected, --pkg, --full)
  - Add 3-tiered dependency resolver (native -> structural heuristic -> directory/package)
  - Author psl-test-harmonize runtime skill & agyis harmonize test with safe backup patches
  - Integrate tier-gated completion fence state (test:diff for turns, test:affected for handoffs)
  - Verified with 1,198 project tests and out-of-band Victory Auditor certification

### Bug Fixes & Hardening
- fix(plan_parser): ignore *.metadata.json companion artifacts in plan discovery (#94)
- fix(checkpoint): prevent stale plan hijacking in find_active_plan & compaction engine (#94)
- fix(skills): declare Workspace share in subagent-ladder import shim (#92)
- fix(hooks): bypass native system slash commands in PreInvocation to prevent interceptor collisions (#83)
- fix(tests): decouple test_audit_report scalar checks from post-fleet-sync telemetry.db growth
- fix(hooks): resolve TTL lock wipe, permission error abort, and CIFS/EMFILE caching (#83)
- fix(hooks): harden route c against cid suffix, permission denial, token lag, and nfs lock edge cases (#83)
- fix(hooks): resolve TTY hang, timeout clamping, TTL locked IDs, and SQLite connection leaks (#83)
- fix(hooks): Fix PreInvocation fail-open schema in runner.py and anchor step_type query in token_proximity_guard (#82)
- fix(hooks): resolve PreToolUse classification deadlock and Stop fence cockpit friction
  - Eliminate tool_name in ('run_command', ...) from is_post_tool_use detection, preventing fail-closed pre-tool execution rejections
  - Add orchestrator, cockpit, flight director, and main agent role exemptions to evaluate_stop
  - Reconcile empty last_modified_files with git status truth-anchor to eliminate phantom untracked code files blocks
  - Realign contract test assertions for pre-tool run_command allow decisions
  - Add regression unit tests for orchestrator role exemption and git truth-anchor
- fix(tests): decouple test_async_background_tier_gating from wall-clock timestamp drift
- fix(telemetry): use INSERT OR IGNORE in extract and harvest pipelines for composite unique constraints

### Documentation & Usability
- docs(taxonomy): record phase 29 completion in project ledger (Issue #68)
- docs(taxonomy): record Phase 28 active conversation detection and subagent scoping (#95)
- docs(taxonomy): record phase 27 dual-gate auditor verification fence in project ledger
- docs(taxonomy): record Phase 26 project ledger entry (#94)
- docs(taxonomy): record phase 25 completion in project ledger (#72)
- docs(ledger): record Phase 24 completion and Epic #74 final closure
- docs(ledger): preserve Phases 1-20 and append Phases 21, 22, and 23
- docs(ledger): record Phase 22 completion for swarm continuity and disaster recovery (#65, #76, #75)
- docs(ledger): record Phase 21 (Issues #70, #71) and Phase 22 (Issue #56) completions
- docs(ledger): record Phase 20 completion for Issue #92 and Issue #90
- docs(research): publish canonical research papers on multi-agent systems, hook contracts, and cognition boundaries
- docs(ledger): close out epic 51, record phase 18 completion and phase 19 adr-031 succession
- docs(architecture): codify cockpit flight director operational living contract (#87)
- docs(ledger): compact Phase 18 Epic #51 milestone progress
- docs(telemetry): refresh empirical audit taxonomy reports across 1,720 sessions

### Maintenance & Release
- chore(release): harmonize manifests and documentation for v1.0.0-rc7 release
- chore(research): sanitize local paths, conversation UUIDs, and binary characters in docs/research
- test(subagent-ladder): add end-to-end integration test suite for ladder triad (#51)
- refactor(hooks): sanitize compaction advisory directives from flush to persist (#87)
- refactor(subagent-ladder): decouple skill and specialist agents into domain-agnostic SWE primitives (#87)

---

## [1.0.0-rc6] - 2026-10-18

### Features & Architecture
- feat(release): automated conventional release notes generator and v1.0.0-rc6 harmonization

### Documentation & Usability
- docs: streamline README with 5-minute happy path and onboard engine

---

## [1.0.0-rc5] - 2026-10-18

### Features & Architecture
- feat(cli): unified agyis onboard CLI engine completion (#58)
  - Add CLI flags --allow-dirty, --create-branch, --purge-caches, --no-cache-purge
  - Implement dirty working tree safety gate aborting unless --allow-dirty
  - Export pre-onboard safety patch to .agents/artifacts/wip-safety-pre-onboard.patch
  - Implement dedicated branch isolation and checkout ladder
  - Wire cache invalidation and database port conflict warnings for backend/fullstack roles
  - Add 7 hermetic unit tests in tests/test_onboard.py
- feat(skills): dynamic database port collision detection in db-ops and doctor (#62)
  - Add standalone detect_port_collision.py script using Python standard library only
  - Implement 3-tier collision ladder: socket probe, Docker attribution, free port scan (5432-5442), regex-safe .env re-binding
  - Add check_database_port_conflicts in hygiene_checks.py and wire into agyis doctor
  - Add db-ops runbooks in SKILL.md (§§4.4-4.6)
  - Add 33 hermetic unit tests in tests/test_db_ops_skill.py
- feat(delivery): standalone automated build cache invalidation module (#63)
  - Extract purge_workspace_build_caches into harness/delivery/cache.py
  - Enforce strict workspace path containment and symlink safety
  - Target .next, .turbo, and node_modules/.cache up to depth 3
  - Add 19 hermetic unit tests in tests/test_cache_invalidation.py
- feat(gui): add --no-popup flag to prime shortcuts and command palette without auto-opening modal
- feat(gui): Seamless Trajectory Debug View unlocking and autonomous persistence
  - Bare CLI Default: Executing 'agyis gui' without action flags defaults directly to unlocking Trajectory Debug View.
  - Toggle Control: Added '--toggle' flag to flip Trajectory Debug View open/closed state via URL searchParams and PopStateEvent.
  - Startup Readiness Polling: Added '--wait <seconds>' option to poll DevToolsActivePort and skip 'about:blank' until the active webview loads.
  - In-Window Hotkey Listener: Injected DOM keydown listener for F12 and Ctrl+Shift+T, persisted across reloads via Page.addScriptToEvaluateOnNewDocument.
  - Standalone CLI Alias: Provisioned instant user executable '~/.local/bin/agy-debug' forwarding to 'agyis gui'.
  - Autonomous Kernel-Level Persistence: Configured systemd user path and service units watching DevToolsActivePort to trigger unlocking on app launch.
  - Hermetic Verification: Added comprehensive unit tests in tests/test_gui.py covering bare defaults, toggle routing, wait polling, and hotkey registration.
- feat(agents): Horizon 1.6 Agent Architecture Overhaul & REA GUI Telemetry
  - Subagents Engine (R1): Universal send_message across all capability bundles
  - Persona Alignment (R2): Codify native Antigravity primitives (/teamwork-preview,
  - REA GUI Telemetry (R3): Zero-dependency stdlib RFC 6455 WebSocket client for
  - Token Proximity Guard (R4): Fail-open PreToolUse lifecycle hook with dynamic
  - Verification (R5): 988 tests passing in ~15s, 100% Python standard library
  - Certified via Triple Auditor Gate (In-Band Council, Delta Re-Audit, Clean-Room Blind Audit).
- feat(release): v1.0.0-rc5 Phase 1 remediations, fleet harmonization & REA GUI telemetry

### Bug Fixes & Hardening
- fix(tests): accommodate CI runner scheduling jitter in doctor fast-path latency benchmark
- fix(tests): hermetic isolation for sparse PATH and minimal environments in doctor REA tests
- fix(tests): hermetic isolation for CI runner environment in doctor and REA tests
- fix(gui): retry through unhydrated origin SecurityError during startup wait polling
- fix(hooks): clear spec_dirty upon successful agyis verify --spec execution

### Documentation & Usability
- docs(release): commit v1.0.0-rc5 release preparation bundle and fleet audit reports
- docs: compact Phase 13 findings into project ledger and roadmap
- docs(specs): commit REA reverse engineering deliverables, deep dive, and turnkey succession specification
- docs(release): master successor handoff specification & roadmap update for v1.0.0-rc5 overhaul
- docs(handoff): compact Phase 11 v1.0.0-rc4 in ledger, update roadmap, and author rc5 starter prompt

### Maintenance & Release
- chore(release): bump version to 1.0.0-rc5
- release: prepare v1.0.0-rc5 documentation hydration, test noise suppression, and strategic fleet alignment

---

## [1.0.0-rc4] - 2026-10-16

### Features & Architecture
- **feat(dra): Dynamic Repository Awareness & Friction Remediation** (PSL-SPEC-2026-DRA-001, PR #40)
  - Dynamically detects repository-native test runners (pytest, unittest, cargo, go test, npm/pnpm test) to eliminate testing friction.
  - Implements dynamic workspace root discovery and test runner gating.
  - Relaxes anti-loop guardrails to exempt heartbeat/coordination operations and introduce advisory status.
  - Eliminates f-string quote corruption and decouples grep tail in command safety hook.
  - Hardens harvester WAL concurrency and aligns shell subprocess runner.
- **feat(rea): Opt-In REA Cleanroom Reverse Engineering Architecture** (ADR-028, PR #48)
  - Introduces decoupled doctor diagnostics (`--experimental-rea`) with a 7-tier OpenJDK 21 discovery ladder and disassembler contract checks (Ghidra, Hopper, IDA, JADX).
  - Implements phase-aware cleanroom completion fence and non-interference lifecycle hooks.
  - Packages the `reverse-engineer-anything` modular skill and documentation.
  - Delivers a comprehensive 4-tier E2E test suite covering cleanroom boundaries, combinations, and scenarios.
- **feat(telemetry): Telemetry Sync Engine Hardening & Concurrency** (PR #39, closes #52)
  - SQLite WAL mode concurrency and decoupled mutex locks for background ingestion and synchronization.
  - Authenticated dry-run preview, cross-device watermarking, and bounded push memory batching.
  - Adds composite unique indexes, `executemany` batching, and accurate delta counting for robust pull/push replication.
- **feat(rules): Single-Source Skills Hygiene & Rule Bifurcation** (closes #52, #53)
  - Codifies rule bifurcation between global agent defaults (`GLOBAL_AGENTS.md`) and project-scoped rules (`.agents/rules/AGENTS.md`).
  - Implements single-source skills hygiene and automated duplicate pruning (`agyis skills --prune-duplicates`).
  - Adds `--dry-run` and `--config-dir` flags to `agyis skills` CLI parser.
- **feat(hooks): Lifecycle Hook Hardening & Issue Templates** (PR #47, closes #41-#46)
  - Exempts coordination and heartbeat files from anti-loop triggers.
  - Normalizes PostToolUse protojson output and hardens scratch path resolution.
  - Introduces typed GitHub Issue form templates (`bug_report.yml`, `feature_request.yml`, `config.yml`).

### Bug Fixes & Hardening
- **fix(hooks,cli): Shadow Audit Remediation (DEF-01..DEF-04)**
  - Remediates shadow audit findings across anti-loop cycle detection, completion fence validation, and hooks schema alignment.
  - Adds `agyis verify` command for cleanroom specification and obligation ledger validation.
- **fix(telemetry): Foreign Key Integrity & Batch Optimization**
  - Guards foreign keys during remote pulls and eliminates batching memory bloat.
- **fix(anti-loop): Degenerate Cycle Detection & Basename Matching**
  - Skips degenerate 1-step cycles in N-gram detector to allow consecutive idempotent operations.
  - Enforces exact basename matching for coordination files.
- **fix(hooks): Command Safety String Formatting & Protojson Normalization**
  - Fixes command safety hook f-string quoting corruption.
  - Standardizes protojson serialization for PostToolUse hook inputs.

### Maintenance & Release
- **chore(release): Version Bump to 1.0.0-rc4**
  - Synchronizes version `1.0.0-rc4` across all 9 manifest and test files.
  - Compiles release changelog and formalizes delivery packaging.

---

## [1.0.0-rc3] - 2026-10-14

### Features & Architecture
- Reconciled and merged `origin/work/poc-consolidated-preview` into main (scoped exit-255 socket recovery, telemetry sync boolean query parameters, state directory fallback hardening, subprocess runner tests).
- Implemented dynamic SPDX license header detection matching repository manifests.
- Added symlink write-through integrity and recursive link sanitization (`.agent/` -> `.agents/`).
- Decoupled test runner commands across 24 skill templates to respect repository-native test runners.

### Bug Fixes & Hardening
- Hardened compound SPDX regex parsing and symlink provisioning test isolation.
- Eradicated Ground Rule 1 string discrepancies across templates.

### Maintenance & Release
- Bumped version to `1.0.0-rc3`, updated package and plugin manifests, and synchronized lockfile.

---

## [1.0.0-rc2] - 2026-10-14

### Features & Architecture
- Implemented 4-phase atomic legacy deprecation and pruning lifecycle (`--prune-legacy`).
- Decoupled language runtimes from architectural roles and implemented bounded-depth monorepo scanning.
- Added fork-aware remote probing, PR tracking, and `agyis onboard` command (ADR-031 Track C).
- Authored 4 operational runbooks, formalized ADR-031, updated modular skills, and normalized nomenclature.

### Bug Fixes & Hardening
- Guarded dry-run git exclude mutation and handled 0-byte legacy rules.

### Maintenance & Release
- Bumped version to `1.0.0-rc2`, updated package and plugin manifests, and synchronized lockfile.

---

## [1.0.0-rc1] - 2026-10-13

### Bug Fixes & Hardening
- Replaced deprecated `datetime.utcnow` with `timezone.utc` across pipeline and hooks.
- Preserved sync status and origin developer on session re-harvest.
- Cleaned legacy plugin directory during upgrade migration.

---

## [1.0.0-rc0] - 2026-10-12

### Features & Initial Release
- Initial release candidate for Agyis Harness for Google Antigravity™.
- Autonomous agent runtime harness, empirical audit telemetry pipeline, and lifecycle hooks immune system.

[Unreleased]: https://github.com/kuasha420/agyis-harness/compare/v2.2.1...HEAD
[2.2.1]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/kuasha420/agyis-harness/compare/v2.1.6...v2.2.0
[2.2.0-rc16]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc15...v2.2.0-rc16
[2.2.0-rc15]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc14...v2.2.0-rc15
[2.2.0-rc14]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc13...v2.2.0-rc14
[2.2.0-rc13]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc12...v2.2.0-rc13
[2.2.0-rc12]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc11...v2.2.0-rc12
[2.2.0-rc11]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc10...v2.2.0-rc11
[2.2.0-rc10]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc9...v2.2.0-rc10
[2.2.0-rc9]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc8...v2.2.0-rc9
[2.2.0-rc8]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc7...v2.2.0-rc8
[2.2.0-rc7]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc6...v2.2.0-rc7
[2.2.0-rc6]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc5...v2.2.0-rc6
[2.2.0-rc5]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc4...v2.2.0-rc5
[2.2.0-rc4]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc3...v2.2.0-rc4
[2.2.0-rc3]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc2...v2.2.0-rc3
[2.2.0-rc2]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc1...v2.2.0-rc2
[2.2.0-rc1]: https://github.com/kuasha420/agyis-harness/compare/v2.2.0-rc0...v2.2.0-rc1
[2.2.0-rc0]: https://github.com/kuasha420/agyis-harness/compare/v2.1.6...v2.2.0-rc0
[2.1.6]: https://github.com/kuasha420/agyis-harness/compare/v2.1.5...v2.1.6
[2.1.5]: https://github.com/kuasha420/agyis-harness/compare/v2.1.4...v2.1.5
[2.1.4]: https://github.com/kuasha420/agyis-harness/compare/v2.1.3...v2.1.4
[2.1.3]: https://github.com/kuasha420/agyis-harness/compare/v2.1.2...v2.1.3
[2.1.2]: https://github.com/kuasha420/agyis-harness/compare/v2.1.1...v2.1.2
[2.1.1]: https://github.com/kuasha420/agyis-harness/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/kuasha420/agyis-harness/compare/v2.0.3...v2.1.0
[2.0.3]: https://github.com/kuasha420/agyis-harness/compare/v2.0.2...v2.0.3
[2.0.2]: https://github.com/kuasha420/agyis-harness/compare/v2.0.1...v2.0.2
[2.0.1]: https://github.com/kuasha420/agyis-harness/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/kuasha420/agyis-harness/compare/v2.0.0-rc4...v2.0.0
[2.0.0-rc4]: https://github.com/kuasha420/agyis-harness/compare/v2.0.0-rc3...v2.0.0-rc4
[2.0.0-rc3]: https://github.com/kuasha420/agyis-harness/compare/v2.0.0-rc2...v2.0.0-rc3
[2.0.0-rc2]: https://github.com/kuasha420/agyis-harness/compare/v2.0.0-rc1...v2.0.0-rc2
[2.0.0-rc1]: https://github.com/kuasha420/agyis-harness/compare/v2.0.0-rc0...v2.0.0-rc1
[2.0.0-rc0]: https://github.com/kuasha420/agyis-harness/compare/v1.2.13...v2.0.0-rc0
[1.2.13]: https://github.com/kuasha420/agyis-harness/compare/v1.2.12...v1.2.13
[1.2.12]: https://github.com/kuasha420/agyis-harness/compare/v1.2.11...v1.2.12
[1.2.11]: https://github.com/kuasha420/agyis-harness/compare/v1.2.10...v1.2.11
[1.2.10]: https://github.com/kuasha420/agyis-harness/compare/v1.2.9...v1.2.10
[1.2.9]: https://github.com/kuasha420/agyis-harness/compare/v1.2.8...v1.2.9
[1.2.8]: https://github.com/kuasha420/agyis-harness/compare/v1.2.7...v1.2.8
[1.2.7]: https://github.com/kuasha420/agyis-harness/compare/v1.2.6...v1.2.7
[1.2.6]: https://github.com/kuasha420/agyis-harness/compare/v1.2.5...v1.2.6
[1.2.5]: https://github.com/kuasha420/agyis-harness/compare/v1.2.4...v1.2.5
[1.2.4]: https://github.com/kuasha420/agyis-harness/compare/v1.2.3...v1.2.4
[1.2.3]: https://github.com/kuasha420/agyis-harness/compare/v1.2.2...v1.2.3
[1.2.2]: https://github.com/kuasha420/agyis-harness/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/kuasha420/agyis-harness/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/kuasha420/agyis-harness/compare/v1.1.2...v1.2.0
[1.1.2]: https://github.com/kuasha420/agyis-harness/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/kuasha420/agyis-harness/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc14...v1.0.0
[1.0.0-rc14]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc13...v1.0.0-rc14
[1.0.0-rc13]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc12...v1.0.0-rc13
[1.0.0-rc12]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc11...v1.0.0-rc12
[1.0.0-rc11]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc10...v1.0.0-rc11
[1.0.0-rc10]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc9...v1.0.0-rc10
[1.0.0-rc9]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc8...v1.0.0-rc9
[1.0.0-rc8]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc7...v1.0.0-rc8
[1.0.0-rc7]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc6...v1.0.0-rc7
[1.0.0-rc6]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc5...v1.0.0-rc6
[1.0.0-rc5]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc4...v1.0.0-rc5
[1.0.0-rc4]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc3...v1.0.0-rc4
[1.0.0-rc3]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc2...v1.0.0-rc3
[1.0.0-rc2]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc1...v1.0.0-rc2
[1.0.0-rc1]: https://github.com/kuasha420/agyis-harness/compare/v1.0.0-rc0...v1.0.0-rc1
[1.0.0-rc0]: https://github.com/kuasha420/agyis-harness/commits/v1.0.0-rc0
