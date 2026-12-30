import { describe, it, expect, beforeEach } from 'vitest';
import { get } from 'svelte/store';
import { isOpen, open, close, toggle } from './commandPalette';

describe('commandPalette store', () => {
	beforeEach(() => isOpen.set(false));

	it('open/close set the flag', () => {
		open();
		expect(get(isOpen)).toBe(true);
		close();
		expect(get(isOpen)).toBe(false);
	});

	it('toggle flips the flag', () => {
		toggle();
		expect(get(isOpen)).toBe(true);
		toggle();
		expect(get(isOpen)).toBe(false);
	});
});
