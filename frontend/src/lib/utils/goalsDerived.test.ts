import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));
vi.mock('$lib/api', () => ({ api: {} }));
vi.mock('$lib/utils/logger', () => ({
	logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() }
}));

import { makeGoal } from '$lib/testing/fixtures';
import {
	VALID_TABS,
	VALID_EDITOR_FILTERS,
	VALID_POOL_FILTERS,
	ISO_DAY,
	temporalityLabels,
	stateLabels,
	formatFailConfig,
	isListGoal,
	deduplicateGoals,
	getGoalStatusOnDate,
	isAssignedOnDate,
	getGoalColor,
	buildEditorRailStats,
	buildUpcomingWeek,
	restoreGoalsViewPrefs
} from './goalsDerived';

describe('constants', () => {
	it('documents the tab/filter enums', () => {
		expect(VALID_TABS).toEqual(['editor', 'inbox', 'planning', 'history']);
		expect(VALID_EDITOR_FILTERS).toContain('PINNED');
		expect(VALID_POOL_FILTERS).toContain('recent');
		expect(ISO_DAY.test('2026-01-01')).toBe(true);
		expect(ISO_DAY.test('01/01/2026')).toBe(false);
	});
});

describe('label helpers', () => {
	const t = (id: string) => `<${id}>`;

	it('temporalityLabels maps all five temporalities', () => {
		const labels = temporalityLabels(t);
		expect(labels.ONEOFF).toBe('<goalsPage.temporalityOpenEnded>');
		expect(labels.DAILY).toBe('<goalsPage.temporality.DAILY>');
		expect(Object.keys(labels)).toHaveLength(5);
	});

	it('stateLabels maps all six states', () => {
		const labels = stateLabels(t);
		expect(Object.keys(labels)).toHaveLength(6);
		expect(labels.ACTIVE).toBe('<goalsPage.states.ACTIVE>');
	});

	it('formatFailConfig translates known configs, passes others through', () => {
		expect(formatFailConfig('STATIC', t)).toBe('<goalsPage.static>');
		expect(formatFailConfig('ROLLOVER', t)).toBe('<goalsPage.rollover>');
		expect(formatFailConfig('SNOWBALL', t)).toBe('<goalsPage.snowball>');
		expect(formatFailConfig('OTHER', t)).toBe('OTHER');
	});
});

describe('isListGoal', () => {
	it('excludes inbox and cancelled goals from managed lists (#1200)', () => {
		expect(isListGoal(makeGoal(1, 'a', { state: 'ACTIVE' }))).toBe(true);
		expect(isListGoal(makeGoal(2, 'b', { state: 'INBOX' }))).toBe(false);
		expect(isListGoal(makeGoal(3, 'c', { state: 'CANCELLED' }))).toBe(false);
	});
});

describe('deduplicateGoals', () => {
	it('keeps the first occurrence of each id', () => {
		const out = deduplicateGoals([makeGoal(1, 'a'), makeGoal(1, 'dup'), makeGoal(2, 'b')]);
		expect(out.map((g) => g.title)).toEqual(['a', 'b']);
	});
});

describe('getGoalStatusOnDate', () => {
	it('COMPLETED when the normalized completion date matches', () => {
		const g = makeGoal(1, 'a', {
			temporality: 'DAILY',
			completed_at: '2026-01-05T10:00:00'
		});
		expect(getGoalStatusOnDate(g, '2026-01-05')).toBe('COMPLETED');
		expect(getGoalStatusOnDate(g, '2026-01-06')).toBe('PENDING');
	});

	it('FAILED goals report FAILED on their update date', () => {
		const g = makeGoal(1, 'a', {
			temporality: 'DAILY',
			state: 'FAILED',
			updated_at: '2026-01-05T10:00:00'
		});
		expect(getGoalStatusOnDate(g, '2026-01-05')).toBe('FAILED');
	});

	it('WEEKLY goals normalize to their Monday', () => {
		const g = makeGoal(1, 'a', {
			temporality: 'WEEKLY',
			completed_at: '2026-01-07T10:00:00' // Wednesday
		});
		// The whole week of 2026-01-05 (Mon) → normalized key matches.
		expect(getGoalStatusOnDate(g, '2026-01-08')).toBe('COMPLETED');
	});
});

