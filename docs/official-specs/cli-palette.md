<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Official Specification: Consolidated 34-Command CLI Palette

**Document**: Canonical CLI Subcommand Palette & Reference Guide  
**Project**: Agyis Harness for Google Antigravity™ (`agyis-harness`)  
**Publisher**: Purrfect Software Limited (PSL)  
**License**: Apache-2.0  
**Binary Entrypoint**: `agyis` / `python3 -m harness.cli`  
**Last Updated**: 2026-12-31 (`v2.3.0-dev0`)  

---

## 1. Executive Overview

The unified developer CLI (`agyis` or `python3 -m harness.cli`) registers **34 logical top-level subcommands** (`34` CLI subparsers) across `harness/commands/`, `harness/delivery/`, `harness/release/`, `harness/crosstalk/`, `harness/harmonize/`, `harness/subagents/`, `harness/remote/`, `harness/trajectory/`, `harness/test_smells/`, and `harness/telemetry/`. Per ADR-014 (Product vs. Project Bifurcation), core product CLI commands execute hermetically with zero mandatory third-party Python dependencies.

> [!NOTE]
> **CLI Nomenclature**: `agyis` is the canonical executable (`psl` was retired in `v2.0.0-rc0`). Run `agyis doctor --heal` to detect and clean up legacy `~/.local/bin/psl` shims or migrate `~/.config/psl` configuration.

```text
agyis [-h] [-v]
  ├── doctor        Audit host workstation runtimes, port collisions, RE toolchain, and auto-heal
  ├── hook          Run a lifecycle hook handler directly via fail-safe runner
  ├── test          Run hermetic test suites with diff-aware filtering & benchmark timing
  ├── audit         Run portable harness audit stages (aff, certify, sync-check, extract, fleet-tokens)
  ├── rules         Audit, deduplicate, and harmonize global & workspace agent rule files
  ├── skills        List, inspect, synchronize, and deduplicate modular product skills (31)
  ├── agents        Catalog 0 custom .md agents, render 9 built-in role prompts, validate legacy specs
  ├── subagents     List active subagents, liveness status, and live context health gauges
  ├── status        Print harness health, active hooks (5 blocks / 9 checks), horizon & telemetry
  ├── remote        Remote agentic execution, SSH multiplexing & cloud/mesh triage (ADR-027)
  ├── auth          Manage GitHub organization authentication for central hub sync
  ├── sync          Bi-directional telemetry sync and native background systemd daemon (ADR-030)
  ├── flags         Inspect and manage channel-gated runtime feature flags (global/workspace overrides)
  ├── init          Initialize workspace project with stack skills, tagged rules & cleanroom ledgers
  ├── harmonize     Harmonize legacy .agent/ directories and PSL-HARNESS rules into .agents/
  ├── onboard       Unified brownfield workspace onboarding with branch isolation, cache purge & PR delivery
  ├── install       Install Agyis harness globally as Google Antigravity plugin across surfaces
  ├── uninstall     Uninstall Agyis harness global plugin cleanly without collateral damage
  ├── upgrade       Self-upgrade Agyis harness from verified GitHub releases or clean dev checkouts
  ├── verify        Formally verify cleanroom specifications and REA reconstruction manifests (ADR-028)
  ├── gui           Run standalone localhost :40624 playback server or stdio MCP App (ADR-014)
  ├── release       Unified atomic SemVer bump (`bump`), parity verifier (`check`), `notes` & `changelog`
  ├── checkpoint    Carrier-grade pre-compaction state capture & session succession (ADR-031A, ADR-033)
  ├── cockpit       Cockpit Flight Director pairing dashboard & 12-workflow router (ADR-031A)
  ├── clean         Multi-branch workspace hygiene, worktree pruning & build artifact removal (ADR-031A, ADR-031B)
  ├── project       List or idempotently register workspaces in Antigravity desktop project registry
  ├── crosstalk     Discover Desktop/CLI threads, sanitize cross-project batons & render widgets
  ├── summarize     Ranged streaming checkpoint & step summarizer with adaptive Desktop/CLI UX
  ├── re            Cleanroom reverse engineering toolsuite & Ghidra acceleration (ADR-028, ADR-034)
  ├── automation    Manage disabled-by-default Antigravity sidecar.json cron automations
  ├── workflow      Render and validate run_workflow .py.tmpl orchestration templates (#91)
  ├── code          Fast indexed codebase symbol search & structural query engine
  ├── fleet         Multi-host Ring 3/4 Fleet Board orchestration & cross-host steering (/fleet)
  └── ext           Extensible workspace CLI command runner & scaffolding suite (ADR-034)
```

---

## 2. Detailed Subcommand Reference

### 1. `doctor`
* **Syntax**: `agyis doctor [--matrix <path>] [-w|--workspace <path>] [--config-dir <path>] [--cache] [--heal] [--json] [--rea] [--re] [--cua] [--computer-use] [--anti-synthetic] [--test-path <path>]`
* **Purpose**: Audits the host environment against the 3-tier runtime compatibility matrix ([matrix.json](../../harness/runtime/matrix.json)), `package.json` `engines`/`packageManager` constraints, and active `hooks.json` registration (`5` hook blocks / `9` verified hook member checks). **Core required**: Python >= 3.12 (system or hermetic `uv`-managed), `uv`, `git`. **Optional `matrix.json` tools**: `node`, `pnpm`, `gh`, `rg`, `fd`, `ssh`:
  - **Tier 1 (Languages/Packaging)**: Python >= 3.12 (`3.14` recommended via `uv`, PEP 701 f-strings; shim warnings downgrade to `[INFO]` when hermetic `uv` Python satisfies `min_version`), `uv` (core required), Node >= 20, `pnpm` (optional).
  - **Tier 2 (Core SWE CLI)**: `git >= 2.38` (core required); `gh >= 2.30`, `ripgrep >= 13.0`, `fd >= 8.7` (optional).
  - **Tier 3 (Remote Host)**: `ssh >= 8.9` (optional).
  - **Port Collision Probing**: Probes TCP port 5432 to identify foreign container collisions and recommends dynamic port re-binding.
* **Flags**:
  - `--matrix <path>`: Custom path to runtime matrix configuration (defaults to `harness/runtime/matrix.json`).
  - `-w`, `--workspace <path>`: Target workspace path to inspect for config/RE activation and `engines`/`packageManager` checks.
  - `--config-dir <path>`: Target configuration directory override (default: `~/.gemini/config` / `AGYIS_GEMINI_CONFIG_DIR`).
  - `--cache`: Run Turn-0 prefix & KV-cache hygiene audit (delegates to `prefix_audit`).
  - `--heal`: Executes safe zero-sudo user-space auto-healing via `uv` (provisions certified CPython `3.14`, minimum `>= 3.12`); keeps `agyis-sync.service` opt-in.
  - `--rea`: Audits Reverse Engineer Anything (`REA 6.9.0`, `255` MCP tools), MCP server registration, dynamic JDK 21+ discovery ladder, Ghidra 11.0+/12.2+ headless analyzer, and Hopper display socket contracts.
  - `--re`: Audits reverse engineering & dirtyroom forensic toolchain (`ghidra`, `objdump`, `tshark`, `ydotool`) and activates unified REA diagnostics.
  - `--cua` (alias: `--computer-use`): Audits optional Cua Driver (`cua-driver >= 0.35.2`) desktop QA integration, OS display/accessibility prerequisites (Wayland/X11/macOS/Windows), and 4-surface `mcp_config.json` registration (`--heal` registers missing surfaces).
  - `--anti-synthetic`: Audits test files for synthetic, tautological, and fake test smells.
  - `--test-path <path>`: Target directory or specific test file to audit (defaults to workspace test suites).
  - `--json`: Emits complete diagnostic audit report in structured JSON format.
