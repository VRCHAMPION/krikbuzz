# Krikbuzz Live — Production Deployment Runbook (Azure VM)

Single-host production deployment using **Caddy 2**, **PostgreSQL 18**, **Redis 8**, **FastAPI**, and a compiled **React + Vite** static bundle.

> **Target environment (Phase 11B+):** Microsoft Azure for Students, **Central India**, `Standard_B2als_v2` (2 vCPU, 4 GiB RAM, 64 GB Standard SSD, Ubuntu Server 24.04 LTS x64), planned domain `krikbuzz.krrishbhanushali.tech`.
> No paid services or external resources are created by these scripts.

## Architecture

```text
Internet (HTTPS / WSS :443, HTTP :80 -> 308 redirect)
   │
   ▼
caddy (static React /srv + reverse proxy)   ── network: edge (172.29.0.0/24) ──┐
                                                                               ▼
                                                                     backend (:8000, 1 worker)
                                                                     [optional backend-2]
                                                                               │
                                                           network: data (internal: true)
                                                                      ┌────────┴────────┐
                                                                      ▼                 ▼
                                                               postgres:18          redis:8
                                                            (pgdata_prod vol)   (Pub/Sub only)
```

- **Same origin:** `/`, `/status`, `/api/*`, and `/ws` all live on `https://krikbuzz.krrishbhanushali.tech`.
- **Network isolation:** Only Caddy publishes ports (`80`, `443`, `443/udp`). PostgreSQL, Redis, and Uvicorn are never published to the host. `data` is `internal: true`, so Caddy has zero path to PostgreSQL or Redis.
- **Trusted proxy headers:** `TRUSTED_PROXIES=172.29.0.0/24` matches the fixed `edge` bridge subnet so `X-Forwarded-For` is trusted only from Caddy.
- **Redis persistence:** Intentionally disabled (`--save "" --appendonly no`) because Redis is used solely for cross-instance Pub/Sub fan-out; PostgreSQL is the only durable source of truth.
- **Logging:** Bounded `json-file` (`10m` × `3` files per container) plus bounded `journald` (`256M`) to protect the 64 GB SSD.
- **Memory caps (4 GiB VM):** `postgres` `1024m`, `backend` `768m`, `migrate` `384m`, `redis` `128m`, `caddy` `128m` (+ 2 GiB swap for build spikes).

## 1. Local Production Rehearsal (No Azure Needed)

Test the exact production images, Caddy routing, SPA fallback, WebSockets, and headers locally on plain HTTP:

```bash
cp .env.production.example .env.production
# Edit .env.production for local rehearsal ONLY:
#   SITE_ADDRESS=:80
#   HTTP_PORT=8080
#   HTTPS_PORT=8443
#   CORS_ALLOWED_ORIGINS=http://127.0.0.1:8080
#   POSTGRES_PASSWORD=<random-hex>
#   JWT_SECRET=<random-base64-48>
#   AI_PROVIDER=disabled

docker compose -f compose.prod.yaml --env-file .env.production up -d --build --wait
./deploy/verify.sh --url http://127.0.0.1:8080
```

Clean up after rehearsal (omit `-v` to keep volumes, add `-v` to wipe rehearsal DB):

```bash
docker compose -f compose.prod.yaml --env-file .env.production down -v
```

## 2. Azure VM Setup (Phase 11B)

1. Provision `Standard_B2als_v2` (Ubuntu 24.04 LTS x64, 64 GB Standard SSD, Central India, Static Public IPv4).
2. Configure Azure Network Security Group (NSG) inbound rules:
   - TCP `22` — restrict to your own IP whenever possible.
   - TCP `80` — HTTP (ACME challenge + HTTPS redirect).
   - TCP `443` — HTTPS & WSS.
   - UDP `443` — optional (HTTP/3 QUIC).
   - Do **not** open `5432`, `6379`, or `8000`.
3. Bootstrap the server:
   ```bash
   sudo ./deploy/setup-server.sh "$USER"
   ```
4. Log out and back in so Docker group membership applies.

## 3. Configure DNS & Environment (Phase 11C)

1. Add DNS `A` record: `krikbuzz.krrishbhanushali.tech` → VM static public IPv4.
2. Clone the repository into `/opt/krikbuzz/app`.
3. Create private production config (never commit it):
   ```bash
   cp .env.production.example .env.production
   chmod 600 .env.production
   ```
   Generate secrets on the server:
   ```bash
   openssl rand -hex 24      # POSTGRES_PASSWORD
   openssl rand -base64 48   # JWT_SECRET
   ```
4. Confirm `SITE_ADDRESS=krikbuzz.krrishbhanushali.tech` and `CORS_ALLOWED_ORIGINS=https://krikbuzz.krrishbhanushali.tech`.
5. Deploy:
   ```bash
   ./deploy/deploy.sh
   ```
   Caddy automatically obtains and renews Let's Encrypt TLS certificates in the persistent `caddy_data` volume.

## 4. Create Administrator Account

Administrators can only be created via the CLI (never through public signup):

```bash
docker compose -f compose.prod.yaml --env-file .env.production exec backend \
  python -m krikbuzz.cli create-admin --email admin@example.com --name "Krikbuzz Admin"
```

## 5. Backups & Restore

```bash
# Take a verified compressed backup (+ .sha256 checksum)
./deploy/backup.sh

# Daily cron at 03:15 UTC
# 15 3 * * * cd /opt/krikbuzz/app && ./deploy/backup.sh >> /opt/krikbuzz/backups/backup.log 2>&1

# Restore (requires explicit --confirm)
./deploy/restore.sh /opt/krikbuzz/backups/krikbuzz-YYYYMMDDTHHMMSSZ.sql.gz --confirm
```

## 6. Rollback

`deploy.sh` records the prior commit tag in `deploy/.prev_tag`:

```bash
./deploy/rollback.sh
# or target a specific locally retained image tag:
./deploy/rollback.sh --to <git-sha>
```

Rollback swaps `krikbuzz-backend` and `krikbuzz-edge` atomically (frontend assets are baked into the Caddy image) and intentionally skips automatic database downgrades.

## 7. Optional Two-Instance Scaling (Phase 12 / G1)

In `.env.production`:
```dotenv
EVENT_BUS=redis
BACKEND_UPSTREAMS=backend:8000 backend-2:8000
```
Then deploy with:
```bash
./deploy/deploy.sh --scale
```
Both instances share PostgreSQL and Redis Pub/Sub; only one holds the automatic simulator lease at any time.

## 8. Azure Credit & Cost Guardrails

- Keep the Azure for Students spending limit **enabled**.
- Target personal expenditure: **₹0** (absolute cap ₹500).
- Set Azure Cost Management budget alerts at 50%, 75%, and 90% of remaining credits.
- Keep `AI_PROVIDER=disabled` until Azure OpenAI (or Groq fallback) availability and quotas are verified in Phase 11D.
