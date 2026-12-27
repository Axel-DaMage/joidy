import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { Goal } from '$lib/api';

const stateRef = vi.hoisted(() => ({
  page: {
    url: new URL('http://localhost/goals'),
    state: {} as Record<string, unknown>,
  },
}));

vi.mock('$app/state', () => ({
  get page() {
    return stateRef.page;
  },
}));

vi.mock('$app/navigation', () => ({
  afterNavigate: vi.fn(),
  goto: vi.fn(),
  replaceState: vi.fn(() => Promise.resolve()),
}));

vi.mock('$app/paths', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$app/paths')>();
  return { ...mod, resolve: (path: string) => path };
});

const apiMocks = vi.hoisted(() => ({
  goalsList: vi.fn<() => Promise<Goal[]>>(),
  tagsList: vi.fn(async () => []),
  notesList: vi.fn(async () => []),
  reviewStatus: vi.fn(async () => null),
}));

vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  return {
    ...mod,
    api: {
      ...mod.api,
      goals: {
        ...mod.api.goals,
        list: apiMocks.goalsList,
        reviewStatus: apiMocks.reviewStatus,
      },
      tags: {
        ...mod.api.tags,
        list: apiMocks.tagsList,
      },
      notes: {
        ...mod.api.notes,
        list: apiMocks.notesList,
      },
      planning: {
        ...mod.api.planning,
        getAssignments: vi.fn(async () => ({ date: '2026-01-01', goal_ids: [] })),
      },
      userSettings: {
        ...mod.api.userSettings,
        get: vi.fn(async () => ({ value: null })),
        set: vi.fn(async () => ({})),
      },
    },
  };
});

import GoalsPage from './+page.svelte';

function makeGoal(id: number, title: string): Goal {
  return {
    id,
    title,
    description: '',
    source_path: null,
    state: 'ACTIVE',
    is_completed: false,
    temporality: 'DAILY',
    context: 'ANY',
    measurement_type: 'COUNT',
    current_value: 0,
    target_value: 10,
    progress_pct: 0,
    priority: 1,
    fail_config: 'STATIC',
    fail_emoji: '',
    color: '',
    theme: '',
    tag_id: null,
    note_id: null,
    parent_id: null,
    max_assignment_days: null,
    pending_removal: false,
    completed_at: null,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
  };
}

async function settle(rounds = 8) {
  for (let i = 0; i < rounds; i++) await tick();
}

describe('/goals cold-load loading state (#2054)', () => {
  beforeEach(() => {
    cleanup();
    localStorage.clear();
    sessionStorage.clear();
    vi.clearAllMocks();
  });

  it('shows role="status" skeleton and never flashes EmptyState while initial fetch is pending', async () => {
    let resolveGoals!: (_goals: Goal[]) => void;
    apiMocks.goalsList.mockImplementation(
      () =>
        new Promise<Goal[]>((resolve) => {
          resolveGoals = resolve;
        })
    );

    const { container } = render(GoalsPage);
    await settle();

    // While fetch is in flight on a cold load: skeleton is shown, EmptyState is NOT.
    const status = container.querySelector('.goal-list [role="status"]');
    expect(status).not.toBeNull();
    expect(status?.getAttribute('aria-busy')).toBeNull();
    expect(container.querySelector('.goal-list')?.getAttribute('aria-busy')).toBe('true');
    expect(status?.querySelectorAll('.m-skeleton').length).toBeGreaterThan(0);
    expect(container.querySelector('.goal-list .empty-state')).toBeNull();

    // Once fetch resolves with existing goals, rows render without ever showing EmptyState.
    resolveGoals([makeGoal(1, 'Ship #2054')]);
    await settle();

    expect(container.querySelector('.goal-list [role="status"]')).toBeNull();
    expect(container.querySelector('.goal-list')?.getAttribute('aria-busy')).toBe('false');
    expect(container.querySelector('.goal-list .empty-state')).toBeNull();
    expect(container.querySelectorAll('.goal-list .goal-item').length).toBe(1);
  });

  it('renders EmptyState with create CTA once cold fetch resolves with zero goals', async () => {
    let resolveGoals!: (_goals: Goal[]) => void;
    apiMocks.goalsList.mockImplementation(
      () =>
        new Promise<Goal[]>((resolve) => {
          resolveGoals = resolve;
        })
    );

    const { container } = render(GoalsPage);
    await settle();

    expect(container.querySelector('.goal-list [role="status"]')).not.toBeNull();
    expect(container.querySelector('.goal-list .empty-state')).toBeNull();

    resolveGoals([]);
    await settle();

    expect(container.querySelector('.goal-list [role="status"]')).toBeNull();
    expect(container.querySelector('.goal-list .empty-state')).not.toBeNull();
  });
});
