# Performance, Benchmarks, and Scalability

All measurements below were captured on a **local Docker Desktop (Windows 11) environment**, unless explicitly labeled as projections or historical phase artifacts. **They do not represent measured Azure VM latency, public internet RTT, or 100,000-user production capacity.**

---

## 1. Reproduced Measurements & Raw Artifact Inventory

| Suite / Benchmark | Environment | Key verified metrics | Source evidence |
| --- | --- | --- | --- |
| **Cricket engine 1,000-match verification** | Local Python 3.14 (`seed=2026`, offline) | `1,000/1,000` completed · `234,359` deliveries · `0` failed · `0` invalid states · `44.9s` · 1st inn avg `164.3` (min `47`, max `262`) · 2nd inn avg `150.9` · chase wins `53.9%` · ties `2.6%` · wides `2.48%` · no-balls `0.48%` | Phase 17 run (`python -m krikbuzz.domain.cricket.verify --matches 1000 --seed 2026 --json`) |
| **Mode B 1 GiB-profile WS + fault benchmark** | Local `compose.prod.extdb.yaml` (`backend 480m`, `caddy 96m`, PG 18 TLS, mock Azure `429` injection) | `185.9s` · cold start `14.78s` · `50` WS clients · `3,200/3,200` deliveries (`0` dups, `0` gaps, `0` OOO, `10` reconnects) · p50 `14.6 ms`, p95 `44.5 ms`, p99 `113.5 ms`, max `527.6 ms` · peak backend `104.7 MiB`, Caddy `18.91 MiB`, combined **`123.02 MiB`** · peak CPU `38.46%` · max PG conns `4` · `0` restarts / `0` OOM · all 6 HTTP pollers `18/18 ok` | Raw JSON: `phase17_modeb_report.json` (Phase 17 run; local scratch artifact) |
| **Mode C multi-instance scale ladder** | Local 2× backend + Redis 8 + Caddy + PG 18 | `100` clients: `1,200/1,200` deliv, p99 `76.8 ms`, `7` PG conns · `250` clients: `3,000/3,000`, p99 `126.9 ms`, `8` PG conns · `500` clients: `6,000/6,000`, p50 `136.5 ms`, p95 `187.7 ms`, p99 **`227.4 ms`**, max `241.5 ms`, `8` PG conns, backend `101.6` + `100.8` MiB, Caddy `77.04` MiB, Redis `6.89` MiB | Raw JSON: `phase13_scale_ladder.json` (Phase 13 historical local benchmark) |
| **Mode C Caddy leader failover** | Local 2× backend + Redis 8 + Caddy | Killed active leader (`backend-2`), `20` WS clients via Caddy only · failover **`9.78s`** · old leader rejoined `1.58s` · `active_leaders_after: 1` · `380/380` WS deliveries · `0` gaps, `0` dups, `0` OOO · `max_final_lag_balls: 0` | Raw JSON: `phase14_caddy_failover.json` (Phase 14 historical local benchmark) |
| **Mode C fault injection (Redis stop, restarts, AI errors)** | Local 2× backend + Redis 8 + mock Azure (`384.2s`) | `50` WS clients · `138` contiguous DB balls (`0` dups) · `6,600` frames delivered · `0` missing after end · `0` dups/OOO/gaps · p99 `277.0 ms` · max PG conns `10` · `20` mock errors injected (`429`/failures) with graceful fallback | Raw JSON: `phase13_faults_report.json` (Phase 13 historical local benchmark) |
| **Frontend production bundle** | Vite 8.4.5 | Initial JS: **`170.95 kB` gz** (Phase 18: `index.js` `62.91 kB` + `vendor-react.js` `107.88 kB` + `rolldown-runtime.js` `0.44 kB` = `171.23 kB` gz vs Phase 16's `174.79 kB` gz single `598.09 kB` chunk) · CSS `14.35 kB` gz · Lazy `MatchAnalytics` `128.14 kB` gz · build `616ms`–`1.14s`, `0` warnings | Phase 18 `npm run build` |

---

## 2. Capacity Arithmetic (Checked Formulas & Units)

These are **planning estimates**, clearly separated from measured lab throughput.

### Delivery cadence & storage growth (1 continuous simulated match stream)

- **Delivery interval:** `2.8 s` per delivery (`SIMULATOR_INTERVAL_MS=2800`)
- **Deliveries per minute:** `60 / 2.8 = 21.43` deliveries/min
- **Deliveries per hour:** `3,600 / 2.8 = 1,285.7` deliveries/hr
- **Deliveries per day:** `86,400 / 2.8 = 30,857` deliveries/day
- **Deliveries over 36 days (26 Dec 2026 → 31 Jan 2027):** `36 × 30,857 ≈ 1.11 million` rows
- **Raw `balls` row payload estimate:** `~1.0–1.5 KB/row` (JSONB payload + columns + B-tree indexes) → `~31–46 MB/day`, **`~1.1–1.7 GB`** over 36 days (well under a 32 GiB PostgreSQL volume before factoring commentary/chat/logs/WAL).
- **Important operational caveat (`ISS-013`, deferred by contract):** `GET /api/matches/demo/balls` already supports opt-in `?limit=1..100000` pagination (streaming in `replay_chunk` slices under `history_slots`, returning `hasMore: true` when more rows remain). However, when `limit` is omitted, it streams all rows with `seq > since` without a default hard cap to preserve existing organizer contract compatibility (`tests/live/test_api.py`). Once history reaches ~1.1M rows (~1.1–1.7 GB), clients should always initialize from `GET /api/matches/demo` (`latestSeq`) and subscribe to `/ws?since=latestSeq`. Adding a default hard cap requires an explicit contract-version decision (deferred rather than risking breaking live/replay consumers); edge rate-limiting on `since=0` without `limit` is recommended for high public traffic.

### Broadcast fan-out bandwidth (ball events only, before TLS/TCP overhead)

Assume `~0.75 KB` JSON `ball` frame every `2.8 s` plus `~70 B` heartbeat every `5 s` (`≈ 0.28 KB/s` per connected client):

- **50 concurrent clients:** `50 × 0.28 KB/s ≈ 14 KB/s` (`~0.11 Mbps` outbound; `~1.2 GB/day` continuous)
- **500 concurrent clients:** `500 × 0.28 KB/s ≈ 140 KB/s` (`~1.1 Mbps` outbound; `~12 GB/day`)
- **100,000 concurrent clients:** `100,000 × 0.28 KB/s ≈ 28 MB/s` (`~224 Mbps` steady, bursting `> 600 Mbps` immediately after a wicket/boundary frame + simultaneous commentary/chat/reconnects → **`~2.4 TB/day`** egress before HTTP snapshots!)

---

## 3. Current Capacity vs 100,000 Concurrent Fans

| Dimension | Current verified local capacity | Estimated small VM (1 GiB `Standard_B2ats_v2`) | Required for 100,000 concurrent fans (**not tested**) |
| --- | --- | --- | --- |
| **WS clients** | `50` (Mode B) / `500` (Mode C local) | Low–moderate demo traffic (~50–300 active sockets comfortably, with swap safety margin) | Horizontal gateway fleet (e.g., 20–50 stateless WS edge nodes at 2k–5k sockets each behind L4/L7 LB) |
| **Fan-out bus** | `LocalBus` (Mode B) / single Redis Pub/Sub (Mode C) | `LocalBus` (no Redis needed) | Clustered/sharded Redis Pub/Sub or Kafka/NATS hierarchical fan-out tree |
| **DB reads** | Direct PG (`4–10` conns) | Direct PG (`DB_POOL_SIZE=3`, `MAX_OVERFLOW=5`) | CDN-cached snapshots (`1s` micro-cache), read replicas, PgBouncer transaction pooling |
| **Reconnection storms** | In-process replay + DB stream | Small concurrency semaphore (`REPLAY_CONCURRENCY=4`) | Jittered client backoff, edge ring-buffer caches, dedicated replay tier separated from live ticks |
| **Bandwidth / egress** | Loopback | Azure Korea Central Retail API includes `100 GB/mo` free egress (verify portal metering; sustained 50+ 24×7 clients approach `36–44 GB/mo` uncompressed) | Dedicated egress budget / CDN + binary/compressed delta broadcast |

> **Honest conclusion:** The single 1 GiB VM (`Mode B`) is **not** designed for 100,000 concurrent fans and has not been tested on Azure hardware. It is sized specifically for reliable, low-cost continuous competition demonstration traffic with external PostgreSQL.

---

## 4. What Still Needs Cloud Measurement

- Real Azure `Standard_B2ats_v2` → PostgreSQL Flexible Server (`Standard_B2ats_v2`, 2 vCores, 32 GiB, PG 18, Korea Central) TLS RTT and commit latency.
- Steady-state memory growth over 24–72 hours under real external traffic (including OS + Docker + Caddy + backend).
- Actual public HTTPS TTFB and Lighthouse scores against `https://krikbuzz.krrishbhanushali.tech`.
