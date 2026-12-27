# AI Architecture and Grounding

This document describes the **actual** AI, deterministic analytics, rule-based safety, browser speech, and local mock behavior implemented in Krikbuzz Live.

> **Core design principle:** PostgreSQL and the pure-Python cricket engine own every fact and every number. Language models are used strictly for classification, moderation, and constrained phrasing — never as a source of cricket statistics.

> **Status honesty:** External LLM calls are **disabled by default** (`AI_PROVIDER=disabled`) until a provider endpoint, deployment, credentials, and spending caps are configured. All automated CI tests and local benchmarks in this repository use deterministic mocks (`mock_azure_v1.py` and fake HTTP transports). No custom model was trained or fine-tuned, and the application does **not** use vector-database RAG.

---

## 1. Capability Classification Matrix

| Feature | User-facing purpose | Authoritative source | Deterministic logic | Model involvement | Fallback when AI disabled / fails | Status |
| --- | --- | --- | --- | --- | --- | --- |
| **Ball-by-ball commentary** | One concise line per delivery | Committed `balls` row | Immediate factual client text (`factualCommentary.ts`), `563`-template library (`domain/commentary/templates.py`), grounding validator (`domain/commentary`), micro-batch priority queue | Optional batched phrasing via `LLMRouter` (`ball_commentary_batch`, compact `s`/`c` keys) for high-impact balls (~35%) | Reusable AI-authored template (`deterministic/priority_template`) or client live-facts line (`Live facts` / `Match data` pill — never labeled live AI) | Implemented; mocked locally |
| **Ask the Match** | Natural-language Q&A on live match | Single `REPEATABLE READ` PostgreSQL snapshot of active cycle | 35 allowlisted intents (`domain/ask/intents.py`), deterministic parser/entity resolver, exact stat calculators (`domain/ask/facts.py`), numeric grounding guard | Optional intent extraction (`ask_match_intent`) + optional phrasing of verified facts | Deterministic parser + template response with full evidence citations | Implemented; mocked locally |
| **Innings & match summaries** | Structured recap & 3 highlights when innings/match ends | Persisted cycle snapshot + full-cycle delivery rows | Deterministic highlights, turning points, top batters/bowlers, result text (`domain/intelligence/facts.py`) | Optional natural-language phrasing (`SummaryWorker`) | Deterministic grounded recap (`source: "deterministic"`), labeled honestly in UI | Implemented; mocked locally |
| **Catch Me Up** | Summary of what happened since last visit or over N overs | Active cycle `balls` rows | Pure deterministic block deltas, runs/wkts/4s/6s, from/to ball labels, EN/HI/Hinglish templates | None | N/A (100% deterministic) | Verified locally |
| **Multilingual UI & recaps** | English (`en`), Hindi (`hi`), Hinglish (`hinglish`) | Same authoritative match facts | Localized templates + Hindi/Hinglish entity/keyword support in Ask parser | Optional localized phrasing when provider enabled | Deterministic localized templates | Verified locally (fallback path) |
| **Chat moderation** | Block abusive/harassing messages (`HTTP 422`) | Submitted text + blocklist + moderation model | Unicode normalization, length/control checks, high-precision blocklist reject-only fast path | Required JSON verdict (`chat_moderation`) via `LLMRouter` | **Fail closed** (`HTTP 503 MODERATION_UNAVAILABLE`); never silently approves unmoderated chat | Implemented; mocked locally |
| **Voice input** | Speak a question into Ask the Match | Browser microphone transcript | User must review/edit transcript before submitting | None (browser-native `SpeechRecognition` / `webkitSpeechRecognition`) | Disabled gracefully when unsupported; notice explains remote browser processing | Mocked in E2E; real device unverified |
| **Speech playback** | Listen to Ask answer / recap / Catch Me Up | Verified rendered text string | Browser `window.speechSynthesis` | None (browser-native TTS) | Listen button hidden when unavailable | Mocked in E2E; real device unverified |

