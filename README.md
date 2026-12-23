# Krikbuzz Live

A mobile-first live cricket match centre: a simulated T20 match that never stops, real-time ball-by-ball updates, predictions, fan chat and grounded AI features. Built for the India AI Open (Full Stack Developer track).

> **Status: foundation and cricket engine.** The repository contains the development environment, a FastAPI backend with health and readiness endpoints, a React shell with a backend status screen, Docker Compose, tests and CI, and a pure, tested cricket domain engine with a seeded T20 simulator. The live simulator service, WebSocket feed, authentication, predictions, chat and AI features are **not implemented yet**. See [Implementation status](#implementation-status).

## Technology

| Area     | Stack                                                                                                    |
| -------- | -------------------------------------------------------------------------------------------------------- |
| Backend  | Python 3.14, FastAPI, Pydantic Settings, SQLAlchemy 2 (async) + asyncpg, Alembic, structured JSON logging |
| Data     | PostgreSQL 18 (source of truth), Redis 8 (optional, distributed mode only)                              |
| Frontend | React 19, TypeScript (strict), Vite, Tailwind CSS 4, React Router, TanStack Query                        |
| Quality  | Ruff, mypy, pytest + pytest-asyncio, ESLint, Prettier, Vitest + Testing Library                          |
| Tooling  | Docker Compose, GitHub Actions                                                                           |

## Prerequisites

- Windows 11 with PowerShell (the commands below also work on Linux and macOS)
- Docker Desktop with Compose v2
- For running tests and tools outside Docker: [uv](https://docs.astral.sh/uv/) (Python 3.14) and Node.js 22.12+ (24 recommended)

## Quick start (Docker)

```powershell
git clone <repository-url> krikbuzz-live
cd krikbuzz-live
docker compose up --build
```

Copy `.env.example` to `.env` and set `POSTGRES_PASSWORD` (required by `compose.yaml`; changing it later does not rotate an already-initialized database volume's password). Set `DATABASE_URL` and `TEST_DATABASE_URL` in `.env` if you run the backend or tests outside Docker.

| Service         | URL                                | Notes                                         |
| --------------- | ---------------------------------- | --------------------------------------------- |
| Web app         | http://localhost:5173              | Shows the real backend health status          |
| API             | http://localhost:8000/api/health   | `{"status":"ok"}`                             |
| Readiness       | http://localhost:8000/api/ready    | 200 when PostgreSQL is reachable, otherwise 503 |
| API docs (dev)  | http://localhost:8000/api/docs     | Disabled when `APP_ENV=production`            |
| PostgreSQL      | 127.0.0.1:5433                     | Bound to localhost only                       |

The browser only talks to the Vite server (port 5173), which proxies `/api` and `/ws` to the backend. PostgreSQL and Redis are never published on public interfaces.

If image builds fail with certificate errors because antivirus or a proxy inspects TLS traffic, put its root certificate (PEM, `.crt`) in `backend/certs/` and `frontend/certs/`. Those files are git-ignored and are only trusted inside locally built images.

Stop with `docker compose down`. Add `-v` to also delete the database volume.

### Distributed mode (optional Redis)

Single-instance development needs no Redis. To run with it:

```powershell
$env:EVENT_BUS = "redis"
docker compose --profile redis up --build
```

## Development without Docker for the app

Run PostgreSQL in Docker and the apps on the host:

```powershell
docker compose up -d postgres

# Backend (http://localhost:8000)
cd backend
uv sync
$env:DATABASE_URL = "postgresql+asyncpg://krikbuzz:<your-password>@127.0.0.1:5433/krikbuzz"
uv run alembic upgrade head
uv run uvicorn --factory krikbuzz.main:create_app --app-dir src --reload

# Frontend (http://localhost:5173), in a second terminal
cd frontend
npm ci
npm run dev
```

If `uv` or `npm` fail with certificate errors behind a corporate proxy, run `uv sync --system-certs` and set `$env:NODE_OPTIONS = "--use-system-ca"` for that session.

## Tests and checks

```powershell
# Backend (PostgreSQL must be running for the database tests; they use a separate krikbuzz_test database)
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest

# Frontend
cd frontend
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
```

Database tests are skipped locally when PostgreSQL is unreachable. Set `$env:REQUIRE_DB = "1"` to make that a failure (CI does this). Tests refuse to touch any database whose name does not end in `_test`.

## Cricket engine

The engine is pure Python with no database, network or clock. Verify the simulator offline (about two minutes for 1,000 matches):

```powershell
cd backend
$env:PYTHONPATH = "src"
uv run python -m krikbuzz.domain.cricket.verify --matches 1000 --seed 2026
```

It plays complete seeded matches, checks every consistency rule after each delivery and prints measured statistics. Supported rules and simplifications are documented at the top of `deliveries.py` and `probabilities.py`.

## Database migrations

```powershell
cd backend
uv run alembic upgrade head      # apply
uv run alembic current           # show the applied revision
uv run alembic revision -m "describe change"
```

Docker Compose runs `alembic upgrade head` automatically before the backend starts.

## Authentication

Accounts are stored in PostgreSQL (migration `0002_users_and_rate_counters`). Passwords are hashed with Argon2id. Access tokens are signed JWTs (HS256) sent as `Authorization: Bearer <token>`.

| Endpoint                | Purpose                                                              |
| ----------------------- | -------------------------------------------------------------------- |
| `POST /api/auth/signup` | `{email, password, name}` returns `201 {token, user}`; always a fan  |
| `POST /api/auth/login`  | `{email, password}` returns `200 {token, user}`                      |
| `GET /api/auth/me`      | Current user as `{user}`; `401` without a valid token               |

Errors use `{"detail", "code"}`: `400 VALIDATION_ERROR`, `401 INVALID_CREDENTIALS | TOKEN_INVALID | TOKEN_EXPIRED | AUTHENTICATION_REQUIRED`, `403 FORBIDDEN | ACCOUNT_DISABLED`, `409 EMAIL_TAKEN`, `429 RATE_LIMITED` (with `Retry-After`).

### Signing key

Create a key and put it in the git-ignored `.env` as `JWT_SECRET` (at least 32 bytes; required when `APP_ENV=production`, where the server refuses to start without it):

```powershell
$b = New-Object byte[] 48; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b)
```

If it is blank in development the backend generates a random key per process, so tokens stop working whenever it restarts.

### Administrator accounts

Administrators cannot sign up through the API. Create one from the command line; the password is typed at a hidden prompt (or piped with `--password-stdin`), never passed as an argument:

```powershell
docker compose exec backend python -m krikbuzz.cli create-admin --email you@example.com --name "Local Admin"
```

Without Docker, run `$env:PYTHONPATH = "src"; uv run python -m krikbuzz.cli create-admin ...` from `backend`. If the account is already an administrator nothing changes. If it exists as a fan, add `--promote` to grant admin rights (the password stays as it is). Roles are always read from the database, so a change applies to existing tokens at once.

### Rate limits and proxies

Failed logins are limited per email and address, per email, and per address (10, 30 and 60 per 15 minutes by default); sign-ups per address (30 per hour). Counters live in PostgreSQL, so they are shared by every backend instance and need no Redis. Windows are fixed, so a burst at a window edge can briefly allow up to twice the limit. The client address is the TCP peer. `X-Forwarded-For` is read only when the peer is listed in `TRUSTED_PROXIES`; without that, a client behind a shared proxy or NAT shares one bucket.

## Live match

On startup the backend creates the public match `demo` if it does not exist (no manual SQL) and one instance at a time, the holder of a database lease, plays a delivery every 2.8 s with the real cricket engine, forever, rotating the four teams. A restart resumes from the last committed delivery. Public sequence numbers (`seq`) never reset.

| Endpoint                                | Notes                                                                                   |
| --------------------------------------- | --------------------------------------------------------------------------------------- |
| `GET /api/matches`                      | `{"matches":[...]}`                                                                     |
| `GET /api/matches/demo`                 | Snapshot: score, scorecard, `latestSeq`, `cycleStartSeq`                                |
| `GET /api/matches/demo/balls?since=N`   | `{"balls":[...]}`, every delivery with `seq > N`, streamed; `limit` is opt-in            |
| `WS /ws?matchId=demo&since=N`           | `sync`, `ball` (replayed then live), `replay_complete`, `heartbeat`, `match_transition`  |
| `POST /api/matches/demo/simulate`       | Administrator only. `{}` plays one delivery; `new_match`; `set_interval` (500-2900 ms)  |
| `GET /api/admin/status`, `/api/freshness` | Simulator status (admin); newest delivery age (public, 503 if older than 30 s)         |

A client loads the snapshot, remembers `latestSeq`, opens the socket with `since=latestSeq` and applies a delivery only when `seq == lastApplied + 1`. After any disconnect it reconnects with its own last sequence and the server replays everything it missed before going live. Settings (`SIMULATOR_ENABLED`, `TAIL_POLL_MS`, ...) are in `.env.example`.

Play a delivery by hand (after creating an administrator, see above):

```powershell
$login = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/auth/login -ContentType application/json -Body (@{email="you@example.com";password=(Read-Host "Password")} | ConvertTo-Json)
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/matches/demo/simulate -Headers @{Authorization="Bearer $($login.token)"}
```

### Local load and recovery verification

These open real WebSocket connections to a server you started locally (non-local hosts are refused):

```powershell
cd backend
.\.venv\Scripts\python.exe loadtest\ws_load.py baseline --clients 50 --deliveries 20   # 1,000 delivery-client pairs, about 1 minute
.\.venv\Scripts\python.exe loadtest\ws_load.py recovery --clients 50 --drop 10 --gap 4  # disconnect 10, miss 4, reconnect with last seq
.\.venv\Scripts\python.exe loadtest\ws_load.py restart  --clients 50 --restart-cmd "docker compose -f ..\compose.yaml restart backend"
```

Latency is the client's receipt time minus the `timestamp` the server wrote just before committing the delivery, on the same machine's clock. It shows the local software path only; it says nothing about a real network or about 100,000 fans.

## AI configuration and verification

By default `AI_PROVIDER=disabled`, so chat moderation **fails closed** with HTTP `503 MODERATION_UNAVAILABLE`. Configure any OpenAI-compatible provider (Groq, Google Gemini OpenAI-compatible endpoint, OpenRouter, Cloudflare Workers AI, or local vLLM/LiteLLM) in your private `.env` — never commit API keys or put them in frontend variables:

```powershell
# Shared settings (forwarded into Docker by compose.yaml)
AI_PROVIDER=openai_compatible
AI_BASE_URL=https://api.groq.com/openai/v1
AI_MODEL=<model-id>
AI_API_KEY=<set-in-private-env>

# Optional per-feature overrides (e.g. privacy-preserving moderation vs commentary)
# AI_MODERATION_PROVIDER=openai_compatible
# AI_MODERATION_BASE_URL=
# AI_MODERATION_MODEL=
# AI_MODERATION_API_KEY=
```

After setting `AI_*` in your shell environment (never as CLI arguments), run the opt-in smoke test or labelled moderation evaluation:

```powershell
cd backend
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m krikbuzz.ai_eval smoke-test
.\.venv\Scripts\python.exe -m krikbuzz.ai_eval moderation-eval --dataset tests\ai\moderation_dataset.json
.\.venv\Scripts\python.exe -m krikbuzz.ai_eval commentary-eval --dataset tests\ai\commentary_dataset.json --batch-size 4
```

These commands never run automatically in CI. Note: free-tier endpoints that train on submitted user data (such as Gemini's free tier) must not be used for public fan chat.

## Project layout

```text
backend/    FastAPI app (src/krikbuzz), Alembic migrations, tests
frontend/   React app (src), Vite and test configuration
compose.yaml    Local development stack
.github/workflows/ci.yml    Continuous integration
```

## Implementation status

| Area                                                     | Status          |
| -------------------------------------------------------- | --------------- |
| `GET /api/health`, `GET /api/ready`                      | Implemented     |
| Configuration, logging, error handling, request ids     | Implemented     |
| PostgreSQL connection, migrations, users table           | Implemented     |
| Frontend shell with live backend status                  | Implemented     |
| Docker Compose development environment                   | Implemented     |
| CI workflow (lint, types, tests, build)                  | Written; not yet run on GitHub |
| Cricket rules engine, scorecards, seeded T20 simulation (`backend/src/krikbuzz/domain/cricket`, no I/O) | Implemented and tested |
| Persistent live simulation, WebSocket hub, replay, admin controls | Implemented     |
| Authentication, roles, rate limiting, admin CLI          | Implemented     |
| Predictions, chat, AI features                           | Not started     |
| Product UI, PWA, deployment                              | Not started     |
