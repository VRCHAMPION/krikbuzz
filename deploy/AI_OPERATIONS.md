# Krikbuzz Live — AI Operations Guide (Phase 12)

> **Status:** Implementation ready locally (`AI_PROVIDER=disabled` by default). **No Azure AI resources, deployments, API keys, or real external inference calls have been created or verified yet.** All prices and traffic figures below are planning estimates unless explicitly marked as measured locally.

## 1. Architecture Overview

```text
HTTP / Worker
  -> LLMRouter (per-feature semaphore + circuit breaker + bounded retries)
       -> AIBudgetGuard (PostgreSQL ai_budget_state FOR UPDATE pre-reservation; lock released before HTTP)
            -> AzureOpenAIProvider (/openai/v1/chat/completions)
            -> [or] OpenAICompatibleProvider (explicit opt-in only)
       -> settle() (actual tokens + Decimal cost -> ai_usage_daily + ai_budget_state)
```

Key guarantees:
- **Zero lock-holding during AI calls:** DB locks for cricket deliveries, chat, Ask snapshots, and `ai_budget_state` are released before outbound HTTP requests.
- **No silent third-party fallback:** Setting `AI_PROVIDER=azure_openai` never silently falls back to `openai_compatible`.
- **Feature isolation:** `moderation`, `commentary`, `ask`, and `summary` each have independent semaphores, circuit breakers, enable flags, and optional deployment overrides.
- **Honest labeling:** Deterministic commentary lines are stored with `provider='deterministic'` (`priority_template` or `budget_fallback`) and never presented as LLM output.
- **1 GiB VM compatible:** Single shared `httpx.AsyncClient` per unique endpoint/deployment/auth config with bounded connection pools (`httpx.Limits`), separate connect/read timeouts, and zero Redis dependency.

## 2. Azure OpenAI v1 Endpoint & Authentication

- **Default v1 endpoint:** `https://<resource-name>.openai.azure.com/openai/v1/chat/completions` (no legacy `api-version` required on v1).
  - If `AZURE_OPENAI_API_VERSION` is explicitly set, the provider falls back to `/openai/deployments/<deployment>/chat/completions?api-version=<version>`.
- **Auth mode 1 (`AZURE_OPENAI_AUTH_MODE=api_key`):** sends `api-key: <AZURE_OPENAI_API_KEY>`.
- **Auth mode 2 (`AZURE_OPENAI_AUTH_MODE=managed_identity`):** lazily loads `azure.identity.aio.DefaultAzureCredential` (optional dependency `azure-identity`), requests scope `https://ai.azure.com/.default`, sends `Authorization: Bearer <token>`, supports optional `AZURE_MANAGED_IDENTITY_CLIENT_ID`, and never runs credential discovery unless explicitly configured.
  - Required Azure RBAC role: **`Cognitive Services OpenAI User`** on the target Azure OpenAI resource scope.

## 3. Model Capabilities (`capabilities.py`)

`AZURE_OPENAI_MAX_TOKENS_PARAM=auto` detects reasoning families automatically:

| Deployment Family | Tokens Parameter | `temperature` | Structured Output | Optional Reasoning |
| --- | --- | --- | --- | --- |
| `gpt-4.1-nano` / `gpt-4o-mini` | `max_tokens` | Included | `json_schema` (strict) or `json_object` | Omitted |
| `gpt-5*` / `o1*` / `o3*` / `o4*` | `max_completion_tokens` | Omitted | `json_schema` (strict) or `json_object` | `AZURE_OPENAI_REASONING_EFFORT` |

## 4. Feature Flags & Operational Controls

| Variable | Default | Purpose |
| --- | --- | --- |
| `AI_PROVIDER` | `disabled` | `disabled` \| `azure_openai` \| `openai_compatible` |
| `AI_MODERATION_ENABLED` | `true` | Disable -> fails closed (`HTTP 503`) |
| `AI_COMMENTARY_ENABLED` | `true` | Disable -> skips worker calls |
| `AI_COMMENTARY_MODE` | `priority` | `priority` (AI on wickets, 4s, 6s, over-end, innings-end, result, close chase; deterministic on routine balls) \| `all` |
| `AI_ASK_ENABLED` | `true` | Disable -> uses deterministic Ask parser directly |
| `AI_ASK_PHRASE_ENABLED` | `false` | Optional LLM phrasing pass (verified by numeric validator) |
| `AI_CIRCUIT_FAILURE_THRESHOLD` | `5` | Consecutive transient failures to open breaker |
| `AI_CIRCUIT_COOLDOWN_S` | `30.0` | Seconds before single half-open probe |
| `AI_CONNECT_TIMEOUT_S` | `2.0` | TCP/TLS connect timeout cap |
| `AI_TIMEOUT_S` | `4.0` | Overall request timeout cap |

