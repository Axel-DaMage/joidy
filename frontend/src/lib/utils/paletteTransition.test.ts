import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import {
	supportsPaletteTransitions,
	registerPaletteProperties,
	applyPaletteTokens,
	persistPaletteSnapshot
} from './paletteTransition';

describe('supportsPaletteTransitions', () => {
	it('reflects CSS.registerProperty availability in the engine', () => {
		const expected =
			typeof CSS !== 'undefined' && typeof CSS.registerProperty === 'function';
		expect(supportsPaletteTransitions()).toBe(expected);
	});
});

describe('registerPaletteProperties', () => {
	it('is a safe no-op when the engine lacks registered properties', () => {
		expect(() => registerPaletteProperties(['--bg', '--surface'])).not.toThrow();
	});
});

describe('applyPaletteTokens', () => {
	beforeEach(() => {
		document.documentElement.removeAttribute('style');
	});

	it('writes the token map inline when animation is off', () => {
		applyPaletteTokens({ '--bg': '#112233', '--accent': '#445566' }, { animate: false });
		const style = document.documentElement.style;
		expect(style.getPropertyValue('--bg')).toBe('#112233');
		expect(style.getPropertyValue('--accent')).toBe('#445566');
	});

	it('returns a callable cancel function', () => {
		const cancel = applyPaletteTokens({ '--bg': '#000000' }, { animate: false });
		expect(typeof cancel).toBe('function');
		expect(() => cancel()).not.toThrow();
	});
});

describe('persistPaletteSnapshot', () => {
	beforeEach(() => localStorage.clear());

	it('writes the theme + token map for the anti-FOUC bootstrap', () => {
		persistPaletteSnapshot('dark', { '--bg': '#111111' });
		const snap = JSON.parse(localStorage.getItem('joidy-palette-snapshot')!);
		expect(snap.theme).toBe('dark');
		expect(snap.tokens['--bg']).toBe('#111111');
	});
});
