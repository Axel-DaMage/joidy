import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

const { apiMock, getTokenMock, remoteSyncedStoreMock } = vi.hoisted(() => {
  const state = { value: true };
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  const listeners = new Set<(value: boolean) => void>();
  return {
    remoteSyncedStoreMock: {
      // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
      subscribe: (cb: (value: boolean) => void) => {
        listeners.add(cb);
        cb(state.value);
        return () => listeners.delete(cb);
      },
      set: (value: boolean) => {
        state.value = value;
        for (const cb of listeners) cb(value);
      },
    },
    getTokenMock: vi.fn<() => string | null>(() => 'test-token'),
    apiMock: {
      gamification: {
        pomodoro: vi.fn(),
      },
      userSettings: {
        set: vi.fn(),
      },
    },
  };
});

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
  userSettingsRemoteSynced: remoteSyncedStoreMock,
}));

import {
  focusSession,
  isActive,
  queueNotificationIfActive,
  queuedNotifications,
  sessionMode,
  startFocusMode,
  stopFocusMode,
} from './focusMode';
import { uiSidebarOpen } from './ui';
import { showNotification } from './gamification';
import {
  breakMins,
  phase,
  pomodorosDone,
  resetTimer,
  running,
  secondsLeft,
  skipTimer,
  totalSec,
  workMins,
} from './pomodoro';
import { activeAlert, alarms, stopwatch, timers } from './timers';
import { patchUserSettings } from '$lib/utils/userSettings';

/** Reset the /timers engine stores — focus-mode session detection now reads
 * them, so leftover state must never leak between tests (#2484). */
function resetTimersEngine() {
  timers.set([]);
  stopwatch.set({ running: false, startedAt: null, baseMs: 0, laps: [] });
  alarms.set([]);
  activeAlert.set(null);
}

// NOTE: initPomodoroSettings() is intentionally never called here, so
// `pomodoroPrefsReady` stays false and patchUserSettings must never fire —
// any stray pref write from focus mode would be caught by the assertions.
describe('focus mode pomodoro personalization (#1890)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    workMins.set(25);
    breakMins.set(5);
    resetTimer();
    resetTimersEngine();
  });

  afterEach(() => {
    stopFocusMode();
    isActive.set(false);
    resetTimer();
    resetTimersEngine();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('does not change or persist workMins/breakMins on start', async () => {
    workMins.set(30);
    breakMins.set(8);
    resetTimer();

    startFocusMode();

    expect(get(isActive)).toBe(true);
    expect(get(workMins)).toBe(30);
    expect(get(breakMins)).toBe(8);

    // No pref write can land — the persist path was never triggered.
    await vi.advanceTimersByTimeAsync(600);
    expect(patchUserSettings).not.toHaveBeenCalled();
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
  });

  it('does not persist prefs even when a one-off duration is given', async () => {
    workMins.set(30);
    resetTimer();

    startFocusMode(undefined, 50);

    expect(get(workMins)).toBe(30);
    expect(get(breakMins)).toBe(5);
    await vi.advanceTimersByTimeAsync(600);
    expect(patchUserSettings).not.toHaveBeenCalled();
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
  });

  it('defaults the session length to the pomodoro workMins pref', () => {
    workMins.set(45);
    resetTimer();

    startFocusMode();

    expect(get(running)).toBe(true);
    expect(get(phase)).toBe('work');
    expect(get(secondsLeft)).toBe(45 * 60);
    expect(get(totalSec)).toBe(45 * 60);
    expect(get(focusSession).duration).toBe(45);
  });

  it('applies a one-off duration as a transient override for the work phase only', () => {
    workMins.set(30);
    resetTimer();

    startFocusMode('42', 50);

    // Countdown and progress fractions use the override…
    expect(get(secondsLeft)).toBe(50 * 60);
    expect(get(totalSec)).toBe(50 * 60);
    expect(get(focusSession).noteId).toBe('42');
    // …while the persisted prefs stay untouched.
    expect(get(workMins)).toBe(30);
    expect(get(breakMins)).toBe(5);
  });

  it('drops the one-off override once the work phase ends', () => {
    workMins.set(30);
    breakMins.set(8);
    resetTimer();
    startFocusMode(undefined, 50);

    // Work phase ends (skip) → break honors the user's break pref…
    skipTimer();
    expect(get(phase)).toBe('break');
    expect(get(totalSec)).toBe(8 * 60);

    // …and the next work phase is back to workMins, not the override.
    skipTimer();
    expect(get(phase)).toBe('work');
    expect(get(totalSec)).toBe(30 * 60);
    expect(get(secondsLeft)).toBe(30 * 60);
  });

  it('preserves an active session instead of resetting its countdown', () => {
    workMins.set(30);
    resetTimer();
    startFocusMode(undefined, 50);
    vi.advanceTimersByTime(10_000); // 10s elapsed
    const remaining = get(secondsLeft);

    // Re-entering focus mode mid-session must not restart the countdown.
    startFocusMode(undefined, 90);

    expect(get(secondsLeft)).toBe(remaining);
    expect(get(totalSec)).toBe(50 * 60);
  });
});

