<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Antigravity Platform Compatibility & Drift Inventory (`v2.34.0`–`v2.40.0` / `agy 1.5.30`)

- **Document Identifier:** `REA-INV-ANTIGRAVITY-V2_34-2026-11-21`
- **Status:** Historical compatibility snapshot (`v2.34.0`–`v2.40.0` / `agy 1.5.30`); superseded on `v2.43+` / `agy v1.6.4` (see [`platform-surface-mapping.md`](../official-specs/platform-surface-mapping.md) for current platform targets).
- **Governing Standards:** ADR-014, ADR-028, Codex v2 (`PSL-INV-002`, `PSL-INV-007`, `PSL-RE-001`)
- **Purpose:** Canonical living inventory tracking breaking deltas and compatibility drift between `agyis-harness` (`v2.0.0-rc0` / `v2.0.0-rc1`, evolved from the `v1.0.0-rc13` / `agy 1.5.14` baseline) and the upgraded Google Antigravity platform stack (`v2.34.0` .. `v2.40.0` / `agy v1.5.30`).

---

## 1. Audited Platform Surface Baseline (`2026-11-21` -> `2026-12-12`)

| Surface | Package / Binary | Installed Version | SHA-256 Digest |
| :--- | :--- | :--- | :--- |
| **Antigravity Desktop Shell** | `antigravity` (`/opt/Antigravity/antigravity`) | `2.38.0-1` (Electron `44.9.1`; baseline `2.34.0-1`) | `3ba9114b7fbaafaf548f72c5d1bc86b7dc81098a85361784359c2c1199625bfc` |
| **Antigravity Desktop ASAR** | `/opt/Antigravity/resources/app.asar` | `2.38.0` | `2c503f76478789fdb3eb6d50fbcaa679ce3ad953fe7ac2c08a93d368981ef192` |
| **Jetski Language Server** | `/opt/Antigravity/resources/bin/language_server` | `2.38.0` bundle | `d1bd1a7b41e6e55a0680a2a4fd967307510a014046456b8ed0d6fe30ffed1607` |
| **Antigravity CLI** | `antigravity-cli` (`/usr/bin/agy`) | `1.5.25` (baseline `1.5.14`) | `f3eb9b40b736feb411c086e41f2bb314af91470c60d4fe1973125482f983e449` |
| **Antigravity IDE** | `antigravity-ide` (`/opt/antigravity-ide/bin/antigravity-ide`) | `2.8.0-1` | `5916fa84c6f436635ce1314573bfe860605258867590664c22efd476d353f9207` |
| **Cua Driver MCP** | `cua-driver` | `0.73.1` (`66`-tool MCP catalog; `21` read-only) | `16` built-in skills; `CUA_DRIVER_RS_ENABLE_WAYLAND=1` default on Linux Wayland; zero hook/tool regressions on `2.38.0-1` |

---

## 2. Recorded Discrepancies & Drift Entries (`DRIFT-P0` .. `DRIFT-P3`, 29 Verified Entries)