* **Exit Codes**: `0` on clean environment or successful auto-heal; `1` if missing/outdated runtimes remain.

### 2. `hook`
* **Syntax**: `agyis hook <hook_name>`
* **Purpose**: Directly executes a lifecycle hook handler, reading the Antigravity protojson payload from `stdin` and emitting protojson on `stdout`.
* **Accepted Hook Names & Aliases**:
  - `command-safety` (alias: `safety`)
  - `anti-loop` (alias: `loop`)
  - `output-compactor` / `compactor`
  - `verification-fence` / `post-verification-fence` (aliases: `fence`, `stop-fence`, `stop`, `completion-fence`, `post-fence`)
  - `anti-drift` (aliases: `drift`, `anti_drift`)
  - `token-proximity` (aliases: `token-proximity-guard`, `token`, `token_proximity_guard`)
  - `pre-invocation` (aliases: `preinvocation`, `compaction-advisory`, `compaction_advisory`, `compaction`, `advisory`)
* **Behavior**: Delegates to `harness.hooks.runner.run_hook()`, providing fail-open deadlock protection (`{"decision": "allow"}`, `{}`, or `{"injectSteps": []}`).

### 3. `test`
* **Syntax**: `agyis test [-v] [-s <dir>] [--diff] [--branch <ref>] [--affected] [--pkg <name>] [--full] [--harmonize] [--dry-run] [--mutation] [--staged] [--working-tree] [--files <path>] [--max-mutants <N>] [--sample {stratified,none}] [--strict-cap] [--timeout <sec>] [--no-buffer] [--allow-no-tests] [--json]`
* **Purpose**: Executes diff-aware or full project test suites (`--full` macro sweep across **<!-- agyis:fact:live_modules -->328<!-- /agyis:fact -->** recursive `tests/<domain>/test_*.py` modules, **<!-- agyis:fact:live_tests -->4,127<!-- /agyis:fact -->** tests, while targeted component modules satisfy the `<1.0s` sub-second benchmark invariant), consults `.agyis/test_manifest.json` before `packageManager`/lockfile runner detection, rejects non-Python repos lacking executable runners (`no_executable_runner`, exit `1`) unless `--allow-no-tests` is passed, and clears verification fence flags on success.
* **Flags**:
  - `-v`, `--verbose`: Enables detailed individual test case reporting.
  - `-s`, `--start-dir <path>`: Directory containing test suites (defaults to `tests/`).
  - `--diff`: Runs immediate related tests for uncommitted working tree changes (Tier 1A micro-scope).
  - `--branch <ref>`: Compares against target branch base (e.g. `origin/main` or `main`).
  - `--affected`: Runs all tests affected by the modified diff graph (Tier 1B blast-radius).
  - `--pkg <name>`: Scopes test execution to package boundaries in monorepos.
  - `--full`: Runs unfiltered macro test sweep for final commit gates (Tier 2B).
  - `--harmonize`: Harmonizes test manifests before executing tests.
  - `--dry-run`: Previews test execution, harmonization, or `--mutation` candidate plans without modifying files or executing mutants.
  - `--mutation`: Runs diff-aware in-harness micro-mutation testing against modified code.
  - `--staged` (alias `--cached`): Scopes `--mutation` strictly to staged index changes (`git diff --cached`).
  - `--working-tree`: Forces full uncommitted working-tree diff (`git diff HEAD`) for `--mutation` even when staged changes exist.
  - `--files <path>`: Restricts `--mutation` to specific file paths (repeatable or comma-separated).
  - `--max-mutants <N>`: Maximum mutants executed per `--mutation` run (default `20`, clamped `>= 1`).
  - `--sample {stratified,none}`: Sampling strategy when `--mutation` candidate count exceeds `--max-mutants` (default `stratified`).
  - `--strict-cap`: Fails fast with exit `1` when `--mutation` candidates exceed `--max-mutants` (equivalent to `--sample none`).
  - `--timeout <sec>`: Explicit per-run timeout in seconds for `--mutation` baseline and mutant execution (default: auto-scale `3x` baseline duration, minimum `10s`, baseline `60s`; also configurable via `AGYIS_MUTATION_TIMEOUT`).
  - `--no-buffer`: Disables stdout/stderr buffering during test execution.
  - `--allow-no-tests`: Exits cleanly with status `0` when no executable test runner or zero discovered tests exist.
  - `--json`: Outputs test or mutation results in structured JSON format.
* **Side Effects**: Upon zero exit code, sweeps `$AGYIS_HARNESS_STATE_DIR/verification_state_*.json` (or lower-priority `$PLUGIN_DATA/state`), setting `code_dirty = False` and `block_count = 0` to unlock agent completion.

### 4. `audit`
* **Syntax**: `agyis audit [stage] [--include-site] [--tests] [--strict-no-baseline] [--update-baseline] [--db <path>] [--backfill] [--limit <N>] [--reset] [--days <N>] [--dry-run] [--repair] [--task-id <id>] [--verdict <verdict>] [--skip-tests] [-w|--workspace <path>] [--config-dir <path>] [--cid|--conversation-id <id>] [--db-dir <path>] [--app-data-dir <path>] [--target <path|cid>] [--backend {auto,litert,local_openai,gemini_api,heuristic}] [--model <model>] [--url <url>] [--heuristic-only] [--require-llm] [--json]`
* **Purpose**: Runs the **11** portable harness audit, verification, and local telemetry stages with zero coupling to `pipeline/` (`ADR-014`).
* **Stages (`11`)**:
  - `aff` *(default)* / `macro` / `fitness`: Evaluates automated architectural fitness, layer boundaries, externalized assets, and DAG acyclicity (`PSL-INV-008`; `--tests` adds AST/JS Mock Density Index & anti-synthetic metrics; `--strict-no-baseline` fails on all violations without grandfathering; `--update-baseline` initializes or shrink-ratchets `.agyis/aff_baseline.json`).
  - `certify` / `verdict`: Runs full suite + doctor audit to issue or inspect commit-bound out-of-band `audit_verdict.json` (Gate 2; supports `--task-id`, `--verdict`, `--skip-tests`, `-w|--workspace`).
  - `prune`: Prunes older telemetry arguments/records beyond `--days` (default `90`; `--dry-run` supported).
  - `db-integrity`: Audits SQLite telemetry DB integrity (`--db`, `--repair` supported).
  - `deduplicate`: Deduplicates redundant telemetry rows in SQLite (`--db`, `--dry-run`).
  - `sync-check`: Audits manifest versions, live discovered test/module counts, tool registry parity, surface inventory, and Gate 0 empirical baselines (`--include-site` also checks static `website/**/*.html` and `website/data/*` bundles).
  - `extract`: Ingests local `transcript.jsonl` transcripts into SQLite (`--db`, `--backfill`, `--limit <N>`, `--reset`).
  - `fleet-tokens`: Audits Fleet Token-ROI and prompt-cache efficiency across a conversation lineage tree (`--cid|--conversation-id <id>`, `--db-dir <path>`, `--app-data-dir <path>`).
  - `inventory`: Offline Turn-0 customization token inventory estimator (symlink-deduped `SKILL.md` frontmatter, `AGENTS.md` rules, and `mcp_config.json` servers & eager warnings) in human-readable or `--json` form (`v2.0.3+`).
  - `prefix`: Audits Turn-0 prefix & KV-cache hygiene (`--config-dir`, `--workspace`).
  - `score`: Scores a transcript JSONL or conversation ID via local/hosted Gemma or offline heuristic (`--target`, `--backend`, `--model`, `--url`, `--heuristic-only`, `--require-llm`).
