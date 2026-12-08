import { describe, expect, it } from 'vitest';
import type { Goal } from '$lib/api';
import {
  applyReviewAction,
  countReviewDecisions,
  createReviewSession,
  currentReviewGoal,
  isReviewFinished,
  isReviewableGoal,
  reviewProgress,
} from './goalReview';

function makeGoal(id: number, over: Partial<Goal> = {}): Goal {
  return {
    id,
    title: `goal-${id}`,
    description: '',
    source_path: null,
    temporality: 'ONEOFF',
    context: 'ANY',
    measurement_type: 'COUNT',
    target_value: 1,
    current_value: 0,
    state: 'ACTIVE',
    fail_config: 'STATIC',
    fail_emoji: '🔴',
    color: '#c8a96e',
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
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    ...over,
  };
}

describe('isReviewableGoal', () => {
  it('accepts only ACTIVE, uncompleted goals', () => {
    expect(isReviewableGoal(makeGoal(1))).toBe(true);
    expect(isReviewableGoal(makeGoal(1, { state: 'PAUSED' }))).toBe(false);
    expect(isReviewableGoal(makeGoal(1, { state: 'INBOX' }))).toBe(false);
    expect(isReviewableGoal(makeGoal(1, { state: 'CANCELLED' }))).toBe(false);
    expect(isReviewableGoal(makeGoal(1, { state: 'COMPLETED' }))).toBe(false);
    expect(isReviewableGoal(makeGoal(1, { state: 'ACTIVE', is_completed: true }))).toBe(false);
  });
});

describe('createReviewSession', () => {
  it('walks only reviewable goals in list order', () => {
    const goals = [
      makeGoal(1),
      makeGoal(2, { state: 'PAUSED' }),
      makeGoal(3),
      makeGoal(4, { state: 'COMPLETED' }),
    ];
    const s = createReviewSession(goals);
    expect(s.total).toBe(2);
    expect(s.pending.map((g) => g.id)).toEqual([1, 3]);
    expect(currentReviewGoal(s)?.id).toBe(1);
    expect(isReviewFinished(s)).toBe(false);
  });

  it('resumes past server-decided ids', () => {
    const goals = [makeGoal(1), makeGoal(2), makeGoal(3)];
    const s = createReviewSession(goals, [1, 2]);
    expect(s.total).toBe(3);
    expect(s.pending.map((g) => g.id)).toEqual([3]);
    expect(currentReviewGoal(s)?.id).toBe(3);
  });
});

describe('applyReviewAction', () => {
  it('records the decision and advances to the next goal', () => {
    const goals = [makeGoal(1), makeGoal(2)];
    let s = createReviewSession(goals);
    s = applyReviewAction(s, 1, 'pause');
    expect(s.decisions).toEqual({ 1: 'pause' });
    expect(s.decidedIds).toEqual([1]);
    expect(currentReviewGoal(s)?.id).toBe(2);
    expect(reviewProgress(s)).toBe(1);
  });

  it('rejects a decision for a goal that is not the head', () => {
    const goals = [makeGoal(1), makeGoal(2)];
    const s = createReviewSession(goals);
    const next = applyReviewAction(s, 2, 'archive');
    expect(next).toBe(s);
    expect(currentReviewGoal(next)?.id).toBe(1);
  });

  it('finishes after the last goal', () => {
    let s = createReviewSession([makeGoal(1)]);
    s = applyReviewAction(s, 1, 'keep');
    expect(isReviewFinished(s)).toBe(true);
    expect(currentReviewGoal(s)).toBeNull();
  });
});

describe('countReviewDecisions', () => {
  it('summarizes decisions per action', () => {
    let s = createReviewSession([makeGoal(1), makeGoal(2), makeGoal(3)]);
    s = applyReviewAction(s, 1, 'keep');
    s = applyReviewAction(s, 2, 'pause');
    s = applyReviewAction(s, 3, 'archive');
    expect(countReviewDecisions(s)).toEqual({ keep: 1, pause: 1, archive: 1 });
  });
});

describe('reviewProgress', () => {
  it('adds server-decided count for resumed sessions', () => {
    let s = createReviewSession([makeGoal(1), makeGoal(2), makeGoal(3)], [1]);
    s = applyReviewAction(s, 2, 'keep');
    expect(reviewProgress(s, 1)).toBe(2);
  });
});
