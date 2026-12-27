# Krikbuzz Live — System Architecture

This document is the repository-level architectural reference for **Krikbuzz Live**. Every module path, table name, lock strategy, constraint, and Mermaid diagram reflects the actual implemented codebase at commit `7f40280`.

Companion references: [README.md](README.md) · [docs/database.md](docs/database.md) · [docs/ai-architecture.md](docs/ai-architecture.md) · [docs/api.md](docs/api.md) · [docs/performance.md](docs/performance.md) · [docs/security.md](docs/security.md) · [docs/deployment-azure.md](docs/deployment-azure.md)

---

## 1. System Overview

Krikbuzz Live is a **modular monolith** centered on a single authoritative durable store (**PostgreSQL 18**), pure-Python deterministic domain engines (zero I/O, network, or clock), native WebSockets with race-free replay-to-live handover, optional **Redis 8** Pub/Sub for multi-instance fan-out, and constrained **Azure AI Foundry (`gpt-oss-120b`)** integration for commentary, moderation, intent classification, and summaries.

**Core invariant:** *Truth is strictly separated from presentation and language.* PostgreSQL and pure Python own every cricket rule, run, wicket, sequence number, prediction lock, leaderboard score, and statistic; language models never compute numbers.

---

## 2. Current Implementation Architecture

```mermaid
flowchart TB
  Browser["React 19 PWA\n(TypeScript, Vite 8, Tailwind 4, Recharts)"]
  Caddy["Caddy 2 Edge Proxy\n(HTTPS/H3, CSP, Static /srv, /api & /ws)"]

  subgraph App["FastAPI Modular Monolith (1 uvicorn worker / instance)"]
    API["API Layer (api/)\nHTTP Routers + /ws + ASGI Middleware"]
    Services["Application Layer (app/)\nauth, live, predictions, chat, ask, intelligence, ai, push"]
    Domain["Pure Domain Layer (domain/)\ncricket, predictions, chat, ask, commentary, intelligence"]
    Workers["Leader-Only Async Workers\nsimulator, outbox relay, CommentaryWorker, SummaryWorker, PushWorker"]
    Hub["In-Process Hub (app/live/hub.py)\nMatchChannel ring buffer + bounded subscriber queues"]
  end

  PG[("PostgreSQL 18\n(Source of Truth · 17 tables · 9 migrations)")]
  Redis[("Redis 8\n(Optional Pub/Sub doorbell · Modes A/C)")]
  AI["Azure AI Foundry\ngpt-oss-120b GlobalStandard"]

  Browser -- "HTTPS / WSS" --> Caddy
  Caddy --> API
  API --> Services
  Services --> Domain
  Services --> PG
  Services --> Hub
  Workers --> Domain
  Workers --> PG
  Workers -. "Bounded HTTPX + circuit breaker" .-> AI
  Services -. "Moderation / Ask intent" .-> AI
  Workers --> Hub
  Hub -. "Mode A / C only" .-> Redis
  Redis -.-> Hub
```

| Layer | Path | Responsibility |
| --- | --- | --- |
| **API edge** | `backend/src/krikbuzz/api/` | FastAPI routers (`health`, `auth`, `live`, `commentary`, `predictions`, `chat`, `ask`, `intelligence`, `push`), `/ws` endpoint, `BodySizeLimitMiddleware`, `RequestContextMiddleware`, origin validation |
| **Application** | `backend/src/krikbuzz/app/` | Transaction orchestration, leader election, `Hub`/`MatchChannel`, Argon2id + HS256 JWT, `PredictionService`, fail-closed `ModerationService`, `AskService`, `AIBudgetGuard`, async workers |
| **Pure domain** | `backend/src/krikbuzz/domain/` | Deterministic T20 engine (`cricket/`), `0-5`/`6-10`/`11+` scoring (`predictions/`), chat normalization (`chat/`), 35-intent Ask calculator (`ask/`), commentary validator & templates (`commentary/`), highlights/Catch Me Up (`intelligence/`) |
| **Infrastructure** | `backend/src/krikbuzz/infra/` | Async SQLAlchemy + `asyncpg` repositories (`db/`), TLS `verify-full` connector (`db/connect.py`), Redis client (`redis/`), `LLMRouter` + `AzureOpenAIProvider` (`llm/`), SSRF-guarded Web Push (`push/`) |
| **Frontend SPA** | `frontend/src/` | Monotonic live reducer (`lib/live/liveState.ts`), single-socket reconnection (`useLiveMatch.ts`), immediate `factualCommentary.ts`, lazy analytics (`Recharts`), static-only service worker |

---

## 3. Production Azure Architecture (Mode B)

