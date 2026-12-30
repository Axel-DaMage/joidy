import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { captureSnapshot, getSnapshot } from './pageSnapshots';

const STORAGE_KEY = 'joidy_page_snapshots';

describe('pageSnapshots', () => {
	beforeEach(() => sessionStorage.clear());

	it('captures state and scroll positions per path', () => {
		captureSnapshot('/notes', { search: 'abc' }, [{ id: 'list', scrollTop: 42 }]);
		const snap = getSnapshot('/notes');
		expect(snap?.state).toEqual({ search: 'abc' });
		expect(snap?.scrollPositions).toEqual({ list: 42 });
	});

	it('writes through to sessionStorage (survives the beforeunload reload)', () => {
		captureSnapshot('/goals', {}, []);
		expect(JSON.parse(sessionStorage.getItem(STORAGE_KEY)!)).toHaveProperty('/goals');
	});

	it('returns null for unknown paths', () => {
		expect(getSnapshot('/nope')).toBeNull();
	});

	it('returns null for expired snapshots (>10 min TTL)', async () => {
		sessionStorage.setItem(
			STORAGE_KEY,
			JSON.stringify({
				'/old': {
					path: '/old',
					timestamp: Date.now() - 11 * 60 * 1000,
					state: {},
					scrollPositions: {}
				}
			})
		);
		// load() runs at module init — re-import so the seeded entry is read.
		// (the top-level $app/env mock still applies after resetModules)
		vi.resetModules();
		const fresh = await import('./pageSnapshots');
		expect(fresh.getSnapshot('/old')).toBeNull();
	});

	it('skips scroll entries without an id', () => {
		captureSnapshot('/x', {}, [{ id: '', scrollTop: 5 }]);
		expect(getSnapshot('/x')?.scrollPositions).toEqual({});
	});

	it('session reset drops captured state (#1325)', () => {
		captureSnapshot('/notes', { search: 'leak' }, []);
		window.dispatchEvent(new Event('joidy:session-reset'));
		expect(getSnapshot('/notes')).toBeNull();
	});
});