| Drift ID | Subsystem / Feature | Severity | Status | Impacted `agyis` Files | Verified Platform Evidence & Root Cause |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`DRIFT-P0-01`** | **Delivery `PluginInstaller` Host Mutation** | `P0` | Resolved in `v1.0.0-rc12` | `harness/delivery/installer.py`, `tests/delivery/test_delivery.py` | `PluginInstaller.__init__` defaulted `config_dir` to `~/.gemini/config`; `_enable_in_config()` mutated live `config.json` and `tests/delivery/test_delivery.py` unlinked live `~/.gemini/antigravity*` symlinks. |
| **`DRIFT-P0-02`** | **Hook Matchers & Uppercase Argument Keys** | `P0` | Resolved in `v1.0.0-rc13` | `hooks.json`, `harness/hooks/{anti_drift,completion_fence,anti_loop,command_safety}_hook.py` | Tool matchers omitted `write_file`, `read_file`, `swarm`, `run_workflow`, `mcp_.*` and extractors missed uppercase `Path`/`Content`/`Replacement`. |
| **`DRIFT-P0-03`** | **`PostToolUse` Verification Fence Schema** | `P0` | Resolved in `v1.0.0-rc13` | `harness/hooks/{runner,completion_fence_hook,fence_classifiers,fence_tasks}.py` | `runner.py` omitted `hookEventName`; `extract_exit_code` ignored `payload["error"]` and proto3 `result` lacking `exited with code <N>`. |
| **`DRIFT-P0-04`** | **Subagent Platform Tool Allowlist** | `P0` | Resolved in `v1.0.0-rc12` | `harness/subagents/{spec,validator}.py`, `harness/skills/agent-builder/SKILL.md` | `ANTIGRAVITY_PLATFORM_TOOLS` hardcoded 17 legacy tools and rejected `read_file`, `write_file`, `edit_file`, `swarm`, `run_workflow`, `finish`, etc. |
| **`DRIFT-P0-05`** | **`agyis clean --worktrees` & `--checkpoints`** | `P0` | Resolved in `v1.0.0-rc12` | `harness/commands/clean.py` | `--worktrees` forcefully deleted active dirty worktrees and missed UUID worktrees; `--checkpoints` scanned `.agents/artifacts/` instead of `.agents/artifacts/checkpoints/`. |
| **`DRIFT-P0-06`** (`AGY-DRIFT-001`) | **GUI CDP `DevToolsActivePort` Purged on Startup** | `P0` | Resolved in `v1.0.0-rc12` | `harness/commands/gui.py`, `harness/gui/{cdp,launcher,systemd}.py`, `harness/cli_parsers_ops.py` | `v2.34.0` `dist/main.js:372-376` deletes `DevToolsActivePort` without `--remote-debugging-port`. Added live PID detection + restart guidance and `agyis gui --install-launcher`. |
| **`DRIFT-P1-01`** | **Agent Definitions Tool Starvation (`agyis_*.md`, Superseded)** | `P1` | Resolved in `v1.0.0-rc12` (superseded `v1.2.1` / `#165`) | `harness/skills/specialist-roles/`, `harness/agents/` *(removed in `v1.2.1`)* | Historically resolved retired tool names in `agyis_*.md`; superseded by `0` shipped custom `.md` agents and `9` built-in role-pinned playbooks (`specialist-roles`, `role_pinning.py`, `drift_guards.py`). Upstream `#1890` was reverted historically (`2026-11-30`), and Agyis retains built-in role pinning as its architectural standard (`#165`). |
| **`DRIFT-P1-02`** | **Presence Locks, `conversation_summaries.db`, `/swarm` Lineage** | `P1` | Resolved in `v1.0.0-rc12` | `harness/utils/context.py`, `harness/trajectory/transcript_reader.py`, `harness/subagents/{context,liveness}.py`, `harness/commands/{checkpoint,cockpit}.py` | Blind to `presence/*.lock`, `conversation_summaries.db`, `swarm{action:"add"}`, and `post_message+swarm_wait`; `checkpoint status` leaked 43 unrelated sessions. |
| **`DRIFT-P1-03`** | **Protobuf `ModelUsageStats` & `TokenType` 8..10** | `P1` | Resolved in `v1.0.0-rc12` | `harness/trajectory/protobuf.py` | Swapped `output_tokens` (`fn=10`) / `thought_tokens` (`fn=9`) and dropped `TokenType` 8..10 (`WORKFLOWS`, `PLUGINS`, `FLOWS`). |
| **`DRIFT-P1-04`** | **SQLite `step_type` Shift & `harvest_conversations.py`** | `P1` | Resolved in `v1.0.0-rc12` | `harness/trajectory/{sqlite_reader,protobuf}.py`, `pipeline/harvest_conversations.py` | `132 GENERIC`, `101 SYSTEM_MESSAGE`, `fn=29 modified_tool_call`; `harvest_conversations.py` opened live DBs RW and misparsed `fn=18`. |
| **`DRIFT-P1-05`** | **Transcript Extraction & Rehydration `v2.34.0` Fields** | `P1` | Resolved in `v1.0.0-rc12` | `harness/telemetry/{extractor,db}.py`, `harness/subagents/rehydrate.py`, `pipeline/extract_transcripts.py` | Missed `Path`/`Target`/`Replacement`/`Content`/`model`, bypassed `transcript_full.jsonl`, and mispaired multi-tool steps. |
| **`DRIFT-P1-06`** | **`agy` CLI (`antigravity-cli`) App Data Dir** | `P1` | Resolved in `v1.0.0-rc12` | `harness/trajectory/sqlite_reader.py`, `harness/telemetry/db.py`, `pipeline/*` | `get_conversations_dir()` ignored `ANTIGRAVITY_APP_DATA_DIR` and `~/.gemini/antigravity-cli/`. |
| **`DRIFT-P1-07`** | **512k/1M Context Window Defaults** | `P1` | Resolved in `v1.0.0-rc12` | `harness/trajectory/health.py`, `harness/commands/checkpoint.py`, `harness/trajectory/compaction_checkpoint.py` | Defaulted Gemini 3.8/4 models to `256_000` when optional proto3 `max_context_tokens` was omitted. |
| **`DRIFT-P1-08`** | **`agyis-output-compactor` `overwriteResult` & `read_file`** | `P1` | Resolved in `v1.0.0-rc13` | `hooks.json`, `harness/hooks/{output_compactor_hook,runner}.py` | Emitted `{}` instead of `{"overwriteResult": compacted}` and omitted `read_file` from matcher. |
| **`DRIFT-P1-09`** | **3-Tier Coexistence & Duplicate `always_on` Rules** | `P1` | Resolved in `v1.0.0-rc12` | `harness/delivery/{copy_install,coexistence,constants,surfaces,installer}.py`, `harness/rules/*` | `copy_install.py` installed `GLOBAL_AGENTS.md` twice (`AGENTS.md` + `GLOBAL_AGENTS.md`); `coexistence.py` hardcoded `~/.gemini/antigravity/`. |
| **`DRIFT-P1-10`** | **`onboard --dry-run` Mutation & CLI Shadowing** | `P1` | Resolved in `v1.0.0-rc12` | `harness/commands/onboard.py`, `harness/delivery/{git_topology,surfaces}.py`, `harness/cli.py` | `onboard --dry-run` ran `gh repo fork`, step 12 wiped workspace skills, and `.agents/commands/*` shadowed built-in `agyis` commands. |
| **`DRIFT-P1-11`** (`AGY-DRIFT-002`, `003`) | **In-Situ HUD (`hud_rpc.js`, `hotkey.js`, `hud.js`) vs `v2.34.0`** | `P1` | Resolved in `v1.0.0-rc12` | `harness/gui/assets/{hud_rpc,hotkey,hud}.js`, `harness/gui/trajectory_hud.py`, `harness/commands/gui.py`, `harness/cli_parsers_ops.py` | Added `localStorage["agy_session_csrf_token"]` fallback, `trajectoryVerbosity: 3`, singular `executorMetadata`, `update.contextWindowUsage`, `cwm.maxContextTokens`, `TokenType 8-10`, `CortexStepType.GENERIC (132)`, `__agyis_hud_mount` + DOM reattach, `/c/<id1>+<id2>?focused=<id2>` parsing, and removed `?trajectoryDebugOpen=true` / Command Palette claims. |
| **`DRIFT-P1-12`** | **`agyis verify --scaffold` & `rea@6.9.0` Schema / False-Green** | `P1` | Resolved in `v1.0.0-rc12` | `harness/cleanroom/obligation.py`, `harness/commands/verify.py`, `harness/cli_parsers_core.py` | Aligned `ReviewedObligation` (18 strictObject fields) & `scaffold_obligation_ledger` (`providers: []` with `records: []`) with `rea@6.9.0`; `verify` now fails non-zero on missing ledger or REA timeout/error. |
| **`DRIFT-P1-13`** | **Linux ELF64/ELF32 Support in `agyis re` (`addr`, `xrefs`, `preanalyze`)** | `P1` | Resolved in `v1.0.0-rc12` | `harness/re/{address,xrefs,preanalyze,priming,scaffold}.py`, `harness/commands/re.py` | Added pure-stdlib ELF64/ELF32 section/VA/RVA/file-offset parser (`parse_elf_sections` / `parse_binary_sections`), ELF magic format detection, `objdump -T/-t` fallback, and extensionless executable priority. |
| **`DRIFT-P1-14`** | **`cockpit verify` Scoping & `find_active_plan` Env Vars** | `P1` | Resolved in `v1.0.0-rc12` | `harness/commands/cockpit.py`, `harness/utils/plan_parser.py` | `cockpit verify` accepted stale unscoped checkpoints; `find_active_plan` ignored `ANTIGRAVITY_CONVERSATION_ID` / `ANTIGRAVITY_APP_DATA_DIR`. |
| **`DRIFT-P2-01`** | **`sync.py` ADR-014 Exemption & `sessions.total_tokens_est`** | `P2` | Resolved in `v1.0.0-rc13` | `harness/commands/sync.py`, `harness/hooks/token_proximity_guard.py` | `sync.py` imported `pipeline/*`; `token_proximity_guard.py` queried nonexistent `sessions.total_tokens_est`. |
| **`DRIFT-P2-02`** | **`pre_invocation_hook.py` & `StopHookArgs.continuationActive`** | `P2` | Resolved in `v1.0.0-rc13` | `harness/hooks/{pre_invocation_hook,role_pinning,fence_state,completion_fence_hook}.py` | Emitted deprecated `ephemeralMessage`, hardcoded `~/.gemini/antigravity/brain`, and ignored `continuationActive`. |
| **`DRIFT-P2-03`** | **Agent Frontmatter, `/teamwork` Root & Skills Discovery** | `P2` | Resolved in `v1.0.0-rc12` | `harness/subagents/{spec,liveness,heartbeat,routing}.py`, `harness/skills/__init__.py`, `harness/commands/agents.py` | `permissions.*` drift, `/teamwork` hardcoded to `.agents/teamwork/`, `skills/__init__.py` missed builtin/global skills, `agents validate --json` ignored `--json`. |
| **`DRIFT-P2-04`** | **`agyis doctor --heal`, `harmonize`, & `ANTIGRAVITY_SSH_BIN`** | `P2` | Resolved in `v1.0.0-rc12` | `harness/runtime/{doctor,healing,hygiene_checks,tool_checks_rea}.py`, `harness/harmonize/workspace.py`, `harness/remote/runner.py` | `doctor` inflated `ok` count, `healing.py` no-oped on 5 categories, `harmonize` missed `_agents/`, `remote` ignored `ANTIGRAVITY_SSH_BIN`. |
| **`DRIFT-P2-05`** | **HUD `Escape` / `browserWcv` / `TrajectoryServer` / LS 401 / `rea_mcp.sock` / Docs** | `P2` | Resolved in `v1.0.0-rc12` | `harness/gui/assets/hotkey.js`, `harness/gui/{cdp,server}.py`, `harness/commands/gui.py`, `harness/re/daemon.py`, `docs/specs/*` | Deduplicated `Escape` handling, filtered `browserWcv` / `:40624` in `find_page_target`, propagated `brain_dir` & `parent_id` + `transcript_full.jsonl` mtime in `server.py`, verified JSON/Connect `Content-Type` on HTTP 400/401 LS probes, bound `rea_mcp.sock` in `daemon.py`. |
| **`DRIFT-P2-06`** | **`discovery.py` Non-Interactive Env & `pipeline/*` Drift** | `P2` | Resolved in `v1.0.0-rc12` | `harness/discovery.py`, `harness/utils/plan_parser.py`, `harness/commands/status.py`, `pipeline/*` | Checked `ANTIGRAVITY` instead of `ANTIGRAVITY_AGENT`, legacy `EXCLUDED_WORDS`, `256k` fallback, `ChatStartMetadata.start_step_index` mapping. |
| **`DRIFT-P3-01`** | **`plugin.json` `license`/`keywords` Fields** | `P3` | Resolved in `v1.0.0-rc12` | `plugin.json` | Included `license` and `keywords` fields silently discarded by Antigravity plugin loader. |
| **`DRIFT-P3-02`** | **`CSS.escape()`, `hud_header.js:109`, `patcher.py` 12.2, RE Test Isolation** | `P3` | Resolved in `v1.0.0-rc12` | `harness/gui/assets/{hud,hud_header}.js`, `harness/re/patcher.py`, `tests/re/test_re_toolchain.py` | Added `CSS.escape()` in `hud.js`, replaced undefined Tailwind classes in `hud_header.js:109`, distinguished `policy_native` in `patcher.py`, isolated `test_cmd_decompile_*` from repo `.dirtyroom/cache/stats.json`. |
| **`DRIFT-P3-03`** | **Historical Agent Sync Parity (Superseded `#126`)** | `P3` | Resolved in `v1.0.0-rc12` (superseded `v1.2.1`) | `harness/subagents/spec.py` | Historically fixed `sync_agent_definitions` copying only `*.md`; `.agents/agents/` was later retired (`0` shipped custom `.md` agents). |

