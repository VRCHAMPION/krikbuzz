# PWA, Offline Storage, Voice, Notifications & Social Sharing

Krikbuzz Live runs as an installable Progressive Web App with bounded offline public match viewing,
browser-native Voice Ask & speech synthesis, smart cricket notifications with optional standards-based
Web Push, and client-side Canvas scorecard sharing — with **zero** new npm runtime dependencies and
full compatibility with the low-memory Mode B Azure deployment.

## Architecture Summary

### Service Worker & Cache Security Boundaries

- **File:** `frontend/public/sw.js`, stamped at Vite build time by `krikbuzzSwStampPlugin()` with a
  content-derived `CACHE_VERSION` and explicit `PRECACHE_URLS` allowlist (`6.7 KB` total).
- **Precached only:** `/`, `/index.html`, `/manifest.webmanifest`, `/icon.svg`, PNG icons, compiled
  `/assets/*.js`, `/assets/*.css`, and Latin `.woff2` fonts.
- **Strictly excluded (never cached by SW):**
  - `/api` and `/api/*` (auth tokens, login/signup, private predictions, chat, admin, live APIs)
  - `/ws` and `/ws/*` (WebSocket upgrades)
  - Any request carrying an `Authorization` header
  - Any non-`GET` request
  - `/sw.js` itself (always revalidated via Caddy `Cache-Control: no-cache`)
- **Update lifecycle:** Waiting service worker triggers an unobtrusive `UpdateBanner` ("Reload").
  Reload occurs only after explicit user click (`SKIP_WAITING` → single `controllerchange` reload).
  Old versioned `krikbuzz-*` caches are cleaned up on `activate` without touching unrelated caches.

### Bounded Offline Public Storage (IndexedDB)

- **File:** `frontend/src/lib/offline/offlineStore.ts` (`krikbuzz-offline` v1).
- **Allowlisted public data only:** current match snapshot/scorecard, up to `24` recent public
  deliveries, and up to `3` recent completed public match summaries. `7-day` retention expiry.
- **Never stored:** auth tokens, passwords, emails, user IDs, private predictions, chat drafts, or
  admin diagnostics.
- **Throttling:** Saved at most once every `5 seconds` (`BONUS-003.1`), plus immediate flush on
  wickets, innings endings, match completion, `offline`, and `pagehide`.
- **Offline UX:** Shows `"Offline · last updated <time> (ball <seq>)"` banner, suppresses the green
  `Live` badge, disables prediction/chat/Ask mutations (preserving drafts in memory; never silently
  queuing predictions or auto-sending chat), and exposes **Remove saved offline match data** in the
  Alerts dialog.

### Online Recovery

- Uses the single existing `useLiveMatch` WebSocket lifecycle (`since=lastApplied`).
- Cached snapshots are used **only** as historical display until the server responds; monotonic
  cycle/sequence guards prevent stale cached data from overwriting newer live state.

### Web App Manifest & Icons

- **Manifest:** `frontend/public/manifest.webmanifest` (`id: "/"`, `display: "standalone"`,
  `start_url: "/"`, shortcuts for Live, Scorecard, and Ask).
- **Icons:** Original vector Krikbuzz mark (`icon.svg`) rendered cleanly to `16×16`, `32×32`,
  `180×180`, `192×192`, `512×512`, `maskable-192.png`, and `maskable-512.png` (safe-area centered).

### Voice Ask & Speech Synthesis (`BONUS-004`)

- **Speech recognition (`useVoiceInput.ts`):** Feature-detects `SpeechRecognition` /
  `webkitSpeechRecognition`, defaults to `en-IN` (selectable `en-IN` / `hi-IN`), requires user
  gesture, stops automatically after `15 s`, cleans up on unmount / tab hide / match change, never
  stores audio, and **never** auto-submits transcripts.
- **Privacy disclosure:** Explains in-UI that some browsers process speech on remote vendor servers
  and that Krikbuzz stores no microphone audio.
- **Speech synthesis (`speechSynthesis.ts`):** Off by default. `formatCricketForSpeech()` converts
  unambiguous cricket notation (`152/4` → `152 runs for 4 wickets`, `17.3 overs` → `17 overs and 3
  balls`, `RRR 9.50` → `Required run rate, 9 point 5 runs per over`, `24 from 12` → `24 runs from 12
  balls`) and strips URLs/JSON/UUIDs.

### Smart Notifications & Background Web Push (`BONUS-001`)

- **Three distinct tiers:**
  1. In-app toasts (default OFF; deduplicated across tabs via `BroadcastChannel`; replays suppressed).
  2. Browser `Notification` API (active tab only; permission requested solely on explicit click).
  3. Standards-based **Web Push** (`pywebpush==2.5.0`, lazy-imported only when `PUSH_ENABLED=true`).
- **Database schema (`0009_push_subscriptions`):** `push_subscriptions` (UUID PK, optional `user_id`
  FK, SHA-256 `device_token_hash`, `endpoint_hash`, `p256dh`, `auth`, JSONB `prefs`, active flag)
  and `push_deliveries` (`PK (event_key, subscription_id)`, partial due index `ix_push_deliveries_due`).
- **SSRF & privacy hardening (`infra/push/security.py`):**
  - HTTPS-only on port `443`, allowlisted browser push service hosts (`fcm.googleapis.com`,
    `android.googleapis.com`, `updates.push.services.mozilla.com`, `*.push.apple.com`,
    `*.notify.windows.com`, `*.push.services.mozilla.com`).
  - DNS resolution blocks private, loopback, link-local, metadata (`169.254.169.254`), multicast,
    and reserved IPs; redirects disabled (`max_redirects = 0`).
  - Raw endpoints, `p256dh`, `auth`, and private VAPID keys are never logged or echoed in API
    responses.
