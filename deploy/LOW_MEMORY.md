# Low-Memory Deployment & Capacity Reference

Technical audit and local benchmark evidence for running Krikbuzz Live on a **1 GiB RAM burstable VM** (`Standard_B2ats_v2`: 2 vCPU, 1 GiB RAM, Ubuntu 24.04 LTS) with external managed PostgreSQL 18 (`Standard_B1ms`: 1 vCore, 2 GiB RAM, 32 GiB storage, TLS required).

> **Important:** All runtime numbers below come from **isolated local Docker Desktop tests** (Linux containers on Windows 11), **not** from an Azure VM or Azure Flexible Server. Network latency, burstable CPU credits, and disk IOPS on Azure remain unverified until deployed.

## 1. Redis Dependency Audit (Code-Verified)

Redis is **optional for single-instance operation** (`EVENT_BUS=local`, no `REDIS_URL`).

| Subsystem | Requires Redis? | Authoritative Backing |
|---|---|---|
| Live WebSocket fan-out (1 backend) | No (`LocalBus`) | In-process ring (`WS_RING_SIZE=512` in Mode B) + PG tail poll (`300 ms`) |
| Cross-instance WebSocket fan-out (2+ backends) | **Yes** (`RedisBus`) | Redis Pub/Sub (`--save "" --appendonly no`) |
| Authentication & JWT sessions | No | Stateless HS256 + PostgreSQL `users` table |
| Login / signup / ask / prediction rate limits | No | PostgreSQL `rate_counters` |
| Chat persistence & rolling 10s rate limit | No | PostgreSQL `chat_messages` |
| Predictions, settlement & leaderboards | No | PostgreSQL transactional tables + bounded `OrderedDict` caches |
| Commentary jobs & AI workers | No | PostgreSQL `ball_commentary` + bounded in-process semaphores |
| Simulator leader election | No | PostgreSQL `simulator_leases` |
| Readiness probe | Only if `EVENT_BUS=redis` | Checks PostgreSQL + (Redis when configured) |

Because Redis holds zero durable state, Mode B (`compose.prod.extdb.yaml`) omits Redis entirely with zero loss of security, durability, or functionality. Mode C (`compose.prod.extdb-scale.yaml`) retains Redis with `--maxmemory 64mb --maxmemory-policy noeviction` so Pub/Sub never silently drops keys.

## 2. Database Connection Budget

Every endpoint releases its auth DB session before running downstream handlers (`api/deps.py`), WebSockets never hold pooled sessions across their lifetime, and AI calls never run inside DB transactions.

| Configuration | `DB_POOL_SIZE` | `DB_MAX_OVERFLOW` | Max Runtime Conns | Observed Peak (Local) |
|---|---:|---:|---:|---:|
| Mode B (1 backend, extdb) | 3 | 5 | **8** | **4** (50 WS + mixed HTTP) |
| Mode A (1 backend, self-hosted) | 5 | 5 | **10** | — |
| Mode C (2 backends, extdb-scale) | 5 | 5 | **20** (2 × 10) | **6** (idle + 20 WS) |
| Alembic `migrate` (one-shot, `NullPool`) | — | — | **1** (exits before app starts) | 1 |

Additional safety controls: `DB_POOL_TIMEOUT_S=10.0`, `DB_POOL_RECYCLE_S=1800` (guards against idle cloud NAT/firewall drops), `DB_CONNECT_TIMEOUT_S=5.0`, and `DB_STATEMENT_TIMEOUT_MS=15000` (runtime only; omitted for migrations). PgBouncer is not required at this connection count.

## 3. Container Memory & Host Headroom Budget (1 GiB VM)

| Component | Hard Limit | Reservation | Measured Idle (Local) | Measured Peak (Local) |
|---|---:|---:|---:|---:|
| `backend` (Mode B, `WS_RING_SIZE=512`) | `480m` | `192m` | `106.8 MiB` | `125.1 MiB` |
| `caddy` (static React + reverse proxy) | `96m` | `32m` | `12.02 MiB` | `21.78 MiB` |
| `migrate` (runs before `backend` only) | `256m` | — | one-shot | exits before app |
| **Combined steady-state** | **`576 MiB`** | `224 MiB` | **`118.82 MiB`** | **`146.88 MiB`** |
| Remaining for Ubuntu, Docker, SSH, page cache | **`~448 MiB`** | — | — | — |

Optional **1–2 GiB swapfile** (`sudo SWAP_SIZE_GB=2 ./deploy/setup-server.sh`, `chmod 600`) provides emergency headroom only — never treat swap as a substitute for physical RAM. Use `--prebuilt` images so builds never run on the VM.

## 4. Local Benchmark Measurements

Mode B sustained mixed workload (`compose.prod.extdb.yaml`, external TLSv1.3 `verify-full` PostgreSQL 18, `EVENT_BUS=local`, `AI_PROVIDER=disabled`, `50` WS clients, `2800 ms` delivery interval, `304 s`, 10 clients performing disconnect + replay recovery):