---

## 3. Holistic Swarm Sweep Coverage Matrix

| Workstream Owner | Subsystem Scope | Audit Status |
| :--- | :--- | :--- |
| `audit-hooks` | `hooks.json`, `harness/hooks/*`, `harness/rules/*` vs. `v2.34.0` / `agy 1.5.14+` native tool names & hook schemas | Completed (`#12`, `#14`) |
| `audit-trajectory` | `harness/trajectory/*`, `harness/telemetry/*`, `pipeline/*`, `sync`, `audit`, `status`, `checkpoint` vs. live SQLite/protobuf/transcripts | Completed (`#9`, `#14`) |
| `audit-agents` | `harness/subagents/*`, `harness/agents/*`, `harness/skills/*`, `cockpit`, `router`, `subagents` vs. `v2.34.0` native tools, `/swarm`, builtin skills & slash commands | Completed (`#13`, `#14`) |
| `audit-surfaces` | `harness/delivery/*`, `harness/harmonize/*`, `harness/test_smells/*`, `harness/remote/*`, `harness/runtime/*`, `onboard`, `init`, `install`, `clean`, `ext` vs. `v2.34.0` / `agy 1.5.14+` / `antigravity-ide 2.8.0` | Completed (`#10`, `#14`) |
| `audit-gui-re` | `harness/gui/*`, `harness/re/*`, `harness/cleanroom/*`, `gui`, `re`, `verify` vs. `v2.34.0` `BaseWindow`/`WebContentsView`, HUD assets & `rea` tooling | Completed (`#11`, `#14`) — Remediated in Stream 5 |
| `verifier` | Independent empirical cross-check, test suite / AFF / `verify --spec` baseline, and consolidated severity-ranked triage | Completed (`#14`) |

