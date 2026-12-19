import type { Goal, RitualCloseResponse, RitualPlan } from '$lib/api';

/**
 * Manual close-day helpers (#1813), kept framework-free so the visibility and
 * summary semantics are directly unit-testable.
 */

/** Window event used by the command palette to open the header-owned close
 * flow without coupling the palette to the modal component. */
export const CLOSE_DAY_REQUEST_EVENT = 'joidy:close-day';

export interface CloseDaySummary {
  /** Planned goals already completed when the day was closed. */
  completedGoals: number | null;
  /** Planned goals still open when the day was closed. */
  pendingGoals: number | null;
  /** Close XP when the close response carries it (older backends omit it). */
  xpAwarded: number | null;
  /** Stale sessions auto-closed as housekeeping, when reported by the backend. */
  autoClosedSessions: number | null;
}

/** Goal ids planned for the ritual day: primary first, then deduped
 * secondaries. Light tasks are calendar tasks, not goals, so they are outside
 * the completed/pending-goal counts. */
export function plannedGoalIds(plan: RitualPlan | null | undefined): number[] {
  if (!plan) return [];
  const ids = [
    ...(plan.primary_goal_id !== undefined ? [plan.primary_goal_id] : []),
    ...(plan.secondary_goal_ids ?? []),
  ];
  return Array.from(new Set(ids));
}

export function countPlannedGoalCompletion(
  plan: RitualPlan | null | undefined,
  goals: Goal[] | null,
): { completed: number; pending: number } | null {
  const ids = plannedGoalIds(plan);
  if (ids.length === 0) return { completed: 0, pending: 0 };
  if (goals === null) return null;

  const byId = new Map(goals.map((goal) => [goal.id, goal]));
  let completed = 0;
  let pending = 0;
  for (const id of ids) {
    const goal = byId.get(id);
    // A missing/deleted planned goal cannot be completed after the fact; keep
    // it visible as pending rather than silently dropping it from the recap.
    if (goal?.state === 'COMPLETED' || goal?.is_completed === true)
      completed += 1;
    else pending += 1;
  }
  return { completed, pending };
}

function firstNumber(...values: (number | undefined)[]): number | null {
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value)) return value;
  }
  return null;
}

/** Normalize the close response into the small end-of-day recap the modal
 * renders. Backend-provided counts win; the goal-list derivation is the
 * compatibility fallback for the bare-session response shape. */
export function buildCloseDaySummary(
  response: RitualCloseResponse,
  plan: RitualPlan | null | undefined,
  goals: Goal[] | null,
): CloseDaySummary {
  const payload = response.summary ?? {};
  const fallback = countPlannedGoalCompletion(plan, goals);
  const completed = firstNumber(
    payload.completed_goals,
    response.completed_goals,
  );
  const pending = firstNumber(payload.pending_goals, response.pending_goals);

  return {
    completedGoals: completed ?? fallback?.completed ?? null,
    pendingGoals: pending ?? fallback?.pending ?? null,
    xpAwarded: firstNumber(
      payload.xp_awarded,
      response.xp_awarded,
      response.gamification?.xp_awarded,
    ),
    autoClosedSessions: firstNumber(
      payload.auto_closed_sessions,
      response.auto_closed_sessions,
    ),
  };
}
