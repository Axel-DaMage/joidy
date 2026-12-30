import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { openShare, closeShare, currentAchievement } from './shareAchievement';

describe('shareAchievement store', () => {
	it('openShare publishes the achievement, closeShare clears it', () => {
		const achievement = { title: '7-day streak', icon: 'Flame', value: '7' };
		openShare(achievement);
		expect(get(currentAchievement)).toEqual(achievement);
		closeShare();
		expect(get(currentAchievement)).toBeNull();
	});
});
