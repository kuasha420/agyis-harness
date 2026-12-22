<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Watchtower v2 MCP, Auto-Heal Policy & Local Gemma LiteRT Reference

Companion specification for `/watchtower` (`harness/skills/watchtower/SKILL.md`). Covers lazy MCP invocation payloads, `watchtower.v2` and `macro_verdict.json` field contracts, D6 auto-heal circuit-breaker semantics, and `$0`-cost Local Gemma LiteRT configuration.

---

## 1. Lazy-MCP Tool Call Examples (`agyis-harness_agyis`)

Before calling any lazy MCP tool, read its schema file at `<appDataDir>/mcp/agyis-harness_agyis/<tool>.json`, then pass validated JSON arguments through `call_mcp_tool`.

### 1.1 Inspect Cached Fleet State (Preferred First Call)
```json
{
  "ServerName": "agyis-harness_agyis",
  "ToolName": "get_watchtower_state",
  "Arguments": {
    "refresh": false
  }
}
```
Use `"refresh": true` only after remediating a `P0` fault (e.g., restarting a failed `systemd --user` unit or flushing `telemetry.db`) to force an immediate slow scan rather than waiting for the 60-second cadence.

### 1.2 Generate & Persist `$0` Personalized Macro Brief
```json
{
  "ServerName": "agyis-harness_agyis",
  "ToolName": "run_watchtower_brief",
  "Arguments": {
    "refresh": false,
    "backend": "auto"
  }
}
```
Supported `backend` values: `"auto"` (LiteRT -> local OpenAI -> deterministic heuristic), `"litert"`, `"local_openai"`, `"heuristic"`.

### 1.3 Open Regent Cockpit / Watchtower HUD on a Target Tab
```json
{
  "ServerName": "agyis-harness_agyis",
  "ToolName": "open_trajectory_hud",
  "Arguments": {
    "tab": "fleet"
  }
}
```
Valid `tab` values: `"fleet"`, `"trajectory"`, `"re"`, `"mcp"`, `"obligations"`, `"policy"`. Pass optional `"cid": "<conversation-uuid>"` to focus a specific thread.

### 1.4 Inline Conversation Telemetry Cards
```json
{
  "ServerName": "agyis-harness_agyis",
  "ToolName": "show_mcp_savings_card",
  "Arguments": { "cid": "<optional-conversation-uuid>" }
}
```
```json
{
  "ServerName": "agyis-harness_agyis",
  "ToolName": "show_obligation_card",
  "Arguments": { "workspace": "<optional-workspace-path>" }
}
```

### 1.5 Feature Flag & CLI Fallbacks
Both `watchtower_v2` and `interactive_cockpit_mcp` default to enabled on GA/RC/dev channels. If disabled or if the MCP transport is unavailable:
```bash
agyis flags status
agyis flags enable watchtower_v2
agyis flags enable interactive_cockpit_mcp
agyis gui --watchtower --json
agyis gui --watchtower --gemma-brief --json
```

---

## 2. `watchtower.v2` Response & `macro_verdict.json` Field Guide

`get_watchtower_state` returns a bounded `watchtower.v2` JSON payload (strictly `< 950 KiB` for MCP Apps safety):

| Top-Level Key | Description |
| :--- | :--- |
| `schema_version` | `"watchtower.v2"` |
| `generated_local` / `generated_ts` | Local timestamp string and POSIX epoch of the slow scan. |
| `counts` | `{ "p0", "p1", "p2", "retired", "priority" }` (`priority == p0 + p1`). |
| `items` | Sorted triage feed (up to 40 visible items): `id`, `kind` (`health`\|`env`\|`thread`\|`repo`\|`opencode`), `tier`, `badge`, `title`, `sub`, `age_s`, `age`, `href`, optional `remediation` & `dispatch`. |
| `live` | 5s live strip: `ts`, `latest_git_repo`, `git_age_s`, `oc_age_s`, `load1`. |
| `metrics_24h` | Trailing-24h telemetry: `total_tokens_m`, `input_tokens_m`, `cache_read_m`, `output_tokens_m`, `cache_hit_pct`, `commits_24h`, `steps_24h`, `active_transcripts_24h`, `max_gen`, `sleep_hours`, `hourly_24h`. |
| `vibe` | `{ "score" (50..100), "sleep_hours", "label" }` blending cache hit efficiency, activity, rest, and P0 penalty. |
| `psychosis` | `{ "score" (0..100), "tier", "short_tier", "tooltip", "signals" }` gauging 24h agentic intensity. |
| `health` | `telemetry_db_ok`, `telemetry_db_lag_s`, `failed_critical_units`, `disk_free_gb`, `disk_free_pct`, `daemon_uptime_s`, `last_scan_ms`, `tx_cache_size`, `watched_repos`, `errors`. |
| `macro` | Hot-reloaded sidecar from `<watchtower_state_dir>/macro_verdict.json`. |
| `dispatches` | `{ "mode", "cooldown_s", "max_daily_per_id", "updated_ts", "records" }` from `dispatch_policy.json` + `dispatch_ledger.json`. |

