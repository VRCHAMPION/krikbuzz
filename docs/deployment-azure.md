# Azure Deployment Guide (Production Mode B)

This document describes the verified **Mode B** (`compose.prod.extdb.yaml`: single backend, external managed PostgreSQL 18, Caddy HTTPS, local event bus) deployment topology and operating procedures.

## 1. Current Production Topology (Verified)

| Layer | Configuration |
| --- | --- |
| **Region** | Azure **Korea Central** (`koreacentral`) |
| **Application VM** | `Standard_B2ats_v2` Linux VM (2 vCPU, 1 GiB RAM, Ubuntu Server 24.04 LTS x64), Standard SSD LRS OS disk, Standard static public IPv4 |
| **Database** | Azure Database for PostgreSQL Flexible Server, **`Standard_B2ats_v2`** (2 vCores), **32 GiB** storage, **PostgreSQL 18**, external TLS **`DB_SSL_MODE=verify-full`** |
| **Edge / TLS** | Caddy 2 automatic Let's Encrypt HTTPS (HTTP/2 + HTTP/3), static React SPA + `/api/*` and `/ws` reverse proxy |
| **Event Bus** | `EVENT_BUS=local` (in-process `LocalBus` + PostgreSQL tail poll; no Redis container required in Mode B) |
| **AI Provider** | Azure OpenAI / Foundry **`gpt-oss-120b` `GlobalStandard`**, **`AI_COMMENTARY_MODE=priority`**, durable budget guard (`$1/day`, `$40` total, `$1` emergency reserve) |
| **Capacity Note** | Sized for low-cost continuous demo traffic (observed ~176 MiB combined app container RAM). **100,000 concurrent users has NOT been tested** and would require horizontal WebSocket edge nodes, sharded pub/sub, CDN snapshot caching, read replicas, PgBouncer, and a dedicated egress budget. |

> **Cost & billing disclaimer:** Azure budget alerts are **not** hard spending caps. Verify active student free-tier eligibility, credit balance, and regional pricing directly in the Azure Portal.

---

## 2. Resources

| Type | Resource | Notes |
| --- | --- | --- |
| **Required** | Linux VM (`Standard_B2ats_v2`, 2 vCPU, 1 GiB RAM, Ubuntu 24.04 LTS x64) | Static public IPv4; host OS disk sized minimally; configure `1–2 GiB` swapfile |
| **Required** | Azure Database for PostgreSQL Flexible Server (`Standard_B2ats_v2`, 2 vCores, PG 18) | 32 GiB storage; enable automated backups/PITR; verify `verify-full` TLS |
| **Required** | DNS `A` record (`krikbuzz.krrishbhanushali.tech` → VM IPv4) | Do not touch apex portfolio site |
| **Optional** | Azure OpenAI / Microsoft Foundry deployment | Keep `AI_PROVIDER=disabled` until deployment, quotas, and privacy terms are verified |
| **Optional** | Managed Redis (`Mode C` only) | **Not required** in Mode B; omit to stay within 1 GiB / ₹0 target |
| **Optional** | Off-host encrypted backup storage (e.g., Blob Storage or local copy) | Complements Azure PITR |

## 3. Environment Variables (`.env.production`, `chmod 600`)

Start from [`.env.production.example`](../.env.production.example). Never commit `.env.production`:
- **Database:** `DATABASE_URL` (`postgresql+asyncpg://...`), optional higher-privilege `MIGRATION_DATABASE_URL`, `DB_SSL_MODE=verify-full`, `DB_SSL_CA_FILE` (if using custom CA bundle; Azure public root CAs typically validate against system roots), `DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=5`.
- **App/Auth:** `APP_ENV=production`, `JWT_SECRET` (`openssl rand -base64 48`), `CORS_ALLOWED_ORIGINS=https://krikbuzz.krrishbhanushali.tech`, `SITE_ADDRESS=krikbuzz.krrishbhanushali.tech`, `TRUSTED_PROXIES=172.29.0.0/24`.
- **Event bus / simulator:** `EVENT_BUS=local`, `SIMULATOR_ENABLED=true`, `SIMULATOR_INTERVAL_MS=2800`.
- **Images:** `BACKEND_IMAGE=<pinned-ref>`, `EDGE_IMAGE=<pinned-ref>` (use `@sha256:...` digests).
- **AI (optional):** `AI_PROVIDER=disabled` (default safe fail-closed) or `azure_openai` with `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_AUTH_MODE`, `AZURE_OPENAI_API_KEY`, `AI_BUDGET_ENABLED=true`, `AI_TOTAL_BUDGET_USD`, `AI_DAILY_BUDGET_USD`, `AI_EMERGENCY_RESERVE_USD`.
- **Push (optional):** `PUSH_ENABLED=false` (default) or `true` with `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`.

## 4. Networking, TLS & Security Rules

