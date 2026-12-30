import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { routeCache } from './routeCache';

const CACHE_KEY = 'joidy_route_cache';

describe('routeCache', () => {
	beforeEach(() => {
		localStorage.clear();
		routeCache.invalidate();
	});

	it('set/get round-trips data per route', () => {
		routeCache.set('/goals', { items: [1] });
		expect(routeCache.get('/goals')).toEqual({ items: [1] });
		expect(routeCache.get('/other')).toBeNull();
	});

	it('set persists to localStorage', () => {
		routeCache.set('/a', 1);
		const raw = JSON.parse(localStorage.getItem(CACHE_KEY)!);
		expect(raw['/a'].data).toBe(1);
	});

	it('expired entries read as null (>5 min TTL)', () => {
		localStorage.setItem(
			CACHE_KEY,
			JSON.stringify({ '/old': { data: 1, ts: Date.now() - 6 * 60 * 1000 } })
		);
		routeCache.load();
		expect(routeCache.get('/old')).toBeNull();
	});

	it('load() drops malformed localStorage payloads', () => {
		localStorage.setItem(CACHE_KEY, 'not json');
		expect(routeCache.load()).toEqual({});
	});

	it('invalidate(route) removes only that entry; invalidate() clears all', () => {
		routeCache.set('/a', 1);
		routeCache.set('/b', 2);
		routeCache.invalidate('/a');
		expect(routeCache.get('/a')).toBeNull();
		expect(routeCache.get('/b')).toBe(2);
		routeCache.invalidate();
		expect(routeCache.get('/b')).toBeNull();
	});

	it('getOrFetch caches the fetcher result', async () => {
		const fetcher = vi.fn(async () => 'fresh');
		await expect(routeCache.getOrFetch('/x', fetcher)).resolves.toBe('fresh');
		expect(fetcher).toHaveBeenCalledTimes(1);
		await expect(routeCache.getOrFetch('/x', fetcher)).resolves.toBe('fresh');
		// Second call hit the cache — the background revalidate may fire once more.
		expect(routeCache.get('/x')).toBe('fresh');
	});

	it('prefetch only fetches routes that miss the cache', async () => {
		routeCache.set('/cached', 'v');
		const fetchA = vi.fn(async () => 'a');
		const fetchB = vi.fn(async () => 'b');
		routeCache.prefetch(['/cached', '/new'], { '/cached': fetchA, '/new': fetchB });
		expect(fetchA).not.toHaveBeenCalled();
		expect(fetchB).toHaveBeenCalledTimes(1);
		await vi.waitFor(() => expect(routeCache.get('/new')).toBe('b'));
	});

	it('session reset clears the cache (#1305)', () => {
		routeCache.set('/a', 1);
		window.dispatchEvent(new Event('joidy:session-reset'));
		expect(routeCache.get('/a')).toBeNull();
	});
});