* **Key Flags**: `--include-site`, `--tests`, `--strict-no-baseline`, `--update-baseline`, `--db <path>`, `--backfill`, `--limit <N>`, `--reset`, `--json`, `--days <N>`, `--dry-run`, `--repair`, `--task-id <id>`, `--verdict <verdict>`, `--skip-tests`, `-w|--workspace <path>`, `--config-dir <path>`, `--cid|--conversation-id <id>`, `--db-dir <path>`, `--app-data-dir <path>`, `--target`, `--backend`, `--model`, `--url`, `--heuristic-only`, `--require-llm`.

### 5. `skills`
* **Syntax**: `agyis skills [name] [--sync] [-g|--group <grp>] [-s|--stack <stk>] [--skills <list>] [--override] [-w|--workspace [path]] [--no-dedup] [--prune-duplicates] [--dry-run] [--config-dir <path>] [--json]`
* **Purpose**: Discovers, inspects, synchronizes, and deduplicates modular product skills globally or tailored to a project workspace.
* **Flags & Options**:
  - `name`: Specific skill identifier to inspect or synchronize (e.g. `agyis-stack-standards`, `media-ops`, `subagent-router`).
  - `--sync`: Synchronizes skills from `harness/skills/` to target `.agents/skills/`.
  - `-w`, `--workspace [path]`: Syncs to workspace (`.agents/skills`) instead of global/repo.
  - `--prune-duplicates`: Prunes redundant workspace skills that shadow global plugin skills (saving ~4,500 tokens/turn).
  - `--dry-run`: Simulates pruning duplicate skills without modifying disk.
  - `-s`, `--stack <stk>`: Tailors deployment to a specific stack preset (`python`, `typescript`, `rust`, `go`, `systems`, `shell`, `auto`). `--stack auto` detects stack from repository manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`).
  - `-g`, `--group <grp>`: Syncs a functional group preset (`stack`, `testing`, `runners`, `ops`, `workstation`, `workflow`, `ladder`, `resilience`, `continuity`, `pause-resume`, `re`, `cleanroom`).
  - `--skills <list>`: Comma-separated list of specific skill names to synchronize.
  - `--override`: Overwrites existing local skill files even if identical.
  - `--no-dedup`: Disables deduplication when syncing skills.
  - `--config-dir <path>`: Target configuration directory (default: `~/.gemini/config`).
  - `--json`: Emits complete skill catalog and metadata in JSON format.

### 6. `agents`
* **Syntax**: `agyis agents [name|action] [target_name] [--task <text>] [--scope-desc <text>] [--deliverables <text>] [--pure-readonly] [--wipe|--prune] [--dry-run] [--config-dir <path>] [-w|--workspace [path]] [--json] [--id <conv_id>] [--recent-hours <h>] [--brain-dir <path>] [-a|--archetype <arch>]`
* **Purpose**: Reports `0` shipped custom `.md` agents, renders `9` built-in role-pinned specialist prompts (`specialist-roles`), wipes stale custom `.md` artifacts (`--wipe`), and validates/rehydrates any legacy workspace agent definitions.
* **Sub-Actions**:
  - `agyis agents [--json]`: Lists the `9` built-in role playbooks (`0` shipped custom `.md` agents) and audits any stale custom `.md` artifacts across workspace, global config, and plugin caches.
  - `agyis agents prompt <role> [--task <text>] [--scope-desc <text>] [--deliverables <text>] [--pure-readonly] [--json]`: Prints the Turn-0 `[AGYIS-ROLE: <role>]` preamble and playbook reference for built-in `self` / `research` dispatch.
  - `agyis agents --wipe [--dry-run]` (or `agyis agents wipe` / `prune`): Non-destructively removes stale custom `.md` agent files and surface symlinks.
  - `agyis agents <name>`: Inspects a role playbook or legacy agent specification.
  - `agyis agents validate [target_name]`: Validates YAML frontmatter, `<=20` canonical `v2.34+` tool ceiling (`CANONICAL_PLATFORM_TOOLS`), and hanging-bug defenses (`PSL-INV-006`) on legacy workspace `.md` files.
  - `agyis agents rehydrate [target_name] [--id <conv_id>]`: Reconstructs agent conversation context from disk.
* **Key Flags**: `--task`, `--scope-desc`, `--deliverables`, `--pure-readonly`, `--wipe|--prune`, `--dry-run`, `--config-dir <path>`, `-a|--archetype {architect,auditor,builder,coordinator,custodian,investigator,planner,reviewer,swarm_orchestrator}`, `-w|--workspace [path]`, `--id`, `--recent-hours`, `--brain-dir`, `--json`.

### 7. `subagents`
* **Syntax**: `agyis subagents [--json] [--liveness] [--stale-threshold <sec>] [--dead-threshold <sec>] [-w|--workspace <path>] [--brain-dir <path>] [-a|--all] [--session|--conversation-id <id>]`
* **Purpose**: Renders live subagent status and heartbeat liveness tables, estimating step count, character volume, token consumption, and context health zone (`HEALTHY/REUSE`, `AMBER/COMPACT_SOON`, `RED_ALERT/HANDOFF_OR_COMPACT`) in microseconds without API token overhead.

### 8. `status`
* **Syntax**: `agyis status [--widget] [--surface {auto,desktop,cli}] [--artifact-dir <path>] [--write] [--json]`
* **Purpose**: Prints a unified system status dashboard (with `NO_COLOR=1` column alignment and Desktop `<agent-embed>` `status_board.html` / CLI plain-Unicode `--widget` output):
  - Repository & working tree status.
  - Active lifecycle hooks in `hooks.json` (including `SessionStart` descriptions).
  - Cognitive Attention Horizon Gauge & active plan boundaries.
  - Modular skills catalog count (`31`) & mirror synchronization status.
  - Specialist role playbooks (`specialist-roles`, `0` custom `.md` agents) & live active subagents health table.

### 9. `remote`
* **Syntax**: `agyis remote <subcommand> [args]`
* **Purpose**: Manages remote agentic execution over multiplexed SSH (ADR-027).
* **Subcommands**:
  - `exec <target> "<cmd>" [-p|--port <port>] [-l|--login-shell] [-t|--timeout <sec>]`: Executes command over OpenSSH ControlMaster socket; optional login shell wrapping (`bash -l -c`) for user toolchains.
  - `script <target> <file> [--stage] [-p|--port <port>] [-t|--timeout <sec>] [args...]`: Streams local script to remote target via stdin (zero disk footprint) or stages with trap cleanup.
  - `triage <target> [--profile all|ports|services|resources|logs] [--service <svc>] [-n|--lines <lines>] [-p|--port <port>] [-t|--timeout <sec>] [--json]`: Gathers compact (<2KB) health report across OS metrics.
  - `socket [status|cleanup]`: Lists or closes active OpenSSH ControlMaster multiplexing sockets in `~/.cache/agyis/ssh/`.

### 10. `auth`
* **Syntax**: `agyis auth <login|status|logout> [options]`
* **Purpose**: Manages GitHub organization credentials for centralized telemetry hub access.
* **Subcommands**:
  - `login [--token <tok>] [--gh] [-w|--workspace] [-e|--endpoint <url>] [--json]`: Authenticates user. `--gh` automatically lifts token from `gh auth token`.
  - `status [--json]`: Displays active authenticated user, GitHub organization, and endpoint URL.
  - `logout [--json]`: Clears credentials stored in `~/.config/agyis/credentials.json` (`0o600`).

### 11. `sync`
* **Syntax**: `agyis sync [options]`
* **Purpose**: Runs in **local-only mode out of the box** (no remote Hub required) and optionally synchronizes local telemetry database with a configured central gateway.
* **Modes & Flags**:
  - Default: Local-only harvest/sync (or bi-directional remote sync when a Hub endpoint is configured).
  - `--push`: Pushes local un-synced sessions in client-side batches (10 sessions / 2,500 steps) to prevent HTTP 413.
  - `--backfill`: Re-pushes all eligible local sessions regardless of `local_dirty`/`remote_synced_at` to heal hub metadata.
  - `--pull`: Pulls remote deltas; enforces anti-echo filtering (`origin_developer != requesting_user`).
  - `-r`, `--remote <url>`: Central telemetry hub endpoint URL; `--db <path>`: SQLite telemetry database path.
  - `--watch [--interval 5.0]`: Runs continuous background synchronization loop (`--interval` default `5.0`s).
  - `--pull-self` / `--pull-interval <sec>` (default `60.0`) / `--no-pull`: Controls periodic cross-device self-pull in watch mode and generated units.
  - `--systemd`: Emits systemd user service unit definition.
  - `--service {install,status,start,stop,restart,uninstall}`: Manages background sync daemon (Linux systemd `agyis-sync.service` or **macOS LaunchAgent `com.agyis.sync`** with headless `user/<uid>` fallback); `install` enables **and starts** immediately.
  - `-i|--interactive`, `--review`, `-l|--limit <N>`, `-s|--session-id <id>`, `--dry-run`, `--json`, `--all-developers|--all`, `--include-self`, `--developer <name>`, `--machine <id>`, `--batch-limit <N>`, `--since <timestamp>`.

### 12. `init`
* **Syntax**: `agyis init [path] [-s|--stack <stk>] [-r|--role <role>] [--subproject <path>] [--skills <list>] [--agents [list]] [--override] [--no-dedup] [--dry-run] [-y|--yes] [--json] [--rea]`
* **Purpose**: Initializes a project workspace with stack-tailored skills, tagged rules (`<!-- Added by AGYIS-HARNESS -->`), and optional subagents. Preserves existing domain rules in `AGENTS.md` and detects legacy `.agent/` configurations.
* **Flags & Options**:
  - `path`: Target workspace directory (defaults to current directory).
  - `-s`, `--stack`, `--lang <stk>`: Language runtime preset (`typescript`, `node`, `javascript`, `python`, `rust`, `go`, `systems`, `shell`, `audit`, `all`). Auto-detects if omitted.
  - `-r`, `--role <role>`: Architectural role preset (`backend`, `frontend`, `fullstack`, `cli`, `library`, `mobile`, `desktop_gui`, `media`, `audio`, `infra`, `re`, `cleanroom`, `none`).
  - `--subproject <path>`: Relative path to subproject within workspace for targeted detection.
  - `--skills <list>`: Comma-separated list of modular skills to install to `<ws>/.agents/skills/`.
  - `--agents [list]`: Opt-in legacy agent install into `<ws>/.agents/agents/` (omitted by default in favor of built-in role-pinned dispatch).
  - `--override`: Force overwrite existing files even if different.
  - `--no-dedup`: Disables content-hash deduplication.
  - `--dry-run`: Simulates workspace initialization without modifications.
  - `-y`, `--yes`: Non-interactive mode, applies defaults.
  - `--rea`: Initializes workspace with Reverse Engineer Anything (REA) support.
  - `--json`: Emits workspace initialization report in JSON.

### 13. `harmonize`
* **Syntax**: `agyis harmonize [path|test] [test_path] [--dry-run] [--apply] [-y|--yes] [--json] [--prune-legacy|--clean-agent-dir] [--backup|--no-backup] [--backup-dir <dir>] [--stack <stk>] [-r|--role <role>] [--subproject <path>] [--skills <list>]`
* **Purpose**: Harmonizes legacy `.agent/` directories and PSL-HARNESS tagged rules into the modern `.agents/` structure and AGYIS-HARNESS demarcation fences non-destructively, or runs test runner harmonization (`harmonize test`).
* **Sub-Commands, Flags & Options**:
  - `path`: Target workspace directory (defaults to `.`), or `test [test_path]` to audit and harmonize test manifests (`package.json`, `Cargo.toml`, `pyproject.toml`, `Makefile`) with diff-aware scripts.
  - `--dry-run`: Previews harmonization actions without modifying files.
  - `--apply` / `-y`, `--yes`: Applies harmonization mutations to disk (non-interactively with `-y`).
  - `--prune-legacy` (`--clean-agent-dir`), `--backup` / `--no-backup`, `--backup-dir` (`--archive-dir`): Archive and remove legacy `.agent/` directories into `<ws>/.agents/archive/`.
  - `--stack` (`--lang`), `-r|--role` (`backend`, `frontend`, `fullstack`, `cli`, `library`, `mobile`, `desktop_gui`, `media`, `audio`, `infra`, `re`, `cleanroom`), `--subproject`, `--skills`: Provision stack/role skills immediately following harmonization.
  - `--json`: Emits harmonization report in structured JSON format.

### 14. `onboard`
* **Syntax**: `agyis onboard [path] [flags]`
* **Purpose**: Turnkey brownfield workspace onboarding combining git topology probing (with `dry_run` branch truth), `engines`/`packageManager` preflight, `git ls-files`-safe build cache purging, 4-phase legacy `.agent/` archiving and pruning, slim Prettier-clean `AGENTS.md` injection (preserving custom headings), decoupled language & architectural role presets, single-source skill/rule deduplication (incl. standalone `<config_dir>/skills/`), non-mutating `.agyis/test_manifest.json` generation, strict native verification, optional `--ensure-project` desktop registration, and pull request creation.
* **Flags**:
  - `path`: Target workspace path (defaults to current directory).
  - `--lang`, `--stack`, `-s`: Language preset (`typescript`, `node`, `javascript`, `python`, `rust`, `go`, `systems`, `shell`, `auto`).
  - `--role`, `-r`: Architectural role preset (`backend`, `frontend`, `fullstack`, `cli`, `library`, `mobile`, `desktop_gui`, `media`, `audio`, `infra`, `re`, `cleanroom`, `none`).
  - `--skills`: Comma-separated list of explicit skills to provision (overrides preset inference).
  - `--subproject`: Scoped subproject relative path for monorepos (e.g. `services/billing`).
  - `--upstream-remote`: Explicit upstream canonical remote name (e.g. `upstream`, `canonical`, `<upstream-remote>`).
  - `--base-branch`: Explicit base branch to target (default: auto-detected default/active branch).
  - `--create-branch [name]`: Dedicated onboarding branch isolation (defaults to `chore/agyis-harness-onboarding`).
  - `--allow-dirty`: Proceed on a dirty tree by automatically exporting `.agents/artifacts/pre_onboard_safety.patch` (and `wip-safety-pre-onboard.patch` backward-compat alias).
  - `--purge-caches` / `--no-cache-purge`: Purge untracked build caches (`.next`, `.turbo`) while protecting `git ls-files`-tracked paths before verification (default: True).
  - `--prune-legacy` / `--no-prune`: Safely archive legacy `.agent/` to tar.gz and prune (default: True).
  - `--config-dir`: Optional custom configuration directory (overrides `AGYIS_GEMINI_CONFIG_DIR` / legacy `AGYIS_CONFIG_DIR` / `~/.gemini/config`).
  - `--ensure-project` / `--update-project`: Ensure/upgrade workspace registration in `<config_dir>/projects/*.json` (`gitFolder` + `defaultBranch`) for Antigravity desktop discovery.
  - `--diagnose` / `--report` / `--mre` / `--submit-issue` / `--widget` / `--refresh` / `--last-failure-trace` / `--visibility`: Collect onboarding diagnostics, build privacy-shielded reports (fail-closed `--visibility private|oss` scrubbing & `.dirtyroom/` hard block), refresh existing `.agents/` (`--refresh`), inspect `--last-failure-trace`, synthesize an MRE, file via `permissioned-github`, or render `onboard_preflight.html`.
  - `--pr`, `--open-pr`, `--create-pr`: Open GitHub Pull Request via `gh pr create` upon verified test pass.
  - `--verify` / `--no-verify`: Default `agyis onboard .` is non-rollback; pass `--verify` for strict clean-HEAD rollback on verification failure (automatically active with `--pr` unless `--no-verify` is specified).
  - `--commit`: Create an atomic git commit for onboarded files (automatically active with `--pr`).
  - `--dry-run`: Preview all onboarding operations without filesystem or git mutations (preserves true `current_branch` and exposes `planned_branch`).
  - `--json`: Output machine-readable structured JSON report.
  - `--rea`: Provision Reverse Engineer Anything config, ledgers, and `re-ops` skill.
  - `--remote-agent`: Configure repository for Ring 4 Antigravity Cloud Remote Agents (`.agents/environment.json` + cleanroom gate).
  - `--emit-4b-hooks`: With `--remote-agent`, also emit Surface 4B snake_case `.agents/hooks.json` for managed cloud sandboxes.
* **Exit Codes**: `0` on success; `1` on dirty tree without `--allow-dirty`, invalid git repository, verification failure, or missing path.

### 15. `install`
* **Syntax**: `agyis install [-g|--global] [--bin-dir <path>] [--copy|--symlink] [--source-dir <path>] [--wheel] [--no-restart] [--dry-run] [--all-surfaces] [--target <path>] [-w|--workspace [path]] [-s|--stack <stk>] [-r|--role <role>] [--subproject <path>] [--skills <list>] [--agents [list]] [--override] [--no-dedup] [--json] [--rea]`
* **Purpose**: Installs `agyis-harness` globally into Antigravity extension surfaces (`~/.gemini/config/plugins/agyis-harness/`) using non-destructive merges with `.pre-agyis.<ts>.bak` backups (preserving `0600` on `mcp_config.json`) and deploys standalone executable (`~/.local/bin/agyis`), OR initializes a project workspace when `-w`/`--workspace` is provided.
* **Flags**:
  - `-g`, `--global`: Installs standalone launcher script into user binary path (`~/.local/bin/agyis`, `0o755`).
  - `--bin-dir`: Custom binary directory for standalone CLI executable.
  - `--symlink`: Installs plugin via symlink (default in source checkouts; tracks development changes).
  - `--source-dir <path>`: Explicit `agyis-harness` source checkout path (used with `--symlink` when running from a packaged wheel).
  - `--copy`: Installs plugin via hermetic file copy, enforcing ADR-014 packaging filters.
  - `--wheel`: Builds and installs frozen release wheel via `uv build` (source checkout only; automatically falls back to `--copy` from packaged wheel installs).
  - `--no-restart`: Skips restarting the background GUI/sync service after installation.
  - `--dry-run`: Validates path safety guards and prints planned actions without mutating disk.
  - `--all-surfaces`: Synchronizes all auxiliary Antigravity surface configurations.
  - `--target`: Custom target installation directory.
  - `-w`, `--workspace [path]`: Routes to workspace initialization (`agyis init`), deploying stack skills and tagged rules.
  - `-s|--stack|--lang`, `-r|--role` (`backend`, `frontend`, `fullstack`, `cli`, `library`, `mobile`, `desktop_gui`, `media`, `audio`, `infra`, `re`, `cleanroom`, `none`), `--subproject`, `--skills`, `--agents`, `--override`, `--no-dedup`: Forwarded to workspace initialization engine.
  - `--rea`: Installs global plugins with Reverse Engineer Anything (REA) MCP wiring.
  - `--json`: Outputs result in JSON format.

### 16. `uninstall`
* **Syntax**: `agyis uninstall [--bin-dir <path>] [--dry-run] [--target <path>] [--json]`
* **Purpose**: Unlinks or removes installed plugin and standalone launcher script cleanly, enforcing path safety guards to guarantee `REPO_ROOT` is never touched.

### 17. `upgrade`
* **Syntax**: `agyis upgrade [--check] [--channel {auto,stable,rc,dev}] [--version <ver>] [--plugins] [--dry-run] [--no-restart] [--auto] [--rollback] [--service {install,status,start,stop,restart,uninstall}] [--json]`
* **Purpose**: Channel-aware self-upgrade from verified GitHub releases (`SHA256SUMS.txt` mandatory checksum verification, frozen wheel/tool upgrade) or clean editable dev checkout guard (`git pull --ff-only`; warns on branch/channel mismatch), with instant prior-version `--rollback` from persistent `~/.local/share/agyis/upgrade_history.json`, non-interactive `--auto` mode, optional cloned plugin audit/fast-forward (`--plugins`), daily background upgrade timer (`--service`: Linux systemd or macOS LaunchAgent `com.agyis.upgrade`), and Desktop reload reminder.
* **Flags**:
  - `--check`: Checks for available updates without installing wheels or pulling git repositories.
  - `--channel {auto,stable,rc,dev}`: Selects release channel (`auto` tracks pre-release vs GA from installed SemVer; default: `auto`).
  - `--version <ver>`: Targets an explicit release version or tag (e.g., `2.0.0` or `v2.0.0-rc1`).
  - `--plugins`: Also audits or fast-forward pulls clean git-cloned plugins under `~/.gemini/config/plugins/*`.
  - `--dry-run`: Previews planned upgrade actions without mutating disk.
  - `--no-restart`: Skips restarting `agyis-sync.service` after upgrading.
  - `--auto`: Non-interactive auto-upgrade mode (safely skips if an active session was touched `< 600s` ago or on a dirty dev checkout).
  - `--rollback`: Rolls back to the most recent prior known-good version or git ref recorded in `~/.local/share/agyis/upgrade_history.json`.
  - `--service {install,status,start,stop,restart,uninstall}`: Manages the opt-in daily background upgrade timer (Linux systemd `agyis-upgrade.timer` or macOS LaunchAgent `com.agyis.upgrade`).
  - `--json`: Outputs upgrade result in structured JSON format.
* **Exit Codes**: `0` on up-to-date, check pass, or verified upgrade; `1` on dirty dev checkout, checksum verification failure, or download/install error.

### 18. `verify`
* **Syntax**: `agyis verify [--spec] [--anti-synthetic] [--test-path <path>] [--scaffold] [-w|--workspace <path>] [--json]`
* **Purpose**: Cleanroom specification, anti-synthetic test audit, and reconstruction verification engine (ADR-028, Issue #88).
* **Flags**:
  - `--spec`: Verifies cleanroom specifications in `docs/specs/**`. Asserts zero executable code files exist inside specification directories and resets `spec_dirty = False` in the completion fence.
  - `--anti-synthetic`: Audits workspace test suites for anti-synthetic smells (`SM001`–`SM006`).
  - `--scaffold`: Scaffolds a typed `.agents/ledger/obligation_ledger.json` adhering to `REA 6.9.0` strictObject schema.
  - Without `--spec` / `--scaffold`: When `.agents/ledger/obligation_ledger.json` or `.agents/ledger/obligations.json` exists, delegates to `rea build-reconstruction-obligation-ledger` and `rea evaluate-reconstruction-coverage` (otherwise attempts `rea verify-reconstruction`), falling back to native validation of `.agents/ledger/{obligation_ledger.json,obligations.json,manifest.json}` and `docs/specs/**` when `rea` is unavailable.
  - `--workspace`, `-w`: Target workspace root path (default: current directory).
  - `--json`: Structured JSON verification output.
* **Exit Codes**: `0` on satisfied specifications/manifests; `1` if executable code exists in `docs/specs/` or if obligations remain unsatisfied.

### 19. `gui`
* **Syntax**: `agyis gui [--server] [--server-port <port>] [--mcp] [--brain-dir <path>] [--mcp-dev-html <path>] [--json] [-v]`
* **Purpose**: Serve the standalone localhost `:40624` **Trajectory Playback** HTTP server (default / `--server`) or run the zero-dependency Antigravity `v2.40.0+` (`v2.43.1` / `agy 1.6.4` certified) stdio MCP App HUD server (`--mcp`, `ui://agyis/hud.html`). Electron CDP DOM injection was removed in `v2.1.0`.
* **Flags**:
  - `--server` / `--server-port <port>`: Starts the standalone Trajectory Playback HTTP server (default behavior and default port `40624`).
  - `--mcp`: Runs the zero-dependency stdio MCP App server (`harness/gui/mcp_app.py`, `ui://agyis/hud.html`, `text/html;profile=mcp-app`) for Antigravity `v2.40.0+`. Controlled by runtime feature flag `interactive_cockpit_mcp` (graduated GA default-`ON` in `v2.1.0` across `stable`/`rc`/`dev`; opt out with `agyis flags disable interactive_cockpit_mcp`). Standalone localhost `agyis gui` playback server remains always ON.
  - `--brain-dir <path>` / `--mcp-dev-html <path>`: Override Antigravity brain directory or `mcp_app_hud.html` path during `--mcp` execution/development.
  - `-v`, `--verbose` / `--json`: Verbose diagnostics to stderr / structured JSON report.
* **Exit Codes**: `0` on clean exit; `1` if the server or MCP App encounters an unrecoverable error.

---

### 20. `rules`
* **Syntax**: `agyis rules [--dedup] [--lint] [--dry-run] [-w|--workspace <path>] [--config-dir <path>] [--json]`
* **Purpose**: Audits, deduplicates, and harmonizes agent rule files across global and workspace configurations (Phase 21).
* **Flags**:
  - `--lint`: Scans workspace skills, role playbooks, and legacy personas for verbatim rule repetition and outdated headers.
  - `--dedup`: Harmonizes duplicate rule declarations to eliminate redundant prompt context.
  - `--dry-run`, `-w|--workspace`, `--config-dir`, `--json`: Simulate without disk mutation, target specific workspace/config paths, or emit JSON output.

### 21. `release`
* **Syntax**: `agyis release [-w|--workspace <path>] [--json] {bump,check,notes,changelog} [args]`
* **Purpose**: Unified single-command SemVer release bump orchestrator, cross-surface parity verifier, conventional release notes generator, and Keep-a-Changelog manager (`harness/commands/release.py`, `harness/release/`).
* **Subcommands**:
  - `bump <version> [--dry-run|--apply] [--skip-og] [--skip-lock] [--skip-changelog] [--date <YYYY-MM-DD>] [--repo-url <url>] [-w|--workspace <path>] [--json]`: Plans (`--dry-run`, default) or atomically applies (`--apply`) a SemVer release bump across `pyproject.toml`, `harness/__init__.py`, `plugin.json`, `package.json`, `uv.lock`, `CHANGELOG.md`, `og-overlay.svg` / OG raster recomposition, website routes, and docs.
  - `check [--version <ver>] [--include-site] [-w|--workspace <path>] [--json]`: Verifies SemVer release parity across manifests, `uv.lock`, OG SVG, `CHANGELOG.md`, docs, and (with `--include-site`) all `website/**/*.html` routes.
  - `notes [--tag <tag>] [--base <ref>] [--rev <ref>] [-o|--output <file>] [--gh-release <tag>] [--title <title>] [--prerelease|--no-prerelease] [-w|--workspace <path>] [--repo-url <url>] [--json]`: Conventional commit parser and GitHub Release notes generator.
  - `changelog [--tag|--version <ver>] [--base <ref>] [--rev <ref>] [--date <YYYY-MM-DD>] [-f|--file <path>] [--write] [--backfill] [--style {canonical,keepachangelog}] [-w|--workspace <path>] [--repo-url <url>] [--json]`: Native Keep-a-Changelog generator and idempotent `CHANGELOG.md` manager.

### 22. `checkpoint`
* **Syntax**: `agyis checkpoint [--cid|--session-id <id>] [--note <text>] [--plan <path>] [--out <path>] [-w|--workspace <path>] [--role <role>] [--trigger-tokens <N>] [--max-age-mins <N>] [--json] [--brain-dir <path>] {status,prep,generate,create,verify,prune}`
* **Purpose**: Carrier-grade pre-compaction state capture, atomic CID-scoped `.wakeup_<cid>.json` wake-up envelopes, active plan synchronization, and session succession (ADR-031A, ADR-033, Issue `#162`).
* **Subcommands & Key Flags**:
  - `prep [--note <text>] [--cid <id>]`: Refreshes per-conversation `.agents/artifacts/checkpoints/<cid>.md` AND writes atomic `.wakeup_<cid>.json` (`preserve_active_subagents: true`, capturing git state, plan progress, optional `--note`, and active/stale/parked `live_subagents` with zero `/pause`) for one-shot restoration on post-compaction `PreInvocation` or `SessionStart`.
  - `status [--trigger-tokens <N>] [--cid <id>]`: Displays current checkpoint state, tokens, subagents, and git status.
  - `generate` (default action) / `create [--cid <id>]`: Generates `.agents/artifacts/checkpoints/<cid>.md` / `compaction_checkpoint_latest.md` from live workspace state (`--plan`, `--out`, `--role`, `--trigger-tokens`, `--brain-dir`).
  - `verify [--max-age-mins <N>] [--cid <id>]`: Asserts latest checkpoint exists and is within `--max-age-mins` (default `60`).
  - `prune [--retention|--keep <N>] [--dry-run]`: Retains top `N` historical checkpoints (default `5`) while preserving `compaction_checkpoint_latest.md`.

