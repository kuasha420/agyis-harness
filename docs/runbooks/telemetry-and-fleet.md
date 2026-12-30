---
title: Telemetry Setup, Background Daemon & Fleet Sync Runbook
description: Human operator runbook for installing agyis-harness globally, optional self-hosted telemetry hub authentication, background sync daemon management, and multi-device SSH/fleet verification.
version: 2.2.0-rc12
last_updated: 2026-12-29
target_audience: [developer, operator]
related_adrs: [ADR-014, ADR-015, ADR-027, ADR-030]
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Telemetry Setup, Background Daemon & Fleet Sync Runbook

This human operator runbook covers workstation installation, local transcript harvesting, optional self-hosted telemetry hub authentication, background daemon setup, and multi-device fleet verification for `agyis-harness`.

> **Autonomous Agent Reference**: Non-interactive `--json` agent execution loops and SQLite WAL/watermark invariants live in [`telemetry-sync`](../../harness/skills/telemetry-sync/SKILL.md) and [`remote-ops`](../../harness/skills/remote-ops/SKILL.md). External multi-node mesh tooling (`knot-mesh`) is maintained separately at `gh:kuasha420/knot-mesh` and is not required for standalone `agyis` telemetry or SSH operations.

---

## 1. Prerequisites & Global Installation

Standalone local telemetry (`agyis audit extract` and `agyis audit`) works completely offline with zero remote server or GitHub organization setup. Configure hub credentials only if you operate a self-hosted or team telemetry gateway:

| Requirement | Minimum Version | Verification Command | Notes |
| :--- | :--- | :--- | :--- |
| **Python** | CPython >= 3.12 | `python3 --version` | Standard library only; `uv` auto-provisions hermetic CPython `>=3.12` if system Python is older. |
| **Git** | 2.38+ | `git --version` | Worktree and sparse-checkout support. |
| **GitHub CLI (`gh`)** *(Optional)* | 2.30+ | `gh auth status` | Optional; needed only if your self-hosted telemetry hub gates access via GitHub org `read:org`. |
| **Antigravity Transcripts** | Active install | `ls ~/.gemini/antigravity/brain/` | Local conversation artifacts live here. |
| **Hub Reachability** *(Optional)* | Outbound HTTPS | `curl -sS https://<your-telemetry-hub>/api/v1/health` | Expected status: `{"status":"ok",...}` when running a remote hub. |

If your optional team telemetry hub requires GitHub org verification, refresh scopes first:

```bash
gh auth refresh -h github.com -s read:org
```

Install globally via the verified POSIX installer (matching [`INSTALL.md`](../../INSTALL.md)) or `uv tool install`, then register surfaces and reload Desktop:

```bash
# Recommended: verified SHA256SUMS.txt POSIX installer (add --yes in non-TTY agent shells if uv is missing)
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh

# Or manual uv fallback (zero curl | sh)
uv tool install --python ">=3.12" git+https://github.com/kuasha420/agyis-harness.git
agyis install --global --all-surfaces
which agyis
```

*(From a local source checkout, `./agyis install --global --wheel --all-surfaces` builds a frozen wheel; `--wheel` is source-checkout only and automatically falls back to `--copy` on packaged wheel installs. **Reload Antigravity Desktop** (`Cmd/Ctrl+Shift+P` → **Reload Window**) after install. If `agyis` is missing from `$PATH`, run `uv tool update-shell` or add `export PATH="$HOME/.local/bin:$PATH"`. Upgrading from a legacy `psl` install? Run `agyis doctor --heal` to migrate `~/.config/psl` to `~/.config/agyis` and clean up stale `~/.local/bin/psl` shims. Once installed, run `agyis upgrade` — with `--check`, `--channel auto|stable|rc|dev`, `--plugins`, `--auto`, `--rollback`, or `--service {install,status,start,stop,restart,uninstall}` — for verified `SHA256SUMS.txt` releases, rollback from `~/.local/share/agyis/upgrade_history.json`, or daily background timers on Linux systemd / macOS LaunchAgent `com.agyis.upgrade`.)*

