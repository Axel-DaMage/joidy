import type { RitualPlanMode, RitualStepId, RitualToday } from '$lib/api';

export type { RitualPlanMode, RitualStepId };

/**
 * Startup takeover step pipeline (#1809) — route-driven since #2511.
 *
 * Each step declares `isApplicable(ctx)` and `canContinue(ctx)` — the wizard
 * is a pure projection of the context, so non-applicable steps auto-skip and
 * the flow adapts per user (no calendar integration, empty inbox, no vault…)
 * without configuration. Routes (`RITUAL_ROUTES`) only select and order the
 * registered steps; they add no applicability logic of their own. Kept
 * framework-free so Vitest covers it without a DOM.
 */

/** Startup routes (#2511): the user picks (or accepts the suggested) route at
 * takeover start and the wizard renders only that route's steps. */
export type RitualRouteId = 'focus' | 'admin' | 'light' | 'decide_later';

/** Everything the pipeline needs to decide applicability and continuance. */
export interface RitualContext {
  /** Today's session row (`GET /ritual/today`). */
  session: RitualToday | null;
  /** Today's mood already logged — MoodPicker selection or a pre-existing
   * `/mood` entry both satisfy the check-in. */
  moodLogged: boolean;
  /** Today's mood score (1–5) once logged — feeds the route suggestion
   * (#2511). */
  moodScore?: number | null;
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
  /** Goals still sitting in INBOX awaiting triage (#2512). `undefined` —
   * headless contexts — reads as 0. */
  goalInboxCount?: number;
  /** `GET /goals` is reachable → the goals_review step can triage AND offer
   * inline capture (#2512). `undefined` means "unknown → assume available";
   * only an explicit `false` with an empty goal inbox auto-skips the step
   * (nothing to review and creation off the table). */
  goalsAvailable?: boolean;
  /** Chosen goal ids that already have a block today (timed or explicitly
   * all-day "no fixed time" — both are normal calendar tasks). */
  scheduledGoalIds: ReadonlySet<number>;
  /** Display order of the chosen goals (degraded scheduling mode). */
  orderedGoalIds: number[];
  /** Step ids with a UI implementation registered (the takeover fills this
   * from its component map). `undefined` — tests and headless callers —
   * means "every step renders". Steps whose component has not landed yet
   * auto-skip (#2511). */
  implementedSteps?: ReadonlySet<RitualStepId>;
  /** Gmail integration probe (#2513): `true` only after the takeover's
   * status call reports a connected mailbox; explicit `false` auto-skips
   * the `emails` step; `undefined` — unprobed/headless ctx — stays
   * optimistic, same policy as the other optional gates. */
  gmailConnected?: boolean;
  /** Unread inbox count rendered by the `emails` step badge;
   * `null`/`undefined` = unknown (the step degrades to a generic prompt). */
  gmailUnread?: number | null;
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
 * An absent/empty list means "everything applies" (defensive fallback).
 * Only applied to step ids the backend actually knows — the route-only ids
 * added in #2511 (`goals_review`, `daily_note`, `emails`) are never listed,
 * so the server list cannot gate them. */
function serverAllows(stepId: RitualStepId, ctx: RitualContext): boolean {
  const allowed = ctx.session?.steps;
  if (!allowed || allowed.length === 0) return true;
  return allowed.includes(stepId);
}

/** A step id with a UI implementation. `implementedSteps` unset means every
 * step is considered implemented — the graceful-degradation gate only kicks
 * in when the takeover passes its component registry in. */
function implemented(stepId: RitualStepId, ctx: RitualContext): boolean {
  return ctx.implementedSteps === undefined || ctx.implementedSteps.has(stepId);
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
    // 1 — standalone check-in (mood + energy) for routes that don't fold it
    // into another step (#2511 light route). Skips itself once both values
    // are on record — a reload or a pre-existing entry never re-asks.
    id: 'checkin',
    index: 1,
    isApplicable: (ctx) =>
      serverAllows('checkin', ctx) &&
      implemented('checkin', ctx) &&
      !(ctx.moodLogged && ctx.energy !== null),
    canContinue: (ctx) => ctx.moodLogged && ctx.energy !== null,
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
    isApplicable: (ctx) => serverAllows('choose', ctx) && implemented('choose', ctx),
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
    isApplicable: (ctx) => serverAllows('schedule', ctx) && implemented('schedule', ctx),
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
    isApplicable: (ctx) => serverAllows('launch', ctx) && implemented('launch', ctx),
    canContinue: (ctx) => ctx.primaryGoalId !== null,
  },
  {
    // 6 — goal inbox triage + inline capture (#2512). Applicable whenever
    // there is something to review OR capture is still on the table; it
    // auto-skips only when the goal surface is entirely absent — no inbox
    // goals AND creation declined (`GET /goals` unreachable). The server
    // step list can't gate ids it doesn't know. `canContinue` never
    // hard-blocks: creating is optional and triage defers like `empty`.
    id: 'goals_review',
    index: 6,
    isApplicable: (ctx) =>
      implemented('goals_review', ctx) &&
      ((ctx.goalInboxCount ?? 0) > 0 || ctx.goalsAvailable !== false),
    canContinue: () => true,
  },
  {
    // 7 — daily note (#2513): orientation + deep-link, never a gate. Same
    // contract as `goals_review`.
    id: 'daily_note',
    index: 7,
    isApplicable: (ctx) => implemented('daily_note', ctx),
    canContinue: () => true,
  },
  {
    // 8 — morning email triage (#2513). Pointless without a connected
    // mailbox: an explicit `gmailConnected: false` probe result auto-skips
    // it. An unprobed ctx (`undefined`) stays optimistic so headless
    // callers keep the same "everything applies" fallback the other
    // optional gates use.
    id: 'emails',
    index: 8,
    isApplicable: (ctx) => implemented('emails', ctx) && ctx.gmailConnected !== false,
    canContinue: () => true,
  },
];

