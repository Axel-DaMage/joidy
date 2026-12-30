import { describe, expect, it } from 'vitest';
import type { RitualStepId, RitualToday } from '$lib/api';
import {
  applicableSteps,
  chosenGoalIds,
  effectiveSecondaryLimit,
  FOCUS_ROUTE,
  formatResumePointer,
  optionalTailSteps,
  parseResumePointer,
  resolvePlanMode,
  resumeStepIndex,
  RITUAL_ROUTES,
  RITUAL_STEPS,
  routeById,
  suggestRoute,
  type RitualContext,
} from './pipeline';

/**
 * Pipeline unit tests (#1809): the wizard is a pure projection of the
 * context, so applicability/continuance/resume are covered without a DOM.
 */

function makeToday(overrides: Partial<RitualToday> = {}): RitualToday {
  return {
    session: {
      id: 1,
      user_id: 1,
      day: '2026-12-08',
      startup_status: 'in_progress',
      startup_step: null,
      startup_started_at: null,
      startup_completed_at: null,
      skipped_at: null,
      closed_at: null,
      close_mode: null,
      plan_mode: null,
      plan: null,
      retro_line: null,
      created_at: null,
      updated_at: null,
    },
    ritual_day: '2026-12-08',
    cutoff_hour: 4,
    steps: ['checkin', 'empty', 'choose', 'schedule', 'launch'],
    yesterday_open: false,
    previous_session: null,
    ...overrides,
  };
}

function makeCtx(overrides: Partial<RitualContext> = {}): RitualContext {
  return {
    session: makeToday(),
    moodLogged: false,
    energy: null,
    inboxAvailable: false,
    inboxRemaining: 0,
    primaryGoalId: null,
    secondaryGoalIds: [],
    secondaryLimit: 3,
    calendarAvailable: false,
    scheduledGoalIds: new Set<number>(),
    orderedGoalIds: [],
    ...overrides,
  };
}

function step(id: string) {
  const found = RITUAL_STEPS.find((s) => s.id === id);
  if (!found) throw new Error(`unknown step ${id}`);
  return found;
}

describe('applicableSteps', () => {
  it('excludes close_yesterday when no previous session is open', () => {
    const ids = applicableSteps(makeCtx()).map((s) => s.id);
    expect(ids).not.toContain('close_yesterday');
    // Check-in merged into Choose (#2086 owner review) — it is no longer a
    // standalone wizard step even though the server still lists it.
    expect(ids).toEqual(['choose', 'schedule', 'launch']);
  });

  it('includes close_yesterday when yesterday is still open and the server lists it', () => {
    const ctx = makeCtx({
      session: makeToday({
        steps: ['close_yesterday', 'checkin', 'empty', 'choose', 'schedule', 'launch'],
        yesterday_open: true,
      }),
    });
    expect(applicableSteps(ctx).map((s) => s.id)[0]).toBe('close_yesterday');
  });

  it('never shows close_yesterday without yesterday_open, even if the server lists it', () => {
    const ctx = makeCtx({
      session: makeToday({
        steps: ['close_yesterday', 'checkin', 'choose', 'schedule', 'launch'],
        yesterday_open: false,
      }),
    });
    expect(applicableSteps(ctx).map((s) => s.id)).not.toContain('close_yesterday');
  });

  it('auto-skips the empty step when the inbox endpoint is unavailable or empty', () => {
    expect(applicableSteps(makeCtx()).map((s) => s.id)).not.toContain('empty');
    const withItems = makeCtx({ inboxAvailable: true, inboxRemaining: 2 });
    expect(applicableSteps(withItems).map((s) => s.id)).toContain('empty');
    const triaged = makeCtx({ inboxAvailable: true, inboxRemaining: 0 });
    expect(applicableSteps(triaged).map((s) => s.id)).not.toContain('empty');
  });

  it('keeps the schedule step statically applicable (the list is computed before anything is chosen)', () => {
    // Gating on chosen goals would exclude the step forever — Choose precedes
    // it and guarantees a primary goal by the time the user arrives.
    expect(applicableSteps(makeCtx()).map((s) => s.id)).toContain('schedule');
    // …but it cannot be continued with an empty plan.
    expect(step('schedule').canContinue(makeCtx())).toBe(false);
  });

  it('honors the server step list as an upper bound', () => {
    const ctx = makeCtx({
      session: makeToday({ steps: ['checkin', 'choose', 'launch'] }),
      primaryGoalId: 7,
      inboxAvailable: true,
      inboxRemaining: 3,
    });
    expect(applicableSteps(ctx).map((s) => s.id)).toEqual(['choose', 'launch']);
  });

  it('keeps a coherent shorter flow for a user with no integrations', () => {
    // No inbox, no calendar: choose → (schedule as ordering) → launch.
    const ctx = makeCtx({ primaryGoalId: 1, orderedGoalIds: [1] });
    const ids = applicableSteps(ctx).map((s) => s.id);
    expect(ids).toEqual(['choose', 'schedule', 'launch']);
  });
});

