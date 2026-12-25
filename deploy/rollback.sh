#!/usr/bin/env bash
# Roll back backend and Caddy edge containers to the previous tagged image.
# Does NOT run destructive database downgrades automatically; warns operators to verify schema compatibility.
#
# Usage: ./deploy/rollback.sh [--to <image-tag>] [--scale]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT_DIR}/compose.prod.yaml}"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
TARGET_TAG=""
SCALE=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --to)
      TARGET_TAG="${2:-}"
      shift 2
      ;;
    --scale)
      SCALE=true
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--to TAG] [--scale]"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${TARGET_TAG}" ]]; then
  if [[ -f "${SCRIPT_DIR}/.prev_tag" ]]; then
    TARGET_TAG="$(cat "${SCRIPT_DIR}/.prev_tag")"
  else
    echo "ERROR: no previous tag found in ${SCRIPT_DIR}/.prev_tag. Pass --to <tag>." >&2
    exit 1
  fi
fi

if ! docker image inspect "krikbuzz-backend:${TARGET_TAG}" >/dev/null 2>&1; then
  echo "ERROR: image krikbuzz-backend:${TARGET_TAG} is not present locally." >&2
  exit 1
fi
if ! docker image inspect "krikbuzz-edge:${TARGET_TAG}" >/dev/null 2>&1; then
  echo "ERROR: image krikbuzz-edge:${TARGET_TAG} is not present locally." >&2
  exit 1
fi

COMPOSE_ARGS=(-f "${COMPOSE_FILE}" --env-file "${ENV_FILE}")
if [[ "${SCALE}" == "true" ]]; then
  COMPOSE_ARGS+=(--profile scale)
fi

echo "==> NOTE: Automatic database schema downgrades are intentionally skipped."
echo "    Ensure Alembic migrations are backward-compatible with krikbuzz-backend:${TARGET_TAG}."
echo "==> Rolling back to IMAGE_TAG=${TARGET_TAG}..."

export IMAGE_TAG="${TARGET_TAG}"
docker compose "${COMPOSE_ARGS[@]}" up -d --wait --no-build --remove-orphans backend caddy
if [[ "${SCALE}" == "true" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" up -d --wait --no-build backend-2
fi

SITE_ADDRESS="$(grep -E '^SITE_ADDRESS=' "${ENV_FILE}" | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' || true)"
HTTP_PORT="$(grep -E '^HTTP_PORT=' "${ENV_FILE}" | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' || true)"
HTTP_PORT="${HTTP_PORT:-80}"
if [[ "${SITE_ADDRESS}" == ":80" || "${SITE_ADDRESS}" == http://* ]]; then
  BASE_URL="http://127.0.0.1:${HTTP_PORT}"
else
  BASE_URL="https://${SITE_ADDRESS}"
fi

"${SCRIPT_DIR}/verify.sh" --url "${BASE_URL}"
echo "${TARGET_TAG}" > "${SCRIPT_DIR}/.current_tag"
echo "==> Rollback to ${TARGET_TAG} complete."
