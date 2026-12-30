import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor } from '@testing-library/svelte';
import type { RitualSession, RitualToday } from '$lib/api';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    ai: {
      dailyRecap: vi.fn(),
    },
    ritual: {
      today: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: {
    error: vi.fn(),
    warn: vi.fn(),
    info: vi.fn(),
    log: vi.fn(),
    debug: vi.fn(),
  },
}));

import DailyRecap from './DailyRecap.svelte';
import { resetRitual, ritualSession } from '$lib/stores/ritual';

function makeSession(overrides: Partial<RitualSession> = {}): RitualSession {
  return {
    id: 1,
    user_id: 1,
    day: '2026-12-08',
    startup_status: 'completed',
    startup_step: 'launch',
    startup_started_at: null,
    startup_completed_at: '2026-12-08T08:00:00Z',
    skipped_at: null,
    closed_at: null,
    close_mode: null,
    plan_mode: null,
    plan: null,
    retro_line: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function makeToday(session: RitualSession): RitualToday {
  return {
    session,
    ritual_day: session.day,
    cutoff_hour: 4,
    steps: ['checkin', 'choose', 'schedule', 'launch'],
    yesterday_open: false,
    previous_session: null,
  };
}

describe('DailyRecap (#1813)', () => {
  beforeEach(() => {
    cleanup();
    resetRitual();
    localStorage.clear();
    vi.clearAllMocks();
    apiMock.ai.dailyRecap.mockResolvedValue({
      status: 'success',
      recap: 'You shipped the important thing.',
      suggestions: ['Protect tomorrow morning for deep work'],
    });
  });

  it('does not use a clock-time gate and waits for the manual close', async () => {
    ritualSession.set(makeToday(makeSession()));
    const { container } = render(DailyRecap);

    // Give the mount subscription a microtask turn: even late in the day there
    // must be no recap request while the ritual day is still open.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(apiMock.ai.dailyRecap).not.toHaveBeenCalled();
    expect(container.querySelector('.daily-recap-card')).toBeNull();

    ritualSession.set(
      makeToday(
        makeSession({
          closed_at: '2026-12-08T18:30:00Z',
          close_mode: 'manual',
        }),
      ),
    );

    await waitFor(() => {
      expect(apiMock.ai.dailyRecap).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(container.querySelector('.daily-recap-card')).not.toBeNull();
    });
  });

  it('loads immediately when the day was already closed before mount', async () => {
    ritualSession.set(
      makeToday(
        makeSession({
          closed_at: '2026-12-08T18:30:00Z',
          close_mode: 'manual',
        }),
      ),
    );
    const { container } = render(DailyRecap);

    await waitFor(() => {
      expect(apiMock.ai.dailyRecap).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(container.querySelector('.daily-recap-card')).not.toBeNull();
    });
  });
});
