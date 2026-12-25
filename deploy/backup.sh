#!/usr/bin/env bash
# Compressed PostgreSQL backup with integrity verification, SHA-256 checksum, and retention pruning.
#
# Usage: ./deploy/backup.sh
# Optional cron (daily 03:15 UTC):
#   15 3 * * * cd /opt/krikbuzz/app && ./deploy/backup.sh >> /opt/krikbuzz/backups/backup.log 2>&1
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT_DIR}/compose.prod.yaml}"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: missing ${ENV_FILE}" >&2
  exit 1
fi

get_env_val() {
  local key="$1"
  grep -E "^${key}=" "${ENV_FILE}" | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' || true
}

POSTGRES_USER="$(get_env_val POSTGRES_USER)"
POSTGRES_USER="${POSTGRES_USER:-krikbuzz}"
POSTGRES_DB="$(get_env_val POSTGRES_DB)"
POSTGRES_DB="${POSTGRES_DB:-krikbuzz}"
BACKUP_DIR="$(get_env_val BACKUP_DIR)"
BACKUP_DIR="${BACKUP_DIR:-${ROOT_DIR}/backups}"
RETENTION_DAYS="$(get_env_val BACKUP_RETENTION_DAYS)"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="${BACKUP_DIR}/krikbuzz-${STAMP}.sql.gz"
TMP="${OUT}.tmp"

echo "==> Dumping PostgreSQL database '${POSTGRES_DB}' to ${OUT}..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T postgres \
  pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --no-owner --no-privileges \
  | gzip -9 > "${TMP}"

gzip -t "${TMP}"
test -s "${TMP}"
mv "${TMP}" "${OUT}"
chmod 600 "${OUT}"
sha256sum "${OUT}" > "${OUT}.sha256"
chmod 600 "${OUT}.sha256"

echo "==> Backup verified: $(du -h "${OUT}" | cut -f1) (${OUT})"

echo "==> Pruning backups older than ${RETENTION_DAYS} days..."
find "${BACKUP_DIR}" -maxdepth 1 -type f \( -name 'krikbuzz-*.sql.gz' -o -name 'krikbuzz-*.sql.gz.sha256' \) \
  -mtime "+${RETENTION_DAYS}" -delete
echo "==> Done."
