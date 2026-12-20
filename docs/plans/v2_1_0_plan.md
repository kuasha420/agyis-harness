<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness `v2.1.0` Implementation Plan

**Status**: Proposed (`v2.0.3` baseline -> `v2.1.0` Horizon 3)  
**Target Platform**: Antigravity Desktop `v2.42.0` (`v2.34+` compat) · `agy v1.6.1` · `IDE v2.10.0` · `REA v6.9.0` · CPython `>=3.12` (`3.14` via `uv`)  
**Parent Roadmap**: [`../../roadmap.md`](../../roadmap.md) · **ADRs**: [`../adr/README.md`](../adr/README.md) · **CLI Spec**: [`../official-specs/cli-palette.md`](../official-specs/cli-palette.md)

> **Empirical Model Routing (`cc5e97c2`)**: Pin **`Gemini Helium Medium`** as the primary quota-efficiency workhorse across `v2.1.0` build waves. Skip **`Gemini 4 Carbon`** entirely (undisclosed `3x` Antigravity surcharge — `4x` Neon / `8x` Helium) and rely on **`Gemini 4 Neon (High / XHigh)`** for hard architectural, debugging, and verification problems. Track Paid Pro **`3P`** usage against the shared `$2.50/$5.00` pool.

---

## Wave Sequencing Overview

```mermaid
flowchart LR
    W1["Wave 1: Breaking Contract Cleanups (P2-W-6, SSH ControlPath)"] --> W2["Wave 2: Observatory, Cockpit & Onboarding (#174, #132)"]
    W2 --> W3["Wave 3: Task Graphs & Cross-Node Mesh (#91, #133, #134, #135)"]
```

Each wave lands with its own hermetic contract tests, migration note, and clean `agyis audit aff --strict-no-baseline --tests` (`100.0/100`) pass before advancing.

---

## Wave 1 — Breaking Contract Cleanups

Ship breaking filename/path renames together at the `v2.1.0` minor boundary so operators migrate once.

### 1.1 `P2-W-6`: Rename `psl_stage_transition_payload.json`
Replace the legacy `psl_` stage-transition payload filename with `agyis_stage_transition_payload.json` (or finalize removal where `audit_verdict.json` supersedes it).

- **Exact Files**:
  - Runtime & CLI: [`harness/cli_parsers_ops_ext.py`](../../harness/cli_parsers_ops_ext.py), [`harness/commands/cockpit.py`](../../harness/commands/cockpit.py), [`harness/delivery/constants.py`](../../harness/delivery/constants.py), [`harness/delivery/git_hygiene.py`](../../harness/delivery/git_hygiene.py), [`harness/hooks/fence_dispatch.py`](../../harness/hooks/fence_dispatch.py), [`harness/subagents/routing.py`](../../harness/subagents/routing.py), [`harness/subagents/truth.py`](../../harness/subagents/truth.py)
  - Skills & Docs: [`harness/skills/cockpit-director/SKILL.md`](../../harness/skills/cockpit-director/SKILL.md), [`harness/skills/cockpit-director/references/flight-control-diagrams.md`](../../harness/skills/cockpit-director/references/flight-control-diagrams.md), [`harness/skills/specialist-roles/references/coordinator.md`](../../harness/skills/specialist-roles/references/coordinator.md), [`harness/skills/specialist-roles/references/planner.md`](../../harness/skills/specialist-roles/references/planner.md), [`harness/skills/subagent-router/SKILL.md`](../../harness/skills/subagent-router/SKILL.md), [`docs/official-specs/cli-palette.md`](../official-specs/cli-palette.md), [`docs/official-specs/cockpit-director.md`](../official-specs/cockpit-director.md)
  - Site: [`website/cognitive/cognitive.js`](../../website/cognitive/cognitive.js)
  - Tests: [`tests/crosstalk/test_crosstalk_hooks.py`](../../tests/crosstalk/test_crosstalk_hooks.py), [`tests/delivery/test_skills.py`](../../tests/delivery/test_skills.py), [`tests/hooks/test_completion_fence_hook.py`](../../tests/hooks/test_completion_fence_hook.py), [`tests/hooks/test_hooks_brand_and_reports.py`](../../tests/hooks/test_hooks_brand_and_reports.py), [`tests/hooks/test_horizon_and_subagent_truth.py`](../../tests/hooks/test_horizon_and_subagent_truth.py), [`tests/subagents/test_cockpit_director.py`](../../tests/subagents/test_cockpit_director.py), [`tests/subagents/test_persona_truth.py`](../../tests/subagents/test_persona_truth.py), [`tests/subagents/test_subagents_liveness.py`](../../tests/subagents/test_subagents_liveness.py)
- **Migration Note**: Keep a read-only fallback warning in `harness/subagents/truth.py` for one release cycle (`v2.1.0` reads legacy name with deprecation stderr notice; `v2.2.0` drops fallback), and document the rename in `CHANGELOG.md`.

### 1.2 Coordinated SSH `ControlPath` Rename (`~/.cache/psl/ssh/cm_%C` -> `~/.cache/agyis/ssh/cm_%C`)
Move OpenSSH ControlMaster sockets from the legacy PSL namespace to `~/.cache/agyis/ssh/cm_%C` (`0700`, `<108B` path limit).

- **Exact Files**:
  - Runtime: [`harness/remote/safety.py`](../../harness/remote/safety.py), [`harness/remote/runner.py`](../../harness/remote/runner.py)
  - Skills: [`harness/skills/agyis-stack-shell/SKILL.md`](../../harness/skills/agyis-stack-shell/SKILL.md), [`harness/skills/agyis-stack-shell/references/remote-and-checklist.md`](../../harness/skills/agyis-stack-shell/references/remote-and-checklist.md), [`harness/skills/remote-ops/SKILL.md`](../../harness/skills/remote-ops/SKILL.md)
  - Tests: [`tests/hooks/test_command_safety.py`](../../tests/hooks/test_command_safety.py)
