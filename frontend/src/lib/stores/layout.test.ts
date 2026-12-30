import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { WIDGET_REGISTRY, dashboardLayout, type WidgetId } from './layout';

describe('widget registry', () => {
	it('every registry entry is internally consistent', () => {
		for (const [id, meta] of Object.entries(WIDGET_REGISTRY)) {
			expect(meta.id).toBe(id);
			expect(meta.labelKey).toMatch(/^widgets\.registry\./);
			expect(['left', 'right']).toContain(meta.panel);
		}
	});

	it('covers the documented widget ids', () => {
		const ids = Object.keys(WIDGET_REGISTRY);
		for (const expected of [
			'plant-carousel',
			'stats-xp',
			'time-widget',
			'weather-widget',
			'pomodoro',
			'quick-capture',
			'mood-tracker',
			'recent-notes',
			'github-issues',
			'spotify-now-playing'
		]) {
			expect(ids).toContain(expected);
		}
	});
});

describe('dashboardLayout', () => {
	it('default layout only places registered widgets, in their own panel', () => {
		const layout = get(dashboardLayout);
		for (const [panel, ids] of Object.entries(layout) as [keyof typeof layout, WidgetId[]][]) {
			for (const id of ids) {
				expect(WIDGET_REGISTRY[id], `unregistered widget ${id}`).toBeDefined();
				expect(WIDGET_REGISTRY[id].panel).toBe(panel);
			}
		}
	});
});
