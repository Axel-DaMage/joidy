import { describe, it, expect, vi } from 'vitest';
import { get } from 'svelte/store';

// The lazy `import('lucide-svelte')` behind loadAllLucideIconNames is a ~1,900
// module chunk — stub the namespace so the picker logic is exercised without
// paying the transform cost.
vi.mock('lucide-svelte', () => {
	const ns: Record<string, unknown> = {};
	for (let i = 0; i < 1600; i++) ns[`MockIcon${i}`] = function MockIcon() {};
	return ns;
});

import { createIconPickerStore } from './iconPicker';

describe('iconPicker store', () => {
	it('lazy-loads the full icon-name list on first use', async () => {
		const picker = createIconPickerStore();
		await vi.waitFor(() => expect(get(picker.filteredAll).length).toBeGreaterThan(1000));
	});

	it('filters case-insensitively on the search term', async () => {
		const picker = createIconPickerStore();
		await vi.waitFor(() => expect(get(picker.filteredAll).length).toBeGreaterThan(0));
		picker.searchTerm.set('icon1');
		const filtered = get(picker.filteredAll);
		expect(filtered.length).toBeGreaterThan(0);
		expect(filtered.every((n) => n.toLowerCase().includes('icon1'))).toBe(true);
	});

	it('visibleIcons caps at the limit and loadMore grows it', async () => {
		const picker = createIconPickerStore();
		await vi.waitFor(() => expect(get(picker.filteredAll).length).toBeGreaterThan(300));
		expect(get(picker.visibleIcons)).toHaveLength(150);
		picker.loadMore();
		expect(get(picker.visibleIcons)).toHaveLength(300);
	});

	it('reset clears the search term and limit', () => {
		const picker = createIconPickerStore();
		picker.searchTerm.set('x');
		picker.loadMore();
		picker.reset();
		expect(get(picker.searchTerm)).toBe('');
		expect(get(picker.visibleLimit)).toBe(150);
	});

	it('handleScroll grows the limit near the bottom only', () => {
		const picker = createIconPickerStore();
		picker.handleScroll({
			currentTarget: { scrollHeight: 1000, scrollTop: 800, clientHeight: 150 }
		} as unknown as Event);
		expect(get(picker.visibleLimit)).toBe(300);

		picker.reset();
		picker.handleScroll({
			currentTarget: { scrollHeight: 1000, scrollTop: 0, clientHeight: 150 }
		} as unknown as Event);
		expect(get(picker.visibleLimit)).toBe(150);
	});
});
