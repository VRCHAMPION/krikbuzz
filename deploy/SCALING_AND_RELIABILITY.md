# Krikbuzz Live — Scaling, Distributed Consistency & Reliability (Phase 13)

> **Evidence boundary:** All benchmarks below were measured **locally** on Docker Desktop with real independent backend containers, external TLS (`verify-full`) PostgreSQL 18, Redis 8, Caddy 2, and a local mock Azure OpenAI v1 server. **100,000-client figures are theoretical projections only — NOT tested capacity.** No Azure cloud resources, live AI providers, or cloud bandwidth measurements have been executed.

## 1. Deployment Modes

| Mode | Compose Files | Backends | Postgres | Redis | Default Use |
| --- | --- | ---: | --- | --- | --- |
| **A (Self-hosted)** | `compose.prod.yaml` | 1 (opt. 2 `--profile scale`) | Local PG 18 container | Yes (Pub/Sub only) | 4 GiB single VM |
| **B (Low-memory extdb)** | `compose.prod.extdb.yaml` | 1 | External PG 18 (TLS) | **No** (`LocalBus`) | **Intended Azure 1 GiB VM target** |
| **C (Horizontal scale)** | `compose.prod.extdb.yaml` + `compose.prod.extdb-scale.yaml` | 2+ | External PG 18 (TLS) | Yes (Pub/Sub only) | Multi-instance scaling (G1) |

## 2. Architecture Diagrams

### 2.1 Single-Instance Architecture (Mode B)

```mermaid
flowchart LR
  Clients["Web & WS Clients"] -->|HTTPS / WSS| Caddy["Caddy 2 (:80/:443)"]
  Caddy -->|/api, /ws| App["FastAPI Backend (LocalBus)"]
  App -->|TLS verify-full| PG[("PostgreSQL 18 (Authoritative)")]
  App -.->|v1 HTTPS, bounded pool| AI["Azure OpenAI (or disabled)"]
```

### 2.2 Multi-Instance Architecture (Mode C)

```mermaid
flowchart LR
  Clients["Web & WS Clients"] -->|HTTPS / WSS| Caddy["Caddy 2 (round_robin, /api/ready)"]
  Caddy -->|/api, /ws| B1["Backend 1 (Leader or Follower)"]
  Caddy -->|/api, /ws| B2["Backend 2 (Follower or Leader)"]
  B1 <-->|Pub/Sub only| Redis[("Redis 8 (no persistence)")]
  B2 <-->|Pub/Sub only| Redis
  B1 -->|TLS, pool <= 10| PG[("PostgreSQL 18 (Authoritative)")]
  B2 -->|TLS, pool <= 10| PG
  B1 -.->|atomic budget| AI["Azure OpenAI"]
  B2 -.->|atomic budget| AI
```

### 2.3 Delivery Commit and Post-Commit Publication

```mermaid
sequenceDiagram
  participant L as Leader Simulator
  participant PG as PostgreSQL 18
  participant R as Redis Pub/Sub
  participant F as Follower Instance
  participant C as WebSocket Clients
  L->>PG: BEGIN; SELECT match_streams FOR UPDATE
  L->>PG: SELECT simulator_leases FOR SHARE (fencing)
  L->>PG: INSERT balls, ball_commentary, settle predictions, update gate
  L->>PG: COMMIT
  L->>C: Local Hub ingest(seq, payload)
  L->>R: PUBLISH ball (origin + seq + json)
  R-->>F: Push notification (best effort)
  F->>F: Validate JSON & origin; ingest(seq, payload)
  F->>C: Fan-out via bounded put_nowait queues
  Note over F,PG: If Redis drops msg, tail poll (300ms) + gap fill recover from PG
```

### 2.4 Leader Failure and Recovery

```mermaid
stateDiagram-v2
  [*] --> Follower
  Follower --> Leader: acquire_lease() succeeds (epoch + 1)
  Leader --> Leader: renew_lease() every 0.4-1.0s
  Leader --> Crashed: SIGKILL / host crash
  Crashed --> Expired: expires_at < clock_timestamp()
  Expired --> Follower: Survivor acquires lease (new epoch)
  Follower --> Leader: Resumes at committed last_seq + 1 (no burst)
  Crashed --> OldRestarted: Process restarts
  OldRestarted --> Follower: Lease held by survivor; serves API/WS cleanly
```

