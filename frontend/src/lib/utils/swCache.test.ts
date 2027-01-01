import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  apiNetworkFirst,
  cacheFirst,
  isCacheableApiResponse,
  navigateWithOfflineFallback,
  networkWithCacheFallback,
  routeRequest,
  stampCachedResponse,
  SW_CACHED_AT_HEADER,
  trimCache,
  type RuntimeCachePolicy,
} from './swCache';

// ── Mock CacheStorage ─────────────────────────────────────────────────────────
// In-memory Cache/CacheStorage pair. `keys()` preserves insertion order like
// the real API; `match` returns a clone so stored bodies stay undisturbed.

const keyOf = (input: Request | string): string =>
  typeof input === 'string' ? input : input.url;

class MockCache {
  private store = new Map<string, Response>();

  async match(input: Request | string): Promise<Response | undefined> {
    const hit = this.store.get(keyOf(input));
    return hit?.clone();
  }

  async put(input: Request | string, response: Response): Promise<void> {
    this.store.set(keyOf(input), response);
  }

  async delete(input: Request | string): Promise<boolean> {
    return this.store.delete(keyOf(input));
  }

  async keys(): Promise<Request[]> {
    return [...this.store.keys()].map((url) => new Request(url));
  }

  async add(input: Request | string): Promise<void> {
    const response = await fetch(input);
    if (!response.ok) throw new Error(`add failed: ${response.status}`);
    await this.put(input, response);
  }

  get size(): number {
    return this.store.size;
  }
}

class MockCacheStorage {
  private caches = new Map<string, MockCache>();

  async open(name: string): Promise<MockCache> {
    if (!this.caches.has(name)) this.caches.set(name, new MockCache());
    return this.caches.get(name)!;
  }

  async match(input: Request | string): Promise<Response | undefined> {
    for (const cache of this.caches.values()) {
      const hit = await cache.match(input);
      if (hit) return hit;
    }
    return undefined;
  }

  async has(name: string): Promise<boolean> {
    return this.caches.has(name);
  }

  async delete(name: string): Promise<boolean> {
    return this.caches.delete(name);
  }

  async keys(): Promise<string[]> {
    return [...this.caches.keys()];
  }

  // Test helpers (not part of the CacheStorage interface).
  openSync(name: string): MockCache {
    return this.caches.get(name)!;
  }
  hasSync(name: string): boolean {
    return this.caches.has(name);
  }
}

const ORIGIN = 'http://localhost';
const API_BASE = 'http://localhost:8000';
const ASSETS = ['/_app/immutable/chunks/abc123.js', '/icons/icon-192.png', '/manifest.webmanifest'];

const RUNTIME: RuntimeCachePolicy = { cacheName: 'joidy-runtime-v1', maxItems: 3 };
const API: RuntimeCachePolicy = {
  cacheName: 'joidy-runtime-api-v1',
  maxItems: 3,
  maxAgeMs: 60_000,
};

let cacheStorage: MockCacheStorage;
let fetchMock: ReturnType<typeof vi.fn>;

const okResponse = (body = 'ok') => new Response(body, { status: 200 });

// Navigation mode cannot be set through the Request constructor (the spec
// reserves it for the navigation algorithm) — override the prototype getter.
const navigationRequest = (url: string): Request => {
  const request = new Request(url);
  Object.defineProperty(request, 'mode', { value: 'navigate' });
  return request;
};

// Wait until the fire-and-forget putAndTrim chain inside the strategies has
// settled: a macrotask boundary drains every pending microtask hop of
// open → put → trim.
const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  cacheStorage = new MockCacheStorage();
  vi.stubGlobal('caches', cacheStorage);
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

