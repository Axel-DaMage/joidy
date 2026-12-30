import { version } from '$app/env';
import { PUBLIC_API_PORT, PUBLIC_API_URL } from '$app/env/public';
import { assets, immutable } from '$app/manifest';
import { resolve } from '$app/paths';
import { resolveBrowserApiBase } from '../lib/utils/apiBase';
import {
  apiNetworkFirst,
  cacheFirst,
  navigateWithOfflineFallback,
  networkWithCacheFallback,
  routeRequest,
  type RuntimeCachePolicy,
} from '../lib/utils/swCache';

// Three caches with different lifecycles:
// - PRECACHE holds the hashed build assets + offline fallback. It is wiped
//   and rebuilt on every SW version bump. Only ASSETS may be stored here —
//   dynamic `/_app/*` endpoints (env.js, version.json) are generated without
//   a content hash and would otherwise go stale until the next version bump,
//   which is exactly the defect #2292 fixes.
// - RUNTIME holds same-origin, non-authed GETs that are neither precached
//   assets nor API calls: navigations, /_app/env.js, /manifest.json. It is
//   size-capped and is also wiped on logout from the page side (see
//   session.ts) so no data can leak across users on a shared profile (#1310).
// - RUNTIME_API holds public (unauthed) API GET responses kept as offline
//   fallbacks. Split out of RUNTIME (#2292) under its own FIFO cap + TTL so
//   a navigation burst can never evict the API fallbacks — and vice versa.
const PRECACHE = `joidy-precache-${version}`;
const RUNTIME = `joidy-runtime-${version}`;
const RUNTIME_API = `joidy-runtime-api-${version}`;
const KNOWN_CACHES = [PRECACHE, RUNTIME, RUNTIME_API];
const OFFLINE_URL = '/offline';

// Pages/misc: navigations are bursty, so the cap stays small — a deep visit
// history has little offline value. API: larger cap so a reasonable spread of
// endpoints survives offline; 24h TTL purges stale fallbacks during trims.
const RUNTIME_POLICY: RuntimeCachePolicy = { cacheName: RUNTIME, maxItems: 40 };
const API_POLICY: RuntimeCachePolicy = {
  cacheName: RUNTIME_API,
  maxItems: 80,
  maxAgeMs: 24 * 60 * 60 * 1000,
};

// `immutable` covers the hashed Vite output, `assets` everything in `static`.
// Both are base-path-relative, so resolve them to absolute pathnames that can
// be matched against `url.pathname` in the fetch handler.
const ASSETS = [...immutable, ...assets].map((asset) => resolve(asset.path));

// The API lives on a different base URL (default http://host:8000), so a
// pathname check like `/api/` can never match — resolve the real base with
// the same helper the page uses (lib/utils/apiBase.ts). Kit 3 loads dynamic
// public env in service workers at runtime via /_app/env.js (see the
// vite-plugin-sveltekit-service-worker-env prelude), so a port-fallback'd
// PUBLIC_API_PORT or a full PUBLIC_API_URL resolves correctly here too
// (#1487, #1582) — but only while env.js itself is fetched fresh, which is
// why it is routed network-first instead of through the precache (#2292).
// `self.location` is the SW scope origin — same host the page resolves
// against. The match must be on the whole base, not just the origin: a
// subpath PUBLIC_API_URL (https://example.com/api) shares the page origin,
// and origin-only matching would swallow every navigation. The trailing-slash
// strip keeps the `${API_BASE}/` prefix match working for a verbatim
// VITE_API_URL like `http://localhost:8000/`.
const API_BASE = resolveBrowserApiBase(
  PUBLIC_API_URL,
  PUBLIC_API_PORT,
  import.meta.env.VITE_API_URL as string | undefined,
  self.location
).replace(/\/+$/, '');

self.addEventListener('install', (event) => {
  async function addFilesToCache() {
    const cache = await caches.open(PRECACHE);
    // Per-asset guard: a single failed asset must not reject the whole
    // install (cache.addAll is atomic-fragile).
    await Promise.all(
      ASSETS.map((asset) =>
        cache.add(asset).catch(() => {
          // Asset missing or network hiccup — it will be cached lazily on
          // first fetch via cacheFirst instead of bricking the install.
        })
      )
    );
    // Cache the offline fallback page explicitly.
    try {
      const offlineResponse = await fetch(OFFLINE_URL);
      if (offlineResponse.ok) {
        await cache.put(OFFLINE_URL, offlineResponse.clone());
      }
    } catch {
      // Offline page may not be available during dev; it will still be fetched on demand.
    }
  }
  event.waitUntil(addFilesToCache());
  // NOTE: no unconditional self.skipWaiting() here. The new SW waits until
  // the page posts 'joidy:skip-waiting' (user-confirmed update banner).
  // Activating mid-session would wipe caches out from under open pages and
  // break pending lazy import()s (#1310).
});

