#!/usr/bin/env bash
# Safe PostgreSQL restore from a backup created by deploy/backup.sh.
# Requires explicit --confirm because it drops and recreates database tables from the archive.
#
# Usage: ./deploy/restore.sh /path/to/krikbuzz-YYYYMMDDTHHMMSSZ.sql.gz --confirm
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT_DIR}/compose.prod.yaml}"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"

ARCHIVE="${1:-}"
CONFIRM="${2:-}"

if [[ -z "${ARCHIVE}" || ! -f "${ARCHIVE}" ]]; then
  echo "Usage: $0 <backup.sql.gz> --confirm" >&2
  exit 1
fi
if [[ "${CONFIRM}" != "--confirm" ]]; then
  echo "ERROR: refusing to overwrite database without explicit --confirm flag." >&2
  exit 1
fi
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: missing ${ENV_FILE}" >&2
  exit 1
fi

if [[ -f "${ARCHIVE}.sha256" ]]; then
  echo "==> Verifying SHA-256 checksum..."
  sha256sum -c "${ARCHIVE}.sha256"
fi

echo "==> Verifying gzip integrity..."
gzip -t "${ARCHIVE}"

get_env_val() {
  local key="$1"
  grep -E "^${key}=" "${ENV_FILE}" | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' || true
}

POSTGRES_USER="$(get_env_val POSTGRES_USER)"
POSTGRES_USER="${POSTGRES_USER:-krikbuzz}"
POSTGRES_DB="$(get_env_val POSTGRES_DB)"
POSTGRES_DB="${POSTGRES_DB:-krikbuzz}"

echo "==> Stopping backend container(s) before restore..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" --profile scale stop backend backend-2 || true

echo "==> Recreating schema and restoring ${ARCHIVE} into '${POSTGRES_DB}'..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
  -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"

gunzip -c "${ARCHIVE}" | docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" >/dev/null

echo "==> Verifying Alembic revision and core tables..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
  -c "SELECT version_num FROM alembic_version;" \
  -c "SELECT count(*) AS balls_count FROM balls;"

echo "==> Restarting backend and verifying readiness..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d --wait backend
echo "==> Restore complete."