describe('routeRequest (#2292)', () => {
  it('routes /_app/env.js to runtime-network-first, never the precache', () => {
    const request = new Request(`${ORIGIN}/_app/env.js`);
    expect(routeRequest(request, ORIGIN, API_BASE, ASSETS)).toBe('runtime-network-first');
  });

  it('routes /_app/version.json to runtime-network-first (same staleness fix)', () => {
    const request = new Request(`${ORIGIN}/_app/version.json`);
    expect(routeRequest(request, ORIGIN, API_BASE, ASSETS)).toBe('runtime-network-first');
  });

  it('routes hashed immutable assets to the precache', () => {
    const request = new Request(`${ORIGIN}/_app/immutable/chunks/abc123.js`);
    expect(routeRequest(request, ORIGIN, API_BASE, ASSETS)).toBe('precache-first');
  });

  it('routes other manifest assets (icons, manifest file) to the precache', () => {
    for (const path of ['/icons/icon-192.png', '/manifest.webmanifest']) {
      expect(routeRequest(new Request(`${ORIGIN}${path}`), ORIGIN, API_BASE, ASSETS)).toBe(
        'precache-first'
      );
    }
  });

  it('routes API GETs to api-network-first', () => {
    const request = new Request(`${API_BASE}/notes`);
    expect(routeRequest(request, ORIGIN, API_BASE, ASSETS)).toBe('api-network-first');
  });

  it('never caches authed API requests', () => {
    const request = new Request(`${API_BASE}/notes`, {
      headers: { authorization: 'Bearer token' },
    });
    expect(routeRequest(request, ORIGIN, API_BASE, ASSETS)).toBe('passthrough');
  });

  it('routes same-origin navigations to navigate', () => {
    expect(
      routeRequest(navigationRequest(`${ORIGIN}/notes`), ORIGIN, API_BASE, ASSETS)
    ).toBe('navigate');
  });

  it('routes same-origin misc GETs to runtime-network-first', () => {
    const request = new Request(`${ORIGIN}/manifest.json`);
    expect(routeRequest(request, ORIGIN, API_BASE, ASSETS)).toBe('runtime-network-first');
  });

  it('passes through non-GET, cross-origin and dev-server paths', () => {
    expect(
      routeRequest(
        new Request(`${ORIGIN}/notes`, { method: 'POST' }),
        ORIGIN,
        API_BASE,
        ASSETS
      )
    ).toBe('passthrough');
    expect(
      routeRequest(new Request('https://cdn.example.com/x.js'), ORIGIN, API_BASE, ASSETS)
    ).toBe('passthrough');
    expect(
      routeRequest(new Request(`${ORIGIN}/@vite/client`), ORIGIN, API_BASE, ASSETS)
    ).toBe('passthrough');
    expect(
      routeRequest(new Request(`${ORIGIN}/src/main.ts`), ORIGIN, API_BASE, ASSETS)
    ).toBe('passthrough');
  });
});

describe('split runtime caches (#2292)', () => {
  it('navigation burst cannot evict API fallback entries', async () => {
    fetchMock.mockResolvedValue(okResponse());

    // Seed the API cache, then flood the pages cache past its cap.
    await apiNetworkFirst(API, new Request(`${API_BASE}/notes`));
    for (let i = 0; i < 10; i++) {
      await navigateWithOfflineFallback(
        RUNTIME,
        navigationRequest(`${ORIGIN}/page-${i}`),
        '/offline'
      );
    }
    await flush();

    const apiCache = cacheStorage.openSync(API.cacheName);
    const pagesCache = cacheStorage.openSync(RUNTIME.cacheName);
    expect(pagesCache.size).toBe(RUNTIME.maxItems);
    expect(await apiCache.match(`${API_BASE}/notes`)).toBeDefined();
  });

  it('API burst cannot evict navigation entries either', async () => {
    fetchMock.mockResolvedValue(okResponse());

    await navigateWithOfflineFallback(RUNTIME, navigationRequest(`${ORIGIN}/home`), '/offline');
    for (let i = 0; i < 10; i++) {
      await apiNetworkFirst(API, new Request(`${API_BASE}/endpoint-${i}`));
    }
    await flush();

    const pagesCache = cacheStorage.openSync(RUNTIME.cacheName);
    const apiCache = cacheStorage.openSync(API.cacheName);
    expect(apiCache.size).toBe(API.maxItems);
    expect(await pagesCache.match(`${ORIGIN}/home`)).toBeDefined();
  });

  it('serves the cached API response offline after the split', async () => {
    fetchMock.mockResolvedValueOnce(okResponse('{"notes":[]}'));
    await apiNetworkFirst(API, new Request(`${API_BASE}/notes`));
    await flush();

    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    const fallback = await apiNetworkFirst(API, new Request(`${API_BASE}/notes`));
    expect(fallback.status).toBe(200);
    expect(await fallback.text()).toBe('{"notes":[]}');
  });

  it('returns 503 when the API was never cached and the network is down', async () => {
    fetchMock.mockRejectedValue(new TypeError('offline'));
    const response = await apiNetworkFirst(API, new Request(`${API_BASE}/notes`));
    expect(response.status).toBe(503);
  });
});