```mermaid
flowchart LR
  Users["Fans / Browsers\nHTTPS & WSS :443"] --> Caddy["Caddy 2 Container\nLet's Encrypt TLS + HSTS + CSP\nStatic React /srv"]

  subgraph VM["Azure Korea Central · Standard_B2ats_v2 (1 GiB RAM, Ubuntu 24.04)"]
    Caddy --> BE["backend Container\nFastAPI · uid 10001 · read_only\nEVENT_BUS=local · 480m limit"]
  end

  BE -- "TLS verify-full :5432\n(DB_POOL_SIZE=3, MAX_OVERFLOW=5)" --> AzPG[("Azure PostgreSQL Flexible Server\nStandard_B2ats_v2 · 2 vCores · 32 GiB\nPostgreSQL 18")]
  BE -- "HTTPS (bounded semaphore\n+ budget guard)" --> AzAI["Azure AI Foundry\ngpt-oss-120b GlobalStandard\n(priority commentary mode)"]
```

- **No local Postgres or Redis containers** run on the production VM (`compose.prod.extdb.yaml`).
- **Network isolation:** Only ports `80`/`443` are published by Caddy; FastAPI (`8000`) stays internal on the `172.29.0.0/24` bridge network so `TRUSTED_PROXIES` trusts `X-Forwarded-For` solely from Caddy.
- **TLS CA bundles:** `python:3.14-slim` (`backend/Dockerfile.prod`) ships `ca-certificates` (`148` roots including `DigiCert Global Root G2`, `DigiCert Global Root CA`, `Microsoft RSA Root Certificate Authority 2017`) verified at build time. `deploy/backup.sh` and `deploy/restore.sh` pass `PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt` when running `postgres:18-alpine` against external `verify-full`/`verify-ca` servers without an explicit `DB_SSL_CA_FILE`.

---

## 4. Local Development Architecture

`compose.yaml` starts:
- `postgres` (`postgres:18-alpine`, loopback `127.0.0.1:5433`, persistent volume `pgdata`)
- `migrate` (one-shot `alembic upgrade head`)
- `backend` (FastAPI with `--reload`, `EVENT_BUS=local` by default, `AI_PROVIDER=disabled` by default)
- `frontend` (Vite dev server on `http://localhost:5173`, proxying `/api` and `/ws` to `backend:8000`)
- Optional `redis` (`redis:8-alpine`, `--profile redis`, no persistence, no published port) when testing `EVENT_BUS=redis`

---

## 5. Database Data Model & Table Responsibilities

The schema contains **17 tables** across **9 Alembic migrations** (`0001_baseline` through `0009_push_subscriptions`):

| Table | Responsibility |
| --- | --- |
| `match_streams` | Singleton live stream row (`id=1`, `public_id='demo'`); holds row-locked `last_seq`, active `cycle_id`, prediction gate (`innings`, `next_over_no`), and `interval_ms` |
| `simulator_leases` | Single-writer leader election (`owner`, monotonic `epoch`, `expires_at`) |
| `match_cycles` | One row per match (`cycle_no`, `status`: `live`/`completed`/`abandoned`, `first_seq`, `last_seq`, JSON `state`, `result`); partial unique index `uq_match_cycles_one_live` |
| `balls` | Immutable append-only delivery log keyed by `(stream_id, seq)`; SQL CHECK constraints enforce cricket invariants |
| `ball_commentary` | 1:1 commentary lifecycle table keyed by `(stream_id, seq)` (`pending`/`in_progress`/`delayed`/`ready`/`unavailable`, `claim_token`, `permanent_failures`, `provider`, `model`, `latency_ms`) |
| `outbox_events` | Transactional post-commit relay table for control frames (`over_settled`, `leaderboard_updated`, `commentary`, `chat`, `innings_summary`) |
| `ops_events` | Administrative action audit trail (`step`, `new_match`, `set_interval`, actor UUID) |
| `users` | Accounts with UUID PK, normalized unique email, Argon2id `password_hash`, DB-enforced `role` (`fan`/`admin`) |
| `rate_counters` | Shared PostgreSQL fixed-window rate-limit counters (no Redis required) |
| `predictions` | Immutable user over predictions (`UNIQUE (user_id, cycle_id, innings, over_no)`, `bucket` in `0-5`/`6-10`/`11+`, `status`, `points`) |
| `leaderboard_totals` | Materialized lifetime totals per `(stream_id, user_id)` updated atomically during settlement |
| `chat_messages` | Approved/pending/rejected fan chat messages; identity `id` for `before=` pagination and monotonic `approved_seq` for `after=` reconnect recovery |
| `innings_summaries` | Persisted innings and match summaries keyed by `(cycle_id, summary_type, innings)` |
| `ai_budget_state` | Singleton (`id=1`) tracking cumulative `total_spent_usd` and `total_reserved_usd` with `FOR UPDATE` locking |
| `ai_usage_daily` | Daily roll-ups per `(usage_date, provider, deployment, feature)` for tokens, retries, fallbacks, and exact `Decimal` cost |
| `push_subscriptions` | Optional Web Push device registrations (SSRF-validated endpoint, failure counter) |
| `push_deliveries` | Deduplicated push delivery queue keyed by `(event_key, subscription_id)` |