### 23. `cockpit`
* **Syntax**: `agyis cockpit [-w|--workspace <path>] [--json] {status,route,verify}`
* **Purpose**: Standardized Cockpit Flight Director pairing dashboard and operational air traffic control (ADR-031A).
* **Subcommands**:
  - `status`: Flight deck health overview, token consumption gauges, active subagent registry, and git status.
  - `route <A-L|alias> [--task-id <id>]`: Outputs structured dispatch briefing and `agyis_stage_transition_payload.json` template for the 12 canonical routing workflows.
  - `verify [--allow-dirty]`: Audits the active pairing session against the 5 flight director invariants.

### 24. `clean`
* **Syntax**: `agyis clean [--checkpoints] [--worktrees] [--branches] [--scratch] [--dist] [--caches] [--all] [--retention <N>] [--scratch-hours <H>] [-f|--force] [--dry-run] [-w|--workspace <path>] [--json]`
* **Purpose**: Multi-branch workspace hygiene, orphaned git worktree pruning, merged ephemeral branch cleanup, checkpoint retention, scratchpad expiry, build artifact removal, and build cache purging (ADR-031A, ADR-031B).
* **Flags**:
  - `--all`: Executes all standard cleanup actions (`checkpoints`, `worktrees`, `branches`, `scratch`; excludes `dist/` and `--caches` unless explicitly passed).
  - `--worktrees`, `--branches`, `--checkpoints`, `--scratch`, `--dist`, `--caches`: Individual cleanup scopes (`--caches` purges `.next/`, `.turbo/`, `node_modules/.cache/`).
  - `--retention <N>` / `--scratch-hours <H>`: Checkpoint retention count (default `5`) and scratchpad age threshold in hours (default `24.0`).
  - `-f`, `--force` / `--dry-run`, `-w|--workspace`, `--json`: Force removal of active worktrees/branches, preview mode, workspace root override, and JSON report.