const STEP_BY_ID = new Map(RITUAL_STEPS.map((s) => [s.id, s] as const));

export interface RitualRouteDef {
  id: RitualRouteId;
  /** Step ids in route order, resolved against `RITUAL_STEPS`. Sibling
   * issues append here (and register the step component) — the takeover and
   * this file need no further changes for a new route step. */
  steps: RitualStepId[];
  /** Plan mode the route completes with (#2510): `open` finishes the
   * Startup without a primary goal; `auto` resolves at finish time —
   * `committed` when a primary goal was picked, `open` otherwise (the
   * admin route's optional planning tail). */
  planMode: RitualPlanMode | 'auto';
  /** First step id of the route's optional tail — while the wizard sits on
   * a tail step (and it isn't the last step) the footer offers a
   * "finish early" escape instead of forcing the tail. */
  optionalFrom?: RitualStepId;
}

export const FOCUS_ROUTE: RitualRouteDef = {
  // Today's pipeline verbatim — `committed` only (#2511 keeps it
  // pixel/behavior-identical to the pre-route wizard).
  id: 'focus',
  steps: ['close_yesterday', 'empty', 'choose', 'schedule', 'launch'],
  planMode: 'committed',
};

export const RITUAL_ROUTES: RitualRouteDef[] = [
  FOCUS_ROUTE,
  {
    // Orientation-first: review state before committing. `choose → launch`
    // is the optional planning tail — finishing early lands `open`.
    id: 'admin',
    steps: [
      'close_yesterday',
      'empty',
      'goals_review',
      'daily_note',
      'emails',
      'choose',
      'launch',
    ],
    planMode: 'auto',
    optionalFrom: 'choose',
  },
  {
    // Bare minimum: check-in (mood + energy inside the first applicable
    // step) then the daily note — `open` mode.
    id: 'light',
    steps: ['checkin', 'daily_note'],
    planMode: 'open',
  },
  {
    // Clear the decks and start the day undecided — `open` mode.
    id: 'decide_later',
    steps: ['empty', 'daily_note'],
    planMode: 'open',
  },
];

export function routeById(id: string | null | undefined): RitualRouteDef | undefined {
  return RITUAL_ROUTES.find((r) => r.id === id);
}

export function isRitualRouteId(id: string | null | undefined): id is RitualRouteId {
  return routeById(id) !== undefined;
}

/** Plan mode the route completes with right now (#2510). */
export function resolvePlanMode(route: RitualRouteDef, ctx: RitualContext): RitualPlanMode {
  if (route.planMode !== 'auto') return route.planMode;
  return ctx.primaryGoalId !== null ? 'committed' : 'open';
}

/** Step ids forming the route's optional tail (empty when the route has
 * none). While the wizard sits on one of these — and it isn't the last
 * applicable step — the "finish early" affordance is shown. */
export function optionalTailSteps(route: RitualRouteDef): ReadonlySet<RitualStepId> {
  if (!route.optionalFrom) return new Set();
  const from = route.steps.indexOf(route.optionalFrom);
  return new Set(from < 0 ? [] : route.steps.slice(from));
}