### 2.5 Cross-Instance WebSocket Replay

```mermaid
sequenceDiagram
  participant C as Client (last applied seq=40)
  participant B2 as Backend 2 (at seq=45)
  participant PG as PostgreSQL 18
  C->>B2: WS /ws?matchId=demo&since=40
  B2->>B2: Register subscriber + snapshot high=45 (zero await gap)
  B2-->>C: sync(latestSeq=45, cycle)
  B2->>PG: Fetch (40, 45] if outside ring buffer
  B2-->>C: ball 41..45 (ordered)
  B2->>B2: Drain pending > 45; switch mode="live" synchronously
  B2-->>C: replay_complete(fromSeq=41, toSeq=45, count=5)
  B2-->>C: Live ball 46+
```

## 3. Distributed Consistency Guarantees & Hardening (Phase 13)

- **Single authoritative simulator (`SCALE-002.1` / `SCALE-002.2`):** Lease row `simulator_leases` with monotonic fencing `epoch`. Every automatic `tick()` acquires `match_streams FOR UPDATE` followed by `simulator_leases FOR SHARE` so a paused old leader cannot commit after takeover.
- **No advisory-lock leakage:** Leadership uses a short-lived transactional lease table (`simulator_leases`), never session-scoped advisory locks pinned to pooled connections. Chat `approved_seq` uses transaction-scoped `pg_advisory_xact_lock`, released automatically on commit/rollback.
- **Redis Pub/Sub resilience (`SCALE-001.3` / `SCALE-002.4`):**
  - `ReadinessProbe.is_ready()` checks **PostgreSQL only** so Caddy keeps routing API and WebSocket traffic via PG tail polling (`300 ms`) during a Redis outage. Redis reachability is reported separately as `redis.degraded` in `GET /api/admin/status` (admin-only).
  - `RedisBus._dispatch` validates UTF-8, non-empty `origin` (echo suppression), positive integer `seq` matching ball payload `seq`, and event JSON shape (`type` string). Malformed payloads increment `malformedMessages` and log throttled warnings without tearing down the Pub/Sub connection.
  - `Redis` client uses a bounded pool (`max_connections=16`, `socket_keepalive=True`, `health_check_interval=30`).
- **Same-sequence cycle sync & dedup:** `MatchChannel.poll_once()` invokes `PgBallStore.current_cycle()` (one indexed PK lookup) so an admin `new_match` triggered on a follower during a Redis outage propagates to all instances within one poll interval. `_track_transition` enforces monotonic `cycle` advancement and ignores stale `cycle_started` frames. Exact duplicate control frames (excluding `heartbeat`) are deduplicated via a bounded `OrderedDict` (max `512`).
- **Outbox safety:** `publish_outbox` failures after a committed delivery log `outbox_mark_failed` instead of aborting `_lead()`.
- **Distributed predictions, chat & AI budgets:**
  - Predictions: PostgreSQL `FOR SHARE` submission lock vs `FOR UPDATE` delivery/gate lock + `UNIQUE (user_id, cycle_id, innings, over_no)`.
  - Chat: rolling 5-per-10s limit locks `users FOR UPDATE` in PostgreSQL (cannot be bypassed by alternating backends). Approved live pushes cross instances via Redis; missed pushes during a Redis outage recover via `GET /api/matches/demo/chat?after=<cursor>` (`LIVE-004` / `CHAT-003`).
  - Commentary: leader-owned worker + `FOR UPDATE OF bc SKIP LOCKED` + unique `claim_token` + 30 s lease expiration prevent duplicate claims across workers.
  - AI budget: singleton `ai_budget_state` row locked `FOR UPDATE` serializes reservations across instances; locks are released before HTTP inference. Circuit breaker state remains per-process in memory (low-cost, zero extra DB traffic).
