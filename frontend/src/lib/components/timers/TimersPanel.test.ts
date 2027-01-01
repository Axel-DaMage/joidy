import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import type { Writable } from 'svelte/store';
import type { TimerItem } from '$lib/stores/timers';

const { addTimerMock, removeTimerMock } = vi.hoisted(() => ({
  addTimerMock: vi.fn(),
  removeTimerMock: vi.fn(),
}));

vi.mock('$lib/utils/motion', () => ({
  backdropIn: () => ({ duration: 0 }),
  dialogIn: () => ({ duration: 0 }),
  rise: () => ({ duration: 0 }),
  staggerDelay: () => 0,
}));

vi.mock('$lib/api', () => ({
  api: {
    goals: { list: vi.fn().mockResolvedValue([]) },
    notes: { list: vi.fn().mockResolvedValue([]) },
  },
}));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

vi.mock('$lib/stores/timers', async () => {
  const { writable } = await import('svelte/store');
  return {
    addMinuteToTimer: vi.fn(),
    addTimer: addTimerMock,
    formatDurationShort: () => '7h',
    nextAlarm: writable(null),
    now: writable(Date.now()),
    formatHMS: (ms: number) => {
      const totalSec = Math.max(0, Math.ceil(ms / 1000));
      const m = Math.floor(totalSec / 60);
      const s = totalSec % 60;
      return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    },
    pauseTimer: vi.fn(),
    removeTimer: removeTimerMock,
    resetTimer: vi.fn(),
    restartTimer: vi.fn(),
    resumeTimer: vi.fn(),
    timers: writable<TimerItem[]>([]),
    timersRemaining: writable<Map<string, number>>(new Map()),
  };
});

import { timers, timersRemaining } from '$lib/stores/timers';
import TimersPanel from './TimersPanel.svelte';

function makeTimer(overrides: Partial<TimerItem> = {}): TimerItem {
  return {
    id: 'timer-1',
    label: 'Deep work',
    totalMs: 25 * 60_000,
    remainingMs: 12 * 60_000 + 30_000,
    endsAt: Date.now() + 12 * 60_000 + 30_000,
    status: 'running',
    ...overrides,
  };
}

describe('TimersPanel stage', () => {
  function setTimers(...list: TimerItem[]) {
    (timers as Writable<TimerItem[]>).set(list);
    (timersRemaining as unknown as Writable<Map<string, number>>).set(
      new Map(list.map((tm) => [tm.id, tm.remainingMs]))
    );
  }
  const featured = (c: HTMLElement) => c.querySelector('.focus strong')?.textContent;

  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    setTimers();
  });

  it('shows the live clock when nothing is running', () => {
    const { container } = render(TimersPanel);
    expect(container.querySelector('.focus .dial-time')?.textContent).toBeTruthy();
    // The idle caption was removed: no headline under the dial.
    expect(container.querySelector('.focus strong')).toBeNull();
  });

  it('features the timer that ends first and swaps on click', async () => {
    setTimers(
      makeTimer({ id: 'a', label: 'Later', remainingMs: 600_000 }),
      makeTimer({ id: 'b', label: 'Sooner', remainingMs: 60_000 })
    );
    const { container } = render(TimersPanel);
    expect(featured(container)).toBe('Sooner');

    await fireEvent.click(container.querySelector('.other-main') as Element);
    expect(featured(container)).toBe('Later');
  });

  it('keeps the strip in insertion order on select (#2486)', async () => {
    setTimers(
      makeTimer({ id: 'a', label: 'First', remainingMs: 60_000 }),
      makeTimer({ id: 'b', label: 'Second', remainingMs: 30_000 }),
      makeTimer({ id: 'c', label: 'Third', remainingMs: 600_000 })
    );
    const { container } = render(TimersPanel);
    const stripLabels = () =>
      [...container.querySelectorAll('.other .caption')].map((el) => el.textContent);

    // Default featured is 'Second' (ends soonest); the strip follows the
    // store's insertion order, not the sorted one.
    expect(featured(container)).toBe('Second');
    expect(stripLabels()).toEqual(['First', 'Third']);

    // Selecting 'Third' swaps it into focus; 'Second' returns to its own
    // slot instead of being re-sorted to the front.
    const third = [...container.querySelectorAll('.other-main')].find((el) =>
      el.textContent?.includes('Third')
    );
    await fireEvent.click(third as Element);
    expect(featured(container)).toBe('Third');
    expect(stripLabels()).toEqual(['First', 'Second']);
  });

  it('puts a finished timer first', () => {
    setTimers(
      makeTimer({ id: 'a', label: 'Running', remainingMs: 1000 }),
      makeTimer({ id: 'b', label: 'Finished', status: 'done', remainingMs: 0 })
    );
    const { container } = render(TimersPanel);
    expect(featured(container)).toBe('Finished');
  });

  it('starts a preset with one tap and features it', async () => {
    setTimers(makeTimer({ id: 'a', label: 'Sooner', remainingMs: 1000 }));
    addTimerMock.mockImplementation((label: string, ms: number) => {
      setTimers(
        makeTimer({ id: 'a', label: 'Sooner', remainingMs: 1000 }),
        makeTimer({ id: 'new', label, remainingMs: ms })
      );
      return 'new';
    });
    const { container, getByRole } = render(TimersPanel);
    await fireEvent.click(getByRole('button', { name: /Sesión larga/ }));
    expect(addTimerMock).toHaveBeenCalledWith('Sesión larga', 3_600_000, expect.anything());
    expect(featured(container)).toBe('Sesión larga');
  });

  it('deletes the featured timer right away', async () => {
    setTimers(makeTimer({ id: 'a' }));
    const { getByRole, queryByRole } = render(TimersPanel);
    await fireEvent.click(getByRole('button', { name: 'Eliminar' }));
    expect(removeTimerMock).toHaveBeenCalledExactlyOnceWith('a');
    expect(queryByRole('dialog')).toBeNull();
  });
});
