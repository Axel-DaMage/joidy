import { describe, expect, it } from 'vitest';
import type { Goal, PersonalStreak, RitualPlan } from '$lib/api';
import {
  planGoalIds,
  selectTodayGoals,
  streakCheckinEnabled,
  streakHealth,
  todayStreaks,
} from './today';

function makeStreak(overrides: Partial<PersonalStreak> = {}): PersonalStreak {
  return {
    id: 1,
    name: 'Streak',
    emoji: '',
    icon: 'Flame',
    description: '',
    color: '',
    theme: 'solid',
    category: '',
    start_date: null,
    target_date: null,
    offset: 0,
    frequency: 'daily',
    frequency_days: 1,
    is_archived: false,
    current_streak: 3,
    longest_streak: 5,
    best_streak: 5,
    total_checkins: 3,
    freeze_count: 0,
    freeze_used: 0,
    days_remaining: null,
    completion_pct: null,
    today_checked: false,
    history: [],
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function makeGoal(overrides: Partial<Goal> = {}): Goal {
  return {
    id: 1,
    title: 'Goal',
    description: '',
    source_path: null,
    temporality: 'ONEOFF',
    context: 'ANY',
    measurement_type: 'BOOLEAN',
    target_value: 1,
    current_value: 0,
    state: 'ACTIVE',
    fail_config: 'STATIC',
    fail_emoji: '',
    color: '',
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
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('streakHealth', () => {
  it('is healthy once today is checked', () => {
    expect(streakHealth(makeStreak({ today_checked: true }))).toBe('healthy');
    // …even with freezes in the bank — checked wins.
    expect(
      streakHealth(makeStreak({ today_checked: true, freeze_count: 2 }))
    ).toBe('healthy');
  });

  it('is grace when unchecked but freeze credits remain', () => {
    expect(
      streakHealth(makeStreak({ freeze_count: 3, freeze_used: 1 }))
    ).toBe('grace');
  });

  it('is at-risk when unchecked and grace is exhausted', () => {
    expect(streakHealth(makeStreak())).toBe('at-risk');
    expect(
      streakHealth(makeStreak({ freeze_count: 2, freeze_used: 2 }))
    ).toBe('at-risk');
  });

  it('never reports grace for system streaks (no freezes)', () => {
    expect(
      streakHealth(
        makeStreak({ is_system: true, system_key: 'daily_ritual', freeze_count: 5 })
      )
    ).toBe('at-risk');
    expect(
      streakHealth(makeStreak({ is_system: true, today_checked: true }))
    ).toBe('healthy');
  });
});

describe('streakCheckinEnabled', () => {
  it('allows check-in on a pending regular streak', () => {
    expect(streakCheckinEnabled(makeStreak())).toBe(true);
  });

  it('blocks check-in once checked, on system streaks, and when finished', () => {
    expect(streakCheckinEnabled(makeStreak({ today_checked: true }))).toBe(false);
    expect(streakCheckinEnabled(makeStreak({ is_system: true }))).toBe(false);
    // Past target_date → completed streak, no check-in offered.
    expect(
      streakCheckinEnabled(makeStreak({ target_date: '2020-01-01' }))
    ).toBe(false);
  });
});

describe('todayStreaks', () => {
  it('orders at-risk → grace → healthy, longest streak first within a group', () => {
    const healthy = makeStreak({ id: 1, today_checked: true });
    const grace = makeStreak({ id: 2, freeze_count: 1 });
    const riskSmall = makeStreak({ id: 3, current_streak: 2 });
    const riskBig = makeStreak({ id: 4, current_streak: 40 });
    expect(
      todayStreaks([healthy, grace, riskSmall, riskBig]).map((s) => s.id)
    ).toEqual([4, 3, 2, 1]);
  });

  it('drops archived and finished streaks, and respects the limit', () => {
    const archived = makeStreak({ id: 1, is_archived: true });
    const finished = makeStreak({ id: 2, target_date: '2020-01-01' });
    const active = makeStreak({ id: 3 });
    expect(todayStreaks([archived, finished, active])).toEqual([active]);
    expect(
      todayStreaks(
        Array.from({ length: 10 }, (_, i) => makeStreak({ id: i })),
        3
      )
    ).toHaveLength(3);
  });
});

describe('planGoalIds', () => {
  it('returns primary, then secondary, then light ids — de-duplicated', () => {
    const plan: RitualPlan = {
      primary_goal_id: 1,
      secondary_goal_ids: [2, 3],
      light_task_ids: [3, 4],
    };
    expect(planGoalIds(plan)).toEqual([1, 2, 3, 4]);
  });

  it('handles missing/partial plans', () => {
    expect(planGoalIds(null)).toEqual([]);
    expect(planGoalIds(undefined)).toEqual([]);
    expect(planGoalIds({})).toEqual([]);
    expect(planGoalIds({ light_task_ids: [7] })).toEqual([7]);
  });
});

describe('selectTodayGoals', () => {
  const g1 = makeGoal({ id: 1, priority: 5 });
  const g2 = makeGoal({ id: 2, priority: 9 });
  const g3 = makeGoal({ id: 3, state: 'PAUSED' });
  const goals = [g1, g2, g3];

  it('prefers the ritual plan, ordered primary → secondary → light', () => {
    const sel = selectTodayGoals({
      goals,
      plan: { primary_goal_id: 2, secondary_goal_ids: [1] },
      assignmentIds: [3],
    });
    expect(sel.source).toBe('ritual');
    expect(sel.primaryGoalId).toBe(2);
    expect(sel.goals.map((g) => g.id)).toEqual([2, 1]);
  });

  it('falls back to today’s planning assignments without a plan', () => {
    const sel = selectTodayGoals({ goals, assignmentIds: [3, 1] });
    expect(sel.source).toBe('planned');
    expect(sel.primaryGoalId).toBeNull();
    expect(sel.goals.map((g) => g.id)).toEqual([3, 1]);
  });

  it('falls back to top active goals by priority', () => {
    const sel = selectTodayGoals({ goals });
    expect(sel.source).toBe('active');
    // g3 is PAUSED → excluded; g2 outranks g1 on priority.
    expect(sel.goals.map((g) => g.id)).toEqual([2, 1]);
  });

  it('drops plan ids that no longer resolve to a goal', () => {
    const sel = selectTodayGoals({
      goals,
      plan: { primary_goal_id: 999, secondary_goal_ids: [1] },
    });
    expect(sel.source).toBe('ritual');
    expect(sel.goals.map((g) => g.id)).toEqual([1]);
    // primary id is still reported even when unresolvable — the row simply
    // never renders.
    expect(sel.primaryGoalId).toBe(999);
  });

  it('falls through to assignments when every plan id is stale', () => {
    const sel = selectTodayGoals({
      goals,
      plan: { primary_goal_id: 999 },
      assignmentIds: [2],
    });
    expect(sel.source).toBe('planned');
    expect(sel.goals.map((g) => g.id)).toEqual([2]);
  });

  it('caps the list at the limit', () => {
    const many = Array.from({ length: 10 }, (_, i) =>
      makeGoal({ id: i, priority: i })
    );
    expect(selectTodayGoals({ goals: many, limit: 4 }).goals).toHaveLength(4);
  });
});
