import { describe, it, expect } from 'vitest';
import {
	COMMANDS,
	DEFAULT_BINDINGS,
	eventToChord,
	normalizeChord,
	resolveBindings,
	commandForChord,
	scopesCoactive,
	detectCollisions,
	collisionsByCommand,
	formatChord,
	isBareChord,
	type VimScope,
} from './keybindings';

function key(opts: {
	key: string;
	ctrl?: boolean;
	meta?: boolean;
	shift?: boolean;
	alt?: boolean;
}) {
	return {
		key: opts.key,
		ctrlKey: opts.ctrl ?? false,
		metaKey: opts.meta ?? false,
		shiftKey: opts.shift ?? false,
		altKey: opts.alt ?? false,
	};
}

describe('command registry', () => {
	it('declares unique ids and canonical chords', () => {
		const ids = new Set(COMMANDS.map((c) => c.id));
		expect(ids.size).toBe(COMMANDS.length);
		for (const cmd of COMMANDS) {
			for (const chord of cmd.defaults) {
				expect(normalizeChord(chord), `${cmd.id}: ${chord}`).toBe(chord);
			}
		}
	});

	it('keeps the pre-#2558 hardcoded defaults identical', () => {
		const d = (id: string) => DEFAULT_BINDINGS.byCommand[id];
		expect(d('editor.save')).toEqual(['Mod+S']);
		expect(d('editor.togglePreview')).toEqual(['Mod+P']);
		expect(d('editor.toggleWysiwyg')).toEqual(['Mod+Shift+V']);
		expect(d('editor.undo')).toEqual(['Mod+Z']);
		expect(d('editor.redo')).toEqual(['Mod+Shift+Z', 'Mod+Y']);
		expect(d('editor.exitZen')).toEqual(['Escape']);
		expect(d('editor.prevNote')).toEqual(['Alt+ArrowLeft']);
		expect(d('editor.nextNote')).toEqual(['Alt+ArrowRight']);
		expect(d('app.commandPalette')).toEqual(['Mod+K']);
	});
});

describe('eventToChord', () => {
	it('normalizes ctrl/meta to Mod', () => {
		expect(eventToChord(key({ key: 's', ctrl: true }))).toBe('Mod+S');
		expect(eventToChord(key({ key: 's', meta: true }))).toBe('Mod+S');
	});

	it('keeps modifiers in canonical order', () => {
		expect(eventToChord(key({ key: 'v', ctrl: true, shift: true }))).toBe(
			'Mod+Shift+V'
		);
		expect(eventToChord(key({ key: 'x', alt: true, ctrl: true, shift: true }))).toBe(
			'Mod+Shift+Alt+X'
		);
	});

	it('uppercases letter keys and maps space', () => {
		expect(eventToChord(key({ key: 'k', ctrl: true }))).toBe('Mod+K');
		expect(eventToChord(key({ key: ' ', ctrl: true }))).toBe('Mod+Space');
	});

	it('returns null for modifier-only presses', () => {
		expect(eventToChord(key({ key: 'Control', ctrl: true }))).toBeNull();
		expect(eventToChord(key({ key: 'Shift', shift: true }))).toBeNull();
		expect(eventToChord(key({ key: 'Meta', meta: true }))).toBeNull();
		expect(eventToChord(key({ key: 'Alt', alt: true }))).toBeNull();
	});

	it('passes named keys through', () => {
		expect(eventToChord(key({ key: 'Escape' }))).toBe('Escape');
		expect(eventToChord(key({ key: 'ArrowLeft', alt: true }))).toBe('Alt+ArrowLeft');
		expect(eventToChord(key({ key: 'F5' }))).toBe('F5');
	});
});

describe('isBareChord', () => {
        it('detects modifier-less chords', () => {
                expect(isBareChord('D')).toBe(true);
                expect(isBareChord('Escape')).toBe(true);
                expect(isBareChord('F5')).toBe(true);
                expect(isBareChord('Mod+S')).toBe(false);
                expect(isBareChord('Alt+ArrowLeft')).toBe(false);
                expect(isBareChord('not+a+valid+chord')).toBe(false);
        });
});

