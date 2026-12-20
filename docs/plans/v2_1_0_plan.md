<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness `v2.1.0` "Regent" Implementation Plan

**Status**: Completed (`v2.1.0` "Regent" — 2026-12-21, Waves 0–7 shipped)  
**Target Platform**: Antigravity Desktop `v2.42.0` (`v2.34+` compat) · `agy v1.6.1` · `IDE v2.10.0` · `REA v6.9.0` · CPython `>=3.12` (`3.14` via `uv`)  
**Parent Roadmap**: [`../../roadmap.md`](../../roadmap.md) · **ADRs**: [`../adr/README.md`](../adr/README.md) · **CLI Spec**: [`../official-specs/cli-palette.md`](../official-specs/cli-palette.md)

> **Empirical Model Routing (`cc5e97c2`)**: Pin **`Gemini Helium Medium`** as the primary quota-efficiency workhorse across `v2.1.0` build waves. Skip **`Gemini 4 Carbon`** entirely (undisclosed `3x` Antigravity surcharge — `4x` Neon / `8x` Helium) and rely on **`Gemini 4 Neon (High / XHigh)`** for hard architectural, debugging, and verification problems. Track Paid Pro **`3P`** usage against the shared `$2.50/$5.00` pool.

---

## Wave Sequencing Overview (Waves 0–7 Completed)

```mermaid
flowchart LR
    W0["Wave 0: Dedup & v2.42 Fixes (Done)"] --> W1["Wave 1: CDP Removal & Renames (Done)"]
    W1 --> W2["Wave 2: Lossless MCP Pruner & REA Autopilot (Done)"]
    W2 --> W3["Wave 3: RE Overlay & <=1.5KB Hydration (Done)"]
    W3 --> W4["Wave 4: Tier-1 RE Accel & Vault (Done)"]
    W4 --> W5["Wave 5: Policy, PostInvocation, #91/#133/#134 (Done)"]
    W5 --> W6["Wave 6: Regent Cockpit #132, Watchtower v2 & Theme (Done)"]
    W6 --> W7["Wave 7: Crimson Site, /regent/ & v2.1.0 Cut (Done)"]
```

All **Waves 0–7** landed cleanly on `feat/v2.1-regent` with hermetic contract tests, migration notes, `agyis audit aff --strict-no-baseline --tests` (`100.0/100`), `agy plugin validate . --strict --json` (`findings: []`, `themes: 2`), and **`3,222` passing tests** across **`208` modules**. Cross-node mesh / `opencode_audit_v2_ingestor` and `#135` / `ADR-029` were withdrawn/removed in `v2.1.0`.

---

## Wave 1 — Breaking Contract Cleanups & CDP Removal (Completed)

Ship breaking filename/path renames and legacy Electron CDP removal together at the `v2.1.0` minor boundary so operators migrate once. (Legacy `harness/gui/cdp.py` was removed in `380e23e`, preserving Watchtower `:40624` and the stdio MCP App.)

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

## Wave 2 — Observatory, Cockpit & Onboarding Graduation (Completed)

Graduated proven `v2.0.x` RC capabilities to stable defaults (plus Wave 2–4 MCP pruner, RE overlay, and Tier-1 RE acceleration).

### 2.1 Issue `#174` — Wave 2 Portfolio Onboarding Rollout
- Run `agyis onboard` across target portfolio repositories (keeping `agyis-labs/*` repos strictly untouched per ADR-014 watchlist boundary).
- Verify each onboarded workspace passes `agyis doctor`, `agyis rules --lint`, and `agyis skills --prune-duplicates --dry-run` with zero shadow duplicates.
- **Done Gate**: Zero uncommitted drift across target repos, onboarding summary table recorded, and no legacy `.agents/agents/*.md` files recreated.