describe('isAssignedOnDate', () => {
	it('matches normalized assignment keys per temporality', () => {
		const g = makeGoal(1, 'a', { temporality: 'MONTHLY' });
		const assignments = { '2026-01-01': [1] };
		expect(isAssignedOnDate([g], assignments, 1, '2026-01-15')).toBe(true);
		expect(isAssignedOnDate([g], assignments, 1, '2026-02-15')).toBe(false);
		expect(isAssignedOnDate([g], assignments, 99, '2026-01-15')).toBe(false);
	});
});

describe('getGoalColor', () => {
	it('semantic states win over custom colors (#1506)', () => {
		expect(getGoalColor(makeGoal(1, 'a', { state: 'COMPLETED', color: '#123456' }))).toBe(
			'var(--target)'
		);
		expect(getGoalColor(makeGoal(1, 'a', { is_completed: true, color: '#123456' }))).toBe(
			'var(--target)'
		);
		expect(getGoalColor(makeGoal(1, 'a', { state: 'FAILED' }))).toBe('var(--error)');
		expect(getGoalColor(makeGoal(1, 'a', { state: 'CANCELLED' }))).toBe('var(--error)');
	});

	it('custom color wins when no semantic state applies', () => {
		expect(
			getGoalColor(makeGoal(1, 'a', { state: 'INBOX', color: '#123456' }))
		).toBe('#123456');
	});

	it('falls back to state/temporality palette', () => {
		expect(getGoalColor(makeGoal(1, 'a', { state: 'ACTIVE', color: '' }))).toBe('var(--today)');
		expect(getGoalColor(makeGoal(1, 'a', { state: 'PAUSED', color: '' }))).toBe('var(--error)');
		expect(
			getGoalColor(makeGoal(1, 'a', { state: 'INBOX', temporality: 'WEEKLY', color: '' }))
		).toBe('#22d3d3');
	});
});

describe('buildEditorRailStats', () => {
	it('counts managed goals and today assignments', () => {
		const goals = [
			makeGoal(1, 'active', { state: 'ACTIVE' }),
			makeGoal(2, 'done', { state: 'COMPLETED', completed_at: '2026-01-05T09:00:00' }),
			makeGoal(3, 'paused', { state: 'PAUSED' }),
			makeGoal(4, 'inbox', { state: 'INBOX' }),
			makeGoal(5, 'cancelled', { state: 'CANCELLED' })
		];
		const assignments = { '2026-01-05': [1, 2] };
		const stats = buildEditorRailStats(goals, assignments, '2026-01-05');
		expect(stats).toEqual({
			active: 1,
			completed: 1,
			paused: 1,
			todayTotal: 2,
			todayDone: 1,
			total: 3
		});
	});
});

describe('buildUpcomingWeek', () => {
	it('returns seven days of assigned entries with statuses', () => {
		const goals = [makeGoal(1, 'a', { state: 'ACTIVE' })];
		const assignments = { '2026-01-06': [1] };
		const week = buildUpcomingWeek(goals, assignments, '2026-01-05');
		expect(week).toHaveLength(7);
		expect(week[0].iso).toBe('2026-01-05');
		expect(week[0].entries).toEqual([]);
		expect(week[1].iso).toBe('2026-01-06');
		expect(week[1].entries[0].goal.id).toBe(1);
		expect(week[1].entries[0].status).toBe('PENDING');
	});
});

describe('restoreGoalsViewPrefs', () => {
	beforeEach(() => localStorage.clear());

	it('returns safe defaults with an empty store', () => {
		const prefs = restoreGoalsViewPrefs();
		expect(prefs).toEqual({
			savedTab: null,
			historyDate: null,
			poolFilter: 'recent',
			poolOpen: true,
			editorGoalId: null
		});
	});

	it('restores valid persisted values and rejects invalid ones', () => {
		localStorage.setItem('joidy.goals.poolFilter', '"completed"');
		localStorage.setItem('joidy.goals.poolOpen', 'false');
		localStorage.setItem('joidy.goals.historyDate', '"not-a-date"');
		const prefs = restoreGoalsViewPrefs();
		expect(prefs.poolFilter).toBe('completed');
		expect(prefs.poolOpen).toBe(false);
		expect(prefs.historyDate).toBeNull(); // failed ISO_DAY validation
	});
});
