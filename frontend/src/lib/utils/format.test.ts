import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { displayTagName } from './format';

describe('displayTagName', () => {
	const unnamed = () => get(t)('tagChip.unnamed');

	it('returns the name verbatim for normal tags', () => {
		expect(displayTagName('work')).toBe('work');
		expect(displayTagName('proyecto-α')).toBe('proyecto-α');
	});

	it('falls back to the unnamed label for empty input', () => {
		expect(displayTagName('')).toBe(unnamed());
		expect(displayTagName(undefined)).toBe(unnamed());
		expect(displayTagName(null)).toBe(unnamed());
	});

	it('hides bare hex color codes (#260)', () => {
		expect(displayTagName('ef4444')).toBe(unnamed());
		expect(displayTagName('c8a96e')).toBe(unnamed());
	});

	it('does not hide non-hex or non-6-char names', () => {
		expect(displayTagName('abcdefg')).toBe('abcdefg'); // 7 chars
		expect(displayTagName('zzzzzz')).toBe('zzzzzz'); // not hex
		expect(displayTagName('ABC123')).toBe('ABC123'); // uppercase — regex is lowercase-only
	});
});
