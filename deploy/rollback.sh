#!/usr/bin/env bash
# Roll back backend and Caddy edge containers to the previous tagged or pinned image.
# Intentionally skips destructive database downgrades; warns if schema compatibility needs review.
#
# Usage: ./deploy/rollback.sh [--mode self-hosted|extdb|extdb-scale] [--to TAG] [--backend-image REF --edge-image REF] [--scale]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

MODE_ARG=""
TARGET_TAG=""
BACKEND_REF=""
EDGE_REF=""
LEGACY_SCALE=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      MODE_ARG="${2:-}"
      shift 2
      ;;
    --to)
      TARGET_TAG="${2:-}"
      shift 2
      ;;
    --backend-image)
      BACKEND_REF="${2:-}"
      shift 2
      ;;
    --edge-image)
      EDGE_REF="${2:-}"
      shift 2
      ;;
    --scale)
      LEGACY_SCALE=true
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--mode self-hosted|extdb|extdb-scale] [--to TAG] [--backend-image REF --edge-image REF] [--scale]"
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

if [[ -z "${BACKEND_REF}" || -z "${EDGE_REF}" ]]; then
  if [[ -n "${TARGET_TAG}" ]]; then
    BACKEND_REF="krikbuzz-backend:${TARGET_TAG}"
    EDGE_REF="krikbuzz-edge:${TARGET_TAG}"
  elif [[ -f "${SCRIPT_DIR}/.prev_backend_image" && -f "${SCRIPT_DIR}/.prev_edge_image" ]]; then
    BACKEND_REF="$(cat "${SCRIPT_DIR}/.prev_backend_image")"
    EDGE_REF="$(cat "${SCRIPT_DIR}/.prev_edge_image")"
  elif [[ -f "${SCRIPT_DIR}/.prev_tag" ]]; then
    TARGET_TAG="$(cat "${SCRIPT_DIR}/.prev_tag")"
    BACKEND_REF="krikbuzz-backend:${TARGET_TAG}"
    EDGE_REF="krikbuzz-edge:${TARGET_TAG}"
  else
    echo "ERROR: no previous image record found. Pass --to <tag> or --backend-image/--edge-image." >&2
    exit 1
  fi
fi

for img in "${BACKEND_REF}" "${EDGE_REF}"; do
  if ! docker image inspect "${img}" >/dev/null 2>&1; then
    echo "ERROR: rollback image is not present locally: ${img}" >&2
    exit 1
  fi
done

build_compose_args "${ROOT_DIR}" "${ENV_FILE}" "${MODE}" "${LEGACY_SCALE}"

echo "==> NOTE: Automatic database schema downgrades are intentionally skipped."
echo "    Confirm Alembic migrations are backward-compatible with ${BACKEND_REF}."
echo "==> Rolling back (mode=${MODE}) to backend=${BACKEND_REF}, edge=${EDGE_REF}..."

export BACKEND_IMAGE="${BACKEND_REF}"
export EDGE_IMAGE="${EDGE_REF}"
export IMAGE_TAG="${TARGET_TAG:-rollback}"

docker compose "${COMPOSE_ARGS[@]}" up -d --wait --no-build --remove-orphans backend caddy
if [[ "${LEGACY_SCALE}" == "true" || "${MODE}" == "extdb-scale" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" up -d --wait --no-build backend-2
fi

BASE_URL="$(compute_base_url "${ENV_FILE}")"
ENV_FILE="${ENV_FILE}" "${SCRIPT_DIR}/verify.sh" --mode "${MODE}" --url "${BASE_URL}"

echo "${BACKEND_REF}" > "${SCRIPT_DIR}/.current_backend_image"
echo "${EDGE_REF}" > "${SCRIPT_DIR}/.current_edge_image"
if [[ -n "${TARGET_TAG}" ]]; then
  echo "${TARGET_TAG}" > "${SCRIPT_DIR}/.current_tag"
fi
echo "==> Rollback complete."