---

## 6. Entity Relationship Diagram

```mermaid
erDiagram
    users ||--o{ predictions : submits
    users ||--o{ leaderboard_totals : aggregates
    users ||--o{ chat_messages : authors
    users ||--o{ ops_events : triggers
    users ||--o{ push_subscriptions : owns

    match_streams ||--|| simulator_leases : guarded_by
    match_streams ||--o{ match_cycles : contains
    match_streams ||--o{ balls : sequences
    match_streams ||--o{ outbox_events : emits
    match_streams ||--o{ predictions : scopes
    match_streams ||--o{ leaderboard_totals : ranks
    match_streams ||--o{ chat_messages : hosts

    match_cycles ||--o{ balls : records
    match_cycles ||--o{ predictions : anchors
    match_cycles ||--o{ chat_messages : contextualizes
    match_cycles ||--o{ innings_summaries : summarizes

    balls ||--|| ball_commentary : has_commentary
    push_subscriptions ||--o{ push_deliveries : receives

    match_streams {
        smallint id PK
        text public_id UK
        bigint last_seq
        bigint cycle_id FK
        smallint innings
        smallint next_over_no
    }
    simulator_leases {
        smallint stream_id PK
        text owner
        bigint epoch
        timestamptz expires_at
    }
    match_cycles {
        bigint id PK
        int cycle_no
        text status
        bigint first_seq
        bigint last_seq
    }
    balls {
        smallint stream_id PK
        bigint seq PK
        bigint cycle_id FK
        smallint innings
        smallint over_no
        bool is_legal
    }
    ball_commentary {
        smallint stream_id PK
        bigint seq PK
        text status
        text provider
        smallint permanent_failures
    }
    predictions {
        bigint id PK
        uuid user_id FK
        bigint cycle_id FK
        smallint innings
        smallint over_no
        text bucket
        int points
    }
    leaderboard_totals {
        smallint stream_id PK
        uuid user_id PK
        int points
        int settled
        int exact
    }
    chat_messages {
        bigint id PK
        uuid user_id FK
        text status
        bigint approved_seq
    }
    innings_summaries {
        bigint cycle_id PK
        text summary_type PK
        smallint innings PK
        text status
    }
    users {
        uuid id PK
        text email UK
        text role
    }
    ai_budget_state {
        smallint id PK
        numeric total_spent_usd
        numeric total_reserved_usd
    }
    ai_usage_daily {
        date usage_date PK
        text provider PK
        text deployment PK
        text feature PK
    }
```

---

## 7. Simulator Architecture

The cricket simulator lives purely in `backend/src/krikbuzz/domain/cricket/` (`engine.py`, `generation.py`, `probabilities.py`, `state.py`, `teams.py`). It models four fictional 11-player T20 squads (`Indus Monsoons`, `Outback Falcons`, `Cape Strikers`, `Thames Royals`) with legal deliveries, wides, no-balls, free hits, byes, leg-byes, strike rotation, bowling caps (max 4 overs/bowler), wickets, chases, ties, and innings/match completion.

- Deterministic seeding (`root_seed` + `cycle_no`) guarantees reproducible matches.
- Offline verification (`python -m krikbuzz.domain.cricket.verify --matches 10000 --seed 2026`) completed **10,000/10,000 matches (2,336,650 deliveries)** with **0 failures** and **0 invalid states**.
- When a cycle completes, the **same** transaction persists the final result and starts `cycle_no + 1` with unbroken `seq`.

---

## 8. Delivery Lifecycle & Ingestion