describe('focus mode timer-engine preservation (#2484)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    workMins.set(25);
    breakMins.set(5);
    resetTimer();
    resetTimersEngine();
  });

  afterEach(() => {
    stopFocusMode();
    isActive.set(false);
    resetTimer();
    resetTimersEngine();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('never resets or mints a competing pomodoro while a /timers countdown runs', () => {
    workMins.set(30);
    resetTimer();
    const endsAt = Date.now() + 12 * 60_000;
    timers.set([
      {
        id: 'tm-1',
        label: 'deep work',
        totalMs: 20 * 60_000,
        endsAt,
        remainingMs: 12 * 60_000,
        status: 'running',
      },
    ]);

    startFocusMode();

    // The enforcement overlay activates…
    expect(get(isActive)).toBe(true);
    // …but the pomodoro is exactly as it was — no reset, no fresh countdown.
    expect(get(running)).toBe(false);
    expect(get(phase)).toBe('work');
    expect(get(secondsLeft)).toBe(30 * 60);
    expect(get(pomodorosDone)).toBe(0);
    // The real countdown is untouched.
    expect(get(timers)[0].status).toBe('running');
    expect(get(timers)[0].endsAt).toBe(endsAt);
  });

  it('respects a paused countdown that still holds partial progress', () => {
    resetTimer();
    timers.set([
      {
        id: 'tm-2',
        label: '',
        totalMs: 10 * 60_000,
        endsAt: null,
        remainingMs: 4 * 60_000,
        status: 'paused',
      },
    ]);

    startFocusMode();

    expect(get(isActive)).toBe(true);
    expect(get(running)).toBe(false);
    expect(get(timers)[0].remainingMs).toBe(4 * 60_000);
  });

  it('ignores inert engine state — done timers, reset timers and scheduled alarms', () => {
    resetTimer();
    timers.set([
      {
        id: 'tm-done',
        label: '',
        totalMs: 10 * 60_000,
        endsAt: null,
        remainingMs: 0,
        status: 'done',
      },
      {
        // Paused back at full length (post-reset) — no elapsed progress.
        id: 'tm-reset',
        label: '',
        totalMs: 10 * 60_000,
        endsAt: null,
        remainingMs: 10 * 60_000,
        status: 'paused',
      },
    ]);
    alarms.set([
      {
        id: 'a-sched',
        hour: 8,
        minute: 0,
        label: '',
        days: [1, 2, 3],
        enabled: true,
        snoozeMinutes: 10,
        sound: 'beep',
      },
    ]);

    startFocusMode();

    // None of that is in-flight progress → a normal pomodoro starts.
    expect(get(isActive)).toBe(true);
    expect(get(running)).toBe(true);
    expect(get(phase)).toBe('work');
    expect(get(secondsLeft)).toBe(25 * 60);
  });

  it('respects a running stopwatch — no fresh pomodoro is minted', () => {
    resetTimer();
    stopwatch.set({ running: true, startedAt: Date.now() - 90_000, baseMs: 0, laps: [] });

    startFocusMode();

    expect(get(isActive)).toBe(true);
    expect(get(running)).toBe(false);
    expect(get(secondsLeft)).toBe(25 * 60);
    expect(get(stopwatch).running).toBe(true);
  });

  it('treats a snoozed alarm as in-flight but a merely scheduled one as inert', () => {
    resetTimer();
    alarms.set([
      {
        id: 'a-snooze',
        hour: 8,
        minute: 0,
        label: '',
        days: [],
        enabled: true,
        snoozeMinutes: 10,
        sound: 'beep',
        snoozedUntil: Date.now() + 5 * 60_000,
      },
    ]);

    startFocusMode();

    expect(get(isActive)).toBe(true);
    expect(get(running)).toBe(false); // the snooze countdown owns the clock
  });

  it('treats a ringing alarm alert as in-flight', () => {
    resetTimer();
    activeAlert.set({ kind: 'alarm', id: 'a-ring', label: 'stand up', sound: 'beep' });

    startFocusMode();

    expect(get(isActive)).toBe(true);
    expect(get(running)).toBe(false);
  });

  it('keeps pomodorosDone and resumes a work pomodoro paused at full length', () => {
    workMins.set(30);
    resetTimer();
    // The regression: paused work phase at full length with 2 pomodoros done —
    // the old `currentSecLeft < totalSeconds` check read this as idle and
    // resetTimer() zeroed the count.
    pomodorosDone.set(2);

    startFocusMode();

    expect(get(isActive)).toBe(true);
    expect(get(pomodorosDone)).toBe(2);
    expect(get(secondsLeft)).toBe(30 * 60);
    // The paused countdown resumes rather than being reset.
    expect(get(running)).toBe(true);
  });

  it('does not resume a paused pomodoro while the timers engine is active', () => {
    workMins.set(30);
    resetTimer();
    pomodorosDone.set(1);
    secondsLeft.set(12 * 60); // paused mid-work
    timers.set([
      {
        id: 'tm-3',
        label: '',
        totalMs: 20 * 60_000,
        endsAt: Date.now() + 12 * 60_000,
        remainingMs: 12 * 60_000,
        status: 'running',
      },
    ]);

    startFocusMode();

    // The timers engine owns the clock — the pomodoro is preserved verbatim,
    // not silently resumed into a second competing countdown.
    expect(get(isActive)).toBe(true);
    expect(get(running)).toBe(false);
    expect(get(secondsLeft)).toBe(12 * 60);
    expect(get(pomodorosDone)).toBe(1);
  });
});

