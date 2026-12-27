# Krikbuzz Live — Production Deployment Runbook

Krikbuzz Live supports three composable production deployment modes using **Caddy 2**, **FastAPI**, **PostgreSQL 18**, optional **Redis 8**, and a compiled **React + Vite** static bundle.

> For low-memory sizing, measured benchmarks, Redis audit, connection budgets, storage/bandwidth projections, and swap guidance, see [LOW_MEMORY.md](LOW_MEMORY.md).

## Supported Modes

| Mode | Files | Local Postgres | Redis | Backends | Intended Host |
|---|---|---|---|---|---|
| **A — `self-hosted`** | `compose.prod.yaml` | Yes (PG 18) | Yes (Pub/Sub) | 1 (or 2 with `--profile scale`) | ≥ 2–4 GiB VM (e.g. `Standard_B2als_v2`) |
| **B — `extdb`** | `compose.prod.extdb.yaml` | **No** (external TLS) | **No** (`EVENT_BUS=local`) | 1 | **1 GiB VM** (e.g. `Standard_B2ats_v2`) + managed PG 18 |
| **C — `extdb-scale`** | `compose.prod.extdb.yaml` + `compose.prod.extdb-scale.yaml` | **No** (external TLS) | Yes (Pub/Sub) | 2 | ≥ 2 GiB VM + managed PG 18 |

```mermaid
flowchart LR
  User["Browser / Client\nHTTPS & WSS :443"] --> Caddy["caddy (static /srv + proxy)"]
  subgraph Edge["edge network (172.29.0.0/24)"]
    Caddy --> B1["backend (:8000, 1 worker)"]
    Caddy -. "Mode C / --profile scale" .-> B2["backend-2 (:8000, 1 worker)"]
  end
  B1 --> DB[("PostgreSQL 18\n(Mode A: internal data net\nModes B/C: external TLS verify-full)")]
  B2 -.-> DB
  B1 -. "Mode A/C only" .-> R[("Redis 8\n(Pub/Sub only, internal net)")]
  B2 -.-> R
```

## Security & Network Boundaries

- **Only Caddy publishes host ports** (`80/tcp`, `443/tcp`, optional `443/udp`). PostgreSQL (`5432`), Redis (`6379`), and FastAPI (`8000`) are never published publicly.
- **Container hardening:** `backend`, `backend-2`, and `caddy` run with `read_only: true`, `cap_drop: [ALL]` (`NET_BIND_SERVICE` only on Caddy), `security_opt: [no-new-privileges:true]`, bounded `pids_limit`, `ulimits`, and `tmpfs` `/tmp`. Backend runs as non-root `uid 10001` (`app`).
- **Same origin:** `/`, `/status`, `/api/*`, and `/ws` share `https://krikbuzz.krrishbhanushali.tech`.
- **Trusted proxy headers:** `TRUSTED_PROXIES=172.29.0.0/24` matches the fixed `edge` subnet so `X-Forwarded-For` is trusted only from Caddy.
- **External PostgreSQL TLS:** Modes B and C default to `DB_SSL_MODE=verify-full` (TLS 1.2+, full certificate chain + hostname verification). In `APP_ENV=production`, `require`, `allow`, and `prefer` are rejected; incompatible libpq URL query parameters (`sslmode`, `sslrootcert`, `channel_binding`) are stripped cleanly before passing to `asyncpg`.
- **Azure PostgreSQL firewall:** Prefer private connectivity where practical and affordable. If using a public endpoint, allow **only** the VM's static outbound IPv4 and require `verify-full` TLS. Never enable unrestricted firewall rules or "Allow access from all Azure services" by default.
- **Least-privilege migrations:** `migrate` runs once before backend containers start and reads `DATABASE_URL` (or optional higher-privilege `MIGRATION_DATABASE_URL`) directly from `os.environ` without receiving `JWT_SECRET` or AI API keys.

## Prebuilt Images (Recommended for 1 GiB VMs)

Avoid building React/Python images on a 1 GiB VM.

### Option 1 — GitHub Container Registry (GHCR)

Trigger `.github/workflows/images.yml` manually (`workflow_dispatch` on `main`). It builds `linux/amd64` images only (`linux/arm64` is unverified locally) using built-in `GITHUB_TOKEN`, pushes immutable `sha-<short>` tags, and prints exact `@sha256:...` digests in the run summary.

Set those pinned references in `.env.production`:

```dotenv
BACKEND_IMAGE=ghcr.io/<owner>/krikbuzz-backend@sha256:<digest>
EDGE_IMAGE=ghcr.io/<owner>/krikbuzz-edge@sha256:<digest>
```

Deploy without building on the VM:

```bash
./deploy/deploy.sh --mode extdb --prebuilt
```

### Option 2 — Offline `docker save` / `docker load`

Measured combined archive size for both images: **`95.8 MB`**.

```bash
# On a build machine
docker compose -f compose.prod.extdb.yaml build backend caddy
docker image save -o krikbuzz-images.tar krikbuzz-backend:sha-<short> krikbuzz-edge:sha-<short>

# On the VM
docker load -i krikbuzz-images.tar
./deploy/deploy.sh --mode extdb --prebuilt
```

## Exact Deployment Commands

First bootstrap Ubuntu Server 24.04 LTS (idempotent; Docker Engine, UFW 22/80/443, journald cap, optional `SWAP_SIZE_GB=1` or `2` swapfile with `0600` permissions):