---

## 4. Built-In Role-Pinned Dispatch Standard & Historical Upstream Context (`v1.2.1+` / `#165`)

| Tracking Reference | Historical Upstream Status & Context | Architectural Rationale | Harness Standard (`#165`) |
| :--- | :--- | :--- | :--- |
| **`antigravity-cli#1890`** (`2026-11-27`, **Reverted `2026-11-30T06:00:32Z`**) | Historically reported a custom-agent quota multiplier; `@yaoshengzhe` reverted `#1890` upstream on `2026-11-30T06:00:32Z`. **Resolved / Reverted Historically** — quota math is removed from `agyis-harness`. | Eliminating `.agents/agents/*.md` removes multi-tier sync drift, preserves `v2.34+`–`v2.38+` tool compatibility without frontmatter lock-in, and enables progressive-disclosure skill loading. | Ship `0` custom `.md` agents; retain all `9` specialist roles (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, `swarm_orchestrator`) in `harness/skills/specialist-roles/` + `agyis agents prompt <role>`, dispatched via built-in `self`/`research`/`run_workflow`/`/crosstalk` with deterministic `role_pinning.py` + `drift_guards.py` enforcement. |
| **`antigravity-cli#1886`, `#1876`, `#1660`** | Safety pre-check & safety monitor `HTTP 429 RESOURCE_EXHAUSTED` retry loops triggered by bloated always-on `GEMINI.md` rules. | Always-on rules risk `429` exhaustion and context bloat if inlining full role matrices. | Keep global rules compact (`<24,000 B`) and deliver specialist manuals via progressive-disclosure `SKILL.md` + `references/*.md` (`<12 KB` root index). |

