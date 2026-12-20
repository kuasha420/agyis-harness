---
name: telemetry-sync
description: Bi-directional telemetry SQLite replication, cross-device developer pulls, dry-run previews, watch/systemd daemons, and hub triage.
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

# Agyis Telemetry Sync: Hub Replication, Multi-Device Federation & Daemon Runbook

Standardized workflows for bi-directional telemetry SQLite replication, cross-device developer pulls, authenticated dry-runs, watch daemons, and systemd services against the central telemetry hub (`<telemetry-hub-url>`). See [Daemon, Invariants & Troubleshooting](references/daemon-and-troubleshooting.md).

## Table of Contents
1. [Canonical Sync and Daemon Workflows](#1-canonical-sync-and-daemon-workflows)
2. [Architectural Invariants and Troubleshooting](#2-architectural-invariants-and-troubleshooting)

## 1. Canonical Sync and Daemon Workflows

```bash
# Bi-directional extract + sync
agyis audit extract && agyis sync

# Cross-device developer pull & fleet-wide delta pull
agyis sync --pull --developer <github-handle> [--dry-run]
agyis sync --pull --all [--since 2026-01-01T00:00:00Z] [--dry-run]

# Unidirectional push/pull & authenticated dry-run preview
agyis sync --push [--dry-run]
agyis sync --dry-run

# Watch daemon & systemd user unit
agyis sync --watch --interval 10.0
agyis sync --service install && agyis sync --service status
```

## 2. Architectural Invariants and Troubleshooting

- **WAL & Network-Lock Decoupling (`ADR-014`, `ADR-030`)**: All SQLite connections go through `harness.telemetry.db.get_db_connection()` (`WAL`, `busy_timeout = 30000`) and are NEVER held open across remote HTTP requests (`urllib.request.urlopen`).
- **Watermark Purity & Retry**: Pull watermarks filter `WHERE origin_developer != 'local'` so local pushes never mask remote deltas; HTTP `502`/`503`/`504` and `URLError` retry up to 3x (`AGYIS_RETRY_BACKOFF`, default `1.0s`), while `400`/`401`/`403` fail fast.
- **Triage Quick-Fix**:
  - **HTTP 401**: Run `agyis auth status`, then `agyis auth login --gh && agyis sync --dry-run`.
  - **HTTP 403**: Verify `<github-org>` GitHub organization membership.
  - **DNS / Connectivity**: Probe `curl -sS <telemetry-hub-url>/api/v1/health` and inspect `$AGYIS_SYNC_ENDPOINT` / `~/.config/agyis/config.json` (details in [references/daemon-and-troubleshooting.md](references/daemon-and-troubleshooting.md)).
