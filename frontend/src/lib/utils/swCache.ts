// Service-worker request routing and runtime-cache policies (#2292). The
// strategy functions used to live inline in src/service-worker/index.ts; they
// are extracted here so vitest can exercise them against a mocked
// CacheStorage + fetch. This module is intentionally free of $app/* imports —
// the SW entry wires in the kit-specific constants (version, asset manifest,
// resolved API base), same convention as lib/utils/apiBase.ts.

/** Strategy the fetch handler should apply to a request. */
export type SwRoute =
  // Not intercepted — the browser handles it (non-GET, cross-origin,
  // authed API calls, dev-server paths).
  | 'passthrough'
  // Public API GET → network-first into the dedicated API runtime cache.
  | 'api-network-first'
  // Hashed build/static asset → cache-first into the precache.
  | 'precache-first'
  // Document navigation → network-first with offline-page fallback.
  | 'navigate'
  // Anything else same-origin (e.g. /_app/env.js, /manifest.json) →
  // network-first into the pages/misc runtime cache.
  | 'runtime-network-first';

export interface RuntimeCachePolicy {
  /** CacheStorage name this policy reads/writes. */
  cacheName: string;
  /** FIFO cap — oldest entries are evicted past this size. */
  maxItems: number;
  /**
   * Optional TTL: entries stamped older than this are purged during
   * trimCache. TTL is a hygiene bound, not a freshness gate — an expired
   * entry is still a valid offline fallback until it is trimmed.
   */
  maxAgeMs?: number;
}

// Header stamped on responses stored in the runtime caches so trimCache can
// expire them without keeping a side index. Internal to the SW; the stamped
// copy only ever lives inside CacheStorage.
export const SW_CACHED_AT_HEADER = 'x-sw-cached-at';

/**
 * Decide which strategy handles a request. This is the routing table the
 * fetch listener in src/service-worker/index.ts dispatches on — keep the two
 * in sync.
 *
 * #2292: only manifest entries (hashed immutable assets + static files) may
 * hit the precache. `/_app/env.js` and `/_app/version.json` are generated
 * dynamically per deploy without a content hash — routing them cacheFirst
 * into the precache served stale copies until the next SW version bump, so
 * env/port-fallback changes were invisible to installed clients. They fall
 * through to `runtime-network-first` now.
 */
export function routeRequest(
  request: Request,
  selfOrigin: string,
  apiBase: string,
  assets: readonly string[]
): SwRoute {
  if (request.method !== 'GET') return 'passthrough';

  const url = new URL(request.url);
  // The API may live on another origin OR share ours under a subpath — the
  // match must be on the whole base, never just the origin (see the comment
  // at API_BASE in service-worker/index.ts).
  const isApiRequest = url.href === apiBase || url.href.startsWith(`${apiBase}/`);

  // Only intercept same-origin requests and calls to the API origin.
  // Everything else (cross-origin APIs, websockets, dev paths) is left to
  // the browser untouched.
  if (url.origin !== selfOrigin && !isApiRequest) return 'passthrough';
  if (!url.protocol.startsWith('http')) return 'passthrough';
  if (
    url.pathname.startsWith('/@') ||
    url.pathname.startsWith('/node_modules/') ||
    url.pathname.startsWith('/src/')
  ) {
    return 'passthrough';
  }

  if (isApiRequest) {
    // Requests carrying credentials are never cached and never served from
    // cache — otherwise one user's data could be served to the next user of
    // the same browser profile. Let them hit the network directly.
    return request.headers.has('authorization') ? 'passthrough' : 'api-network-first';
  }

  if (assets.includes(url.pathname)) return 'precache-first';
  if (request.mode === 'navigate') return 'navigate';
  return 'runtime-network-first';
}

// Whether a public (unauthed) API response is safe to keep in the runtime
// cache. Honors `Vary: Authorization`/`*` and `Cache-Control: no-store|private`
// so endpoints that vary by user are never persisted.
export function isCacheableApiResponse(response: Response): boolean {
  if (!response.ok) return false;
  const vary = (response.headers.get('vary') ?? '').toLowerCase();
  if (vary.includes('authorization') || vary.includes('*')) return false;
  const cacheControl = (response.headers.get('cache-control') ?? '').toLowerCase();
  if (cacheControl.includes('no-store') || cacheControl.includes('private')) return false;
  return true;
}

