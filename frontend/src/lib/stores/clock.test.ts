import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

// clock.ts reads the 12/24h pref and locale stores; the settings module pulls
// in the api client, so the minimal surface is stubbed here. vi.hoisted runs
// before svelte/store is importable, so the mock implements the store
// contract by hand.
const { use24HourClockMock } = vi.hoisted(() => {
	let value = true;
	const subs = new Set<(_v: boolean) => void>();
	const store = {
		subscribe(fn: (_v: boolean) => void) {
			fn(value);
			subs.add(fn);
			return () => subs.delete(fn);
		},
		set(v: boolean) {
			value = v;
			for (const f of subs) f(value);
		},
		update(fn: (_v: boolean) => boolean) {
			store.set(fn(value));
		}
	};
	return { use24HourClockMock: store };
});
vi.mock('$lib/stores/settings', () => ({ use24HourClock: use24HourClockMock }));

import { now, currentTime, currentDate } from './clock';
import { locale } from './locale';

describe('clock store', () => {
	beforeEach(() => {
		vi.useFakeTimers();
		locale.set('es-CL');
		use24HourClockMock.set(true);
	});

	afterEach(() => {
		vi.useRealTimers();
	});

	it('now ticks once per second while subscribed', () => {
		const seen: number[] = [];
		const unsub = now.subscribe((d) => seen.push(d.getTime()));
		vi.advanceTimersByTime(3000);
		expect(seen.length).toBeGreaterThanOrEqual(4); // initial + ~3 ticks
		unsub();
	});

	it('the interval stops when the last subscriber leaves', () => {
		const seen: number[] = [];
		const unsub = now.subscribe((d) => seen.push(d.getTime()));
		unsub();
		const count = seen.length;
		vi.advanceTimersByTime(5000);
		expect(seen.length).toBe(count);
	});

	it('currentTime/currentDate produce localized strings', () => {
		expect(typeof get(currentTime)).toBe('string');
		expect(get(currentTime).length).toBeGreaterThan(0);
		expect(typeof get(currentDate)).toBe('string');
		expect(get(currentDate).length).toBeGreaterThan(0);
	});

	it('12h vs 24h mode changes the formatted output', () => {
		use24HourClockMock.set(true);
		const h24 = get(currentTime);
		use24HourClockMock.set(false);
		const h12 = get(currentTime);
		expect(h24).not.toBe(h12);
	});
});