---

## 5. Antigravity `v2.39.0` Compatibility Findings (Resolved in `v2.0.0-rc1`)

| Drift ID | Subsystem / Feature | Severity | Status | Impacted `agyis` Files | Verified Platform Evidence & Root Cause |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`DRIFT-P1-15`** | **Swarm `plan.json` `"tasks"` / `"threads"` Keys** | `P1` | Resolved in `v2.0.0-rc1` | `harness/hooks/fence_dispatch.py`, `tests/hooks/test_hooks_rc1_fixes.py` | `v2.39.0` `.system_generated/swarm/plan.json` emits `"tasks"` or `"threads"` entries alongside legacy `"workers"`/`"members"`; `_classify_dispatched_subagents()` now classifies `"tasks"`/`"threads"` as `"native"` dispatch. |
| **`DRIFT-P1-16`** | **Lazy MCP Tools & `image-generator` Built-In Subagent** | `P1` | Resolved in `v2.0.0-rc1` | `harness/subagents/tool_registry.py`, `tests/hooks/test_hooks_rc1_fixes.py` | `v2.39.0` separates lazy MCP discovery tools (`LAZY_MCP_TOOLS`: `call_mcp_tool`, `list_resources`, `read_resource`) from canonical frontmatter tools and expands `BUILTIN_SUBAGENT_TYPES` to `{"self", "research", "browser", "image-generator"}`. |
| **`DRIFT-P1-17`** | **IDE Surface Plan-Mode Lock Exemption (`client_surface='ide'`)** | `P1` | Resolved in `v2.0.0-rc1` | `harness/hooks/drift_guards.py`, `tests/hooks/test_hooks_rc1_fixes.py` | Antigravity IDE plan mode does not expose `exit_plan_mode`; `check_plan_mode_lock()` resolves `client_surface` (`payload`, `metadata`/`context`, `ANTIGRAVITY_CLIENT_SURFACE`, or artifact/transcript path) and skips plan-mode blocking when `client_surface == 'ide'` while retaining the lock for CLI (`client_surface == 'cli'`). |

