#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

# ==============================================================================
# Agyis Telemetry Hub Staging & Deployment Script (ADR-030)
# ==============================================================================
set -euo pipefail

TARGET_HOST="${1:-${DEPLOY_HOST:?Usage: deploy.sh <target-host>}}"
REMOTE_USER="${REMOTE_USER:-deploy}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/agyis/telemetry-hub}"
PUBLIC_URL="${PUBLIC_URL:-https://${TARGET_HOST}}"
COMPOSE_FILE="server/docker-compose.yml"
HUB_PORT="8000"

echo "======================================================================"
echo " 🛰️ Deploying Agyis Telemetry Hub to ${TARGET_HOST}"
echo "======================================================================"

# 1. Pre-flight verification of required binaries locally
for bin in ssh rsync curl; do
  if ! command -v "${bin}" >/dev/null 2>&1; then
    echo "✘ Error: Required tool '${bin}' is missing from local host." >&2
    exit 1
  fi
done

echo "✔ Local deployment dependencies verified."

# Reject legacy PSL_* hub environment variables without silent fallback
for pair in \
  "PSL_GITHUB_ORG:AGYIS_GITHUB_ORG" \
  "PSL_GITHUB_TEAM:AGYIS_GITHUB_TEAM" \
  "PSL_CORS_ORIGINS:AGYIS_CORS_ORIGINS" \
  "PSL_AUTH_CACHE_MAX_ENTRIES:AGYIS_AUTH_CACHE_MAX_ENTRIES" \
  "PSL_HUB_TEST_AUTH:AGYIS_HUB_TEST_AUTH"; do
  old_var="${pair%%:*}"
  new_var="${pair##*:}"
  if [ -n "${!old_var:-}" ] && [ -z "${!new_var:-}" ]; then
    echo "✘ Error: Legacy '${old_var}' is no longer supported; rename it to '${new_var}'." >&2
    exit 1
  fi
done

# 2. Synchronize server codebase to remote VPS staging directory
echo "▶ Synchronizing server codebase to ${REMOTE_USER}@${TARGET_HOST}:${DEPLOY_DIR}..."
ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${TARGET_HOST}" \
  "mkdir -p '${DEPLOY_DIR}/server'"

rsync -avz --delete \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  --exclude '.git' \
  --exclude '.env' \
  --exclude 'data/*.db' \
  "server/" "${REMOTE_USER}@${TARGET_HOST}:${DEPLOY_DIR}/server/"

# 3. Remote configuration & container spin-up
echo "▶ Configuring environment and launching containers on ${TARGET_HOST}..."
ssh -o BatchMode=yes "${REMOTE_USER}@${TARGET_HOST}" bash -s <<REMOTE_SCRIPT
set -euo pipefail

cd "${DEPLOY_DIR}/server"

# Reject unmigrated PSL_* keys in existing remote .env (no silent fallback)
if [ -f .env ]; then
  for pair in \
    "PSL_GITHUB_ORG:AGYIS_GITHUB_ORG" \
    "PSL_GITHUB_TEAM:AGYIS_GITHUB_TEAM" \
    "PSL_CORS_ORIGINS:AGYIS_CORS_ORIGINS" \
    "PSL_AUTH_CACHE_MAX_ENTRIES:AGYIS_AUTH_CACHE_MAX_ENTRIES" \
    "PSL_HUB_TEST_AUTH:AGYIS_HUB_TEST_AUTH"; do
    old_var="\${pair%%:*}"
    new_var="\${pair##*:}"
    if grep -qE "^[[:space:]]*\${old_var}=.+" .env && ! grep -qE "^[[:space:]]*\${new_var}=.+" .env; then
      echo "✘ Error: Legacy '\${old_var}' found in remote .env; rename it to '\${new_var}'." >&2
      exit 1
    fi
  done
fi

# Generate or preserve .env file (uses AGYIS_* variables; legacy PSL_* vars are rejected)
if [ ! -f .env ]; then
  echo "Generating fresh production .env configuration..."
  PG_PASSWORD=\$(openssl rand -hex 24)
  cat <<ENV_EOF > .env
POSTGRES_DB=agyis_telemetry
POSTGRES_USER=agyis_admin
POSTGRES_PASSWORD=\${PG_PASSWORD}
AGYIS_GITHUB_ORG=${AGYIS_GITHUB_ORG:-}
AGYIS_GITHUB_TEAM=${AGYIS_GITHUB_TEAM:-}
AGYIS_CORS_ORIGINS=${AGYIS_CORS_ORIGINS:-}
AGYIS_AUTH_CACHE_MAX_ENTRIES=${AGYIS_AUTH_CACHE_MAX_ENTRIES:-1024}
PORT=${HUB_PORT}
ENV_EOF
  chmod 600 .env
fi

# Build and start services using Docker Compose
docker compose up -d --build --remove-orphans

# Health probe check on localhost:8000 (CloudPanel reverse-proxy target)
echo "▶ Waiting for Agyis Hub health probe..."
MAX_ATTEMPTS=20
COUNT=0
HEALTHY=0

while [ \$COUNT -lt \$MAX_ATTEMPTS ]; do
  if curl -fsS "http://127.0.0.1:${HUB_PORT}/api/v1/health" >/dev/null 2>&1; then
    HEALTHY=1
    break
  fi
  COUNT=\$((COUNT + 1))
  sleep 2
done

if [ \$HEALTHY -eq 1 ]; then
  echo "✔ Agyis Telemetry Hub container is running and healthy on 127.0.0.1:${HUB_PORT}!"
  curl -s "http://127.0.0.1:${HUB_PORT}/api/v1/health" | head -n 1
else
  echo "✘ Container healthcheck failed after \$MAX_ATTEMPTS attempts." >&2
  docker compose logs --tail 50
  exit 1
fi
REMOTE_SCRIPT

echo ""
echo "======================================================================"
echo " ✔ Agyis Telemetry Hub deployed successfully to ${TARGET_HOST}"
echo "======================================================================"
echo " CloudPanel NGINX Configuration Checklist:"
echo " 1. Site: ${TARGET_HOST} (Type: Reverse Proxy)"
echo " 2. Reverse Proxy Target: http://127.0.0.1:${HUB_PORT}"
echo " 3. SSL: Let's Encrypt enabled via reverse proxy"
echo " 4. Test Public Health: curl -fsS ${PUBLIC_URL}/api/v1/health"
echo "======================================================================"
