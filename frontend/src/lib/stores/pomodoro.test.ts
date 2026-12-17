import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

const { apiMock, getTokenMock, remoteSyncState, remoteSyncedStoreMock } = vi.hoisted(() => {
  const state = { value: true };
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  const listeners = new Set<(value: boolean) => void>();
  return {
    remoteSyncState: state,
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

vi.mock('$lib/stores/session', () => ({ getToken: getTokenMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

vi.mock('./gamification', () => ({
  showNotification: vi.fn(),
}));

vi.mock('$lib/utils/userSettings', () => ({
  loadUserSettings: vi.fn(() => ({})),
  patchUserSettings: vi.fn(),
  userSettingsRemoteSynced: remoteSyncedStoreMock,
}));

import {
  phase,
  resetTimer,
  setSessionWorkMinutes,
  skipTimer,
  startTimer,
  running,
  totalSec,
  workMins,
  breakMins,
  secondsLeft,
  initPomodoroSettings,
} from './pomodoro';
import { patchUserSettings } from '$lib/utils/userSettings';
import { logger } from '$lib/utils/logger';

const WORK_MS = 25 * 60 * 1000;
const TICK_MS = 1000;

// The first tick fires 1s after startTimer(), so a workMins-minute session
// completes after workMins*60 ticks + 1.
function finishPhase(minutes: number) {
  return vi.advanceTimersByTimeAsync(minutes * 60 * 1000 + TICK_MS);
}

describe('pomodoro XP awarding', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    resetTimer();
  });

  afterEach(() => {
    resetTimer();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('calls the API when a work session completes naturally', async () => {
    startTimer();
    expect(get(running)).toBe(true);

    await finishPhase(25);

    expect(apiMock.gamification.pomodoro).toHaveBeenCalledTimes(1);
    expect(apiMock.gamification.pomodoro).toHaveBeenCalledWith({
      duration_minutes: 25,
      pomodoro_id: expect.any(String),
    });
    expect(get(phase)).toBe('break');
  });

  it('does not award XP when the session is skipped', () => {
    startTimer();
    vi.advanceTimersByTime(5 * 60 * 1000);

    skipTimer();

    expect(apiMock.gamification.pomodoro).not.toHaveBeenCalled();
    expect(get(phase)).toBe('break');
  });

  it('does not award XP on break completion', async () => {
    startTimer();
    await finishPhase(25);
    apiMock.gamification.pomodoro.mockClear();

    await finishPhase(5);

    expect(get(phase)).toBe('work');
    expect(apiMock.gamification.pomodoro).not.toHaveBeenCalled();
  });

  it('fails silently when the API is down', async () => {
    apiMock.gamification.pomodoro.mockRejectedValue(new Error('network down'));

    startTimer();
    await finishPhase(25);

    expect(get(phase)).toBe('break');
    expect(get(running)).toBe(true);
  });

  it('uses the configured work duration', async () => {
    workMins.set(45);
    resetTimer();
    startTimer();

    await finishPhase(45);

    expect(apiMock.gamification.pomodoro).toHaveBeenCalledWith({
      duration_minutes: 45,
      pomodoro_id: expect.any(String),
    });
  });
});

describe('pomodoro session work-minutes override (#1890)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    workMins.set(25);
    breakMins.set(5);
    resetTimer();
  });

  afterEach(() => {
    resetTimer();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('overrides totalSec in the work phase without touching or persisting prefs', async () => {
    setSessionWorkMinutes(50);

    expect(get(totalSec)).toBe(50 * 60);
    expect(get(workMins)).toBe(25);

    // The override never enters the workMins/breakMins persist path.
    await vi.advanceTimersByTimeAsync(600);
    expect(patchUserSettings).not.toHaveBeenCalled();
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
  });

  it('only applies to the work phase', () => {
    setSessionWorkMinutes(50);
    phase.set('break');
    expect(get(totalSec)).toBe(5 * 60);
    phase.set('longBreak');
    expect(get(totalSec)).toBe(15 * 60);
    phase.set('work');
    expect(get(totalSec)).toBe(50 * 60);
  });

  it('is cleared when the work phase ends', () => {
    setSessionWorkMinutes(50);
    phase.set('work');
    secondsLeft.set(50 * 60);

    skipTimer(); // work -> break: override dies with the phase
    skipTimer(); // break -> work: back to the user's prefs

    expect(get(phase)).toBe('work');
    expect(get(totalSec)).toBe(25 * 60);
    expect(get(secondsLeft)).toBe(25 * 60);
  });

  it('is cleared by resetTimer', () => {
    setSessionWorkMinutes(50);
    expect(get(totalSec)).toBe(50 * 60);

    resetTimer();

    expect(get(totalSec)).toBe(25 * 60);
    expect(get(secondsLeft)).toBe(25 * 60);
  });

  it('awards XP for the overridden session length on natural completion', async () => {
    setSessionWorkMinutes(50);
    secondsLeft.set(50 * 60);
    startTimer();

    vi.setSystemTime(Date.now() + 50 * 60 * 1000 + 5_000);
    await vi.advanceTimersByTimeAsync(TICK_MS);

    expect(apiMock.gamification.pomodoro).toHaveBeenCalledWith({
      duration_minutes: 50,
      pomodoro_id: expect.any(String),
    });
  });
});

describe('pomodoro wall-clock countdown (#1306)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    workMins.set(25);
    resetTimer();
  });

  afterEach(() => {
    resetTimer();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('derives remaining time from the clock, not the tick count', async () => {
    startTimer();
    // Simulate a hidden tab: the clock jumps 60s with no tick firing — the
    // next tick must still report the true remaining time (61s elapsed once
    // that tick itself consumes a second).
    vi.setSystemTime(Date.now() + 60_000);
    await vi.advanceTimersByTimeAsync(TICK_MS);

    expect(get(secondsLeft)).toBe(25 * 60 - 61);
  });

  it('completes on real wall-clock time even when ticks were skipped', async () => {
    startTimer();
    // Whole 25-min phase elapses with zero ticks (throttled background tab):
    // the very next tick must end the phase instead of decrementing once.
    vi.setSystemTime(Date.now() + WORK_MS + 5_000);
    await vi.advanceTimersByTimeAsync(TICK_MS);

    expect(get(phase)).toBe('break');
    expect(apiMock.gamification.pomodoro).toHaveBeenCalledTimes(1);
  });

  it('resyncs and advances overdue phases when the tab becomes visible', () => {
    startTimer();
    vi.setSystemTime(Date.now() + WORK_MS + 1_000);

    const visSpy = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));

    expect(get(phase)).toBe('break');
    visSpy.mockRestore();
  });

  it('does not resync while the tab is still hidden', async () => {
    startTimer();
    vi.setSystemTime(Date.now() + WORK_MS + 1_000);

    const visSpy = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    document.dispatchEvent(new Event('visibilitychange'));

    // No tick ran → phase stays on work (the overdue advance fires on the
    // next real tick or on becoming visible).
    expect(get(phase)).toBe('work');
    visSpy.mockRestore();
  });
});

describe('pomodoro prefs backend mirror (#1819)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLAudioElement.prototype, 'play').mockResolvedValue(undefined);
    apiMock.gamification.pomodoro.mockResolvedValue({ xp_awarded: 15 });
    apiMock.userSettings.set.mockResolvedValue({ key: 'pomodoro', value: {} });
    remoteSyncState.value = true;
    // Unlocks `pomodoroPrefsReady` so persisted prefs reach the mirror.
    initPomodoroSettings();
  });

  afterEach(() => {
    resetTimer();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('mirrors debounced pref writes to user_settings:pomodoro', async () => {
    workMins.set(30);
    breakMins.set(10);
    // Both writes coalesce into a single debounced persist (500ms).
    await vi.advanceTimersByTimeAsync(600);

    expect(patchUserSettings).toHaveBeenCalledWith({
      pomodoro: { workMins: 30, breakMins: 10 },
    });
    expect(apiMock.userSettings.set).toHaveBeenCalledWith('pomodoro', {
      workMins: 30,
      breakMins: 10,
    });
  });


  it('does not write the mirror before remote preferences are reconciled', async () => {
    remoteSyncState.value = false;

    workMins.set(32);
    await vi.advanceTimersByTimeAsync(600);

    expect(patchUserSettings).toHaveBeenCalledWith({
      pomodoro: { workMins: 32, breakMins: expect.any(Number) },
    });
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();

    // Release the one-shot pending subscription so tests are isolated.
    remoteSyncedStoreMock.set(true);
  });

  it('does not call the backend mirror while unauthenticated', async () => {
    getTokenMock.mockReturnValueOnce(null);

    workMins.set(35);
    await vi.advanceTimersByTimeAsync(600);

    expect(patchUserSettings).toHaveBeenCalledWith({
      pomodoro: { workMins: 35, breakMins: expect.any(Number) },
    });
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
  });

  it('logs and never throws when the mirror call fails', async () => {
    apiMock.userSettings.set.mockRejectedValue(new Error('network down'));

    workMins.set(40);
    await vi.advanceTimersByTimeAsync(600);

    expect(apiMock.userSettings.set).toHaveBeenCalledWith('pomodoro', {
      workMins: 40,
      breakMins: expect.any(Number),
    });
    expect(logger.warn).toHaveBeenCalledWith(
      '[pomodoro] remote prefs mirror failed:',
      expect.any(Error)
    );
  });
});