```mermaid
sequenceDiagram
  participant Sim as Leader Simulator (runtime.py)
  participant DB as PostgreSQL 18 (live.py)
  participant Hub as MatchChannel (hub.py)
  participant Bus as LocalBus / RedisBus
  participant WS as Connected Clients

  Sim->>DB: BEGIN; lock match_streams FOR UPDATE
  Sim->>DB: lease_is_valid(owner, epoch) FOR SHARE
  Sim->>DB: simulate_step -> seq = last_seq + 1
  Sim->>DB: INSERT balls + ball_commentary (pending)
  Sim->>DB: Hooks: settle_on_delivery, summary, push -> outbox_events
  Sim->>DB: UPDATE match_streams & match_cycles; COMMIT
  Sim->>Hub: ingest(seq, payload) [post-commit only]
  Sim->>Bus: publish_ball(seq) + publish_event(outbox frames)
  Hub-->>WS: ball frame (seq) + control frames (no top-level seq)
```

- **Why not a PostgreSQL `SEQUENCE`?** PostgreSQL sequences allocate outside transactions, causing gaps on rollbacks and out-of-order visibility across concurrent commits. Locking `match_streams` guarantees `seq` order === commit order with zero gaps.
- **Lock ordering invariant:** Always `match_streams` first, then `simulator_leases`, preventing deadlocks.

---

## 9. WebSocket Fan-Out, Backpressure & Slow Clients

Managed by `MatchChannel` and `Subscriber` in `backend/src/krikbuzz/app/live/hub.py`:

- Frames are serialized **once** per delivery (`--ws-per-message-deflate false`) and pushed into each subscriber's bounded `asyncio.Queue` via non-blocking `put_nowait`.
- A slow consumer whose queue fills is disconnected cleanly (`4408 slow consumer`) and recovers from its exact last applied `seq` — it can never stall healthy clients.
- Each channel keeps an in-memory `deque` ring buffer (`WS_RING_SIZE=512` in Mode B, `2048` default) and runs a short periodic DB tail poll (`TAIL_POLL_MS=300`) as a safety net when Pub/Sub notifications are missed.

---

## 10–11. Reconnect Replay & Race-Free Handover

```mermaid
sequenceDiagram
  participant C as Client (useLiveMatch.ts)
  participant WS as FastAPI /ws (api/ws.py)
  participant H as MatchChannel (hub.py)
  participant DB as PostgreSQL 18

  C->>WS: GET /ws?matchId=demo&since=N
  WS->>WS: origin_allowed() [1008 if bad browser Origin]
  WS->>H: Register Subscriber (mode="replaying") [NO await before read]
  H->>DB: Read high-water mark H = max_seq()
  H-->>C: sync {latestSeq: H, cycle, cycleStartSeq, sinceAhead}
  H->>DB: Stream committed balls (N, H] ascending in chunks
  H-->>C: ball frames (N+1 .. H)
  H-->>C: replay_complete {fromSeq, toSeq, count}
  Note over H: Drain pending live frames (seq > H) & switch mode="live" synchronously
  H-->>C: Live ball frames (H+1, H+2, ...)
```

**Answer to Organizer Question A — *How does a reconnecting fan receive missed balls without duplicates, gaps, or reordering?***

1. **Server side (`MatchChannel` in `app/live/hub.py`):** When a client connects with `?since=N`, its `Subscriber` is registered in `mode="replaying"` *synchronously before* querying the committed high-water mark `H`. Any live balls committed while replay runs are buffered in `sub.pending` (refetching from PostgreSQL if `pending_overflow` ever triggers). After streaming committed rows `(N, H]` in strict ascending `seq` order and sending `replay_complete`, draining `seq > H` and flipping `mode="live"` happen in one synchronous block (zero `await` between drain and go-live), so no delivery can fall into a race window.
2. **Client side (`frontend/src/lib/live/liveState.ts`):** Only `type: "ball"` frames carry top-level integer `seq` (`commentary`, `chat`, `heartbeat`, `over_settled`, `leaderboard_updated`, `match_transition`, and `innings_summary` omit top-level `seq`). The reducer accepts a delivery strictly when `seq === lastApplied + 1`, drops duplicates (`seq <= lastApplied`), and reconnects from `since=lastApplied` if a gap appears. HTTP snapshots merge monotonically using `(cycle, latestSeq)` so delayed HTTP responses cannot overwrite newer live cycles.

---

## 12. Transactional Outbox Implementation

Control frames (`over_settled`, `leaderboard_updated`, `commentary`, `chat`, `innings_summary`) are inserted into `outbox_events` inside the **same** database transaction as the state change (`live.insert_outbox`). After `COMMIT`, the writer publishes the frames and marks `published_at`. If the writer crashes between commit and publish, the leader's periodic outbox relay (`claim_stale_outbox` with `FOR UPDATE SKIP LOCKED`) picks up unpublished rows after a short grace period and republishes them.

---

## 13. Leader Election & Epoch Fencing