---

## 2. Optional Self-Hosted Hub Auth, Privacy & Denylists

Skip this section if you only run local SQLite audits (`agyis audit`). When syncing across workstations through a self-hosted or team telemetry hub (remote endpoints must use `https://`; `http://` is restricted to loopback `localhost` / `127.0.0.1` dev hubs), authenticate once via your GitHub CLI session (or pass a PAT over stdin in headless environments):

```bash
agyis auth login --gh --endpoint https://<your-telemetry-hub>
agyis auth status
```

To target a local loopback development hub for a single repository without modifying global user config:

```bash
cd /path/to/<project-repo>
agyis auth login --endpoint http://127.0.0.1:8000 --workspace
```

*(Workspace config `<project>/.agyis/config.json` overrides `~/.config/agyis/config.json`.)*

### Client-Side Sanitization & Denylist Filtering

Before any session leaves your workstation, `harness/telemetry/redaction.py` strips tokens, credentials, and private home paths. To exclude confidential client or personal directories completely, add glob patterns to `~/.config/agyis/config.json`:

```json
{
  "endpoint": "https://<your-telemetry-hub>",
  "denylist": [
    "*/<confidential-client>/*",
    "*/personal-finances/*",
    "*/sandbox-temp/*"
  ]
}
```

---

## 3. Harvesting & Syncing Local Telemetry

**`agyis sync` runs in local-only mode out of the box** (no remote Hub required). Ingest local Antigravity transcripts into the canonical `~/.local/share/agyis/telemetry.db` (`AGYIS_TELEMETRY_DB` override), preview the payload, and push in reverse-proxy-safe batches ($\le 10$ sessions or $\le 2,500$ steps per HTTP chunk) only when a remote Hub endpoint is configured:

```bash
# 1. Harvest local transcripts into SQLite
agyis audit extract

# 2. Validate credentials and pending push/pull counts without mutating remote state
agyis sync --dry-run

# 3. Execute bi-directional sync (pushes local pending sessions, then pulls remote deltas)
agyis sync
```

Common selective flags for operators:

```bash
agyis sync --push                                  # Push local sessions only
agyis sync --pull --developer <developer-handle>   # Pull your sessions from other workstations
agyis sync --pull --all --since 2026-01-01T00:00:00Z # Pull fleet corpus delta from timestamp
agyis sync --interactive                           # Inspect sessions interactively before upload
agyis sync --session-id <conversation-id>          # Sync a single conversation ID
```

---

## 4. Background Sync Daemon (`agyis sync --service`)

On **Linux** (systemd user session) and **macOS** (LaunchAgent `com.agyis.sync` with headless `user/<uid>` fallback), enable automated background synchronization instead of running `agyis sync` manually. `--service install` writes, enables, **and starts** the daemon immediately (local-only mode unless a remote Hub is configured):

```bash
agyis sync --service install    # Installs, enables, AND starts agyis-sync.service (Linux) or com.agyis.sync (macOS)
agyis sync --service status     # Shows service health and recent logs (--json supported)
agyis sync --service restart    # Restarts the background sync service cleanly
agyis sync --service start      # Starts the background sync service if stopped
agyis sync --service stop       # Stops the daemon
agyis sync --service uninstall  # Stops, disables, and removes the unit/plist file
```

For containers or headless shells without systemd or launchd, emit a unit template or run a foreground watch loop:

```bash
agyis sync --systemd
agyis sync --watch --interval 10.0
```

> **SSH / tmux Systemd Tip**: On Linux, if `--service status` reports `Failed to connect to bus`, export `XDG_RUNTIME_DIR="/run/user/$(id -u)"` and re-run.

---

## 5. Multi-Device Fleet Sync Verification

Onboard and manage standalone Ring 3 SSH nodes across **Linux, macOS Apple Silicon, and Windows 11** with **zero `knot-mesh` dependency** (fail-open LAN mDNS/Bonjour + SSH diagnostics), then verify telemetry & harness health over ControlMaster SSH (`ADR-027`):

