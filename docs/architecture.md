# Architecture Overview

Krikbuzz Live is a **modular monolith** built around a single authoritative writer (PostgreSQL 18), deterministic pure-Python cricket and analytics engines, native WebSockets with race-free replay-to-live handover, and optional Redis Pub/Sub for multi-instance fan-out.

See also: [AI Architecture](ai-architecture.md) · [API & WebSocket Reference](api.md) · [Database Schema](database.md) · [Performance & Scalability](performance.md) · [Security](security.md) · [Azure Deployment Plan](deployment-azure.md)

---

## 1. Overall System Architecture

```mermaid
flowchart TB
  Client["Browser / PWA\n(React 19 + TypeScript + Vite)"]
  Caddy["Caddy 2 Reverse Proxy\n(TLS, CSP, Static /srv, /api & /ws)"]
  subgraph Backend["FastAPI Modular Monolith (1 worker / instance)"]
    API["HTTP Routers + /ws\n(auth, live, predictions, chat, ask, intel, push)"]
    Domain["Pure Domain Engines\n(cricket, predictions, ask, intelligence, commentary)"]
    Workers["Leader-Only Async Workers\n(simulator, outbox, commentary, summary, push)"]
    Hub["In-Process WebSocket Hub\n(ring buffer + tail poll)"]
  end
  PG[("PostgreSQL 18\n(Source of Truth · 17 tables)")]
  Redis[("Redis 8\n(Optional Mode A/C Pub/Sub)")]
  LLM["External LLM Provider\n(Optional · disabled by default)"]

  Client -- "HTTPS / WSS" --> Caddy
  Caddy --> API
  API --> Domain
  API --> PG
  API --> Hub
  Workers --> Domain
  Workers --> PG
  Workers -.-> LLM
  Workers --> Hub
  Hub -. "Mode A/C doorbell" .-> Redis
  Redis -.-> Hub
```

### Component Responsibilities & State Ownership

| Layer | Directory | Responsibility | Owns state? |
| --- | --- | --- | --- |
| **Pure domain** | `backend/src/krikbuzz/domain/` | Cricket rules (`cricket/`), bucket scoring (`predictions/`), 35-intent Ask calculator (`ask/`), highlights/turning points/catch-up (`intelligence/`), grounding checks (`commentary/`). Zero I/O, network, or clock. | No |
| **Application** | `backend/src/krikbuzz/app/` | Transaction orchestration, leader election, WebSocket hub, replay handover, auth/JWT/Argon2id, fail-closed moderation, AI budget guard, workers. | Ephemeral caches & WS ring buffer only |
| **Infrastructure** | `backend/src/krikbuzz/infra/` | Async SQLAlchemy + asyncpg (`db/`), Redis client (`redis/`), LLM router/adapters (`llm/`), SSRF-guarded Web Push (`push/`). | Connection pools only |
| **API edge** | `backend/src/krikbuzz/api/` | FastAPI routers, Pydantic schemas, ASGI body-size middleware, request-id/safe-500 middleware, `/ws` origin validation. | No |
| **Frontend SPA** | `frontend/src/` | Monotonic live-state machine (`liveState.ts`), single-socket reconnection, factual commentary fallback, lazy analytics, offline shell SW. | Client UI state & public offline snapshot |

PostgreSQL owns **all** durable truth: match cycles, gap-free `seq`, balls, commentary jobs, users, rate counters, predictions, leaderboard totals, chat approval cursors, AI budget totals, summaries, and push subscriptions.

---

## 2. Continuous Cricket Simulation Lifecycle

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> LeaderAcquired: "Acquire lease row (new epoch)"
  LeaderAcquired --> BallTick: "Every 2.8 s (fixed-rate schedule)"
  BallTick --> Innings1: "Overs 1..20 (max 10 wkts)"
  Innings1 --> Innings2: "All out or 120 legal balls"
  Innings2 --> Completed: "Target reached, tie, all out, or 20 ov"
  Completed --> NextCycle: "Same TX starts cycle N+1 (unbroken seq)"
  NextCycle --> BallTick
  BallTick --> Idle: "Lease lost / shutdown"
```

- At most **one** instance holds the `simulator_leases` row at any moment (`epoch` fencing).
- On restart, the new leader waits out only the remainder of the delivery interval (no catch-up burst).
- When a match finishes (`status='completed'`), the **same** database transaction saves the final result and initializes `cycle_no + 1` with zero sequence gap.

---

## 3. Delivery Persistence and Broadcast Sequence

```mermaid
sequenceDiagram
  participant Sim as Leader Simulator
  participant PG as PostgreSQL 18
  participant Hub as Local Hub
  participant Bus as Redis / LocalBus
  participant WS as Connected Clients

  Sim->>PG: BEGIN; SELECT match_streams FOR UPDATE
  Sim->>PG: Check simulator_leases (owner + epoch)
  Sim->>PG: Engine step -> seq = last_seq + 1
  Sim->>PG: INSERT balls + ball_commentary (pending)
  Sim->>PG: Run hooks (settle_on_delivery, summary, push) -> outbox_events
  Sim->>PG: Update match_streams + match_cycles; COMMIT
  Sim->>Hub: ingest(seq, payload) [post-commit only]
  Sim->>Bus: publish_ball / publish_event
  Hub-->>WS: ball frame (seq) + outbox control frames
