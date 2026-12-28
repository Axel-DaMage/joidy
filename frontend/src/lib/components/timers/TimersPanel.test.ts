import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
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

describe('TimersPanel delete timer confirmation (#2053)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    const tm = makeTimer();
    (timers as Writable<TimerItem[]>).set([tm]);
    (timersRemaining as unknown as Writable<Map<string, number>>).set(
      new Map([[tm.id, tm.remainingMs]])
    );
  });

  it('gates deleting a running timer behind ConfirmDialog with label and remaining time', async () => {
    const { getByRole, getByText, queryByRole } = render(TimersPanel);

    await fireEvent.click(getByRole('button', { name: 'Eliminar' }));
    await tick();

    expect(removeTimerMock).not.toHaveBeenCalled();
    expect(getByRole('dialog')).toBeTruthy();
    expect(getByText('¿Eliminar temporizador?')).toBeTruthy();
    expect(
      getByText(
        '¿Eliminar el temporizador «Deep work» (12:30 restantes)? Se perderá el tiempo restante y su progreso.'
      )
    ).toBeTruthy();

    await fireEvent.click(getByRole('button', { name: 'Cancelar' }));

    expect(removeTimerMock).not.toHaveBeenCalled();
    await waitFor(() => expect(queryByRole('dialog')).toBeNull());
  });

  it('removes the timer only after confirming in ConfirmDialog', async () => {
    const { getByRole, getAllByRole } = render(TimersPanel);

    await fireEvent.click(getByRole('button', { name: 'Eliminar' }));
    await tick();

    const deleteButtons = getAllByRole('button', { name: 'Eliminar' });
    await fireEvent.click(deleteButtons[deleteButtons.length - 1]);
    await tick();

    expect(removeTimerMock).toHaveBeenCalledWith('timer-1');
  });

  it('uses unnamed active copy when timer has no label', async () => {
    const tm = makeTimer({ id: 'timer-2', label: '', remainingMs: 5 * 60_000 });
    (timers as Writable<TimerItem[]>).set([tm]);
    (timersRemaining as unknown as Writable<Map<string, number>>).set(
      new Map([[tm.id, tm.remainingMs]])
    );

    const { getByRole, getByText } = render(TimersPanel);

    await fireEvent.click(getByRole('button', { name: 'Eliminar' }));
    await tick();

    expect(
      getByText(
        '¿Eliminar este temporizador (05:00 restantes)? Se perderá el tiempo restante y su progreso.'
      )
    ).toBeTruthy();
  });

  it('uses finished timer copy when timer is done', async () => {
    const tm = makeTimer({ id: 'timer-3', label: 'Break', status: 'done', remainingMs: 0 });
    (timers as Writable<TimerItem[]>).set([tm]);
    (timersRemaining as unknown as Writable<Map<string, number>>).set(new Map([[tm.id, 0]]));

    const { getByRole, getByText } = render(TimersPanel);

    await fireEvent.click(getByRole('button', { name: 'Eliminar' }));
    await tick();

    expect(getByText('¿Eliminar el temporizador finalizado «Break»?')).toBeTruthy();
  });
});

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

  it('teaches what to do when nothing is running', () => {
    const { getByText } = render(TimersPanel);
    expect(getByText('Nada en marcha')).toBeTruthy();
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
});
