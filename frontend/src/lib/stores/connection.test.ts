import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';
import { isOnline, wasOffline, initConnectionStore } from './connection';

function setOnLine(value: boolean) {
	vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(value);
}

describe('connection store', () => {
	beforeEach(() => {
		isOnline.set(true);
		wasOffline.set(false);
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it('init reflects navigator.onLine', () => {
		setOnLine(true);
		const stop = initConnectionStore();
		expect(get(isOnline)).toBe(true);
		stop();
	});

	it('offline event drops isOnline and latches wasOffline (#1305)', () => {
		setOnLine(true);
		const stop = initConnectionStore();
		setOnLine(false);
		window.dispatchEvent(new Event('offline'));
		expect(get(isOnline)).toBe(false);
		expect(get(wasOffline)).toBe(true);
		// Coming back online does NOT clear the latch — the consumer owns it.
		setOnLine(true);
		window.dispatchEvent(new Event('online'));
		expect(get(isOnline)).toBe(true);
		expect(get(wasOffline)).toBe(true);
		stop();
	});

	it('the returned cleanup detaches the listeners', () => {
		setOnLine(true);
		const stop = initConnectionStore();
		stop();
		setOnLine(false);
		window.dispatchEvent(new Event('offline'));
		expect(get(isOnline)).toBe(true);
	});
});
