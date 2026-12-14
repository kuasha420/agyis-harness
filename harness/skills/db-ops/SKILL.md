---
name: db-ops
description: Non-interactive PostgreSQL, SQLite, and Docker database diagnostics, lock triage, WAL vacuuming, and port 5432 collision rebinding.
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

# PSL Database Operations: PostgreSQL, SQLite & Docker Runbook

Tool-native runbook for non-interactive database querying, connection pool saturation triage, lock resolution, SQLite WAL maintenance, and host port 5432 collision remediation.

## Table of Contents
1. [Non-Interactive CLI Invocation Invariant](#1-non-interactive-cli-invocation-invariant)
2. [PostgreSQL and SQLite Diagnostics](#2-postgresql-and-sqlite-diagnostics)
3. [Docker Inspection and Port 5432 Remediation](#3-docker-inspection-and-port-5432-remediation)
4. [Tiered Native UX and Surface Adaptation](#4-tiered-native-ux-and-surface-adaptation)

## 1. Non-Interactive CLI Invocation Invariant

Never launch interactive pagers (`less`, `more`) or TTY prompts. Fail fast on errors:
- **PostgreSQL (`psql`)**: Always pass `-X -v ON_ERROR_STOP=1` (add `-A -t -q` for machine pipelines and `PGCONNECT_TIMEOUT=5`):
  ```bash
  PGCONNECT_TIMEOUT=5 psql -X -v ON_ERROR_STOP=1 -U <user> -h localhost -d <dbname> -c "<SQL_QUERY>"
  ```
- **SQLite (`sqlite3`)**: Always pass `-bail -batch` (add `-header -column` for tabular inspection):
  ```bash
  sqlite3 -bail -batch -header -column /path/to/db.sqlite "<SQL_QUERY>"
  ```

## 2. PostgreSQL and SQLite Diagnostics

- **Connection Pool Saturation**: Query `pg_stat_activity` vs `current_setting('max_connections')::int` and group by `state`:
  ```sql
  SELECT state, count(*) FROM pg_stat_activity GROUP BY state ORDER BY count(*) DESC;
  ```
- **Blocking Locks & Cancellation**: Join `pg_catalog.pg_locks` with `pg_stat_activity` (full SQL in [Extended SQL & Port-Scan Snippets](references/diagnostic-queries.md#1-postgresql-active-locks--blocking-queries)). Attempt `SELECT pg_cancel_backend(<pid>);` (SIGINT) before `pg_terminate_backend(<pid>)` (SIGTERM). Reclaim bloat via `VACUUM ANALYZE <table>;`.
- **SQLite WAL, Integrity & Vacuum**:
  ```bash
  sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA wal_checkpoint(TRUNCATE);"
  sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA integrity_check; PRAGMA foreign_key_check;"
  sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA busy_timeout = 5000; VACUUM;"
  ```

## 3. Docker Inspection and Port 5432 Remediation

- **No Pseudo-TTY**: Never use `docker exec -it` in automated subagents; use `docker exec -i <container> psql -U <user> -d <db> -X -v ON_ERROR_STOP=1 -c "<SQL>"`, and bound logs with `docker logs --tail 100 --timestamps <container>`.
- **Automated Port 5432 Collision Rebinding**: Instead of killing unrelated host services, discover a free port (`5432–5442`) and rebind `.env` (`POSTGRES_PORT`, `DATABASE_URL`) preserving credentials and comments:
  ```bash
  python3 harness/skills/db-ops/scripts/detect_port_collision.py --check --json
  python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env
  ```
  See [Docker & Port 5432 Remediation Reference](references/docker-and-port-remediation.md) for container attribution and `docker-compose.yml` mappings.

## 4. Tiered Native UX and Surface Adaptation

Surface database lock triage, WAL health, and port-rebind results using `harness.ux`:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[.env](file:///.../.env)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode lock & port summary (`Engine \| Port \| State`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
