# Database Schema and Migrations

PostgreSQL 18 is the single authoritative source of truth for Krikbuzz Live. The schema contains **17 tables** managed across **9 Alembic migrations** (`0001_baseline` through `0009_push_subscriptions`, verified current head).

---

## 1. Entity Relationship Diagram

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
        int interval_ms
        bigint cycle_id FK
        smallint innings
        smallint next_over_no
    }
    simulator_leases {
        smallint stream_id PK
        text owner_id
        bigint epoch
        timestamptz expires_at
    }
    match_cycles {
        bigint id PK
        smallint stream_id FK
        int cycle_no
        text status
        bigint first_seq
        bigint last_seq
        jsonb result
        jsonb state
    }
    balls {
        smallint stream_id PK
        bigint seq PK
        bigint cycle_id FK
        smallint innings
        smallint over_no
        text extra_type
        bool is_legal
        int score_runs
        int score_wickets
    }
    ball_commentary {
        smallint stream_id PK
        bigint seq PK
        text status
        text text
        smallint permanent_failures
        text provider
        int latency_ms
    }
    predictions {
        bigint id PK
        uuid user_id FK
        bigint cycle_id FK
        smallint innings
        smallint over_no
        text bucket
        text status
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
        smallint stream_id FK
        bigint cycle_id FK
        uuid user_id FK
        text status
        bigint approved_seq
    }
    innings_summaries {
        bigint cycle_id PK
        text summary_type PK
        smallint innings PK
        text status
        int source_seq
    }
    users {
        uuid id PK
        text email UK
        text password_hash
        text role
    }
    rate_counters {
        text key PK
        int count
        timestamptz reset_at
    }
    outbox_events {
        bigint id PK
        smallint stream_id FK
        text event_type
        text payload
        timestamptz published_at
    }
    ops_events {
        bigint id PK
        uuid actor_user_id FK
        text action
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
        numeric estimated_cost_usd
    }
    push_subscriptions {
        uuid id PK
        uuid user_id FK
        text endpoint UK
        smallint failure_count
    }
    push_deliveries {
        text event_key PK
        uuid subscription_id PK
        int cycle_no
        int seq
        text status
    }
```

---

## 2. Migration History

| Revision | Down revision | Tables / changes |
| --- | --- | --- |
| `0001_baseline` | `None` | Initial baseline marker |
| `0002_users_and_rate_counters` | `0001_baseline` | `users`, `rate_counters` (UUID PKs, Argon2id hashes, PostgreSQL-backed rate limits) |
| `0003_live_match_stream` | `0002_users_and_rate_counters` | `match_streams`, `simulator_leases`, `match_cycles`, `balls`, `ball_commentary`, `outbox_events`, `ops_events` + `uq_match_cycles_one_live`, `fk_match_streams_cycle` (DEFERRABLE) |
| `0004_predictions_and_leaderboard` | `0003_live_match_stream` | `predictions`, `leaderboard_totals` + gate columns (`innings`, `next_over_no`) on `match_streams` |
| `0005_chat_messages` | `0004_predictions_and_leaderboard` | `chat_messages` + `uq_chat_messages_approved_seq` (partial unique index for commit-ordered reconnect recovery) |
| `0006_commentary_metadata` | `0005_chat_messages` | Adds `permanent_failures`, `provider`, `latency_ms` + worker scheduling indexes on `ball_commentary` |
| `0007_ai_usage_accounting` | `0006_commentary_metadata` | `ai_budget_state` (singleton `id=1`), `ai_usage_daily` |
| `0008_innings_summaries` | `0007_ai_usage_accounting` | `innings_summaries` + `ix_innings_summaries_due` |
| `0009_push_subscriptions` | `0008_innings_summaries` | `push_subscriptions`, `push_deliveries` + `ix_push_deliveries_due` |

---

## 3. Core Integrity Constraints & Locking

- **Gap-free public sequence (`match_streams.last_seq`):** Allocated strictly under `SELECT ... FROM match_streams FOR UPDATE`, never from a PostgreSQL `SEQUENCE`, so commit order equals `seq` order and rolled-back deliveries leave zero holes.
- **One live cycle per stream:** Partial unique index `uq_match_cycles_one_live` enforces at most one `status = 'live'` row per stream; `ck_match_cycles_ended` guarantees `(status = 'live') = (ended_at IS NULL)`.
- **Cricket delivery invariants in SQL:** `balls` enforces `innings IN (1, 2)`, `over_no BETWEEN 1 AND 20`, `batter_id <> non_striker_id`, `extra_type`, `is_legal = (extra_type NOT IN ('wide', 'no_ball'))`, `boundary IN (4, 6)`, `(wicket_kind IS NULL) = (player_out_id IS NULL)`, and `score_wickets BETWEEN 0 AND 10`.
- **Prediction locking:** Submission acquires `FOR SHARE` on `match_streams`, checks `(innings, next_over_no)`, and inserts with `UNIQUE (user_id, cycle_id, innings, over_no)`. Deliveries acquire `FOR UPDATE` on `match_streams` — guaranteeing no late predictions and exactly-once settlement (`points IN (0, 3, 10)`).
- **Chat cursor safety:** `id` is identity-allocated for older history pagination (`before=<id>`), while `approved_seq` is assigned monotonically at approval time for reconnect recovery (`after=<approved_seq>`), preventing concurrent transactions from skipping approved messages.
- **One commentary row per ball:** `ball_commentary` shares PK/FK `(stream_id, seq)` with `balls`.
- **One summary per cycle/type/innings:** `innings_summaries` PK `(cycle_id, summary_type, innings)`.
- **AI budget safety:** `ai_budget_state` singleton row (`CHECK (id = 1)`) prevents negative spend/reservation and coordinates concurrent cost reservations atomically across instances.

## 4. Notable Indexes

- `uq_match_cycles_one_live`, `ix_balls_cycle_over`
- `ix_ball_commentary_pending`, `ix_ball_commentary_due`, `ix_ball_commentary_ready_recent`
- `ix_outbox_unpublished`, `ix_ops_events_recent`
- `ix_predictions_pending_over`, `ix_predictions_cycle_settled`, `ix_predictions_user_recent`, `ix_leaderboard_totals_rank`
- `uq_chat_messages_approved_seq`, `ix_chat_messages_history`, `ix_chat_messages_rate`, `ix_chat_messages_pending`, `ix_chat_messages_rejected_recent`
- `ix_ai_usage_daily_feature_date`, `ix_innings_summaries_due`
- `ix_push_subscriptions_active_match`, `ix_push_subscriptions_user`, `ix_push_deliveries_due`

## 5. Retention & Operations

- **Development setup & migrations:**
  ```powershell
  docker compose up -d postgres
  cd backend
  uv run alembic current          # inspect applied revision (head: 0009_push_subscriptions)
  uv run alembic upgrade head     # apply pending migrations
  ```
- **Test DB guardrail:** Automated pytest fixtures refuse any database whose name does not end in `_test`.
- **Growth planning:** See [performance.md](performance.md#2-capacity-arithmetic-checked-formulas--units) (~30,857 deliveries/day → ~1.1–1.7 GB raw `balls` rows over 36 days). Expired `rate_counters`, old `outbox_events`, stale `push_deliveries`, and abandoned/old chat logs are pruned by leader-only maintenance hooks (`cleanup_expired`).
- **Backups & isolated restore:** Use `./deploy/backup.sh --mode self-hosted|extdb` (creates `0600` `.sql.gz` + `.sha256` checksum) and `./deploy/restore.sh <file> --confirm --target-db <db> --mode <mode>` against an isolated target database. See [deploy/README.md](../deploy/README.md).
