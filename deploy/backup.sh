#!/usr/bin/env bash
# Compressed PostgreSQL backup with integrity verification, SHA-256 checksum, and retention pruning.
# Supports both self-hosted PostgreSQL container and external managed PostgreSQL (TLS + .pgpass).
#
# Usage: ./deploy/backup.sh [--mode self-hosted|extdb|extdb-scale]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

MODE_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      MODE_ARG="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--mode self-hosted|extdb|extdb-scale]"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: missing ${ENV_FILE}" >&2
  exit 1
fi

MODE="$(resolve_mode "${MODE_ARG:-$(get_env_val "${ENV_FILE}" DEPLOY_MODE)}")"
BACKUP_DIR="$(get_env_val "${ENV_FILE}" BACKUP_DIR)"
BACKUP_DIR="${BACKUP_DIR:-${ROOT_DIR}/backups}"
RETENTION_DAYS="$(get_env_val "${ENV_FILE}" BACKUP_RETENTION_DAYS)"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="${BACKUP_DIR}/krikbuzz-${STAMP}.sql.gz"
TMP="${OUT}.tmp"
PGPASS_TMP=""

cleanup() {
  rm -f "${TMP}"
  if [[ -n "${PGPASS_TMP}" && -f "${PGPASS_TMP}" ]]; then
    rm -f "${PGPASS_TMP}"
  fi
}
trap cleanup EXIT

if [[ "${MODE}" == "self-hosted" ]]; then
  build_compose_args "${ROOT_DIR}" "${ENV_FILE}" "${MODE}" false
  POSTGRES_USER="$(get_env_val "${ENV_FILE}" POSTGRES_USER)"
  POSTGRES_USER="${POSTGRES_USER:-krikbuzz}"
  POSTGRES_DB="$(get_env_val "${ENV_FILE}" POSTGRES_DB)"
  POSTGRES_DB="${POSTGRES_DB:-krikbuzz}"
  echo "==> Dumping self-hosted PostgreSQL database '${POSTGRES_DB}' to ${OUT}..."
  docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --no-owner --no-privileges \
    | gzip -9 > "${TMP}"
else
  DB_URL="$(get_env_val "${ENV_FILE}" DATABASE_URL)"
  if [[ -z "${DB_URL}" ]]; then
    echo "ERROR: DATABASE_URL is required for backup in mode=${MODE}." >&2
    exit 1
  fi
  DB_SSL_MODE="$(get_env_val "${ENV_FILE}" DB_SSL_MODE)"
  DB_SSL_MODE="${DB_SSL_MODE:-verify-full}"
  DB_SSL_CA_FILE="$(get_env_val "${ENV_FILE}" DB_SSL_CA_FILE)"
  DOCKER_NET="${PG_BACKUP_NETWORK:-}"

  PGPASS_TMP="$(mktemp)"
  chmod 600 "${PGPASS_TMP}"
  mapfile -t PARTS < <(extract_pgpass_from_url "${DB_URL}" "${PGPASS_TMP}" | tr -d '\r')
  DB_HOST="${PARTS[0]}"
  DB_PORT="${PARTS[1]}"
  DB_USER="${PARTS[2]}"
  DB_NAME="${PARTS[3]}"

  HOST_PGPASS="$(to_native_path "${PGPASS_TMP}")"
  RUN_ARGS=(--rm -i -v "${HOST_PGPASS}:/tmp/pgpass_src:ro" -e "PGSSLMODE=${DB_SSL_MODE}")
  if [[ -n "${DOCKER_NET}" ]]; then
    RUN_ARGS+=(--network "${DOCKER_NET}")
  fi
  if [[ -n "${DB_SSL_CA_FILE}" ]]; then
    HOST_CA="$(to_native_path "${DB_SSL_CA_FILE}")"
    RUN_ARGS+=(-v "${HOST_CA}:/tmp/db-ca.pem:ro" -e "PGSSLROOTCERT=/tmp/db-ca.pem")
  elif [[ "${DB_SSL_MODE}" == "verify-full" || "${DB_SSL_MODE}" == "verify-ca" ]]; then
    # libpq ignores the system CA bundle unless PGSSLROOTCERT is explicitly provided.
    RUN_ARGS+=(-e "PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt")
  fi

  echo "==> Dumping external PostgreSQL database '${DB_NAME}' on ${DB_HOST}:${DB_PORT} (sslmode=${DB_SSL_MODE})..."
  # Copy .pgpass inside the container with 0600 so libpq accepts it even on Windows bind mounts.
  docker run "${RUN_ARGS[@]}" postgres:18-alpine \
    sh -c 'umask 077 && cat /tmp/pgpass_src > /tmp/.pgpass && export PGPASSFILE=/tmp/.pgpass && exec pg_dump -h "$1" -p "$2" -U "$3" -d "$4" --no-owner --no-privileges' \
    _ "${DB_HOST}" "${DB_PORT}" "${DB_USER}" "${DB_NAME}" \
    | gzip -9 > "${TMP}"
fi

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
