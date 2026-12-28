<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Fleet Manifest Schema, Recovery Ladder & Ring 4 Harvest Reference

Reference material supporting `fleet-ops` (`SKILL.md`). All examples use generic placeholders (`ADR-014`) and conform strictly to `harness/fleet/manifest.py` (`manifest_from_dict()`).

## 1. User-Owned `~/.config/agyis/fleet.json` (`0600`) Template

Store strictly in user config (`chmod 0600`), never inside tracked repository trees (`VALID_NODE_ROLES`: `anchor`, `worker`, `compute`, `handheld`, `mobile_companion` — `"anchor"` is the backward-compatible wire role key for the local coordinator host):

```json
{
  "schema_version": 1,
  "anchor": "anchor",
  "nodes": [
    {
      "alias": "anchor",
      "ssh_host": "localhost",
      "role": "anchor",
      "hardware_tags": ["desktop", "gpg-signer"],
      "repo_roots": ["~/Dev"],
      "enabled": true,
      "is_local": true
    },
    {
      "alias": "worker-gpu",
      "ssh_host": "worker-gpu.lan",
      "role": "worker",
      "hardware_tags": ["cuda", "ram_gb:32"],
      "repo_roots": ["~/Dev"],
      "enabled": true,
      "is_local": false
    },
    {
      "alias": "handheld",
      "ssh_host": "handheld.lan",
      "role": "handheld",
      "hardware_tags": ["vulkan", "portable"],
      "repo_roots": ["~/Dev"],
      "enabled": true,
      "is_local": false
    }
  ],
  "virtual_targets": [
    {
      "target_id": "cloud:remote-agent",
      "kind": "cloud",
      "surface": "4a",
      "capabilities": ["cloud", "async", "pr_triage", "mobile", "swarm"],
      "config": { "billing_pool": "shared_account" },
      "enabled": true
    },
    {
      "target_id": "cloud:gemini-api",
      "kind": "cloud",
      "surface": "4b",
      "capabilities": ["cloud", "programmatic", "background", "ci", "airgap"],
      "config": { "agent": "antigravity-preview-09-2026" },
      "enabled": true
    },
    {
      "target_id": "storage:rclone",
      "kind": "storage",
      "surface": "rclone",
      "capabilities": ["storage", "bulk_sync", "archive", "backup"],
      "config": { "remote_name": "" },
      "enabled": false
    },
    {
      "target_id": "compute:colab-mcp",
      "kind": "compute",
      "surface": "colab-mcp",
      "capabilities": ["gpu", "cuda", "tpu", "ml", "train", "inference"],
      "config": { "accelerator": "auto" },
      "enabled": false
    }
  ]
}
```

## 2. Ring 3 4-Stage Outage Recovery (`agyis fleet recover <node>`)

1. **Stage 1 — `ssh_controlmaster`**: Verify SSH reachability with bounded timeout and retry after cleaning stale `~/.cache/agyis/ssh/cm_*` master sockets.
2. **Stage 2 — `host_health`**: Inspect remote uptime, memory, and disk headroom.
3. **Stage 3 — `git_worktrees`**: Inspect dirty worktrees and stale `.git/index.lock` files before syncing branches (`agyis fleet sync-git <node> --worktree <name>`).
4. **Stage 4 — `antigravity_daemons`**: Verify `agy-remote-control` daemon state and active Language Server count (`NO_ACTIVE_LS` falls back automatically to `headless` `agy -p`).

## 3. Ring 4 Local Gate 2 Harvest Checklist (`agyis fleet harvest <pr|job-id>`)

1. Confirm cleanroom pre-flight passed during `agyis onboard --remote-agent` (no `.dirtyroom/`, `data/telemetry.db`, `.env*`, private keys, or `PSL-RE-001` files uploaded).
2. Run `agyis fleet harvest <pr|job-id>` on the local coordinator host to materialize an isolated review `git worktree` (tarball entries are path-traversal checked; main checkout stays untouched).
3. Verify Gate 2 outputs in the Operator Ledger:
   - `agyis audit aff --strict-no-baseline --tests` (`100.0/100`)
   - `agyis verify --anti-synthetic` (`0` hard rejections, `0` warnings)
   - `agyis audit certify` (independent signed verdict)
4. After operator approval (Desktop or Antigravity Mobile `Proceed`), perform local GPG-signed merge (`git merge --no-ff -S <harvest-branch>`) strictly on the local coordinator host.

## 4. Automated Fleet Node Onboarding (`agyis fleet onboard` & `agyis fleet node`)

Standalone onboarding removes manual `fleet.json` editing and works for both interactive humans and non-blocking AI agents (zero Turn-0 MCP schema overhead; Knot Mesh remains an optional Layer 1/2 convenience bridge on the same schema):

- **Interactive Human Mode (TTY)**:
  - `agyis fleet onboard`: auto-bootstraps a `0600` manifest with the local anchor, discovers SSH config (`Include`-safe, skips wildcards & git forges) and optional Tailscale peers (`1.5s` fail-open), probes OS/arch/CPU/RAM/GPU/`agy`/`agentapi`/`agyis` in parallel, renders a numbered picker (`1,2`, `all` [default], `none`/`q`, or direct `user@host`), and atomically upserts selected nodes.
  - `agyis fleet node add [target]`: probes and upserts a single node (or opens the picker when omitted on a TTY).
- **Non-Blocking Agent Mode (`--json` / `--yes` / `--dry-run` / non-TTY)**:
  - `agyis fleet node discover [--ssh-config PATH] [--include-forges] [--no-tailscale] [--no-probe] [--discover-repos] [--timeout 5] [--manifest PATH] [--json]`
  - `agyis fleet onboard --dry-run --json` (discovers & probes without writing disk)
  - `agyis fleet onboard --all --yes --json` or `--hosts node-a,node-b --yes --json`
  - `agyis fleet node add <target> [--alias NAME] [--role ROLE] [--tags TAGS] [--repo PATH] [--port PORT] [--discover-repos] [--no-probe] [--yes] [--dry-run] [--manifest PATH] [--timeout 8] [--json]`
  - `agyis fleet node list [--manifest PATH] [--json]`
  - `agyis fleet node remove <alias> [--yes] [--manifest PATH] [--json]` (refuses removing local anchor)
  - `agyis fleet node enable|disable <alias> [--manifest PATH] [--json]`
  - `agyis fleet node refresh [alias] [--all] [--discover-repos] [--manifest PATH] [--timeout 8] [--json]`

Safety guarantees: never reads private key files (tracks `IdentityFile` presence only), never mutates remote hosts automatically (emits `next_steps` / read-only `bootstrap_command` when `agyis` or `agy` is absent), and preserves existing custom tags, `repo_roots`, and `virtual_targets` on every upsert/refresh.
