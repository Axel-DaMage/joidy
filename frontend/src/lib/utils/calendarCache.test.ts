import { describe, it, expect, beforeEach } from 'vitest';
import type { CalendarDayMetrics } from '$lib/api';
import {
	calendarRangeKey,
	loadCalendarCache,
	saveCalendarCache
} from './calendarCache';

const CACHE_KEY = 'joidy_calendar_cache_v1';

function metrics(date: string): CalendarDayMetrics {
	return {
		date,
		xp: 0,
		xp_events: 0,
		pomodoros: 0,
		focus_minutes: 0,
		notes: 0,
		goals_completed: 0,
		mood_score: null,
		streak_day: false
	};
}

function entry(rangeKey: string) {
	return {
		rangeKey,
		events: [],
		tasks: [],
		status: null,
		dayMetrics: [metrics('2026-01-01')]
	};
}

describe('calendarCache', () => {
	beforeEach(() => localStorage.clear());

	it('builds the range key as start:end', () => {
		expect(calendarRangeKey('2026-01-01', '2026-01-31')).toBe('2026-01-01:2026-01-31');
	});

	it('returns null for a missing or malformed entry', () => {
		expect(loadCalendarCache('x:y')).toBeNull();
		localStorage.setItem(CACHE_KEY, 'not json');
		expect(loadCalendarCache('x:y')).toBeNull();
		localStorage.setItem(CACHE_KEY, JSON.stringify({ 'x:y': { events: null, tasks: [] } }));
		expect(loadCalendarCache('x:y')).toBeNull();
	});

	it('round-trips a saved entry with a timestamp', () => {
		saveCalendarCache(entry('a:b'), 1234);
		const loaded = loadCalendarCache('a:b');
		expect(loaded?.ts).toBe(1234);
		expect(loaded?.dayMetrics).toHaveLength(1);
	});

	it('LRU-evicts the oldest entries beyond MAX_CACHE_ENTRIES (6)', () => {
		for (let i = 0; i < 7; i++) {
			saveCalendarCache(entry(`r${i}:x`), 1000 + i);
		}
		expect(loadCalendarCache('r0:x')).toBeNull(); // oldest evicted
		expect(loadCalendarCache('r6:x')).not.toBeNull();
		const raw = JSON.parse(localStorage.getItem(CACHE_KEY)!);
		expect(Object.keys(raw)).toHaveLength(6);
	});

	it('caps oversized slices (events > 1000)', () => {
		const big = {
			...entry('a:b'),
			events: Array.from({ length: 1100 }, (_, i) => ({ google_id: String(i) }))
		};
		// eslint-disable-next-line @typescript-eslint/no-explicit-any
		saveCalendarCache(big as any);
		expect(loadCalendarCache('a:b')?.events).toHaveLength(1000);
	});
});