- **Migration Note**: Existing idle sockets under `~/.cache/psl/ssh/` expire naturally via `ControlPersist=10m`. `agyis doctor --heal` should report and optionally clean stale `~/.cache/psl/ssh/` directories; no live session termination required.

---

## Wave 2 — Observatory, Cockpit & Onboarding Graduation

Graduate proven `v2.0.x` RC capabilities to stable defaults and expand portfolio adoption.

### 2.1 Issue `#174` — Wave 2 Portfolio Onboarding Rollout
- Run `agyis onboard` across target portfolio repositories (keeping `agyis-labs/*` repos strictly untouched per ADR-014 watchlist boundary).
- Verify each onboarded workspace passes `agyis doctor`, `agyis rules --lint`, and `agyis skills --prune-duplicates --dry-run` with zero shadow duplicates.
- **Done Gate**: Zero uncommitted drift across target repos, onboarding summary table recorded, and no legacy `.agents/agents/*.md` files recreated.

### 2.2 Issue `#132` — Watchtower v2 Observatory & Interactive Cockpit App Controls
- Build Watchtower v2 views and interactive Cockpit App controls atop the existing stdio MCP App HUD ([`harness/gui/mcp_app.py`](../../harness/gui/mcp_app.py), `ui://agyis/hud.html`).
- **Feature-Flag Graduation Gates**:
  - `interactive_cockpit_mcp`: Promote from RC/dev-only (`OFF` on `stable` in `v2.0.x`) to `ON` on `stable` once multi-hour Antigravity `v2.42.0` session stability, pagination bounds, and error-recovery tests pass.
  - `watchtower_v2`: Keep gated `OFF` on `stable` until read-only observatory polling, CSRF/origin isolation (`:40624`), and `<1.0s` hermetic unit/contract coverage are green.

---

## Wave 3 — Multi-Agent Task Graphs & Cross-Node Mesh

Extend single-host orchestration into structured task graphs, cross-node telemetry, and scheduled policy automation.

### 3.1 Issue `#91` — Teamwork Task Graphs & Boost Tournament Adapter
- Build structured task-graph scheduling and boost tournament dispatch atop Antigravity `swarm_pane` (`plan.json` / `channels`).
- **Feature Flag**: Gate behind `swarm_task_graphs` (`OFF` by default until DAG validation, cycle rejection, and partial-failure rollback tests pass).
- **Done Gate**: Hermetic graph-scheduler tests (`<1.0s`) + zero orphan worker leaves on abort.

### 3.2 Issue `#133` — Cross-Node Swarm Board, Mesh Telemetry Sync & Gemma 4 `26B` Local Scorer
- Extend remote worker telemetry routing and multi-node SQLite sync across SSH fleets (`worker-a`, `worker-b`, `worker-c`), paired with optional Gemma 4 `26B` local scoring.
- **Ecosystem Synergy (`ADR-014` compliant)**:
  - Opt-in **`pipeline/`** `audit.v2` JSONL ingestor for `agyis-labs/opencode-connector` (zero `harness/` imports from `pipeline/`).
  - Evaluate `agyis-labs/opencode-zero` failover routing once upstream matures.
- **Feature Flag**: Gate ingestor behind `opencode_audit_v2_ingestor` (`OFF` by default on `stable`).
- **Done Gate**: `agyis sync` and `agyis remote triage` verified across fleet nodes; malformed JSONL lines quarantined without aborting ingest.

### 3.3 Issue `#134` — Automation Cron Templates, `PostInvocation` `force_continue` & TOML Policy
- Add reusable cron templates, opt-in `PostInvocation` `force_continue` policy hooks, and declarative TOML policy definitions.
- **Feature Flag**: Gate behind `cron_policy_automation` (`OFF` by default until bounded retry caps and anti-deadlock valves mirror `Stop` hook 2-block limits).
- **Done Gate**: Hermetic policy-parser and anti-loop tests passing under `<1.0s`.

### 3.4 Issue `#135` / `ADR-029` — Spatial Terminal Multiplexing & Swarm Council
- **Status**: `Deferred` until ADR status is promoted from `Deferred` to `Accepted` in [`../adr/README.md`](../adr/README.md).
- Scope: Confluence-mode spatial terminal multiplexing and out-of-band GitHub Discussions coordination (`swarm-council`).
- **Entry Gate**: Approved ADR revision + hermetic router/swarm mock-free contract tests.

---

## Explicitly Blocked Upstream

- **Issue `#166` (`NO-GO` — `blocked-upstream`)**: Empirical custom `.md` agent definition check remains blocked upstream. Agyis continues shipping **`0` custom `.md` agents** and **`9` skill-backed role-pinned playbooks** (`specialist-roles`). Do not schedule implementation work for `#166` until upstream unblocks the contract.

---

## Release & Graduation Verification Gates (`v2.1.0`)

Before flipping any Wave 2/3 flag to `ON` on `stable` or cutting `v2.1.0`:
1. `./agyis audit aff --strict-no-baseline --tests` -> `100.0/100` (`0` baseline entries, acyclic DAG, zero `harness/ -> pipeline/` imports).
2. `./agyis verify --anti-synthetic` -> `0` hard rejections, `0` warnings.
3. `./agyis verify --spec` & `./agyis rules --lint` -> exit `0`, `0` echoes.
4. `./agyis audit sync-check --include-site` & `./agyis release check --include-site` -> exit `0`.
5. `./agyis test` -> full hermetic suite exit `0` (`<1.0s` per unit module).