Automatic simulation uses a PostgreSQL lease row in `simulator_leases`:
- `acquire_lease` atomically claims leadership if free, expired, or already owned, incrementing `epoch` on every takeover.
- Inside **every** automatic delivery transaction, `lease_is_valid(owner, epoch)` runs `SELECT ... FROM simulator_leases WHERE stream_id = 1 FOR SHARE`. A competing takeover must wait until the in-flight transaction finishes, preventing split-brain double-ticks even across container pauses or GC stalls.
- Local Mode C failover tests measured `9.78s` leader replacement with zero gaps or duplicate balls.

---

## 14–15. Prediction Locking & Settlement

```mermaid
sequenceDiagram
  participant U as Fan (Bearer JWT)
  participant API as POST /predictions
  participant DB as PostgreSQL 18
  participant Sim as Delivery TX (settle_on_delivery)

  U->>API: {innings, over, bucket, cycle?}
  API->>DB: SELECT match_streams FOR SHARE
  API->>DB: Validate cycle & gate (innings, next_over_no)
  alt Over open & unique
    API->>DB: INSERT predictions (UNIQUE user, cycle, inn, over)
    API-->>U: 201 Created (pending)
  else Over started / cycle changed / duplicate
    API-->>U: 409 PREDICTION_CLOSED / CYCLE_CHANGED / PREDICTION_EXISTS
  end
  Sim->>DB: SELECT match_streams FOR UPDATE (over end / innings end)
  Sim->>DB: settle_over -> exact=10, adjacent=3, opposite=0
  Sim->>DB: Update leaderboard_totals + insert outbox_events
  Sim-->>U: Post-commit over_settled + leaderboard_updated frames
```

- **Why `FOR SHARE` vs `FOR UPDATE`?** Multiple fans can submit predictions concurrently (`FOR SHARE` does not block `FOR SHARE`), while any delivery transition (`FOR UPDATE`) strictly serializes against submissions — eliminating late predictions and double settlement.
- **Abandoned/unplayed overs:** `void_unplayed_after_innings_end` and `void_on_abandon` cleanly void unplayed future picks without awarding false points.
- **Leaderboard caching:** `PredictionService` uses a bounded `OrderedDict` LRU+TTL cache (`MAX_LEADERBOARD_CACHE_ENTRIES=64`, `LEADERBOARD_CACHE_TTL_S=1.0`) keyed appropriately so memory stays bounded.

---

## 16. Chat Moderation Pipeline (Fail-Closed)

```mermaid
flowchart LR
  Post["POST /api/matches/demo/chat\n(Bearer JWT, <= 4 KB)"] --> Norm["Normalize & validate\n(domain/chat)"]
  Norm --> RL["Reserve rolling slot\n5 msgs / 10s (per-user lock)"]
  RL -- "Exceeded" --> E429["429 RATE_LIMITED\n+ Retry-After"]
  RL -- "OK" --> BL["High-precision blocklist\n(reject-only fast path)"]
  BL -- "Abuse" --> E422["422 MESSAGE_REJECTED"]
  BL -- "Pass" --> LLM["ModerationService\n(outside DB TX, JSON-delimited)"]
  LLM -- "Outage / timeout / bad JSON" --> E503["503 MODERATION_UNAVAILABLE\n(fail closed)"]
  LLM -- "Reject" --> E422
  LLM -- "Allow" --> Save["COMMIT approved_seq\n+ outbox chat frame"] --> WS["WS chat frame\n(no top-level seq)"]
```

- **Lock discipline:** The LLM moderation call executes **strictly outside** any database transaction or pooled connection.
- **Cursor safety:** `chat_messages.id` handles backward history pagination (`before=<id>`), while `approved_seq` (assigned at approval commit time) handles reconnect recovery (`after=<cursor>`) so concurrent moderation latencies can never cause permanently skipped messages.

---

## 17. AI Commentary Pipeline

```mermaid
flowchart LR
  Ball["Committed ball\n(balls + ball_commentary pending)"] --> UIFast["Client shows factualCommentary.ts\n(immediate Live facts)"]
  Ball --> Claim["CommentaryWorker\n(FOR UPDATE SKIP LOCKED + claim_token)"]
  Claim --> Mode{"mode == priority\n& routine ball?"}
  Mode -- "Yes (instant)" --> Tpl["priority_template\n(563 grounded templates, no wait)"]
  Mode -- "No (high-impact)" --> Batch["Micro-batch LLM call\n(compact s/c schema, max_wait_s=9.0s)"]
  Batch -- "Budget exhausted" --> BFB["budget_fallback\n(deterministic)"]
  Batch -- "Malformed / content_filter" --> MFB["Retry <= 1 (immediate on filter)\n-> validation_fallback"]
  Batch -- "OK" --> Val["validate_batch_response\n(grounding.py)"]
  Val -- "Pass" --> Ready["mark_ready (fenced by claim_token)\n+ outbox commentary frame"]
  Val -- "Fail (after 1 retry)" --> VFB["validation_fallback\n(deterministic, zero leaked text)"]
  Tpl & BFB & MFB & Ready & VFB --> WS["WS commentary frame\n(ballSeq only, no top-level seq)"]
```