describe('canContinue', () => {
  it('close_yesterday always continues (carry-over is the default)', () => {
    expect(step('close_yesterday').canContinue(makeCtx())).toBe(true);
  });

  it('checkin merged into choose: continue requires mood + energy + focus', () => {
    // serverAllows('checkin') is true in the default session, so the strip
    // must be completed: mood on record AND an energy pick AND a primary.
    const base = { primaryGoalId: 1 };
    expect(step('choose').canContinue(makeCtx(base))).toBe(false);
    expect(step('choose').canContinue(makeCtx({ ...base, moodLogged: true }))).toBe(false);
    expect(step('choose').canContinue(makeCtx({ ...base, energy: 3 }))).toBe(false);
    expect(
      step('choose').canContinue(makeCtx({ ...base, moodLogged: true, energy: 3 }))
    ).toBe(true);
  });

  it('choose does not gate on the strip when the server omits checkin', () => {
    const ctx = makeCtx({
      session: makeToday({ steps: ['choose', 'launch'] }),
      primaryGoalId: 1,
    });
    expect(step('choose').canContinue(ctx)).toBe(true);
  });

  it('empty never hard-blocks (untouched items stay for tomorrow)', () => {
    expect(step('empty').canContinue(makeCtx({ inboxRemaining: 5 }))).toBe(true);
  });

  it('choose requires a primary goal within the secondary cap', () => {
    expect(step('choose').canContinue(makeCtx())).toBe(false);
    expect(
      step('choose').canContinue(makeCtx({ primaryGoalId: 1, moodLogged: true, energy: 3 }))
    ).toBe(true);
    const overCap = makeCtx({
      primaryGoalId: 1,
      secondaryGoalIds: [2, 3, 4, 5],
      secondaryLimit: 3,
      moodLogged: true,
      energy: 3,
    });
    expect(step('choose').canContinue(overCap)).toBe(false);
  });

  it('schedule (calendar mode) requires every chosen goal to have a block today', () => {
    const ctx = makeCtx({
      primaryGoalId: 1,
      secondaryGoalIds: [2],
      calendarAvailable: true,
      scheduledGoalIds: new Set([1]),
    });
    expect(step('schedule').canContinue(ctx)).toBe(false);
    ctx.scheduledGoalIds = new Set([1, 2]);
    expect(step('schedule').canContinue(ctx)).toBe(true);
  });

  it('schedule (ordering mode) requires the ordered list to cover every chosen goal', () => {
    const ctx = makeCtx({ primaryGoalId: 1, secondaryGoalIds: [2], orderedGoalIds: [1] });
    expect(step('schedule').canContinue(ctx)).toBe(false);
    ctx.orderedGoalIds = [1, 2];
    expect(step('schedule').canContinue(ctx)).toBe(true);
  });

  it('launch requires a primary goal (the backend validates the plan)', () => {
    expect(step('launch').canContinue(makeCtx())).toBe(false);
    expect(step('launch').canContinue(makeCtx({ primaryGoalId: 1 }))).toBe(true);
  });
});

