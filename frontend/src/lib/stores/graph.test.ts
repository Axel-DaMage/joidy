import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
	apiMock: { tags: { graph: vi.fn() } }
}));
vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/utils/logger', () => ({
	logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() }
}));

import { logger } from '$lib/utils/logger';
import { graphData, graphLoading, selectedTag, loadGraph } from './graph';

describe('graph store', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		graphData.set({ nodes: [], edges: [] });
		selectedTag.set(null);
	});

	it('loadGraph publishes the fetched graph and toggles loading', async () => {
		const data = { nodes: [{ id: 1, type: 'note' as const, group: 'note' }], edges: [] };
		apiMock.tags.graph.mockResolvedValue(data);
		await loadGraph();
		expect(get(graphData)).toEqual(data);
		expect(get(graphLoading)).toBe(false);
	});

	it('loadGraph logs failures and always clears loading', async () => {
		apiMock.tags.graph.mockRejectedValue(new Error('down'));
		await loadGraph();
		expect(logger.error).toHaveBeenCalled();
		expect(get(graphLoading)).toBe(false);
		expect(get(graphData)).toEqual({ nodes: [], edges: [] });
	});

	it('session reset drops graph state (#1325)', () => {
		graphData.set({ nodes: [{ id: 1, type: 'note', group: 'note' }], edges: [] });
		selectedTag.set(7);
		window.dispatchEvent(new Event('joidy:session-reset'));
		expect(get(graphData)).toEqual({ nodes: [], edges: [] });
		expect(get(selectedTag)).toBeNull();
	});
});
