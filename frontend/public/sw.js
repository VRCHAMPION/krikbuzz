/* Krikbuzz Live service worker (app shell, static hashed assets, push, safe notification clicks).
 * Security invariant: NEVER caches /api/*, /ws, auth, private predictions, chat, admin, or non-GET.
 * Offline public match data lives strictly in bounded IndexedDB (`offlineStore.ts`).
 */

const CACHE_VERSION = '__KRIKBUZZ_CACHE_VERSION__';
const SHELL_CACHE = `krikbuzz-shell-${CACHE_VERSION}`;
const ASSET_CACHE = `krikbuzz-assets-${CACHE_VERSION}`;
/* eslint-disable-next-line no-undef */
const PRECACHE_URLS = __KRIKBUZZ_PRECACHE_URLS__;
const CACHE_PREFIX = 'krikbuzz-';

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) =>
        Promise.all(
          PRECACHE_URLS.map((url) =>
            cache.add(new Request(url, { cache: 'reload' })).catch(() => undefined),
          ),
        ),
      ),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter(
              (key) => key.startsWith(CACHE_PREFIX) && key !== SHELL_CACHE && key !== ASSET_CACHE,
            )
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    void self.skipWaiting();
  }
});

function isSafeStaticAsset(url) {
  return (
    url.pathname.startsWith('/assets/') ||
    url.pathname.startsWith('/icons/') ||
    url.pathname === '/icon.svg'
  );
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Hard boundary: never intercept API, WebSocket, or service worker script itself.
  if (
    url.pathname === '/api' ||
    url.pathname.startsWith('/api/') ||
    url.pathname === '/ws' ||
    url.pathname.startsWith('/ws/') ||
    url.pathname === '/sw.js'
  ) {
    return;
  }

  // Never cache requests carrying auth headers.
  if (req.headers.has('authorization')) return;

  // Manifest: network-first, falling back to precached copy if offline.
  if (url.pathname === '/manifest.webmanifest') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && res.type === 'basic') {
            const copy = res.clone();
            void caches.open(SHELL_CACHE).then((c) => c.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req)),
    );
    return;
  }

  // Hashed build assets & icons: cache-first with versioned cleanup on activate.
  if (isSafeStaticAsset(url)) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((res) => {
          if (res.ok && res.type === 'basic') {
            const copy = res.clone();
            void caches.open(ASSET_CACHE).then((c) => c.put(req, copy));
          }
          return res;
        });
      }),
    );
    return;
  }

  // SPA navigation requests: network-first, falling back to cached app shell offline.
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && res.type === 'basic') {
            const ct = res.headers.get('content-type') || '';
            if (ct.includes('text/html')) {
              const copy = res.clone();
              void caches.open(SHELL_CACHE).then((c) => c.put('/index.html', copy));
            }
          }
          return res;
        })
        .catch(() => caches.match('/index.html').then((m) => m || caches.match('/'))),
    );
  }
});

function sanitizeClickUrl(raw) {
  if (typeof raw !== 'string' || !raw.startsWith('/') || raw.startsWith('//')) {
    return '/';
  }
  try {
    const parsed = new URL(raw, self.location.origin);
    if (parsed.origin !== self.location.origin) return '/';
    if (parsed.pathname.startsWith('/api')) return '/';
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return '/';
  }
}

self.addEventListener('push', (event) => {
  let payload = {};
  if (event.data) {
    try {
      payload = event.data.json() || {};
    } catch {
      payload = { body: String(event.data.text() || '').slice(0, 200) };
    }
  }
  const title =
    typeof payload.title === 'string' && payload.title.trim()
      ? payload.title.trim().slice(0, 120)
      : 'Krikbuzz Live';
  const body =
    typeof payload.body === 'string' && payload.body.trim()
      ? payload.body.trim().slice(0, 260)
      : 'Match update available.';
  const tag =
    typeof payload.tag === 'string' && payload.tag.trim()
      ? payload.tag.trim().slice(0, 96)
      : 'krikbuzz-match';
  const targetUrl = sanitizeClickUrl(payload.url);

  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      tag,
      icon: '/icons/icon-192.png',
      badge: '/icons/icon-192.png',
      renotify: false,
      data: {
        url: targetUrl,
        cycle: typeof payload.cycle === 'number' ? payload.cycle : null,
        seq: typeof payload.seq === 'number' ? payload.seq : null,
      },
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const targetPath = sanitizeClickUrl(data.url);
  const absoluteUrl = new URL(targetPath, self.location.origin).href;

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windowClients) => {
      for (const client of windowClients) {
        try {
          if (new URL(client.url).origin === self.location.origin) {
            if ('navigate' in client && targetPath !== '/') {
              void client.navigate(absoluteUrl);
            }
            return client.focus();
          }
        } catch {
          /* skip unparseable client URL */
        }
      }
      return self.clients.openWindow(absoluteUrl);
    }),
  );
});