describe('focus mode widget presentation (#2757)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    workMins.set(25);
    breakMins.set(5);
    resetTimer();
    resetTimersEngine();
    uiSidebarOpen.set(true);
  });

  afterEach(() => {
    stopFocusMode();
    isActive.set(false);
    sessionMode.set('immersive');
    uiSidebarOpen.set(true);
    resetTimer();
    resetTimersEngine();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('widget sessions skip the zen sidebar takeover', () => {
    startFocusMode(undefined, undefined, undefined, 'widget');

    expect(get(isActive)).toBe(true);
    expect(get(sessionMode)).toBe('widget');
    // The sidebar stays exactly as the user left it.
    expect(get(uiSidebarOpen)).toBe(true);
    // Session sync and the pomodoro link behave identically.
    expect(get(running)).toBe(true);
    expect(get(phase)).toBe('work');
  });

  it('immersive remains the default and still collapses the sidebar', () => {
    startFocusMode(undefined, undefined, 42);

    expect(get(sessionMode)).toBe('immersive');
    expect(get(uiSidebarOpen)).toBe(false);
    expect(get(focusSession).conceptId).toBe(42);
  });

  it('widget sessions show notifications directly instead of queueing', () => {
    startFocusMode(undefined, undefined, undefined, 'widget');

    queueNotificationIfActive('build done', 'info');

    expect(showNotification).toHaveBeenCalledWith('build done', 'info', undefined);
    expect(get(queuedNotifications)).toHaveLength(0);
  });

  it('immersive sessions still queue non-allowed notifications', () => {
    startFocusMode();

    queueNotificationIfActive('build done', 'info');

    expect(showNotification).not.toHaveBeenCalledWith('build done', 'info', undefined);
    expect(get(queuedNotifications)).toHaveLength(1);
  });

  it('stopFocusMode resets the presentation mode to immersive', () => {
    startFocusMode(undefined, undefined, undefined, 'widget');
    expect(get(sessionMode)).toBe('widget');

    stopFocusMode();

    expect(get(sessionMode)).toBe('immersive');
    // A widget session never collapsed the sidebar, so there is nothing to
    // restore — it must stay as the user left it.
    expect(get(uiSidebarOpen)).toBe(true);
  });
});