## 5. Durable Budget Guard & Accounting (`0007_ai_usage_accounting`)

Two compact PostgreSQL tables track usage with **zero raw prompts, user text, or secrets**:
- `ai_budget_state`: singleton row (`id = 1`) locked `FOR UPDATE` across instances for atomic pre-call reservations.
- `ai_usage_daily`: primary key `(usage_date, provider, deployment, feature)`, storing exact `numeric(14, 6)` USD estimates (`Decimal`, `ROUND_HALF_UP`), token breakdowns (`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`), and counters (`request_count`, `success_count`, `failure_count`, `fallback_count`, `retry_count`, `cache_hit_count`).

Safety defaults:
- `AI_BUDGET_ENABLED=true`
- `AI_TOTAL_BUDGET_USD=10.00`
- `AI_DAILY_BUDGET_USD=0.25`
- `AI_EMERGENCY_RESERVE_USD=1.00` (background `commentary` stops at `total - reserve` so interactive `moderation` and `ask` keep headroom)
- `AI_PRICE_*_PER_MTOK=0` until verified Azure pricing is entered (`pricingConfigured: false` in preflight and `/api/admin/status`).
- Timeouts and task cancellations settle with `uncertain_billing=true` (retaining the conservative estimate) to prevent budget under-counting.

## 6. Commentary Volume & Planning Matrix

> **Note:** Prices below are **illustrative planning assumptions only — NOT verified Azure pricing**. Enter your actual deployment rates in `AI_PRICE_*_PER_MTOK` before relying on USD caps.

Simulator cadence: 1 delivery every `2.8 s` (`~30,857` balls/day continuous, `~1,286` balls/hour).

- **`all` mode (batch size 4):** `~7,714` LLM requests/day (every delivery hits the model).
- **`priority` mode (batch size 4):** Routine dots/singles/twos/threes/ordinary extras receive instant strictly grounded deterministic lines (`provider='deterministic'`, `model='priority_template'`). High-impact deliveries (wickets, boundaries 4/6, over-ends `legalBallsInOver==6`, innings ends, match results, chase `need<=18` or `rem<=12`) hit Azure OpenAI — typically reducing live commentary volume by roughly **55–70%** before batching.

| Scenario (Traffic) | Estimated AI Calls / 1 Demo Day | Estimated AI Calls / 7 Days | Estimated AI Calls / 38 Days (Dec 25–Jan 31) |
| --- | --- | --- | --- |
| **Low** (`priority` commentary + 100 chat + 50 Ask) | ~2,500–3,200 | ~17,500–22,400 | ~95,000–121,600 |
| **Moderate** (`priority` commentary + 500 chat + 250 Ask) | ~3,100–3,800 | ~21,700–26,600 | ~117,800–144,400 |
| **Heavy** (`all` commentary + 2,000 chat + 1,000 Ask) | ~10,700 | ~74,900 | ~406,600 |

Actual USD spend depends on your selected Azure model, regional rates, batching ratio, caching hits, and reasoning tokens. Setting `AI_DAILY_REQUEST_LIMIT` and `AI_DAILY_BUDGET_USD` protects credits even if pricing drifts.

## 7. Failure Behaviour Matrix

