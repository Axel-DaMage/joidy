import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { uiSidebarOpen } from './ui';

describe('ui store', () => {
	it('sidebar starts open and toggles like a plain writable', () => {
		expect(get(uiSidebarOpen)).toBe(true);
		uiSidebarOpen.set(false);
		expect(get(uiSidebarOpen)).toBe(false);
		uiSidebarOpen.set(true);
	});
});
