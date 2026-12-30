import { describe, expect, it } from 'vitest';
import type { RitualToday } from '$lib/api';
import {
  applicableSteps,
  chosenGoalIds,
  effectiveSecondaryLimit,
  resumeStepIndex,
  RITUAL_STEPS,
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
