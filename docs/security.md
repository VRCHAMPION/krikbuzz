# Security Controls and Hygiene

This document summarizes the defensive controls verified in the repository, current tool-check results, and residual limitations.

---

## 1. Authentication, Authorization & Sessions

- **Password hashing (`app/auth/passwords.py`):** Argon2id at OWASP minimum parameters (`19 MiB` memory, `2` passes), bounded threadpool to prevent event-loop stalls, and decoy hash verification on unknown emails to reduce user-enumeration timing signals.
- **Tokens (`app/auth/tokens.py`):** HS256-only JWTs requiring `sub`, `iss`, `aud`, `iat`, and `exp`. Tokens are rejected on algorithm confusion (`alg: none`), missing claims, expiry, or bad signature. `APP_ENV=production` refuses to start without a ≥32-byte `JWT_SECRET`.
- **Server-enforced RBAC:** `signup` always assigns role `fan` (ignores `role`/`isAdmin` fields). Administrators can only be created/promoted via the CLI (`python -m krikbuzz.cli create-admin`), with hidden password prompts. Roles are re-read from PostgreSQL per request.
- **Token storage tradeoff:** SPA stores bearer token in `localStorage` to match the required `Authorization: Bearer` organizer contract (`ADR-011`). Mitigated by strict React plain-text rendering, no `dangerouslySetInnerHTML`, strict Caddy CSP, and 24-hour TTL.

## 2. API, WebSocket & Proxy Hardening

- **Request body limits (`api/middleware.py`):** Pure ASGI `BodySizeLimitMiddleware` rejects oversized bodies early (`16 KB` general / chat limit, `4 KB` on `/ask`).
- **Safe errors & request IDs:** `RequestContextMiddleware` emits regex-validated `X-Request-ID` headers and returns generic `500` responses without stack traces.
- **Rate limiting (`app/ratelimit.py`):** PostgreSQL-backed `rate_counters` (shared across instances without Redis): login/signup abuse caps, `5 messages / 10s` rolling chat limit, `60/60s` intelligence limit, Ask limits. `X-Forwarded-For` is trusted only from `TRUSTED_PROXIES`.
- **CORS & WebSocket Origin (`api/ws.py`):** Strict `CORS_ALLOWED_ORIGINS`. `/ws` allows absent `Origin` (for non-browser clients/tests) and rejects disallowed browser `Origin` headers pre-accept with close code `1008`. `/ws` is read-only and carries no credentials.
- **Reverse-proxy headers (`deploy/Caddyfile`):** CSP (`worker-src 'self'`), HSTS, `X-Frame-Options`, `X-Content-Type-Options: nosniff`, `Permissions-Policy: microphone=(self)`, and `Cache-Control: no-store` on `/api*`.

## 3. Data Integrity, AI Safety & SSRF Defense

- **Prediction atomicity:** `FOR SHARE` vs `FOR UPDATE` stream locks plus `UNIQUE (user_id, cycle_id, innings, over_no)` prevent late picks, duplicate submissions, and double scoring.
- **Chat moderation fail-closed:** Severe blocklist matches reject with `422` immediately (reject-only); provider outages fail closed with `503`. Prompt-injection payloads are wrapped inside JSON-delimited data.
- **Ask grounding:** Allowlisted 35-intent enum, single `REPEATABLE READ` snapshot, pure-Python calculation, numeric validation guard before returning LLM-phrased text.
- **AI budget & secret safety:** Durable `ai_budget_state` + `ai_usage_daily` spending limits; API keys, raw chat text, and emails are excluded from structured logs.
- **Web Push SSRF guard (`infra/push/security.py`):** Accepts only HTTPS port `443` endpoints on an explicit push-vendor domain allowlist; blocks raw IPs and resolves DNS to reject private, loopback, link-local, and cloud-metadata addresses.
- **Database TLS (`infra/db/connect.py`):** External modes default to `DB_SSL_MODE=verify-full` (TLS 1.2+ certificate + hostname verification). Production rejects `allow`, `prefer`, and `require`.
- **Offline PWA cache isolation:** Service worker caches static shell assets only (`apiCount: 0` verified in Chrome E2E). Offline snapshots store public match state only and never cache tokens, emails, or personal chat history.

## 4. Container & Supply-Chain Hardening

- Non-root backend user `app` (`uid 10001`).
- `read_only: true` root filesystems, `cap_drop: [ALL]` (`NET_BIND_SERVICE` only on Caddy), `security_opt: [no-new-privileges:true]`, bounded `pids_limit: 128` (`64` on migrate), `tmpfs /tmp`, bounded `json-file` logs (`10m × 3`).
- `migrate` container receives database URL only (no `JWT_SECRET`, no AI API keys).
- Local Compose ports for Postgres/Redis bind to loopback only (`127.0.0.1`).

## 5. Security & Dependency Checks Run

| Tool | Result | Notes |
| --- | --- | --- |
| `npm audit --omit=dev` (frontend) | **`found 0 vulnerabilities`** | Run with `NODE_OPTIONS='--use-system-ca'` (Phase 17) |
| Repo secret scan (`scratch/secret_scan.py`) | **`0` real secrets** in tracked working tree | Local script; historical commits remediated previously without rewriting history |
| `ruff` / `mypy --strict` / `eslint` | **0 errors** | Run locally and in CI |
| **Gitleaks** | **Configured in CI** ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)); **not installed locally** | `gitleaks/gitleaks-action@v2` with `fetch-depth: 0` |
| **Bandit** | **Not installed locally** | Not run; recommended optional follow-up |
| **pip-audit** | **Not installed locally** | Not run; recommended before public launch |
| **Trivy** | **Not installed locally** | Not run; recommended image scan before deployment |

## 6. CI Workflow Audit (`.github/workflows/ci.yml`)

Inspected workflow structure directly:
- **Triggers:** `push` to `branches: [main]`, plus `pull_request`. No restrictive path filters.
- **Jobs (4):** `backend` (PG 18 loopback service, `REQUIRE_DB=1`, `ruff`, `mypy`, `pytest`), `frontend` (`npm ci`, lint, format, typecheck, test, build), `compose` (validates all 6 Compose variants + `bash -n deploy/*.sh` + `images.yml` check), `secrets` (`gitleaks/gitleaks-action@v2`).
- **Why local API query returned no runs:** `gh` CLI is not installed locally, and unauthenticated `GET https://api.github.com/repos/VRCHAMPION/krikbuzz/actions/runs` returned **`404 Not Found`** (expected for a private repository or when unauthenticated). CI status must be inspected directly in GitHub's Actions tab while signed in.

## 7. Residual Risks & Limitations

- `localStorage` JWT remains more exposed to a hypothetical XSS than an `HttpOnly` cookie (accepted tradeoff per `ADR-011`).
- Unauthenticated `GET /api/matches/{id}/balls?since=0` can cause heavy read egress on very large histories (`REPLAY-002`).
- Real managed PostgreSQL TLS certificate chain and real Azure OpenAI content-filter behavior remain unverified until cloud provisioning.
- Fixed-window rate counters allow brief edge bursts up to 2× limit on non-chat endpoints (chat uses exact rolling `5 / 10s`).
