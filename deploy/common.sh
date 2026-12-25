# Shared helpers for Krikbuzz Live deployment scripts (sourced, not executed directly).

get_env_val() {
  local env_file="$1" key="$2"
  grep -E "^${key}=" "${env_file}" | tail -n 1 | cut -d '=' -f 2- | tr -d '\r' || true
}

resolve_mode() {
  local raw="${1:-self-hosted}"
  case "${raw}" in
    self-hosted|extdb|extdb-scale) echo "${raw}" ;;
    *)
      echo "ERROR: invalid DEPLOY_MODE '${raw}' (expected: self-hosted, extdb, or extdb-scale)" >&2
      return 1
      ;;
  esac
}

# Populates global COMPOSE_ARGS array for the selected deployment mode.
build_compose_args() {
  local root_dir="$1" env_file="$2" mode="$3" legacy_scale="${4:-false}"
  COMPOSE_ARGS=(--env-file "${env_file}")
  case "${mode}" in
    self-hosted)
      COMPOSE_ARGS+=(-f "${root_dir}/compose.prod.yaml")
      if [[ "${legacy_scale}" == "true" ]]; then
        COMPOSE_ARGS+=(--profile scale)
      fi
      ;;
    extdb)
      COMPOSE_ARGS+=(-f "${root_dir}/compose.prod.extdb.yaml")
      ;;
    extdb-scale)
      COMPOSE_ARGS+=(-f "${root_dir}/compose.prod.extdb.yaml" -f "${root_dir}/compose.prod.extdb-scale.yaml")
      ;;
    *)
      echo "ERROR: unsupported mode '${mode}'" >&2
      return 1
      ;;
  esac
}

compute_base_url() {
  local env_file="$1"
  local site http_port
  site="$(get_env_val "${env_file}" SITE_ADDRESS)"
  http_port="$(get_env_val "${env_file}" HTTP_PORT)"
  http_port="${http_port:-80}"
  if [[ "${site}" == ":80" || "${site}" == http://* ]]; then
    echo "http://127.0.0.1:${http_port}"
  else
    echo "https://${site}"
  fi
}

# Parse PostgreSQL URL components via python3 without printing the password.
# Outputs 4 lines: host, port, user, dbname (password written to $2 with chmod 600).
to_native_path() {
  local p="$1"
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$p"
  else
    echo "$p"
  fi
}

extract_pgpass_from_url() {
  local db_url="$1" pgpass_path="$2"
  local py_path
  py_path="$(to_native_path "${pgpass_path}")"
  python3 - "${db_url}" "${py_path}" <<'PY'
import os, sys, urllib.parse
raw_url, out_path = sys.argv[1], sys.argv[2]
parsed = urllib.parse.urlsplit(raw_url)
if not parsed.scheme.startswith("postgresql"):
    raise SystemExit("ERROR: DATABASE_URL must start with postgresql+asyncpg://")
host = parsed.hostname or ""
port = str(parsed.port or 5432)
user = urllib.parse.unquote(parsed.username or "")
password = urllib.parse.unquote(parsed.password or "")
dbname = urllib.parse.unquote((parsed.path or "").lstrip("/"))
if not host or not user or not dbname:
    raise SystemExit("ERROR: DATABASE_URL is missing host, user, or database name")
def esc(v: str) -> str:
    return v.replace("\\", "\\\\").replace(":", "\\:")
fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.write(f"{esc(host)}:{port}:{esc(dbname)}:{esc(user)}:{esc(password)}\n")
print(host)
print(port)
print(user)
print(dbname)
PY
}
