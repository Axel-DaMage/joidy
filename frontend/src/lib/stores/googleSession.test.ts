import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

// jsdom supplies localStorage; $app/env is mocked so `browser` is true.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

const statusMock = vi.fn();
vi.mock('$lib/api', () => ({
  api: {
    google: {
      status: (...args: unknown[]) => statusMock(...args),
    },
  },
}));

// Controllable auth gate (#2686): the watch must only poll while a
// session exists. Mirrors the isAuthenticated store contract — subscribe
// fires the current value synchronously and returns an unsubscribe.
const sessionAuth = vi.hoisted(() => {
  let authed = true;
  const subs = new Set<(_v: boolean) => void>();
  return {
    setAuthed(v: boolean) {
      authed = v;
      for (const run of subs) run(v);
    },
    isAuthenticated: {
      subscribe(run: (_v: boolean) => void) {
        subs.add(run);
        run(authed);
        return () => {
          subs.delete(run);
        };
      },
    },
  };
});
vi.mock('./session', () => ({
  SESSION_RESET_EVENT: 'joidy:session-reset',
  isAuthenticated: sessionAuth.isAuthenticated,
}));

import {
  googleReconnectNeeded,
  refreshGoogleSession,
  dismissGoogleReconnect,
  markGoogleIntentionallyDisconnected,
  initGoogleSessionWatch,
} from './googleSession';

const WAS_KEY = 'joidy-google-was-connected';
const DISMISSED_KEY = 'joidy-google-reconnect-dismissed';

describe('googleSession watch (#2237)', () => {
  beforeEach(() => {
    localStorage.clear();
    googleReconnectNeeded.set(false);
    statusMock.mockReset();
    sessionAuth.setAuthed(true);
  });

  it('stays quiet for installs that never connected', async () => {
    statusMock.mockResolvedValue({ connected: false });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(false);
    expect(localStorage.getItem(WAS_KEY)).toBeNull();
  });

  it('records the flag on a live connection', async () => {
    statusMock.mockResolvedValue({ connected: true });
    await refreshGoogleSession();
    expect(localStorage.getItem(WAS_KEY)).toBe('1');
    expect(get(googleReconnectNeeded)).toBe(false);
  });

  it('raises the banner when a seen connection drops', async () => {
    statusMock.mockResolvedValue({ connected: true });
    await refreshGoogleSession();
    statusMock.mockResolvedValue({ connected: false });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(true);
  });

  it('clears the banner after a successful reconnect', async () => {
    localStorage.setItem(WAS_KEY, '1');
    googleReconnectNeeded.set(true);
    statusMock.mockResolvedValue({ connected: true });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(false);
    expect(localStorage.getItem(DISMISSED_KEY)).toBeNull();
  });

  it('dismissal hides the banner until the next connect cycle', async () => {
    localStorage.setItem(WAS_KEY, '1');
    statusMock.mockResolvedValue({ connected: false });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(true);

    dismissGoogleReconnect();
    expect(get(googleReconnectNeeded)).toBe(false);
    expect(localStorage.getItem(DISMISSED_KEY)).toBe('1');

    // Still disconnected + dismissed → stays hidden on the next tick.
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(false);
  });

  it('raises the banner on a server-confirmed dead grant without a local flag (#2483)', async () => {
    // The backend saw Google answer invalid_grant — the user WAS connected
    // even if this browser never observed `connected: true` (e.g. the flag
    // lives on another device).
    statusMock.mockResolvedValue({ connected: false, reauth_required: true });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(true);
  });

  it('keeps a dismissed banner hidden for a dead grant too (#2483)', async () => {
    localStorage.setItem(DISMISSED_KEY, '1');
    statusMock.mockResolvedValue({ connected: false, reauth_required: true });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(false);
  });

  it('intentional disconnect never raises the banner', async () => {
    statusMock.mockResolvedValue({ connected: true });
    await refreshGoogleSession();

    markGoogleIntentionallyDisconnected();
    expect(localStorage.getItem(WAS_KEY)).toBeNull();

    statusMock.mockResolvedValue({ connected: false });
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(false);
  });

  it('ignores status check failures and keeps last state', async () => {
    localStorage.setItem(WAS_KEY, '1');
    statusMock.mockRejectedValue(new Error('api down'));
    await refreshGoogleSession();
    expect(get(googleReconnectNeeded)).toBe(false);
  });

  it('polls silently so an outage never spams network-error toasts (#2285)', async () => {
    statusMock.mockResolvedValue({ connected: false });
    await refreshGoogleSession();
    expect(statusMock).toHaveBeenCalledWith({ silent: true });
  });

  it('re-init clears the previous interval instead of leaking it (#2296)', async () => {
    vi.useFakeTimers();
    try {
      statusMock.mockResolvedValue({ connected: false });
      const cleanup1 = initGoogleSessionWatch();
      const cleanup2 = initGoogleSessionWatch();
      const callsAfterInit = statusMock.mock.calls.length;

      // One poll tick must produce exactly one status check — a leaked
      // interval would fire a second one.
      await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
      expect(statusMock.mock.calls.length).toBe(callsAfterInit + 1);

      cleanup1();
      cleanup2();
      await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
      expect(statusMock.mock.calls.length).toBe(callsAfterInit + 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('stays idle while unauthenticated, polls after login, stops on logout (#2686)', async () => {
    vi.useFakeTimers();
    try {
      sessionAuth.setAuthed(false);
      statusMock.mockResolvedValue({ connected: false });
      const cleanup = initGoogleSessionWatch();
      await vi.advanceTimersByTimeAsync(0);
      expect(statusMock).not.toHaveBeenCalled();

      // Login → immediate check, then the 5-minute cadence.
      sessionAuth.setAuthed(true);
      await vi.advanceTimersByTimeAsync(0);
      expect(statusMock).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
      expect(statusMock).toHaveBeenCalledTimes(2);

      // Logout → interval torn down, no further polls.
      sessionAuth.setAuthed(false);
      await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
      expect(statusMock).toHaveBeenCalledTimes(2);
      cleanup();
    } finally {
      vi.useRealTimers();
    }
  });
});