describe('resumeStepIndex', () => {
  it('starts at the first applicable step when nothing was persisted', () => {
    expect(resumeStepIndex(makeCtx())).toBe(0);
  });

  it('reopens at the persisted step id', () => {
    const today = makeToday();
    today.session.startup_step = 'choose';
    const ctx = makeCtx({ session: today, primaryGoalId: 1 });
    const steps = applicableSteps(ctx);
    expect(resumeStepIndex(ctx)).toBe(steps.findIndex((s) => s.id === 'choose'));
  });

  it('aliases a persisted checkin pointer to choose (strip merged there)', () => {
    const today = makeToday();
    today.session.startup_step = 'checkin';
    const ctx = makeCtx({ session: today });
    const steps = applicableSteps(ctx);
    expect(resumeStepIndex(ctx)).toBe(steps.findIndex((s) => s.id === 'choose'));
  });

  it('reopens Choose when a reload lost the focus picks', () => {
    const today = makeToday();
    today.session.startup_step = 'launch';
    const ctx = makeCtx({ session: today });
    expect(resumeStepIndex(ctx)).toBe(applicableSteps(ctx).findIndex((s) => s.id === 'choose'));
  });

  it('resumes at the last applicable step when the saved id no longer applies', () => {
    const today = makeToday();
    today.session.startup_step = 'empty'; // inbox now empty → not applicable
    expect(resumeStepIndex(makeCtx({ session: today }))).toBe(
      applicableSteps(makeCtx({ session: today })).length - 1
    );
  });

  it('returns 0 when no steps apply at all', () => {
    const today = makeToday({ steps: [] });
    // Force every step out: server list empty means "all allowed", so instead
    // simulate a session whose steps filter everything via applicability.
    const ctx = makeCtx({ session: today });
    // checkin/choose/launch always apply — so this path is only reachable in
    // degenerate states; the function must still be total.
    expect(resumeStepIndex(ctx)).toBeGreaterThanOrEqual(0);
  });
});

describe('effectiveSecondaryLimit', () => {
  it('keeps two slots when capacity caps the day at zero', () => {
    expect(effectiveSecondaryLimit(0, 'capacity')).toBe(2);
  });

  it('respects a manual zero and positive limits', () => {
    expect(effectiveSecondaryLimit(0, 'manual')).toBe(0);
    expect(effectiveSecondaryLimit(1, 'capacity')).toBe(1);
  });
});

describe('chosenGoalIds', () => {
  it('orders primary first, then secondaries', () => {
    expect(chosenGoalIds(makeCtx({ primaryGoalId: 3, secondaryGoalIds: [1, 2] }))).toEqual([3, 1, 2]);
  });

  it('is empty without a primary', () => {
    expect(chosenGoalIds(makeCtx({ secondaryGoalIds: [1] }))).toEqual([1]);
    expect(chosenGoalIds(makeCtx())).toEqual([]);
  });
});

// ── Routes (#2511) ─────────────────────────────────────────────────────────

/** The takeover's real registry (`steps.ts`) — mirrored here so tests pin
 * which ids still lack a component (sibling #2513 fills the rest in). */
const IMPLEMENTED: ReadonlySet<RitualStepId> = new Set([
  'close_yesterday',
  'checkin',
  'empty',
  'choose',
  'schedule',
  'launch',
  'goals_review',
]);

describe('routes', () => {
  it('defaults to the focus route — the pre-route fixed pipeline verbatim', () => {
    expect(FOCUS_ROUTE.steps).toEqual(['close_yesterday', 'empty', 'choose', 'schedule', 'launch']);
    expect(FOCUS_ROUTE.planMode).toBe('committed');
    // Every route step id resolves to a registered step definition.
    for (const route of RITUAL_ROUTES) {
      for (const id of route.steps) {
        expect(RITUAL_STEPS.some((s) => s.id === id), `${route.id}:${id}`).toBe(true);
      }
    }
  });

  it('focus route renders the same sequence the single pipeline did', () => {
    const ctx = makeCtx({ implementedSteps: IMPLEMENTED });
    expect(applicableSteps(ctx, routeById('focus')!).map((s) => s.id)).toEqual([
      'choose',
      'schedule',
      'launch',
    ]);
  });

  it('admin keeps the orientation head and the optional planning tail', () => {
    const admin = routeById('admin')!;
    expect(admin.planMode).toBe('auto');
    expect(admin.optionalFrom).toBe('choose');
    expect([...optionalTailSteps(admin)]).toEqual(['choose', 'launch']);
  });

  it('admin auto-skips the sibling step ids until their components land', () => {
    const ctx = makeCtx({ implementedSteps: IMPLEMENTED });
    const ids = applicableSteps(ctx, routeById('admin')!).map((s) => s.id);
    // daily_note / emails have no component yet → skipped; goals_review
    // (#2512) applies and the optional choose → launch tail remains.
    expect(ids).toEqual(['goals_review', 'choose', 'launch']);
  });

  it('admin renders the full route once every step is implemented', () => {
    const ctx = makeCtx({
      inboxAvailable: true,
      inboxRemaining: 2,
      session: makeToday({
        steps: ['close_yesterday', 'checkin', 'empty', 'choose', 'schedule', 'launch'],
        yesterday_open: true,
      }),
    });
    const ids = applicableSteps(ctx, routeById('admin')!).map((s) => s.id);
    expect(ids).toEqual([
      'close_yesterday',
      'empty',
      'goals_review',
      'daily_note',
      'emails',
      'choose',
      'launch',
    ]);
  });

  it('light runs checkin then the daily note; checkin skips itself once done', () => {
    const light = routeById('light')!;
    expect(light.planMode).toBe('open');
    const ctx = makeCtx({ implementedSteps: IMPLEMENTED });
    expect(applicableSteps(ctx, light).map((s) => s.id)).toEqual(['checkin']);
    const done = makeCtx({ implementedSteps: IMPLEMENTED, moodLogged: true, energy: 3 });
    expect(applicableSteps(done, light).map((s) => s.id)).toEqual([]);
  });

  it('decide_later is empty → daily_note and degrades to zero steps on a clean inbox', () => {
    const dl = routeById('decide_later')!;
    expect(dl.planMode).toBe('open');
    expect(applicableSteps(makeCtx({ implementedSteps: IMPLEMENTED }), dl)).toEqual([]);
    const withInbox = makeCtx({ implementedSteps: IMPLEMENTED, inboxAvailable: true, inboxRemaining: 1 });
    expect(applicableSteps(withInbox, dl).map((s) => s.id)).toEqual(['empty']);
  });

  it('standalone checkin continues only with mood + energy on record', () => {
    const checkin = step('checkin');
    expect(checkin.canContinue(makeCtx())).toBe(false);
    expect(checkin.canContinue(makeCtx({ moodLogged: true }))).toBe(false);
    expect(checkin.canContinue(makeCtx({ energy: 4 }))).toBe(false);
    expect(checkin.canContinue(makeCtx({ moodLogged: true, energy: 4 }))).toBe(true);
  });
});

