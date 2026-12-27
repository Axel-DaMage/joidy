import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { Goal } from '$lib/api';

const riseSpy = vi.fn((_node: Element, _params?: { duration?: number; delay?: number }) => {});

vi.mock('$lib/utils/motion', async (importOriginal) => {
  const actual = await importOriginal<typeof import('$lib/utils/motion')>();
  return {
    ...actual,
    rise: (node: Element, params?: { duration?: number; delay?: number }) => {
      riseSpy(node, params);
      return actual.rise(node, params);
    },
  };
});

// Mock StreakIcon so GoalRow doesn't pull in dynamic icon resolution.
vi.mock('./StreakIcon.svelte', () => ({
  default: () => null,
}));

import GoalList from './GoalList.svelte';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function makeGoal(id: number, overrides: Partial<Goal> = {}): Goal {
  return {
    id,
    title: `Goal ${id}`,
    description: `Description for goal ${id}`,
    source_path: null,
    state: 'ACTIVE',
    is_completed: false,
    temporality: 'DAILY',
    context: 'ANY',
    measurement_type: 'COUNT',
    current_value: 1,
    target_value: 10,
    progress_pct: 10,
    priority: 0,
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
    created_at: `2025-01-01T00:00:${String(id % 60).padStart(2, '0')}`,
    updated_at: `2025-01-01T00:00:${String(id % 60).padStart(2, '0')}`,
    ...overrides,
  };
}

function makeGoals(count: number): Goal[] {
  return Array.from({ length: count }, (_, i) => makeGoal(i + 1));
}

function baseProps(goals: Goal[], overrides: Record<string, unknown> = {}) {
  return {
    goals,
    query: '',
    filter: null as string | null,
    contextFilter: null,
    pinned: new Set<number>(),
    selectedId: null,
    tags: [],
    notes: [],
    getGoalColor: () => '#c8a96e',
    TEMPORALITY_LABELS: { DAILY: 'Diario', WEEKLY: 'Semanal', MONTHLY: 'Mensual' },
    STATE_LABELS: { ACTIVE: 'Activo', COMPLETED: 'Completado', PAUSED: 'Pausado' },
    formatFailConfig: (c: string) => c,
    onTogglePin: () => {},
    onClick: () => {},
    ...overrides,
  };
}

describe('GoalList', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    riseSpy.mockClear();
    (globalThis as Record<string, unknown>).ResizeObserver = ROStub;
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('renders directly without virtualization for 50 or fewer goals', () => {
    const { container } = render(GoalList, baseProps(makeGoals(25)));
    expect(container.querySelector('.virtual-container')).toBeNull();
    expect(container.querySelectorAll('.grow').length).toBe(25);
  });

  it('virtualizes lists beyond 50 rows and bounds DOM size for 600 goals', () => {
    const { container } = render(GoalList, baseProps(makeGoals(600)));
    expect(container.querySelector('.virtual-container')).not.toBeNull();
    const renderedRows = container.querySelectorAll('.grow').length;
    expect(renderedRows).toBeGreaterThan(0);
    expect(renderedRows).toBeLessThan(40);
  });

  it('debounces query filtering by 300ms on a 600-goal dataset', async () => {
    const goals = makeGoals(600);
    goals[42] = makeGoal(43, { title: 'UniqueNeedleTarget' });

    const { container, rerender } = render(GoalList, baseProps(goals));
    expect(container.querySelector('.virtual-container')).not.toBeNull();

    // Rapid keystrokes within the 300ms debounce window should not filter yet.
    await rerender(baseProps(goals, { query: 'Unique' }));
    vi.advanceTimersByTime(150);
    await tick();
    expect(container.querySelector('.virtual-container')).not.toBeNull();

    await rerender(baseProps(goals, { query: 'UniqueNeedleTarget' }));
    vi.advanceTimersByTime(299);
    await tick();
    expect(container.querySelector('.virtual-container')).not.toBeNull();

    // Once 300ms elapses after the final keystroke, filtering applies.
    vi.advanceTimersByTime(1);
    await tick();
    expect(container.querySelector('.virtual-container')).toBeNull();
    expect(container.querySelectorAll('.grow').length).toBe(1);
  });

  it('does not replay row entrance animations when filtering', async () => {
    const goals = [
      makeGoal(1, { title: 'Alpha', state: 'ACTIVE' }),
      makeGoal(2, { title: 'Beta', state: 'PAUSED' }),
      makeGoal(3, { title: 'Gamma', state: 'ACTIVE' }),
    ];

    const { rerender } = render(GoalList, baseProps(goals));
    await tick();
    // Flush the post-paint microtask that disables entrance replay.
    await Promise.resolve();
    riseSpy.mockClear();

    // Narrow with a filter, then clear it so rows re-mount — duration must be 0.
    await rerender(baseProps(goals, { filter: 'PAUSED' }));
    await tick();
    await rerender(baseProps(goals, { filter: null }));
    await tick();

    const replayCalls = riseSpy.mock.calls.map((c) => c[1]);
    expect(replayCalls.length).toBeGreaterThan(0);
    expect(replayCalls.every((p) => p?.duration === 0 && p?.delay === 0)).toBe(true);
  });
});
