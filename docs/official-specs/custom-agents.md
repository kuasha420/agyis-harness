<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Official Specification: Zero-Custom-Agent `1x` Role Playbooks & Legacy Spec Validator

## Executive Summary

> [!WARNING]
> **Quota Architecture Advisory (`1x` Standard Rate vs `2.6–4x` Custom-Agent Tax — [`antigravity-cli#1890`](https://github.com/google-antigravity/antigravity-cli/issues/1890)):**  
> Upstream Antigravity maintainer `@yaoshengzhe` (`2026-11-27T21:40:52Z`) confirmed that custom agents (`.agents/agents/*`, plugin `agents/*`, and child subagents spawned from them) are billed at a **`2.6–4x` Gemini quota multiplier per token**, whereas the default root agent and built-in agents (`self`, `research`, `browser`, `image-generator`) stay at **`1x` standard quota**, advising: *"For the standard rate, run without `--agent` and put your instructions in rules (`AGENTS.md`/`GEMINI.md`) or skills."* Related upstream quota defects compound bloated custom-agent/rule setups: safety pre-check `429` burn ([`#1886`](https://github.com/google-antigravity/antigravity-cli/issues/1886), `~2.6x`), giant `GEMINI.md` rule retry loops ([`#1876`](https://github.com/google-antigravity/antigravity-cli/issues/1876)), and safety monitor `429` exhaustion ([`#1660`](https://github.com/google-antigravity/antigravity-cli/issues/1660)). Local telemetry (`9bbbcf1e`: `129/152` child agents = `88.1%` custom steps; `conversation_summaries.db`: `1,226` custom runs / `130,064` steps burning `~338k–520k` standard equivalents > `260,459` default steps combined) motivated migrating `agyis-harness` to **`0` shipped custom `.md` agents** and **`9` skill & prompt-template role playbooks** at `1x` quota.

Rather than shipping custom `.md` agent definitions in `.agents/agents/` or plugin `agents/`, `agyis-harness` delivers **9 progressive-disclosure role playbooks** (`architect`, `auditor`, `builder`, `coordinator`, `custodian`, `investigator`, `planner`, `reviewer`, and `swarm_orchestrator`) in [`harness/skills/specialist-roles/`](../../harness/skills/specialist-roles/SKILL.md) paired with `agyis agents prompt <role>`. Parent sessions dispatch `invoke_subagent(TypeName="research" | "self", Role=..., Workspace=..., Prompt="[AGYIS-ROLE: <role>] ...")`, `run_workflow(type_name="self")`, or `/crosstalk` at **`1x` standard quota**, while `PreInvocation` (`role_pinning.py`) and `PreToolUse` (`drift_guards.py`) enforce deterministic role and read-only safety fences (`PSL-INV-006`).

---

## 1. Zero-Custom-Agent Dispatch & Discovery Architecture

Antigravity supports built-in `1x` subagent dispatch (`research` for read-only analysis, `self` for mutable/coordinator/verification tasks, `browser`, `image-generator`) alongside legacy discovery of user-authored `.agents/agents/*.md` files (kept disabled by default in `agyis-harness` due to `#1890`).

```mermaid
graph TD
    A["harness/skills/specialist-roles/SKILL.md (<12 KB)"] --> D["1x Built-In Subagent Dispatch"]
    B["harness/skills/specialist-roles/references/*.md (9 Playbooks)"] --> D
    C["agyis agents prompt <role> (Role Prompt Renderer)"] --> D

    D --> E["invoke_subagent(TypeName='research' | 'self', Prompt='[AGYIS-ROLE: <role>] ...')"]
    D --> F["run_workflow(type_name='self') / /crosstalk Baton"]

    E --> G["Isolated 1x-Quota Child Session (share/branch/inherit)"]
    G --> H["PreInvocation: role_pinning.py Pins Active Role Card"]
    G --> I["PreToolUse: drift_guards.py Enforces Write & Q5 Fences"]
```

### `1x`-Quota Execution Channels vs Legacy Custom `.md` Files
1. **Product Role Playbooks (`harness/skills/specialist-roles/`)**:
   - **0** shipped `.md` custom agents; **9** domain role manuals loaded progressively from `references/*.md` when needed (avoiding `#1876` always-on bloat).
2. **Legacy Workspace Custom Agents (`.agents/agents/*.md` — Opt-In Audit Only)**:
   - Discovered and schema-checked by `agyis agents validate` for consumer repositories with pre-existing bespoke files, while warning against the `2.6–4x` `#1890` quota multiplier.

### Built-In Role Dispatch Matrix (`1x` Standard Quota)

| Surface / Channel | Invocation Method | Context State | Tool / Write Fence | Typical Use Case |
| :--- | :--- | :--- | :--- | :--- |
| **Read-Only Subagent** | `invoke_subagent(TypeName="research", Prompt="[AGYIS-ROLE: investigator\|planner] ...")` | Clean-slate isolated child session (`Workspace: "inherit"`) | Read-only sandbox + `drift_guards.py` code-write block | Forensic RCA, dependency topology, `implementation_plan.md` |
| **Execution / Verification Subagent** | `invoke_subagent(TypeName="self", Prompt="[AGYIS-ROLE: architect\|builder\|coordinator\|custodian\|reviewer\|auditor] ...")` | Isolated child (`Workspace: "share"` / `"branch"` / `"inherit"`) | `role_pinning.py` + `check_auditor_write_block()` (`reviewer`/`auditor` read-only) | Surgical diffs, AFF/test certification, git custody |
| **Multi-Node Swarm / Workflow** | `run_workflow(type_name="self")` or `TypeName="self"` + `[AGYIS-ROLE: swarm_orchestrator]` | Cross-node worktrees / fan-out | Conductor Invariant + D2D/A2A decoupling | Homogeneous cluster / fleet orchestration |
| **Horizontal Succession** | `agyis crosstalk handoff --new` | Fresh top-level conversation (`1x`) | Secret/path redaction + hop cap | Context reset past `~70%`/`~90%` runway |

---

## 2. Legacy Declarative Agent Specification & SDK Capabilities (Audit Baseline)

For consumer workspaces migrating off legacy custom agents—or headless SDK orchestration—Antigravity defines declarative YAML frontmatter as follows (custom `.md` invocation remains deprecated for Gemini quota workloads per `#1890`):

```yaml
---
name: codebase_planner
archetype: planner
description: Architectural dependency analysis and interactive implementation plan synthesis.
role: Software Architect & Planner
model: inherit                           # Inherit active Gemini 4 (neon/hydrogen) / Flash / Pro session, or pin explicitly
subagent: true                           # Can be spawned by parent via invoke_subagent
mainAgent: true                          # Surfaced in UI New Conversation dropdown
inheritCustomizations: true              # Propagate workspace rules & skills
inheritMcp: true                         # Propagate MCP servers without static MCP tool names
permissions:
  read: true
  write: false                           # Zero file modification
  execute: true                          # Bounded read-only probes via run_command
  subagents: true                        # Can delegate research sweeps
  mcp: true                              # Access to docs/web context MCP
tools:
  - read_file
  - run_command
  - search_web
  - manage_task
  - ask_question
  - invoke_subagent
  - define_subagent
  - send_message
  - read_board
  - post_message
  - swarm
  - swarm_wait
---

# Codebase Planner & System Architect

You are `codebase_planner`, specialized in codebase exploration, architectural dependency analysis, and generating interactive `implementation_plan.md` artifacts.
...
```

### Supported Frontmatter Fields

- **`name`** *(string, required)*: Identifier used in CLI, UI, and `invoke_subagent`.
- **`description`** *(string, required)*: Concise summary used by the model router to determine delegation fit and displayed in UI tooltips.
- **`model`** *(string, optional)*: Explicit model binding (`inherit`, `flash`, `pro`, `flash_lite`, or specific model IDs). Enables cost, latency, and reasoning tiering.
- **`subagent`** *(boolean, default: true)*: Whether other agents can spawn this persona via `invoke_subagent`.
- **`mainAgent`** *(boolean, default: true)*: Whether this agent appears as a selectable option in the "New Conversation" / chat input selector.
- **`permissions`** *(map)*: High-level capability gates (`read`, `write`, `execute`, `subagent`, `mcp`, `enable_write_tools`).
- **`allowed_tools`** / **`tools`** *(list of strings)*: Explicit allowlist of callable tools. Any unlisted tool is stripped from the schema.
- **`commandExecutionPolicy`** *(string, optional)*: Sandboxing policy (`always-proceed`, `request-review`, `strict`, `proceed-in-sandbox`).
- **`hooks`** *(map, optional)*: Agent-scoped lifecycle hooks or overrides.

---

### C. Empirical Research: Model Selection & Reasoning Dynamics

Our previous empirical investigations into Antigravity's internal protobuf contracts and model reasoning benchmarks revealed critical, non-obvious dynamics that must govern custom agent design:

#### 1. The Compiled Protobuf Enum Boundary (`invoke_subagent`)
Reverse-engineering of the `/usr/bin/agy` platform binary and runtime tool schemas revealed that the C++ proto definition for `invoke_subagent` strictly hardcodes the model tier enum:
```json
"Model": { "enum": ["inherit", "flash_lite", "flash", "pro"] }
```
- **The Effort Parameter Limitation**: The platform protobuf does NOT expose a dynamic `effort` (low/medium/high) parameter on `invoke_subagent`. Passing arbitrary strings or effort flags to in-session subagent calls is rejected by the schema.
- **The Power of `Model: inherit` & Gemini 4 (`512k`/`1M`)**: When a subagent specifies `model: inherit`, it automatically inherits both the parent session's active model (**Gemini 4 `gemini-4-neon` / `gemini-4-hydrogen` (`512k`/`1M` windows)**, or Gemini `3.8`/`3.1`) **and** the user-configured reasoning effort tier (e.g., High). `harness/trajectory/health.py` explicitly maps `gemini-4-hydrogen` and `gemini-4-neon` (`512_000`) and `1m`/`1000k` variants (`1_000_000`) so context gauges scale accurately without premature `256k` alerts.
- **Standalone Entrypoint Flexibility**: When an agent is launched as a top-level conversation from the UI agent dropdown, it operates as a full session, unlocking specific model bindings and effort controls.

#### 2. The Accuracy vs. Latency Paradox (Historical `data/reasoning_benchmark_results.json`)
In our historical empirical benchmark across multi-constraint deduction, Python mutable default simulation, conditional probability, and distributed causality (Gemini 3.8 cohort):

| Model & Effort Tier | Tasks Passed | Accuracy | Avg Thinking Tokens | Avg Latency | Latency Multiplier |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`gemini-3.8-flash-low` (Low Effort)** | **4 / 4** | **100%** | **370.0** | **3.63s** | **1.0x (Baseline)** |
| **`gemini-3.8-flash-medium` (Medium Effort)** | **4 / 4** | **100%** | **610.5** | **4.43s** | **1.22x** |
| **`gemini-3.8-flash-high` (High Effort)** | **4 / 4** | **100%** | **1,146.5** | **9.26s** | **2.55x** |

**The Surprising Takeaway**:
- For deterministic software engineering tasks, logic verification, and test execution, low-effort fast tiers delivered identical 100% accuracy on bounded probes while executing 2.55x faster and consuming 3.1x fewer thinking tokens than High effort.
- Forcing high reasoning effort onto routine verifiers, doctors, or auditors creates substantial latency drag without accuracy improvement.
- **Product Rule**: Default custom and specialist agents to `inherit` (inheriting active Gemini 4 `gemini-4-neon` / `gemini-4-hydrogen` or `flash` sessions) for high-throughput operational velocity, reserving `pro` / high effort strictly for complex multi-file architectural planning.

#### 3. Thinking Perseveration & Attention Sink Collapse
Our cognitive trace deep-dive (`0069329:docs/archive/taxonomy/cognitive-failure-taxonomy-deepdive.md`, indexed in [`docs/archive/README.md#taxonomy`](../archive/README.md#taxonomy), reconciled in [`docs/taxonomy/empirical-baselines.md`](../taxonomy/empirical-baselines.md) across `N=348` traces / `24,163` thinking blocks) demonstrated that under long context horizons (`>1,000` steps), unpruned thinking steps collapse into repetitive attractors:
- In session `8d6608ca`, **85.5% (`1,829 / 2,138` thinking traces)** perseverated on the exact same generic mantra (*"Prioritizing Tool Usage..."*).
- High thinking token generation without periodic context resets accelerates this attention sink collapse.
- Custom entrypoint agents directly prevent this failure mode by resetting the conversation context to zero for each specialized task phase.

---

### B. Python SDK (`google-antigravity`) Architecture

The public Python SDK provides headless, programmatic orchestration of these agents:

```python
from google.antigravity import Agent, LocalAgentConfig, CapabilitiesConfig, SubagentConfig

# Configure an agent programmatically
config = LocalAgentConfig(
    system_instructions="You are an automated refactoring specialist.",
    capabilities=CapabilitiesConfig(
        run_command=True,
        file_editing=True,
        network=False,
    ),
    # Static subagent definitions for multi-agent delegation
    subagents=[
        SubagentConfig(
            name="test_runner",
            system_instructions="You run pytest suites and report structured failures.",
            tools=["run_command", "read_file"],
        )
    ]
)

# Async execution loop with live event streaming
async with Agent(config) as agent:
    response = await agent.chat("Refactor the database connection pool in src/db.py")
    
    # 1. Stream token deltas
    async for token in response:
        print(token, end="", flush=True)
        
    # 2. Intercept reasoning / thinking deltas
    async for thought in response.thoughts:
        print(f"[Reasoning] {thought}")
        
    # 3. Intercept strongly-typed ToolCall events
    async for tool_call in response.tool_calls:
        print(f"[Tool Executed] {tool_call.name}({tool_call.args})")
```

**SDK Benefits for `agyis-harness`:**
1. **Headless Benchmarking & CI/CD**: Run regression test suites where agents autonomously execute tickets and verify with `python3 -m harness.cli test`.
2. **Automated Subagent Evaluation**: Stress-test custom agent personas against failure taxonomies without requiring manual GUI interactions.
3. **Programmatic Orchestration**: Spin up transient agent fleets across local worktrees or remote mesh hosts using native Python bindings.

---

## 3. Why Custom Agents Are a Game-Changer for Our Product

### Problem: The Monolithic Context Degradation Cliff

Our empirical telemetry corpus (`docs/taxonomy/empirical-baselines.md`, spanning `N=1,731` token-tracked and `N=1,734` depth-classified sessions) established the **Context Cliff Invariant**:
- Sessions below `50k tokens` maintain tight reliability (`1.26–2.26` errors/session; `0.26` errors/session at `11–50` steps).
- Beyond `200k tokens` / `200+ steps`, even though per-call failure rates stay roughly flat (`1.87%–2.80%`), cumulative exposure plus late-stage loop/steering collapse triggers `57.79` errors/session (**`45.9x`**) and `39.00` interventions/session (**`32.0x`**) (`24.4x` errors / `14.0x` interventions past `200+` steps).

When a single "Main Agent" attempts to handle the entire lifecycle—brainstorming, architecture planning, bulk code modification, test debugging, and performance optimization—context bloat is inevitable.

### Solution: Role Specialization via `specialist-roles` & Built-In `1x` Subagents

Rather than spawning quota-multiplied custom `.md` agents (`2.6–4x` per `#1890`), the coordinator partitions work into isolated `1x` built-in subagents (`TypeName="research"` or `"self"`) or fresh `/crosstalk` threads using `[AGYIS-ROLE: <role>]` playbooks:

```
┌────────────────────────────────────────────────────────────────────────┐
│              1x-Quota Role Segregation (specialist-roles)              │
├──────────────────────────┬───────────────────────┬─────────────────────┤
│ Turn/Child 1: Planner    │ Turn/Child 2: Builder │ Turn/Child 3: Audit │
│ [AGYIS-ROLE: planner]    │ [AGYIS-ROLE: builder] │ [AGYIS-ROLE:        │
│ TypeName: "research"     │ TypeName: "self"      │  reviewer/auditor]  │
│ Model: Gemini 4 (inherit)│ Workspace: "share"    │ TypeName: "self"    │
│ Steps: ~15 steps         │ Steps: ~30 steps      │ Fence: Read-Only    │
│ Output: implementation_  │ Output: Clean delta   │ Output: Defect/     │
│         plan.md artifact │         + test pass   │         Verdict     │
└──────────────────────────┴───────────────────────┴─────────────────────┘
```

Each delegated stage runs in a fresh, bounded subagent context (`<65%` window fill and `<80` active-checkpoint steps, well below the `70%` amber / `90%` red compaction runway across `512k`/`1M`/`256k` windows), eliminating the 200+ step cliff without incurring custom-agent quota multipliers!

---

## 4. Catalog of `9` Role Playbooks (`0` Shipped Custom `.md` Agents)

Agyis Harness ships **`0` custom `.md` agents** and **`9` progressive-disclosure role playbooks** inside `harness/skills/specialist-roles/` (rendered via `agyis agents prompt <role>`):

```text
harness/skills/specialist-roles/
├── SKILL.md                       # Compact <12 KB index & 1x dispatch contract
└── references/
    ├── architect.md               # Lead systems architect & cross-module hybrid ([AGYIS-ROLE: architect])
    ├── auditor.md                 # Read-only verification & benchmark gate ([AGYIS-ROLE: auditor])
    ├── builder.md                 # Surgical executioner for contiguous diffs ([AGYIS-ROLE: builder])
    ├── coordinator.md             # Flight deck coordinator & ladder lead ([AGYIS-ROLE: coordinator])
    ├── custodian.md               # DRY deduplication & atomic git HEAD custody ([AGYIS-ROLE: custodian])
    ├── investigator.md            # Forensic RCA & scratch reproducer ([AGYIS-ROLE: investigator])
    ├── planner.md                 # Dependency topology & implementation_plan.md ([AGYIS-ROLE: planner])
    ├── reviewer.md                # Rule, security & invariant Hammer audit ([AGYIS-ROLE: reviewer])
    └── swarm-orchestrator.md      # Multi-node Knot fleet conductor ([AGYIS-ROLE: swarm_orchestrator])
```

### Canonical Role Playbook Profiles

```carousel
#### 1. Architecture Planner (`[AGYIS-ROLE: planner]`, `TypeName="research"`)
- **Playbook**: `harness/skills/specialist-roles/references/planner.md`
- **Default Dispatch**: `TypeName="research"`, `Model="inherit"`, `Workspace="inherit"`
- **Key Invariant**: **Artifact-First (`PSL-INV-005`)**. Never outputs raw chat plans; generates interactive `implementation_plan.md` artifacts (`write` blocked on code by sandbox + `drift_guards.py`).
<!-- slide -->
#### 2. Surgical Builder (`[AGYIS-ROLE: builder]`, `TypeName="self"`)
- **Playbook**: `harness/skills/specialist-roles/references/builder.md`
- **Default Dispatch**: `TypeName="self"`, `Model="inherit"`, `Workspace="share"`
- **Key Invariants**:
  - **Surgical Contiguous Edits (`PSL-INV-003`)**: Enforces single-block replacements via `edit_file`.
  - **Verification Before Completion (`PSL-INV-001`)**: Runs targeted verification and never swallows errors.
<!-- slide -->
#### 3. Victory Auditor (`[AGYIS-ROLE: auditor]`, `TypeName="self"`)
- **Playbook**: `harness/skills/specialist-roles/references/auditor.md`
- **Default Dispatch**: `TypeName="self"`, `Model="inherit"`, `Workspace="inherit"`
- **Key Invariants**:
  - **Read-Only Audit Isolation (`PSL-INV-006`)**: Enforces `check_auditor_write_block` so verification cannot mutate product code or tests.
  - **Verification Gate (`ADR-015`, `PSL-INV-001`)**: Validates sub-second component benchmarks (`<1.0s`) and full hermetic suite pass (`agyis test` across `tests/test_*.py` + `tests/e2e/test_*.py`).
<!-- slide -->
#### 4. Flight Coordinator (`[AGYIS-ROLE: coordinator]`, `TypeName="self"`)
- **Playbook**: `harness/skills/specialist-roles/references/coordinator.md`
- **Default Dispatch**: `TypeName="self"`, `Model="inherit"`, `Workspace="inherit"`
- **Key Invariants**:
  - Delegates implementation to `[AGYIS-ROLE: builder]` and independent verification to `[AGYIS-ROLE: reviewer]` / `[AGYIS-ROLE: auditor]`.
  - Manages handoffs, compaction checkpoints, `/crosstalk`, and project ledger updates.
```

---

## 5. Harness CLI Prompt Engine & Legacy Validator (`harness/commands/agents.py`)

`agyis-harness` provides role prompt rendering alongside legacy workspace custom-agent validation and rehydration via `harness/commands/agents.py` and `harness/subagents/`:

### Supported CLI Palette

```bash
# 🧩 Role Playbooks & Legacy Discovery (0 custom .md agents shipped; 9 playbooks)
python3 -m harness.cli agents                  # Report 0 shipped custom .md agents & list workspace agents
python3 -m harness.cli agents --json           # JSON inventory report (9 1x role playbooks; 0 custom .md agents)
python3 -m harness.cli agents prompt <role>    # Render 1x-quota [AGYIS-ROLE: <role>] prompt & playbook card
python3 -m harness.cli agents --wipe           # Remove stale 2.6-4x custom .md artifacts across tiers

# 🩺 Legacy Workspace Agent Validation & Rehydration (for pre-existing workspace .md files)
python3 -m harness.cli agents validate [target_name]  # Audits schema + warns on #1890 2.6-4x quota tax
python3 -m harness.cli agents rehydrate [target_name] --id <conv_id>
```

### Legacy Frontmatter Validation & Migration Contracts

When auditing legacy workspace agents with `agyis agents validate` (or scaffolding deprecated local files), the validator enforces the historical safety contracts while advising migration to `specialist-roles` (`1x` quota):

1. **Active Runtimes & Matrix**: Injects detected stack tooling, test runners (`pytest`, `unittest`), and workspace verification commands from `matrix.json`.
2. **Universal Invariants & ADRs**: Binds the agent to workspace invariants (`AGENTS.md`, **Codex v2** `PSL-INV-001`–`PSL-INV-008` + on-demand `PSL-RE-001`, `ADR-012`, `ADR-013`, `ADR-015`).
3. **`<=20`-Tool Catalog Ceiling & Canonical `v2.34+` / `2.35.2` Specs (`PSL-INV-006`)**: Frontmatter `tools` / `allowed_tools` are validated by `harness/subagents/validator.py` against `MAX_AGENT_TOOLS = 20` and the **19** canonical `v2.34+`/`2.35.2` built-in platform primitives in `CANONICAL_PLATFORM_TOOLS` (`harness/subagents/spec.py`: `read_file`, `write_file`, `edit_file`, `run_command`, `manage_task`, `invoke_subagent`, `manage_subagents`, `send_message`, `define_subagent`, `schedule`, `generate_image`, `search_web`, `ask_question`, `finish`, `run_workflow`, `update_focus`, `update_steps`, `search_marketplace`, `list_plugin_accounts`). Runtime-injected `SWARM_RUNTIME_TOOLS` (**4**: `swarm`, `post_message`, `read_board`, `swarm_wait`) cannot be statically declared, root-session-only `ROOT_PLAN_MODE_TOOLS` (**2**: `enter_plan_mode`, `exit_plan_mode`) fail validation in subagent specs, and `LEGACY_PLATFORM_TOOL_ALIASES` maps **9** obsolete v1 names (`view_file`, `write_to_file`, `replace_file_content`, `multi_replace_file_content`, `list_dir`, `grep_search`, `find_by_name`, `read_url_content`, `list_permissions`, totaling **30** entries in `ANTIGRAVITY_PLATFORM_TOOLS`) so `validate_agent_spec()` emits explicit migration diagnostics. Static MCP tool names (`call_mcp_tool`, `list_resources`, `read_resource`) are rejected; enable MCP via `inheritMcp: true` / `permissions: {mcp: true}` / `mcpServers: [...]`.
4. **Capability Bundles Matrix (`CAPABILITY_BUNDLES`)**: `harness/subagents/spec.py` defines **7** canonical capability bundles (`<=20` tools each; 5 exposed directly on `agyis agents create --bundle`):
   - `read_only` (`read_file`, `search_web`, `send_message`; `read: true`, `write: false`, `execute: false`, `subagents: false`)
   - `verifier` (`read_only` + `run_command`, `manage_task`; `execute: true`, `write: false`)
   - `adversarial_verifier` (`verifier` + `write_file`, `edit_file` for test oracles/fuzzers)
   - `builder` (`verifier` + `write_file`, `edit_file`)
   - `investigator` (`verifier` + `write_file`, `edit_file` for scratch reproductions)
   - `orchestrator` (`read_only` + `run_command`, `invoke_subagent`, `manage_task`, `ask_question`, `run_workflow`, `schedule`; `subagents: true`)
   - `full` (all **19** canonical `CANONICAL_PLATFORM_TOOLS` + `permissions.mcp: true`, `enable_write_tools: true`)

---

## 6. Deterministic Guardrails, Role Pinning & Stage Contracts

The primary operational risk in multi-agent setups is **policy drift** (e.g., a read-only reviewer issuing file edits or an auditor rewriting tests). `agyis-harness` enforces deterministic boundaries via frontmatter validation, typed stage-role anchoring, and lifecycle hook fences (`harness/hooks/`):

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Agent as Built-In Subagent ([AGYIS-ROLE: auditor])
    participant LS as Language Server / Hook Dispatcher
    participant Hook as Anti-Drift & Role Pinning Hooks
    participant Tool as Tool Execution Engine

    User->>Agent: "[AGYIS-ROLE: auditor] Verify test suite and report defects"
    Note over Hook: role_pinning.py binds role_state_<cid>.json = "auditor"
    Agent->>LS: ToolCall: write_file("tests/test_foo.py", ...)
    LS->>Hook: PreToolUse(cid=<cid>, tool="write_file")
    Note over Hook: check_auditor_write_block detects write attempt for pinned auditor role
    Hook-->>LS: Exit 2 / Intercepted ("PSL Auditor Invariant: verification-only")
    LS-->>Agent: Error feedback: Tool execution denied by security fence
    Agent->>Agent: Recovers cleanly; reports verification findings without mutating code
```

### Explicit Stage-Role Anchoring (`.agents/artifacts/checkpoints/<cid>/session_role.json` & `role_state_<cid>.json`)
`harness/hooks/role_pinning.py` extracts Turn-0 `[AGYIS-ROLE: <role>]` markers on built-in `self` / `research` threads (persisting `role_state_<cid>.json`), while `harness/subagents/stage_role.py` anchors ladder roles inside CID-scoped `.agents/artifacts/checkpoints/<cid>/session_role.json` (with `.agents/session_role.json` fallback), validated by `validate_stage_role_schema()` (Draft `2020-12`) requiring exact keys `{"role", "specialist_agent", "stage", "stage_name", "task_id"}`:

| Stage (`stage`) | Stage Name (`stage_name`) | Mainline Role (`role`) | `pre_invocation_hook.py` Prompt Anchor |
| :---: | :--- | :--- | :--- |
| `0` | `COORDINATION` | `flight_director` | `ROLE_FLIGHT_DIRECTOR` |
| `1` | `EXECUTION` | `deep_execution` | `ROLE_DEEP_EXECUTION` |
| `2` | `CODE_REVIEW` | `forensic_auditor` | `ROLE_FORENSIC_AUDITOR` |
| `3` | `GIT_CUSTODY` | `deep_execution` | `ROLE_DEEP_EXECUTION` |
| `4` | `QA_AUDIT` | `forensic_auditor` | `ROLE_FORENSIC_AUDITOR` |

### 9 Role-Pinning Playbooks Summary Matrix
Every `1x` role playbook (`[AGYIS-ROLE: <role>]` / `specialist-roles/references/*.md`) pins explicit capability and boundary mandates (`flight_director` root plus the 9 role playbooks):

| Turn-0 Tag / Playbook | Archetype / Built-In Tier | Capability Scope | Hard Cognitive Pinning Invariant |
| :--- | :--- | :--- | :--- |
| `[AGYIS-ROLE: coordinator]` (`coordinator.md`) | Ladder Lead (`self`) | `orchestrator` | Pure orchestration (`Stage 0`); serialize transitions and await reactive wakeup (zero status polling). |
| `[AGYIS-ROLE: planner]` (`planner.md`) | Structural Architect (`research`) | `read_only` | Plan-before-code only; inspect boundaries and author interactive specs without speculative mutations. |
| `[AGYIS-ROLE: investigator]` (`investigator.md`) | Forensic RCA (`research` / `self`) | `investigator` | Read-only on production code; isolate reproductions in `scratch/` before proposing fixes. |
| `[AGYIS-ROLE: builder]` (`builder.md`) | Deep Executioner (`self`) | `builder` | Single contiguous edits (`edit_file`); strict plan adherence; self-verify locally (`Workspace: "share"`). |
| `[AGYIS-ROLE: reviewer]` (`reviewer.md`) | Gate 1 Hammer (`self`) | `verifier` (`write: false`) | Adversarial delta audit against **Codex v2 (`PSL-INV-001`–`008`)** and cleanroom criteria; zero mutations. |
| `[AGYIS-ROLE: custodian]` (`custodian.md`) | Git Custodian (`self`) | `verifier` | DRY staging audit, AC5 scratch filtering, atomic HEAD commits; never edits product features. |
| `[AGYIS-ROLE: auditor]` (`auditor.md`) | Gate 2 Victory (`self`) | `verifier` | Strictly verification-only (`check_auditor_write_block`); execute native suites and certify HEAD. |
| `[AGYIS-ROLE: architect]` (`architect.md`) | Systems Hybrid (`self`) | `full` | Cross-module architecture overhaul, boundary refactoring, and subagent worktree synthesis. |
| `[AGYIS-ROLE: swarm_orchestrator]` (`swarm-orchestrator.md`) | Knot Mesh Conductor (`self`) | `orchestrator` | Conductor Invariant, D2D/A2A separation, homogeneous cluster dispatch, and 10-min PR review fence. |

---

## 7. Production Architecture & Operational Lifecycle

1. **Zero Custom `.md` Agents & `specialist-roles` Skill (`harness/skills/specialist-roles/`)**:
   - **`0` shipped `.md` custom agent files** and **`9` `1x`-quota role playbooks** rendered via `agyis agents prompt <role>` and bound into `PreInvocation` + `PreToolUse` via `[AGYIS-ROLE: <role>]` markers.
   - `agyis agents --sync` is deprecated (`#1890`) and prunes stale legacy workspace custom `.md` files instead of syncing them; `agyis agents --wipe` cleans stale custom `.md` files across workspace, global config, and plugin caches.
2. **Role Prompts & Legacy Validator (`harness/commands/agents.py` & `harness/subagents/spec.py`)**:
   - `agyis agents prompt <role>` outputs exact Turn-0 `[AGYIS-ROLE: <role>]` instructions and references; `agyis agents --json` lists the `9` skill-backed role playbooks (`0` shipped custom `.md` agents).
   - `agyis agents validate` continues enforcing frontmatter validity, `<=20` canonical `v2.34+` tool compliance (`CANONICAL_PLATFORM_TOOLS`, rejecting obsolete v1 and static MCP tool names), and anti-hang protections (`PSL-INV-006`) on legacy user files, while warning on `#1890` quota tax.
3. **Telemetry Attribution & Context Runway**:
   - Session metadata tracks `[AGYIS-ROLE: <role>]` pinning (`role_state_<cid>.json`), `.agents/session_role.json`, and parent/child lineage (`role_lineage.py`) for `agyis audit` and sub-millisecond health checks (`agyis subagents`).