- **Claim-token fencing:** Every write checks `status='in_progress' AND claim_token = :token`, preventing stale workers from overwriting reclaimed rows.
- **Hybrid commentary library (`domain/commentary/templates.py`, `fallback.py`):** In `priority` mode, routine balls resolve immediately from **563 unique AI-authored reusable templates** across 16 categories using a cross-process deterministic `blake2b` coprime permutation (`provider="deterministic"`, `model="priority_template"` — never misrepresented as fresh live LLM output). High-impact deliveries (wickets, 4s/6s, 50/100 bat milestones, end-of-over, live close chases excluding dead rubbers, innings/match end) use compact short-key JSON batches (`s`, `c`, unique roster surnames) with legacy-key validator compatibility.
- **Grounding (`domain/commentary/grounding.py`):** Precompiled ASCII letter-boundary patterns (`(?<![a-z])...(?![a-z])`) block attached/separated speed units (`90mph`, `90 mph`, `150km/h`, `150 km/h`) and unsupported shot/field/weather/emotion/milestone claims while avoiding false positives on player names (`Mpho Sithole`) and ordinary words (`triumph`, `strain`, `winding`, `recorded`). Numeric checks allow authoritative `Wd`/`Nb` delivery labels and verbatim match `result.text` margins without loosening per-ball run-count checks. Extras (`wide`, `no_ball`, `bye`, `leg_bye`) take precedence over boundary templates so wide/bye fours never credit the batter.

---

## 18. Ask the Match Pipeline

```mermaid
flowchart LR
  Req["POST /api/matches/demo/ask\n{question} (<= 4 KB)"] --> RL["Rate limit\n(PostgreSQL rate_counters)"]
  RL --> Snap["REPEATABLE READ\nMatchSnapshot (active cycle)"]
  Snap --> Route{"LLM configured\n& healthy?"}
  Route -- "Yes" --> Intent["Strict JSON INTENT_SCHEMA\n(35 allowlisted intents + unsupported)"]
  Route -- "No / fail" --> Det["parse_question_fallback\n(EN / HI / Hinglish + safety guards)"]
  Intent --> Calc["compute_answer (domain/ask/facts.py)\nexact Python math + evidenceSeqs"]
  Det --> Calc
  Calc --> Kind{"Supported?"}
  Kind -- "No" --> Ref["Honest refusal / clarification\n(zero invented stats)"]
  Kind -- "Yes" --> Phrase{"AI_ASK_PHRASE_ENABLED\n& numeric guard pass?"}
  Phrase -- "Yes" --> Out["200 {answer, intent, status,\nsource, asOfSeq, evidence}"]
  Phrase -- "No (default)" --> Tpl["Deterministic verified answer"] --> Out
```

**Answer to Organizer Question B — *How does the system prevent the AI from inventing match statistics or unsupported facts?***

1. **Snapshot isolation:** `AskService` loads one immutable `REPEATABLE READ` `MatchSnapshot` (`infra/db/ask.py`) and closes the DB connection before any external LLM request.
2. **Allowlisted intent extraction:** When enabled, the model emits only a structured JSON object matching `INTENT_SCHEMA` (35 supported intents + `unsupported` reasons). User input is treated as untrusted JSON data, and prompt-injection/future-prediction/external-fact guards reject disallowed queries before any calculation.
3. **Pure-Python calculation:** All statistics, tie handling, and delivery citations (`evidenceSeqs`, `asOfSeq`) come exclusively from `domain/ask/facts.py`.
4. **Post-generation validation:** Optional LLM phrasing (disabled by default via `AI_ASK_PHRASE_ENABLED=false`) must pass `validate_phrased_answer`; commentary must pass `validate_commentary` (checking numbers, number words, wickets, dismissal types, boundaries, extras, run-out/wide attribution, active roster players, and forbidden physical descriptions). Any failure triggers retry (max 1) and deterministic fallback — rejected text is never published.
5. **Honest limitation:** Rule-based validators cannot detect every subtle semantic nuance in free-form prose, so deterministic templates remain the authoritative fallback and `asOfSeq` lets the UI flag stale answers once new deliveries arrive.

---

## 19. Match Intelligence & Summaries