```bash
# Standalone Ring 3 node onboarding & management (zero knot-mesh required)
agyis fleet onboard
agyis fleet node {discover,add,list,remove,enable,disable,refresh}

# Check and sync a specific remote workstation via ControlMaster SSH (ADR-027)
agyis remote exec <target-node> "agyis upgrade && agyis sync"
agyis remote exec <target-node> "agyis status"
agyis remote triage <target-node>

# Optional Layer 1/2 bridge: if using external knot-mesh (gh:kuasha420/knot-mesh), broadcast across nodes:
# knot exec --all "agyis upgrade && agyis sync"
```

Confirm workstation readiness locally after syncing:

```bash
agyis doctor   # Audits 3-tier runtime matrix, 8 hook runner targets & port 5432 collisions
agyis status   # Displays harness readiness, active hooks, attention horizon & telemetry stats
```

---

## 6. Configuration Precedence & Environment Overrides

Settings resolve in strict 5-tier order (CLI flags override environment variables, which override workspace `.agyis/config.json`, user `~/.config/agyis/config.json`, and production defaults):

| Environment Variable | Purpose |
| :--- | :--- |
| `AGYIS_SYNC_ENDPOINT` | Self-hosted telemetry hub HTTPS URL (`https://<your-telemetry-hub>`) |
| `AGYIS_TELEMETRY_DB` | Explicit SQLite database path (zero-CWD probing per ADR-030) |
| `AGYIS_DATA_DIR` | XDG data directory override (default `~/.local/share/agyis`) |
| `AGYIS_GEMINI_CONFIG_DIR` | Preferred Antigravity config directory override (default `~/.gemini/config`) |
| `AGYIS_TELEMETRY_CONFIG_DIR` | Preferred telemetry/fleet config directory override (default `~/.config/agyis`) |
| `AGYIS_CONFIG_DIR` | Legacy XDG configuration directory fallback (prefer the two non-colliding vars above) |
| `AGYIS_HARNESS_STATE_DIR` | Runtime hook state override (default `/tmp/agyis_harness_state_{uid}`; lower-priority `PLUGIN_DATA` fallback) |
| `AGYIS_RETRY_BACKOFF` | Initial backoff seconds for transient 502/503/504 retries (`1.0`) |

---

## 7. Operator Troubleshooting & Verification Checklist

| Symptom | Cause | Resolution |
| :--- | :--- | :--- |
| `HTTP 401: Unauthorized` | GitHub PAT missing or expired | Run `agyis auth login --gh --endpoint https://<your-telemetry-hub>` |
| `HTTP 403: Forbidden` | Account lacks configured hub org membership or `read:org` scope | Verify org membership via `gh api user/orgs --jq '.[].login'` and run `gh auth refresh -h github.com -s read:org` |
| `FileNotFoundError` / `0 sessions pushed` | Local SQLite DB has not been populated yet | Run `agyis audit extract` before `agyis sync` |
| `HTTP 413: Request Entity Too Large` | Legacy unchunked client | Run `agyis upgrade` (or `./agyis install --global --wheel` from a source checkout) |
| `database is locked` | Concurrent write outside WAL busy timeout | Wait briefly and retry; WAL mode is managed automatically |
| Local DB / Prisma `P1000` warning in `agyis doctor` | Port `5432` occupied by a foreign container | See [`repo-onboarding.md`](repo-onboarding.md#6-database-port-5432-collision-check-prisma-p1000) |

### Verification Checklist
- [ ] `agyis auth status` confirms active authentication against your self-hosted/team hub (if using remote sync).
- [ ] `agyis sync --dry-run` connects cleanly and previews pending counts without error (if using remote sync).
- [ ] `agyis sync --service status` (or foreground `--watch`) confirms active synchronization.
- [ ] `agyis doctor` and `agyis status` pass cleanly on each synced workstation.