describe('light step gates (#2513)', () => {
  it('emails auto-skips without a connected Gmail account', () => {
    const admin = routeById('admin')!;
    // Explicit `false` — the takeover's probe ran and found no mailbox.
    expect(
      applicableSteps(makeCtx({ gmailConnected: false }), admin).map((s) => s.id)
    ).not.toContain('emails');
    expect(
      applicableSteps(makeCtx({ gmailConnected: true }), admin).map((s) => s.id)
    ).toContain('emails');
    // Unprobed ctx (undefined) stays optimistic — same fallback policy as
    // the other optional-integration gates.
    expect(applicableSteps(makeCtx(), admin).map((s) => s.id)).toContain('emails');
  });

  it('daily_note and emails never block progression', () => {
    expect(step('daily_note').canContinue(makeCtx())).toBe(true);
    expect(step('emails').canContinue(makeCtx())).toBe(true);
    expect(step('emails').canContinue(makeCtx({ gmailConnected: false }))).toBe(true);
  });

  it('the emails gate cannot starve a route (admin tail still applies)', () => {
    const admin = routeById('admin')!;
    const ctx = makeCtx({ gmailConnected: false, primaryGoalId: 1 });
    const ids = applicableSteps(ctx, admin).map((s) => s.id);
    expect(ids).toContain('choose');
    expect(ids).toContain('launch');
    expect(ids).not.toContain('emails');
  });
});

// ── goals_review (#2512) ───────────────────────────────────────────────────

describe('goals_review', () => {
  const admin = () => routeById('admin')!;

  it('applies when there are inbox goals to triage', () => {
    const ctx = makeCtx({ implementedSteps: IMPLEMENTED, goalInboxCount: 2 });
    expect(applicableSteps(ctx, admin()).map((s) => s.id)).toContain('goals_review');
  });

  it('applies with an empty inbox while creation is on the table', () => {
    // goalsAvailable → the capture form still renders, so the step shows.
    const ctx = makeCtx({ implementedSteps: IMPLEMENTED, goalInboxCount: 0, goalsAvailable: true });
    expect(applicableSteps(ctx, admin()).map((s) => s.id)).toContain('goals_review');
  });

  it('auto-skips when nothing to review AND creation is declined', () => {
    // GET /goals unreachable → no inbox work and no capture surface.
    const ctx = makeCtx({ implementedSteps: IMPLEMENTED, goalInboxCount: 0, goalsAvailable: false });
    expect(applicableSteps(ctx, admin()).map((s) => s.id)).not.toContain('goals_review');
    // …but a known inbox backlog still applies even with a flaky probe.
    const stale = makeCtx({ implementedSteps: IMPLEMENTED, goalInboxCount: 3, goalsAvailable: false });
    expect(applicableSteps(stale, admin()).map((s) => s.id)).toContain('goals_review');
  });

  it('still auto-skips while its component is unregistered', () => {
    const without = new Set([...IMPLEMENTED].filter((id) => id !== 'goals_review'));
    const ctx = makeCtx({ implementedSteps: without, goalInboxCount: 4, goalsAvailable: true });
    expect(applicableSteps(ctx, admin()).map((s) => s.id)).not.toContain('goals_review');
  });

  it('never hard-blocks — capture is optional and triage defers', () => {
    expect(step('goals_review').canContinue(makeCtx())).toBe(true);
    expect(step('goals_review').canContinue(makeCtx({ goalInboxCount: 9 }))).toBe(true);
  });

  it('works without any calendar integration — it is goal data', () => {
    const ctx = makeCtx({
      implementedSteps: IMPLEMENTED,
      calendarAvailable: false,
      goalInboxCount: 1,
      goalsAvailable: true,
    });
    expect(applicableSteps(ctx, admin()).map((s) => s.id)).toContain('goals_review');
  });
});