describe('/_app/env.js path (#2292)', () => {
  const envRequest = () => new Request(`${ORIGIN}/_app/env.js`);

  it('always hits the network when online — no stale precached copy', async () => {
    // Even with a cached copy present, network-first returns the fresh body.
    const cache = await cacheStorage.open(RUNTIME.cacheName);
    await cache.put(envRequest(), okResponse('export const PUBLIC_API_URL="old"'));

    fetchMock.mockResolvedValueOnce(okResponse('export const PUBLIC_API_URL="new"'));
    const response = await networkWithCacheFallback(RUNTIME, envRequest());
    expect(await response.text()).toBe('export const PUBLIC_API_URL="new"');
  });

  it('stores the fresh copy in the runtime cache (offline fallback only)', async () => {
    fetchMock.mockResolvedValueOnce(okResponse('export const PUBLIC_API_URL="x"'));
    await networkWithCacheFallback(RUNTIME, envRequest());
    await flush();
    expect(await cacheStorage.openSync(RUNTIME.cacheName).match(`${ORIGIN}/_app/env.js`)).toBeDefined();
  });

  it('falls back to the cached copy only when the network is down', async () => {
    const cache = await cacheStorage.open(RUNTIME.cacheName);
    await cache.put(envRequest(), okResponse('export const PUBLIC_API_URL="cached"'));

    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    const response = await networkWithCacheFallback(RUNTIME, envRequest());
    expect(response.status).toBe(200);
    expect(await response.text()).toBe('export const PUBLIC_API_URL="cached"');
  });
});

describe('cacheFirst', () => {
  it('serves precached assets without touching the network', async () => {
    const request = new Request(`${ORIGIN}/_app/immutable/chunks/abc123.js`);
    const cache = await cacheStorage.open('joidy-precache-v1');
    await cache.put(request, okResponse('bundled'));

    const response = await cacheFirst('joidy-precache-v1', request);
    expect(await response.text()).toBe('bundled');
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('isCacheableApiResponse', () => {
  it('rejects error responses and user-varying or private payloads', () => {
    expect(isCacheableApiResponse(new Response('x', { status: 500 }))).toBe(false);
    expect(
      isCacheableApiResponse(new Response('x', { headers: { vary: 'Authorization' } }))
    ).toBe(false);
    expect(isCacheableApiResponse(new Response('x', { headers: { vary: '*' } }))).toBe(false);
    expect(
      isCacheableApiResponse(new Response('x', { headers: { 'cache-control': 'no-store' } }))
    ).toBe(false);
    expect(
      isCacheableApiResponse(new Response('x', { headers: { 'cache-control': 'private' } }))
    ).toBe(false);
    expect(isCacheableApiResponse(okResponse())).toBe(true);
  });
});

describe('trimCache TTL + FIFO', () => {
  it('stamps cached responses and purges entries past maxAgeMs', async () => {
    const request = new Request(`${API_BASE}/old`);
    const stale = stampCachedResponse(okResponse(), Date.now() - 120_000);
    const cache = await cacheStorage.open(API.cacheName);
    await cache.put(request, stale);
    await cache.put(new Request(`${API_BASE}/fresh`), stampCachedResponse(okResponse()));

    await trimCache(API);

    expect(await cache.match(`${API_BASE}/old`)).toBeUndefined();
    expect(await cache.match(`${API_BASE}/fresh`)).toBeDefined();
  });

  it('evicts oldest entries FIFO once over maxItems', async () => {
    const cache = await cacheStorage.open(RUNTIME.cacheName);
    for (let i = 0; i < 5; i++) {
      await cache.put(new Request(`${ORIGIN}/p${i}`), stampCachedResponse(okResponse()));
    }
    await trimCache(RUNTIME); // maxItems: 3
    expect(await cache.match(`${ORIGIN}/p0`)).toBeUndefined();
    expect(await cache.match(`${ORIGIN}/p1`)).toBeUndefined();
    expect(await cache.match(`${ORIGIN}/p2`)).toBeDefined();
    expect(cache.size).toBe(3);
  });

  it('stamped header is readable on the stored copy', async () => {
    const stamped = stampCachedResponse(okResponse(), 1234567890);
    expect(stamped.headers.get(SW_CACHED_AT_HEADER)).toBe('1234567890');
  });
});
