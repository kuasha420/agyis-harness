---
name: agent-builder
description: >-
  Guidance and deprecation guardrails for custom Antigravity agents, pivoting workflows to
  1x-quota specialist-roles skill playbooks and [AGYIS-ROLE: <role>] prompts on built-in
  self/research/run_workflow, plus legacy capability bundle and tool-ceiling validation.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agent Builder & `1x`-Quota Role-Playbook Migration Protocol

> [!WARNING]
> **CRITICAL QUOTA ADVISORY — Custom `.md` Agents Bill at `2.6–4x` (`antigravity-cli#1890`)**:
> **Do NOT scaffold or ship custom `.agents/agents/*.md` or plugin `agents/*.md` personas for normal workflows.**
> - Upstream confirmed in [`google-antigravity/antigravity-cli#1890`](https://github.com/google-antigravity/antigravity-cli/issues/1890) (`@yaoshengzhe`, `2026-11-27T21:40:52Z`) that custom agents and their subagents consume a higher **`2.6–4x`** Gemini quota rate per token, aggravating `429` safety/retry loops ([`#1886`](https://github.com/google-antigravity/antigravity-cli/issues/1886), [`#1876`](https://github.com/google-antigravity/antigravity-cli/issues/1876), [`#1660`](https://github.com/google-antigravity/antigravity-cli/issues/1660)), while built-in agents (`self`, `research`, `browser`, `image-generator`) stay at **`1x`**: *"For the standard rate, run without `--agent` and put your instructions in rules (`AGENTS.md`/`GEMINI.md`) or skills."*
> - **Agyis Replacement (`0` Shipped Custom `.md` Agents)**: Use [`specialist-roles`](../specialist-roles/SKILL.md) (`9` progressive-disclosure role playbooks) + `agyis agents prompt <role>` with built-in `invoke_subagent(TypeName="research" | "self", Prompt="[AGYIS-ROLE: <role>] ...")`, `run_workflow(type_name="self")`, or `/crosstalk`, enforced deterministically by `role_pinning.py` and `drift_guards.py` at **`1x` quota**.

## Table of Contents
1. [Pivot to 1x-Quota Specialist Roles](#1-pivot-to-1x-quota-specialist-roles)
2. [Automated Workspace Context Inspection](#2-automated-workspace-context-inspection)
3. [Legacy Capability Bundles and Tool Ceiling](#3-legacy-capability-bundles-and-tool-ceiling)
4. [CLI Role Prompts and Legacy Validation](#4-cli-role-prompts-and-legacy-validation)
5. [Runtime Role Enforcement via Hooks](#5-runtime-role-enforcement-via-hooks)
6. [Tiered Native UX and Surface Adaptation](#6-tiered-native-ux-and-surface-adaptation)

---

## 1. Pivot to 1x-Quota Specialist Roles

Before considering a custom `.md` agent file, adopt the zero-custom-agent pattern:

1. **Pure Read-Only Research & Surveys**: Dispatch `invoke_subagent(TypeName="research", Role=..., Prompt="[AGYIS-ROLE: investigator] ...")` at `1x` quota.
2. **Tool-Enabled Roles (Builder, Reviewer, Auditor, Custodian, Planner, Architect, Coordinator, Swarm Orchestrator)**: Dispatch `invoke_subagent(TypeName="self", Workspace="share"|"branch"|"inherit", Prompt="[AGYIS-ROLE: <role>] ...")` or `run_workflow(type_name="self")` at `1x` quota.
3. **Cross-Thread / Cross-Project Handoffs**: Use `/crosstalk` (`agyis crosstalk handoff --new` or `--to <repo>`) with `[CROSSTALK-ROLE: <role>]` / `role_hint`.
4. **Progressive-Disclosure Instructions**: Load only the needed reference from `harness/skills/specialist-roles/references/` (avoiding bloated always-on rules per [`antigravity-cli#1876`](https://github.com/google-antigravity/antigravity-cli/issues/1876)).

---

## 2. Automated Workspace Context Inspection

When building role prompts tailored to a codebase, inspect deterministic workspace metadata first:

```bash
python3 -c "from harness.subagents import inspect_workspace_context; import json; print(json.dumps(inspect_workspace_context(), indent=2))"
```

The scanner probes `pyproject.toml` / `package.json` / `Cargo.toml`, `AGENTS.md`, `matrix.json`, and `roadmap.md`.

---

## 3. Legacy Capability Bundles and Tool Ceiling

When auditing **existing or third-party** legacy `.agents/agents/*.md` definitions, preserve the `<=20` canonical `v2.34+` tool ceiling (`PSL-INV-006`) across `CANONICAL_PLATFORM_TOOLS`:

| Bundle | Allowed Tools | Intended Role Boundary |
| :--- | :--- | :--- |
| `read_only` | `read_file`, `search_web`, `send_message` | Code review, security inspection |
| `verifier` | `read_only` + `run_command`, `manage_task` | QA verifier, benchmark auditor, linter |
| `adversarial_verifier` | `verifier` + `write_file`, `edit_file` | Test generator, fuzzer, `/boost` stress oracle |
| `builder` | `verifier` + `write_file`, `edit_file` | Executioner, implementer, refactorer |
| `investigator` | `verifier` + `write_file`, `edit_file` | RCA & `scratch/` reproduction author |
| `orchestrator` | `read_only` + `run_command`, `invoke_subagent`, `define_subagent`, `manage_task`, `ask_question`, `run_workflow`, `schedule` | Coordinator, milestone lead |
| `full` | Core canonical `v2.34+` platform tools (`<=20` tools) | Lead architect (`main` archetype) |

> [!CAUTION]
> **Platform Hanging Bug (`PSL-INV-006`)**: Legacy custom specs must never declare tools outside `CANONICAL_PLATFORM_TOOLS` (`19` canonical `v2.34+`/`2.35.2` tools) — including retired aliases (`view_file`, `write_to_file`, `replace_file_content`, `list_dir`, `grep_search`, `find_by_name`, `read_url_content`, `list_permissions`), root-session-only `ROOT_PLAN_MODE_TOOLS` (`enter_plan_mode`, `exit_plan_mode`), static MCP tool names (`call_mcp_tool`, `list_resources`, `read_resource`), or runtime-injected `SWARM_RUNTIME_TOOLS` (`swarm`, `post_message`, `read_board`, `swarm_wait`) — and must stay `<=20` tools (`inheritMcp: true` / `mcpServers: [...]`).

---

## 4. CLI Role Prompts and Legacy Validation

### Generate `1x`-Quota Turn-0 Prompts (Recommended)
```bash
# List the 9 built-in role playbooks (0 custom .md agents shipped)
agyis agents

# Emit ready-to-paste [AGYIS-ROLE: <role>] prompt block for built-in self/research
agyis agents prompt reviewer
agyis agents prompt builder
agyis agents prompt auditor --json
```

### Validate or Inspect Legacy Custom `.md` Files (Deprecated Escape Hatch)
If an external workspace still contains legacy `.agents/agents/*.md` files (explicit user opt-in only):
```bash
agyis agents validate <path_or_name>
agyis agents validate .agents/agents/custom_specialist.md --json
```

---

## 5. Runtime Role Enforcement via Hooks

Even without `.agents/agents/*.md` files, `agyis-harness` enforces strict role safety on built-in `self` / `research` conversations:
1. **`PreInvocation` (`role_pinning.py`)**: Extracts Turn-0 `[AGYIS-ROLE: <role>]` (or `[CROSSTALK-ROLE: <role>]`), writes CID-scoped sticky role state, and re-anchors across checkpoints.
2. **`PreToolUse` (`drift_guards.py`)**: Blocks `write_file`/`edit_file` and mutating shell commands (Q5 `_is_mutating_shell_command`) for `reviewer`, `auditor`, `custodian`, `planner`, `coordinator`, and `investigator` (on product code).

---

## 6. Tiered Native UX and Surface Adaptation

Render role-dispatch and agent-audit summaries using surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[Role (<id>)](conversation://<id>)` + `[SKILL.md](file:///.../SKILL.md)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Crisp plain-Unicode role & liveness table (`Role \| Mode \| Quota`) | Plain `agy --conversation <id>` hints (suppressing HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
