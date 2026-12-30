import { describe, it, expect } from 'vitest';
import {
	GOAL_COLOR_PRESETS,
	GOALS_SPECIFIC_COLOR_PRESETS,
	DEFAULT_GOAL_COLOR,
	TEMPORALITY_COLORS
} from './goalColors';

const HEX = /^#[0-9a-f]{6}$/;

describe('goal color presets', () => {
	it('every preset has a valid hex and i18n key', () => {
		expect(GOAL_COLOR_PRESETS.length).toBeGreaterThanOrEqual(8);
		for (const p of GOAL_COLOR_PRESETS) {
			expect(p.hex).toMatch(HEX);
			expect(p.nameKey).toMatch(/^colorNames\./);
		}
	});

	it('hex values are unique', () => {
		const hexes = GOAL_COLOR_PRESETS.map((p) => p.hex);
		expect(new Set(hexes).size).toBe(hexes.length);
	});

	it('the specific subset is a strict prefix of the full list', () => {
		expect(GOALS_SPECIFIC_COLOR_PRESETS).toEqual(GOAL_COLOR_PRESETS.slice(0, 8));
	});

	it('the default color is a valid hex', () => {
		expect(DEFAULT_GOAL_COLOR).toMatch(HEX);
	});
});

describe('temporality colors', () => {
	it('covers all five temporalities with valid hex', () => {
		for (const key of ['DAILY', 'WEEKLY', 'MONTHLY', 'ANNUAL', 'ONEOFF']) {
			expect(TEMPORALITY_COLORS[key]).toMatch(HEX);
		}
	});
});