describe('normalizeChord', () => {
	it('round-trips canonical chords', () => {
		for (const chord of ['Mod+S', 'Mod+Shift+V', 'Alt+ArrowLeft', 'Escape', 'Mod+Space']) {
			expect(normalizeChord(chord)).toBe(chord);
		}
	});

	it('accepts ctrl/cmd/option aliases and reorders modifiers', () => {
		expect(normalizeChord('Ctrl+S')).toBe('Mod+S');
		expect(normalizeChord('Cmd+K')).toBe('Mod+K');
		expect(normalizeChord('shift+ctrl+v')).toBe('Mod+Shift+V');
		expect(normalizeChord('alt+mod+x')).toBe('Mod+Alt+X');
		expect(normalizeChord('Option+ArrowRight')).toBe('Alt+ArrowRight');
	});

	it('rejects malformed input', () => {
		expect(normalizeChord('')).toBeNull();
		expect(normalizeChord('Ctrl+')).toBeNull();
		expect(normalizeChord('Ctrl')).toBeNull();
		expect(normalizeChord('a+b')).toBeNull();
		expect(normalizeChord(42 as unknown as string)).toBeNull();
	});
});

describe('resolveBindings', () => {
	it('returns defaults with no overrides', () => {
		const r = resolveBindings(undefined, undefined);
		expect(r.byCommand['editor.save']).toEqual(['Mod+S']);
		expect(r.vim['vim-normal']).toEqual({});
	});

	it('replaces the default chord list with the override', () => {
		const r = resolveBindings({ 'editor.redo': ['Mod+R'] }, undefined);
		expect(r.byCommand['editor.redo']).toEqual(['Mod+R']);
		expect(r.byCommand['editor.undo']).toEqual(['Mod+Z']);
	});

	it('[] explicitly unbinds a command', () => {
		const r = resolveBindings({ 'editor.save': [] }, undefined);
		expect(r.byCommand['editor.save']).toEqual([]);
	});

	it('drops unknown commands and malformed chords, dedupes', () => {
		const r = resolveBindings(
			{
				'no.such.command': ['Mod+S'],
				'editor.save': ['Ctrl+Alt+Q', 'Ctrl+', '++', 7 as unknown as string, 'Mod+Alt+Q'],
			},
			undefined
		);
		expect(r.byCommand['no.such.command']).toBeUndefined();
		expect(r.byCommand['editor.save']).toEqual(['Mod+Alt+Q']);
	});

	it('resolves additive vim-scope bindings per mode', () => {
		const r = resolveBindings(undefined, {
			'vim-normal': { 'editor.nextNote': 'Mod+J', 'bogus.command': 'Mod+X' },
			'vim-insert': { 'editor.save': 'Mod+Alt+S' },
		});
		expect(r.vim['vim-normal']).toEqual({ 'editor.nextNote': 'Mod+J' });
		expect(r.vim['vim-insert']).toEqual({ 'editor.save': 'Mod+Alt+S' });
		// Vim extras never touch the primary scope.
		expect(r.byCommand['editor.nextNote']).toEqual(['Alt+ArrowRight']);
	});
});

describe('commandForChord', () => {
	it('finds commands inside the requested scopes only', () => {
		expect(commandForChord(DEFAULT_BINDINGS, ['global'], 'Mod+K')).toBe('app.commandPalette');
		expect(commandForChord(DEFAULT_BINDINGS, ['editor'], 'Mod+K')).toBeNull();
		expect(commandForChord(DEFAULT_BINDINGS, ['global'], 'Mod+S')).toBeNull();
	});

	it('prefers the vim scope over the editor scope (most-specific first)', () => {
		const r = resolveBindings(
			{ 'editor.nextNote': ['Mod+J'] },
			{ 'vim-normal': { 'editor.save': 'Mod+J' } }
		);
		expect(commandForChord(r, ['vim-normal', 'editor'], 'Mod+J')).toBe('editor.save');
		expect(commandForChord(r, ['vim-insert', 'editor'], 'Mod+J')).toBe('editor.nextNote');
		expect(commandForChord(r, ['editor'], 'Mod+J')).toBe('editor.nextNote');
	});
});

