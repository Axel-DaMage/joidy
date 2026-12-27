import type { RitualStepId, RitualToday } from '$lib/api';

export type { RitualStepId };

/**
 * Startup takeover step pipeline (#1809).
 *
 * Each step declares `isApplicable(ctx)` and `canContinue(ctx)` — the wizard
 * is a pure projection of the context, so non-applicable steps auto-skip and
 * the flow adapts per user (no calendar integration, empty inbox, no vault…)
 * without configuration. Kept framework-free so Vitest covers it without a
 * DOM.
 */

/** Everything the pipeline needs to decide applicability and continuance. */
export interface RitualContext {
  /** Today's session row (`GET /ritual/today`). */
  session: RitualToday | null;
  /** Today's mood already logged — MoodPicker selection or a pre-existing
   * `/mood` entry both satisfy the check-in. */
  moodLogged: boolean;
  /** Check-in energy pick (1–5). The check-in UI lives inside Choose since
   * #2086 owner review — the value still ships in the step `data` payload
   * so it reaches `plan.checkin` and the daily note (#1809). */
  energy: number | null;
  /** `GET /ritual/inbox` (#1811) is reachable. */
  inboxAvailable: boolean;
  /** Inbox items still awaiting triage. */
  inboxRemaining: number;
  /** Goals fetched for shortlist fallback + chosen-goal display. */
  primaryGoalId: number | null;
  secondaryGoalIds: number[];
  /** Secondary cap (`GET /ritual/shortlist` limit or fallback). */
  secondaryLimit: number;
  /** Any calendar integration connected → real calendar in locked mode
   * (#1812); otherwise the step degrades to ordering the chosen list. */
  calendarAvailable: boolean;
  /** Chosen goal ids that already have a block today (timed or explicitly
   * all-day "no fixed time" — both are normal calendar tasks). */
  scheduledGoalIds: ReadonlySet<number>;
  /** Display order of the chosen goals (degraded scheduling mode). */
  orderedGoalIds: number[];
}

/** Chosen goals in display order: primary first, then secondaries. */
export function chosenGoalIds(ctx: RitualContext): number[] {
  return [
    ...(ctx.primaryGoalId !== null ? [ctx.primaryGoalId] : []),
    ...ctx.secondaryGoalIds,
  ];
}

export interface RitualStepDef {
  id: RitualStepId;
  /** Canonical pipeline position — the value persisted via
   * `POST /ritual/startup/step`. */
  index: number;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  isApplicable(ctx: RitualContext): boolean;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  canContinue(ctx: RitualContext): boolean;
}

/** Steps the server already ruled out (`steps` from `GET /ritual/today` —
 * the backend omits `close_yesterday` when no previous session is open).
 * An absent/empty list means "everything applies" (defensive fallback). */
function serverAllows(stepId: RitualStepId, ctx: RitualContext): boolean {
  const allowed = ctx.session?.steps;
  if (!allowed || allowed.length === 0) return true;
  return allowed.includes(stepId);
}

export const RITUAL_STEPS: RitualStepDef[] = [
  {
    // 0 — only when yesterday's session was left open (#1809).
    id: 'close_yesterday',
    index: 0,
    isApplicable: (ctx) =>
      serverAllows('close_yesterday', ctx) && ctx.session?.yesterday_open === true,
    // Default is "carry over" — Enter always advances.
    canContinue: () => true,
  },
  {
    // 2 — brain dump + unified inbox triage (#1811). Not applicable when the
    // endpoint is unavailable or the merged list is empty (auto-skip).
    id: 'empty',
    index: 2,
    isApplicable: (ctx) =>
      serverAllows('empty', ctx) && ctx.inboxAvailable && ctx.inboxRemaining > 0,
    // Untouched items stay for tomorrow — the step never hard-blocks.
    canContinue: () => true,
  },
  {
    // 3 — 1 primary + N secondary (capped by the shortlist limit) + light
    // tasks. The check-in (mood + energy) lives as a compact strip at the
    // top of this step since #2086 owner review: when the server allows the
    // check-in, continuing requires a mood on record AND an energy pick,
    // and advancing still submits the payload through `startup/step` so it
    // lands in `plan.checkin` (#1809).
    id: 'choose',
    index: 3,
    isApplicable: (ctx) => serverAllows('choose', ctx),
    canContinue: (ctx) =>
      ctx.primaryGoalId !== null &&
      ctx.secondaryGoalIds.length <= ctx.secondaryLimit &&
      (!serverAllows('checkin', ctx) || (ctx.moodLogged && ctx.energy !== null)),
  },
  {
    // 4 — locked scheduling (#1812). Always statically applicable: the step
    // list is computed once at takeover open, before anything is chosen —
    // gating on chosen goals here would exclude the step forever. Choose
    // precedes it and requires a primary goal, so by the time the user
    // arrives there is always something to place. Calendar integration only
    // switches between real-grid and ordering modes.
    id: 'schedule',
    index: 4,
    isApplicable: (ctx) => serverAllows('schedule', ctx),
    canContinue: (ctx) => {
      const chosen = chosenGoalIds(ctx);
      if (chosen.length === 0) return false;
      if (ctx.calendarAvailable) {
        // Every chosen goal has a block today (timed or marked no-fixed-time).
        return chosen.every((id) => ctx.scheduledGoalIds.has(id));
      }
      // Ordering mode: the ordered list must cover every chosen goal.
      return chosen.every((id) => ctx.orderedGoalIds.includes(id));
    },
  },
  {
    // 5 — Launch: Focus Mode + first pomodoro on the primary goal. The
    // backend validates the plan server-side: a primary goal is required.
    id: 'launch',
    index: 5,
    isApplicable: (ctx) => serverAllows('launch', ctx),
    canContinue: (ctx) => ctx.primaryGoalId !== null,
  },
];

/** Applicable steps in canonical order — the wizard's visible sequence. */
export function applicableSteps(ctx: RitualContext): RitualStepDef[] {
  return RITUAL_STEPS.filter((s) => s.isApplicable(ctx));
}

/**
 * Where to reopen the takeover given a persisted `startup_step` (a step id
 * string, or `null` → start at the first applicable step).
 * A persisted step that no longer applies resumes at the last applicable one.
 */
/** A day with no free time left caps the suggestion at 0, which would leave
 * every "add secondary" button dead: the cap is advice, so keep two slots. */
export function effectiveSecondaryLimit(limit: number, source?: string): number {
  return limit <= 0 && source === 'capacity' ? 2 : Math.max(0, limit);
}

export function resumeStepIndex(ctx: RitualContext): number {
  const steps = applicableSteps(ctx);
  if (steps.length === 0) return 0;
  const saved = ctx.session?.session.startup_step;
  if (!saved) return 0;

  const match = steps.findIndex((s) => s.id === saved);
  // Focus picks live only in memory until the ritual completes, so a reload
  // past Choose would land on an empty Schedule/Launch: pick again instead.
  const choose = steps.findIndex((s) => s.id === 'choose');
  if (ctx.primaryGoalId === null && choose >= 0 && match > choose) return choose;
  if (match >= 0) return match;
  // Step ids retired mid-flow keep their resume target: a persisted
  // 'checkin' pointer reopens Choose, where the check-in strip now lives.
  const alias = saved === 'checkin' ? 'choose' : null;
  if (alias) {
    const aliasMatch = steps.findIndex((s) => s.id === alias);
    if (aliasMatch >= 0) return aliasMatch;
  }
  // Saved step no longer applies / unknown id → last applicable step.
  return steps.length - 1;
}