```

Because `seq` is allocated under `FOR UPDATE` on `match_streams`, commit order equals `seq` order, rolled-back transactions leave zero gaps, and uncommitted data never reaches a client.

---

## 4. WebSocket Connection and Reconnection Handover

```mermaid
sequenceDiagram
  participant C as Client (useLiveMatch)
  participant WS as FastAPI /ws
  participant H as Hub Channel
  participant DB as PostgreSQL

  C->>WS: Connect /ws?matchId=demo&since=N
  WS->>WS: Origin check (reject bad Origin w/ 1008)
  WS->>H: Register subscriber queue (before reading)
  H->>DB: Read high-water mark H
  H-->>C: sync {latestSeq: H, cycle, sinceAhead}
  H->>DB: Stream committed balls (N, H] ascending
  H-->>C: ball frames (N+1 .. H)
  H-->>C: replay_complete {count}
  H-->>C: Drain live buffer (only seq > H)
```

- Non-delivery frames (`heartbeat`, `commentary_updated`, `chat`, `over_settled`, `leaderboard_updated`, `match_transition`, `innings_summary`) **never** carry top-level `seq`.
- The client applies a `ball` strictly when `seq === lastApplied + 1`: duplicates are ignored, gaps trigger reconnect with `since=lastApplied`.
- HTTP snapshots merge monotonically on `(cycle, latestSeq)` so delayed HTTP responses never overwrite newer live cycles.

---

## 5. Prediction Locking and Settlement

```mermaid
sequenceDiagram
  participant U as Fan (Bearer)
  participant API as Predictions API
  participant PG as PostgreSQL
  participant Sim as Delivery TX

  U->>API: POST /predictions {innings, over, bucket, cycle}
  API->>PG: SELECT match_streams FOR SHARE
  API->>PG: Check gate (innings, next_over_no) & cycle
  alt Over still open & no duplicate
    API->>PG: INSERT predictions (UNIQUE user, cycle, inn, over)
    API-->>U: 201 Created (pending)
  else Over started or duplicate
    API-->>U: 409 PREDICTION_CLOSED / PREDICTION_EXISTS
  end
  Sim->>PG: SELECT match_streams FOR UPDATE (first ball / over end)
  Sim->>PG: settle_on_delivery -> score 10/3/0, update leaderboard_totals
  Sim->>PG: Enqueue over_settled + leaderboard_updated outbox
```

`FOR SHARE` allows concurrent fan submissions while serializing cleanly against the simulator's exclusive `FOR UPDATE` delivery lock.

---

## 6. Chat Moderation Flow (Fail-Closed)

```mermaid
flowchart LR
  Msg["POST /chat (Bearer)"] --> RL["Rolling limit\n5 msgs / 10s"]
  RL -- "Exceeded" --> R429["429 RATE_LIMITED\n+ Retry-After"]
  RL -- "OK" --> BL["High-precision\nblocklist (reject-only)"]
  BL -- "Abuse" --> R422["422 Rejected\n(never broadcast)"]
  BL -- "Pass" --> Mod["LLM moderation\n(JSON-delimited)"]
  Mod -- "Provider down / timeout / bad JSON" --> R503["503 MODERATION_UNAVAILABLE\n(fail closed)"]
  Mod -- "Abuse" --> R422
  Mod -- "Allow" --> DB["Persist + assign\nmonotonic approved_seq"]
  DB --> WS["WS chat frame\n(to all instances)"]
```

---

## 7. Ask the Match Request Flow

```mermaid
flowchart LR
  Q["POST /ask {question}\n(<= 4 KB body)"] --> RL["Rate limit"]
  RL --> Snap["REPEATABLE READ\nMatchSnapshot (active cycle)"]
  Snap --> Parse{"LLM enabled?"}
  Parse -- "Yes" --> IntentLLM["Strict JSON intent\n(35-intent enum)"]
  Parse -- "No / fail" --> DetParse["Deterministic EN/HI/Hinglish parser"]
  IntentLLM --> Calc["Pure Python stat calculator\n(facts.py + evidenceSeqs)"]
  DetParse --> Calc
  Calc --> Ref{"Supported?"}
  Ref -- "No" --> Refuse["Refusal / Ambiguous\n(no invented numbers)"]
  Ref -- "Yes" --> Guard{"Optional LLM phrasing\npasses numeric guard?"}
  Guard -- "Yes" --> Out["200 {answer, evidence, asOfSeq, source}"]
  Guard -- "No / off" --> Tpl["Deterministic verified template"] --> Out
