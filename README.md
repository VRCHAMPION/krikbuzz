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
| PostgreSQL connection, migrations environment            | Implemented (no domain tables yet) |
| Frontend shell with live backend status                  | Implemented     |
| Docker Compose development environment                   | Implemented     |
| CI workflow (lint, types, tests, build)                  | Written; not yet run on GitHub |
| Cricket rules engine, scorecards, seeded T20 simulation (`backend/src/krikbuzz/domain/cricket`, no I/O) | Implemented and tested |
| Persisting deliveries, live simulator loop, WebSocket hub | Not started     |
| Authentication, predictions, chat, AI features           | Not started     |
| Product UI, PWA, deployment                              | Not started     |
