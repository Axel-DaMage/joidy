// /today dashboard derivations (#1909) — pure functions kept out of the
// route so the state logic is unit-testable without mounting Svelte.
// No $t() here — locale-dependent labels stay in the .svelte files.
import type { Goal, PersonalStreak, RitualPlan } from '$lib/api';
import { isStreakCompleted } from '$lib/utils/streaksPage';

/** Health of a personal streak for "today". */
export type StreakHealth = 'healthy' | 'grace' | 'at-risk';

/**
 * - `healthy`: today's check-in is done.
 * - `grace`: not checked yet but freeze credits remain — a missed day is
 *   shielded. System streaks never carry freezes, so they can only be
 *   healthy or at-risk.
 * - `at-risk`: not checked and no grace left — today is the day it breaks.
 */
export function streakHealth(s: PersonalStreak): StreakHealth {
  if (s.today_checked) return 'healthy';
  if (!s.is_system && s.freeze_count - s.freeze_used > 0) return 'grace';
  return 'at-risk';
}

/** Whether the widget should offer a check-in button for this streak —
 * system streaks check in through the ritual, finished ones are done. */
export function streakCheckinEnabled(s: PersonalStreak): boolean {
  return !s.today_checked && !s.is_system && !isStreakCompleted(s);
}

/**
 * Streaks worth surfacing on /today: active (not archived, not finished),
 * most urgent first — at-risk, then grace, then healthy; inside each group
 * the longest current streak first (the most to lose).
 */
export function todayStreaks(streaks: PersonalStreak[], limit = 5): PersonalStreak[] {
  const rank: Record<StreakHealth, number> = { 'at-risk': 0, grace: 1, healthy: 2 };
  return streaks
    .filter((s) => !s.is_archived && !isStreakCompleted(s))
    .slice()
    .sort(
      (a, b) =>
        rank[streakHealth(a)] - rank[streakHealth(b)] ||
        b.current_streak - a.current_streak
    )
    .slice(0, limit);
}

export type TodayGoalSource = 'ritual' | 'planned' | 'active';

export interface TodayGoalsSelection {
  goals: Goal[];
  source: TodayGoalSource;
  /** Ritual-plan primary goal — only set when `source === 'ritual'`. */
  primaryGoalId: number | null;
}

/** Ordered, de-duplicated goal ids from a ritual plan: primary first, then
 * secondary, then light tasks. */
export function planGoalIds(plan: RitualPlan | null | undefined): number[] {
  if (!plan) return [];
  const ids: number[] = [];
  const push = (id: number | null | undefined) => {
    if (id != null && !ids.includes(id)) ids.push(id);
  };
  push(plan.primary_goal_id);
  plan.secondary_goal_ids?.forEach(push);
  plan.light_task_ids?.forEach(push);
  return ids;
}

/**
 * What "Today's goals" shows, in priority order:
 *  1. the ritual plan (once the Startup has chosen today's focus),
 *  2. today's planning assignments,
 *  3. the top active goals by priority as a plain fallback.
 * Unknown ids (deleted goals, stale plan) are dropped; `limit` caps the list.
 */
export function selectTodayGoals({
  goals,
  plan,
  assignmentIds,
  limit = 6,
}: {
  goals: Goal[];
  plan?: RitualPlan | null;
  assignmentIds?: number[];
  limit?: number;
}): TodayGoalsSelection {
  const byId = new Map(goals.map((g) => [g.id, g]));
  const resolve = (id: number) => byId.get(id);

  const fromPlan = planGoalIds(plan)
    .map(resolve)
    .filter((g): g is Goal => Boolean(g));
  if (fromPlan.length) {
    return {
      goals: fromPlan.slice(0, limit),
      source: 'ritual',
      primaryGoalId: plan?.primary_goal_id ?? null,
    };
  }

  const planned = (assignmentIds ?? [])
    .map(resolve)
    .filter((g): g is Goal => Boolean(g));
  if (planned.length) {
    return { goals: planned.slice(0, limit), source: 'planned', primaryGoalId: null };
  }

  const active = goals
    .filter((g) => g.state === 'ACTIVE')
    .slice()
    .sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0))
    .slice(0, limit);
  return { goals: active, source: 'active', primaryGoalId: null };
}
