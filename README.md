# Krikbuzz Live

A real-time T20 cricket match centre built around a continuous, deterministic Python simulation persisted in PostgreSQL 18, streamed over WebSockets with gap-free replay-to-live recovery, and paired with lock-safe over predictions, moderated fan chat, and grounded match Q&A.

> **Important disclosure:** Match data is **simulated** by a seeded T20 cricket engine (fictional teams and players), clearly labeled `SIMULATED` on every screen. It is **not** a live real-world broadcast feed. External AI inference is **disabled by default** (`AI_PROVIDER=disabled`) and tested locally with deterministic mocks; live cloud deployment has not been provisioned yet.

**Contents:** [Preview](#product-preview) · [Problem & Solution](#problem-statement) · [Differentiators](#key-differentiators) · [Features](#main-features) · [Architecture](#architecture-overview) · [AI & Grounding](#ai-and-grounding) · [Quick Start](#quick-start-docker) · [Testing](#testing) · [Performance](#performance-and-scalability) · [Security](#security) · [Deployment](#deployment) · [Limitations](#known-limitations) · [Docs](#further-documentation)

---

## Product Preview

![Krikbuzz Live desktop match centre showing a live simulated T20 scoreboard, batter/bowler figures, over timeline, immediate factual commentary, Match Recap, and prediction card](docs/assets/desktop-overview.png)

| Mobile live centre | Dark theme |
| --- | --- |
| <img src="docs/assets/mobile-overview.png" alt="Mobile live match centre at 390px viewport with simulated badge and bottom navigation" width="280" /> | <img src="docs/assets/dark-overview.png" alt="Dark theme desktop live match centre" width="540" /> |

| Interactive analytics | Ask the Match with evidence | Catch Me Up | Generated share card |
| --- | --- | --- | --- |
| <img src="docs/assets/analytics.png" alt="Manhattan chart, worm chart, scoring breakdown, and phase freshness indicator" width="260" /> | <img src="docs/assets/ask-evidence.png" alt="Ask the Match displaying top scorer answer backed by exact delivery evidence" width="260" /> | <img src="docs/assets/catch-up.png" alt="Catch Me Up dialog showing exact from/to over range and recorded vs legal delivery counts" width="260" /> | <img src="docs/assets/share-card-square.png" alt="Generated 1:1 PNG share card with custom franchise crests and match statistics" width="220" /> |

---

## Problem Statement

Real-time sports applications frequently fail in three places: dropping or duplicating events across reconnects, letting concurrent prediction submissions race past over boundaries or double-score, and allowing language models to fabricate match statistics.

## Proposed Solution

Krikbuzz Live separates **authoritative match truth** from **presentation and language**:

- A pure-Python T20 engine generates deterministic seeded deliveries (verified across 1,000 full matches / 234,359 balls with zero invalid states).
- PostgreSQL 18 owns all durable state and allocates gap-free public sequence numbers (`seq`) under row locks (`SELECT ... FOR UPDATE`).
- WebSockets perform register-before-read replay-to-live handover so disconnected fans recover every missed delivery without duplicates or gaps.
- Language models never compute cricket numbers; pure Python computes all facts from a single `REPEATABLE READ` snapshot and guards optional phrasing with numeric validation.

## Key Differentiators

- **Monotonic replay recovery:** Clients accept deliveries strictly when `seq === lastApplied + 1` and merge HTTP snapshots monotonically on `(cycle, latestSeq)`.
- **Immediate factual commentary:** Every committed ball immediately shows verified factual delivery text (`Live facts` / `Match data` pill) until optional async commentary arrives — never blank `"pending..."` stalls.
- **Evidence-backed Ask the Match:** 35 allowlisted intents across English, Hindi, and Hinglish returning `asOfSeq` and expandable supporting evidence, plus honest refusals for unsupported questions.
- **Exact Catch Me Up deltas:** Block-by-block summaries distinguishing exact ball range (`From X.Y to A.B ov`), recorded deliveries, and legal deliveries.
- **Offline-safe predictions:** When offline or reconnecting, predictions pause automatically (no speculative local queueing) while the static PWA shell displays the last saved public score.
- **Low-memory production footprint:** Mode B (single backend + Caddy + external PostgreSQL, no Redis) peaked at `123.02 MiB` combined container memory during a 50-client local benchmark.

## Main Features

| Area | What is implemented | Works with `AI_PROVIDER=disabled`? |
| --- | --- | --- |
| **Live simulated T20** | 4 fictional teams, automatic looping matches, legal/illegal balls, free hits, wickets, bowling caps, chase/tie/all-out results | Yes |
| **Realtime feed & replay** | `WS /ws?matchId=demo&since=N`, heartbeats, gap detection, `match_transition`, HTTP streamed history | Yes |
| **Scorecards & analytics** | Full batting/bowling cards, FoW, extras, Manhattan & worm charts, scoring breakdown, explicit lag cutoffs | Yes |
| **Predictions & rankings** | `0-5` / `6-10` / `11+` over picks (`10`/`3`/`0` pts), `FOR SHARE` vs `FOR UPDATE` locking, idempotent settlement, Current & All-Time shared-rank leaderboards | Yes |
| **Moderated fan chat** | Bearer-auth posting, rolling `5 msgs / 10s` rate limit, cursor-based history (`before=id` / `after=cursor`), fail-closed moderation | Rejects abusive blocklist (`422`); returns **`503 MODERATION_UNAVAILABLE`** otherwise (fail closed) |
| **Ball-by-ball commentary** | Leader-only micro-batched worker (`ball_commentary`), grounding validator, immediate factual fallback | Yes (uses verified factual/template lines, never mislabeled as AI) |
| **Ask the Match** | `POST /api/matches/{id}/ask`, 35 allowlisted intents, EN/HI/Hinglish parser, refusals & prompt-injection guard | Yes (deterministic parser + exact stats) |
| **Match intelligence** | Innings & match summaries, highlights, turning points, Catch Me Up, archived cycle views | Yes (deterministic templates) |
| **PWA, voice & sharing** | Installable manifest, static-only service worker, Web Speech STT/TTS, `1200×630` & `1080×1080` Canvas share cards, optional Web Push | Yes (push requires VAPID keys) |
| **Auth & admin** | Argon2id signup/login, HS256 JWT, DB-checked `fan`/`admin` roles, CLI admin creation, `/status` diagnostics | Yes |

## Architecture Overview

See [`docs/architecture.md`](docs/architecture.md) for all 10 Mermaid architecture, sequence, and deployment diagrams.

```mermaid
flowchart LR
  Browser["React 19 PWA"] -- "HTTPS / WSS" --> Caddy["Caddy 2"]
  Caddy --> API["FastAPI (modular monolith)"]
  API --> Domain["Pure Python Engines\n(cricket, ask, intel, predictions)"]
  API --> PG[("PostgreSQL 18\n(17 tables)")]
  API -. "Optional Mode A/C" .-> Redis[("Redis 8 Pub/Sub")]
  API -. "Optional" .-> LLM["Azure OpenAI /\nOpenAI-compatible LLM"]
```

## AI and Grounding

Detailed pipeline, examples, refusal behavior, and risks: [`docs/ai-architecture.md`](docs/ai-architecture.md).

- **Not trained / no vector RAG:** Uses structured JSON intent classification + pure-Python calculation + numeric grounding validation.
- **Fail-closed chat moderation:** Provider outages return `503` without approving unmoderated chat or disrupting the live feed.
- **Budget guard:** Durable `ai_budget_state` and `ai_usage_daily` tables enforce USD caps and track token/cost usage across restarts.

## Technology Stack

| Layer | Technologies |
| --- | --- |
| Backend | Python 3.14, FastAPI, Pydantic Settings, SQLAlchemy 2 (async) + `asyncpg`, Alembic (`0009_push_subscriptions`), Argon2id, PyJWT, structured JSON logging |
| Data | PostgreSQL 18 (source of truth), Redis 8 (optional Pub/Sub doorbell only) |
| Frontend | React 19, TypeScript (strict), Vite 8, Tailwind CSS 4, React Router, TanStack Query, Recharts (lazy-loaded) |
| Edge & Ops | Caddy 2, Docker Compose (Modes A/B/C), GitHub Actions (`ci.yml`, manual `images.yml`) |
| Quality | Ruff, mypy (strict), pytest + pytest-asyncio, ESLint, Prettier, Vitest + Testing Library, Playwright E2E |

## Quick Start (Docker)

### Prerequisites

- Docker Desktop / Docker Engine with Compose v2
- Optional (for host tests): [`uv`](https://docs.astral.sh/uv/) + Python 3.14, Node.js 24 (22.12+ min)

### 1. Clone and configure

**PowerShell (Windows):**

```powershell
git clone https://github.com/VRCHAMPION/krikbuzz.git krikbuzz-live
cd krikbuzz-live
Copy-Item .env.example .env
# Edit .env and set POSTGRES_PASSWORD (and optional JWT_SECRET). Never commit .env.
docker compose up --build
```

**Bash (Linux / macOS):**

```bash
git clone https://github.com/VRCHAMPION/krikbuzz.git krikbuzz-live
cd krikbuzz-live
cp .env.example .env
# Set POSTGRES_PASSWORD (e.g. openssl rand -hex 24) and JWT_SECRET (openssl rand -base64 48)
docker compose up --build
```

| Service | Local URL | Notes |
| --- | --- | --- |
| Web app | `http://localhost:5173` | Live match centre (Vite proxies `/api` and `/ws`) |
| Diagnostics | `http://localhost:5173/status` | Health, readiness, simulator status |
| Health / Ready | `http://localhost:8000/api/health`, `/api/ready` | `200` when PostgreSQL is reachable |
| OpenAPI (dev) | `http://localhost:8000/api/docs` | Disabled when `APP_ENV=production` |
| PostgreSQL | `127.0.0.1:5433` | Loopback only |

Stop with `docker compose down` (omit `-v` to keep database data). For optional distributed Redis mode:

```powershell
$env:EVENT_BUS = "redis"
docker compose --profile redis up --build
```

Create an administrator (CLI only, never via public signup):

```powershell
docker compose exec backend python -m krikbuzz.cli create-admin --email admin@example.com --name "Local Admin"
```

## Configuration

Copy `.env.example` (development) or `.env.production.example` (production). Key groups:

- **Database:** `POSTGRES_PASSWORD`, `DATABASE_URL`, `TEST_DATABASE_URL`, `DB_SSL_MODE` (`verify-full` default in external modes).
- **Security:** `JWT_SECRET` (≥ 32 bytes; required in production), `CORS_ALLOWED_ORIGINS`, `TRUSTED_PROXIES`.
- **Simulation:** `SIMULATOR_ENABLED`, `SIMULATOR_INTERVAL_MS` (default `2800`), `EVENT_BUS` (`local` or `redis`).
- **AI (optional):** `AI_PROVIDER` (`disabled` | `openai_compatible` | `azure_openai`), `AZURE_OPENAI_*` / `AI_*`, `AI_BUDGET_ENABLED`, `AI_TOTAL_BUDGET_USD`, `AI_DAILY_BUDGET_USD`. Never place AI keys in frontend variables.
- **Push (optional):** `PUSH_ENABLED`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`.

## Running Locally (Without App Containers)

```powershell
docker compose up -d postgres

# Terminal 1 — Backend
cd backend
uv sync
$env:DATABASE_URL = "postgresql+asyncpg://krikbuzz:<your-password>@127.0.0.1:5433/krikbuzz"
uv run alembic upgrade head
uv run uvicorn --factory krikbuzz.main:create_app --app-dir src --reload

# Terminal 2 — Frontend
cd frontend
npm ci
npm run dev
```

*(Behind TLS-inspecting proxies, use `uv sync --system-certs` and `$env:NODE_OPTIONS = "--use-system-ca"`.)*

## Testing

```powershell
# Backend (uses dedicated *_test database; refuses non-*_test DBs)
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy
$env:REQUIRE_DB = "1"
uv run pytest -v -rs
# Set $env:REDIS_TEST_URL to also run the 8 Redis integration tests

# Cricket engine offline invariant verification (1,000 matches)
$env:PYTHONPATH = "src"
uv run python -m krikbuzz.domain.cricket.verify --matches 1000 --seed 2026

# Frontend
cd frontend
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
```

## Performance and Scalability

All measurements below are **local Docker Desktop** results (not measured Azure cloud performance):

- **Cricket engine:** `1,000/1,000` matches (`234,359` deliveries), `0` failed, `0` invalid states (`44.9s`).
- **Mode B (1 GiB profile, `backend 480m` + `caddy 96m`):** `50` WS clients, `185.9s`, `3,200/3,200` deliveries (`0` gaps/dups/OOO, `10` reconnects), p50 `14.6 ms` / p99 `113.5 ms`, peak **`123.02 MiB`** combined, max `4` PG connections, `0` restarts/OOM.
- **Mode C (2× backend + Redis 8):** Up to `500` WS clients locally (`6,000/6,000` deliveries, p99 `227.4 ms`, `8` PG connections); Caddy leader failover `9.78s` with `0` gaps.
- **100,000 concurrent fans:** **Not tested.** See [`docs/performance.md`](docs/performance.md) for capacity math and required horizontal architecture changes.

## Security

Argon2id hashing, HS256 JWT validation, DB-enforced roles, ASGI body-size caps, PostgreSQL rate counters, strict `/ws` Origin checks, SSRF-guarded Web Push validation, `verify-full` DB TLS in external modes, non-root read-only containers, and `0` production vulnerabilities in `npm audit --omit=dev`. Full summary and missing local scanner disclosures (`bandit`, `pip-audit`, `trivy`, `gitleaks`): [`docs/security.md`](docs/security.md).

## Deployment

Production Docker Compose stacks exist for **Mode A** (`compose.prod.yaml`), **Mode B** (`compose.prod.extdb.yaml`, external PG, no Redis), and **Mode C** (`compose.prod.extdb-scale.yaml`). No cloud deployment is live yet.

- Operational runbook: [`deploy/README.md`](deploy/README.md)
- Azure for Students preparation plan: [`docs/deployment-azure.md`](docs/deployment-azure.md)

## Known Limitations

- Match feed is simulated; no real cricket data feed is connected.
- External LLM provider (`AI_PROVIDER`), managed cloud PostgreSQL TLS, and public HTTPS deployment are not yet provisioned or live-verified.
- Real-device iOS/Android PWA installation, OS Web Push delivery, and microphone `SpeechRecognition` remain untested on physical phones.
- `GET /api/matches/{id}/balls?since=0` streams full history to satisfy the contract and would require egress controls over multi-month retention.
- Local CI status and `bandit`/`pip-audit`/`trivy`/`gitleaks` CLIs were unavailable in this environment (Gitleaks runs in GitHub Actions).
- `localStorage` JWT storage follows the Bearer organizer contract (`ADR-011`).

## Further Documentation

- [Architecture & Diagrams](docs/architecture.md)
- [AI Architecture & Grounding](docs/ai-architecture.md)
- [API & WebSocket Reference](docs/api.md)
- [Database Schema & Migrations](docs/database.md)
- [Performance & Scalability](docs/performance.md)
- [Security Controls & Hygiene](docs/security.md)
- [Requirements Traceability Audit (99 reqs / 535 ACs)](docs/requirements-traceability.md)
- [Azure Deployment Plan](docs/deployment-azure.md)
- [Competition Demo Guide & 600-Char Description](docs/demo-guide.md)
- Operational deep dives: [`deploy/LOW_MEMORY.md`](deploy/LOW_MEMORY.md) · [`deploy/SCALING_AND_RELIABILITY.md`](deploy/SCALING_AND_RELIABILITY.md) · [`deploy/AI_OPERATIONS.md`](deploy/AI_OPERATIONS.md) · [`deploy/MATCH_INTELLIGENCE.md`](deploy/MATCH_INTELLIGENCE.md) · [`deploy/PWA_AND_BROWSER_FEATURES.md`](deploy/PWA_AND_BROWSER_FEATURES.md)
