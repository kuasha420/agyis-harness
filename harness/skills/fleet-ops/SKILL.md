---
name: fleet-ops
description: Ring 3 SSH fleet infra CLI and Ring 4 cloud remote-agent runbook (quota gates, cleanroom quarantine, local Gate 2 harvest).
license: Apache-2.0
compatibility: Antigravity >=2.43, agyis-harness >=2.2
metadata:
  author: "Purrfect Software Limited"
  version: "2.2.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Fleet & Cloud Burst Operations Runbook (`fleet-ops`)

Operational runbook for **Ring 3 (Local 3-Device SSH Fleet single-shot infra ops)** and **Ring 4 (Dual-Surface Cloud Remote Agents + declarative `/ultra` offload)**. For interactive multi-host teams on the shared Fleet Board (`fleet_*` MCP tools, `@mention` wakeups, LAN worktrees), use `/fleet`. Manifest schema, 4-stage recovery, and harvest templates: [references/fleet-manifest-and-harvest.md](references/fleet-manifest-and-harvest.md).

## Table of Contents
1. [Ring 3: Local 3-Device Fleet Lifecycle](#1-ring-3-local-3-device-fleet-lifecycle)
2. [Ring 4: Dual-Surface Cloud Remote Agents and Cleanroom Quarantine](#2-ring-4-dual-surface-cloud-remote-agents-and-cleanroom-quarantine)
3. [Local Gate 2 Harvest, Certification, and Declarative /ultra Routing](#3-local-gate-2-harvest-certification-and-declarative-ultra-routing)
4. [Canonical CLI Palette and Operational Guardrails](#4-canonical-cli-palette-and-operational-guardrails)

## 1. Ring 3: Local 3-Device Fleet Lifecycle

- **User-Owned Manifest (`0600`)**: Run `agyis fleet onboard` (auto-probes local anchor + discovers SSH/Tailscale peers) or `agyis fleet node {discover,add,list,remove,enable,disable,refresh}` to manage `~/.config/agyis/fleet.json` without manual JSON editing (`agyis fleet init` also works). Never commit node aliases, SSH hosts, or credentials to git; declare physical nodes with hardware tags and optional virtual targets.
- **`<500ms` `$0`-Token Status**: `agyis fleet status [--cloud] [--json]` runs parallel ControlMaster SSH probes (reusing `harness.remote`) for reachability, CPU/RAM/GPU/disk, `agy remote-control` daemon state, active LS count, git dirty/branch, and local quota, refreshing `fleet_nodes.json` for the Watchtower Fleet tab.
- **Smart Transport Split (`--mode auto`, D6)**:
  - **`dispatch <node>` & `handoff <node>`**: Default to `visible` (remote `agentapi`/`ConversationService`, auto-fallback to `headless` when no LS is active) so sessions appear natively in Antigravity Mobile **"All devices"** with push alerts. `handoff` reuses D6-sanitized `[CROSSTALK-V1]` batons streamed over SSH stdin (zero remote temp files).
  - **`fanout` & `wait <job-id|group-id>`**: Default to `headless` (`agy -p --output-format stream-json`) tracked in local WAL `~/.local/share/agyis/fleet/jobs.db` for deterministic multi-host dependency barriers and one consolidated Operator Ledger alert.
- **Tiered Pool-Aware Quota Gate (D8)**: `agyis fleet quota [--model <m>]` polls `$0`-token `agy usage --json` before `dispatch`/`fanout`, checking the target pool independently: Gemini `<20%` soft-warns (effort downgrade) / `<5%` blocks; 3P/Claude `<35%` soft-warns / `<15%` blocks unless `--force`. Default to Gemini (**12x–48x** larger pool, `$0` vs `$2.50–$5/M` cache writes); reserve 3P for explicit operator requests or surgical single-agent tasks when 3P `>=35%`.
- **Workstation Hygiene**: Sync branches safely with `agyis fleet sync-git <node> [--worktree <name>]`, prevent suspend during long runs via `agyis fleet keepawake <node> [--minutes 120]` (`systemd-inhibit`), triage outages via `agyis fleet recover <node>` (4-stage `ssh_controlmaster`, `host_health`, `git_worktrees`, `antigravity_daemons`), and inspect disabled-by-default Desktop sidecars with `agyis fleet sidecar {status,install}`.

## 2. Ring 4: Dual-Surface Cloud Remote Agents and Cleanroom Quarantine

- **Hard Cleanroom Quarantine Gate (D11 — Mandatory Pre-Flight)**: Ring 4 refuses any repository containing tracked `.dirtyroom/`, `data/telemetry.db`, `.env*` (`.env.example`/templates allowed), private keys (`*.pem`, `*.key`, `id_rsa`, `id_ed25519`), or active `PSL-RE-001` workspace metadata/tags. Never upload proprietary binaries or private keys to cloud sandboxes.
- **Surface 4A — Native App/Mobile/Web Remote Agents**: Run `agyis onboard --remote-agent [--emit-4b-hooks]` to run the cleanroom gate, audit `<=24 KiB` cloud-safe rules/skills (flagging local absolute home paths and `stdio` MCPs), and generate `.agents/environment.json` (toolchain install + pure-stdlib `agyis` CLI bootstrap so `agyis code`/`test`/`verify`/`audit aff`/`rules --lint` run inside cloud sandboxes). Monitor 4A sessions with `agy agentview --remote-agent` or `agyis fleet status --cloud`.
- **Surface 4B — Programmatic Cloud Burst (`gemini-api`)**: Run `agyis fleet dispatch --cloud --prompt "<task>" [--max-tokens 150000]` wrapping `gemini-api agent run --body` (`antigravity-preview-09-2026`, background JSON) with a hard `max_total_tokens` cost fence, 7-day warm `environment_id` reuse, `--network-allowlist`/`--airgap`, optional snake_case `.agents/hooks.json`, and local WAL `jobs.db` tracking.

## 3. Local Gate 2 Harvest, Certification, and Declarative /ultra Routing

- **Local Gate 2 & GPG Merge (D12)**: Cloud sandboxes never hold GPG or production credentials and never auto-merge. Always land Ring 4 output as a Draft PR, remote branch, or tarball and run `agyis fleet harvest <pr|job-id>`:
  1. Fetches the cloud branch/diff/tarball (rejecting path traversal) into an isolated local review `git worktree` (leaving main working tree untouched).
  2. Runs local verification: `agyis audit aff --strict-no-baseline --tests`, `agyis verify --anti-synthetic`, and `agyis audit certify` (Gate 2).
  3. Writes an Operator Ledger for one-tap Desktop/Mobile approval and prints exact local GPG-signed merge steps (`git merge --no-ff -S`).
- **Declarative `/ultra` Virtual Target Routing (D7)**: Declare optional virtual targets (`cloud:remote-agent`, `cloud:gemini-api`, `storage:rclone`, `compute:colab-mcp`) in `~/.config/agyis/fleet.json` so `agyis fleet route <task-type>` picks between local physical nodes and cloud/offload surfaces while keeping repo tooling 100% generic.

## 4. Canonical CLI Palette and Operational Guardrails

```bash
agyis fleet onboard [--all --yes|--hosts a,b --yes|--dry-run] [--json]
agyis fleet node {discover,add,list,remove,enable,disable,refresh} [--json]
agyis fleet init && agyis fleet status [--cloud] [--json]
agyis fleet exec <node> -- "<cmd>" && agyis fleet quota [--json]
agyis fleet dispatch <node> --prompt "<task>" [--mode auto|visible|headless]
agyis fleet offload <task-type> --prompt "<task>" [--execute]
agyis fleet fanout --nodes <n1,n2> --tasks "<task>" && agyis fleet wait <group-id>
agyis fleet handoff <node> --brief "<summary>" [--cid <id>] [--include-checkpoint]
agyis fleet sync-git <node> [--worktree <name>] && agyis fleet keepawake <node> [--minutes 120]
agyis fleet recover <node> && agyis fleet route <task-type> && agyis fleet sidecar status
agyis onboard --remote-agent [--emit-4b-hooks] [--dry-run]
agyis fleet cloud-status [--repo .] [--json]
agyis fleet dispatch --cloud --prompt "<task>" --max-tokens 150000
agyis fleet harvest <pr|job-id> [--json]
```
- **Zero-Polling & Single-Host Boundary**: Never poll `status`/`wait` in tight loops; keep single-host cross-thread operations strictly in Ring 2 (`crosstalk`, zero-SSH), use `/fleet` (`fleet_*` MCP) for interactive multi-host teams, and escalate to Ring 3/4 infra ops only when multi-device or cloud burst capacity is needed.