self.addEventListener('activate', (event) => {
  async function activate() {
    // Version bump: drop every cache that is not the current precache/runtime
    // set — including legacy `joidy-cache-*` entries that may hold responses
    // cached before authed requests were excluded, and pre-#2292 runtime
    // caches whose contents were mixed navigations + API responses.
    for (const key of await caches.keys()) {
      if (!KNOWN_CACHES.includes(key)) {
        await caches.delete(key);
      }
    }
    await self.clients.claim();
  }
  event.waitUntil(activate());
});

self.addEventListener('fetch', (event) => {
  switch (routeRequest(event.request, self.location.origin, API_BASE, ASSETS)) {
    case 'api-network-first':
      event.respondWith(apiNetworkFirst(API_POLICY, event.request));
      break;
    case 'precache-first':
      event.respondWith(cacheFirst(PRECACHE, event.request));
      break;
    case 'navigate':
      event.respondWith(navigateWithOfflineFallback(RUNTIME_POLICY, event.request, OFFLINE_URL));
      break;
    case 'runtime-network-first':
      event.respondWith(networkWithCacheFallback(RUNTIME_POLICY, event.request));
      break;
    default:
      // 'passthrough' — let the browser handle it untouched.
      break;
  }
});

self.addEventListener('push', (event) => {
  // Non-JSON push payloads used to throw in .json() and silently drop the
  // notification — parse defensively and fall back to the raw text.
  async function handlePush() {
    let data: { title?: string; body?: string; url?: string } = {};
    try {
      data = event.data?.json() ?? {};
    } catch {
      try {
        const text = await event.data?.text();
        if (text) data = { body: text };
      } catch {
        /* keep the default notification */
      }
    }

    const title = data.title || 'Joidy';
    await self.registration.showNotification(title, {
      body: data.body,
      icon: '/icons/icon-192.png',
      badge: '/icons/icon-192.png',
      vibrate: [200, 100, 200],
      data: { url: data.url || '/' },
    });
  }
  event.waitUntil(handlePush());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data as { url?: string } | undefined)?.url || '/';
  event.waitUntil(
    (async () => {
      // Focus an existing app window when possible instead of always
      // opening a new one; fall back to openWindow with the payload URL.
      const clientList = (await self.clients.matchAll({
        type: 'window',
        includeUncontrolled: true,
      })) as WindowClient[];
      const client = clientList.find((c) => 'focus' in c);
      if (client) {
        await client.focus();
        try {
          await client.navigate(url);
        } catch {
          /* navigate may fail; the focus still applied */
        }
      } else {
        await self.clients.openWindow(url);
      }
    })()
  );
});

// ── Background Sync ───────────────────────────────────────────────────────────
// When supported, register a sync tag so the browser retries pending outbox
// changes once connectivity is restored (even if the page is closed). On the
// sync event we postMessage all controlled clients so they call processOutbox.

const SYNC_TAG = 'joidy-outbox-sync';

self.addEventListener('message', (event) => {
  const type = event.data?.type;
  // User confirmed the "update available" banner — activate the waiting SW.
  if (type === 'joidy:skip-waiting') {
    event.waitUntil(self.skipWaiting());
  }
  // Page requested a full cache wipe (e.g. on logout/session reset).
  if (type === 'joidy:clear-caches') {
    event.waitUntil(clearAllCaches());
  }
  // Allow the page to request a Background Sync registration.
  if (type === 'joidy:register-sync') {
    registerBackgroundSync();
  }
});

async function clearAllCaches(): Promise<void> {
  for (const key of await caches.keys()) {
    if (key.startsWith('joidy-')) {
      await caches.delete(key);
    }
  }
}

async function registerBackgroundSync(): Promise<void> {
  try {
    if ('sync' in self.registration) {
      await self.registration.sync.register(SYNC_TAG);
    }
  } catch {
    // Background Sync may be unavailable (e.g. iOS Safari); ignore silently.
  }
}

self.addEventListener('sync', (event) => {
  if (event.tag === SYNC_TAG) {
    event.waitUntil(notifyClientsToSync());
  }
});

async function notifyClientsToSync(): Promise<void> {
  const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  for (const client of clients) {
    client.postMessage({ type: 'joidy:sync' });
  }
}