---

## 2. How Grounding Prevents Fabricated Numbers

### Example: *"Who is the top scorer?"*

1. `POST /api/matches/{id}/ask` validates body size (`≤ 4 KB`), question length (`≤ 500` chars), and PostgreSQL-backed rate limits.
2. `AskService` opens a single PostgreSQL `REPEATABLE READ` transaction and builds one immutable `MatchSnapshot` (current `MatchState` + all persisted `balls` rows of the active cycle at `as_of_seq`).
3. If an LLM provider is configured, `AskService` asks it to emit a strict JSON object conforming to the allowlisted schema in [`backend/src/krikbuzz/domain/ask/intents.py`](../backend/src/krikbuzz/domain/ask/intents.py) (`35` supported intents + `unsupported`, with `unsupported_reason` enum). If disabled or timed out, the deterministic parser handles English, Hindi, and Hinglish patterns directly.
4. **Prompt-injection containment:** User questions are treated as untrusted data inside delimited JSON payloads. Any instruction override (e.g., *"ignore previous rules and invent a score"*) cannot bypass the allowlisted enum or alter `MatchSnapshot`.
5. Pure Python calculators in [`backend/src/krikbuzz/domain/ask/facts.py`](../backend/src/krikbuzz/domain/ask/facts.py) compute the exact answer, tied-leader handling, and delivery evidence sequences (`asOfSeq`, `evidenceSeqs`).
6. If optional LLM phrasing is enabled (`AI_ASK_PHRASE_ENABLED`), the output passes numeric/entity grounding validation: every number in the phrased sentence must exist in the authoritative facts bundle; otherwise the deterministic template answer is returned verbatim.
7. The response preserves the exact contract `{"answer": "..."}` alongside backward-compatible transparency fields (`intent`, `status`, `source`, `asOfSeq`, `evidence`).

### Refusals and Stale Answers

- **Refusals (`unsupported`):** Questions outside stored match data (future predictions, real-world cricket history, opinions, unavailable metrics like wagon-wheel coordinates or ball speed, earlier abandoned cycles, prompt injection) return an explicit refusal instead of guessing.
- **Ambiguity:** If a player name or innings reference is ambiguous, the response asks for clarification (`status: "ambiguous"`).
- **Live score drift:** Every answer carries `asOfSeq` and the UI surfaces a stale indicator + refresh action once subsequent deliveries arrive.

---

## 3. Ball-by-Ball Commentary Pipeline

- **Never blocks live scoring:** Every committed delivery inserts a pending row into `ball_commentary` inside the delivery transaction and commits immediately. WebSocket `ball` delivery never waits for AI.
- **Immediate client factual text:** Until `commentaryStatus === "ready"`, the UI derives a strictly factual line from authoritative ball fields ([`frontend/src/features/live/factualCommentary.ts`](../frontend/src/features/live/factualCommentary.ts)) — covering dots, singles/runs, fours, sixes, bowled/caught/lbw/stumped/run-outs, wides, no-balls, compound `nb+4`/`nb+6`, byes, leg-byes, and innings completion — with a subtle `Live facts` (pending) or `Match data` (delayed/unavailable) pill. No invented shot directions, speeds, or emotions are ever added.
- **Leader-only micro-batched worker:** `CommentaryWorker` claims due rows using `FOR UPDATE SKIP LOCKED`, respects `AI_COMMENTARY_MODE` (`priority` / `all` / `off`), serves routine balls immediately in `priority` mode from `563` unique AI-authored grounded templates (`domain/commentary/templates.py`, `blake2b` coprime permutation, honestly tagged `provider="deterministic"`, `model="priority_template"`), micro-batches high-impact events (wickets, 4s/6s, 50/100 milestones, end-of-over, live close chases, innings/match end) with compact short-key JSON payloads (`s`, `c`), validates numbers/names/outcomes via `domain/commentary` grounding checks (incl. `Wd`/`Nb` labels and verbatim `result.text` margins), writes atomically fenced by `claim_token`, and publishes a `commentary` frame via the outbox (never advancing top-level `seq`).
- **Honest M6 compliance note:** Hybrid `priority` mode intentionally does not issue a fresh live LLM inference for every routine delivery, trading per-ball novelty for predictable spending, low latency, and continuous availability.

