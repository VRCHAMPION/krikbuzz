# Krikbuzz Live

A real-time T20 cricket match centre powered by a continuous, deterministic Python simulation persisted in PostgreSQL 18, streamed over WebSockets with gap-free replay recovery, and paired with lock-safe over predictions, moderated fan chat, and grounded match Q&A.

**Live Demo:** [https://krikbuzz.krrishbhanushali.tech](https://krikbuzz.krrishbhanushali.tech)

[![CI](https://github.com/VRCHAMPION/krikbuzz/actions/workflows/ci.yml/badge.svg)](https://github.com/VRCHAMPION/krikbuzz/actions/workflows/ci.yml)
![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)
![PostgreSQL 18](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)

> **Simulation disclosure:** All matches, teams, players, and deliveries are **simulated** by a seeded T20 cricket engine and labeled `SIMULATED` across the interface. This is not a live real-world broadcast feed.

![Krikbuzz Live desktop match centre showing the live simulated T20 scoreboard, batter and bowler figures, over timeline, commentary, Match Recap, and prediction card](docs/assets/desktop-overview.png)

**Contents:** [Preview](#product-preview) · [Problem & Solution](#problem-and-solution) · [Feature Status](#feature-status-matrix) · [Quick Start](#quick-start) · [Test Logins](#test-logins-and-judge-access) · [Tech Stack](#technology-stack) · [AI & Grounding](#ai-implementation) · [AI Usage Log](#ai-usage-log) · [Testing](#testing) · [Performance](#performance-and-scalability) · [Deployment](#deployment) · [Security](#security) · [Limitations](#known-limitations) · [Docs](#documentation-index)

---

## Product Preview

Representative sanitized screenshots from the actual application (local verification captures; no real user data or secrets):

| Mobile live centre | Dark theme |
| --- | --- |
| <img src="docs/assets/mobile-overview.png" alt="Mobile live match centre showing compact scoreboard, simulated badge, and bottom navigation" width="260" /> | <img src="docs/assets/dark-overview.png" alt="Dark theme desktop live match centre with scoreboard, timeline, and panels" width="540" /> |

| Match statistics & analytics | Ask the Match with evidence | Catch Me Up | Generated share card |
| --- | --- | --- | --- |
| <img src="docs/assets/analytics.png" alt="Manhattan chart, worm chart, scoring breakdown, and innings phase cutoff badge" width="240" /> | <img src="docs/assets/ask-evidence.png" alt="Ask the Match showing top scorer answer with expandable delivery evidence and asOfSeq" width="240" /> | <img src="docs/assets/catch-up.png" alt="Catch Me Up dialog displaying from/to over range and recorded vs legal delivery counts" width="240" /> | <img src="docs/assets/share-card-square.png" alt="Generated 1:1 PNG share card with custom franchise crests and match figures" width="220" /> |

*Additional screens — live predictions, shared-rank leaderboard, fan chat, ball-by-ball commentary, and offline cached view — are live at [krikbuzz.krrishbhanushali.tech](https://krikbuzz.krrishbhanushali.tech). Separate static PNGs for those tabs are not committed in `docs/assets/`.*

---

## Problem and Solution

### Why live cricket apps break

- **Dropped and duplicated balls on reconnect:** Mobile fans lose connectivity mid-over; naive pub/sub drops deliveries or replays duplicates, corrupting displayed totals and strike order.
- **Race conditions at over boundaries:** Concurrent predictions submitted as a new over begins can accept late picks or score an over twice if locks are missing.
- **Unreliable AI sports commentary:** Unconstrained LLMs routinely invent strike rates, wickets, speeds, or player names when asked to summarize live play.

### How Krikbuzz Live solves it

- **Single authoritative writer:** A pure-Python T20 engine generates deterministic seeded deliveries (verified across 10,000 matches / 2,336,650 balls with zero invalid states). PostgreSQL 18 allocates gap-free integer `seq` numbers under `SELECT ... FROM match_streams FOR UPDATE` so commit order equals broadcast order.
- **Race-free replay-to-live handover:** WebSocket clients register their live buffer *before* the server reads high-water mark `H`, replay `(since, H]` strictly in order, then drain buffered live frames with `seq > H`. Clients apply deliveries only when `seq === lastApplied + 1` and merge HTTP snapshots monotonically on `(cycle, latestSeq)`.
- **Truth separated from language:** Pure Python computes every statistic from a single `REPEATABLE READ` snapshot. Language models handle only micro-batched phrasing, chat moderation, and intent classification into 35 allowlisted intents, guarded by numeric, entity, and forbidden-claim validators.

---

## Feature Status Matrix

| ID | Feature | Current Status | Notes |
| --- | --- | --- | --- |
| **M1** | Signup, login, Bearer JWT auth, `fan`/`admin` roles, server-side authorization | **Implemented · Locally verified · Production verified** | Argon2id hashing, HS256 JWT (`sub`/`iss`/`aud`/`iat`/`exp`), DB-checked roles on every request; CLI-only admin creation |
| **M2** | Persistent sequence-numbered deliveries, legal-ball overs, runs, wickets, run rate | **Implemented · Locally verified · Production verified** | Always-live `demo` match (`2.8s` cadence), `balls` table w/ SQL cricket invariants, full scorecards |
| **M3** | WebSocket fan-out, ordered replay, reconnect recovery, live handover | **Implemented · Locally verified · Production verified (single-instance)** | `/ws?matchId=demo&since=<seq>`, `ball` frames carry integer `seq`, non-ball frames omit top-level `seq`; 50/500-client benchmarks are local only |
| **M4** | Prediction buckets (`0-5`, `6-10`, `11+`), locking, duplicate prevention, scoring, leaderboard | **Implemented · Locally verified · Configurable/usable live** | `FOR SHARE` vs `FOR UPDATE` locking, `UNIQUE (user_id, cycle_id, innings, over_no)`, `10`/`3`/`0` scoring, bounded LRU+TTL leaderboard |
| **M5** | Realtime fan chat, `5 msgs / 10s` rate limit, AI moderation, HTTP `422` on abuse | **Implemented · Locally verified · Requires active AI provider in prod** | Rolling PostgreSQL window, cursor pagination (`before`/`after`), blocklist `422` + fail-closed `503` when moderation provider is down/disabled |
| **M6** | AI commentary, stored-data-grounded Ask the Match, unsupported refusal, validation | **Implemented · Locally verified · Live Azure (`priority` mode — partial-credit trade-off)** | High-impact deliveries (~35%) go to Azure `gpt-oss-120b`; routine deliveries use an AI-authored reusable template library (`563` templates, honestly labeled `deterministic`/`priority_template`) |
| **M7** | Responsive UI, loading/empty/error states, keyboard & screen-reader support | **Implemented · Locally verified · Partial physical-device audit** | Broadcast desktop/mobile UI, dark mode, ARIA landmarks, skip links, focus management; NVDA/VoiceOver & physical phone passes still pending |
| **G1** | Redis-backed multi-instance WebSocket architecture | **Implemented · Locally verified · Not enabled in current Mode B prod** | `EVENT_BUS=redis` verified locally with 2× backends + Redis 8 + Caddy failover (`9.78s`); production currently runs single-instance Mode B (`EVENT_BUS=local`) |
| **G2** | AI innings summary with three highlights | **Implemented · Locally verified · Live Azure enabled** | `innings_summaries` table, 3 grounded highlights, deterministic EN/HI/Hinglish fallback when budget/provider unavailable |
| **Bonus** | Wicket Web Push notifications | **Implemented · Locally verified · Requires additional configuration & browser permissions** | `push_subscriptions` + SSRF-allowlisted `pywebpush` sender; disabled by default unless VAPID keys are configured (`PUSH_ENABLED=true`) |
| **Bonus** | Offline PWA scorecard | **Implemented · Locally verified · Not yet independently verified on physical iOS/Android** | Installable manifest + static-only service worker (`apiCount: 0`), saves public match snapshot only; offline disables predictions |
| **Bonus** | Voice Ask the Match | **Implemented · Mocked in E2E · Requires browser permissions & physical-device testing** | Browser-native `SpeechRecognition` input (review before submit) + `speechSynthesis` playback; no server audio storage |

> **Honesty notes:** Production uses a **hybrid `priority` commentary mode** (not separate live LLM calls for every routine ball) as a deliberate cost, latency, and availability trade-off; routine lines come from a reusable AI-authored template library labeled `deterministic`/`priority_template`, while high-impact deliveries invoke Azure `gpt-oss-120b`. The `50`-client Mode B and `500`-client Mode C benchmarks were executed **locally** in Docker Desktop — live Azure 50-client load testing and `100,000`-user capacity have **not** been tested.

---

## Quick Start

### Prerequisites

- **Docker Desktop** (Windows/macOS) or **Docker Engine** with Compose v2 (Linux)
- Optional for running tests/builds directly on host: [`uv`](https://docs.astral.sh/uv/) + **Python 3.14**, **Node.js 24** (`>=22.12.0` required)

### Windows (PowerShell)

```powershell
git clone https://github.com/VRCHAMPION/krikbuzz.git
cd krikbuzz
Copy-Item .env.example .env

# Edit .env and set a strong local POSTGRES_PASSWORD (and optional JWT_SECRET).
# Never commit .env.
docker compose up --build
```

### Linux / macOS (Bash)

```bash
git clone https://github.com/VRCHAMPION/krikbuzz.git
cd krikbuzz
cp .env.example .env

# Set POSTGRES_PASSWORD (e.g. openssl rand -hex 24) and JWT_SECRET (openssl rand -base64 48)
docker compose up --build
```

### Local Service URLs

| Service | URL | Purpose |
| --- | --- | --- |
| Frontend (Vite) | `http://localhost:5173` | Live match centre (proxies `/api` and `/ws` to backend) |
| Status diagnostics | `http://localhost:5173/status` | Live health, readiness, and simulator status |
| Backend health | `http://localhost:8000/api/health` | Exact contract: `{"status":"ok"}` |
| Backend readiness | `http://localhost:8000/api/ready` | `{"ready":true}` (`503` when DB/Redis unavailable) |
| OpenAPI docs (dev) | `http://localhost:8000/api/docs` | Disabled automatically when `APP_ENV=production` |
| PostgreSQL 18 | `127.0.0.1:5433` | Loopback-only local database |

### Common Commands

```bash
# Run migrations manually (compose also runs the `migrate` service automatically)
docker compose exec backend alembic upgrade head

# Stop containers while preserving database data
docker compose down

# Optional: start distributed Redis mode (G1)
EVENT_BUS=redis docker compose --profile redis up --build
```

### Running Host Processes (Without App Containers)

```powershell
docker compose up -d postgres

# Terminal 1 — Backend
cd backend
uv sync --frozen
$env:DATABASE_URL = "postgresql+asyncpg://krikbuzz:<your-password>@127.0.0.1:5433/krikbuzz"
uv run alembic upgrade head
uv run uvicorn --factory krikbuzz.main:create_app --app-dir src --reload

# Terminal 2 — Frontend
cd frontend
npm ci
npm run dev
```

*(Behind TLS-inspecting corporate/campus proxies, pass `uv sync --system-certs` and `$env:NODE_OPTIONS = "--use-system-ca"`.)*

### Troubleshooting

- **`POSTGRES_PASSWORD` missing error:** Set a non-empty `POSTGRES_PASSWORD` in `.env`. Note changing it later does not rotate an already-initialized PostgreSQL volume password.
- **`503 MODERATION_UNAVAILABLE` on chat locally:** Expected when `AI_PROVIDER=disabled` (fail-closed moderation). Configure `azure_openai` or `openai_compatible` in `.env` to enable live AI moderation.
- **Port `5433` already in use:** Change `POSTGRES_HOST_PORT` in `.env` and match it in `DATABASE_URL` / `TEST_DATABASE_URL`.

---

## Test Logins and Judge Access

No hardcoded passwords, shared admin credentials, or seeded accounts are committed to this repository.

- **Works without signing in:** Live match centre, full scorecards, Manhattan/worm charts, ball-by-ball commentary, Catch Me Up, match recaps, public leaderboard, read-only fan chat history, Ask the Match, and share cards.
- **Judge 2-minute demo path (no shared credentials needed):**
  1. Open [https://krikbuzz.krrishbhanushali.tech](https://krikbuzz.krrishbhanushali.tech) — browse the live scoreboard, Scorecard, Commentary, Stats, Leaderboard, Ask the Match, and Match Recap immediately with zero sign-in.
  2. Click **Sign in** → **Create account** with any throwaway email (8–128 char password) to unlock **Predictions** (submit during an open over, watch automatic `10/3/0` settlement) and **Fan Chat** (`5 msgs / 10s`, AI moderation `422` on abuse).
  3. Open **Alerts** to test in-app wicket alerts, quiet mode, and offline scorecard saving/removal (disable network & reload to confirm cached public scorecard).
- **Creating a local administrator (CLI only — never via public signup):**
  ```bash
  docker compose exec backend python -m krikbuzz.cli create-admin --email admin@example.com --name "Local Admin"
  ```
  The CLI prompts interactively for the password (hidden input) and assigns role `admin` directly in PostgreSQL.

*(Note: Pre-provisioned reusable judge login credentials are not stored in the repository to prevent credential exposure.)*

---

## Technology Stack

| Layer | Technologies & Versions | Purpose |
| --- | --- | --- |
| **Backend** | Python `3.14`, FastAPI `0.168`, Uvicorn `0.58`, Pydantic Settings `2.10+`, HTTPX `0.29` | Async REST/WebSocket API, strict validation, bounded LLM HTTP client |
| **Persistence** | PostgreSQL `18`, SQLAlchemy `2.1` (async), `asyncpg` `0.32`, Alembic `1.20` | Authoritative match state, row locks, 17 tables, 9 migrations |
| **Realtime / Scale** | Native WebSockets, Redis `8` (optional `redis` client `8.x`) | Single-instance `LocalBus` + optional cross-instance Pub/Sub doorbell |
| **Auth & Push** | `argon2-cffi` `25.1+`, `pyjwt` `2.15+`, `pywebpush` `2.5+` | Password hashing, HS256 Bearer JWTs, optional SSRF-guarded Web Push |
| **Frontend** | React `19.3`, TypeScript `~6.0` (strict), Vite `8.4`, Tailwind CSS `4.3`, React Router `8.5`, TanStack Query `5.108`, Recharts `3.11`, Lucide icons, Fontsource Inter / Plus Jakarta Sans / Barlow Condensed | Responsive broadcast UI, monotonic WS reducer, lazy charts, PWA shell |
| **AI Runtime** | Azure AI Foundry, `gpt-oss-120b` (`GlobalStandard`), optional OpenAI-compatible endpoints | Priority commentary, chat moderation, Ask intent extraction, summaries |
| **Infrastructure** | Docker Compose (Modes A/B/C), Caddy `2`, Azure Linux VM & PostgreSQL Flexible Server (`Standard_B2ats_v2`, Korea Central) | Automatic HTTPS (HTTP/2 + HTTP/3), static serving, TLS `verify-full` |
| **Tooling** | `uv`, Ruff, mypy (strict), pytest, Hypothesis, ESLint, Prettier, Vitest, Testing Library, GitHub Actions (incl. Gitleaks) | Automated linting, typing, testing, Compose checks, secret scanning |

---

## AI Implementation

Full pipeline diagrams and edge-case rules: [`docs/ai-architecture.md`](docs/ai-architecture.md).

- **Ball-by-ball commentary (`app/commentary/worker.py`, `domain/commentary/`):**
  - Every committed ball immediately gets a pending `ball_commentary` row without blocking the live delivery transaction.
  - The client renders immediate factual text (`factualCommentary.ts`, tagged `Live facts`/`Match data`) until async commentary arrives.
  - **`priority` mode (active production default)** publishes routine balls AND non-wicket/non-terminal unusual extras (`leg_bye`, `bye`, `no_ball`, multi-run `wide`) immediately using an AI-authored reusable library of **563 grounded templates** (`domain/commentary/templates.py`, selected via cross-process `blake2b` coprime permutations and honestly tagged `provider="deterministic"`, `model="priority_template"`). High-impact bat deliveries and key events (wickets, bat 4s/6s, 50/100 milestones, legal end-of-over, live close chases, innings/match end) are micro-batched to the LLM with explicit `bat`/`bowl` keys (`{s,c}` response schema). **`all` mode** sends every delivery through micro-batched LLM generation.
  - Grounding validator (`grounding.py`) enforces length, plain text, wicket/dismissal accuracy, semantic batter/bowler role checks (`reversed_player_role`), strict extra-type presence and zero batter credit on `wide`/`bye`/`leg_bye`/pure `no_ball`, boundary/run counts, allowed numbers (including `Wd`/`Nb` delivery labels and verbatim authoritative match `result.text`), active roster players, and context-aware forbidden-phrase checks.
  - Rejected or malformed responses (`LLMMalformedResponse`) retry at most once (immediate fallback on `content_filter`) before writing claim-token-fenced deterministic fallback text (`validation_fallback`).
- **Chat moderation (`app/chat/moderation.py`):** High-precision reject-only blocklist fast path + JSON-delimited LLM verdict (`HTTP 422` on abuse). Provider outages fail closed (`HTTP 503 MODERATION_UNAVAILABLE`).
- **Ask the Match (`app/ask/service.py`, `domain/ask/`):** Opens a single `REPEATABLE READ` `MatchSnapshot`, classifies into **35 allowlisted intents** (LLM when enabled, deterministic English/Hindi/Hinglish parser otherwise), computes exact facts in pure Python with `evidenceSeqs` and `asOfSeq`, and refuses future predictions, external cricket facts, unknown players, earlier cycles, and prompt-injection attempts. Optional LLM phrasing (`AI_ASK_PHRASE_ENABLED`) is validated numerically before display.
- **Innings & match summaries (`app/intelligence/`):** Persists grounded recaps with three highlights in `innings_summaries`, falling back cleanly to deterministic EN/HI/Hinglish templates.
- **Budget & cost controls (`app/ai/budget.py`, `infra/db/ai_usage.py`):** Atomic PostgreSQL reservations (`ai_budget_state` + `ai_usage_daily`), exact `Decimal` cost accounting (handling inclusive `cached_tokens` and `reasoning_tokens` without double-counting, plus optional exclusive mode), optional daily interactive reserve (`AI_DAILY_INTERACTIVE_RESERVE_USD`) and background cap (`AI_DAILY_BACKGROUND_BUDGET_USD`) protecting `moderation`/`ask` from background `commentary`/`summary` spend, circuit breakers, bounded concurrency semaphores, and graceful deterministic fallback on exhaustion.
- **Cached & persisted responses:** Commentary and summaries persist in PostgreSQL; Ask uses bounded in-memory LRU+TTL caches for intents and answers keyed by `(cycle, normalized_question)`.
- **Future AI improvements:** Larger micro-batches / longer wait windows to raise batch density, semantic multi-turn follow-ups, and automated live-provider eval suites.

---

## AI Usage Log

### Development-Time AI Tools

| Tool | Purpose | Engineering Tasks Assisted | Verification Performed | Human Review / Responsibility |
| --- | --- | --- | --- | --- |
| **Kiro** | Spec & design workspace | Requirements analysis and architecture planning documents | Reviewed specs against actual codebase and official API contract | Final scope decisions, priorities, and technical trade-offs owned by developer |
| **Antigravity** | Coding & audit assistant | Implementation assistance, debugging, regression test authoring, deployment troubleshooting, security/hygiene audits, and documentation drafting | All changes validated via `pytest` (822 tests), `vitest` (124 tests), `ruff`, `mypy`, `eslint`, `tsc`, `vite build`, Docker build, Compose config, and `git diff` review | Developer reviewed diffs, approved commits/deployments, handled manual disclosures and walkthrough preparation |
| **ChatGPT** | Engineering Q&A & review | Code review discussions, debugging hypotheses, architecture explanations, and technical documentation editing | Cross-checked suggestions directly against source code, PostgreSQL behavior, and automated test output | Developer retains full ownership and understanding of every shipped component |

*(No raw prompt transcripts, private chat logs, or unverified model version claims are included.)*

### Runtime AI Usage

| Runtime Service | Model / Deployment | Features Powered | Guardrails & Controls |
| --- | --- | --- | --- |
| **Azure AI Foundry** | `gpt-oss-120b` (`GlobalStandard`) | Priority ball commentary, chat moderation, Ask intent classification, innings/match summaries | Strict JSON schemas, numeric/entity grounding validation, fail-closed chat `503`, `Decimal` durable budget guard (`ai_budget_state` + `ai_usage_daily`), automatic deterministic fallback on commentary/Ask/summaries |

---

## Testing

### Verified Release Baseline (`d6dd8a2` + uncommitted V6 candidate)

| Suite | Environment | Verified Result |
| --- | --- | --- |
| **Backend (`pytest`)** | Isolated `postgres:18-alpine` + `redis:8-alpine`, `REQUIRE_DB=1` | **`842 passed · 0 failed · 0 skipped`** (`193.97s`) |
| **Frontend (`vitest run --maxWorkers=1`)** | Standalone jsdom | **`128 passed · 0 failed · 0 skipped`** (`19` files, `47.18s`) |
| **Combined automated suite** | — | **`970 passed · 0 failed · 0 skipped`** |
| **Ask deterministic eval** | `tests/ai/ask_fix_v3_eval.json` *(included inside the 842 backend tests — not double-counted)* | **`105/105` passed** (`intentAccuracy: 1.0`, `correctRefusalRate: 1.0`, `0` unsupported accepted) |
| **Hybrid commentary audit** | 563 templates + 1,000 simulated matches (`234,359` deliveries) | **`0` validation failures**, **`0` attribution errors**, **`0` unresolved placeholders** (`34.5%` priority share) |
| **Cricket engine offline verification** | Pure Python, `--matches 10000 --seed 2026` *(prior verified baseline)* | **`10,000/10,000` completed**, **`2,336,650` deliveries**, **`0` failed**, **`0` invalid states** (`393.0s`) |
| **Static checks & builds** | Local host + Chromium/`axe-core` | `ruff check`/`format` (`191` files), `mypy` (`126` source files), `eslint`, `prettier`, `tsc --noEmit`, `vite build` (`503ms`), Chromium `axe-core` (`0` violations on Overview/Stats), `0 px` overflow (`320`–`1440 px` and `200%` text resize) — **all exit `0`** |

*(Live production endpoints are checked separately via passive HTTP probes — `/api/health`, `/api/ready`, `/api/freshness`, and TLS/security headers — without running load tests or mutating production data.)*

### Reproducing Locally

```powershell
# Backend (uses dedicated *_test database; refuses non-*_test DBs)
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy
$env:REQUIRE_DB = "1"
$env:TEST_DATABASE_URL = "postgresql+asyncpg://krikbuzz:<your-password>@127.0.0.1:5433/krikbuzz_test"
uv run pytest -ra -q
# Optional: set $env:REDIS_TEST_URL = "redis://127.0.0.1:6379/0" to include Redis tests

# Offline cricket invariant simulation (10,000 matches)
$env:PYTHONPATH = "src"
uv run python -m krikbuzz.domain.cricket.verify --matches 10000 --seed 2026 --json

# Frontend
cd frontend
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
```

---

## Performance and Scalability

- **Continuous delivery cadence:** One simulated delivery every `2.8 s` (`SIMULATOR_INTERVAL_MS=2800`) → `~30,857` deliveries/day.
- **Hub fan-out & backpressure:** Each WebSocket subscriber has a bounded queue (`put_nowait`, zero head-of-line blocking); slow consumers close cleanly (`4408`) and recover with `since`. Serialized frames are shared across subscribers (`--ws-per-message-deflate false`).
- **Durability & recovery:** PostgreSQL `simulator_leases` enforces single-writer epoch fencing; `outbox_events` publishes post-commit control frames reliably; `LocalBus` handles single-instance fan-out and `RedisBus` adds cross-instance Pub/Sub for Mode A/C.
- **Database pools:** Mode B uses `DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=5` (max `8` runtime connections); Alembic uses `NullPool`.
- **Verified local Docker Desktop benchmarks (NOT live Azure load tests):**
  - Mode B (1 GiB profile, `50` WS clients, `185.9s`): `3,200/3,200` deliveries (`0` gaps/dups/OOO, `10` reconnects), p50 `14.6 ms` / p99 `113.5 ms`, peak `123.02 MiB` combined app memory.
  - Mode C (2× backend + Redis 8 + Caddy): up to **`500` WS clients locally** (`6,000/6,000` deliveries, p99 `227.4 ms`, `8` PG conns); leader failover `9.78s` with `0` gaps.
- **100,000 concurrent fans:** **Not tested and not supported on the single 1 GiB VM.** Scaling to 100k requires horizontal WebSocket edge nodes, sharded Pub/Sub (or Kafka/NATS), CDN snapshot caching, read replicas, PgBouncer, and dedicated egress capacity. See [`docs/performance.md`](docs/performance.md).

---

## Deployment

Current production runs **Mode B** (`compose.prod.extdb.yaml`):

- **Region & VM:** Azure **Korea Central** · `Standard_B2ats_v2` Linux VM (2 vCPU, 1 GiB RAM, Ubuntu 24.04 LTS, Standard SSD LRS OS disk, static public IPv4)
- **Database:** Azure Database for PostgreSQL Flexible Server (`Standard_B2ats_v2`, 2 vCores, 32 GiB storage, **PostgreSQL 18**, enforced TLS `verify-full`)
- **Edge & HTTPS:** Caddy 2 serving static SPA + reverse-proxying `/api/*` and `/ws` with automatic Let's Encrypt HTTPS (HTTP/2 + HTTP/3) on `https://krikbuzz.krrishbhanushali.tech`
- **Event Bus & AI:** Single-instance `EVENT_BUS=local` + Azure AI Foundry `gpt-oss-120b` (`GlobalStandard`, `priority` commentary mode, durable budget cap)
- **Operations:** `./deploy/backup.sh` and `./deploy/restore.sh` (automatically pass `PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt` for `verify-full`/`verify-ca` inside `postgres:18-alpine`), `./deploy/rollback.sh`, and `./deploy/verify.sh`.

Runbooks: [`deploy/README.md`](deploy/README.md) · [`docs/deployment-azure.md`](docs/deployment-azure.md). *(IPs, credentials, subscription details, and billing records are intentionally excluded.)*

---

## Security

Defensive controls implemented (not a guarantee of zero vulnerabilities):

- **Authentication & RBAC:** Argon2id password hashing (OWASP minimum profile + bounded threadpool + unknown-email decoy verification), HS256-only JWTs requiring ≥32-byte `JWT_SECRET` in production, DB-enforced `fan`/`admin` roles.
- **Input & rate limits:** Strict Pydantic validation, ASGI `BodySizeLimitMiddleware` (`16 KB` general, `4 KB` `/ask`), PostgreSQL-backed rate limits (`5 / 10s` rolling chat window, login/signup caps, Ask limits).
- **WebSocket & proxy hardening:** Pre-upgrade `/ws` Origin validation (HTTP `403 Forbidden` for disallowed browser origins; browsers surface close `1006`, zero frames sent; missing `Origin` allowed for CLI/load clients), `TRUSTED_PROXIES` scoping for `X-Forwarded-For`, strict CSP / HSTS / `X-Frame-Options: DENY` / `nosniff` / `Permissions-Policy`.
- **AI & push safety:** Fail-closed chat moderation (`503`), JSON-delimited prompt-injection containment, SSRF-allowlisted Web Push endpoints (blocking raw IPs and private/metadata DNS targets).
- **Database, secrets & containers:** `verify-full` PostgreSQL TLS in external modes, `SecretStr` + log redaction, `.gitignore`/`.dockerignore` protecting `.env*` and `*.tar*`, non-root `uid 10001` read-only containers with `cap_drop: [ALL]` and `no-new-privileges`, Gitleaks configured in GitHub Actions.

Full details and scanner disclosures: [`docs/security.md`](docs/security.md).

---

## Known Limitations

- **Simulated feed:** No real-world cricket API is connected; all matches use fictional teams and deterministic randomness.
- **Current Mode B budget & single-instance scope:** Single backend runs `EVENT_BUS=local` (no Redis in prod; Redis Mode C is **locally verified only**). Under the conservative daily AI cap (`\$1.00/day` total, optional `\$0.80` background / `\$0.20` interactive reserve), `priority` commentary may transition cleanly to deterministic `budget_fallback` lines late in the UTC day rather than overspending.
- **Ask the Match language scope:** Common English, Hindi (Devanagari), and Hinglish questions are normalized deterministically into allowlisted intents (with deterministic fallback recovery for `last over` and Hinglish paraphrases); rendered answers use English grounded templates without paid translation APIs.
- **Background Web Push:** Disabled in production by default (`PUSH_ENABLED=false`, no VAPID keys configured). In-app wicket alerts, quiet mode, SSRF endpoint allowlisting, and ownership checks are active; OS background push requires configuring VAPID keys and HTTPS browser permissions.
- **Historical pre-fix commentary:** Archived cycle `127` retains three pre-V5 persisted swapped-role commentary lines (`29876`, `30005`, `30007`) and Match `128` `seq 30043` (`leg_bye=4`) was generated before V6 extras guards; production DB rows are not retroactively mutated.
- **Unbounded `/balls?since=0` history:** Preserved for contract compatibility when `limit` is omitted (opt-in `?limit=1..100000` is supported); live clients always use snapshot + `/ws?since=latestSeq`.
- **Unverified physical devices & local security binaries:** Real iOS/Android PWA installation, OS Web Push delivery, microphone STT, NVDA/VoiceOver pass, and local `bandit`/`pip-audit`/`trivy`/`gitleaks` CLIs were not executed on this workstation (Gitleaks runs in CI).
- **Historical `localStorage` JWT trade-off (`ADR-011`):** Matches the required `Authorization: Bearer` API contract; mitigated via strict CSP and React plain-text escaping.

---

## Future Improvements

- **Horizontal WebSocket edge scaling:** Multi-node gateway fleet behind L4/L7 load balancer, sharded Pub/Sub, CDN-cached snapshots, and read replicas.
- **AI batch efficiency:** Higher micro-batch sizes/wait windows and expanded multilingual evaluation sets to keep AI commentary active longer within low daily caps.
- **Observability:** OpenTelemetry traces, Prometheus metrics, and automated uptime/budget alerting dashboards.
- **Device & accessibility testing:** Physical iOS/Android PWA, Web Push, microphone STT, and full screen-reader verification.
- **Higher availability:** Multi-instance Mode C with managed Redis and automated regional failover drills.
- **Richer analytics:** Win-probability modeling, matchup histories, and partnership phase comparisons.

---

## Documentation Index

- **[ARCHITECTURE.md](ARCHITECTURE.md)** — Full system architecture, data model, 10 Mermaid diagrams, trade-offs, and core design Q&As
- **[docs/architecture.md](docs/architecture.md)** — Detailed modular-monolith diagrams and ADR summary
- **[docs/database.md](docs/database.md)** — 17-table schema, ER diagram, migrations (`0001`–`0009`), and constraints
- **[docs/ai-architecture.md](docs/ai-architecture.md)** — Grounding, moderation, Ask, commentary, and budget guard deep dive
- **[docs/api.md](docs/api.md)** — Complete REST & WebSocket `/ws` contract reference
- **[docs/performance.md](docs/performance.md)** — Local benchmarks, capacity arithmetic, and 100k scaling path
- **[docs/security.md](docs/security.md)** — Security controls, CI workflow, and scanner disclosures
- **[docs/deployment-azure.md](docs/deployment-azure.md)** — Production Mode B Azure topology and TLS runbook
- **[docs/requirements-traceability.md](docs/requirements-traceability.md)** — Requirement-by-requirement traceability matrix
- **[deploy/README.md](deploy/README.md)** — Modes A/B/C Compose operations, backup/restore, rollback
- Operational guides: [`deploy/LOW_MEMORY.md`](deploy/LOW_MEMORY.md) · [`deploy/SCALING_AND_RELIABILITY.md`](deploy/SCALING_AND_RELIABILITY.md) · [`deploy/AI_OPERATIONS.md`](deploy/AI_OPERATIONS.md) · [`deploy/MATCH_INTELLIGENCE.md`](deploy/MATCH_INTELLIGENCE.md) · [`deploy/PWA_AND_BROWSER_FEATURES.md`](deploy/PWA_AND_BROWSER_FEATURES.md)
