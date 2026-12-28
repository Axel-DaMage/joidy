import { describe, it, expect } from 'vitest';
import {
  GOAL_PRIORITY_OPTIONS,
  INBOX_PRIORITY_VALUES,
  goalPriorityLabel,
  goalPriorityScore,
  goalPrioritySelection,
  inboxGoals,
  inboxCount,
  inboxTabVisible,
  suggestedInboxPriority,
  triagePayload,
} from './goalTriage';
import type { Goal } from '$lib/api';

function makeGoal(overrides: Partial<Goal> = {}): Goal {
  return {
    id: 1,
    title: 'Goal',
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
    created_at: '2024-03-15T10:00:00',
    updated_at: '2024-03-15T10:00:00',
    ...overrides,
  };
}

describe('goalTriage — inboxGoals', () => {
  it('filters only INBOX goals', () => {
    const goals = [
      makeGoal({ id: 1, state: 'INBOX' }),
      makeGoal({ id: 2, state: 'ACTIVE' }),
      makeGoal({ id: 3, state: 'INBOX' }),
      makeGoal({ id: 4, state: 'COMPLETED' }),
    ];
    const inbox = inboxGoals(goals);
    expect(inbox.map((g) => g.id)).toEqual([1, 3]);
    expect(inboxCount(goals)).toBe(2);
  });

  it('returns empty array when no inbox goals', () => {
    expect(inboxGoals([makeGoal()])).toEqual([]);
  });
});

describe('goalTriage — inboxTabVisible (#2089 auto-hide)', () => {
  it('hides the Inbox tab when there are no captures to triage', () => {
    expect(inboxTabVisible([])).toBe(false);
    expect(
      inboxTabVisible([makeGoal({ state: 'ACTIVE' }), makeGoal({ id: 2, state: 'COMPLETED' })])
    ).toBe(false);
  });

  it('shows the Inbox tab as soon as one INBOX goal exists', () => {
    expect(inboxTabVisible([makeGoal({ state: 'INBOX' })])).toBe(true);
    expect(
      inboxTabVisible([makeGoal({ state: 'ACTIVE' }), makeGoal({ id: 2, state: 'INBOX' })])
    ).toBe(true);
  });
});

describe('goalTriage — INBOX_PRIORITY_VALUES', () => {
  it('orders P0 > P1 > P2 > P3 within the 0-99 backend range', () => {
    expect(INBOX_PRIORITY_VALUES.P0).toBe(90);
    expect(INBOX_PRIORITY_VALUES.P1).toBe(50);
    expect(INBOX_PRIORITY_VALUES.P2).toBe(10);
    expect(INBOX_PRIORITY_VALUES.P3).toBe(1);
    expect(INBOX_PRIORITY_VALUES.P0).toBeGreaterThan(INBOX_PRIORITY_VALUES.P1);
    expect(INBOX_PRIORITY_VALUES.P1).toBeGreaterThan(INBOX_PRIORITY_VALUES.P2);
    expect(INBOX_PRIORITY_VALUES.P2).toBeGreaterThan(INBOX_PRIORITY_VALUES.P3);
  });
});

describe('goalTriage — priority labels', () => {
  it('labels high internal scores with their coarse priority instead of the raw number', () => {
    expect(goalPriorityLabel(99)).toBe('P0');
    expect(goalPriorityLabel(90)).toBe('P0');
    expect(goalPriorityLabel(50)).toBe('P1');
    expect(goalPriorityLabel(10)).toBe('P2');
    expect(goalPriorityLabel(1)).toBe('P3');
  });
});


describe('goalTriage — priority selection mapping', () => {
  it('maps coarse UI selections onto canonical numeric scores', () => {
    expect(goalPriorityScore('NONE')).toBe(0);
    expect(goalPriorityScore('P0')).toBe(90);
    expect(goalPriorityScore('P1')).toBe(50);
    expect(goalPriorityScore('P2')).toBe(10);
    expect(goalPriorityScore('P3')).toBe(1);
  });

  it('derives the coarse selection from stored numeric priority', () => {
    expect(goalPrioritySelection(99)).toBe('P0');
    expect(goalPrioritySelection(50)).toBe('P1');
    expect(goalPrioritySelection(10)).toBe('P2');
    expect(goalPrioritySelection(1)).toBe('P3');
    expect(goalPrioritySelection(0)).toBe('NONE');
    expect(goalPrioritySelection(null)).toBe('NONE');
    expect(goalPrioritySelection(undefined)).toBe('NONE');
  });

  it('exposes no-priority plus P0-P3 as the editor options', () => {
    expect(GOAL_PRIORITY_OPTIONS).toEqual(['NONE', 'P0', 'P1', 'P2', 'P3']);
  });
});

describe('goalTriage — suggestedInboxPriority', () => {
  it('buckets numeric priority into P-levels', () => {
    expect(suggestedInboxPriority(95)).toBe('P0');
    expect(suggestedInboxPriority(70)).toBe('P0');
    expect(suggestedInboxPriority(50)).toBe('P1');
    expect(suggestedInboxPriority(30)).toBe('P1');
    expect(suggestedInboxPriority(10)).toBe('P2');
    expect(suggestedInboxPriority(6)).toBe('P2');
    expect(suggestedInboxPriority(5)).toBe('P3');
    expect(suggestedInboxPriority(1)).toBe('P3');
    expect(suggestedInboxPriority(0)).toBe('P3');
    expect(suggestedInboxPriority(undefined)).toBe('P3');
    expect(suggestedInboxPriority(null)).toBe('P3');
  });
});

describe('goalTriage — triagePayload', () => {
  it('builds the activation payload with mapped priority', () => {
    expect(triagePayload('MORNING', 'P0')).toEqual({
      state: 'ACTIVE',
      context: 'MORNING',
      priority: 90,
    });
    expect(triagePayload('NIGHT', 'P2')).toEqual({
      state: 'ACTIVE',
      context: 'NIGHT',
      priority: 10,
    });
    expect(triagePayload('ANY', 'P3')).toEqual({
      state: 'ACTIVE',
      context: 'ANY',
      priority: 1,
    });
  });
});