| Metric | Mode B (50 WS, 304 s) | Mode C (20 WS baseline, 2 backends + Redis) |
|---|---:|---:|
| Idle RAM (app containers) | `118.82 MiB` (`106.8` + `12.02`) | `191.93 MiB` (`86.77` + `87.11` + `6.57` + `11.48`) |
| Peak RAM (app containers) | `146.88 MiB` (`125.1` + `21.78`) | — (short baseline) |
| Avg / Peak CPU (`backend`) | `7.56%` / `79.25%` | `1.51%` / `1.05%` idle |
| Delivery frames received | `5,400 / 5,400` | `120 / 120` |
| Duplicates / gaps / out-of-order | `0 / 0 / 0` | `0 / 0 / 0` |
| Live latency `p50` / `p95` / `p99` / `max` | `27.7 / 44.2 / 60.9 / 87.7 ms` | `27.6 / 35.0 / 35.3 / 35.4 ms` |
| Deliveries over `1 s` | `0` | `0` |
| Reconnects / failures | `10 / 0` | `ws_load restart`: `0.9/client`, `0` dup, `1012` clean close |
| PostgreSQL connections | `min 3 / avg 3.9 / max 4` | `6` |
| OOM kills / container restarts | `0 / 0` | `0 / 0` |

HTTP workload during Mode B run: `snapshot 59/59`, `leaderboard 59/59`, `prediction 29/29`, `commentary 14/14`, `chat 19` (`503 MODERATION_UNAVAILABLE`, expected because `AI_PROVIDER=disabled`), `ask 53 ok / 6 HTTP 429` (all 59 requests originated from 1 IP at `12/min`, hitting `ASK_RATE_LIMIT=10/60s` as designed).

## 5. Storage Projections (PostgreSQL 18)

Simulator pace: `2800 ms`/ball → `~30,857` balls/day, `~1.17M` balls in 38 days, `~2.78M` balls in 90 days (slightly fewer accounting for commit time and cycle transitions).

**Measured locally (after 118 deliveries, 1 match cycle, `AI_PROVIDER=disabled`):**
- `balls`: `221,184 B` (`118` rows; ~`1.87 KiB`/row including initial page overhead & indexes)
- `ball_commentary`: `122,880 B` (`118` rows; ~`1.04 KiB`/row before LLM text is stored)
- `match_cycles`: `180,224 B` (`1` row; ~`240` deliveries/cycle → ~`128` cycles/day)
- `outbox_events`: `81,920 B` (`36` rows)
- Total database size incl. PG system catalogs: `9.15 MiB` (`9,590,463 B`)

**Estimated steady-state projection** *(excludes heavy chat spikes, bloat, WAL spikes, and backups; add 2× safety margin for indexes/TOAST/autovacuum)*:
- **38 days (~1.17M balls):** `balls` ≈ `1.5–2.2 GiB` + `ball_commentary` (with ~150-char text) ≈ `0.8–1.4 GiB` + `match_cycles` ≈ `0.5–0.9 GiB` + `outbox`/`predictions`/`chat` ≈ `0.3–1.0 GiB` → **~3.1–5.5 GiB raw (≈ 6–11 GiB with 2× overhead/WAL buffer)**.
- **90 days (~2.78M balls):** **~7.4–13 GiB raw (≈ 15–26 GiB with 2× overhead)**.
- **32 GiB Flexible Server assessment:** Sufficient for the 38-day competition window (through 31 Jan 2027) with comfortable headroom, assuming no runaway chat/ops spam. Note historical `balls`, `ball_commentary`, and `match_cycles` grow continuously without retention pruning (not added automatically to preserve history).

## 6. Outbound Bandwidth Projections (15 GB Allowance Note)

**Measured uncompressed payload sizes:** `ball` WS frame avg **`949.7 B`** (`max 1,161 B`), `snapshot` **`5,334 B`**.

| Concurrent WS Clients | Ball Broadcasts / Day (30,857 balls) | Approx. Outbound / 30 Days (raw WS balls only) |
|---:|---:|---:|
| 0 (idle) | ~0 MB | ~0 MB (API probes only) |
| 10 | ~0.29 GB/day | ~8.8 GB |
| 50 | ~1.47 GB/day | ~44 GB |
| 100 | ~2.93 GB/day | ~88 GB |
| 500 | ~14.7 GB/day | ~440 GB |

*Note:* Actual egress also includes initial HTML/JS/CSS/fonts (cached 1 yr via `immutable` on `/assets/*`), snapshots, heartbeats (5 s), commentary frames, chat, and TCP/TLS overhead. Note Azure's displayed 15 GB outbound transfer allowance applies to sustained concurrent fan-out: **even ~18–20 continuously connected 24×7 clients** would approach 15 GB/month on raw uncompressed WS ball frames (and `--ws-per-message-deflate` is intentionally off to share serialized frames). Verify actual Azure billing/egress metering before inviting large continuous loads.

## 7. Known Limitations & Unverified Cloud Items

- Tested on Docker Desktop (x86_64, fast loopback), **not** on Azure `Standard_B2ats_v2` CPU-credit throttling or remote `Standard_B1ms` RTT.
- `AI_PROVIDER=disabled` during Mode B benchmark; live LLM requests add outbound HTTPS connections (bounded via `httpx.Limits`), small JSON payloads, and `ball_commentary` text storage.
- `linux/arm64` (`Standard_B2pts_v2`) builds are **unverified**; `.github/workflows/images.yml` targets `linux/amd64` only.
- Azure billing currency, spending limit behavior, overlapping free-service allowances, and `Standard_B2ats_v2` / `Standard_B1ms` regional stock are **unverified** until Phase 11B/11C provisioning.
