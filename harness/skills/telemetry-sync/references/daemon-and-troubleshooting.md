<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Telemetry Sync Daemon, Invariants & Troubleshooting Reference

Extended operational recipes supporting `telemetry-sync`.

## 1. Unidirectional, Dry-Run & Systemd Daemon Recipes
```bash
agyis sync --push [--dry-run]
agyis sync --pull [--dry-run]
agyis sync --pull --developer <github-handle> [--dry-run]
agyis sync --pull --all [--since 2026-01-01T00:00:00Z] [--dry-run]
agyis sync --watch --interval 10.0

# Production systemd user service
mkdir -p ~/.config/systemd/user
agyis sync --systemd > ~/.config/systemd/user/agyis-sync.service
systemctl --user daemon-reload
systemctl --user enable --now agyis-sync.service
systemctl --user status agyis-sync.service
```

## 2. Architectural Invariants
- **Centralized WAL Factory (`ADR-014`, `ADR-030`)**: All SQLite connections use `harness.telemetry.db.get_db_connection(db_file)` with `PRAGMA journal_mode = WAL` and `PRAGMA busy_timeout = 30000`.
- **Network-Lock Decoupling**: Never hold SQLite connections open across HTTP calls (`urllib.request.urlopen`); read/ingest in bounded atomic transactions.
- **Delta Watermark Purity**: Pull watermarks filter `WHERE origin_developer != 'local'` so locally pushed sessions never mask remote deltas.
- **Transient Retry**: Backoff (`AGYIS_RETRY_BACKOFF`, default `1.0s`, max 3 attempts) on HTTP `502`/`503`/`504` and `URLError`; fail fast on `400`/`401`/`403`.
- **Hermetic Tests (`ADR-015`)**: Telemetry unit tests run strictly offline in `tempfile.TemporaryDirectory()` under `1.0s`.

## 3. Failure Recovery Matrix
- **HTTP 401 Unauthorized**: Expired/missing GitHub PAT -> `agyis auth status && agyis auth login --gh && agyis sync --dry-run`.
- **HTTP 403 Forbidden**: Authenticated user lacks `<github-org>` membership -> verify org membership with admin.
- **Connection / DNS Failure**: Probe `curl -sS <telemetry-hub-url>/api/v1/health`, inspect `$AGYIS_SYNC_ENDPOINT` and `~/.config/agyis/config.json`.