```

---

## 8. Commentary Generation and Fallback

```mermaid
flowchart LR
  Ball["Committed ball\n(balls + ball_commentary pending)"] --> Client["UI shows immediate\nfactualCommentary.ts (Live facts)"]
  Ball --> Worker["Leader CommentaryWorker\n(FOR UPDATE SKIP LOCKED)"]
  Worker --> Mode{"AI enabled &\nbudget OK?"}
  Mode -- "No / 429 / fail" --> FB["priority_template fallback\n(or Match data UI badge)"]
  Mode -- "Yes" --> Batch["Micro-batched LLM call\n(JSON schema)"]
  Batch --> Val["Grounding validator\n(numbers, names, outcome)"]
  Val -- "Pass" --> Save["Conditional write if not ready\n+ outbox commentary_updated"]
  Val -- "Fail" --> FB
  Save --> UI["Replaces factual line in place"]
```

---

## 9. Match Recap and Catch Me Up

```mermaid
flowchart LR
  End["Innings / Match completed\nor Live recap request"] --> Facts["domain/intelligence/facts.py\n(highlights, turning points, chase, phases)"]
  Facts --> DB[("innings_summaries\n(cycle_id, type, innings)")]
  Facts --> Catch["GET /catch-up\n(fromLabel..toLabel, recorded vs legal)"]
  DB --> SumW["Optional SummaryWorker\n(AI phrasing w/ grounding check)"]
  SumW --> UI["MatchRecapCard (EN / HI / Hinglish)\n+ HistoricalMatchView"]
```

---

## 10. Production Deployment Architecture (Modes A, B & C)

```mermaid
flowchart LR
  User["Browser / PWA\nHTTPS & WSS :443"] --> Caddy["Caddy 2 (:80/:443)\nStatic /srv + Reverse Proxy"]
  subgraph Edge["Docker edge network (172.29.0.0/24)"]
    Caddy --> B1["backend (:8000, uid 10001)"]
    Caddy -. "Mode C / --profile scale" .-> B2["backend-2 (:8000, uid 10001)"]
  end
  B1 --> DB[("PostgreSQL 18\n(Mode A: internal\nModes B/C: external TLS verify-full)")]
  B2 -.-> DB
  B1 -. "Modes A & C only" .-> R[("Redis 8\n(Pub/Sub doorbell only)")]
  B2 -.-> R
```

| Mode | Compose files | Local Postgres | Redis | Backends | Intended host |
| --- | --- | --- | --- | --- | --- |
| **A (`self-hosted`)** | `compose.prod.yaml` | Yes (PG 18) | Yes | 1 (or 2 w/ `--profile scale`) | ≥ 2–4 GiB VM |
| **B (`extdb`)** | `compose.prod.extdb.yaml` | No (external TLS) | No (`EVENT_BUS=local`) | 1 (`480m` cap) | 1 GiB VM + managed PG 18 |
| **C (`extdb-scale`)** | `compose.prod.extdb.yaml` + `compose.prod.extdb-scale.yaml` | No (external TLS) | Yes | 2 | ≥ 2 GiB VM + managed PG 18 |

---

## 11. Key Architectural Decisions (Summary of `ADR-001`–`ADR-015`)

- **Modular monolith (`ADR-001`)** over microservices for single-developer maintainability and strict transactional guarantees.
- **PostgreSQL source of truth (`ADR-002`)** with **row-locked sequence allocation (`ADR-004`)** instead of PG `SEQUENCE`.
- **Single-writer lease (`ADR-005`)** with epoch fencing for crash-safe automatic simulation.
- **Native WebSockets (`ADR-003`)** with **register-before-read handover (`ADR-006`)** and **transactional outbox (`ADR-007`)**.
- **`FOR SHARE` vs `FOR UPDATE` prediction locks (`ADR-008`)**.
- **Async durable commentary (`ADR-009`)**, **allowlisted-intent grounded Q&A (`ADR-010`)**.
- **HS256 Bearer JWT in `localStorage` (`ADR-011`)** matching the organizer contract.
- **Redis Pub/Sub strictly as a cross-instance doorbell (`ADR-012`)** — PostgreSQL remains authoritative.
- **Prebuilt static offline shell (`ADR-015`)** with zero API caching in the service worker.

Operational companions: [deploy/README.md](../deploy/README.md) · [deploy/SCALING_AND_RELIABILITY.md](../deploy/SCALING_AND_RELIABILITY.md) · [deploy/LOW_MEMORY.md](../deploy/LOW_MEMORY.md).
