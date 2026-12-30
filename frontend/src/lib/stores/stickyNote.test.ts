import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

// jsdom supplies localStorage via the vitest.setup.ts in-memory polyfill;
// `browser` is mocked true so the store's guards take the client path.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

import {
	STICKY_NOTE_STORAGE_KEY,
	clearStickyNoteDraft,
	resetStickyNote,
	setStickyNoteDraft,
	setStickyNoteOpen,
	stickyNoteDraft,
	stickyNoteOpen,
	toggleStickyNote,
} from './stickyNote';
import { SESSION_RESET_EVENT } from './session';

describe('stickyNote store (#2468)', () => {
	beforeEach(() => {
		localStorage.clear();
		resetStickyNote();
	});

	it('persists draft text to localStorage on every edit', () => {
		setStickyNoteDraft('half-typed idea');
		const raw = localStorage.getItem(STICKY_NOTE_STORAGE_KEY);
		expect(raw).not.toBeNull();
		expect(JSON.parse(raw!)).toEqual({ draft: 'half-typed idea', open: false });
	});

	it('persists open/minimized state to localStorage', () => {
		setStickyNoteOpen(true);
		expect(JSON.parse(localStorage.getItem(STICKY_NOTE_STORAGE_KEY)!)).toEqual({
			draft: '',
			open: true,
		});
	});

	it('toggles the panel open state', () => {
		expect(get(stickyNoteOpen)).toBe(false);
		toggleStickyNote();
		expect(get(stickyNoteOpen)).toBe(true);
		toggleStickyNote();
		expect(get(stickyNoteOpen)).toBe(false);
	});

	it('clearStickyNoteDraft empties the draft but keeps the open flag', () => {
		setStickyNoteDraft('to save');
		setStickyNoteOpen(true);
		clearStickyNoteDraft();
		expect(get(stickyNoteDraft)).toBe('');
		expect(get(stickyNoteOpen)).toBe(true);
		expect(JSON.parse(localStorage.getItem(STICKY_NOTE_STORAGE_KEY)!).draft).toBe('');
	});

	it('hydrates draft + open state from localStorage at module load', async () => {
		localStorage.setItem(
			STICKY_NOTE_STORAGE_KEY,
			JSON.stringify({ draft: 'restored', open: true })
		);
		vi.resetModules();
		const mod = await import('./stickyNote');
		expect(get(mod.stickyNoteDraft)).toBe('restored');
		expect(get(mod.stickyNoteOpen)).toBe(true);
	});

	it('ignores malformed persisted payloads', async () => {
		localStorage.setItem(STICKY_NOTE_STORAGE_KEY, '{not json');
		vi.resetModules();
		const mod = await import('./stickyNote');
		expect(get(mod.stickyNoteDraft)).toBe('');
		expect(get(mod.stickyNoteOpen)).toBe(false);
	});

	it('clears draft and closes the panel on session reset', () => {
		setStickyNoteDraft('private draft');
		setStickyNoteOpen(true);
		window.dispatchEvent(new Event(SESSION_RESET_EVENT));
		expect(get(stickyNoteDraft)).toBe('');
		expect(get(stickyNoteOpen)).toBe(false);
	});
});