- **Multi-instance correctness:** `PushWorker` uses `SELECT ... FOR UPDATE SKIP LOCKED` +
  `claim_token` outside DB locks; `404`/`410` deletes expired subscriptions; `429`/`5xx` uses
  bounded retries (max `3`); old delivery rows (> 24 h) are cleaned up automatically.
- **Configuration (disabled by default):**

| Variable | Default | Purpose |
|---|---|---|
| `PUSH_ENABLED` | `false` | Enables outbound Web Push dispatch (zero worker polling when `false`) |
| `VAPID_PUBLIC_KEY` | `""` | Base64url VAPID public key served by `GET /api/push/config` |
| `VAPID_PRIVATE_KEY` | `""` | Secret VAPID private key (backend only; never commit or expose) |
| `VAPID_SUBJECT` | `""` | Contact URI (e.g. `mailto:ops@example.com`) |

### Shareable Scorecards

- Pure browser HTML5 Canvas (`frontend/src/features/share/shareCard.ts`) renders broadcast PNG
  cards at **`1200×630`** (landscape) and **`1080×1080`** (square) containing only public match
  data and an explicit `SIMULATED MATCH` badge.
- Captures a frozen snapshot when opened (optional manual refresh if live play advances).
- Supports native Web Share API (`navigator.share` with image file when supported), PNG download,
  copy text, and copy link.

### Security Headers (`deploy/Caddyfile`)

- `Permissions-Policy: camera=(), microphone=(self), geolocation=(), payment=()` (minimal change for
  same-origin Voice Ask).
- `Content-Security-Policy` adds explicit `worker-src 'self'; manifest-src 'self'` with no
  `unsafe-eval` or broader relaxation.
- `/sw.js`: `Cache-Control: no-cache`, `Service-Worker-Allowed: /`.
- `/manifest.webmanifest`: `Cache-Control: no-cache`, `Content-Type: application/manifest+json`.
- `/icons/*`: `Cache-Control: public, max-age=86400`.

## Browser Support Matrix

| Feature | Chromium (Desktop) | Firefox | Safari / WebKit | Android Chromium | iOS Safari |
|---|---|---|---|---|---|
| Installable PWA (`manifest` + SW) | Verified (headless) | No native install prompt | Manual Add to Home Screen | Untested native | Untested native |
| Offline shell & IndexedDB scorecard | Verified (headless) | Browser-dependent | Browser-dependent | Untested native | Untested native |
| Voice Ask (Web Speech API) | Mocked locally; vendor remote svc | Limited / unsupported | Partial / vendor remote svc | Untested native | Untested native |
| Speech Synthesis (TTS) | Mocked locally; installed voices vary | Supported (OS voices) | Supported (OS voices) | Untested native | Untested native |
| Active-tab Browser Notifications | Implemented (permission req.) | Implemented | Implemented | Uses SW Notification | Requires Home Screen |
| Background Web Push (VAPID) | Backend mocked; requires HTTPS + keys | Backend mocked; requires HTTPS + keys | Requires HTTPS + keys | Untested native | Home Screen only (iOS 16.4+) |
| Canvas Share PNG + Copy fallback | Verified (1200×630) | Supported | Supported | Native Web Share untested | Native Web Share untested |

> Real external Web Push delivery, real browser-vendor speech recognition accuracy, and physical
> Android/iOS device installation remain **unverified** until HTTPS production deployment and VAPID
> key provisioning.

## Measured Bundle & Asset Footprint

| Asset | Phase 14 | Phase 15 | Delta |
|---|---|---|---|
| `index` JS (gzip) | `156.51 kB` | `170.90 kB` | `+14.39 kB` |
| `MatchAnalytics` lazy JS (gzip) | `126.35 kB` | `126.35 kB` | `0 kB` |
| CSS (gzip) | `12.44 kB` | `12.84 kB` | `+0.40 kB` |
| `sw.js` (uncompressed) | — | `6.75 kB` | `+6.75 kB` |
| `manifest.webmanifest` | — | `1.49 kB` | `+1.49 kB` |
| New npm runtime dependencies | — | `0` | `0` |

## Measured Local Verification (Mock AI / `PUSH_ENABLED=false`)

| Check | Result |
|---|---|
| Backend `pytest` (`REQUIRE_DB=1`, PG 18 + Redis 8) | `800/800` passed, `0` skipped (`ruff format` 200 files, `ruff check`, `mypy` 125 files clean) |
| Frontend Vitest | `15/15` files, `107/107` tests passed (`prettier`, `eslint`, `tsc --noEmit`, `vite build` clean) |
| Real Chrome E2E (Caddy, 9 viewports) | SW active, `0` API entries in Cache Storage, IndexedDB saved, offline reload `OFFLINE` → `LIVE`, `1200×630` PNG share card, `9/9` viewports (`320`–`1920`) zero overflow, `0` CSP/console/page errors |
| Mode B `307.4 s`, 50 WS + intelligence + Ask + `/api/push/config` | `5,350/5,350` deliveries (`0` gaps/dups/ooo), `p50 17.4 / p95 27.8 / p99 38.4 / max 51.4 ms`, idle `106.35 MiB` / peak `121.71 MiB`, peak CPU `26.35%`, max `4` PG conns, `0` restarts/OOM, `0` push rows, `$0.001779` mock AI spend / `$0` leaked |

> All measurements above are local Docker Desktop tests with mock AI and `PUSH_ENABLED=false`.
> Live Azure latency, external push delivery, and real-device iOS/Android installation remain
> unverified until deployment.
