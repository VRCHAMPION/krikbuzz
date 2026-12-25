# Match Intelligence, Summaries, Highlights & Catch-Up

Krikbuzz Live's match intelligence layer turns authoritative PostgreSQL cricket deliveries into
grounded innings/match summaries, explainable highlights, turning points, chase intelligence, and
multilingual Catch Me Up recaps (`en`, `hi`, `hinglish`).

> **Core invariant:** The deterministic cricket engine and PostgreSQL define every number, entity,
> milestone, and outcome. An LLM is used strictly for optional natural-language phrasing on
> completed innings/match summaries, validated before persistence, with zero billable LLM calls on
> ordinary `GET` reads.

## Architecture

### 1. Match / Innings Completion → Durable Summary (G2 / `AI-008`)

```mermaid
flowchart LR
    T["LiveService.tick() (leader tx)"] -->|"innings_ended / cycle_completed"| F["build_summary_facts()"]
    F -->|"INSERT ... ON CONFLICT DO NOTHING"| DB["innings_summaries (pending)"]
    DB -->|"post-commit wake"| W["SummaryWorker (outside DB locks)"]
    W -->|"SELECT ... FOR UPDATE SKIP LOCKED"| DB
    W -->|"LLMRouter('summary')"| AI["Optional LLM (Azure OpenAI v1)"]
    AI --> V["validate_summary_output()"]
    V -->|"valid"| R["status='ready', provider=<ai>"]
    V -->|"rejected / timeout / budget"| D["render_deterministic_summary()"]
    D --> FB["status='fallback', provider='deterministic'"]
    R --> O["outbox_events → WS innings_summary"]
    FB --> O
```

- **Zero live-feed blocking:** Enqueue runs inside the ending delivery transaction using `ctx.state`
  directly (with replay fallback if needed); LLM calls never run while holding cricket locks.
- **No `seq` pollution:** `innings_summary` WebSocket frames omit a top-level ball `seq`.
- **Single row per boundary:** Primary key `(cycle_id, summary_type, innings)` guarantees at most
  one innings-1, innings-2, and match summary per match cycle (`summary_type IN ('innings','match')`).
- **Migration:** `0008_innings_summaries` (partial due index `ix_innings_summaries_due`).

### 2. Facts → Grounded Narrative Validation Pipeline

```mermaid
flowchart TD
    B["Authoritative BallFactRow[] + MatchState"] --> S["SummaryFactsBundle"]
    S --> A["allowed_numbers & allowed_milestones"]
    S --> K["valid factKey set (<= 8 compact facts sent)"]
    S --> R["Deterministic renderer (en / hi / hinglish)"]
    K --> LLM["Structured JSON LLM call (match_summary)"]
    LLM --> V{"validate_summary_output()"}
    V -->|"shape, 3 unique factKeys, cycle match,\nno HTML/URL, no forbidden claims,\nwinner/tie/margin, authorized numbers,\nallowed milestones, no unknown entities"| OK["Accept & persist as AI"]
    V -->|"any check fails"| FB["Reject, log reason, persist deterministic fallback"]
```

- **Forbidden hallucinations** include weather/pitch/dew remarks, crowd/stadium claims, delivery
  types not modeled by the engine (yorker, bouncer, googly, slower ball), speed claims, emotions,
  win probabilities, tactical criticism, and shot-type guesses.
- **Entity check** rejects capitalized `<First> <Last>` names not belonging to this match's squads
  or team names, preventing leakage of real-world cricketers.

### 3. Catch Me Up Retrieval & Cycle Isolation

```mermaid
flowchart LR
    C["Browser (localStorage krikbuzz:lastSeen:<matchId>)"] -->|"GET /api/matches/{id}/catch-up"| S["IntelligenceService (no LLM)"]
    S --> PG["load_cycle_snapshot() REPEATABLE READ READ ONLY"]
    PG --> CY{"sinceCycle != currentCycle?"}
    CY -->|"yes"| NC["cycleChanged=true + previousResult + current match start"]
    CY -->|"no"| WIN["Select by sinceSeq | last overs | last balls | innings"]
    WIN --> BLK["Group strictly by innings → blocks, highlights, narrative"]
    BLK --> C
```

- `visitBaseline` is captured **before** live updates overwrite `localStorage`, so returning fans
  receive an accurate "Since last visit" delta.
- `last_overs` derives its anchor from `max(b.over_no for b in inn_balls)` rather than
  `inn.over_no`, ensuring exact completed-over boundaries (e.g. `2.0`, `6.0`, `15.0`) return the
  most recent completed over instead of zero deliveries.
