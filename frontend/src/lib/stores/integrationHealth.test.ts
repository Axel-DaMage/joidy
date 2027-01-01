import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

// jsdom supplies localStorage; $app/env is mocked so `browser` is true.
vi.mock('$app/env', () => ({ browser: true, dev: false }));
vi.mock('$app/paths', () => ({ resolve: (p: string) => p }));

const healthMock = vi.fn();
vi.mock('$lib/api', () => ({
  api: {
    integrations: {
      health: (...args: unknown[]) => healthMock(...args),
      healthCheck: vi.fn(),
    },
  },
}));

const queueMock = vi.fn();
vi.mock('./focusMode', () => ({
  queueNotificationIfActive: (...args: unknown[]) => queueMock(...args),
}));

const recordMock = vi.fn();
vi.mock('./notifications', () => ({
  recordNotification: (...args: unknown[]) => recordMock(...args),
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
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import {
  integrationHealth,
  degradedIntegrations,
  refreshIntegrationHealth,
  applyIntegrationHealthEvent,
  initIntegrationHealthWatch,
} from './integrationHealth';

const SEEN_KEY = 'joidy-integration-health-seen';

function snapshot(entries: Record<string, Partial<{ state: string; since: string | null; notified: boolean }>>) {
  return {
    checked_at: '2026-02-09T12:00:00+00:00',
    integrations: Object.fromEntries(
      Object.entries(entries).map(([name, e]) => [
        name,
        { state: e.state ?? 'connected', since: e.since ?? null, notified: e.notified ?? false },
      ])
    ),
  };
}

describe('integrationHealth watch (#2515)', () => {
  beforeEach(() => {
    localStorage.clear();
    integrationHealth.set({});
    healthMock.mockReset();
    queueMock.mockReset();
    recordMock.mockReset();
    sessionAuth.setAuthed(true);
  });

  it('holds the fetched snapshot and derives degraded names', async () => {
    healthMock.mockResolvedValue(
      snapshot({
        github: { state: 'needs_reauth', since: '2026-02-09T11:00:00+00:00', notified: true },
        google: { state: 'connected', since: '2026-02-01T00:00:00+00:00' },
        spotify: { state: 'not_configured' },
      })
    );
    await refreshIntegrationHealth();
    expect(get(degradedIntegrations)).toEqual(['github']);
    expect(get(integrationHealth).google.state).toBe('connected');
  });

  it('toasts once for a degraded episode discovered via the snapshot', async () => {
    const entry = { state: 'needs_reauth', since: '2026-02-09T11:00:00+00:00', notified: true };
    healthMock.mockResolvedValue(snapshot({ github: entry }));
    await refreshIntegrationHealth();
    expect(queueMock).toHaveBeenCalledTimes(1);
    const [msg, type, href] = queueMock.mock.calls[0];
    expect(msg).toContain('GitHub');
    expect(type).toBe('error');
    expect(href).toBe('/settings#integrations');

    // Same episode on the next poll → no repeat toast.
    await refreshIntegrationHealth();
    expect(queueMock).toHaveBeenCalledTimes(1);
  });

  it('does not toast for never-configured integrations', async () => {
    healthMock.mockResolvedValue(snapshot({ github: { state: 'not_configured' } }));
    await refreshIntegrationHealth();
    expect(queueMock).not.toHaveBeenCalled();
    expect(get(degradedIntegrations)).toEqual([]);
  });

  it('re-arms after recovery: a fresh episode toasts again', async () => {
    healthMock.mockResolvedValue(
      snapshot({ github: { state: 'error', since: '2026-02-09T11:00:00+00:00', notified: true } })
    );
    await refreshIntegrationHealth();
    expect(queueMock).toHaveBeenCalledTimes(1);

    healthMock.mockResolvedValue(
      snapshot({ github: { state: 'connected', since: '2026-02-09T12:00:00+00:00' } })
    );
    await refreshIntegrationHealth();
    expect(get(degradedIntegrations)).toEqual([]);

    healthMock.mockResolvedValue(
      snapshot({ github: { state: 'error', since: '2026-02-09T13:00:00+00:00', notified: true } })
    );
    await refreshIntegrationHealth();
    expect(queueMock).toHaveBeenCalledTimes(2);
  });

  it('keeps last state when the fetch fails', async () => {
    healthMock.mockRejectedValue(new Error('api down'));
    await refreshIntegrationHealth();
    expect(get(integrationHealth)).toEqual({});
    expect(queueMock).not.toHaveBeenCalled();
    expect(healthMock).toHaveBeenCalledWith({ silent: true });
  });

  it('WS degraded event updates the entry and toasts with dedup', () => {
    applyIntegrationHealthEvent({
      type: 'integration_health',
      event: 'degraded',
      integration: 'google',
      state: 'needs_reauth',
      since: '2026-02-09T11:30:00+00:00',
    });
    expect(get(integrationHealth).google.state).toBe('needs_reauth');
    expect(get(degradedIntegrations)).toEqual(['google']);
    expect(queueMock).toHaveBeenCalledTimes(1);

    // Same episode replayed → dedup by name:state:since.
    applyIntegrationHealthEvent({
      event: 'degraded',
      integration: 'google',
      state: 'needs_reauth',
      since: '2026-02-09T11:30:00+00:00',
    });
    expect(queueMock).toHaveBeenCalledTimes(1);
  });

  it('WS recovered event clears the indicator and records history (no toast)', () => {
    applyIntegrationHealthEvent({
      event: 'degraded',
      integration: 'spotify',
      state: 'error',
      since: '2026-02-09T11:30:00+00:00',
    });
    expect(get(degradedIntegrations)).toEqual(['spotify']);

    applyIntegrationHealthEvent({
      event: 'recovered',
      integration: 'spotify',
      state: 'connected',
      since: '2026-02-09T12:30:00+00:00',
    });
    expect(get(degradedIntegrations)).toEqual([]);
    expect(get(integrationHealth).spotify.state).toBe('connected');
    expect(recordMock).toHaveBeenCalledTimes(1);
    expect(queueMock).toHaveBeenCalledTimes(1); // only the degraded toast
  });

  it('persists the seen-episode map across reloads (localStorage)', async () => {
    const entry = { state: 'error', since: '2026-02-09T11:00:00+00:00', notified: true };
    healthMock.mockResolvedValue(snapshot({ gmail: entry }));
    await refreshIntegrationHealth();
    expect(JSON.parse(localStorage.getItem(SEEN_KEY) ?? '{}')).toEqual({
      gmail: 'error|2026-02-09T11:00:00+00:00',
    });
  });

  it('ignores malformed WS events', () => {
    applyIntegrationHealthEvent({ event: 'degraded' });
    applyIntegrationHealthEvent({ type: 'integration_health', integration: 'github' });
    expect(get(integrationHealth)).toEqual({});
    expect(queueMock).not.toHaveBeenCalled();
  });

  it('stays idle while unauthenticated, polls after login, stops on logout (#2686)', async () => {
    vi.useFakeTimers();
    try {
      sessionAuth.setAuthed(false);
      healthMock.mockResolvedValue(snapshot({}));
      const cleanup = initIntegrationHealthWatch();
      await vi.advanceTimersByTimeAsync(0);
      expect(healthMock).not.toHaveBeenCalled();

      // Login → immediate fetch, then the 5-minute cadence.
      sessionAuth.setAuthed(true);
      await vi.advanceTimersByTimeAsync(0);
      expect(healthMock).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
      expect(healthMock).toHaveBeenCalledTimes(2);

      // Logout → interval + visibilitychange listener torn down.
      sessionAuth.setAuthed(false);
      await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
      expect(healthMock).toHaveBeenCalledTimes(2);
      cleanup();
    } finally {
      vi.useRealTimers();
    }
  });
});
