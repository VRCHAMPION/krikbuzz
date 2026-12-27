# API and WebSocket Reference

Generated and verified against the FastAPI application (`create_app()` OpenAPI schema — **27 HTTP path entries / 29 operations** plus **1 WebSocket endpoint `/ws`**). Interactive Swagger UI (`/api/docs`) and OpenAPI JSON (`/api/openapi.json`) are served automatically when `APP_ENV != production` and disabled in production.

> **Authentication:** Protected endpoints expect `Authorization: Bearer <jwt>` (HS256, `sub`/`iss`/`aud`/`iat`/`exp`). Roles (`fan` | `admin`) are always re-checked against PostgreSQL on each request.
>
> **Error envelope:** JSON errors use `{"detail": "...", "code": "..."}` (with `X-Request-ID` header on every response and `Retry-After` on `429`). All examples below are sanitized with zero real credentials.

---

## 1. Health & Observability

| Method | Path | Auth | Purpose | Status codes |
| --- | --- | --- | --- | --- |
| `GET` | `/api/health` | Public | Process liveness (`{"status": "ok"}`) | `200` |
| `GET` | `/api/ready` | Public | Readiness probe: verifies PostgreSQL (and Redis when `EVENT_BUS=redis`) and returns `503` while draining | `200`, `503` |
| `GET` | `/api/freshness` | Public | Age of newest committed delivery (`503` if older than 30 s) | `200`, `503` |
| `GET` | `/api/admin/status` | **Admin** | Simulator lease, ticks, gaps, hub stats, dependency diagnostics | `200`, `401`, `403` |

## 2. Authentication

| Method | Path | Auth | Request body | Purpose & response | Status codes |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/auth/signup` | Public | `{"email", "password" (8–128), "name" (1–50)}` | Creates `fan` account (ignores any supplied `role`/`isAdmin`), normalizes email, returns `{token, user}` | `201`, `400`, `409`, `429` |
| `POST` | `/api/auth/login` | Public | `{"email", "password"}` | Verifies Argon2id hash (timing-safe decoy on unknown user), returns `{token, user}` | `200`, `400`, `401`, `403`, `429` |
| `GET` | `/api/auth/me` | Bearer | — | Returns `{"user": {"id", "email", "name", "role"}}` | `200`, `401`, `403` |

Rate limits are PostgreSQL-backed (`rate_counters`): failed logins default to 10/email+IP, 30/email, 60/IP per 15 min; sign-ups 30/IP per hour.

## 3. Matches, Live Feed & Admin Simulation

| Method | Path | Auth | Query / Body | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/matches` | Public | — | Lists available matches (`{"matches": [...]}`) | `200` |
| `GET` | `/api/matches/{match_id}` | Public | — | Full live snapshot: `cycle`, `latestSeq`, `scoreboard`, `scorecard`, `recent`, `predictionWindow`, `result` | `200`, `404` |
| `GET` | `/api/matches/{match_id}/balls` | Public | `since` (int ≥ 0), optional `limit` (`1..100000`) | Streams committed deliveries with `seq > since` in strict ascending order; sets `hasMore: true` when `limit` truncates. Omitting `limit` keeps unbounded contract compatibility — live clients should use the snapshot `latestSeq` + `/ws?since=latestSeq` | `200`, `400`, `404` |
| `POST` | `/api/matches/{match_id}/simulate` | **Admin** | `{}` (step), `{"action": "new_match"}`, or `{"action": "set_interval", "intervalMs": 500..2900}` | Manual simulator control under the same stream row lock | `200`, `400`, `401`, `403`, `404` |

## 4. Commentary

| Method | Path | Auth | Query | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/matches/{match_id}/commentary` | Public | `seqs` (comma-separated) | Fetches persisted commentary statuses/texts for requested deliveries | `200`, `400`, `404` |
| `POST` | `/api/matches/{match_id}/commentary/{seq}/requeue` | **Admin** | — | Re-queues a failed/unavailable delivery commentary job | `200`, `401`, `403`, `404` |

## 5. Predictions & Leaderboards

| Method | Path | Auth | Query / Body | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/matches/{match_id}/predictions` | Bearer | `{"innings": 1\|2, "over": 1..20, "bucket": "0-5"\|"6-10"\|"11+", "cycle"?: int}` | Submits immutable over prediction using `FOR SHARE` stream lock (`10` exact / `3` adjacent / `0` opposite) | `201`, `400`, `401`, `404`, `409` (`PREDICTION_EXISTS`, `PREDICTION_CLOSED`, `CYCLE_CHANGED`) |
| `GET` | `/api/matches/{match_id}/leaderboard` | Public (opt. Bearer for `me`) | `scope=all\|cycle`, `limit` (default 50) | Shared-rank leaderboard with bounded LRU+TTL cache; `no-store` / safe headers for viewer-personalized responses | `200`, `400`, `404` |
| `GET` | `/api/matches/{match_id}/predictions/me` | Bearer | `scope=recent\|current\|pending\|settled\|void\|all`, optional `cycle`, `limit` | Viewer's own prediction history & lifetime stats (points, rank, accuracy, streak) | `200`, `401`, `404` |

## 6. Fan Chat