- `domain/intelligence/facts.py` deterministically derives match recaps, innings summaries (three highlights), turning points, chase intelligence, powerplay/middle/death phase splits, player insights, and Catch Me Up deltas (`fromLabel..toLabel`, recorded vs legal deliveries).
- `SummaryWorker` persists innings/match summaries in `innings_summaries`, optionally phrasing them through Azure OpenAI with fallback to deterministic EN/HI/Hinglish templates.
- Archived completed cycles are queried strictly by `cycle_no` so previous-match views never mix state with the live cycle.

---

## 20. AI Cost Management & Resilience

- `LLMRouter` (`infra/llm/registry.py`) isolates each feature (`moderation`, `commentary`, `ask`, `summary`) with its own semaphore, circuit breaker, timeout, and retry policy — background commentary cannot starve interactive chat moderation or Ask.
- `AIBudgetGuard` (`app/ai/budget.py`) serializes reservations atomically across instances using `SELECT ... FROM ai_budget_state WHERE id = 1 FOR UPDATE`, reserving estimated cost *before* calling Azure and settling actual cost afterward.
- `compute_cost_usd` (`infra/db/ai_usage.py`) uses exact `Decimal` arithmetic (`ROUND_HALF_UP` to 6 decimal places), handles OpenAI/Azure v1 inclusive `cached_tokens` and `reasoning_tokens` without double-counting (plus `reasoning_included_in_output=False` for exclusive providers), and supports optional daily interactive reserve (`AI_DAILY_INTERACTIVE_RESERVE_USD`) and background cap (`AI_DAILY_BACKGROUND_BUDGET_USD`) on top of the lifetime emergency reserve so background `commentary`/`summary` calls cannot exhaust daily headroom for `moderation` and `ask`.

---

## 21. Authentication & Authorization

- **Passwords:** Argon2id (`19 MiB`, `2` passes, bounded threadpool + decoy verification on unknown emails).
- **Tokens:** HS256-only JWTs (`sub`, `iss`, `aud`, `iat`, `exp`, 24h TTL); production refuses startup without a ≥32-byte `JWT_SECRET`.
- **RBAC:** Signup always creates `fan`; `admin` is CLI-only (`python -m krikbuzz.cli create-admin`); roles are re-checked from PostgreSQL per request.

---

## 22. Error Handling

- Consistent JSON envelope: `{"detail": "...", "code": "..."}` with regex-validated `X-Request-ID` on every response and `Retry-After` on `429`/`503`.
- Global exception handler returns safe generic `500` responses without stack traces, SQL, or credentials.
- Structured JSON logs (`app/observability/logging.py`) redact URL credentials and sensitive keys (`authorization`, `password`, `token`, `secret`, `api_key`, `email`, `database_url`, `redis_url`).

---

## 23. Deployment Modes

| Mode | Files | Postgres | Redis | Backends | Purpose |
| --- | --- | --- | --- | --- | --- |
| **A (`self-hosted`)** | `compose.prod.yaml` | Local PG 18 | Yes | 1 (or 2 w/ `--profile scale`) | Self-contained ≥2–4 GiB VM |
| **B (`extdb`)** | `compose.prod.extdb.yaml` | External TLS `verify-full` | No (`local`) | 1 (`480m` cap) | Low-memory 1 GiB VM (current prod) |
| **C (`extdb-scale`)** | `compose.prod.extdb.yaml` + `compose.prod.extdb-scale.yaml` | External TLS `verify-full` | Yes | 2 | Multi-instance horizontal backend |

---

## 24. Multi-Instance Redis Deployment & Scaling Strategy

```mermaid
flowchart LR
  LB["Caddy / L4-L7 Load Balancer"] --> B1["backend-1\n(Hub + API)"]
  LB --> B2["backend-2\n(Hub + API)"]
  LB --> BN["backend-N\n(Stateless WS edge)"]
  B1 & B2 & BN --> PG[("PostgreSQL 18\n(Primary + Read Replicas)")]
  B1 & B2 & BN <--> Redis[("Redis 8 Pub/Sub\n(Doorbell notifications)")]
```

**Answer to Organizer Question C — *What breaks first at 100,000 concurrent fans, and how would the architecture evolve?***