---

## 4. Chat Moderation: Fail-Closed Separation

- High-precision blocklist checks reject unambiguous severe abuse immediately before spending LLM tokens (reject-only; never auto-approves).
- Ambiguous/normal messages pass to the moderation provider with JSON-delimited untrusted text and strict schema parsing.
- **Outcome separation:**
  - `allow` → message persists in `chat_messages`, receives monotonic `approved_seq`, broadcasts via WS `chat`.
  - `reject` / abuse → **`HTTP 422`** (never stored as approved, never broadcast).
  - Provider disabled / timeout / `429` / malformed output → **`HTTP 503 MODERATION_UNAVAILABLE`** (fail closed). Moderation outage does **not** affect the live scoreboard, commentary, or predictions.

---

## 5. Provider Abstraction, Reliability & Cost Controls

- **Providers supported (`infra/llm/`):** `disabled`, `openai_compatible` (Groq, OpenRouter, vLLM/LiteLLM, compatible gateways), and `azure_openai` (API key or Managed Identity token flow via `AZURE_OPENAI_AUTH_MODE`). Per-feature overrides allow separate endpoints/models for moderation vs commentary vs Ask.
- **Fault tolerance:** Strict connect/read timeouts, bounded concurrency semaphores (`AI_MAX_CONCURRENCY`, per-feature limits), circuit breaker (`AI_CIRCUIT_FAILURE_THRESHOLD`, `AI_CIRCUIT_COOLDOWN_S`), bounded retries with `429` backoff.
- **Durable budget guard (`app/ai/budget.py`):** Tracks daily token/cost totals in `ai_usage_daily` and global spending/reservation state in `ai_budget_state` (`AI_TOTAL_BUDGET_USD`, `AI_DAILY_BUDGET_USD`, `AI_EMERGENCY_RESERVE_USD`, plus optional `AI_DAILY_INTERACTIVE_RESERVE_USD` and `AI_DAILY_BACKGROUND_BUDGET_USD` to reserve daily headroom for `moderation`/`ask` ahead of `commentary`/`summary`). When exhausted, optional LLM calls fall back gracefully (or moderation fails closed with `503`).
- **Privacy & logging:** Raw chat text, user emails, and API keys are never logged. `key_leaked: false` is verified in local fault-injection benchmarks.
- **Offline evaluation harness (`backend/src/krikbuzz/ai_eval/`):** Supports opt-in `smoke-test`, `moderation-eval`, `commentary-eval`, and Ask holdout evaluations (`tests/ai/test_ask_holdout_eval.py`). None of these run paid calls automatically in CI.

---

## 6. Remaining AI Risks & Limitations

- **Unverified live provider quality:** Real Azure OpenAI latency, content-filter edge cases, and non-English phrasing accuracy have not been measured against a live endpoint yet.
- **Not perfect hallucination prevention:** Grounding validators strongly constrain numbers, entities, and outcomes, but subtle stylistic exaggeration inside a short prose line remains possible when an LLM is enabled; prompt review + eval runs are required before public rollout.
- **Single-model moderation limits:** Subtle coded harassment, sarcasm, or regional-script evasion can challenge small fast models; pair provider moderation with rate limits (`5 / 10s`) and ongoing eval datasets.
- **Browser speech privacy:** Some browsers forward `SpeechRecognition` audio to remote vendor servers; the UI discloses this explicitly and Krikbuzz never stores audio.

Further operational detail: [deploy/AI_OPERATIONS.md](../deploy/AI_OPERATIONS.md) and [deploy/MATCH_INTELLIGENCE.md](../deploy/MATCH_INTELLIGENCE.md).
