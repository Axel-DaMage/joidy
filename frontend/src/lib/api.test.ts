import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));
vi.mock('./stores/notifications', () => ({ showNotification: vi.fn() }));
// session.ts → $lib/utils/indexedDB; IndexedDB is unavailable in jsdom.
vi.mock('$lib/utils/indexedDB', () => ({ clearUserData: vi.fn() }));

import { api } from './api';
import { session } from './stores/session';

const SESSION = {
  id: 'u1',
  username: 'alice',
  token: 'jwt-abc',
  refreshToken: 'jwt-rt',
  preferences: { theme: 'dark' as const, timezone: 'UTC', language: 'en' },
  createdAt: '2025-01-01T00:00:00Z',
};

/** Minimal fetch Response stand-in covering the members req()/chatStream use. */
function resStub(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: `HTTP ${status}`,
    headers: { get: (k: string) => headers[k.toLowerCase()] ?? null },
    text: async () => (typeof body === 'string' ? body : JSON.stringify(body)),
    json: async () => body,
  } as Response;
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
  localStorage.clear();
  session.login(SESSION);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('GET inflight dedup (#2151)', () => {
  it('shares one fetch between identical concurrent GETs', async () => {
    let release: (_v: unknown) => void = () => {};
    fetchMock.mockImplementation(
      () =>
        new Promise((r) => {
          release = r;
        })
    );
    const p1 = api.sync.status();
    const p2 = api.sync.status();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    release(resStub({ last_sync_time: null }));
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1).toEqual(r2);
  });

  it('does not share a fetch across different header overrides', async () => {
    fetchMock.mockResolvedValue(resStub({ connected: true }));
    await Promise.all([
      api.github.status({ silent: true, headers: { 'X-Acct': 'a' } }),
      api.github.status({ silent: true, headers: { 'X-Acct': 'b' } }),
    ]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('still dedups when the header overrides are identical', async () => {
    let release: (_v: unknown) => void = () => {};
    fetchMock.mockImplementation(
      () =>
        new Promise((r) => {
          release = r;
        })
    );
    const p1 = api.github.status({ silent: true, headers: { 'X-Acct': 'a' } });
    const p2 = api.github.status({ silent: true, headers: { 'X-Acct': 'a' } });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    release(resStub({ connected: true }));
    await Promise.all([p1, p2]);
  });

  it('skips dedup when the caller passes an AbortSignal', async () => {
    fetchMock.mockResolvedValue(resStub({ connected: true }));
    const a = new AbortController();
    const b = new AbortController();
    await Promise.all([
      api.github.status({ silent: true, signal: a.signal }),
      api.github.status({ silent: true, signal: b.signal }),
    ]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe('guarded success-body parse (#2151)', () => {
  it('resolves undefined for a 2xx with an empty body', async () => {
    fetchMock.mockResolvedValue(resStub(''));
    await expect(api.sync.status()).resolves.toBeUndefined();
  });

  it('resolves undefined for a bare 205 with no payload', async () => {
    fetchMock.mockResolvedValue(resStub('', 205));
    await expect(api.sync.status()).resolves.toBeUndefined();
  });

  it('parses a 204 that still carries a JSON body', async () => {
    fetchMock.mockResolvedValue(resStub({ ok: true }, 204));
    await expect(api.sync.status()).resolves.toEqual({ ok: true });
  });
});
