---
name: psl-audit-toolkit
description: >-
  Empirical telemetry analysis and audit toolkit for Google Antigravity.
  Use when the user requests an audit of session performance, failure mode classification,
  loop detection, tool error metrics, or optimization of agent harnesses.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# PSL Audit Toolkit for Google Antigravity™

The PSL Audit Toolkit provides empirical telemetry extraction, classification, and reporting
for Antigravity developer sessions across workstations and multi-node fleets.

## Table of Contents
1. [Quick Capabilities](#1-quick-capabilities)
2. [Command Reference](#2-command-reference)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

---

## 1. Quick Capabilities

- **Customization Inventory**: Scans active plugins, skills, MCP servers, hooks, and rules.
- **Transcript Harvester**: Parses `~/.gemini/antigravity/brain/*/transcript.jsonl` into SQLite (`data/telemetry.db`).
- **Failure Taxonomy Classifier**: Categorizes trajectories into:
  - 🟢 `WHAT_WORKED`
  - 🔴 `WHAT_FAILED`
  - 🟡 `OPERATOR_GUIDANCE`
  - 🚀 `HARNESS_OPPORTUNITY`
- **Intervention Summarizer**: Analyzes operator steering prompts, drift halts, and rescue events.

---

## 2. Command Reference

### Run the Full Audit Pipeline via Unified CLI
```bash
agyis audit all
```

### Run Specific Audit Stages
```bash
# Ingest local developer sessions into data/telemetry.db
agyis audit extract

# Classify failure taxonomy and generate metrics
agyis audit classify

# Scan active plugins, skills, MCP servers, and hooks
agyis audit inventory

# Analyze token cliff and context dynamics
agyis audit dynamics

# Summarize operator interventions and drift halts
agyis audit interventions

# Inspect live session error & safety classifier breakdown
agyis audit session

# Check active subagents for safety retry streaks vs liveness
agyis subagents --liveness
```

### Error & Output Safety Classifier Taxonomy
`agyis audit classify` and `agyis audit session` separate model/hook failures into distinct buckets rather than conflating them:
- **Output Safety Classifier**: `safety_filter_blocks`, `safety_filter_episodes`, `safety_max_consecutive_streak`, `safety_retries_exhausted_episodes`, `safety_discarded_output_tokens` (and `safety_discarded_thinking_tokens`).
- **Quota / Rate Limits**: `quota_429_errors` (`RESOURCE_EXHAUSTED`, HTTP `429`, rate limits).
- **Pre-Tool Hook Denials**: `pre_tool_hook_denials` (excluding benign argument rewrites).

### Inspect Specific Session Telemetry
To examine a specific session ID from `data/telemetry.db`:
```bash
python3 -c "
import sqlite3
conn = sqlite3.connect('data/telemetry.db')
c = conn.cursor()
c.execute('SELECT step_index, tool_name, status, exit_code FROM tool_calls WHERE session_id = ?', ('<session-id>',))
for row in c.fetchall():
    print(row)
"
```

### Query Top Failing Commands
```bash
python3 -c "
import sqlite3
conn = sqlite3.connect('data/telemetry.db')
c = conn.cursor()
c.execute('''
    SELECT command_line, COUNT(*) as cnt
    FROM tool_calls
    WHERE tool_name = 'run_command' AND status != 'SUCCESS'
    GROUP BY command_line
    ORDER BY cnt DESC LIMIT 10
''')
for r in c.fetchall():
    print(f'{r[1]}x: {r[0]}')
"
```

### Cross-Session Handoff (`/crosstalk`)
When sharing empirical audit summaries across workspaces or continuing a deep session in a fresh thread, use `agyis crosstalk handoff` (`--dry-run` first) to redact local paths/tokens automatically and link source threads with clickable `conversation://` pills.

### Quota Burn Telemetry (`antigravity-cli#1890`)
Audit custom `.md` subagent tax (`2.6–4x` per token vs `1x` for built-in `self`/`research` + `specialist-roles`, confirmed by `@yaoshengzhe` in [`#1890`](https://github.com/google-antigravity/antigravity-cli/issues/1890)) in local session stores (`agyis audit sync-check`, `conversation_summaries.db`, `data/telemetry.db`) to verify child delegations carry `[AGYIS-ROLE: <role>]` without spawning custom agent personas.

---

## 3. Tiered Native UX and Surface Adaptation

Present audit verifications and telemetry findings cleanly for the active surface (`harness.ux`):

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[Session (<id>)](conversation://<id>)` + `[audit_verdict.json](file:///.../audit_verdict.json)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode telemetry & verdict table (`Metric \| Value \| Status`) | Plain `agy --conversation <id>` commands (suppressing HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
