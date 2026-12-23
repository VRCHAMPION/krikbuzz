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

Optional: copy `.env.example` to `.env` to override defaults (`Copy-Item .env.example .env`). Every value has a working local default, so this is not required.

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
$env:DATABASE_URL = "postgresql+asyncpg://krikbuzz:krikbuzz_dev@127.0.0.1:5433/krikbuzz"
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
| Persisting deliveries, live simulator loop, WebSocket hub | Not started     |
| Authentication, roles, rate limiting, admin CLI          | Implemented     |
| Predictions, chat, AI features                           | Not started     |
| Product UI, PWA, deployment                              | Not started     |
