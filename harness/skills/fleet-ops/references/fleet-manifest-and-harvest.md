<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Fleet Manifest Schema, Recovery Ladder & Ring 4 Harvest Reference

Reference material supporting `fleet-ops` (`SKILL.md`). All examples use generic placeholders (`ADR-014`).

## 1. User-Owned `~/.config/agyis/fleet.json` (`0600`) Template

Store strictly in user config (`chmod 0600`), never inside tracked repository trees:

```json
{
  "schema_version": 1,
  "anchor": "anchor",
  "nodes": [
    {
      "alias": "anchor",
      "ssh_host": "localhost",
      "role": "anchor",
      "tags": ["desktop", "gpg-signer"],
      "repo_root": "~/Dev"
    },
    {
      "alias": "worker-gpu",
      "ssh_host": "worker-gpu.lan",
      "role": "worker",
      "tags": ["cuda", "ram_gb:32"],
      "repo_root": "~/Dev"
    },
    {
      "alias": "handheld",
      "ssh_host": "handheld.lan",
      "role": "controller",
      "tags": ["vulkan", "portable"],
      "repo_root": "~/Dev"
    }
  ],
  "virtual_targets": {
    "cloud:remote-agent": { "surface": "4A", "enabled": true },
    "cloud:gemini-api": { "surface": "4B", "agent": "antigravity-preview-09-2026", "max_total_tokens": 150000 },
    "storage:rclone": { "remote": "cloud-archive:", "enabled": false },
    "compute:colab-mcp": { "accelerator": "L4", "enabled": false }
  }
}
```

## 2. Ring 3 4-Stage Outage Recovery (`agyis fleet recover <node>`)

1. **Stage 1 — Transport & ControlMaster Check**: Verify SSH reachability with bounded `ConnectTimeout` and reset stale `~/.cache/agyis/ssh/cm_*` master sockets if broken.
2. **Stage 2 — Git & Worktree Integrity**: Inspect dirty worktrees and stale `.git/index.lock` files before syncing branches (`agyis fleet sync-git <node> --worktree`).
3. **Stage 3 — Remote Daemon & LS Health**: Verify `agy remote-control` daemon and active Language Server count (`NO_ACTIVE_LS` falls back automatically to `headless` `agy -p`).
4. **Stage 4 — WAL Ledger Reconciliation**: Inspect `~/.local/share/agyis/fleet/jobs.db` via `agyis fleet wait` / `agyis fleet status --json` and fail over pending slices to healthy nodes or Ring 1 local worktrees.

## 3. Ring 4 Local Anchor Harvest & Gate 2 Checklist (`agyis fleet harvest <pr|job-id>`)

1. Confirm cleanroom pre-flight passed during `agyis onboard --remote-agent` (no `.dirtyroom/`, `data/telemetry.db`, `.env*`, private keys, or `PSL-RE-001` files uploaded).
2. Run `agyis fleet harvest <pr|job-id>` on the local Anchor node to materialize an isolated review `git worktree` (tarball entries are path-traversal checked; main checkout stays untouched).
3. Verify Gate 2 outputs in the Anchor Operator Ledger:
   - `agyis audit aff --strict-no-baseline --tests` (`100.0/100`)
   - `agyis verify --anti-synthetic` (`0` hard rejections, `0` warnings)
   - `agyis audit certify` (independent signed verdict)
4. After operator approval (Desktop or Antigravity Mobile `Proceed`), perform local GPG-signed merge (`git merge --no-ff -S <harvest-branch>`) strictly on the Anchor machine.
