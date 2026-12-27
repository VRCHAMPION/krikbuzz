#!/usr/bin/env bash
# Safe PostgreSQL restore from a backup created by deploy/backup.sh.
# Supports self-hosted and external managed PostgreSQL (TLS + temporary .pgpass).
# Requires explicit --confirm AND --target-db <expected-db-name> to prevent accidental overwrites.
#
# Usage: ./deploy/restore.sh <backup.sql.gz> --confirm --target-db <db-name> [--mode self-hosted|extdb|extdb-scale]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

ARCHIVE=""
CONFIRM=false
TARGET_DB=""
MODE_ARG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --confirm)
      CONFIRM=true
      shift
      ;;
    --target-db)
      TARGET_DB="${2:-}"
      shift 2
      ;;
    --mode)
      MODE_ARG="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 <backup.sql.gz> --confirm --target-db <db-name> [--mode self-hosted|extdb|extdb-scale]"
      exit 0
      ;;
    *)
      if [[ -z "${ARCHIVE}" ]]; then
        ARCHIVE="$1"
        shift
      else
        echo "ERROR: unknown argument: $1" >&2
        exit 2
      fi
      ;;
  esac
done

if [[ -z "${ARCHIVE}" || ! -f "${ARCHIVE}" ]]; then
  echo "ERROR: backup archive not found: ${ARCHIVE:-<empty>}" >&2
  exit 1
fi
if [[ "${CONFIRM}" != "true" ]]; then
  echo "ERROR: refusing to overwrite database without explicit --confirm flag." >&2
  exit 1
fi
if [[ -z "${TARGET_DB}" ]]; then
  echo "ERROR: refusing to restore without explicit --target-db <expected-db-name>." >&2
  exit 1
fi
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: missing ${ENV_FILE}" >&2
  exit 1
fi

MODE="$(resolve_mode "${MODE_ARG:-$(get_env_val "${ENV_FILE}" DEPLOY_MODE)}")"

if [[ -f "${ARCHIVE}.sha256" ]]; then
  echo "==> Verifying SHA-256 checksum..."
  sha256sum -c "${ARCHIVE}.sha256"
fi

echo "==> Verifying gzip integrity..."
gzip -t "${ARCHIVE}"

PGPASS_TMP=""
cleanup() {
  if [[ -n "${PGPASS_TMP}" && -f "${PGPASS_TMP}" ]]; then
    rm -f "${PGPASS_TMP}"
  fi
}
trap cleanup EXIT

build_compose_args "${ROOT_DIR}" "${ENV_FILE}" "${MODE}" false

if [[ "${MODE}" == "self-hosted" ]]; then
  POSTGRES_USER="$(get_env_val "${ENV_FILE}" POSTGRES_USER)"
  POSTGRES_USER="${POSTGRES_USER:-krikbuzz}"
  DB_NAME="$(get_env_val "${ENV_FILE}" POSTGRES_DB)"
  DB_NAME="${DB_NAME:-krikbuzz}"
  if [[ "${TARGET_DB}" != "${DB_NAME}" ]]; then
    echo "ERROR: --target-db '${TARGET_DB}' does not match configured POSTGRES_DB '${DB_NAME}'." >&2
    exit 1
  fi
  echo "==> Stopping backend container(s) before restore..."
  docker compose "${COMPOSE_ARGS[@]}" --profile scale stop backend backend-2 || true

  echo "==> Recreating schema and restoring ${ARCHIVE} into '${DB_NAME}'..."
  docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${DB_NAME}" \
    -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
  gunzip -c "${ARCHIVE}" | docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${DB_NAME}" >/dev/null

  echo "==> Verifying Alembic revision and core tables..."
  docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${DB_NAME}" \
    -c "SELECT version_num FROM alembic_version;" \
    -c "SELECT count(*) AS balls_count FROM balls;"
else
  DB_URL="$(get_env_val "${ENV_FILE}" MIGRATION_DATABASE_URL)"
  if [[ -z "${DB_URL}" ]]; then
    DB_URL="$(get_env_val "${ENV_FILE}" DATABASE_URL)"
  fi
  if [[ -z "${DB_URL}" ]]; then
    echo "ERROR: DATABASE_URL is required for restore in mode=${MODE}." >&2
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

  if [[ "${TARGET_DB}" != "${DB_NAME}" ]]; then
    echo "ERROR: --target-db '${TARGET_DB}' does not match DATABASE_URL database '${DB_NAME}'." >&2
    exit 1
  fi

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

  echo "==> Stopping backend container(s) before restore..."
  docker compose "${COMPOSE_ARGS[@]}" stop backend backend-2 || true

  echo "==> Restoring ${ARCHIVE} into external database '${DB_NAME}' on ${DB_HOST}:${DB_PORT}..."
  docker run "${RUN_ARGS[@]}" postgres:18-alpine \
    sh -c 'umask 077 && cat /tmp/pgpass_src > /tmp/.pgpass && export PGPASSFILE=/tmp/.pgpass && exec psql -v ON_ERROR_STOP=1 -h "$1" -p "$2" -U "$3" -d "$4" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"' \
    _ "${DB_HOST}" "${DB_PORT}" "${DB_USER}" "${DB_NAME}"
  gunzip -c "${ARCHIVE}" | docker run "${RUN_ARGS[@]}" postgres:18-alpine \
    sh -c 'umask 077 && cat /tmp/pgpass_src > /tmp/.pgpass && export PGPASSFILE=/tmp/.pgpass && exec psql -v ON_ERROR_STOP=1 -h "$1" -p "$2" -U "$3" -d "$4"' \
    _ "${DB_HOST}" "${DB_PORT}" "${DB_USER}" "${DB_NAME}" >/dev/null

  echo "==> Verifying Alembic revision and core tables..."
  docker run "${RUN_ARGS[@]}" postgres:18-alpine \
    sh -c 'umask 077 && cat /tmp/pgpass_src > /tmp/.pgpass && export PGPASSFILE=/tmp/.pgpass && exec psql -v ON_ERROR_STOP=1 -h "$1" -p "$2" -U "$3" -d "$4" -c "SELECT version_num FROM alembic_version;" -c "SELECT count(*) AS balls_count FROM balls;"' \
    _ "${DB_HOST}" "${DB_PORT}" "${DB_USER}" "${DB_NAME}"
fi

echo "==> Restarting backend and verifying readiness..."
docker compose "${COMPOSE_ARGS[@]}" up -d --wait backend
if [[ "${MODE}" == "extdb-scale" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" up -d --wait backend-2
fi
echo "==> Restore complete."