### 25. `project`
* **Syntax**: `agyis project {list,ensure} [args]`
* **Purpose**: Inspects and idempotently registers Antigravity desktop workspace entries inside `<config_dir>/projects/*.json` (`harness/commands/project.py`, `harness/delivery/projects.py`), deduplicating normalized `file:///.../` folder URIs across both `gitFolder.folderUri` and bare `folderUri` entries.
* **Subcommands**:
  - `list [--config-dir <path>] [--json]`: Lists registered Antigravity projects (`name`, `id`, `kind`, `default_branch`, `folder_uris`).
  - `ensure [path] [--config-dir <path>] [--name <name>] [--branch <branch>] [--update] [--dry-run] [--json]`: Idempotently registers `path` (default: CWD) with canonical `gitFolder` schema unless already registered (`--update` upgrades legacy bare `folderUri` entries and refreshes `defaultBranch`).

### 26. `crosstalk`
* **Syntax**: `agyis crosstalk {list,search,status,inspect,widget,handoff,send,archive} [args]`
* **Purpose**: Native cross-conversation, cross-project, and horizontal context succession engine (`harness/commands/crosstalk.py`, `harness/crosstalk/crosstalk.py`, `harness/ux/`). Never exposes `delete` / `DeleteConversation`.
* **Subcommands**:
  - `list [-p|--project <p>] [--surface desktop|cli|ide|all] [-q|--query <q>] [--include-archived] [--include-children] [--limit N] [--config-dir <path>] [--json]`
  - `search [query] [-q|--query <q>] [-p|--project <p>] [--surface desktop|cli|ide|all] [--include-archived] [--include-children] [--limit N] [--config-dir <path>] [--json]`
  - `status [--session|--cid <cid>] [-w|--workspace <ws>] [--surface auto|desktop|cli] [--limit N] [--config-dir <path>] [--json]`
  - `inspect <conversation_id> [--steps|--tail N] [--strict] [--config-dir <path>] [--json]`
  - `widget [--kind|--mode preflight|constellation] [--payload <file|-|json>] [--surface auto|desktop|cli] [--title <t>] [--summary|--line <s>] [--from-project <p>] [--to-project <p>] [--artifact-dir <dir>] [--write] [--dry-run] [-w|--workspace <ws>] [--config-dir <path>] [--json]`
  - `handoff [--to <target>|--new] [-p|--project <p>] [--title <t>] [--summary <s>] [--task <t>] [--brief <text>] [--hops N] [--max-hops N] [--reset-custody|--reset-hop] [--source-visibility private|oss] [--target-visibility private|oss] [--role <role>] [--model <model>] [--group-id <id>] [--tags <csv>] [--checkpoint <path>] [--include-checkpoint] [--ensure-project] [--strict] [--dry-run|--send] [-w|--workspace <ws>] [--config-dir <path>] [--json]`
  - `send [<target> <message> | --to <cid> -m|--message <msg>] [--title <t>] [--hops N] [--max-hops N] [--source-visibility private|oss] [--target-visibility private|oss] [--transport auto|agentapi|ls_rpc] [--strict] [--dry-run] [-w|--workspace <ws>] [--config-dir <path>] [--json]`
  - `archive <conversation_id> [--unarchive] [--dry-run] [--json]`