describe('scopesCoactive', () => {
	it('same scope always coactivates', () => {
		expect(scopesCoactive('editor', 'editor')).toBe(true);
	});

	it('global collides with every scope', () => {
		for (const s of ['global', 'editor', 'vim-normal', 'vim-insert'] as const) {
			expect(scopesCoactive('global', s)).toBe(true);
			expect(scopesCoactive(s, 'global')).toBe(true);
		}
	});

	it('editor coactivates with vim modes; vim modes exclude each other', () => {
		expect(scopesCoactive('editor', 'vim-normal')).toBe(true);
		expect(scopesCoactive('vim-insert', 'editor')).toBe(true);
		expect(scopesCoactive('vim-normal', 'vim-insert')).toBe(false);
	});
});

describe('detectCollisions', () => {
	const bound = (id: string, chords: string[], vim?: Partial<Record<VimScope, Record<string, string>>>) =>
		resolveBindings({ [id]: chords }, vim);

	it('flags two commands on one chord in the same scope', () => {
		const r = resolveBindings({ 'editor.save': ['Mod+P'] }, undefined);
		const hits = detectCollisions(r);
		const hit = hits.find((c) => c.chord === 'Mod+P');
		expect(hit?.entries.map((e) => e.commandId).sort()).toEqual([
			'editor.save',
			'editor.togglePreview',
		]);
	});

	it('flags global vs editor overlaps (scopes co-activate)', () => {
		const r = resolveBindings({ 'editor.save': ['Mod+K'] }, undefined);
		const hit = detectCollisions(r).find((c) => c.chord === 'Mod+K');
		expect(hit?.entries.map((e) => e.commandId).sort()).toEqual([
			'app.commandPalette',
			'editor.save',
		]);
	});

	it('flags a vim-scoped binding against the editor scope', () => {
		const r = bound('editor.save', ['Mod+S'], {
			'vim-normal': { 'editor.undo': 'Mod+S' },
		});
		const hit = detectCollisions(r).find((c) => c.chord === 'Mod+S');
		expect(hit).toBeDefined();
	});

	it('does not flag a chord split across mutually exclusive vim modes', () => {
		const r = resolveBindings(undefined, {
			'vim-normal': { 'editor.save': 'Mod+J' },
			'vim-insert': { 'editor.undo': 'Mod+J' },
		});
		expect(detectCollisions(r).find((c) => c.chord === 'Mod+J')).toBeUndefined();
	});

	it('bridges exclusive vim modes when a shared scope also binds the chord', () => {
		const r = resolveBindings(
			{ 'editor.save': ['Mod+J'] },
			{
				'vim-normal': { 'editor.undo': 'Mod+J' },
				'vim-insert': { 'editor.redo': 'Mod+J' },
			}
		);
		const hit = detectCollisions(r).find((c) => c.chord === 'Mod+J');
		expect(hit).toBeDefined();
		// Every entry is reported — each coactivates with at least one other.
		expect(hit?.entries.length).toBe(3);
	});

	it('produces a clean map for the factory defaults', () => {
		expect(detectCollisions(DEFAULT_BINDINGS)).toEqual([]);
	});
});

describe('collisionsByCommand', () => {
	it('maps commands to their conflicting counterparts', () => {
		const r = resolveBindings({ 'editor.save': ['Mod+P'] }, undefined);
		const map = collisionsByCommand(r);
		expect(map.get('editor.save')?.[0].commandIds).toEqual(['editor.togglePreview']);
		expect(map.get('editor.togglePreview')?.[0].commandIds).toEqual(['editor.save']);
	});
});

describe('formatChord', () => {
	it('renders Mod as Ctrl off macOS', () => {
		expect(formatChord('Mod+Shift+V', false)).toBe('Ctrl+Shift+V');
		expect(formatChord('Alt+ArrowLeft', false)).toBe('Alt+ArrowLeft');
		expect(formatChord('Escape', false)).toBe('Escape');
	});

	it('renders symbols on macOS', () => {
		expect(formatChord('Mod+Shift+V', true)).toBe('⌘⇧V');
		expect(formatChord('Mod+Alt+K', true)).toBe('⌘⌥K');
	});
});