### 2.2 Issue `#132` — Watchtower v2 Observatory & Interactive Cockpit App Controls (Completed)
- Built Watchtower v2 views and interactive **Crimson Regent Cockpit** controls atop the stdio MCP App HUD ([`harness/gui/mcp_app.py`](../../harness/gui/mcp_app.py), `ui://agyis/hud.html` + `ui://agyis/card.html`) and hardened read-only HTTP `:40624` Watchtower v2 (`harness/gui/watchtower_data.py`).
- **Feature-Flag Graduation (Completed)**:
  - `interactive_cockpit_mcp`: Promoted to `stage="ga"`, default `ON` on `stable`/`rc`/`dev`.
  - `watchtower_v2`: Promoted to `stage="ga"`, default `ON` on `stable`/`rc`/`dev` with `Sec-Fetch-Site`/Referer CSRF guard, CSP, and `405` on mutations.

---

## Wave 3 — Multi-Agent Task Graphs & Local Scoring (Completed in Wave 5)

Extended single-host orchestration into structured `run_workflow` task graphs, dual-role local LLM scoring, and bounded policy automation.

### 3.1 Issue `#91` — Teamwork Task Graphs & `run_workflow` Library (Completed)
- Shipped `run_workflow` `.py.tmpl` template library, atomic barrier ledger, and `agyis workflow` CLI (`swarm_task_graphs` graduated).
- **Done Gate**: Hermetic graph-scheduler tests (`<1.0s`) green.

### 3.2 Issue `#133` — Dual-Role Local-LLM (`Gemma 4 26B`) Scorer (Completed)
- Implemented Dual-Role Local-LLM (`Gemma 4 26B` localhost OpenAI-compatible HTTP client + `agyis audit score` / `agyis re summarize` + `pipeline/` `LiteRTAgentConfig` scorer).
- Cross-node mesh / fleet sync and the `opencode_audit_v2_ingestor` stub flag were removed in `v2.1.0` (superseded by native `/swarm` and single-hub `agyis sync`).
- **Done Gate**: Hermetic local-LLM client & scorer contract tests (`<1.0s`) with zero `harness/ -> pipeline/` imports (`ADR-014`).

### 3.3 Issue `#134` — Automation Cron Templates, `PostInvocation` Hook & TOML Policy (Completed)
- Shipped disabled-by-default Antigravity `sidecar.json` cron templates + `agyis automation` CLI, bounded active `PostInvocation` hook (`5` `hooks.json` blocks, 2-attempt anti-deadlock valve), and stdlib `tomllib` `.agyis/policy.toml` loader (`cron_policy_automation` graduated).
- **Done Gate**: Hermetic policy-parser and anti-loop tests passing under `<1.0s`.

### 3.4 Issue `#135` / `ADR-029` — Spatial Terminal Multiplexing & Swarm Council
- **Status**: `Withdrawn` in `v2.1.0` (superseded by Antigravity native `/swarm` & `#91` `run_workflow` library). See [`../adr/README.md`](../adr/README.md).
- Historical scope: Confluence-mode spatial terminal multiplexing and out-of-band GitHub Discussions coordination (`swarm-council`).

---

## Explicitly Blocked Upstream

- **Issue `#166` (`NO-GO` — `blocked-upstream`)**: Empirical custom `.md` agent definition check remains blocked upstream. Agyis continues shipping **`0` custom `.md` agents** and **`9` skill-backed role-pinned playbooks** (`specialist-roles`). Do not schedule implementation work for `#166` until upstream unblocks the contract.

---

## Release & Graduation Verification Gates (`v2.1.0` — Passed)

Verified on `v2.1.0` "Regent" release cut:
1. `./agyis audit aff --strict-no-baseline --tests` -> `100.0/100` (`304` Py / `17` JS, `0` baseline entries, acyclic DAG, zero `harness/ -> pipeline/` imports).
2. `./agyis verify --anti-synthetic` -> `0` hard rejections, `0` warnings.
3. `./agyis verify --spec` & `./agyis rules --lint` -> exit `0`, `0` echoes.
4. `agy plugin validate . --strict --json` -> exit `0`, `findings: []`, `hooks: 5`, `themes: 2`.
5. `./agyis audit sync-check --include-site` & `./agyis release check --include-site` -> exit `0`.
6. `./agyis test` -> full hermetic suite exit `0` (**`3,222`** tests across **`208`** modules, `<1.0s` per unit module).
