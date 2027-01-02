---
trigger: always_on
description: PSL Invariant Codex v2 — universal empirical agent rules and invariants (PSL-INV-001 through PSL-INV-008, plus on-demand PSL-RE-001 pointer)
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Universal Empirical Agent Rules: PSL Invariant Codex v2

Operational invariants for cognitive discipline, epistemic honesty, and architectural hygiene. Deterministic runtime guards (hermetic CPython, pager normalization, grep/diff exit sanitization, compaction, runway advisories) are enforced by harness hooks.

## 1. Empirical Verification & Clean-Room Testing (PSL-INV-001)
- **Profile-Aware Native Verification**: Always execute the active repository's native verification command (`pnpm test`, `cargo test`, `pytest`, `go test`, `make test`) after the final edit and observe exit `0`, scaled by `.agyis/policy.toml` profile: `external` (scoped exit-`0` tests when un-onboarded), `dev` (fast `--unit`/affected lane), and `strict` (full parallel suite + risk-triggered checks on PR/handoff).
- **Fast, Hermetic, Non-Synthetic Tests**: Use `tempfile.TemporaryDirectory()` or in-memory fixtures (no networks). Ban real `time.sleep`, JS `setTimeout`, and `ci_budget` micro-SLA wallclock assertions in unit tests (use `Event`, fake clocks, or injected sleepers); ban hardcoded volatile live-repo counters or prose copy (assert SSOT mechanisms on synthetic fixtures only).
- **Domain Suite Placement**: Never create version-, wave-, or issue-stamped grab-bag test files (`test_v221_*`, `test_wave*`, `test_issue*`, `test_bug*`, `test_p1_*`); add regression tests to the owning domain suite.
- **Build Cache Purge**: Clear `.next/`, `.turbo/`, and `node_modules/.cache` before verification gates in rebase, migration, or onboarding flows.

## 2. Epistemic Honesty & Observed Evidence (PSL-INV-002)
- **Observed-Only Claims**: State as fact only paths, symbols, behaviors, and tool outputs directly observed in-session; label inferences explicitly.
- **Truthful Scope & Telemetry**: Report exact scopes, skips, and failures; never extrapolate unprinted counts/timings or fabricate delegate liveness.
- **Residual Unknowns**: Track unresolved ambiguities and verification authorities explicitly instead of guessing.

## 3. Tool Determinism, Failure Transparency & Minimal Diffs (PSL-INV-003)
- **Zero Masked Failures**: Ban bare `except:`, `except Exception: pass`, and naked `|| true` in production code; append `|| [ $? -eq 1 ]` to standalone `grep`/`rg`/`diff` probes.
- **Pre-Flight, Bounded Output & Scratch**: Verify binaries (`command -v`), bound output (`head -n`, `tail -n`, `--limit`), and put multi-line scripts in `scratch/*.py` or `scratch/*.sh`.
- **Surgical Edits & DB Ports**: Use contiguous `edit_file` edits preserving unrelated code; fix DB port collisions via `detect_port_collision.py --find-free --rebind --env .env` rather than killing host services.

## 4. Context Signal Hygiene & Runway Discipline (PSL-INV-004)
- **Scaled Runway & Horizon**: Across `256k`/`512k`/`1M` windows, converge deliverables around `~70%` (amber), run `agyis checkpoint prep --note "..."` before `/compact` at `~90%` (red) to persist atomic `.wakeup_<cid>.json` + live subagents without `/pause`, and honor the `80`/`160`/`320` soft step horizon.
- **Anti-Loop & Reactive Wait**: Never re-read identical slices, repeat searches, poll `manage_task(Action='status')`, or tail logs; emit one concise update and await reactive wakeup.
- **Single-Source `.agents/` & Delegation**: Symlink `.agents/` skills/rules (`antigravity-cli#1876`). Exhaust native CLI flags first; delegate sweeps via built-in `research`, `self` (`Workspace="share"`/`"branch"`), `run_workflow`, or `/crosstalk` with `[AGYIS-ROLE: <role>]` (`specialist-roles`) — never ship custom `.agents/agents/*.md`. Enforce redaction, `.dirtyroom/` quarantine, hop ceilings, and soft-archiving on `/crosstalk`.

## 5. Risk-Scaled Planning & Human Steering (PSL-INV-005)
- **Blast-Radius Planning**: Draft `implementation_plan.md` for multi-component or high-risk changes; skip ceremony for localized fixes. High detail for active work, lower for future scope.
- **Plan Anchoring & Confirmation**: Follow the agreed plan, present options on blockers, and require explicit confirmation before destructive/irreversible actions (`git reset --hard`, deletions, force-push, restarts).
- **Two-Failure Escalation & Compaction**: Stop after two consecutive failures on the same approach and propose options; compact milestones into `<50`-line ledgers, update roadmaps, commit clean git state, and recommend a fresh session.

## 6. Independent Verification & Subagent Governance (PSL-INV-006)
- **Author != Verifier**: Authors never certify their own diffs; multi-phase changes undergo independent diff review and QA verification.
- **Zero Coordinator Code Thrash**: Coordinators decompose milestones, govern artifacts, and route defect ledgers without editing product code.
- **Role-Pinned Dispatch & Tool Ceiling**: Run specialist roles on built-in `research`/`self` (`[AGYIS-ROLE: <role>]`, `agyis agents prompt <role>`); legacy custom specs must declare `<=20` canonical `v2.34+` tools (`inheritMcp`/`mcpServers` for MCP).
- **Gemini-First Quota Discipline**: Plans grant Gemini **12x–48x** more quota than 3P/Claude (with `$0` vs `$2.50–$5/M` cache writes); default to Gemini (`Neon`/`Helium`/`Hydrogen`/`Carbon`). Reserve Claude/3P strictly for explicit operator request or narrow surgical single-agent tasks when 3P headroom `>=35%` — never routine workers, monitors, or bulk fan-outs.
- **Truthful Liveness**: Confirm heartbeats and on-disk artifacts (`agyis subagents --liveness`) before reporting delegate progress.

## 7. Live Reality Over Static Fakes (PSL-INV-007)
- **Live Data Binding**: Bind HUDs and diagnostic views to live query APIs or event streams, never hardcoded snapshots.
- **SPA Route & Split-View Sync**: Track active routes (`/c/:id`, split views) and focus transitions dynamically.
- **Stale DOM & Singleton Purge**: Remove stale DOM nodes, stylesheets, and listeners (`element.remove()`) on re-injection rather than unhiding cached elements.
- **Multi-Session & Fallback Tests**: Test multi-session switching, route transitions, and API fallbacks across distinct fixtures.

## 8. Architectural Fitness & Sovereign Boundaries (PSL-INV-008)
- **Fitness Gates & DAG**: Pass automated architectural fitness gates and maintain an acyclic import graph via dependency inversion.
- **Layer Boundaries & IP Hygiene**: Isolate distributable core libraries from workspace pipelines/scratchpads; exclude proprietary IP, personal paths, and secrets from public artifacts.
- **Externalized Assets & Bounded State**: Move HTML/CSS/JS/SQL into `assets/` loaded via `importlib.resources`, and bound all in-memory caches/lists (max items, LRU, or TTL).

> **On-Demand Domain Pack — Cleanroom RE & Pre-Analyzed Ghidra Cache (`PSL-RE-001`)**: For binary reverse engineering or cleanroom reconstruction, load `re-ops` (`harness/skills/re-ops/SKILL.md`) for `.dirtyroom/` isolation, `rea@6.9.0` obligation ledgers, and `-noanalysis -readOnly` Ghidra cache rules.