| Method | Path | Auth | Query / Body | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/matches/{match_id}/chat` | Bearer | `{"text": "..."}` (body limit `≤ 16 KB` / chat cap) | Rolling limit `5 messages / 10s`, fail-closed AI moderation (`422` abuse, `503` outage), persists & broadcasts | `201`, `400`, `401`, `404`, `422`, `429`, `503` |
| `GET` | `/api/matches/{match_id}/chat` | Public | `before=<messageId>` (older) **OR** `after=<approvedSeq>` (reconnect), `limit` (`1..100`, default `50`) | Cursor-based approved chat history; never pass `before` and `after` together | `200`, `400`, `404` |

> **Important distinction:** `before` takes string `message.id` (history pagination), whereas `after` takes integer `cursor` (`approved_seq`, commit-ordered reconnect recovery).

## 7. Ask the Match

| Method | Path | Auth | Body | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/matches/{match_id}/ask` | Public (organizer-compatible, rate-limited) | `{"question": "Who is the top scorer?"}` (body `≤ 4 KB`) | Returns `{"answer": "..."}` plus `intent`, `status`, `source`, `asOfSeq`, `evidence` | `200`, `400`, `404`, `429`, `503` |

## 8. Match Intelligence, Recaps & Catch Me Up

All endpoints return `Cache-Control: no-store` and are rate-limited per client IP (`60 / 60s`). `lang` accepts `en`, `hi`, or `hinglish`.

| Method | Path | Auth | Query | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/matches/{match_id}/intelligence` | Public | `cycle`, `lang` | Combined recap, chase intelligence, phases, player insights, highlights, turning points, previous completed match | `200`, `404`, `429`, `503` |
| `GET` | `/api/matches/{match_id}/summary` | Public | `cycle`, `lang` | Completed (or live recap) match summary | `200`, `404`, `429`, `503` |
| `GET` | `/api/matches/{match_id}/innings/{innings}/summary` | Public | `cycle`, `lang` | Innings summary (G2: 3 grounded highlights) | `200`, `400`, `404`, `429`, `503` |
| `GET` | `/api/matches/{match_id}/summaries/recent` | Public | `limit` (1–30) | Recent completed match summaries | `200`, `404`, `429`, `503` |
| `GET` | `/api/matches/{match_id}/highlights` | Public | `cycle`, `innings` (1–2), `kind`, `limit` (1–40) | Filterable highlights (`wicket`, `boundary`, `milestone`, `partnership`, `over`, `result`) | `200`, `400`, `404`, `429`, `503` |
| `GET` | `/api/matches/{match_id}/catch-up` | Public | `sinceSeq`, `sinceCycle`, `overs` (1–20), `balls` (1–120), `currentInnings`, `lang` | Deterministic catch-up delta blocks (`fromLabel`, `toLabel`, `fromScore`, `toScore`, `legalBalls`, `runsAdded`, `wicketsLost`, `4s`, `6s`) | `200`, `400`, `404`, `429`, `503` |

## 9. Web Push Subscriptions (Optional, `PUSH_ENABLED=true`)

| Method | Path | Auth | Headers / Body | Purpose | Status codes |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/push/config` | Public | — | Reports `{enabled, publicKey}` (never exposes private VAPID key) | `200` |
| `POST` | `/api/push/subscriptions` | Public (opt. Bearer) | Subscription JSON (endpoint validated against SSRF allowlist) | Registers device push subscription and returns device token | `201`, `400`, `429`, `503` |
| `PATCH` | `/api/push/subscriptions/{subscription_id}` | `X-Push-Device-Token` (or Bearer for signed-in owner) | Notification preference flags | Updates alert preferences for that device only (unknown/unowned returns `404`) | `200`, `400`, `404` |
| `DELETE` | `/api/push/subscriptions/{subscription_id}` | `X-Push-Device-Token` (or Bearer for signed-in owner) | — | Deletes device push subscription (unknown/unowned returns `404`) | `200`, `204`, `400`, `404` |

---

## 10. WebSocket Protocol v1 (`/ws`)

- **Endpoint:** `WS /ws?matchId=demo&since=<non-negative integer>`
- **Authentication:** Anonymous read-only stream; no credentials ride on `/ws`.
- **Origin policy:** Missing `Origin` allowed for non-browser CLI/load-test clients; present `Origin` must match `CORS_ALLOWED_ORIGINS` or the request `Host` header, otherwise rejected pre-upgrade with HTTP `403 Forbidden` (browsers surface close code `1006`, zero frames sent).
- **Handover algorithm:** Register subscriber → capture high-water mark `H` → replay committed deliveries `(since, H]` in ascending `seq` → send `replay_complete` → drain buffered live frames with `seq > H` without gaps or duplicates.

| Frame `type` | Carries top-level `seq`? | Meaning |
| --- | --- | --- |
| `sync` | No | Initial handshake (`latestSeq`, `cycle`, `cycleStartSeq`, `sinceAhead`) |
| `ball` | **Yes (`1, 2, 3, ...`)** | Authoritative committed delivery (scores, crease, bowler figures, extras, wicket, `predictionWindow`, `result`) |
| `replay_complete` | No | End of replay phase (`fromSeq`, `toSeq`, `count`) |
| `heartbeat` | No | Periodic keepalive frame |
| `match_transition` | No | `cycle_completed`, `cycle_abandoned`, or `cycle_started` |
| `commentary` | No (`ballSeq`) | Async commentary status/text update; never advances `seq` |
| `over_settled` | No | Prediction settlement notice |
| `leaderboard_updated` | No | Signals clients to refresh rankings |
| `chat` | No (`message.cursor`) | Approved, persisted chat message |
| `innings_summary` | No | Ready innings/match summary event |
| `error` | No | Pre-close protocol error (`BAD_REQUEST`, `UNKNOWN_MATCH`, `NOT_READY`) |

Close codes: `1012` (graceful shutdown / service restart), `1013` (not ready / try later), `4400` (bad request), `4404` (unknown match), `4408` (slow consumer backpressure). Foreign browser `Origin` headers are rejected pre-upgrade with HTTP `403 Forbidden` (surfaced by browsers as `1006`).
