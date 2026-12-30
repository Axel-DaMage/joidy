// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import { describe, it, expect, beforeEach, vi } from 'vitest';

// jsdom supplies localStorage; $app/env is mocked so `browser` is true.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { statusMock } = vi.hoisted(() => ({ statusMock: vi.fn() }));
vi.mock('$lib/api', () => ({
  api: {
    github: {
      status: (...args: unknown[]) => statusMock(...args),
    },
  },
}));

// session.ts pulls in IndexedDB (absent in jsdom) — spy on the wrapper.
vi.mock('$lib/utils/indexedDB', () => ({ clearUserData: vi.fn() }));

function deferred<T>() {
  let resolve!: (_v: T) => void;
  let reject!: (_e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('github status store (#2504)', () => {
  beforeEach(() => {
    statusMock.mockReset();
    localStorage.clear();
    vi.resetModules();
  });

  async function load() {
    return await import('./github');
  }

  it('shares one in-flight request across non-force callers', async () => {
    const { getGithubStatus } = await load();
    statusMock.mockResolvedValue({ connected: true, username: 'octocat' });

    const [a, b] = await Promise.all([getGithubStatus(), getGithubStatus()]);

    expect(a).toEqual({ connected: true, username: 'octocat' });
    expect(b).toEqual(a);
    expect(statusMock).toHaveBeenCalledTimes(1);
  });

  it('force does not join a stale in-flight request', async () => {
    const { getGithubStatus } = await load();
    // Scenario from the issue: the always-mounted status-bar pill fired a
    // non-force status fetch just before the OAuth exchange completed —
    // checkGithubStatus(force) must not await that stale snapshot.
    const stale = deferred<{ connected: boolean; username: string | null }>();
    statusMock
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce({ connected: true, username: 'octocat' });

    const inflightPoll = getGithubStatus();
    const forced = getGithubStatus(true);

    await expect(forced).resolves.toEqual({ connected: true, username: 'octocat' });
    expect(statusMock).toHaveBeenCalledTimes(2);

    stale.resolve({ connected: false, username: null });
    await expect(inflightPoll).resolves.toEqual({ connected: false, username: null });
  });

  it('a late-resolving stale request cannot overwrite the fresh cache', async () => {
    const { getGithubStatus } = await load();
    const stale = deferred<{ connected: boolean; username: string | null }>();
    statusMock
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValue({ connected: true, username: 'octocat' });

    const inflightPoll = getGithubStatus();
    await getGithubStatus(true); // connected — seeds the cache

    // The pre-connect request resolves afterwards with the old snapshot.
    stale.resolve({ connected: false, username: null });
    await inflightPoll;

    // Non-force consumers must still see the connected state from cache.
    const status = await getGithubStatus();
    expect(status).toEqual({ connected: true, username: 'octocat' });
    expect(statusMock).toHaveBeenCalledTimes(2);
  });

  it('serves cached results within the TTL without refetching', async () => {
    const { getGithubStatus } = await load();
    statusMock.mockResolvedValue({ connected: true, username: 'octocat' });

    await getGithubStatus();
    const again = await getGithubStatus();

    expect(again).toEqual({ connected: true, username: 'octocat' });
    expect(statusMock).toHaveBeenCalledTimes(1);
  });
});
