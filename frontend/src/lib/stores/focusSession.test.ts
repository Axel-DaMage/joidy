import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

const { apiMock, getTokenMock } = vi.hoisted(() => ({
  getTokenMock: vi.fn<() => string | null>(() => 'test-token'),
  apiMock: {
    focus: {
      startSession: vi.fn(),
      sendEvent: vi.fn(),
      finishSession: vi.fn(),
      sessions: vi.fn(),
      stats: vi.fn(),
      getRules: vi.fn(),
      putRules: vi.fn(),
      rulePresets: vi.fn(),
      exportRules: vi.fn(),
      importRules: vi.fn(),
    },
    gamification: {
      pomodoro: vi.fn(),
    },
    userSettings: {
      set: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/stores/session', () => ({
  getToken: getTokenMock,
  SESSION_RESET_EVENT: 'joidy:session-reset',
}));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

vi.mock('./gamification', () => ({
  applyStats: vi.fn(),
  showNotification: vi.fn(),
  showXPGain: vi.fn(),
  pingActivity: vi.fn(() => Promise.resolve()),
}));

vi.mock('$lib/utils/userSettings', () => ({
  loadUserSettings: vi.fn(() => ({})),
  patchUserSettings: vi.fn(),
  userSettingsRemoteSynced: {
    subscribe: (cb: (_v: boolean) => void) => { cb(true); return () => {}; },
  },
}));

import {
  isActive,
  startFocusMode,
  stopFocusMode,
  sessionClientId,
  distractionCount,
  recordDistraction,
  initFocusDistractionTracking,
  isFocusRouteAllowedNow,
  abandonConfirmOpen,
  pendingAbandonTarget,
  requestAbandon,
  cancelAbandon,
  confirmAbandon,
  allowedRoutes,
} from './focusMode';
import { resetTimer, workMins, breakMins } from './pomodoro';

const SESSION_RECORD_KEY = 'joidy-focus-session-v2';

async function flush() {
  // The sync chain is pure microtasks — a couple of ticks drain it.
  await vi.advanceTimersByTimeAsync(0);
  await vi.advanceTimersByTimeAsync(0);
}

describe('focus session sync (#1912)', () => {
  let cleanupTracking: (() => void) | null = null;
  let visibility: 'visible' | 'hidden' | 'prerender' | 'unloaded' = 'visible';

  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.focus.startSession.mockResolvedValue({ id: 42 });
    apiMock.focus.sendEvent.mockResolvedValue({ session_id: 42, nag_sent: false });
    apiMock.focus.finishSession.mockResolvedValue({ status: 'completed' });
    visibility = 'visible';
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => visibility,
    });
    workMins.set(25);
    breakMins.set(5);
    resetTimer();
    localStorage.clear();
    cleanupTracking = initFocusDistractionTracking();
  });

  afterEach(() => {
    stopFocusMode();
    isActive.set(false);
    resetTimer();
    cleanupTracking?.();
    cleanupTracking = null;
    localStorage.clear();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('POSTs a session once with a stable client id, and does not re-POST on re-entry', async () => {
    startFocusMode('7', 25);
    await flush();

    expect(apiMock.focus.startSession).toHaveBeenCalledTimes(1);
    const payload = apiMock.focus.startSession.mock.calls[0][0];
    expect(payload.planned_minutes).toBe(25);
    expect(payload.note_id).toBe(7); // SessionStart.note_id is int | None server-side
    expect(payload.client_session_id).toBe(get(sessionClientId));

    // Re-entering mid-session preserves the identity — no second POST.
    startFocusMode('7', 50);
    await flush();
    expect(apiMock.focus.startSession).toHaveBeenCalledTimes(1);
  });

  it('drops the sync context on session reset — a new session mints a fresh client id (#2284)', async () => {
    startFocusMode('7', 25);
    await flush();
    const firstClientId = apiMock.focus.startSession.mock.calls[0][0].client_session_id;
    expect(typeof firstClientId).toBe('string');

    window.dispatchEvent(new Event('joidy:session-reset'));
    await flush();

    // Live session state is gone — and no finish POST was enqueued against
    // dead credentials.
    expect(get(sessionClientId)).toBeNull();
    expect(get(isActive)).toBe(false);
    expect(get(distractionCount)).toBe(0);
    expect(localStorage.getItem(SESSION_RECORD_KEY)).toBeNull();
    expect(apiMock.focus.finishSession).not.toHaveBeenCalled();

    // The next session must NOT resume the previous account's client id.
    apiMock.focus.startSession.mockClear();
    startFocusMode('7', 25);
    await flush();
    expect(apiMock.focus.startSession).toHaveBeenCalledTimes(1);
    const nextClientId = apiMock.focus.startSession.mock.calls[0][0].client_session_id;
    expect(nextClientId).not.toBe(firstClientId);
  });

  it('reuses a persisted client_session_id so a retried start dedupes server-side', async () => {
    localStorage.setItem(
      SESSION_RECORD_KEY,
      JSON.stringify({
        clientSessionId: 'resume-me',
        startedAt: Date.now(),
        noteId: null,
        plannedMinutes: 25,
      })
    );
    startFocusMode();
    await flush();
    expect(apiMock.focus.startSession).toHaveBeenCalledWith(
      expect.objectContaining({ client_session_id: 'resume-me' })
    );
  });

  it('sends events against the server session id once start resolves', async () => {
    startFocusMode();
    await flush();
    recordDistraction('nav', { to: '/graph' });
    await flush();
    expect(apiMock.focus.sendEvent).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ type: 'nav' })
    );
    expect(get(distractionCount)).toBe(1);
  });

  it('dedupes the same event type inside the 2s window', async () => {
    startFocusMode();
    await flush();
    recordDistraction('nav');
    recordDistraction('nav');
    recordDistraction('nav');
    await flush();
    expect(apiMock.focus.sendEvent).toHaveBeenCalledTimes(1);
    expect(get(distractionCount)).toBe(1);

    // Outside the dedup window it counts again.
    vi.advanceTimersByTime(2100);
    recordDistraction('nav');
    await flush();
    expect(apiMock.focus.sendEvent).toHaveBeenCalledTimes(2);
    // Server ack reports the authoritative count — the store adopts it.
    expect(apiMock.focus.sendEvent).toHaveBeenLastCalledWith(
      42,
      expect.objectContaining({ type: 'nav' })
    );
  });

  it('adopts the server-reported distraction_count from the event ack', async () => {
    apiMock.focus.sendEvent.mockResolvedValue({ session_id: 42, distraction_count: 7, nag_sent: true });
    startFocusMode();
    await flush();
    recordDistraction('blur');
    await flush();
    expect(get(distractionCount)).toBe(7);
  });

  it('counts one blur per away episode — blur + visibilityhidden do not double-count', async () => {
    startFocusMode();
    await flush();
    apiMock.focus.sendEvent.mockClear();

    window.dispatchEvent(new Event('blur'));
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    expect(get(distractionCount)).toBe(1);

    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
    await flush();
    // blur + return, never a second blur for the same episode.
    const types = apiMock.focus.sendEvent.mock.calls.map((c) => c[1].type);
    expect(types).toEqual(['blur', 'return']);
    expect(get(distractionCount)).toBe(1);
  });

  it('emits idle once after the threshold while still away, then return on come-back', async () => {
    startFocusMode();
    await flush();
    apiMock.focus.sendEvent.mockClear();

    window.dispatchEvent(new Event('blur'));
    expect(get(distractionCount)).toBe(1);
    vi.advanceTimersByTime(5 * 60 * 1000 + 100);
    window.dispatchEvent(new Event('focus'));
    await flush();

    const types = apiMock.focus.sendEvent.mock.calls.map((c) => c[1].type);
    expect(types).toEqual(['blur', 'idle', 'return']);
    expect(get(distractionCount)).toBe(2); // blur + idle count; return does not
  });

  it('ignores blur/focus when no session is active', async () => {
    window.dispatchEvent(new Event('blur'));
    window.dispatchEvent(new Event('focus'));
    await flush();
    expect(apiMock.focus.sendEvent).not.toHaveBeenCalled();
    expect(get(distractionCount)).toBe(0);
  });

  it('finishes explicit completion as completed and manual stop/confirmAbandon as abandoned', async () => {
    startFocusMode();
    await flush();
    vi.advanceTimersByTime(10_000);
    stopFocusMode({ status: 'completed' });
    await flush();
    expect(apiMock.focus.finishSession).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ status: 'completed', elapsed_seconds: expect.any(Number) })
    );

    apiMock.focus.finishSession.mockClear();
    startFocusMode();
    await flush();
    requestAbandon('/goals');
    expect(get(abandonConfirmOpen)).toBe(true);
    expect(get(pendingAbandonTarget)).toBe('/goals');
    const target = confirmAbandon();
    expect(target).toBe('/goals');
    expect(get(isActive)).toBe(false);
    await flush();
    expect(apiMock.focus.finishSession).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ status: 'abandoned' })
    );

    apiMock.focus.finishSession.mockClear();
    startFocusMode();
    await flush();
    stopFocusMode();
    await flush();
    expect(apiMock.focus.finishSession).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ status: 'abandoned' })
    );
  });

  it('cancelAbandon clears the pending navigation without stopping', () => {
    startFocusMode();
    requestAbandon('/graph');
    cancelAbandon();
    expect(get(abandonConfirmOpen)).toBe(false);
    expect(get(pendingAbandonTarget)).toBeNull();
    expect(get(isActive)).toBe(true);
  });

  it('allows allowlisted routes plus the session start path during the guard check', () => {
    allowedRoutes.set(['/', '/notes']);
    startFocusMode(); // starts on jsdom's '/' — the session path is always allowed
    expect(isFocusRouteAllowedNow('/notes?id=4')).toBe(true);
    expect(isFocusRouteAllowedNow('/graph')).toBe(false);
    expect(isFocusRouteAllowedNow('/')).toBe(true);
  });
});
