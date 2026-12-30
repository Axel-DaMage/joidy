import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { appHeaderTabs } from './appHeader';

describe('appHeader store', () => {
	it('defaults to null (no page tabs) and accepts a tab config', () => {
		expect(get(appHeaderTabs)).toBeNull();
		appHeaderTabs.set({
			label: 'tabs',
			tabs: [],
			activeId: 'a',
			onSelect: () => {}
		});
		expect(get(appHeaderTabs)?.activeId).toBe('a');
		appHeaderTabs.set(null);
	});
});