| Failure Condition | Chat Moderation | Commentary | Ask the Match | Live Cricket Feed |
| --- | --- | --- | --- | --- |
| `AI_PROVIDER=disabled` | Fail-closed `HTTP 503` | Paused (no calls) | Deterministic parser | Unaffected |
| `AI_MODERATION_ENABLED=false` | Fail-closed `HTTP 503` | Unaffected | Unaffected | Unaffected |
| `401` / `403` / `404` / `400` param mismatch | Fail-closed `503` (no retry) | Paused 60 s, delayed | Deterministic fallback | Unaffected |
| `408` / `500` / `502` / `503` / `504` | 1 bounded retry, else `503` | Delayed + backoff | Deterministic fallback | Unaffected |
| `429` with `Retry-After` (seconds or HTTP-date) | Respects header within deadline, else `503` | Delayed by header (capped 300 s) | Deterministic fallback | Unaffected |
| Timeout / network error | 1 retry, else `503` (uncertain billing kept) | Delayed + backoff | Deterministic fallback | Unaffected |
| `content_filter` / refusal | Fail-closed `503` (no retry) | Marked permanent failure (no retry) | Deterministic fallback | Unaffected |
| Invalid JSON / schema violation | Fail-closed `503` | Item rejected (partial batch ok) | Deterministic fallback | Unaffected |
| Concurrency saturated (`LLMSaturated`) | Fail-closed `503` | Delayed + backoff | Deterministic fallback | Unaffected |
| Circuit breaker open (`LLMCircuitOpen`) | Fail-closed fast `503` | Delayed 15 s (no API hit) | Deterministic fallback | Unaffected |
| Daily / total budget exhausted | Fail-closed `503` | Grounded deterministic (`budget_fallback`) | Deterministic fallback | Unaffected |
| Emergency reserve reached | Allowed (protected) | Grounded deterministic (`budget_fallback`) | Allowed (protected) | Unaffected |
| Managed identity token failure | Fail-closed `503` (redacted) | Paused 60 s | Deterministic fallback | Unaffected |
| App restart mid-day | DB budget preserved | Pending/delayed jobs recovered | DB budget preserved | PG replay intact |

## 8. Security, Privacy & Grounding

- Untrusted user chat messages and Ask questions are always wrapped inside JSON data payloads and explicitly delimited as data.
- Moderation system prompt covers English, Devanagari Hindi, Hinglish, evasive spacing, leetspeak, and impersonation/prompt-injection attempts.
- Zero secrets, auth headers, prompts, user questions, or chat messages are logged or written to `ai_usage_daily`.
- `400` parameter hints expose only safe structured fields (never raw request/response bodies).
- Ask computes **every statistic deterministically in Python** from a `REPEATABLE READ` PostgreSQL snapshot; optional LLM phrasing is checked against the snapshot numbers.

## 9. Offline Evaluation Methodology

Three Ask evaluation sets live under `backend/tests/ai/`:
- `ask_dataset.json` (85 curated cases covering supported intents + refusals).
- `ask_holdout_dataset.json` (24 prior unseen paraphrases).
- `ask_holdout_200.json` (250 diverse holdout cases: en, Devanagari hi, Hinglish, abbreviations, typos, player/team stats, comparisons, boundaries, unsupported, prompt injection).

Deterministic fallback tests assert zero `unsupportedAccepted` and `100%` `correctRefusalRate`. Mocked HTTP transport tests verify the real outbound Azure v1 request/response path without claiming live provider accuracy.

## 10. Preflight & Opt-In Smoke Test Procedure

When Azure OpenAI credentials are configured later (on the deployment host or private `.env.production`):

1. **Zero-cost preflight check:**
   ```bash
   python -m krikbuzz.cli ai-preflight
   ```
   Confirms provider, auth mode, endpoint presence, commentary mode, budget flags, pricing status, and issues without printing secrets or making network calls.
2. **Explicit opt-in live smoke test (max 2 synthetic requests — moderation allow + commentary batch):**
   ```bash
   python -m krikbuzz.cli ai-smoke-test --confirm-live
   ```
   Refuses to execute without `--confirm-live` or when `AI_PROVIDER=disabled`, and respects `AIBudgetGuard`.
3. **Runtime observability:** Authenticated admins can inspect `GET /api/admin/status` for `ai`, `aiBudget`, `moderation`, `commentary`, and `ask` metrics.

## 11. Known Limitations

- Live Azure OpenAI latency, content-filter false-positive rates, structured-output adherence, and real token counts remain **unverified** until a deployment is provisioned and `ai-smoke-test --confirm-live` is executed.
- `ai_budget_state` USD totals are application-side estimates (not Azure billing exports); always pair them with Azure Budgets / Cost Management alerts.
- `azure-identity` is an optional package; install it in the image before enabling `AZURE_OPENAI_AUTH_MODE=managed_identity`.
- Circuit breaker state is per-process in memory (durable budgets are shared in PostgreSQL).
