import { describe, it, expect, vi } from 'vitest';

// The full `lucide-svelte` namespace is ~1,900 Svelte modules — importing it
// for real under vitest is prohibitively slow, and the lazy-load path only
// needs a namespaced record to resolve against.
vi.mock('lucide-svelte', () => {
	const ns: Record<string, unknown> = {};
	for (let i = 0; i < 1600; i++) ns[`MockIcon${i}`] = function MockIcon() {};
	ns.Accessibility = function Accessibility() {};
	return ns;
});

import {
	canonicalLucideName,
	getLucideIcon,
	loadLucideIcon,
	loadAllLucideIconNames
} from './lucideIcons';

describe('canonicalLucideName', () => {
	it('passes PascalCase names through', () => {
		expect(canonicalLucideName('FileText')).toBe('FileText');
	});

	it('converts kebab-case to PascalCase', () => {
		expect(canonicalLucideName('file-text')).toBe('FileText');
		expect(canonicalLucideName('chevron-down')).toBe('ChevronDown');
	});

	it('returns empty input unchanged', () => {
		expect(canonicalLucideName('')).toBe('');
	});

	it('resolves legacy aliases to the renamed icon', () => {
		expect(canonicalLucideName('Loader2')).toBe('LoaderCircle');
		expect(canonicalLucideName('DownloadCloud')).toBe('CloudDownload');
	});
});

describe('getLucideIcon', () => {
	it('returns a component for curated names (both cases)', () => {
		expect(getLucideIcon('FileText')).not.toBeNull();
		expect(getLucideIcon('file-text')).not.toBeNull();
	});

	it('resolves aliases to the new component', () => {
		expect(getLucideIcon('Loader2')).toBe(getLucideIcon('LoaderCircle'));
	});

	it('returns null for empty or unknown names', () => {
		expect(getLucideIcon('')).toBeNull();
		expect(getLucideIcon('definitely-not-an-icon-xyz')).toBeNull();
	});
});

describe('loadLucideIcon', () => {
	it('short-circuits on the curated set without loading the full chunk', async () => {
		const icon = await loadLucideIcon('Search');
		expect(icon).toBe(getLucideIcon('Search'));
	});

	it('falls back to the full set and caches the hit', async () => {
		// 'Accessibility' is not in the small curated map but exists upstream.
		const icon = await loadLucideIcon('Accessibility');
		expect(icon).not.toBeNull();
		// Cached back into the sync map afterwards (#1311 anti-ping-pong).
		expect(getLucideIcon('Accessibility')).toBe(icon);
	});

	it('returns null for empty input', async () => {
		await expect(loadLucideIcon('')).resolves.toBeNull();
	});
});

describe('loadAllLucideIconNames', () => {
	it('returns the PascalCase name list', async () => {
		const names = await loadAllLucideIconNames();
		expect(names).toContain('Accessibility');
		expect(names.length).toBeGreaterThan(1000);
		for (const n of names.slice(0, 50)) expect(n).toMatch(/^[A-Z]/);
	});
});
