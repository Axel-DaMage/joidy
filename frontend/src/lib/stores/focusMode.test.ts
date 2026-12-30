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
  showNotification: vi.fn(),
  showXPGain: vi.fn(),
  pingActivity: vi.fn(() => Promise.resolve()),
}));

vi.mock('$lib/utils/userSettings', () => ({
  loadUserSettings: vi.fn(() => ({})),
  patchUserSettings: vi.fn(),
  userSettingsRemoteSynced: remoteSyncedStoreMock,
}));

import { focusSession, isActive, startFocusMode, stopFocusMode } from './focusMode';
import {
  breakMins,
  phase,
  resetTimer,
  running,
  secondsLeft,
  skipTimer,
  totalSec,
  workMins,
} from './pomodoro';
import { patchUserSettings } from '$lib/utils/userSettings';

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
  });

  afterEach(() => {
    stopFocusMode();
    isActive.set(false);
    resetTimer();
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
