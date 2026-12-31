// SPDX-FileCopyrightText: 2026 Axel-DaMage
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// /shared/[token] server load (#2572): the share surface behind the public
// share-proxy never exposes an API route — note data resolves here over the
// internal compose network. These tests pin the SSR fetch contract: internal
// base URL, token propagation and error mapping.
import { afterEach, describe, expect, it, vi } from 'vitest';

import { load } from './+page.server';

const SHARED = {
  note: { id: 7, title: 'Shared', content: 'body' },
  share_token: 'tok',
  role: 'viewer',
  collab_ws_url: 'wss://example.trycloudflare.com/yjs',
};

function callLoad(token: string, fetchImpl: typeof fetch) {
  return load({ params: { token }, fetch: fetchImpl } as never);
}

function jsonResponse(status: number, body: unknown = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('/shared/[token] +page.server load', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('fetches the note server-side from the internal API base', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, SHARED));
    const data = await callLoad('tok', fetchMock as never);
    expect(fetchMock).toHaveBeenCalledWith('http://api:8000/notes/shared/tok');
    expect(data).toEqual({ shared: SHARED, error: null });
  });

  it('honours VITE_INTERNAL_API_URL override', async () => {
    vi.stubEnv('VITE_INTERNAL_API_URL', 'http://internal:9999');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, SHARED));
    await callLoad('tok', fetchMock as never);
    expect(fetchMock).toHaveBeenCalledWith('http://internal:9999/notes/shared/tok');
  });

  it('url-encodes the token', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, SHARED));
    await callLoad('a/b?c', fetchMock as never);
    expect(fetchMock).toHaveBeenCalledWith('http://api:8000/notes/shared/a%2Fb%3Fc');
  });

  it('maps 404 to the notFound error', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(404));
    const data = await callLoad('missing', fetchMock as never);
    expect(data).toEqual({ shared: null, error: 'sharedNote.notFound' });
  });

  it('maps other non-OK responses to the generic load error', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(500));
    const data = await callLoad('tok', fetchMock as never);
    expect(data).toEqual({ shared: null, error: 'sharedNote.loadError' });
  });

  it('maps network failures to the generic load error', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('ECONNREFUSED'));
    const data = await callLoad('tok', fetchMock as never);
    expect(data).toEqual({ shared: null, error: 'sharedNote.loadError' });
  });

  it('rejects an empty token without calling fetch', async () => {
    const fetchMock = vi.fn();
    const data = await callLoad('', fetchMock as never);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(data).toEqual({ shared: null, error: 'sharedNote.missingToken' });
  });
});
