#!/usr/bin/env bash
# Production deployment script for Krikbuzz Live (supports self-hosted, extdb, and extdb-scale).
# Validates env & host preflight, runs Alembic once, updates services safely, and verifies.
#
# Usage: ./deploy/deploy.sh [--mode self-hosted|extdb|extdb-scale] [--prebuilt|--no-build] [--scale]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

MODE_ARG=""
LEGACY_SCALE=false
DO_BUILD=true
PREBUILT=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      MODE_ARG="${2:-}"
      shift 2
      ;;
    --scale)
      LEGACY_SCALE=true
      shift
      ;;
    --prebuilt)
      PREBUILT=true
      DO_BUILD=false
      shift
      ;;
    --no-build)
      DO_BUILD=false
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--mode self-hosted|extdb|extdb-scale] [--prebuilt|--no-build] [--scale]"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: missing ${ENV_FILE}. Copy .env.production.example and populate secrets first." >&2
  exit 1
fi

MODE="$(resolve_mode "${MODE_ARG:-$(get_env_val "${ENV_FILE}" DEPLOY_MODE)}")"
if [[ "${LEGACY_SCALE}" == "true" && "${MODE}" == "extdb" ]]; then
  MODE="extdb-scale"
fi

# Validate required configuration without echoing secret values.
require_var() {
  local key="$1"
  if [[ -z "$(get_env_val "${ENV_FILE}" "${key}")" ]]; then
    echo "ERROR: ${key} must be set and non-empty in ${ENV_FILE}." >&2
    exit 1
  fi
}

require_var JWT_SECRET
require_var CORS_ALLOWED_ORIGINS
require_var SITE_ADDRESS
if [[ "${MODE}" == "self-hosted" ]]; then
  require_var POSTGRES_PASSWORD
else
  require_var DATABASE_URL
  db_ssl="$(get_env_val "${ENV_FILE}" DB_SSL_MODE)"
  if [[ "${db_ssl}" == "require" ]]; then
    echo "ERROR: DB_SSL_MODE=require is rejected in production; use verify-full (or verify-ca)." >&2
    exit 1
  fi
fi

# Preflight host checks (architecture, disk space, memory warnings).
ARCH="$(uname -m)"
echo "==> Preflight: mode=${MODE}, arch=${ARCH}, prebuilt=${PREBUILT}"
if [[ "${ARCH}" != "x86_64" && "${ARCH}" != "aarch64" ]]; then
  echo "WARNING: untested host architecture '${ARCH}'." >&2
fi

AVAIL_MB="$(df -Pm "${ROOT_DIR}" | awk 'NR==2 {print $4}' || echo 0)"
if [[ "${AVAIL_MB}" -gt 0 && "${AVAIL_MB}" -lt 1024 ]]; then
  echo "ERROR: less than 1 GiB free disk space (${AVAIL_MB} MiB available)." >&2
  exit 1
elif [[ "${AVAIL_MB}" -gt 0 && "${AVAIL_MB}" -lt 2048 ]]; then
  echo "WARNING: low disk space (${AVAIL_MB} MiB available)." >&2
fi

if command -v free >/dev/null 2>&1; then
  MEM_MB="$(free -m | awk '/^Mem:/ {print $2}' || echo 0)"
  echo "    Host RAM: ${MEM_MB} MiB total (disk free: ${AVAIL_MB} MiB)"
  if [[ "${MEM_MB}" -gt 0 && "${MEM_MB}" -lt 1536 && "${MODE}" != "extdb" ]]; then
    echo "WARNING: host has < 1.5 GiB RAM; consider --mode extdb to omit local PostgreSQL/Redis." >&2
  fi
  if [[ "${MEM_MB}" -gt 0 && "${MEM_MB}" -lt 1536 && "${DO_BUILD}" == "true" ]]; then
    echo "WARNING: building images on a < 1.5 GiB RAM VM can trigger OOM; prefer --prebuilt." >&2
  fi
fi