```bash
sudo SWAP_SIZE_GB=2 ./deploy/setup-server.sh "$USER"
```

Create `.env.production` from `.env.production.example` (`chmod 600 .env.production`) and generate secrets:

```bash
openssl rand -hex 24      # POSTGRES_PASSWORD (Mode A) or DB password
openssl rand -base64 48   # JWT_SECRET (required in production, >= 32 bytes)
```

Deploy each mode:

```bash
# Mode A — self-hosted Postgres + Redis + 1 backend + Caddy
./deploy/deploy.sh --mode self-hosted

# Mode B — low-memory external Postgres (no local Postgres, no Redis)
./deploy/deploy.sh --mode extdb --prebuilt

# Mode C — external Postgres + Redis + 2 backends + Caddy
./deploy/deploy.sh --mode extdb-scale --prebuilt
```

Verify manually:

```bash
./deploy/verify.sh --mode extdb --url https://krikbuzz.krrishbhanushali.tech
```

Create an administrator (CLI only, never via public signup):

```bash
docker compose -f compose.prod.extdb.yaml --env-file .env.production exec backend \
  python -m krikbuzz.cli create-admin --email admin@example.com --name "Krikbuzz Admin"
```

## Backups, Recovery & Disaster Tiers

| Tier | Scope | How |
|---|---|---|
| **Azure-managed automated backups** | Point-in-time recovery (PITR) for Flexible Server (32 GiB allowance) | Managed by Azure; verify retention and restore SLA when provisioned |
| **Application-managed logical backups** | Schema + data dump (`.sql.gz` + `.sha256`, `0600`) | `./deploy/backup.sh --mode self-hosted\|extdb` (uses temporary `0600` `.pgpass` inside ephemeral client container; zero password on CLI) |
| **Independent off-host backups** | Protects against VM/subscription loss | Copy verified `.sql.gz` + `.sha256` off-host (e.g. encrypted local copy or separate storage) |

Restore requires **both** `--confirm` and `--target-db <db-name>` matching the configured database:

```bash
./deploy/restore.sh /opt/krikbuzz/backups/krikbuzz-YYYYMMDDTHHMMSSZ.sql.gz \
  --confirm --target-db krikbuzz --mode extdb
```

## Rollback

```bash
./deploy/rollback.sh --mode extdb
# or explicitly:
./deploy/rollback.sh --mode extdb --backend-image <prev-ref> --edge-image <prev-ref>
```

Rollback swaps backend and Caddy/SPA images atomically and intentionally skips automatic schema downgrades. If an incompatible migration was applied, restore a pre-deploy backup or run a reviewed forward fix.

## Local Production Rehearsal (No Azure Needed)

Mode A plain-HTTP rehearsal (set `SITE_ADDRESS=:80`, `HTTP_PORT=18080`, `CORS_ALLOWED_ORIGINS=http://127.0.0.1:18080`, `DB_SSL_MODE=disable` in a scratch env file outside Git):

```bash
docker compose -f compose.prod.yaml --env-file /tmp/env.rehearsal up -d --build --wait
ENV_FILE=/tmp/env.rehearsal ./deploy/verify.sh --mode self-hosted --url http://127.0.0.1:18080
docker compose -f compose.prod.yaml --env-file /tmp/env.rehearsal down -v
```

Never run `docker compose down -v` against production or development volumes containing real data.

## Azure Prerequisites & Cost Guardrails (Phase 11B+ / Future)

- Keep the Azure for Students spending limit **enabled** (target personal spend **₹0**, max **₹500**).
- Verify exact billing currency and SKU availability in your permitted region (`indiasouthcentral`, `malaysiawest`, `eastasia`, `koreacentral`, `polandcentral`) before provisioning.
- Configure budget alerts at 50%, 75%, and 90% of remaining credits.
- Keep `AI_PROVIDER=disabled` until provider deployment, quotas, and privacy terms are confirmed in Phase 11D.
- Never open ports `5432`, `6379`, or `8000` in the Azure NSG; restrict SSH `22` to your administrator IP.

## Troubleshooting

- **`Unverified TLS ('require') is rejected in production`:** Set `DB_SSL_MODE=verify-full` (and remove `?sslmode=require` from `DATABASE_URL`). If using a non-system CA, mount it and set `DB_SSL_CA_FILE`.
- **`PGSSLROOTCERT` / certificate verification failure in `backup.sh` or `restore.sh`:** The `postgres:18-alpine` client image includes `ca-certificates-bundle` (118 roots; omits legacy `DigiCert Global Root CA`), and `libpq` ignores it unless `PGSSLROOTCERT` is set. Both scripts now pass `PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt` automatically when `DB_SSL_CA_FILE` is empty and `DB_SSL_MODE` is `verify-full`/`verify-ca`. To pin a custom CA or the VM's host bundle, set `DB_SSL_CA_FILE=/etc/ssl/certs/ca-certificates.crt` — never disable TLS verification.
- **`DB_SSL_MODE conflicts with sslmode query parameter`:** Set TLS policy in one place only (prefer `DB_SSL_MODE=verify-full` and omit `sslmode` from `DATABASE_URL`).
- **Brief `503` after Redis restart in Mode C:** Expected while Caddy's `health_interval 10s` probes `/api/ready` and re-enables both upstreams.
- **403 on WebSocket upgrade:** Ensure `CORS_ALLOWED_ORIGINS` matches the exact browser origin (`https://krikbuzz.krrishbhanushali.tech` or `http://127.0.0.1:<port>`).
