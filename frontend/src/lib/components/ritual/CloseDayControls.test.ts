import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import type { Goal, RitualSession, RitualToday } from '$lib/api';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    ritual: {
      close: vi.fn(),
      today: vi.fn(),
    },
    goals: {
      list: vi.fn(),
    },
    gamification: {
      events: vi.fn(),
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

import CloseDayControls from './CloseDayControls.svelte';
import { CLOSE_DAY_REQUEST_EVENT } from './closeDay';
import { resetRitual, ritualSession } from '$lib/stores/ritual';

function makeGoal(id: number, overrides: Partial<Goal> = {}): Goal {
  return {
    id,
    title: `Goal ${id}`,
    description: '',
    source_path: null,
    temporality: 'DAILY',
    context: 'ANY',
    measurement_type: 'BOOLEAN',
    target_value: 1,
    current_value: 0,
    state: 'ACTIVE',
    fail_config: 'STATIC',
    fail_emoji: '',
    color: '',
    theme: '',
    note_id: null,
    tag_id: null,
    parent_id: null,
    max_assignment_days: null,
    priority: 0,
    progress_pct: 0,
    pending_removal: false,
    is_completed: false,
    completed_at: null,
    created_at: '2026-12-08T00:00:00Z',
    updated_at: '2026-12-08T00:00:00Z',
    ...overrides,
  };
}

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
    plan: { primary_goal_id: 1, secondary_goal_ids: [2] },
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

describe('CloseDayControls (#1813)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    resetRitual();

    const openSession = makeSession();
    apiMock.ritual.close.mockResolvedValue(
      makeSession({
        closed_at: '2026-12-08T20:00:00Z',
        close_mode: 'manual',
        plan_mode: 'committed',
        plan: openSession.plan,
      }),
    );
    apiMock.goals.list.mockResolvedValue([
      makeGoal(1, { state: 'COMPLETED', is_completed: true }),
      makeGoal(2),
    ]);
    apiMock.gamification.events.mockResolvedValue([
      { type: 'ritual_day_closed', xp: 10, at: '2026-12-08T20:00:01Z' },
    ]);
  });

  it('opens the confirm flow, posts a manual close and renders the recap', async () => {
    ritualSession.set(makeToday(makeSession()));
    const { container } = render(CloseDayControls, {});

    const openButton =
      container.querySelector<HTMLButtonElement>('.close-day-button');
    expect(openButton).not.toBeNull();
    await fireEvent.click(openButton!);

    const input =
      container.querySelector<HTMLInputElement>('.retro-field input');
    expect(input).not.toBeNull();
    await fireEvent.input(input!, {
      target: { value: 'Shipped the ritual UI' },
    });

    const confirm = container.querySelector<HTMLButtonElement>(
      '.modal-footer .btn-primary',
    );
    expect(confirm).not.toBeNull();
    await fireEvent.click(confirm!);

    await waitFor(() => {
      expect(apiMock.ritual.close).toHaveBeenCalledWith(
        { retro_line: 'Shipped the ritual UI' },
        { silent: true },
      );
    });
    await waitFor(() => {
      expect(container.querySelector('.close-summary')).not.toBeNull();
    });

    expect(container.querySelector('.close-summary')?.textContent).toContain(
      '+10 XP',
    );
    expect(container.querySelector('.close-summary')?.textContent).toContain(
      '1',
    );
    // The applied close response hides the entry for the rest of the ritual day.
    expect(container.querySelector('.close-day-button')).toBeNull();
  });

  it('opens the same confirm flow through the command-palette request event', async () => {
    ritualSession.set(makeToday(makeSession()));
    const { container } = render(CloseDayControls, {});

    window.dispatchEvent(new CustomEvent(CLOSE_DAY_REQUEST_EVENT));

    await waitFor(() => {
      expect(container.querySelector('.retro-field input')).not.toBeNull();
    });
  });

  it('does not render before startup is completed or skipped', () => {
    ritualSession.set(
      makeToday(makeSession({ startup_status: 'in_progress' })),
    );
    const { container } = render(CloseDayControls, {});
    expect(container.querySelector('.close-day-button')).toBeNull();
  });
});