---

## 6. Antigravity `v2.40.0` / `agy 1.5.30` Delta & Parity Matrix

| Area | Platform `v2.40.0` / `agy 1.5.30` Behavior | Harness Alignment & Invariants |
| :--- | :--- | :--- |
| **`ANTIGRAVITY_SOURCE_METADATA`** | Carries `conversationId`, `rootConversationId`, `stepIndex`, and nested `tool.toolCall.name` / `toolName`. | `parse_antigravity_source_metadata()` in `harness/utils/context.py` acts as SSOT across `context.py`, `role_state_store.py` (preserving `ambient_run_cmd`), `sqlite_reader.py` (CID-matched fallback), and `liveness.py` (direct `rootConversationId`). |
| **`PreToolUse` `overwrite` & Omitted `decision`** | `agy 1.5.30` supports `{"overwrite": ...}` without `"decision"` so native permission prompts remain intact on rewrites. | `_format_safety_response()` in `command_safety_hook.py` omits `"decision"` on `overwrite` when `AGYIS_STRICT_PERMISSION_PASSTHROUGH=1` while preserving `"decision": "allow"` by default. |
| **POSIX Env-Var Prefix Allowlist** | `agy 1.5.30` checks leading env-var prefixes against its safe allowlist; redundant `export PATH=...` can trigger extra prompts. | `inject_path_shims()` and `_inject_hermetic_python_path()` skip prepending `export PATH=...` when the target directory is already first on `os.environ["PATH"]`. |
| **Stop Context & `metadata.user_markdown`** | Stop payloads include `terminationReason` / `continuationActive`; high-signal hooks render `metadata.user_markdown`. | `runner.py` (`is_post_tool_use_context`) recognizes `terminationReason`/`continuationActive` as Stop; `pre_invocation_steps.py`, `compaction_advisory.py`, and `session_start_hook.py` emit compact `metadata.user_markdown` badges on high-signal advisories only. |
| **`swarm_pane`, `channels/`, & `swarm{action:"model"}`** | `swarm_pane` writes `.system_generated/swarm/plan.json` (`tasks`, `threads`, `channels`) and `.system_generated/swarm/channels/`; `swarm{action:"model"}` switches waiting worker models in-place. | `liveness.py` (`_extract_swarm_plan_tokens`) parses list/dict `plan.json` keys and `channels/`; skills prefer `swarm{action:"model"}` over `kill`+`add`. |
| **`native_swarm_sizing` vs `PSL-INV-006`** | Native swarm sizing guides worker fan-out, but coordinators must still obey `PSL-INV-006` Zero-Code-Thrash. | Coordinators never mutate product code directly (`drift_guards.py` + `coordinator.md` enforce delegation to `builder`). |
| **`run_workflow` `a.conversation_id`** | `run_workflow` agent handles expose `a.conversation_id` for direct subagent correlation and lineage tracking. | Documented in `cockpit-director` and `subagent-router` skills. |
| **Security & UI Flags** | `mcp_config.json` `0600` permissions; Desktop flags `hideFloatingComposer` and `toggle-aux-pane`. | Recorded for `doctor`/runtime parity; `harness/utils/conversation_api.py` provides pure-stdlib `ConversationService` transport for `crosstalk_db.py` and `checkpoint_summarizer.py`. |
