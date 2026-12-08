// Weekly goal review — pure state machine (#1817).
//
// The review walks every ACTIVE goal once and applies one of three
// decisions: keep active / pause / archive. Session state is deliberately
// free of I/O — GoalReviewFlow.svelte owns the API calls (and persists each
// decision server-side via POST /goals/review/decision, so an interrupted
// review resumes where it left off). Kept pure so Vitest can exercise the
// whole flow without a DOM or network.

import type { Goal } from '$lib/api';

export type GoalReviewAction = 'keep' | 'pause' | 'archive';

export interface GoalReviewSession {
  /** Goals still waiting for a decision, in walk order. */
  pending: Goal[];
  /** Goal ids already decided this session, in decision order. */
  decidedIds: number[];
  /** goal_id → action taken (this session). */
  decisions: Record<number, GoalReviewAction>;
  /** Total goals in the walk (decided + pending) — for progress display. */
  total: number;
}

/** An ACTIVE, not-yet-completed goal is reviewable — mirrors the backend's
 *  active_count / execution-queue rule. */
export function isReviewableGoal(goal: Goal): boolean {
  return goal.state === 'ACTIVE' && !goal.is_completed;
}

/**
 * Build a review session over ``goals``. ``decidedIds`` (from the server's
 * review state) are filtered out so reopening a half-done review resumes at
 * the first undecided goal. Order follows the list order — the caller passes
 * the API's priority-sorted listing.
 */
export function createReviewSession(goals: Goal[], decidedIds: number[] = []): GoalReviewSession {
  const decided = new Set(decidedIds);
  const reviewable = goals.filter(isReviewableGoal);
  const pending = reviewable.filter((g) => !decided.has(g.id));
  return { pending, decidedIds: [], decisions: {}, total: reviewable.length };
}

/** The goal currently up for a decision, or null when the walk is over. */
export function currentReviewGoal(session: GoalReviewSession): Goal | null {
  return session.pending[0] ?? null;
}

export function isReviewFinished(session: GoalReviewSession): boolean {
  return session.pending.length === 0;
}

/**
 * Apply ``action`` to the current goal and advance. Returns a NEW session —
 * callers swap it in wholesale. No-op (returns the same session) when the
 * walk is already finished or the goal id does not match the head, so a
 * stale/double keypress can never skip a goal silently.
 */
export function applyReviewAction(
  session: GoalReviewSession,
  goalId: number,
  action: GoalReviewAction
): GoalReviewSession {
  const head = currentReviewGoal(session);
  if (!head || head.id !== goalId) return session;
  return {
    ...session,
    pending: session.pending.slice(1),
    decidedIds: [...session.decidedIds, goalId],
    decisions: { ...session.decisions, [goalId]: action },
  };
}

/** How many goals were decided this session per action — summary screen. */
export function countReviewDecisions(session: GoalReviewSession): Record<GoalReviewAction, number> {
  const counts: Record<GoalReviewAction, number> = { keep: 0, pause: 0, archive: 0 };
  for (const id of session.decidedIds) {
    const action = session.decisions[id];
    if (action) counts[action] += 1;
  }
  return counts;
}

/**
 * Progress counter: how many goals of the walk have been decided overall,
 * including ones decided server-side before this session resumed.
 */
export function reviewProgress(session: GoalReviewSession, serverDecidedCount = 0): number {
  return serverDecidedCount + session.decidedIds.length;
}

/** Locale-agnostic weekday label key — ``date.weekday()`` convention. */
export const REVIEW_WEEKDAY_KEYS = [
  'weekdayMon',
  'weekdayTue',
  'weekdayWed',
  'weekdayThu',
  'weekdayFri',
  'weekdaySat',
  'weekdaySun',
] as const;
