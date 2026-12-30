import { describe, it, expect } from 'vitest';
import { makeStreak } from '$lib/testing/fixtures';
import {
	streakLabel,
	isStreakCompleted,
	getDaysForCompletion,
	STREAK_MILESTONES,
	isStreakMilestone
} from './streaksPage';
import { localDayKey } from '$lib/utils/date';

describe('streakLabel', () => {
	it('renders the streak count as a string', () => {
		expect(streakLabel(0)).toBe('0');
		expect(streakLabel(42)).toBe('42');
	});
});

describe('isStreakCompleted', () => {
	it('is false without a target date', () => {
		expect(isStreakCompleted(makeStreak(1, 'x', { target_date: null }))).toBe(false);
	});

	it('is true once today reaches the target date (local day keys, #1306)', () => {
		const today = localDayKey(new Date());
		expect(isStreakCompleted(makeStreak(1, 'x', { target_date: today }))).toBe(true);
		expect(isStreakCompleted(makeStreak(1, 'x', { target_date: '1999-01-01' }))).toBe(true);
		expect(isStreakCompleted(makeStreak(1, 'x', { target_date: '2999-01-01' }))).toBe(false);
	});
});

describe('getDaysForCompletion', () => {
	it('returns empty string when dates are missing', () => {
		expect(getDaysForCompletion(makeStreak(1, 'x', { target_date: null }))).toBe('');
		expect(
			getDaysForCompletion(makeStreak(1, 'x', { target_date: '2026-02-01', start_date: null }))
		).toBe('');
	});

	it('computes current/total day counts inclusively', () => {
		const s = makeStreak(1, 'x', {
			start_date: '2026-01-01',
			target_date: '2026-01-08',
			current_streak: 3
		});
		expect(getDaysForCompletion(s)).toBe('3/8');
	});
});

describe('isStreakMilestone', () => {
	it('matches only the configured milestones', () => {
		expect(STREAK_MILESTONES).toEqual([7, 30, 100, 365]);
		expect(isStreakMilestone(makeStreak(1, 'x', { current_streak: 7 }))).toBe(true);
		expect(isStreakMilestone(makeStreak(1, 'x', { current_streak: 8 }))).toBe(false);
		expect(isStreakMilestone(makeStreak(1, 'x', { current_streak: 365 }))).toBe(true);
	});
});