- **Live WS reconnect recovery** (`DIFF-002`) continues to use `catchUp.ts` and `CatchUpBanner.tsx`;
  Phase 14 complements it with the server-backed `Catch Me Up` modal (`en`/`hi`/`hinglish`).

### 4. Multi-Instance Worker Coordination

```mermaid
sequenceDiagram
    participant W1 as SummaryWorker (backend-1)
    participant W2 as SummaryWorker (backend-2)
    participant PG as PostgreSQL (innings_summaries)
    participant AI as LLMRouter('summary')

    par Concurrent poll / wake
        W1->>PG: SELECT ... WHERE status='pending' FOR UPDATE SKIP LOCKED
        W2->>PG: SELECT ... WHERE status='pending' FOR UPDATE SKIP LOCKED
    end
    PG-->>W1: Claims row (claim_token=uuid1, lease=30s)
    PG-->>W2: 0 rows
    W1->>AI: generate_json(schema="match_summary") (outside tx)
    AI-->>W1: JSON response
    W1->>PG: UPDATE ... WHERE claim_token=uuid1 + INSERT outbox_events
    Note over W1,PG: Stale worker cannot overwrite after lease expiry or finalization
```

- Verified by `test_two_summary_workers_coordinate_and_preserve_cycle_one`: two concurrent
  `SummaryWorker` instances racing on one job invoke the LLM **exactly once** and leave exactly
  **one** row for Cycle 1.

## Heuristics & Analytical Thresholds

| Feature | Rule / Threshold | Classification |
|---|---|---|
| **T20 Phases** | Powerplay `1–6`, Middle `7–15`, Death `16–20` | Authoritative aggregate |
| **Partnerships** | Reconstructed from ordered `BallFactRow[]` (`batter_id`, `non_striker_id`); reconciles to team totals | Authoritative aggregate |
| **Best Economy** | Requires `>= 6` legal balls bowled | Authoritative aggregate |
| **Highlights** | Wickets, 4s/6s (incl. back-to-back), batter `25/50/100/150`, bowler `3w/5w`, hat-trick (3 legal wickets excl. run-outs), `50/100` partnership, team `50/100/150/200`, maiden, `>= 15`-run over, `2w` over, PP end, innings end, result (deduped, capped at 40) | Authoritative event |
| **Turning Points** | Wicket cluster (`>= 2` wickets within `18` legal balls conceding `<= 20` runs, or `>= 3` wickets); broken partnership `>= 40` runs; completed over `>= 15` runs; boundary drought `>= 18` legal balls | Explicitly labeled `analytical_observation` |
| **Chase Intelligence** | Target, runs/balls/wickets remaining, RRR, runs per ball, last-2-completed-overs rate, rate delta, CRR-based projection (explicitly labeled not a prediction) | Authoritative + arithmetic projection |

## HTTP API Reference

All routes are public-read, return `Cache-Control: no-store`, are rate-limited (`60 / 60 s`), and
make **zero** billable LLM calls.

| Endpoint | Purpose | Key query parameters |
|---|---|---|
| `GET /api/matches/{id}/innings/{n}/summary` | Official G2 / `AI-008.4` summary contract (`400` bad innings, `404` unavailable) | `cycle`, `lang` (`en`/`hi`/`hinglish`) |
| `GET /api/matches/{id}/summary` | Match recap (completed AI/fallback summary or live recap) + `inningsSummaries`, `previousResult`, `recentCompleted` | `cycle`, `lang` |
| `GET /api/matches/{id}/summaries/recent` | Recent completed match summaries (persists across `new_match`) | `limit` |
| `GET /api/matches/{id}/highlights` | Deduplicated highlights + heuristic turning points | `cycle`, `innings`, `kind`, `limit` |
| `GET /api/matches/{id}/catch-up` | Cycle-isolated Catch Me Up delta report | `sinceSeq`, `sinceCycle`, `overs`, `balls`, `inningsOnly`, `lang` |
| `GET /api/matches/{id}/intelligence` | Combined recap, chase, phases, partnerships, player insights, highlights, turning points, previous match | `cycle`, `lang` |

WebSocket push event: `{"type": "innings_summary", "v": 1, "matchId": "demo", "cycle": ..., "summaryType": ..., "innings": ..., "status": ..., "headline": ..., "highlights": [...]}`.

## Configuration & Cost Controls