On the current single 1 GiB VM (`Mode B`):
1. **Outbound egress & NIC bandwidth break first:** At `~0.28 KB/s` steady per connected WS client (`ball` every `2.8s` + heartbeats), 100,000 clients require `~28 MB/s` (`224+ Mbps` steady, bursting `>600 Mbps` on wickets/boundaries/reconnects — **`~72.6 TB/month`** uncompressed, far exceeding single-VM quotas).
2. **Memory, file descriptors & event-loop fan-out:** One Python `asyncio` process holding 100k TLS/WS buffers and running 100k `put_nowait` loops per tick exhausts `480 MiB` memory, `nofile` limits, and single-core CPU.
3. **Database connection & read saturation on reconnect storms:** Even with `DB_POOL_SIZE=3, MAX_OVERFLOW=5`, simultaneous snapshots, leaderboards, and `/balls?since=...` replays overwhelm a 2-vCore PostgreSQL instance.

**Evolution path (not implemented or tested at 100k today):**
- Run **20–50 stateless WebSocket gateway nodes** behind an L4/L7 load balancer (`2k–5k` sockets/node), separating ingestion/simulator from fan-out gateways.
- Replace single Redis Pub/Sub with **sharded Redis Pub/Sub, NATS, or Kafka** hierarchical fan-out, plus edge ring-buffer caches for reconnect replay.
- Put **CDN micro-caching (`1–2s`)** in front of public snapshots/leaderboards/summaries, add **PgBouncer** transaction pooling + **PostgreSQL read replicas**, and apply jittered client reconnect backoff + rate limits on unbounded `/balls?since=0`.

---

## 25. Key Engineering Trade-Offs

| Decision | Benefit | Trade-Off |
| --- | --- | --- |
| Modular monolith | Transactional simplicity, single repo, easy walkthrough | Requires extracting WS gateways beyond ~thousands of concurrent sockets |
| `match_streams FOR UPDATE` `seq` | Zero sequence gaps; commit order === `seq` order | Single-writer throughput ceiling per match (ample for 1 ball / `2.8s`) |
| `localStorage` Bearer JWT | Exact organizer API contract compatibility | Higher theoretical XSS exposure than `HttpOnly` cookie (mitigated by strict CSP + React escaping) |
| Fail-closed chat moderation (`503`) | Zero unmoderated abuse passes during AI outage | Chat posting pauses temporarily if LLM provider fails |
| `priority` commentary mode | Cuts AI request cost sharply vs every-ball LLM calls | Routine deliveries use 563 reusable AI-authored templates (honestly labeled `deterministic`/`priority_template`; deliberate partial-credit M6 trade-off) |
| Optional Redis (`EVENT_BUS=local` in Mode B) | Runs reliably inside 1 GiB VM at minimal cost | Single-instance prod; Mode C required for multi-backend fan-out |
| Unbounded `/balls?since=0` default | Preserves contract test compatibility | Heavy read/egress risk without edge rate-limiting on long histories |

---

## 26. Failure Recovery Matrix

| Failure | Behavior |
| --- | --- |
| Client disconnects mid-over | Reconnects with `?since=lastApplied`, receives exact missing balls without gaps/duplicates |
| Active simulator leader crashes | Lease expires; standby claims new `epoch`, continues unbroken `seq` |
| Process crashes between commit and broadcast | Periodic outbox relay (`claim_stale_outbox`) republishes unpublished control frames |
| Redis outage (Mode A/C) | `TAIL_POLL_MS=300` PostgreSQL tail poll keeps deliveries flowing per instance |
| Azure AI timeout / `429` / outage | Circuit breaker trips; commentary/Ask/summaries use grounded deterministic fallbacks; chat fails closed (`503`) |
| AI daily budget exhausted | `AIBudgetGuard` returns `LLMBudgetExceeded`; commentary falls back cleanly (`budget_fallback`) with `$0` overspend |
| Invalid or malformed LLM output | Bounded retry (max 1; immediate on `content_filter`) → claim-token-fenced deterministic fallback; never publishes rejected prose |
| Offline browser | Static PWA shell serves last public snapshot; predictions pause cleanly with no speculative queueing |

---

## 27. Limitations

- Simulated cricket feed (no real-world match data provider).
- Single-instance Mode B production deployment (Redis Mode C verified locally only).
- Physical iOS/Android PWA, OS Web Push, microphone STT, and full NVDA/VoiceOver audits remain pending.
- Rule-based grounding catches numbers/entities/forbidden terms strongly but cannot eliminate all subtle stylistic nuances in short LLM prose.
- `100,000` concurrent fans is an architectural scaling plan, not a tested capacity claim.

---

## 28. Future Improvements

- Multi-instance Mode C with managed Redis + automated failover drills.
- Larger micro-batching / wait windows to improve commentary batch density under low daily budgets.
- OpenTelemetry tracing, Prometheus metrics, and automated cost/latency alerting.
- Edge rate-limiting or contract-v2 mandatory pagination for `/balls?since=0`.
- Physical mobile device testing for PWA install, Web Push, and voice interaction.
