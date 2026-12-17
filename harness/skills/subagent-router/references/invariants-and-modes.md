<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Subagent Router State Machine Invariants, Cache-TTL & Mode Reference

Deep governance reference companion for `subagent-router` covering Dual-Sovereignty rationale, Custodian 4-Pillar rejection protocol, Cache-TTL Delta Re-Review routing, 4-way native boundaries, and `v2.40.0` swarm alignment.

## 1. Dual-Sovereignty Rationale
- **Cognition** governs reasoning, falsifiable RCA hypotheses, surgical implementation, and dual-auditor certification.
- **Harness** enforces deterministic write blocks for read-only roles, terminal command safety, output compaction (`<2KB`), and completion fence gates.
- Keeps child delegates lean (well below the `~70%`/`~90%` compaction runway and `80`-step soft checkpoint horizon), isolates authors from reviewers, preserves state in markdown artifacts, and prevents anchoring bias.

## 2. Detailed State-Machine Rejections & Custodian 4-Pillar Gate
- **Anti-Bypass Formula**: `Auditor FAIL -> Builder (Remedy) -> Reviewer (The Hammer Re-Review) -> Custodian (Commit Gate) -> Auditor (QA)`. Never bypass Hammer or Custodian under test-failure pressure.
- **Zero Coordinator Remediation**: `[AGYIS-ROLE: coordinator]` never mutates product code; route all defect ledgers back to `[AGYIS-ROLE: builder]`.
- **Custodian 4-Pillar Architectural & Git Commit Gate**:
  1. **Pillar 4.1 (DRY Audit)**: Sweep repo via `rg`/`git` to prevent duplicate helpers/constants.
  2. **Pillar 4.2 (Architectural Fitness)**: Run `agyis audit aff` to enforce ADR-014 boundaries, DAG acyclicity, decoupled assets, and bounded state caches.
  3. **Pillar 4.3 (Asset Decoupling)**: Confirm HTML/CSS/JS/SQL assets reside under `assets/` and packaging manifests.
  4. **Pillar 4.4 (Porcelain Atomic Staging)**: Inspect `git status --porcelain`, stage plan-declared targets only (never blind `git add .`, zero scratch/telemetry debris), and commit on `HEAD` so Auditor verifies a clean committed revision.
- **Architectural Rejection Loop**: `Custodian REJECT -> Builder (Remediation) -> Reviewer (Hammer Re-Review) -> Custodian (Re-Audit)` — zero bypass to Auditor.

## 3. Cache-TTL Delta Re-Review & Pre-Orchestration Slimming (`#171`, `#162`)
- Reuse warm `[AGYIS-ROLE: reviewer]` via `send_message` when idle `< 4 min` (before `240s–300s` KV cache TTL cliff) or recovering mid-sweep (`93.7%–99.1%` prompt-cache hit rate).
- When prior reviewer context `> 150k` tokens and idle `>= 4–5 min` (`>= 240s`), spawn a fresh delta-only `[AGYIS-ROLE: reviewer]` (`~55k` tokens) seeded with the prior defect checklist and `git diff -U3`.
- Avoid mid-session model toggles inside an active subagent (`53.1%` of cold `cache=0` events stem from mid-session model toggles).
- When root context `> 120k` before launching a multi-stage ladder, dispatch an upfront `builder` while root `< 65k` or run `/compact` / `/crosstalk` first; audit with `agyis audit fleet-tokens` / `agyis summarize --tokens`.

## 4. 4-Way Native Routing Boundary & `v2.40.0` Alignment
- **`invoke_subagent`**: Vertical child specialist inside the current session (`TypeName="research"` or `TypeName="self"` + `[AGYIS-ROLE: <role>]`, `Workspace: "share"` or `"inherit"`).
- **`/swarm` (`swarm` / `run_workflow`)**: Multi-worker DAG + blackboard (`type_name="self"`); switch a `waiting` worker's model with `swarm{action:"model", name:"...", model:"..."}` instead of `kill` + `add`; `run_workflow` handles expose `a.conversation_id`; `agyis subagents --liveness` inspects `.system_generated/swarm/plan.json` and `channels/`.
- **`conversations`**: Native Desktop read-only thread lookup.
- **`/crosstalk` (`agyis crosstalk`)**: Top-level peer discovery across Desktop + CLI, horizontal succession (`handoff --new`), cross-project sanitized batons (`handoff --to <repo>`), and mid-flight steering (`send`).
- **Reactive Wakeup Invariant**: Never poll `agyis subagents --liveness`, `manage_task(Action='status')`, or `swarm(action='status')` in loops; inspect strictly on reactive wakeup, before reporting milestone progress, or on scheduled timer completion. Intervene if a delegate enters `STALE` (`>300s`) or `DEAD` (`>1800s`) without a pause gate.
