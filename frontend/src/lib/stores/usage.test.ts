import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
	apiMock: { analytics: { track: vi.fn(async () => {}) } }
}));
vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/utils/logger', () => ({
	logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() }
}));

async function freshModule() {
	vi.resetModules();
	return import('./usage');
}

describe('usage tracking', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		vi.useFakeTimers();
	});

	afterEach(() => {
		vi.useRealTimers();
	});

	it('trackPageView debounces per-path (800ms) but tracks distinct paths', async () => {
		const mod = await freshModule();
		mod.trackPageView('/a');
		mod.trackPageView('/a'); // debounced
		mod.trackPageView('/b');
		expect(apiMock.analytics.track).toHaveBeenCalledTimes(2);
		expect(apiMock.analytics.track).toHaveBeenNthCalledWith(1, 'page_view', { path: '/a' });
		expect(apiMock.analytics.track).toHaveBeenNthCalledWith(2, 'page_view', { path: '/b' });

		vi.advanceTimersByTime(1000);
		mod.trackPageView('/a'); // debounce window elapsed
		expect(apiMock.analytics.track).toHaveBeenCalledTimes(3);
	});

	it('trackFeatureUse debounces at 2s per feature', async () => {
		const mod = await freshModule();
		mod.trackFeatureUse('search');
		mod.trackFeatureUse('search');
		expect(apiMock.analytics.track).toHaveBeenCalledTimes(1);
		vi.advanceTimersByTime(2100);
		mod.trackFeatureUse('search');
		expect(apiMock.analytics.track).toHaveBeenCalledTimes(2);
	});

	it('session start fires once, end fires unconditionally (#563)', async () => {
		const mod = await freshModule();
		mod.trackSessionStart();
		mod.trackSessionStart();
		expect(apiMock.analytics.track).toHaveBeenCalledTimes(1);
		expect(apiMock.analytics.track).toHaveBeenCalledWith('session_start', undefined);

		mod.trackSessionEnd();
		expect(apiMock.analytics.track).toHaveBeenCalledWith('session_end', undefined);
		mod.trackSessionEnd(); // no session active — dropped
		expect(apiMock.analytics.track).toHaveBeenCalledTimes(2);
	});

	it('initUsageTracking installs listeners once and returns cleanup', async () => {
		const mod = await freshModule();
		const cleanup = mod.initUsageTracking();
		expect(typeof cleanup).toBe('function');
		expect(mod.initUsageTracking()).toBeNull(); // already initialized
		cleanup?.();
	});
});
