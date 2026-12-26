<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Subagent Router: 6-Stage Pipeline Lifecycle & State Machine Details

Detailed flow diagram and stage gate contracts for [SKILL.md](../SKILL.md).

## 1. Visual 6-Stage Execution Flow

```
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 1: PLANNING & OPERATOR LOCK-IN (`[AGYIS-ROLE: coordinator/planner]`) │
│ - `[AGYIS-ROLE: planner]` synthesizes architecture (`self`/`research`).  │
│ - Operator reviews, grills, refines, and formally locks in the plan.    │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ (Approved)
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 2: SURGICAL EXECUTION (`[AGYIS-ROLE: builder/architect]`)         │◄────────────────────────┐
│ - `[AGYIS-ROLE: builder]` applies surgical contiguous edits (`edit_file`). │                       │
│ - Local self-verification via targeted component tests (<1.0s benchmark). │                       │
│ - Produces diff summary and local test pass.                            │                         │
└────────────────────────────────────┬────────────────────────────────────┘                         │
                                     │ (Execution Complete OR Remedy Complete)                      │
                                     ▼                                                              │
┌─────────────────────────────────────────────────────────────────────────┐                         │
│ STAGE 3: CODE REVIEW & QUALITY AUDIT (`[AGYIS-ROLE: reviewer]`)          │                         │
│ - Independent built-in `self` audits diff vs 8 Universal Invariants.    │                         │
│ - Zero Error Swallowing Invariant & Zero Self-Certification.            │                         │
│ - Emits PASS verdict OR Defect Ledger with file/line/rule citations.   │                         │
└────────────────────────────────────┬────────────────────────────────────┘                         │
                                     │                                                              │
         ┌───────────────────────────┴───────────────────────────┐                                  │
         │ (Passed Code Review)                                  │ (Rejected: Defect Ledger)        │
         ▼                                                       └──────────────────────────────────┤
┌─────────────────────────────────────────────────────────────────────────┐                         │
│ STAGE 4: MACRO ARCHITECTURAL AUDIT & GIT COMMIT GATE (`custodian` role) │                         │
│ - 4-Pillar Quality Gate (DRY, AFF, Asset Decoupling, Git Porcelain).     │                         │
│ - Executes `agyis audit aff` (zero boundary breaches, cycles, monoliths)│                         │
│ - Stages ONLY target files declared in approved plan (no blind `git add`).│                       │
│ - Asserts working tree is 100% clean of scratch debris (AC5).           │                         │
│ - Executes atomic commit on HEAD.                                       │                         │
└────────────────────────────────────┬────────────────────────────────────┘                         │
                                     │ (Committed Cleanly)                                          │
                                     ▼                                                              │
┌─────────────────────────────────────────────────────────────────────────┐                         │
│ STAGE 5: HERMETIC QA & VERIFICATION AUDIT (`[AGYIS-ROLE: auditor]`)     │                         │
│ - Strictly evaluates the COMMITTED git revision on HEAD (never dirty).  │                         │
│ - Runs native test suite (or `agyis test`) + <1.0s component benchmarks. │                         │
│ - Asserts exit code 0 across all hermetic suites.                       │                         │
└──────────────────┬───────────────────────────────┘                                                │
                   │                                                                                │
         ┌─────────┴─────────┐                                                                      │
         │ (Passed QA Audit) │ (QA/Audit Failed)       ─────────────────────────────────────────────┘
         │                   │                                 (MANDATORY: Return to Builder/Investigator,
         ▼                   │                                 THEN through Reviewer!)
┌────────────────────────────┴────────────────────────────────────────────┐
│ STAGE 6: PHASE ARCHIVAL & PROMOTION (`cockpit-director` / `coordinator`) │
│ - Archives milestone plan into `.agents/artifacts/phase_X_delivery.md`. │
│ - Records milestone completion in the repository project ledger.          │
│ - Subagents for completed phase are formally retired.                   │
│ - Presents Phase X+1 Implementation Plan to user.                       │
└─────────────────────────────────────────────────────────────────────────┘
```

## 2. Custodian Rejection & Anti-Bypass Guarantees

- **Anti-Bypass Formula**: $\text{Auditor FAIL} \longrightarrow \text{Builder (Remedy)} \longrightarrow \mathbf{Reviewer\ (Adversarial\ Re\text{-}Review)} \longrightarrow \mathbf{Custodian\ (Commit\ Gate)} \longrightarrow \text{Auditor (QA)}$
- **Custodian Rejection Formula**: $\text{Custodian REJECT} \longrightarrow \mathbf{Builder\ (Remediation)} \longrightarrow \mathbf{Reviewer\ (Adversarial\ Re\text{-}Review)} \longrightarrow \mathbf{Custodian\ (Re\text{-}Audit)}$
- Under no circumstances may an Implementation Builder remedy or architectural remediation bypass Reviewer re-review or Stage 4 Custodian commit sealing before Stage 5 Auditor verification.

## 3. Cache-TTL Delta Re-Review & Pre-Orchestration Slimming (`#171`)

- **Warm Reuse (`< 4 min` idle)**: Reuse an active `[AGYIS-ROLE: reviewer]` via `send_message` when idle `< 240s` (or recovering from a mid-sweep interruption) to retain cached KV state (`93.7%–99.1%` hit rate).
- **Fresh Delta-Only Re-Review (`> 150k` ctx & `>= 4–5 min` idle)**: Once idle crosses the `240s–300s` KV cache TTL cliff and prior reviewer context exceeds `150k`, spawn a fresh `[AGYIS-ROLE: reviewer]` (`~55k`) seeded with the prior defect checklist and `git diff -U3`.
- **Pre-Orchestration Slimming (`> 120k`, `#162`)**: If root context exceeds `120k` before dispatching a ladder, compact (`/compact`) or `/crosstalk` first so subagent Turn-0 inheritance stays lean, and avoid mid-session model toggles inside active subagents.
- **Fleet Telemetry**: Audit token ROI across parent + child DBs via `agyis audit fleet-tokens` or `agyis summarize --tokens`.