1. **PostgreSQL networking:** Prefer private access where affordable; if using a public endpoint, allow **only** the VM's static outbound IPv4. Never enable `0.0.0.0/0` or unrestricted Azure-services access by default.
2. **PostgreSQL TLS & CA bundles:** Keep `DB_SSL_MODE=verify-full` (TLS 1.2+ certificate + hostname check). In `APP_ENV=production`, `require`, `allow`, and `prefer` are rejected by `infra/db/connect.py`.
   - The backend/migration image (`python:3.14-slim`) **already includes** `ca-certificates` (`148` root CAs, including `DigiCert Global Root G2`, `DigiCert Global Root CA`, and `Microsoft RSA Root Certificate Authority 2017`) and enforces bundle presence at build time in `backend/Dockerfile.prod`.
   - The `postgres:18-alpine` client image used by `deploy/backup.sh` and `deploy/restore.sh` ships `ca-certificates-bundle` (`118` root CAs; omits legacy `DigiCert Global Root CA`) and `libpq` ignores it unless `PGSSLROOTCERT` is set. Those scripts now pass `PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt` automatically for `verify-full`/`verify-ca` when `DB_SSL_CA_FILE` is empty.
   - If your managed server requires an additional root CA or you want to pin the VM's host bundle, mount it read-only (for example `-v /etc/ssl/certs/ca-certificates.crt:/etc/ssl/certs/ca-certificates.crt:ro`) and set `DB_SSL_CA_FILE=/etc/ssl/certs/ca-certificates.crt` — **never** disable certificate verification.
3. **VM NSG & UFW:** Allow inbound `22/tcp` (**restricted to your admin IP only**), `80/tcp` (ACME HTTP-01 + redirect), and `443/tcp` (+ optional `443/udp` for HTTP/3). **Never** expose `5432`, `6379`, or `8000`.
4. **Caddy TLS & WebSocket proxying:** [deploy/Caddyfile](../deploy/Caddyfile) automatically provisions/renews Let's Encrypt certs, terminates HTTPS, serves `/srv` static assets with CSP/HSTS/`nosniff`, and reverse-proxies `/api/*` and `/ws` (native WS upgrade) to `backend:8000`. Verify after DNS propagates via `curl -fsS https://krikbuzz.krrishbhanushali.tech/api/ready`.

## 5. Image Delivery (Avoid Building on 1 GiB VM)

- **Recommended — GHCR:** Manually trigger `.github/workflows/images.yml` (`workflow_dispatch` on `main`), copy the emitted `@sha256:...` digests into `.env.production`, then run `./deploy/deploy.sh --mode extdb --prebuilt`.
- **Offline alternative:** Build on a workstation, `docker image save` (`~96 MB` combined archive observed in Phase 11B), copy via `scp`, `docker load`, then `./deploy/deploy.sh --mode extdb --prebuilt`.

## 6. Bootstrap, Migrate, Verify & Admin

```bash
# 1. Bootstrap Ubuntu 24.04 (Docker, UFW, journald cap, 2 GiB swapfile with 0600 perms)
sudo SWAP_SIZE_GB=2 ./deploy/setup-server.sh "$USER"

# 2. Deploy prebuilt Mode B stack (runs `migrate` alembic upgrade head before backend starts)
./deploy/deploy.sh --mode extdb --prebuilt

# 3. Smoke-test HTTPS, readiness, snapshot, and WS
./deploy/verify.sh --mode extdb --url https://krikbuzz.krrishbhanushali.tech

# 4. Provision admin account (interactive hidden password prompt; never public signup)
docker compose -f compose.prod.extdb.yaml --env-file .env.production exec backend \
  python -m krikbuzz.cli create-admin --email admin@example.com --name "Krikbuzz Admin"
```

## 7. Resource Limits, Logging, Restarts & Monitoring

- **Memory caps (Mode B):** `backend: 480m`, `caddy: 96m`, `migrate: 256m` (one-shot exit). Local peak measured `123.02 MiB` combined (`4` max PG connections). Adding OS (~180–250 MiB) + Docker (~60–100 MiB) leaves ~450–550 MiB headroom at 50 clients (local estimate; not measured on Azure).
- **Log rotation:** `json-file` driver capped at `10m × 3` files per container (`setup-server.sh` also caps `journald`).
- **Restart policy:** `unless-stopped` for `backend` and `caddy`; `no` for `migrate`.
- **Health monitoring:** Poll `/api/health`, `/api/ready`, and `/api/freshness` (503 if newest delivery >30 s old) using an external free uptime monitor; verify container status with `docker compose ps` and `docker stats --no-stream`.

## 8. Backups, Restore, Rollback & Cost Cleanup

- **Backup:** `./deploy/backup.sh --mode extdb` produces a `0600` `.sql.gz` dump + `.sha256` checksum. Copy periodically off-host and rely on Azure Flexible Server PITR for point-in-time recovery.
- **Restore (explicit confirmation required):** `./deploy/restore.sh <backup.sql.gz> --confirm --target-db <db> --mode extdb`. Always rehearse against an isolated database first.
- **Rollback:** `./deploy/rollback.sh --mode extdb --backend-image <prev-ref> --edge-image <prev-ref>`. Does not auto-downgrade schema; restore a backup or apply a forward fix for incompatible migrations.
- **Cost monitoring:** Set Azure Cost Management alerts at 50%, 75%, and 90% of remaining credits, monitor outbound data transfer (Azure Korea Central Retail API includes `100 GB/month` free Standard Data Transfer Out; verify portal metering), and review `ai_usage_daily` / `ai_budget_state` when AI is enabled.
- **Teardown / cleanup (post-competition, after 31 Jan 2027):** Export final backups, delete the resource group containing the VM, public IP, disk, PostgreSQL Flexible Server, and optional AI deployment, and remove the `krikbuzz` DNS `A` record.
