---
name: specialist-roles
description: Nine built-in role-pinned specialist playbooks using [AGYIS-ROLE: <role>] Turn-0 markers on self, research, and run_workflow.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.0
metadata:
  author: "Purrfect Software Limited"
  version: "2.0.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Specialist Roles: Built-In Role-Pinned Delegation Playbooks

Agyis Harness ships **0 custom `.md` agent definitions** and instead runs all **9** specialist engineering roles via built-in agents (`self`, `research`, `browser`, `image-generator`), `run_workflow`, and `/crosstalk` with Turn-0 `[AGYIS-ROLE: <role>]` pinning.

> [!NOTE]
> **Why Built-In Role-Pinned Dispatch Is Standard**:
> Replacing `.agents/agents/*.md` and plugin `agents/*.md` definitions with progressive-disclosure skill playbooks + Turn-0 `[AGYIS-ROLE: <role>]` markers (enforced deterministically by `role_pinning.py` and `drift_guards.py`) eliminates `.agents/agents/*.md` sync drift, preserves `v2.34+`–`v2.38+` tool compatibility, and avoids loading full-persona bloat into every context.

## Table of Contents
1. [Built-In Role-Pinned Dispatch Matrix](#1-built-in-role-pinned-dispatch-matrix)
2. [Deterministic Runtime Role Pinning and Guards](#2-deterministic-runtime-role-pinning-and-guards)
3. [The 9 Progressive-Disclosure Role Playbooks](#3-the-9-progressive-disclosure-role-playbooks)
4. [Turn-0 Prompt Template Contract](#4-turn-0-prompt-template-contract)
5. [Tiered Native UX and Surface Adaptation](#5-tiered-native-ux-and-surface-adaptation)

---

## 1. Built-In Role-Pinned Dispatch Matrix

Select the lightest built-in primitive that satisfies the task's tool needs:

| Primitive | Built-In `TypeName` / Transport | Role Pinning Marker | Best Used For |
| :--- | :--- | :--- | :--- |
| **Pure Read-Only Research** | `invoke_subagent(TypeName="research", ...)` | `[AGYIS-ROLE: planner]` or `[AGYIS-ROLE: investigator]` | Codebase surveys, doc lookups, Workflow G parallel exploration tracks (no shell or file writes needed) |
| **Tool-Enabled Specialist** | `invoke_subagent(TypeName="self", Workspace="share"\|"branch"\|"inherit", ...)` | `[AGYIS-ROLE: <role>]` | Any role needing `run_command` or edits (`builder`, `reviewer`, `auditor`, `custodian`, `investigator` with scratch, `planner` with `agyis audit aff`, `architect`, `coordinator`) |
| **Multi-Worker Orchestration** | `run_workflow` (`type_name="self"`) / `/swarm` | `[AGYIS-ROLE: <role>]` per worker prompt | Parallel module fan-outs, multi-angle audits, competitive `/boost` passes |
| **Top-Level Peer Succession** | `/crosstalk` (`agyis crosstalk handoff`) | `[CROSSTALK-ROLE: <role>]` + `role_hint` | Horizontal context succession (`--new`), cross-project sanitized batons (`--to <repo>`), Desktop/CLI bridges |

Generate any ready-to-paste Turn-0 prompt block on demand:

```bash
agyis agents                   # List all 9 built-in role playbooks (0 custom .md agents)
agyis agents prompt <role>     # Print [AGYIS-ROLE: <role>] Turn-0 prompt block
agyis agents prompt reviewer   # Example: print read-only Adversarial Reviewer header + invariants
```

---

## 2. Deterministic Runtime Role Pinning and Guards

Built-in `self` inherits full parent tools on the platform surface, so **deterministic Agyis hooks enforce role isolation in Python** regardless of model context drift:

1. **Turn-0 Extraction & Sticky CID Pinning (`harness/hooks/role_pinning.py`)**:
   - `PreInvocation` parses `[AGYIS-ROLE: <role>]` (and `[CROSSTALK-ROLE: <role>]` / `role_hint`) from the initial turn prompt and persists a per-conversation CID-scoped pin (`role_state_<cid>.json`), preserving sticky role identity across turns and post-compaction checkpoints (`256k` / `512k` / `1M`).
2. **PreToolUse Write & Shell Guards (`harness/hooks/drift_guards.py`)**:
   - `check_auditor_write_block()` blocks file mutation tools (`write_file`, `edit_file`) on product code for `reviewer`, `auditor`, `custodian`, `planner`, `coordinator`, and `investigator` (allowing Tier-1 artifacts / `scratch/*` exemptions for `investigator`, `planner`, and `coordinator`, and git-only custody for `custodian`).
   - `_is_mutating_shell_command()` (Q5 shell guard) blocks destructive or mutating `run_command` pipelines (including nested `bash -c`, `python3 -c` file writes, `sed -i`, `git commit`/`reset`, unexempted redirects) for read-only roles (`reviewer`, `auditor`, `planner`, `coordinator`, `investigator` outside `scratch/`).
   - `check_flight_director_write_guard()` flags root cockpit code thrash (>3 direct product file mutations without downstream delegation).
3. **Subagent Privacy, Cache-TTL & Slim Overhead (`PSL-INV-004`, `#171`, `#162`)**:
   - All child subagents report deliverables explicitly via `send_message(Recipient="<parent_cid>")`; orchestrators stop calling tools after dispatch and never poll `manage_task` status or `.system_generated/tasks/*.log` in loops.
   - **Cache-TTL Delta Re-Review**: Reuse warm `[AGYIS-ROLE: reviewer]` when idle `< 4 min` (or mid-sweep recovery); when prior reviewer context `> 150k` and idle `>= 4–5 min`, dispatch a fresh delta-only `reviewer` (`~55k`) seeded with the defect checklist + `git diff -U3`, and avoid mid-session model toggles.
   - **Pre-Orchestration Slimming (`> 120k`)**: Dispatch upfront `builder` while root `< 65k` or `/compact` / `/crosstalk` before orchestrating above `120k`; audit fleet ROI with `agyis audit fleet-tokens`.
   - **Gemini-First Quota & Model-Speed Tiering**: Gemini offers **12x–48x** more quota than 3P/Claude (`$0` vs `$2.50–$5/M` cache writes). Default routine `builder`, `custodian`, `browser/QA`, and first-pass `reviewer` roles to `Helium` (`~7.8s/turn`, `27%` thought — `~2x` faster/turn than `Neon` at `14.3s/turn`); reserve `Neon` for `planner/architect`, `re/forensics`, final adversarial `auditor`, and escalated loops. **NEVER** put `Neon` or `Claude/3P` on `swarm:monitor` (`1,430 kTok/min` avg); respect explicit operator model selection on `/swarm`. Reserve Claude/3P strictly for explicit operator request or narrow surgical single-agent tasks with 3P headroom `>=35%`.

---

## 3. The 9 Progressive-Disclosure Role Playbooks

Load only the specific reference file required for the active workflow stage:

| Role Tag (`[AGYIS-ROLE: ...]`) | Canonical Bucket | Write Posture | Playbook Reference |
| :--- | :--- | :--- | :--- |
| `architect` | `deep_execution` | Full (`Workspace="share"`/`"inherit"`) | [`references/architect.md`](references/architect.md) |
| `auditor` | `forensic_auditor` | Read-only + `run_command` (Gate 2 `HEAD` + anti-grab-bag/assertion-preservation checks) | [`references/auditor.md`](references/auditor.md) |
| `builder` | `deep_execution` | Plan-scoped surgical edits (domain suites, `tests/helpers/`, behavior-boundary asserts) | [`references/builder.md`](references/builder.md) |
| `coordinator` | `flight_director` | Artifacts/plans/ledgers only | [`references/coordinator.md`](references/coordinator.md) |
| `custodian` | `deep_execution` | Read-only edits + git staging/commit gate | [`references/custodian.md`](references/custodian.md) |
| `investigator` | `forensic_auditor` | Read-only on code; `scratch/*` & RCA only | [`references/investigator.md`](references/investigator.md) |
| `planner` | `flight_director` | Artifacts/plans only | [`references/planner.md`](references/planner.md) |
| `reviewer` | `forensic_auditor` | Strictly read-only (`git diff -U3` + testing-rails & assertion-preservation checklist) | [`references/reviewer.md`](references/reviewer.md) |
| `swarm_orchestrator` | `swarm_orchestrator` | Local coordinator host (multi-node SSH + local Gate 2; delegates to `/fleet` & `fleet-ops`) | [`references/swarm-orchestrator.md`](references/swarm-orchestrator.md) |

---

## 4. Turn-0 Prompt Template Contract

Every `invoke_subagent(TypeName="self"|"research", ...)` or `run_workflow` call dispatching a specialist role MUST open its `Prompt` with the `[AGYIS-ROLE: <role>]` tag and explicit target files:

```markdown
[AGYIS-ROLE: reviewer]
Read and follow `harness/skills/specialist-roles/references/reviewer.md`.

Task: Audit unstaged/staged changes on `refactor/zero-custom-agents` (`git diff -U3`).
Target files:
- <exact/file/path>
Constraints:
- Strictly read-only (zero product edits; Q5 shell guard active).
- Return prioritized defect ledger or PASS verdict via `send_message(Recipient="<parent_id>")`.
```

When spawning from CLI workflows or automation scripts, run `agyis agents prompt <role>` to retrieve the canonical Turn-0 header and operational checklist directly from the installed harness.

---

## 5. Tiered Native UX and Surface Adaptation

Display active role-pinned subagents and playbooks using surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[Role (<id>)](conversation://<id>)` + `[playbook.md](file:///.../references/...)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode role & liveness table (`Role \| State \| CID`) | Plain `agy --conversation <id>` commands (suppressing HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