/** Applicable steps in route order — the wizard's visible sequence. `route`
 * defaults to `focus` so pre-route callers reproduce the single fixed
 * pipeline exactly. */
export function applicableSteps(
  ctx: RitualContext,
  route: RitualRouteDef = FOCUS_ROUTE
): RitualStepDef[] {
  return route.steps
    .map((id) => STEP_BY_ID.get(id))
    .filter((s): s is RitualStepDef => s !== undefined)
    .filter((s) => s.isApplicable(ctx));
}

// ── Resume pointer (#2511) ─────────────────────────────────────────────────
// `startup_step` is a free-form string the backend stores verbatim, so the
// resume pointer is encoded `"<route>:<step>"` — reloads and second devices
// reopen inside the same route. Pointers written before routes existed are
// bare step ids and parse with `route: null` (the pre-route pipeline was
// always `focus`).

export interface ResumePointer {
  route: RitualRouteId | null;
  step: string | null;
}

const POINTER_SEP = ':';

export function parseResumePointer(raw: string | null | undefined): ResumePointer {
  if (!raw) return { route: null, step: null };
  const sep = raw.indexOf(POINTER_SEP);
  if (sep < 0) return { route: null, step: raw };
  const maybeRoute = raw.slice(0, sep);
  if (!isRitualRouteId(maybeRoute)) return { route: null, step: raw };
  return { route: maybeRoute, step: raw.slice(sep + 1) || null };
}

export function formatResumePointer(route: RitualRouteDef, stepId: RitualStepId): string {
  return `${route.id}${POINTER_SEP}${stepId}`;
}

/**
 * Where to reopen the takeover given a persisted `startup_step` (an encoded
 * `"<route>:<step>"` pointer, a legacy bare step id, or `null` → start at
 * the first applicable step).
 * A persisted step that no longer applies resumes at the last applicable one.
 */
/** A day with no free time left caps the suggestion at 0, which would leave
 * every "add secondary" button dead: the cap is advice, so keep two slots. */
export function effectiveSecondaryLimit(limit: number, source?: string): number {
  return limit <= 0 && source === 'capacity' ? 2 : Math.max(0, limit);
}

export function resumeStepIndex(ctx: RitualContext, route: RitualRouteDef = FOCUS_ROUTE): number {
  const steps = applicableSteps(ctx, route);
  if (steps.length === 0) return 0;
  const saved = parseResumePointer(ctx.session?.session.startup_step);
  // A pointer recorded inside a different route never mid-resumes this one —
  // switching routes restarts at the route's first step.
  if (saved.route !== null && saved.route !== route.id) return 0;
  if (!saved.step) return 0;

  const match = steps.findIndex((s) => s.id === saved.step);
  // Focus picks live only in memory until the ritual completes, so a reload
  // past Choose would land on an empty Schedule/Launch: pick again instead.
  const choose = steps.findIndex((s) => s.id === 'choose');
  if (ctx.primaryGoalId === null && choose >= 0 && match > choose) return choose;
  if (match >= 0) return match;
  // Step ids retired mid-flow keep their resume target: a persisted
  // 'checkin' pointer reopens Choose, where the check-in strip now lives —
  // but only on routes where the check-in merged into Choose. On routes
  // with a standalone check-in step the direct match above already hit.
  const alias = saved.step === 'checkin' ? 'choose' : null;
  if (alias) {
    const aliasMatch = steps.findIndex((s) => s.id === alias);
    if (aliasMatch >= 0) return aliasMatch;
  }
  // Saved step no longer applies / unknown id → last applicable step.
  return steps.length - 1;
}

// ── Smart default (#2511) ──────────────────────────────────────────────────
// Suggestion only — never forced. Orientation debt (a full inbox) suggests
// `admin`; a low mood or a low persisted energy suggests `light`; otherwise
// the committed `focus` pipeline stays the default.

/** Inbox backlog that tips the suggestion toward `admin`. */
export const ADMIN_INBOX_THRESHOLD = 5;
/** Mood/energy score at or below this tips the suggestion toward `light`. */
export const LOW_CHECKIN_SCORE = 2;

export function suggestRoute(ctx: RitualContext): RitualRouteId {
  if (ctx.inboxAvailable && ctx.inboxRemaining >= ADMIN_INBOX_THRESHOLD) return 'admin';
  const moodLow = ctx.moodScore !== null && ctx.moodScore !== undefined && ctx.moodScore <= LOW_CHECKIN_SCORE;
  const energyLow = ctx.energy !== null && ctx.energy <= LOW_CHECKIN_SCORE;
  if (moodLow || energyLow) return 'light';
  return 'focus';
}