### 27. `re`
* **Syntax**: `agyis re {status,init,patch-rea,pre-analyze,find,decompile,scan,pcap,disasm,xrefs,addr,cache,daemon,seed,prime,clean} [args]`
* **Purpose**: Cleanroom reverse engineering toolsuite (`16` subcommands including `scan`), Ghidra direct-mount acceleration, persistent MCP daemon bridge & query caching engine (ADR-028, ADR-034, `PSL-RE-001`, Issue #113, Issue #153).
* **Subcommands (`16`)**:
  - `status [--json]`: Reports status of dirtyroom scaffolding, symbol database, and REA patches.
  - `init [path] [--project <name>] [--json]`: Turnkey dirtyroom scaffolding (`.dirtyroom/{ghidra,symbols,logs,pcaps,cache/decompile}`).
  - `patch-rea [--apply|--revert|--check] [--json]`: Idempotently manages `rea-agents` acceleration patch and zero-copy direct mount for sub-2s decompilation on $>10\text{MB}$ binaries (`-noanalysis -readOnly`).
  - `pre-analyze <bin> [--project <name>] [--overwrite] [--json]` *(alias: `preanalyze`)*: Executes headless Ghidra pre-analysis and indexes symbols into SQLite.
  - `find <pattern> [--type all|func|str|rtti] [--limit <N>] [--json]`: Sub-millisecond symbol and string query from pre-analyzed SQLite database.
  - `decompile <procedure|address> [--binary <name>] [--no-cache] [--timeout <N>]`: Targeted procedure decompilation using pre-analyzed Ghidra project, warm daemon routing (when running), and deterministic query cache (<5ms cached, <0.8s via MCP); automatically resolves interior virtual addresses to entry procedures.
  - `scan [--bytes|--pattern <hex>|--disp <off>|--vtable <va|class>] [--binary <name>] [--section <sec>] [--func <name|va>] [--limit <N>] [--json]`: Bounded byte/pattern/displacement/vtable scan across binary sections or functions.
  - `pcap <file> [--limit <N>] [--filter <expr>]`: Inspects network packet captures.
  - `disasm <target> [--binary <name>] [--bytes <N>] [--limit <N>]`: Disassembles instructions at a virtual address or function name via native `objdump`.
  - `xrefs <target> [--type {all,code,data}] [--binary <name>] [--json]`: Dual-mode cross-reference scan (pre-analyzed SQLite cache + direct binary scanning across code CALL/JMP opcodes and data pointers).
  - `addr <address> [--binary <name>] [--json]`: Translates address between VA, RVA, File Offset, containing PE section, and correlates to symbols, strings, and RTTI classes.
  - `cache [status|clear] [--type all|decompile] [--dry-run] [--json]`: Inspects or clears decompiler query cache entries, disk usage, and hit rate metrics.
  - `daemon [status|start|stop] [--foreground] [--json]`: Manages persistent REA MCP bridge supervisor daemon to warm up language providers and eliminate cold JVM startups.
  - `seed [--pcap <file>] [--binary <name>] [--limit <N>] [--json]`: Ingests packet capture frames into SQLite `packets` table and links them to binary runs.
  - `prime [--top <N>] [--file <path>] [--binary <name>] [--timeout <N>] [--dry-run] [--json]`: Pre-warms decompiler query cache on priority functions to guarantee sub-millisecond retrieval.
  - `clean [--locks] [--logs] [--vacuum] [--force] [--dry-run] [--json]`: Safe hygiene and space reclamation; removes orphan Ghidra locks, prunes old logs, and vacuums SQLite database.

### 28. `ext`
* **Syntax**: `agyis ext {list,run,init} [args]`
* **Purpose**: Extensible workspace CLI command runner and management suite (ADR-034).
* **Subcommands**:
  - `list [-w|--workspace <path>] [--json]`: Lists discovered custom commands in `.agents/commands/` and `.agents/commands.json`.
  - `run <name> [-w|--workspace <path>] [args...]`: Executes a workspace extension command with runtime injection.
  - `init <name> [--type {py,sh}] [-w|--workspace <path>]`: Scaffolds a new workspace extension template.

### 29. `summarize`
* **Syntax**: `agyis summarize [conversation_id] [--cid|--conversation-id <id>] [--range <start..end>] [--checkpoint <all|latest|N>] [--format {summary,timeline,brief}] [--max-chars <N>] [--surface {auto,desktop,cli}] [--widget] [--artifact-dir <dir>] [--write] [--redact] [--strict] [--tokens] [-w|--workspace <path>] [--config-dir <path>] [--db-dir <path>] [--brain-dir <path>] [--json]`
* **Purpose**: Ranged streaming checkpoint and step summarizer (`/summarize`, `harness/commands/summarize.py`, `harness/trajectory/checkpoint_summarizer.py`) reading SQLite (`?mode=ro`), `.pb`, or `transcript.jsonl` with selective `transcript_full.jsonl` hydration, optional secret/path redaction, Fleet Token-ROI & prompt-cache auditing (`--tokens`), and Desktop `<agent-embed>` vs CLI adaptive output.

### 30. `flags`
* **Syntax**: `agyis flags [--json] [-w|--workspace <path>] [--channel {auto,stable,rc,dev}] {list,status,enable,disable,reset} [args]`
* **Purpose**: Runtime feature flag registry and scope-isolated override controller (`harness/commands/flags.py`, `harness/runtime/feature_flags.py`) enforcing deterministic precedence (`AGYIS_FEATURE_<UPPER_NAME>` > `AGYIS_FEATURES` > workspace `.agyis/config.json` > global `~/.config/agyis/config.json` > channel default `stable`/`rc`/`dev`) across the **5** GA feature flags (`watchtower_v2`, `interactive_cockpit_mcp`, `swarm_task_graphs`, `cron_policy_automation`, `fleet_board_v1`).
* **Subcommands**:
  - `list`: Lists all registered feature flags, effective state, precedence source, stage, channel default, and owner issue (also default action when omitted).
  - `status [flag]`: Displays effective evaluation for a single flag or all flags plus doctor audit warnings (`unknown_flags` / `invalid_values`).
  - `enable <flag> [--scope {global,workspace}]` / `disable <flag> [--scope {global,workspace}]` / `reset <flag> [--scope {global,workspace}]`: Atomically persists or removes a single-scope override in `config.json["features"]` while preserving all unrelated keys without cross-scope merging.

### 31. `automation`
* **Syntax**: `agyis automation {list,scaffold,validate}`
* **Purpose**: Manages disabled-by-default Antigravity `sidecar.json` cron automations.
* **Subcommands**:
  - `list`: Lists built-in automation templates.
  - `scaffold`: Scaffolds `sidecar.json` **DISABLED** (never auto-enables).
  - `validate`: Validates `sidecar.json` schema and permission grants.

### 32. `workflow`
* **Syntax**: `agyis workflow {list,render,status,validate-manifest}`
* **Purpose**: Renders and validates `run_workflow` `.py.tmpl` orchestration templates and `.agents/teamwork/manifest.json` barrier DAGs.
* **Subcommands**:
  - `list`: Lists built-in workflow templates.
  - `render`: Renders a `.py.tmpl` workflow script.
  - `status`: Inspects `.agents/teamwork/manifest.json` barrier status.
  - `validate-manifest`: Validates task DAG and disjoint ownership in `manifest.json`.

### 33. `code`
* **Syntax**: `agyis code [-w|--workspace <path>] [--db <path>] [--json] {outline,symbol,slice,patch,refs,impacted,lsp-diag,rebuild}`
* **Purpose**: Fast indexed codebase intelligence backed by lazy `.agyis/code_index.db`.
* **Subcommands**:
  - `outline`: Prints hierarchical symbol outline with `[Lstart-Lend]` spans.
  - `symbol`: Searches symbols via ranked exact/prefix/FTS5 lookup.
  - `slice`: Reads compact line-numbered slice with optional 4-char `--hashes`.
  - `patch`: Applies hash-anchored atomic edit via temp-file + `os.replace()`.
  - `refs`: Searches symbol references via `rg --json` with pure-Python fallback.
  - `impacted`: Maps changed files through imports + `test_map` to affected modules & tests.
  - `lsp-diag`: Opportunistic stdlib JSON-RPC stdio LSP diagnostic probe.
  - `rebuild`: Rebuilds lazy `.agyis/code_index.db` from scratch.

### 34. `fleet`
* **Syntax**: `agyis fleet {init,status,exec,dispatch,fanout,wait,handoff,send,threads,swarms,quota,sync-git,keepawake,recover,route,offload,harvest,sidecar,cloud-status,start,add,post,read,board-status,plan,land,kill,close,model,suspend,revive,wait-event,onboard,node} [args]`
* **Purpose**: Standalone local ControlMaster SSH Fleet Engine, multi-host Fleet Board (`board.db`), and dual-surface Ring 4 Cloud Remote Agent orchestrator (Linux, macOS Apple Silicon, and Windows 11, **zero `knot-mesh` dependency**).
* **Key Subcommands**:
  - **Node Onboarding & Management**: `onboard` (auto-probes local anchor, discovers SSH/Tailscale peers, fail-open LAN mDNS/Bonjour + SSH diagnostics), `node {discover,add,list,remove,enable,disable,refresh}`, `init` (scaffolds `0600` `~/.config/agyis/fleet.json`).
  - **Fleet Board & Lifecycle**: `start`, `add`, `post`, `read`, `board-status`, `plan`, `land`, `kill`, `close`, `model`, `suspend`, `revive`, `wait-event`.
  - **Execution & Cross-Host Steering**: `status`, `exec`, `dispatch`, `fanout`, `wait`, `handoff`, `send`, `threads`, `swarms`, `quota`, `sync-git`, `keepawake`, `recover`, `route`, `offload`, `harvest`, `sidecar`, `cloud-status`.

---

## 3. Verification & Compliance
To verify the CLI palette programmatically:

```bash
# Verify all 35 logical subcommands (35 CLI subparsers) are registered:
agyis --help
# or: python3 -m harness.cli --help

# Verify individual subcommand help dispatch:
for cmd in doctor hook test audit rules skills agents subagents status remote auth sync flags init harmonize onboard install uninstall upgrade verify gui release checkpoint cockpit clean project crosstalk summarize automation workflow re ext code fleet regent; do
    agyis "$cmd" --help > /dev/null
done
```
