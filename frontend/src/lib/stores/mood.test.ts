import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';
import type { MoodEntry, MoodStats } from '$lib/api';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
	apiMock: {
		mood: {
			today: vi.fn(),
			history: vi.fn(),
			stats: vi.fn(),
			create: vi.fn()
		}
	}
}));
vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/utils/logger', () => ({
	logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() }
}));

import { logger } from '$lib/utils/logger';
import {
	todayMood,
	moodHistory,
	moodStats,
	loadMood,
	saveMood,
	ensureMoodLoaded
} from './mood';

const entry = (id: number, score: number): MoodEntry => ({
	id,
	user_id: 1,
	score,
	note: null,
	entry_date: '2026-01-01',
	created_at: null,
	updated_at: null
});

const stats = (average: number): MoodStats => ({
	average,
	streak: 1,
	total_entries: 3,
	notes_correlation: 0.5
});

describe('mood store', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		// Reset the module-scoped `loadedOnce` latch between tests.
		window.dispatchEvent(new Event('joidy:session-reset'));
		todayMood.set(null);
		moodHistory.set([]);
		moodStats.set({ average: 0, streak: 0, total_entries: 0, notes_correlation: 0 });
	});

	it('loadMood populates today/history/stats in parallel', async () => {
		apiMock.mood.today.mockResolvedValue(entry(1, 4));
		apiMock.mood.history.mockResolvedValue([entry(1, 4)]);
		apiMock.mood.stats.mockResolvedValue(stats(3.5));
		await loadMood();
		expect(get(todayMood)?.score).toBe(4);
		expect(get(moodHistory)).toHaveLength(1);
		expect(get(moodStats).average).toBe(3.5);
	});

	it('loadMood logs and keeps state on API failure', async () => {
		apiMock.mood.today.mockRejectedValue(new Error('down'));
		await loadMood();
		expect(logger.error).toHaveBeenCalled();
		expect(get(todayMood)).toBeNull();
	});

	it('saveMood creates the entry then refreshes history and stats', async () => {
		apiMock.mood.create.mockResolvedValue(entry(2, 5));
		apiMock.mood.history.mockResolvedValue([entry(2, 5)]);
		apiMock.mood.stats.mockResolvedValue(stats(5));
		const created = await saveMood(5, 'great');
		expect(apiMock.mood.create).toHaveBeenCalledWith({ score: 5, note: 'great' });
		expect(created?.score).toBe(5);
		expect(get(todayMood)?.id).toBe(2);
		expect(get(moodStats).average).toBe(5);
	});

	it('saveMood returns null on failure', async () => {
		apiMock.mood.create.mockRejectedValue(new Error('down'));
		await expect(saveMood(1)).resolves.toBeNull();
	});

	it('ensureMoodLoaded only fetches once per session', async () => {
		apiMock.mood.today.mockResolvedValue(null);
		apiMock.mood.history.mockResolvedValue([]);
		apiMock.mood.stats.mockResolvedValue(stats(0));
		await ensureMoodLoaded();
		await ensureMoodLoaded();
		expect(apiMock.mood.today).toHaveBeenCalledTimes(1);
	});

	it('session reset clears user data (#1325)', async () => {
		apiMock.mood.today.mockResolvedValue(entry(1, 4));
		apiMock.mood.history.mockResolvedValue([entry(1, 4)]);
		apiMock.mood.stats.mockResolvedValue(stats(4));
		await loadMood();
		window.dispatchEvent(new Event('joidy:session-reset'));
		expect(get(todayMood)).toBeNull();
		expect(get(moodHistory)).toEqual([]);
		expect(get(moodStats).total_entries).toBe(0);
		// loadedOnce resets too — the next ensure re-fetches.
		await ensureMoodLoaded();
		expect(apiMock.mood.today).toHaveBeenCalledTimes(2);
	});
});