| Variable | Default | Purpose |
|---|---|---|
| `AI_SUMMARY_TIMEOUT_S` | `8.0` | Timeout per summary LLM call |
| `AI_SUMMARY_DAILY_BUDGET` | `0` | Optional daily request cap for `summary` feature (`0` = rely on global USD cap) |
| `AI_SUMMARY_POLICY` | `innings_and_match` | `innings_and_match`, `match_only`, or `disabled` |

When `AI_PROVIDER=disabled`, over budget, circuit open, timed out, or validation fails,
`SummaryWorker` commits an honest deterministic fallback (`status='fallback'`,
`provider='deterministic'`) with exact `validation_status` metadata.

Ordinary `GET` reads hit PostgreSQL with a bounded LRU cache (`OrderedDict`, max `128` entries,
`10 s` TTL).

## Grounding Evaluation Methodology

- **100-case deterministic adversarial suite** (`print_phase14_samples.py` and
  `tests/intelligence/test_intelligence_domain.py`):
  - `20/20` valid grounded summaries accepted
  - `10/10` wrong winner claims rejected
  - `15/15` invented numbers rejected
  - `5/5` wrong victory margins rejected
  - `10/10` invented real-world player names rejected
  - `20/20` forbidden hallucinations (weather, pitch, dew, crowd, shot/delivery types, win probability, emotions) rejected
  - `5/5` unsupported milestones rejected
  - `15/15` structural/security/cycle defects (HTML, URL, wrong cycle, empty fields, duplicate/unknown `factKey`, missing winner, wrong highlight count) rejected
  - Median validation latency: **`0.073 ms`** (`p95 0.117 ms`)

> This evaluation verifies the **validator and deterministic fallback** against synthetic valid and
> adversarial JSON payloads. Live external LLM accuracy (e.g. Azure OpenAI) has **not** yet been
> measured because no cloud credentials or external inference calls are authorized in this phase.

## Chat Recovery Enhancement (Phase 13 Carry-Forward B)

`useFanChat.ts` now runs a gentle `20 s` cursor-sync check while `document.visibilityState === 'visible'`
and listens to `online` and `visibilitychange`, recovering fan chat messages missed if Redis
temporarily drops while a WebSocket stays open.

## Measured Local Verification (Mock AI / No Cloud Resources)

| Scenario | Result |
|---|---|
| Grounding eval (100 cases) | `100/100` (`20/20` valid accepted, `80/80` adversarial rejected), median `0.073 ms`, p95 `0.117 ms` |
| Mode B 304.8 s, 50 WS + intelligence polling | `5,400/5,400` deliveries (`0` gaps/dups/ooo), `p50 23.1 / p95 38.2 / p99 50.5 / max 58.8 ms`, peak `119.13 MiB` (`102.7` backend + `17.6` Caddy), max `4` PG conns, `$0.000768` mock AI spend / `$0` leaked |
| Intelligence GET endpoints (30/30 OK each) | `/summary` `p50 37.8 / p95 77.5 ms` (`2,652 B`), `/highlights` `26.2 / 64.1 ms` (`5,707 B`), `/catch-up?overs=3` `25.8 / 50.0 ms` (`1,274 B`), `/intelligence` `32.0 / 52.1 ms` (`8,785 B`) |
| Caddy-only WS failover (Mode C, 20 WS) | Leader `SIGKILL` recovered in `9.78 s` (`epoch 1 → 2`), old leader rejoined in `1.58 s`, `active_leaders_after = 1`, `380` deliveries, `10` reconnects, `0` gaps/dups/ooo/final lag |
| Real Chrome E2E (Mode B, 500 ms match) | Innings 1 `ready \| azure_openai \| validated`; Innings 2 & Match 1 injected hallucination rejected (`rejected:forbidden_claim:rain`) → honest deterministic fallback; `1` WS, `0` CSP/console/page errors, `0` overflow at `1440px` & `390px` |

> All figures above are local Docker Desktop measurements against a local mock Azure OpenAI v1
> server. Note that the Phase 14 Mode B run polled intelligence `GET` endpoints rather than chat/ask
> `POST` endpoints.

## Known Limitations

- Hindi (`hi`) and Hinglish (`hinglish`) recaps/summaries are currently rendered deterministically;
  AI-generated summaries are produced and cached in English (`en`).
- Real external LLM summary phrasing quality, latency, and token consumption remain unverified until
  production credentials are configured.
- The `most_economical_bowler` insight requires at least 6 legal balls; very short matches may omit
  it.
- Turning-point detection uses transparent deterministic heuristics rather than win-probability ML.
