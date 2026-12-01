---
name: db-ops
description: >-
  Standardized database diagnostic and inspection runbook for PostgreSQL, SQLite, and Docker instances.
  Use when diagnosing connection pool saturation, deadlocks, long-running queries, vacuuming and WAL maintenance,
  running hermetic migrations, or executing non-interactive database CLI invocations without terminal hangs.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# PSL Database Operations: PostgreSQL, SQLite & Docker Runbook

This skill establishes empirical, tool-native runbooks for database diagnostics, connection pool triage, non-interactive CLI querying, and lock resolution across local and containerized environments.

## Table of Contents
1. [Non-Interactive CLI Invocation Invariant](#1-non-interactive-cli-invocation-invariant)
2. [PostgreSQL Diagnostics and Lock Resolution](#2-postgresql-diagnostics-and-lock-resolution)
3. [SQLite Diagnostics and WAL Maintenance](#3-sqlite-diagnostics-and-wal-maintenance)
4. [Docker Containerized Database Inspection](#4-docker-containerized-database-inspection)
5. [Tiered Native UX and Surface Adaptation](#5-tiered-native-ux-and-surface-adaptation)

---

## 1. Non-Interactive CLI Invocation Invariant

### Invariant: Zero Terminal Pagers & Fail-Fast Execution
Never execute raw interactive database commands that launch interactive pagers (`less`, `more`) or wait for user keyboard input. Always pass non-interactive flags, stop on error, and output machine-readable formats.

### 1.1 PostgreSQL (`psql`) Non-Interactive Pattern
Always specify:
- `-X` (`--no-psqlrc`): Avoid executing user rc files.
- `-v ON_ERROR_STOP=1`: Immediately return non-zero exit code on SQL error.
- `-A` (`--no-align`): Unaligned table output without trailing space padding.
- `-t` (`--tuples-only`): Print rows only without headers/footers for script pipelines.
- `-q` (`--quiet`): Suppress welcome banner and row count notifications.

```bash
# Formatted diagnostic query
psql -X -v ON_ERROR_STOP=1 -U <user> -d <dbname> -c "<SQL_QUERY>"

# Non-interactive query with explicit timeout
PGCONNECT_TIMEOUT=5 psql -X -v ON_ERROR_STOP=1 -U <user> -h localhost -d <dbname> -c "<SQL_QUERY>"
```

### 1.2 SQLite (`sqlite3`) Non-Interactive Pattern
Always specify `-bail` (exit on first error) and `-batch` (disable interactive features):
```bash
# Non-interactive column query with header
sqlite3 -bail -batch -header -column /path/to/db.sqlite "<SQL_QUERY>"

# Fast table list / schema inspection
sqlite3 -bail -batch /path/to/db.sqlite ".schema <table_name>"
```

---

## 2. PostgreSQL Diagnostics and Lock Resolution

### 2.1 Connection Pool Saturation Triage
Inspect current active connections, connection states, and connection limit:
```sql
-- Check total connections vs max_connections
SELECT 
    count(*) AS current_connections,
    current_setting('max_connections')::int AS max_connections,
    round((count(*)::numeric / current_setting('max_connections')::numeric) * 100, 2) AS utilization_pct
FROM pg_stat_activity;

-- Breakdown by connection state and client
SELECT state, count(*) 
FROM pg_stat_activity 
GROUP BY state 
ORDER BY count(*) DESC;
```

### 2.2 Active Locks & Long-Running Blocking Queries
Identify blocking transactions and blocked victims by joining `pg_catalog.pg_locks` against `pg_catalog.pg_stat_activity` on ungranted locks (`WHERE NOT blocked_locks.granted`):
- See the ready-to-run blocking lock SQL query in **[Extended SQL & Port-Scan Snippets](references/diagnostic-queries.md#1-postgresql-active-locks--blocking-queries)**.

### 2.3 Graceful vs. Hard Backend Termination
Always attempt graceful query cancellation before terminating server connections:
```bash
# 1. Graceful query cancellation (sends SIGINT to backend)
psql -X -v ON_ERROR_STOP=1 -c "SELECT pg_cancel_backend(<blocking_pid>);"

# 2. Hard backend termination (sends SIGTERM to backend if unresponsive)
psql -X -v ON_ERROR_STOP=1 -c "SELECT pg_terminate_backend(<blocking_pid>);"
```

### 2.4 Table Bloat & Vacuuming
Inspect tables requiring maintenance and execute vacuuming safely:
```bash
# Vacuum analyze specific table (reclaims space, updates planner statistics)
psql -X -v ON_ERROR_STOP=1 -c "VACUUM ANALYZE <table_name>;"
```

---

## 3. SQLite Diagnostics and WAL Maintenance

### 3.1 Write-Ahead Log (WAL) Checkpointing
When SQLite WAL files (`<db>.sqlite-wal`) grow excessively:
```bash
# Truncate WAL log file back to zero bytes
sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA wal_checkpoint(TRUNCATE);"
```

### 3.2 Integrity and Foreign Key Verification
Verify database structure and relational invariants:
```bash
# Quick integrity verification
sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA integrity_check;"

# Foreign key constraints validation
sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA foreign_key_check;"
```

### 3.3 Database Compaction & Timeout Configuration
Rebuild database file to reclaim unallocated pages and prevent busy lockouts:
```bash
# Set 5-second busy timeout to avoid immediate lock errors
sqlite3 -bail -batch /path/to/db.sqlite "PRAGMA busy_timeout = 5000; VACUUM;"
```

---

## 4. Docker Containerized Database Inspection

When databases run inside local or remote Docker containers:

### 4.1 Non-Interactive Docker CLI Exec Invariant
Never use `docker exec -it` in automated subagents (the `-t` allocates a pseudo-TTY which breaks pipe buffers and causes hangs). Always use `docker exec -i` or omit `-t`:
```bash
# Query PostgreSQL container non-interactively
docker exec -i <container_name> psql -U <user> -d <dbname> -X -v ON_ERROR_STOP=1 -c "<SQL_QUERY>"

# Execute script file into PostgreSQL container
docker exec -i <container_name> psql -U <user> -d <dbname> -X -v ON_ERROR_STOP=1 < migration.sql
```

### 4.2 Database Container Log Inspection
Bounded tail inspection of database container engine logs:
```bash
docker logs --tail 100 --timestamps <container_name>
```

### 4.3 Container Health & Port Bindings Probe
```bash
docker inspect --format='{{json .NetworkSettings.Ports}}' <container_name>
docker inspect --format='{{.State.Health.Status}}' <container_name> 2>/dev/null || echo "No healthcheck"
```

### 4.4 Host Port 5432 Collision Probing Across Containers & Processes
When spinning up PostgreSQL containers or running local database migrations, host port 5432 may be held by a foreign Docker container or host process.

1. **Non-Blocking Socket Probe**:
```bash
python3 -c "import socket; s = socket.socket(); s.settimeout(0.5); print('OCCUPIED' if s.connect_ex(('127.0.0.1', 5432)) == 0 else 'UNBOUND')"
```

2. **Docker Container Attribution**:
Probe published port 5432 across all local containers:
```bash
docker ps --filter "publish=5432" --format "table {{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"
```
Inspect compose project working directory labels to determine ownership:
```bash
docker ps --filter "publish=5432" --format '{{.Names}}: {{.Labels}}'
```

3. **Host Process Fallback**:
If port 5432 is occupied but no Docker container is returned:
```bash
lsof -i :5432 || ss -tulpn "sport = :5432"
```

### 4.5 Dynamic Free Port Discovery & .env DATABASE_URL Re-binding
When port 5432 is occupied by an unrelated foreign container, dynamically discover the first available port in the 5432–5442 range and re-bind local configurations:

1. **Scan Free Candidate Port (5432–5442)**: Use `detect_port_collision.py --find-free` (Section 4.6) or see the standalone Python socket probe in [Extended SQL & Port-Scan Snippets](references/diagnostic-queries.md).

2. **Re-bind `docker-compose.yml` and `.env`**:
- In `docker-compose.yml`: map `${POSTGRES_PORT:-5433}:5432`.
- In `.env`: update `POSTGRES_PORT` and `DATABASE_URL` with the discovered free port while preserving credentials, path, query parameters, and surrounding comments.

### 4.6 Automated Diagnostic Script (`detect_port_collision.py`)
Use the automated, standalone, zero-dependency collision detection script:

```bash
# Check port 5432 collision status (returns UNBOUND, SELF_OWNED, or FOREIGN_COLLISION)
python3 harness/skills/db-ops/scripts/detect_port_collision.py --check

# Structured JSON output for automated pipelines
python3 harness/skills/db-ops/scripts/detect_port_collision.py --check --json

# Find first free candidate port (5432–5442)
python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free

# Re-bind local .env file preserving URL query params, passwords, and comments
python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env
```

---

## 5. Tiered Native UX and Surface Adaptation

Surface database lock triage, WAL health, and port-rebind results using `harness.ux`:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[.env](file:///.../.env)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode lock & port summary (`Engine \| Port \| State`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
