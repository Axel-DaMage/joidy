import { describe, it, expect } from 'vitest';
import type { GraphNode } from '$lib/api';
import {
	COLORS,
	COLOR_PRESETS,
	getNodeType,
	getNodeLabel,
	hexToRgba,
	lightenColor,
	matchesQuery
} from './graphUtils';

function node(partial: Partial<GraphNode> & Pick<GraphNode, 'type'>): GraphNode {
	return { id: 1, group: partial.type, ...partial };
}

describe('getNodeType / getNodeLabel', () => {
	it('returns the node type', () => {
		expect(getNodeType(node({ type: 'tag' }))).toBe('tag');
	});

	it('uses title for notes and name for tags', () => {
		expect(getNodeLabel(node({ type: 'note', title: 'My note' }))).toBe('My note');
		expect(getNodeLabel(node({ type: 'tag', name: 'work', title: 'fallback' }))).toBe('work');
	});

	it('falls back to empty string / title when fields are missing', () => {
		expect(getNodeLabel(node({ type: 'note' }))).toBe('');
		expect(getNodeLabel(node({ type: 'unresolved', title: 'Ghost' }))).toBe('Ghost');
	});
});

describe('hexToRgba', () => {
	it('converts hex to an rgba() string', () => {
		expect(hexToRgba('#ff0000', 0.5)).toBe('rgba(255, 0, 0, 0.5)');
		expect(hexToRgba('10b981', 1)).toBe('rgba(16, 185, 129, 1)');
	});
});

describe('lightenColor', () => {
	it('lightens towards white', () => {
		expect(lightenColor('#000000', 0)).toBe('#000000');
		expect(lightenColor('#000000', 1)).toBe('#ffffff');
		expect(lightenColor('#ff0000', 0.5)).toBe('#ff7f7f');
	});

	it('clamps at 255 instead of overflowing', () => {
		expect(lightenColor('#ffffff', 0.9)).toBe('#ffffff');
	});
});

describe('matchesQuery', () => {
	const note = () =>
		node({ type: 'note', title: 'Daily journal', path: 'Diario/2026-01-01.md', tags: ['Work'] });
	const tag = () => node({ type: 'tag', name: 'work' });

	it('rejects empty queries', () => {
		expect(matchesQuery(note(), '   ')).toBe(false);
	});

	it('tag: matches tag names and note tags (with or without #)', () => {
		expect(matchesQuery(tag(), 'tag:work')).toBe(true);
		expect(matchesQuery(tag(), 'tag:#work')).toBe(true);
		expect(matchesQuery(note(), 'tag:work')).toBe(true);
		expect(matchesQuery(tag(), 'tag:other')).toBe(false);
	});

	it('path: matches substring of a note path only', () => {
		expect(matchesQuery(note(), 'path:diario')).toBe(true);
		expect(matchesQuery(tag(), 'path:diario')).toBe(false);
	});

	it('file:/title: matches the node label', () => {
		expect(matchesQuery(note(), 'file:journal')).toBe(true);
		expect(matchesQuery(note(), 'title:journal')).toBe(true);
		expect(matchesQuery(note(), 'file:report')).toBe(false);
	});

	it('default query matches label or tag substring', () => {
		expect(matchesQuery(note(), 'daily')).toBe(true);
		expect(matchesQuery(note(), 'work')).toBe(true); // via tags
		expect(matchesQuery(note(), 'zzz')).toBe(false);
	});
});

describe('color constants', () => {
	it('ships the documented per-type colors and presets', () => {
		expect(COLORS.tag).toBe('#1d9c73');
		expect(COLORS.note).toBe('#8a8a8a');
		expect(COLOR_PRESETS.length).toBeGreaterThanOrEqual(6);
		for (const hex of COLOR_PRESETS) expect(hex).toMatch(/^#[0-9a-f]{6}$/);
	});
});