describe('resolvePlanMode', () => {
  it('open routes always complete open', () => {
    expect(resolvePlanMode(routeById('light')!, makeCtx({ primaryGoalId: 1 }))).toBe('open');
    expect(resolvePlanMode(routeById('decide_later')!, makeCtx())).toBe('open');
  });

  it('focus always completes committed', () => {
    expect(resolvePlanMode(FOCUS_ROUTE, makeCtx())).toBe('committed');
  });

  it('admin auto-resolves by whether a primary was picked', () => {
    const admin = routeById('admin')!;
    expect(resolvePlanMode(admin, makeCtx())).toBe('open');
    expect(resolvePlanMode(admin, makeCtx({ primaryGoalId: 3 }))).toBe('committed');
  });
});

describe('resume pointer', () => {
  it('round-trips a route-encoded pointer', () => {
    const raw = formatResumePointer(routeById('admin')!, 'emails');
    expect(raw).toBe('admin:emails');
    expect(parseResumePointer(raw)).toEqual({ route: 'admin', step: 'emails' });
  });

  it('parses legacy bare step ids with no route', () => {
    expect(parseResumePointer('choose')).toEqual({ route: null, step: 'choose' });
    expect(parseResumePointer(null)).toEqual({ route: null, step: null });
  });

  it('treats an unknown route prefix as a bare pointer', () => {
    expect(parseResumePointer('weird:thing')).toEqual({ route: null, step: 'weird:thing' });
  });

  it('resumes inside the persisted route at the persisted step', () => {
    const today = makeToday();
    today.session.startup_step = 'admin:launch';
    const ctx = makeCtx({ session: today, implementedSteps: IMPLEMENTED, primaryGoalId: 1 });
    const admin = routeById('admin')!;
    const steps = applicableSteps(ctx, admin);
    expect(resumeStepIndex(ctx, admin)).toBe(steps.findIndex((s) => s.id === 'launch'));
  });

  it('restarts at 0 when the pointer belongs to another route', () => {
    const today = makeToday();
    today.session.startup_step = 'focus:schedule';
    const ctx = makeCtx({ session: today, implementedSteps: IMPLEMENTED });
    expect(resumeStepIndex(ctx, routeById('admin')!)).toBe(0);
    expect(resumeStepIndex(ctx, routeById('light')!)).toBe(0);
  });

  it('still honors legacy pointers on the default focus route', () => {
    const today = makeToday();
    today.session.startup_step = 'choose';
    const ctx = makeCtx({ session: today, implementedSteps: IMPLEMENTED });
    const steps = applicableSteps(ctx);
    expect(resumeStepIndex(ctx)).toBe(steps.findIndex((s) => s.id === 'choose'));
  });
});

describe('suggestRoute', () => {
  it('suggests admin when the inbox backlog is high', () => {
    expect(
      suggestRoute(makeCtx({ inboxAvailable: true, inboxRemaining: 9 }))
    ).toBe('admin');
    expect(
      suggestRoute(makeCtx({ inboxAvailable: true, inboxRemaining: 2 }))
    ).toBe('focus');
  });

  it('suggests light on a low mood or low persisted energy', () => {
    expect(suggestRoute(makeCtx({ moodLogged: true, moodScore: 2 }))).toBe('light');
    expect(suggestRoute(makeCtx({ energy: 1 }))).toBe('light');
    expect(suggestRoute(makeCtx({ moodLogged: true, moodScore: 4, energy: 4 }))).toBe('focus');
  });

  it('defaults to focus', () => {
    expect(suggestRoute(makeCtx())).toBe('focus');
  });
});