- **Caddy load balancing:** `lb_policy round_robin` across `BACKEND_UPSTREAMS` with active `/api/ready` health checks (`10 s` interval, `3 s` timeout). No sticky sessions required. Non-idempotent `POST` bodies are not retried across upstreams by default.
- **Known limitations:** Redis Pub/Sub is non-durable (chat pushes committed during a Redis outage require `GET /chat?after=<cursor>` on reconnect; balls & cycle transitions reconcile automatically via PG). Ambiguous LLM timeouts retain conservative `uncertain_billing=True` estimates.

## 4. Database Connection Budget

Default pool settings: Mode B (`pool=3, overflow=5` -> max `8`/backend); Mode C (`pool=5, overflow=5` -> max `10`/backend). WebSocket clients hold **zero** DB connections.

| Backends | Configured Pool Max (Mode C `5+5`) | Typical Idle + Active Observed | Recommended PG `max_connections` (incl. admin/migrations) |
| ---: | ---: | ---: | ---: |
| 1 (Mode B `3+5`) | 8 | `4` measured | `>= 20` |
| 2 (Mode C) | 20 | `8–10` measured | `>= 35` |
| 3 | 30 | ~12–16 est. | `>= 50` |
| 5 | 50 | ~20–26 est. | `>= 75` |
| 10 | 100 | ~40–55 est. | `>= 130` (or PgBouncer) |

*Verify exact connection ceilings against your chosen PostgreSQL SKU before scaling.*

## 5. Measured Benchmark Results (50 Clients, 2.8 s Cadence, Mock Azure v1)

