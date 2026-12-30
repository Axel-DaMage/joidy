import { describe, expect, it } from 'vitest';
import type {
  Goal,
  RitualCloseResponse,
  RitualPlan,
  RitualSession,
} from '$lib/api';
import {
  buildCloseDaySummary,
  countPlannedGoalCompletion,
  plannedGoalIds,
} from './closeDay';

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
    closed_at: '2026-12-08T20:00:00Z',
    close_mode: 'manual',
    plan_mode: 'committed',
    plan: null,
    retro_line: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function makeCloseResponse(
  overrides: Partial<RitualCloseResponse> = {},
): RitualCloseResponse {
  return { ...makeSession(), ...overrides };
}

describe('plannedGoalIds', () => {
  it('orders the primary first, dedupes secondaries and excludes light tasks', () => {
    const plan: RitualPlan = {
      primary_goal_id: 3,
      secondary_goal_ids: [1, 3, 2, 1],
      light_task_ids: [99],
    };
    expect(plannedGoalIds(plan)).toEqual([3, 1, 2]);
  });

  it('is empty without a plan', () => {
    expect(plannedGoalIds(null)).toEqual([]);
    expect(plannedGoalIds(undefined)).toEqual([]);
  });
});

describe('countPlannedGoalCompletion', () => {
  const plan: RitualPlan = { primary_goal_id: 1, secondary_goal_ids: [2, 3] };

  it('counts completed and pending planned goals', () => {
    const counts = countPlannedGoalCompletion(plan, [
      makeGoal(1, { state: 'COMPLETED', is_completed: true }),
      makeGoal(2),
      makeGoal(3, { state: 'PAUSED' }),
    ]);
    expect(counts).toEqual({ completed: 1, pending: 2 });
  });

  it('treats a missing planned goal as pending rather than dropping it', () => {
    const counts = countPlannedGoalCompletion(plan, [
      makeGoal(1, { is_completed: true }),
    ]);
    expect(counts).toEqual({ completed: 1, pending: 2 });
  });

  it('returns zeroes for a skipped startup with no plan', () => {
    expect(countPlannedGoalCompletion(null, null)).toEqual({
      completed: 0,
      pending: 0,
    });
  });

  it('returns null when the goal lookup is unavailable', () => {
    expect(countPlannedGoalCompletion(plan, null)).toBeNull();
  });
});

describe('buildCloseDaySummary', () => {
  const plan: RitualPlan = { primary_goal_id: 1, secondary_goal_ids: [2] };
  const goals = [makeGoal(1, { is_completed: true }), makeGoal(2)];

  it('derives goal counts from the plan when the response is a bare session', () => {
    const summary = buildCloseDaySummary(
      makeCloseResponse({ plan }),
      plan,
      goals,
    );
    expect(summary).toEqual({
      completedGoals: 1,
      pendingGoals: 1,
      xpAwarded: null,
      autoClosedSessions: null,
    });
  });

  it('prefers backend-provided summary fields over derived counts', () => {
    const summary = buildCloseDaySummary(
      makeCloseResponse({
        plan,
        summary: {
          completed_goals: 2,
          pending_goals: 0,
          xp_awarded: 10,
          auto_closed_sessions: 3,
        },
      }),
      plan,
      goals,
    );
    expect(summary).toEqual({
      completedGoals: 2,
      pendingGoals: 0,
      xpAwarded: 10,
      autoClosedSessions: 3,
    });
  });

  it('accepts top-level and gamification XP fallbacks', () => {
    expect(
      buildCloseDaySummary(
        makeCloseResponse({ plan, xp_awarded: 10 }),
        plan,
        goals,
      ).xpAwarded,
    ).toBe(10);
    expect(
      buildCloseDaySummary(
        makeCloseResponse({ plan, gamification: { xp_awarded: 10 } }),
        plan,
        goals,
      ).xpAwarded,
    ).toBe(10);
  });
});
