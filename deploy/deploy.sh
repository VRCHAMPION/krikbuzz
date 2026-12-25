#!/usr/bin/env bash
# Production deployment script for Krikbuzz Live (single host, Docker Compose).
# Builds immutable tagged images, runs Alembic migrations once, starts services, and verifies.
#
# Usage: ./deploy/deploy.sh [--scale] [--no-build]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT_DIR}/compose.prod.yaml}"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
SCALE=false
DO_BUILD=true

for arg in "$@"; do
  case "${arg}" in
    --scale) SCALE=true ;;
    --no-build) DO_BUILD=false ;;
    -h|--help)
      echo "Usage: $0 [--scale] [--no-build]"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: ${arg}" >&2
      exit 2
      ;;
  esac
done

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: missing ${ENV_FILE}. Copy .env.production.example and populate secrets first." >&2
  exit 1
fi

# Reject empty required secret/origin fields without echoing any values.
get_env_val() {
  local key="$1"
  grep -E "^${key}=" "${ENV_FILE}" | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' || true
}

for required in POSTGRES_PASSWORD JWT_SECRET CORS_ALLOWED_ORIGINS SITE_ADDRESS; do
  val="$(get_env_val "${required}")"
  if [[ -z "${val}" ]]; then
    echo "ERROR: ${required} must be set and non-empty in ${ENV_FILE}." >&2
    exit 1
  fi
done

if command -v git >/dev/null 2>&1 && git -C "${ROOT_DIR}" rev-parse --short HEAD >/dev/null 2>&1; then
  NEW_TAG="$(git -C "${ROOT_DIR}" rev-parse --short HEAD)"
else
  NEW_TAG="$(date -u +%Y%m%d%H%M%S)"
fi

if [[ -f "${SCRIPT_DIR}/.current_tag" ]]; then
  PREV_TAG="$(cat "${SCRIPT_DIR}/.current_tag")"
  if [[ "${PREV_TAG}" != "${NEW_TAG}" ]]; then
    echo "${PREV_TAG}" > "${SCRIPT_DIR}/.prev_tag"
  fi
fi

COMPOSE_ARGS=(-f "${COMPOSE_FILE}" --env-file "${ENV_FILE}")
if [[ "${SCALE}" == "true" ]]; then
  COMPOSE_ARGS+=(--profile scale)
fi

export IMAGE_TAG="${NEW_TAG}"
echo "==> Deploying Krikbuzz Live (IMAGE_TAG=${IMAGE_TAG}, scale=${SCALE})..."

if [[ "${DO_BUILD}" == "true" ]]; then
  docker compose "${COMPOSE_ARGS[@]}" build --pull backend caddy
fi

# Start core data dependencies first and run migrations cleanly once before touching app containers.
docker compose "${COMPOSE_ARGS[@]}" up -d --wait postgres redis
docker compose "${COMPOSE_ARGS[@]}" run --rm migrate

# Start/roll backend (and backend-2 if --scale) and caddy, waiting for healthchecks.
docker compose "${COMPOSE_ARGS[@]}" up -d --wait --remove-orphans

SITE_ADDRESS="$(get_env_val SITE_ADDRESS)"
HTTP_PORT="$(get_env_val HTTP_PORT)"
HTTP_PORT="${HTTP_PORT:-80}"
if [[ "${SITE_ADDRESS}" == ":80" || "${SITE_ADDRESS}" == http://* ]]; then
  BASE_URL="http://127.0.0.1:${HTTP_PORT}"
else
  BASE_URL="https://${SITE_ADDRESS}"
fi

echo "==> Running post-deploy verification against ${BASE_URL}..."
"${SCRIPT_DIR}/verify.sh" --url "${BASE_URL}"

echo "${NEW_TAG}" > "${SCRIPT_DIR}/.current_tag"
echo "${NEW_TAG}" > "${SCRIPT_DIR}/.last_good_tag"
echo "==> Deployment ${NEW_TAG} succeeded."