| Metric | Mode B (Phase 13) | Mode C Healthy | Mode C With Faults |
| --- | ---: | ---: | ---: |
| Backend instances | 1 | 2 (`b1: 20, b2: 20, caddy: 10`) | 2 (`b1: 20, b2: 20, caddy: 10`) |
| Concurrent clients | 50 | 50 | 50 |
| Test duration | `303.1 s` | `302.6 s` | `384.2 s` |
| Committed deliveries (DB) | `115` (contiguous) | `115` (contiguous) | `138` (contiguous) |
| Window ball deliveries received | `5,400 / 5,400` | `5,400 / 5,400` | `6,600` (`end_seq 138/138`) |
| Duplicates / Gaps / Out-of-order | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 0` |
| Missing deliveries after drain | `0` | `0` (in-flight `seq 115`) | `0` |
| Reconnects / Failures | `10 / 0` | `0 / 0` | `35 / 555`* |
| Latency `p50 / p95 / p99 / max` | `22.9 / 40.3 / 52.0 / 61.9 ms` | `19.6 / 35.2 / 55.3 / 68.9 ms` | `25.2 / 113.3 / 277.0 / 311.6 ms` (`0` > 1 s) |
| Backend peak memory | `116.7 MiB` | —† | `b1: 124.1`, `b2: 113.2 MiB` |
| Redis peak memory | N/A | —† | `11.32 MiB` (avg `6.72`) |
| Caddy peak memory | `21.36 MiB` | —† | `15.62 MiB` (avg `14.35`) |
| PG connections `min / avg / max` | `4 / 4 / 4` | `6 / 8.2 / 9` | `4 / 7.9 / 10` |
| AI budget spent / leaked reserved | `$0.002557 / $0.000000` | `$0.002909 / $0.000000` | `$0.004246 / $0.000000` |
| Unexpected HTTP errors | `0` (`6` Ask `429` rate limit) | `0` | `7` (direct `b2` during `SIGKILL`) |
| OOM kills / Container restarts | `0 / 0` | `0 / 0` | `0 / 0` |

*\*Direct-to-`b2` test clients retried `127.0.0.1:18095` during the `59 s` `SIGKILL` window; once restarted, every client replayed seamlessly to `seq 138` with zero gaps or duplicates.*
*†Healthy Mode C run had a container-name filter mismatch in `docker stats`; full per-container RAM/CPU was captured in the fault-injection run (`b1 + b2 + redis + caddy` peak `264.24 MiB`) and the scale ladder below.*

### Fault-Injection Evidence (Mode C, Real Containers)

| Fault | Expected Behaviour | Observed Behaviour | Recovery Time | Result |
| --- | --- | --- | ---: | --- |
| Redis `docker stop` (`47.5 s`) | `/api/ready` stays `200`; admin shows `degraded`; PG polling keeps balls flowing | `/api/ready=200` on `b1` & `b2`; `redis.degraded=true`; seq kept advancing (`p99 277 ms`) | Seamless (degraded) | **PASS** |
| Redis `docker start` | Pub/Sub reconnects and resumes fast fan-out | `busConnected=true` restored; zero ball gaps | `1.10 s` | **PASS** |
| Leader `SIGKILL` (`b2`, epoch 1) | Survivor (`b1`) takes over at epoch 2 within `10–15 s` | `b1` acquired `epoch=2`, advanced `seq 44 -> 46`; contiguous DB | `8.94 s` | **PASS** |
| Old leader restarted (`b2`) | Rejoins as follower; single active leader | `b2` ready in `8.16 s`; `active_leaders_after=1` | `8.16 s` | **PASS** |
| Cross-instance WS reconnect | Switch `b1 -> b2`, replay missed seqs | All clients converged on `seq 138`, `0` gaps/dups | ~`1.5 s` | **PASS** |
| Mock AI `429` (15 s) + `503` (15 s) | Chat fails closed (`503`); live feed unaffected; zero budget leak | `chat_status_during_503=503`; `20` errors injected; `$0.000000` leaked | Immediate on `200` | **PASS** |
| Admin `new_match` on follower (`b2`) | Same-sequence cycle advance propagates to all instances | `http 200`, `seq 116`, `cycle 1 -> 2`; `b1`, `b2`, `caddy` all saw `[1, 2]` | `< 1 s` | **PASS** |

*Note: Separate 9-minute Redis outage run (`62.9 s` outage) also passed with `/api/ready=200`, `bus_reconnect_s=6.51 s`, `9,550` deliveries, `0` gaps/dups, and `2` chats missed on `b2` live push (recoverable via `GET /chat?after=<cursor>`).*

### Measured Scale Ladder (Mode C, 30 s Sustained per Tier, `AI_PROVIDER=disabled`)

| Clients | Established / Verified | Deliveries | Dups / Gaps | `p50 / p95 / p99 / max` | PG Conns | `b1 + b2` RAM | Redis RAM | Caddy RAM | `<1 s p99` |
| ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- |
| **100** | `100 / 100` | `1,200` | `0 / 0` | `41.9 / 71.8 / 76.8 / 78.5 ms` | `7` | `181.2 MiB` | `6.29 MiB` | `21.96 MiB` | **PASS** |
| **250** | `250 / 250` | `3,000` | `0 / 0` | `95.2 / 122.1 / 126.9 / 129.5 ms` | `8` | `189.1 MiB` | `6.41 MiB` | `44.44 MiB` | **PASS** |
| **500** | `500 / 500` | `6,000` | `0 / 0` | `136.5 / 187.7 / 227.4 / 241.5 ms` | `8` | `202.4 MiB` | `6.89 MiB` | `77.04 MiB` | **PASS** |

First observed scaling pressure point: **Caddy per-connection memory** (`~137 KiB/WS` in Go proxy buffers: `22 -> 44 -> 77 MiB`), while Python backends added only `~54 KiB/WS` total across `b1 + b2` and PostgreSQL stayed flat at `7–8` connections.

## 6. Theoretical Capacity Plan (Up to 100,000 Concurrent Fans)

Measured wire payload sizes (uncompressed): `ball` avg **`949.4 B`** (max `1,161 B`), `heartbeat` `~85 B` every `5 s`, `commentary` `~200 B`, `snapshot` **`4,454 B`**. Average live steady-state egress per fan (no chat): `949.4 / 2.8 + 85 / 5 + 200 / 2.8 ≈ 428 B/s` application payload (`~0.50 KB/s` incl. WS framing/TCP overhead ≈ **`43.2 MB/day`** or **`~1.30 GB/month`** for 1 continuously connected 24×7 fan).

| Concurrent Fans | Status | App + Frame Egress | Monthly Egress (if 24×7) | Est. App+Proxy RAM* | Backends / Infra Needed | Expected First Bottleneck |
| ---: | --- | ---: | ---: | ---: | --- | --- |
| **50** | **Measured (local)** | `~25 KB/s` | `~65 GB` | `~138–264 MiB` | 1–2 (Mode B/C) | None locally |
| **100** | **Measured (local)** | `~50 KB/s` | `~130 GB` | `~210 MiB` | 2 (Mode C) | Egress bandwidth on student tier |
| **500** | **Measured (local)** | `~250 KB/s` | `~648 GB` | `~286 MiB` | 2 (raise Caddy mem) | Caddy memory & VM egress |
| **1,000** | Projected | `~0.50 MB/s` | `~1.3 TB` | `~0.5 GiB` | 2–3 + higher proxy cap | Single-host NIC / TLS / ulimits |
| **10,000** | Projected | `~5.0 MB/s` | `~13 TB` | `~2.5 GiB` | 4–6 behind L4/L7 LB | LB fan-out, reconnect storms |
| **100,000** | **Projected (NOT tested)** | `~50 MB/s` | `~130 TB` | `~20–25 GiB` | 20–40 WS edge pods + Redis Cluster/NATS + PG read replicas | Regional egress, fan-out tree, reconnect storm thundering herd |

*Note: AI commentary generation is **shared globally once per delivery** (not multiplied by fan count), so AI cost stays flat from 1 to 100,000 viewers.*

## 7. Bandwidth Cost Protection (15 GB/month Student Allowance)

Realistic egress depends heavily on **session duration**, not raw capacity. Estimates below include `~0.50 KB/s` continuous WS (`ball + heartbeat + commentary`), ~`165 KB` gzipped SPA cold download (cached 1 yr via `immutable` `/assets/*`), and ~`10 KB` snapshots/leaderboard:

| Audience Scenario | Monthly Outbound Estimate | Fits 15 GB Allowance? |
| --- | ---: | --- |
| 0 connected fans (simulator + healthchecks only) | `< 0.1 GB` | Yes |
| 1 fan, 24×7 continuous (30 days) | `~43 MB/day` → **`~1.30 GB`** | **Yes** |
| 5 fans, 24×7 continuous | **`~6.5 GB`** | **Yes** |
| 10 fans, 24×7 continuous | **`~13.0 GB`** | Tight (~87% used) |
| 50 fans, 24×7 continuous | **`~64.8 GB`** | No |
| 100 fans, 24×7 continuous | **`~129.6 GB`** | No |
| 200 daily fans × 10 min/day (+ cached SPA) | `200 × 30 × (300 KB WS + 40 KB API/assets)` ≈ **`~2.04 GB`** | **Yes** |

Practical low-cost mitigations already implemented:
- Immutable 1-year caching on hashed `/assets/*` and `zstd`/`gzip` HTTP compression in Caddy.
- Bounded WS `replay` and `GET /balls` streaming; client avoids `since=0` after large gaps.
- `GZipMiddleware` (`minimum_size=1024`) on FastAPI JSON responses.
- Keep `ws_heartbeat_s` reasonable (`5 s` → compact `~85 B` frame) and **avoid leaving idle 24×7 demo tabs open** during non-evaluation days.

## 8. Reproduction Commands

```bash
# Unit & distributed regression tests (isolated PG 18 + Redis 8)
cd backend
REQUIRE_DB=1 TEST_DATABASE_URL="postgresql+asyncpg://krikbuzz:<pw>@127.0.0.1:55436/krikbuzz_test" \
  REDIS_TEST_URL="redis://127.0.0.1:56381/0" pytest -q -rs

# Production Compose syntax checks (no cloud resources)
docker compose -f compose.prod.extdb.yaml config -q
docker compose -f compose.prod.extdb.yaml -f compose.prod.extdb-scale.yaml config -q
```
