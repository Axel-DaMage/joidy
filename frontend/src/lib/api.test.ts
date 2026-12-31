import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));
vi.mock('./stores/notifications', () => ({ showNotification: vi.fn() }));
// session.ts → $lib/utils/indexedDB; IndexedDB is unavailable in jsdom.
vi.mock('$lib/utils/indexedDB', () => ({ clearUserData: vi.fn() }));

import { api } from './api';
import { session } from './stores/session';
import { showNotification } from './stores/notifications';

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

describe('silent option suppresses error toasts (#2285)', () => {
  it('does not toast the network error for a silent request', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(api.google.status({ silent: true })).rejects.toThrow('Failed to fetch');
    expect(showNotification).not.toHaveBeenCalled();
  });

  it('does not toast the server error for a silent request', async () => {
    fetchMock.mockResolvedValue(resStub({ detail: 'boom' }, 500));
    await expect(api.sync.conflicts({ silent: true })).rejects.toThrow('500');
    expect(showNotification).not.toHaveBeenCalled();
  });

  it('still toasts the network error for a non-silent request', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(api.sync.status()).rejects.toThrow('Failed to fetch');
    expect(showNotification).toHaveBeenCalledWith(expect.any(String), 'error');
  });
});

describe('chatStream 401 → refresh → retry (#2149)', () => {
  it('refreshes an expired access token and retries the stream once', async () => {
    fetchMock
      .mockResolvedValueOnce(resStub('', 401))
      .mockResolvedValueOnce(resStub({ access_token: 'jwt-new', refresh_token: 'rt-new' }))
      .mockResolvedValueOnce(resStub({ status: 'success', response: 'hola' }));

    const result = await api.ai.chatStream([{ role: 'user', content: 'q' }], null, {});

    expect(result.status).toBe('success');
    expect(fetchMock).toHaveBeenCalledTimes(3);
    // Second call is the refresh POST; third is the retried stream.
    expect(String(fetchMock.mock.calls[1][0])).toContain('/auth/refresh');
    expect(String(fetchMock.mock.calls[2][0])).toContain('/ai/chat/stream');
    const retryInit = fetchMock.mock.calls[2][1] as { headers: Record<string, string> };
    expect(retryInit.headers.Authorization).toBe('Bearer jwt-new');
    // No logout: the session survives with the renewed token.
    expect(get(session)?.token).toBe('jwt-new');
    expect(get(session)?.refreshToken).toBe('rt-new');
    expect(showNotification).not.toHaveBeenCalled();
  });

  it('streams SSE tokens after a mid-request token refresh', async () => {
    const sse = new TextEncoder().encode(
      'event: token\ndata: {"text":"Hel"}\n\n' +
        'event: token\ndata: {"text":"lo"}\n\n' +
        'event: done\ndata: {}\n\n'
    );
    const streamRes = {
      ...resStub(''),
      headers: {
        get: (k: string) => (k.toLowerCase() === 'content-type' ? 'text/event-stream' : null),
      },
      body: new ReadableStream({
        start(c) {
          c.enqueue(sse);
          c.close();
        },
      }),
    } as unknown as Response;
    fetchMock
      .mockResolvedValueOnce(resStub('', 401))
      .mockResolvedValueOnce(resStub({ access_token: 'jwt-new', refresh_token: 'rt-new' }))
      .mockResolvedValueOnce(streamRes);

    const tokens: string[] = [];
    let doneData: unknown;
    const result = await api.ai.chatStream([{ role: 'user', content: 'q' }], null, {
      onToken: (text) => tokens.push(text),
      onDone: (d) => (doneData = d),
    });

    expect(result.status).toBe('streamed');
    expect(tokens.join('')).toBe('Hello');
    expect(doneData).toEqual({});
    expect(get(session)?.token).toBe('jwt-new');
  });

  it('logs out only when the silent refresh also fails', async () => {
    fetchMock
      .mockResolvedValueOnce(resStub('', 401))
      .mockResolvedValueOnce(resStub('', 401));

    await expect(
      api.ai.chatStream([{ role: 'user', content: 'q' }], null, {})
    ).rejects.toThrow('401');

    expect(get(session)).toBeNull();
    expect(showNotification).toHaveBeenCalledWith(expect.any(String), 'error');
  });
});

describe('multi-user endpoints (#2589)', () => {
  it('hits the sessions list and self-revoke routes', async () => {
    fetchMock.mockResolvedValue(resStub([]));
    await api.auth.sessions({ silent: true });
    expect(String(fetchMock.mock.calls[0][0])).toContain('/auth/sessions');
    expect(fetchMock.mock.calls[0][1].method).toBe('GET');

    fetchMock.mockResolvedValue(resStub('', 204));
    await api.auth.revokeSession('fam-9');
    expect(String(fetchMock.mock.calls[1][0])).toContain('/auth/sessions/fam-9');
    expect(fetchMock.mock.calls[1][1].method).toBe('DELETE');
  });

  it('hits the self-service profile and password routes', async () => {
    fetchMock.mockResolvedValue(resStub({ id: 1, username: 'alice', role: 'admin' }));
    const me = await api.users.me({ silent: true });
    expect(String(fetchMock.mock.calls[0][0])).toContain('/users/me');
    expect(me.username).toBe('alice');

    fetchMock.mockResolvedValue(resStub({ id: 1 }));
    await api.users.updateMe({ username: 'alice2' });
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    // ProfileUpdateRequest accepts `username` only — nothing else may ship.
    expect(JSON.parse(fetchMock.mock.calls[1][1].body as string)).toEqual({
      username: 'alice2',
    });

    fetchMock.mockResolvedValue(resStub({ status: 'ok' }));
    await api.users.changeMyPassword({ current_password: 'old', new_password: 'new' });
    expect(String(fetchMock.mock.calls[2][0])).toContain('/users/me/password');
    expect(fetchMock.mock.calls[2][1].method).toBe('POST');
  });

  it('hits the admin user CRUD and sessions-revoke routes', async () => {
    fetchMock.mockResolvedValue(resStub([]));
    await api.users.list({ silent: true });
    expect(String(fetchMock.mock.calls[0][0])).toContain('/users');

    fetchMock.mockResolvedValue(resStub({ id: 2, username: 'bob' }));
    await api.users.create({ username: 'bob', role: 'viewer' });
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body as string)).toMatchObject({
      username: 'bob',
      role: 'viewer',
    });

    fetchMock.mockResolvedValue(resStub({ id: 2, is_active: false }));
    await api.users.update(2, { role: 'editor', is_active: false });
    expect(String(fetchMock.mock.calls[2][0])).toContain('/users/2');
    expect(fetchMock.mock.calls[2][1].method).toBe('PATCH');

    fetchMock.mockResolvedValue(resStub('', 204));
    await api.users.revokeSessions(2);
    expect(String(fetchMock.mock.calls[3][0])).toContain('/users/2/sessions');
    expect(fetchMock.mock.calls[3][1].method).toBe('DELETE');

    fetchMock.mockResolvedValue(resStub('', 204));
    await api.users.remove(2);
    expect(fetchMock.mock.calls[4][1].method).toBe('DELETE');
  });
});
