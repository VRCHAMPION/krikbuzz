#!/usr/bin/env bash
# Post-deploy smoke & contract verification for Krikbuzz Live.
# Checks container health, API contracts, SPA vs 404 boundaries, headers, and optional WS handshake.
#
# Usage: ./deploy/verify.sh [--url https://krikbuzz.krrishbhanushali.tech] [--skip-compose]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT_DIR}/compose.prod.yaml}"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env.production}"
BASE_URL=""
SKIP_COMPOSE=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url)
      BASE_URL="${2:-}"
      shift 2
      ;;
    --skip-compose)
      SKIP_COMPOSE=true
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--url BASE_URL] [--skip-compose]"
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${BASE_URL}" ]]; then
  BASE_URL="https://krikbuzz.krrishbhanushali.tech"
fi
BASE_URL="${BASE_URL%/}"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

if [[ "${SKIP_COMPOSE}" == "false" && -f "${ENV_FILE}" ]]; then
  echo "==> Checking Compose service status..."
  docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" ps
fi

check_status() {
  local path="$1" expected="$2" label="$3"
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "${BASE_URL}${path}")"
  if [[ "${code}" != "${expected}" ]]; then
    fail "${label}: expected HTTP ${expected} for ${path}, got ${code}"
  fi
  echo "  OK  ${label} (${code})"
}

echo "==> Checking HTTP routes on ${BASE_URL}..."
check_status "/api/health" "200" "Health endpoint"
check_status "/api/ready" "200" "Readiness endpoint"
check_status "/api/matches" "200" "Matches list"
check_status "/api/matches/demo" "200" "Demo match snapshot"
check_status "/api/does-not-exist" "404" "Unknown API route stays 404"
check_status "/assets/does-not-exist.js" "404" "Missing asset stays 404"
check_status "/missing-script.js" "404" "Missing JS file stays 404"
check_status "/" "200" "SPA root"
check_status "/status" "200" "SPA /status route"

echo "==> Checking response content-type boundaries..."
api_404_ct="$(curl -sS -o /dev/null -w '%{content_type}' --max-time 10 "${BASE_URL}/api/does-not-exist")"
echo "${api_404_ct}" | grep -qi "application/json" || fail "Unknown API route returned non-JSON Content-Type: ${api_404_ct}"
echo "  OK  API 404 returns JSON (${api_404_ct})"

spa_ct="$(curl -sS -o /dev/null -w '%{content_type}' --max-time 10 "${BASE_URL}/status")"
echo "${spa_ct}" | grep -qi "text/html" || fail "SPA /status returned non-HTML Content-Type: ${spa_ct}"
echo "  OK  SPA /status returns HTML (${spa_ct})"

echo "==> Checking security & caching headers..."
root_hdrs="$(curl -sS -D - -o /dev/null --max-time 10 "${BASE_URL}/")"
echo "${root_hdrs}" | grep -qi "^x-content-type-options: nosniff" || fail "Missing X-Content-Type-Options: nosniff"
echo "${root_hdrs}" | grep -qi "^x-frame-options: DENY" || fail "Missing X-Frame-Options: DENY"
echo "${root_hdrs}" | grep -qi "^content-security-policy:" || fail "Missing Content-Security-Policy"
echo "${root_hdrs}" | grep -qi "^cache-control:.*no-cache" || fail "index.html missing Cache-Control: no-cache"
echo "  OK  SPA security and revalidation headers present"

api_hdrs="$(curl -sS -D - -o /dev/null --max-time 10 "${BASE_URL}/api/matches/demo")"
echo "${api_hdrs}" | grep -qi "^cache-control:.*no-store" || fail "API response missing Cache-Control: no-store"
echo "  OK  API Cache-Control: no-store present"

echo "==> Checking WebSocket upgrade handshake..."
if command -v python3 >/dev/null 2>&1; then
  python3 - "${BASE_URL}" <<'PY'
import base64, os, socket, ssl, sys, urllib.parse
url = urllib.parse.urlsplit(sys.argv[1])
host = url.hostname
port = url.port or (443 if url.scheme == "https" else 80)
key = base64.b64encode(os.urandom(16)).decode()
origin = f"{url.scheme}://{url.netloc}"
req = (
    f"GET /ws?matchId=demo&since=0 HTTP/1.1\r\n"
    f"Host: {url.netloc}\r\n"
    f"Origin: {origin}\r\n"
    f"Upgrade: websocket\r\n"
    f"Connection: Upgrade\r\n"
    f"Sec-WebSocket-Key: {key}\r\n"
    f"Sec-WebSocket-Version: 13\r\n\r\n"
).encode()
sock = socket.create_connection((host, port), timeout=10)
if url.scheme == "https":
    ctx = ssl.create_default_context()
    sock = ctx.wrap_socket(sock, server_hostname=host)
sock.sendall(req)
resp = sock.recv(2048).decode(errors="replace")
sock.close()
first_line = resp.splitlines()[0] if resp else "<empty>"
if "101" not in first_line:
    raise SystemExit(f"FAIL: WebSocket handshake expected 101, got: {first_line}")
print(f"  OK  WebSocket handshake ({first_line})")
PY
else
  echo "  SKIP python3 not installed; skipping WebSocket handshake check"
fi

echo "==> Verification passed for ${BASE_URL}."