// Clone-with-stamp: responses put into the runtime caches carry their
// put-time so a TTL'd policy can expire them later.
export function stampCachedResponse(response: Response, at: number = Date.now()): Response {
  const headers = new Headers(response.headers);
  headers.set(SW_CACHED_AT_HEADER, String(at));
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

// Fire-and-forget store+trim: the response is returned to the page without
// waiting on CacheStorage, and a quota/serialize failure must not surface as
// an unhandled rejection in the SW.
function putAndTrim(policy: RuntimeCachePolicy, request: Request, response: Response): void {
  // Clone eagerly — the live response body may already be streaming to the
  // page by the time the CacheStorage promises resolve.
  const stamped = stampCachedResponse(response.clone());
  caches
    .open(policy.cacheName)
    .then((cache) => cache.put(request, stamped))
    .then(() => trimCache(policy))
    .catch(() => {
      /* best-effort caching */
    });
}

export async function cacheFirst(cacheName: string, request: Request): Promise<Response> {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  if (cached) return cached;

  try {
    const response = await fetch(request);
    if (response.ok) {
      void cache.put(request, response.clone()).catch(() => {
        /* best-effort caching */
      });
    }
    return response;
  } catch {
    return new Response('Offline', { status: 503 });
  }
}

// Network-first for public API GETs: fresh data when online, cached fallback
// offline. Populates the dedicated API runtime cache so the offline
// `cache.match` fallback can hit (#2292 split it out of the shared runtime
// cache so navigation bursts cannot evict these entries).
export async function apiNetworkFirst(
  policy: RuntimeCachePolicy,
  request: Request
): Promise<Response> {
  try {
    const response = await fetch(request);
    if (isCacheableApiResponse(response)) {
      putAndTrim(policy, request, response);
    }
    return response;
  } catch {
    const cache = await caches.open(policy.cacheName);
    const cached = await cache.match(request);
    return cached || new Response('Offline', { status: 503 });
  }
}

// Network-first for same-origin non-asset GETs that are not navigations —
// /_app/env.js, /_app/version.json, /manifest.json and friends. Always fresh
// online (this is what un-stales the dynamic public env, #2292); the cached
// copy only serves as an offline fallback.
export async function networkWithCacheFallback(
  policy: RuntimeCachePolicy,
  request: Request
): Promise<Response> {
  try {
    const response = await fetch(request);
    if (response.ok) {
      putAndTrim(policy, request, response);
    }
    return response;
  } catch {
    const cached = await caches.match(request);
    if (cached) return cached;
    return new Response('Offline', { status: 503 });
  }
}

export async function navigateWithOfflineFallback(
  policy: RuntimeCachePolicy,
  request: Request,
  offlineUrl: string
): Promise<Response> {
  try {
    const response = await fetch(request);
    if (response.ok) {
      putAndTrim(policy, request, response);
    }
    return response;
  } catch {
    const cached = await caches.match(request);
    if (cached) return cached;
    const offlinePage = await caches.match(offlineUrl);
    if (offlinePage) return offlinePage;
    return new Response('Offline', { status: 503 });
  }
}

// Bounded runtime cache: entries stamped older than maxAgeMs are purged
// first, then oldest-first FIFO eviction brings the rest under the cap
// (CacheStorage.keys() preserves insertion order).
export async function trimCache(policy: RuntimeCachePolicy): Promise<void> {
  try {
    const cache = await caches.open(policy.cacheName);
    const keys = await cache.keys();
    const alive: Request[] = [];
    for (const key of keys) {
      if (policy.maxAgeMs !== undefined) {
        const stored = await cache.match(key);
        const at = Number(stored?.headers.get(SW_CACHED_AT_HEADER) ?? NaN);
        if (Number.isFinite(at) && Date.now() - at > policy.maxAgeMs) {
          await cache.delete(key);
          continue;
        }
      }
      alive.push(key);
    }
    const excess = alive.length - policy.maxItems;
    for (let i = 0; i < excess; i++) {
      await cache.delete(alive[i]);
    }
  } catch {
    /* best-effort eviction */
  }
}
