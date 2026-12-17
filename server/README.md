# Agyis Telemetry Hub Server

Centralized Starlette + PostgreSQL/SQLite telemetry ingestion and delta replication service (ADR-030).

## Configuration

All hub environment variables use the `AGYIS_*` prefix. Legacy `PSL_*` environment variables are **not** silently aliased and cause immediate fail-fast startup/auth errors:

| Legacy Variable (Rejected) | Replacement Variable | Purpose |
| :--- | :--- | :--- |
| `PSL_GITHUB_ORG` | `AGYIS_GITHUB_ORG` | Required GitHub organization for PAT verification |
| `PSL_GITHUB_TEAM` | `AGYIS_GITHUB_TEAM` | Optional GitHub team slug within `AGYIS_GITHUB_ORG` |
| `PSL_CORS_ORIGINS` | `AGYIS_CORS_ORIGINS` | Comma-separated CORS allowlist (empty disables CORS) |
| `PSL_AUTH_CACHE_MAX_ENTRIES` | `AGYIS_AUTH_CACHE_MAX_ENTRIES` | Bounded auth token LRU cache capacity (default `1024`) |
| `PSL_HUB_TEST_AUTH` | `AGYIS_HUB_TEST_AUTH` | Hermetic test auth bypass (`1` in isolated test suites only) |

## Upgrading from v1.x (`PSL_*`)

In addition to renaming the `PSL_*` hub variables above to `AGYIS_*`, v2.x changed the default deployment paths, database credentials, and systemd unit name:

1. **PostgreSQL database & role defaults (`POSTGRES_DB`, `POSTGRES_USER`)**:
   - Defaults changed from `psl_telemetry` / `psl_admin` to `agyis_telemetry` / `agyis_admin`.
   - Existing `pgdata` volumes initialized under v1.x will fail `pg_isready` and hub startup unless you either **pin the existing names in `.env`**:
     ```env
     POSTGRES_DB=psl_telemetry
     POSTGRES_USER=psl_admin
     ```
     or dump and restore your database into `agyis_telemetry` owned by `agyis_admin`.
2. **VPS deployment directory (`DEPLOY_DIR`)**:
   - Default changed from `/opt/psl/telemetry-hub` to `/opt/agyis/telemetry-hub`.
   - Existing VPS deployments must either relocate `/opt/psl/telemetry-hub/server/.env` (and any local state) to `/opt/agyis/telemetry-hub/server/` or explicitly pass `DEPLOY_DIR=/opt/psl/telemetry-hub` to `server/deploy.sh`.
3. **Systemd unit rename**:
   - `psl-telemetry-hub.service` was renamed to `agyis-telemetry-hub.service` (using `WorkingDirectory=/opt/agyis/telemetry-hub/server` and `EnvironmentFile=-/etc/agyis/telemetry-hub.env`). Disable/remove the legacy `psl-telemetry-hub.service` and migrate `/etc/psl/telemetry-hub.env` before enabling `agyis-telemetry-hub.service`.

## Deployment

- `server/deploy.sh <target-host>` syncs `server/`, validates `.env` for unmigrated `PSL_*` keys, builds containers via `server/docker-compose.yml`, and probes `GET /api/v1/health`.
- `server/agyis-telemetry-hub.service` reads `/etc/agyis/telemetry-hub.env` and runs `docker compose -f docker-compose.yml up -d --build --remove-orphans`.
