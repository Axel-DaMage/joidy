import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: {
    goals: {
      create: vi.fn(),
    },
  },
  notifyMock: vi.fn(),
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/stores/notifications', () => ({ showNotification: notifyMock }));
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import StepChoose from './StepChoose.svelte';
import type { Goal, RitualShortlist } from '$lib/api';
import type { RitualContext } from './pipeline';

function makeGoal(overrides: Partial<Goal> = {}): Goal {
  return {
    id: 1,
    title: 'Primary goal',
    description: '',
    source_path: null,
    temporality: 'ONEOFF',
    context: 'ANY',
    measurement_type: 'COUNT',
    target_value: 1,
    current_value: 0,
    state: 'ACTIVE',
    fail_config: 'STATIC',
    fail_emoji: '🔴',
    color: '#c8a96e',
    theme: 'solid',
    note_id: null,
    tag_id: null,
    parent_id: null,
    max_assignment_days: null,
    priority: 0,
    progress_pct: 0,
    pending_removal: false,
    is_completed: false,
    completed_at: null,
    created_at: '2026-12-08T10:00:00',
    updated_at: '2026-12-08T10:00:00',
    ...overrides,
  };
}

function makeCtx(overrides: Partial<RitualContext> = {}): RitualContext {
  return {
    session: null,
    moodLogged: true,
    energy: null,
    inboxAvailable: false,
    inboxRemaining: 0,
    primaryGoalId: null,
    secondaryGoalIds: [],
    secondaryLimit: 2,
    calendarAvailable: false,
    scheduledGoalIds: new Set<number>(),
    orderedGoalIds: [],
    ...overrides,
  };
}

function makeShortlist(goalId: number): RitualShortlist {
  return {
    candidates: [
      {
        goal_id: goalId,
        title: 'Shallow candidate title',
        state: 'ACTIVE',
        context: 'ANY',
        temporality: 'ONEOFF',
        priority: 7,
        reasons: ['priority'],
      },
    ],
    limit: 2,
    limit_source: 'base',
  };
}

describe('StepChoose', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('resolves shallow shortlist candidates against the fetched goals list', () => {
    const goal = makeGoal({ id: 42, title: 'Real goal title' });
    const { container } = render(StepChoose, {
      ctx: makeCtx(),
      shortlist: makeShortlist(goal.id),
      goals: [goal],
      lightTasks: [],
    });

    expect(container.querySelectorAll('.choose-item')).toHaveLength(1);
    expect(container.textContent).toContain('Real goal title');
  });

  it('selecting a candidate marks it as primary in the ritual context', async () => {
    const goal = makeGoal({ id: 42 });
    const ctx = makeCtx();
    const { container } = render(StepChoose, {
      ctx,
      shortlist: makeShortlist(goal.id),
      goals: [goal],
      lightTasks: [],
    });

    const radio = container.querySelector<HTMLButtonElement>('.choose-primary-btn');
    expect(radio).not.toBeNull();
    await fireEvent.click(radio!);

    expect(ctx.primaryGoalId).toBe(goal.id);
  });

  it('creates and selects a primary goal inline when no candidates exist', async () => {
    const created = makeGoal({ id: 99, title: 'First focus' });
    apiMock.goals.create.mockResolvedValue(created);
    const ctx = makeCtx();
    const onGoalCreated = vi.fn();
    const { container } = render(StepChoose, {
      ctx,
      shortlist: { candidates: [], limit: 2, limit_source: 'base' },
      goals: [],
      lightTasks: [],
      onGoalCreated,
    });

    const input = container.querySelector<HTMLInputElement>('.goal-input');
    const submit = container.querySelector<HTMLButtonElement>('.goal-create-btn');
    expect(input).not.toBeNull();
    expect(submit).not.toBeNull();

    await fireEvent.input(input!, { target: { value: 'First focus' } });
    await fireEvent.click(submit!);

    await waitFor(() => {
      expect(apiMock.goals.create).toHaveBeenCalledWith({
        title: 'First focus',
        temporality: 'ONEOFF',
        context: 'ANY',
        state: 'ACTIVE',
      });
    });
    await waitFor(() => expect(onGoalCreated).toHaveBeenCalledWith(created));
    expect(ctx.primaryGoalId).toBe(created.id);
    expect(container.textContent).toContain('First focus');
  });
});