### `macro_verdict.json` Personalized Brief Fields
Persisted atomically in `<watchtower_state_dir>/macro_verdict.json` (defaults to `~/.local/share/agyis/watchtower/macro_verdict.json`, override via `WATCHTOWER_STATE_DIR` or `AGYIS_HARNESS_STATE_DIR`):
- `tick`: Monotonic brief counter.
- `verdict`: One-line executive fleet assessment.
- `focus`: Top operator priority / recommended next action.
- `operator_coaching`: Personalized operator pacing, sleep/cache-hit, or WIP-hygiene coaching note.
- `recommendations`: Prioritized list of actionable next steps tailored to live fleet state.
- `item_hints`: Optional map of `item.id -> concise triage hint` for high-priority `P0`/`P1` items.
- `muted_ids`: Optional list of item IDs muted from active counts.
- `backend` / `model` / `cost_usd`: Backend used (`litert`, `local_openai`, or `heuristic`), model identifier, and `0.0`.
- `latency_ms`: End-to-end brief synthesis latency in milliseconds.
- `runtime_status`: Local backend probe metadata (availability, selected checkpoint/endpoint, or fallback reason).
- `updated_local` / `updated_ts`: Local timestamp string and POSIX epoch.

---

## 3. D6 Auto-Heal Policy States & Allowlist Boundary

State files live in `<watchtower_state_dir>/` (`dispatch_policy.json` and `dispatch_ledger.json`).

### Policy States
| State | `armed` | `paused` | Behavior |
| :--- | :---: | :---: | :--- |
| **`dry_run`** *(default)* | `false` | `false` | Runs full D6 preflight and records `DRY_RUN` ledger metadata without calling live `CreateConversation`. |
| **`armed`** | `true` | `false` | Allows `--auto` to dispatch eligible P0s after passing mandatory D6 preflight, cooldown, and daily cap gates. |
| **`paused`** | *any* | `true` | Circuit breaker tripped; skips all eligible dispatches with reason `PAUSED`. |

### Guardrails Enforced Before Every Dispatch
1. **Strict Allowlist**: `item["tier"] == "p0"` AND `item["kind"] in ("health", "env")` AND `item["remediation"]["eligible"] is True` with non-empty `target_project`, `title`, and `task`. `repo` (dirty/unpushed WIP) and `thread` items are unconditionally rejected.
2. **Mandatory D6 Dry-Run Preflight**: Runs `handoff_conversation(..., strict=True, dry_run=True)` and requires `ok == True`, `status == "dry_run"`, zero `blocked_categories`, `dirtyroom_detected == False`, and `sandbox_blocked == False`. Any failure yields `BLOCKED_D6`.
3. **Rate & Loop Limits**: Default `cooldown_s = 7200` (2h per item ID), `max_daily_per_id = 3` (local calendar day), `max_hops = 2`, `model = "flash"`.
4. **Automatic Reconciliation**: Once an active P0 disappears from Watchtower state, its `DISPATCHED` ledger record is automatically promoted to `RESOLVED`.

### Operator Workflow
```bash
agyis crosstalk autoheal --dry-run --json             # Inspect D6 preflight across eligible P0s
agyis crosstalk autoheal --item <id> --dry-run --json # Narrow dry-run preflight to a single P0 ID
agyis crosstalk autoheal --send --json                # One-shot live dispatch (confirm with operator first)
agyis crosstalk autoheal --arm                        # Arm autonomous --auto mode (operator confirmation required)
agyis crosstalk autoheal --pause                      # Trip circuit breaker immediately
agyis crosstalk autoheal --resume                     # Clear pause state
agyis crosstalk autoheal --disarm                     # Return to safe dry_run default
```

---

## 4. `$0`-Cost Local Gemma LiteRT Setup

Watchtower brief synthesis never spends cloud API credits (`$0` local execution) and degrades cleanly across three tiers:

1. **LiteRT-LM (`backend="litert"`)**:
   - Install `litert-lm` CLI and place a quantized `.litertlm` bundle (such as `gemma4-26b` / Gemma LiteRT) on local disk. By default, Watchtower auto-discovers `~/.litert-lm/models/gemma4-26b/model.litertlm`.
   - Override the checkpoint path via environment variable or declarative policy:
     ```bash
     export AGYIS_LITERT_MODEL_PATH="~/.litert-lm/models/gemma4-26b/model.litertlm"
     ```
     Or in `.agyis/policy.toml` (or `~/.config/agyis/policy.toml`):
     ```toml
     schema_version = 1

     [local_llm]
     enabled = true
     model = "gemma4:26b"
     litert_model_path = "~/.litert-lm/models/gemma4-26b/model.litertlm"
     base_url = "http://127.0.0.1:11434/v1"
     timeout_seconds = 30.0
     max_tokens = 1024
     temperature = 0.1
     ```
2. **Local OpenAI Loopback (`backend="local_openai"`)**:
   - Connects to loopback Ollama / llama.cpp / vLLM (`AGYIS_LOCAL_LLM_URL`, default `http://127.0.0.1:11434/v1`, proxy-bypassed on loopback) using `AGYIS_LOCAL_LLM_MODEL` (default `gemma4:26b`).
3. **Deterministic Heuristic (`backend="heuristic"`)**:
   - Pure-stdlib fallback requiring zero external binaries or models; derives `verdict`, `focus`, `operator_coaching`, `recommendations`, and `item_hints` directly from `counts`, `health`, `vibe`, `psychosis`, and `metrics_24h`.

### Optional Standalone Daemon (`:40624`)
For browser-based Watchtower inspection alongside MCP Apps:
```bash
agyis gui --watchtower-service install && agyis gui --watchtower-service start
agyis gui --watchtower-service status --json
```
