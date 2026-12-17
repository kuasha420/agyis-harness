<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# DB-Ops Extended Docker & Port 5432 Remediation Reference

Extended non-interactive container diagnostics and host port collision procedures supporting `db-ops`.

## 1. Non-Interactive Docker CLI & Container Health
Never use `docker exec -it` in automated subagents (`-t` allocates a pseudo-TTY that breaks pipe buffers). Always use `docker exec -i`:
```bash
docker exec -i <container_name> psql -U <user> -d <dbname> -X -v ON_ERROR_STOP=1 -c "<SQL_QUERY>"
docker exec -i <container_name> psql -U <user> -d <dbname> -X -v ON_ERROR_STOP=1 < migration.sql
docker logs --tail 100 --timestamps <container_name>
docker inspect --format='{{json .NetworkSettings.Ports}}' <container_name>
docker inspect --format='{{.State.Health.Status}}' <container_name> 2>/dev/null || echo "No healthcheck"
```

## 2. Host Port 5432 Collision Attribution & Rebinding
1. **Socket Probe**:
   ```bash
   python3 -c "import socket; s = socket.socket(); s.settimeout(0.5); print('OCCUPIED' if s.connect_ex(('127.0.0.1', 5432)) == 0 else 'UNBOUND')"
   ```
2. **Container & Host Attribution**:
   ```bash
   docker ps --filter "publish=5432" --format "table {{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"
   docker ps --filter "publish=5432" --format '{{.Names}}: {{.Labels}}'
   lsof -i :5432 || ss -tulpn "sport = :5432"
   ```
3. **Automated Discovery & `.env` Rebinding (`detect_port_collision.py`)**:
   ```bash
   python3 harness/skills/db-ops/scripts/detect_port_collision.py --check --json
   python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free
   python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env
   ```
   In `docker-compose.yml`, bind `${POSTGRES_PORT:-5433}:5432` and let `--rebind` update `POSTGRES_PORT` and `DATABASE_URL` in `.env` while preserving credentials, query params, and comments.