build_compose_args "${ROOT_DIR}" "${ENV_FILE}" "${MODE}" "${LEGACY_SCALE}"

if command -v git >/dev/null 2>&1 && git -C "${ROOT_DIR}" rev-parse --short HEAD >/dev/null 2>&1; then
  NEW_TAG="$(git -C "${ROOT_DIR}" rev-parse --short HEAD)"
else
  NEW_TAG="$(date -u +%Y%m%d%H%M%S)"
fi

BACKEND_REF="$(get_env_val "${ENV_FILE}" BACKEND_IMAGE)"
EDGE_REF="$(get_env_val "${ENV_FILE}" EDGE_IMAGE)"
BACKEND_REF="${BACKEND_REF:-krikbuzz-backend:${NEW_TAG}}"
EDGE_REF="${EDGE_REF:-krikbuzz-edge:${NEW_TAG}}"

if [[ "${PREBUILT}" == "true" ]]; then
  echo "==> Checking/pulling prebuilt images..."
  for img in "${BACKEND_REF}" "${EDGE_REF}"; do
    if ! docker image inspect "${img}" >/dev/null 2>&1; then
      docker pull "${img}" || {
        echo "ERROR: prebuilt image not available locally or remotely: ${img}" >&2
        exit 1
      }
    fi
  done
fi

# Record previous refs before switching so rollback.sh can revert atomically.
if [[ -f "${SCRIPT_DIR}/.current_backend_image" ]]; then
  PREV_BACKEND="$(cat "${SCRIPT_DIR}/.current_backend_image")"
  PREV_EDGE="$(cat "${SCRIPT_DIR}/.current_edge_image" 2>/dev/null || true)"
  if [[ "${PREV_BACKEND}" != "${BACKEND_REF}" || "${PREV_EDGE}" != "${EDGE_REF}" ]]; then
    echo "${PREV_BACKEND}" > "${SCRIPT_DIR}/.prev_backend_image"
    echo "${PREV_EDGE}" > "${SCRIPT_DIR}/.prev_edge_image"
  fi
fi
if [[ -f "${SCRIPT_DIR}/.current_tag" ]]; then
  PREV_TAG="$(cat "${SCRIPT_DIR}/.current_tag")"
  if [[ "${PREV_TAG}" != "${NEW_TAG}" ]]; then
    echo "${PREV_TAG}" > "${SCRIPT_DIR}/.prev_tag"
  fi
fi

export IMAGE_TAG="${NEW_TAG}"
export BACKEND_IMAGE="${BACKEND_REF}"
export EDGE_IMAGE="${EDGE_REF}"

echo "==> Deploying Krikbuzz Live (mode=${MODE}, backend=${BACKEND_REF}, edge=${EDGE_REF})..."

if [[ "${DO_BUILD}" == "true" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" build --pull backend caddy
fi

if [[ "${MODE}" == "self-hosted" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" up -d --wait postgres redis
elif [[ "${MODE}" == "extdb-scale" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" up -d --wait redis
fi

# Run migrations once sequentially before starting or replacing backend containers.
docker compose "${COMPOSE_ARGS[@]}" run --rm migrate

# Start/update app services, waiting for health checks.
docker compose "${COMPOSE_ARGS[@]}" up -d --wait --remove-orphans

BASE_URL="$(compute_base_url "${ENV_FILE}")"
echo "==> Running post-deploy verification against ${BASE_URL}..."
ENV_FILE="${ENV_FILE}" "${SCRIPT_DIR}/verify.sh" --mode "${MODE}" --url "${BASE_URL}"

echo "${NEW_TAG}" > "${SCRIPT_DIR}/.current_tag"
echo "${NEW_TAG}" > "${SCRIPT_DIR}/.last_good_tag"
echo "${BACKEND_REF}" > "${SCRIPT_DIR}/.current_backend_image"
echo "${EDGE_REF}" > "${SCRIPT_DIR}/.current_edge_image"
echo "==> Deployment succeeded (mode=${MODE})."
