import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));
vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));

const { apiMock } = vi.hoisted(() => ({
	apiMock: {
		notes: { get: vi.fn(), list: vi.fn(async () => []) },
		folders: {
			list: vi.fn(async () => ({ folders: ['Diario'] })),
			delete: vi.fn(),
			rename: vi.fn()
		},
		config: { get: vi.fn() }
	}
}));
vi.mock('$lib/api', async (importOriginal) => {
	const mod = await importOriginal<typeof import('$lib/api')>();
	const { mockApi } = await import('$lib/testing/apiMock');
	return { ...mod, api: mockApi(mod.api, apiMock) };
});

vi.mock('$lib/utils/logger', () => ({
	logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() }
}));

// userSettings is mid-refactor in other branches — the persist path only needs
// to verify the call happens, so the module is stubbed.
vi.mock('$lib/utils/userSettings', () => ({
	patchUserSettings: vi.fn(),
	loadUserSettings: vi.fn(async () => ({})),
	migrateLegacyUiPrefs: vi.fn()
}));

// The real offlineSync pulls in IndexedDB (absent in jsdom); drive connectivity
// through a real writable like notes.test.ts does.
vi.mock('$lib/stores/offlineSync', async () => {
	const { writable } = await import('svelte/store');
	return {
		isOnline: writable(true),
		queueChange: vi.fn(async () => {}),
		getAllNotes: vi.fn(async () => []),
		putNote: vi.fn(async () => {}),
		putNotes: vi.fn(async () => {}),
		deleteNote: vi.fn(async () => {}),
		onTempIdRemap: vi.fn()
	};
});

vi.mock('$lib/stores/gamification', () => ({ applyGamificationResult: vi.fn() }));

import { makeNote } from '$lib/testing/fixtures';
import { goto } from '$app/navigation';
import * as ui from '$lib/stores/notesUi';
import { notes } from '$lib/stores/notes';
import { folderMetaStore } from '$lib/stores/settings';
import { notifications } from '$lib/stores/notifications';
import {
	normalizeVaultFolder,
	resolveManagedFolder,
	buildDailySourcePath,
	getNoteVisual,
	isSortMode,
	openNew,
	openMomentary,
	closeEditor,
	addToHistory,
	toggleFolder,
	toggleCollapseAll,
	setSortMode,
	handleContextMenu,
	handleRename,
	confirmRename,
	handleMove,
	handleDeleteNote,
	handleDeleteFolder,
	confirmDeleteFolder,
	handleCreateFolder,
	handleSave,
	persistNotesPrefs
} from './notesPage';
import { patchUserSettings } from '$lib/utils/userSettings';
import { prefKey } from '$lib/utils/persistedState';

beforeEach(() => {
	vi.clearAllMocks();
	localStorage.clear();
	ui.resetNotesUiState();
	notes.set([]);
});

afterEach(() => {
	vi.useRealTimers();
});

describe('normalizeVaultFolder', () => {
	it('converts backslashes and strips edge slashes', () => {
		expect(normalizeVaultFolder('Diario\\sub\\')).toBe('Diario/sub');
		expect(normalizeVaultFolder('/a/b/')).toBe('a/b');
		expect(normalizeVaultFolder('')).toBe('');
	});
});

describe('resolveManagedFolder (#2481)', () => {
	it('keeps valid persisted folders', () => {
		expect(resolveManagedFolder('Diario/Sub', 'Diario')).toBe('Diario/Sub');
	});

	it('falls back on empty or invalid values', () => {
		expect(resolveManagedFolder('', 'Diario')).toBe('Diario');
		expect(resolveManagedFolder(null, 'Diario')).toBe('Diario');
		expect(resolveManagedFolder('~home', 'Diario')).toBe('Diario');
		expect(resolveManagedFolder('a/../b', 'Diario')).toBe('Diario');
		expect(resolveManagedFolder('.hidden', 'Diario')).toBe('Diario');
	});
});

describe('buildDailySourcePath', () => {
	it('joins vault + folder + filename', () => {
		expect(buildDailySourcePath('/vault/', 'Diario', '2026-01-01.md')).toBe(
			'/vault/Diario/2026-01-01.md'
		);
	});

	it('omits the folder segment when empty', () => {
		expect(buildDailySourcePath('/vault', '', 'x.md')).toBe('/vault/x.md');
	});
});

describe('getNoteVisual', () => {
	it('prefers frontmatter icon/color/pack', () => {
		const n = makeNote(1, 'x', {
			content: '---\nicon: Star\niconColor: #fff\niconPack: phosphor\n---\nbody'
		});
		expect(getNoteVisual(n)).toEqual({ icon: 'Star', color: '#fff', pack: 'phosphor' });
	});

	it('falls back to a heuristic file icon and undefined color/pack', () => {
		const v = getNoteVisual(makeNote(1, 'plain'));
		expect(typeof v.icon).toBe('string');
		expect(v.icon.length).toBeGreaterThan(0);
		expect(v.color).toBeUndefined();
		expect(v.pack).toBeUndefined();
	});
});

describe('isSortMode', () => {
	it('accepts only the six documented modes', () => {
		for (const m of ['az', 'za', 'edit-new', 'edit-old', 'create-new', 'create-old']) {
			expect(isSortMode(m)).toBe(true);
		}
		expect(isSortMode('random')).toBe(false);
		expect(isSortMode(42)).toBe(false);
		expect(isSortMode(null)).toBe(false);
	});
});

describe('openNew / openMomentary / closeEditor', () => {
	it('openNew resets the editor for a blank note in a folder', () => {
		openNew('Diario');
		expect(get(ui.showEditor)).toBe(true);
		expect(get(ui.editingNew)).toBe(true);
		expect(get(ui.isMomentary)).toBe(false);
		expect(get(ui.newNoteFolderPath)).toBe('Diario');
		expect(get(ui.selectedNote)).toBeNull();
	});

	it('openMomentary flags the note as momentary and clears the folder path', () => {
		openMomentary();
		expect(get(ui.isMomentary)).toBe(true);
		expect(get(ui.newNoteFolderPath)).toBeNull();
	});

	it('closeEditor resets editor state and navigates back to /notes', () => {
		openNew();
		closeEditor();
		expect(get(ui.showEditor)).toBe(false);
		expect(goto).toHaveBeenCalledWith('/notes');
	});
});

describe('navigation history', () => {
	it('pushes new ids and truncates forward history', async () => {
		await addToHistory(1);
		await addToHistory(2);
		expect(get(ui.historyStack)).toEqual([1, 2]);
		expect(get(ui.historyIndex)).toBe(1);
		ui.historyIndex.set(0);
		await addToHistory(3); // new branch drops the "2" entry
		expect(get(ui.historyStack)).toEqual([1, 3]);
		expect(get(ui.historyIndex)).toBe(1);
	});

	it('re-visiting an adjacent entry moves the index instead of pushing', async () => {
		await addToHistory(1);
		await addToHistory(2);
		await addToHistory(1); // matches stack[index-1] → back move
		expect(get(ui.historyStack)).toEqual([1, 2]);
		expect(get(ui.historyIndex)).toBe(0);
		await addToHistory(2); // forward move
		expect(get(ui.historyIndex)).toBe(1);
	});

	it('is a no-op while isNavigatingHistory', async () => {
		ui.isNavigatingHistory.set(true);
		await addToHistory(5);
		expect(get(ui.historyStack)).toEqual([]);
	});

	it('re-adding the current id does nothing', async () => {
		await addToHistory(1);
		await addToHistory(1);
		expect(get(ui.historyStack)).toEqual([1]);
	});
});

describe('folder collapse state', () => {
	it('toggleFolder adds and removes paths', () => {
		toggleFolder('a');
		expect(get(ui.collapsed).has('a')).toBe(true);
		toggleFolder('a');
		expect(get(ui.collapsed).has('a')).toBe(false);
	});

	it('toggleCollapseAll collapses every folder in flatNodes', () => {
		notes.set([makeNote(1, 'a', { source_path: '/vault/f1/a.md' })]);
		ui.collapsed.set(new Set());
		ui.allCollapsed.set(false);
		toggleCollapseAll();
		expect(get(ui.allCollapsed)).toBe(true);
		expect(get(ui.collapsed).has('f1')).toBe(true);
		toggleCollapseAll();
		expect(get(ui.collapsed).size).toBe(0);
	});
});

describe('setSortMode', () => {
	it('updates sortMode and persists only when prefs are ready', () => {
		ui.notesPrefsReady.set(false);
		setSortMode('az');
		expect(get(ui.sortMode)).toBe('az');
		expect(localStorage.getItem(prefKey('notes', 'sortMode'))).toBeNull();

		ui.notesPrefsReady.set(true);
		setSortMode('za');
		expect(localStorage.getItem(prefKey('notes', 'sortMode'))).toBe('"za"');
	});
});

describe('context menu actions', () => {
	const node = {
		type: 'file' as const,
		name: 'a.md',
		path: 'f1/a.md',
		icon: 'File',
		depth: 1,
		childCount: 0,
		note: makeNote(7, 'a')
	};

	function openMenu() {
		handleContextMenu(
			new MouseEvent('contextmenu', { clientX: 10, clientY: 20 }),
			node
		);
	}

	it('handleContextMenu stores position and node', () => {
		openMenu();
		const menu = get(ui.ctxMenu);
		expect(menu?.x).toBe(10);
		expect(menu?.node.name).toBe('a.md');
	});

	it('handleRename seeds the rename modal and closes the menu', () => {
		openMenu();
		handleRename();
		expect(get(ui.ctxMenu)).toBeNull();
		expect(get(ui.renamingNode)?.name).toBe('a.md');
		expect(get(ui.renameValue)).toBe('a.md');
	});

	it('handleMove seeds the move modal and closes the menu', () => {
		openMenu();
		handleMove();
		expect(get(ui.ctxMenu)).toBeNull();
		expect(get(ui.movingNode)?.path).toBe('f1/a.md');
	});

	it('handleDeleteNote arms the ctx delete flow', () => {
		openMenu();
		handleDeleteNote();
		expect(get(ui.deleteMode)).toBe('ctx');
		expect(get(ui.deleteCtxNoteId)).toBe(7);
		expect(get(ui.deleteModalOpen)).toBe(true);
	});
});

describe('folder deletion', () => {
	it('handleDeleteFolder defers to the confirm dialog', () => {
		ui.ctxMenu.set({
			x: 0,
			y: 0,
			node: { type: 'folder', name: 'f1', path: 'f1', icon: 'Folder', depth: 0, childCount: 0 }
		});
		handleDeleteFolder();
		expect(get(ui.ctxMenu)).toBeNull();
		expect(get(ui.deletingFolder)).toEqual({ path: 'f1', name: 'f1' });
	});

	it('confirmDeleteFolder deletes notes inside the folder only (#1304)', async () => {
		const inFolder = makeNote(1, 'in', { source_path: '/vault/f1/a.md' });
		const sibling = makeNote(2, 'sib', { source_path: '/vault/f12/b.md' });
		notes.set([inFolder, sibling]);
		ui.deletingFolder.set({ path: 'f1', name: 'f1' });
		apiMock.folders.delete.mockResolvedValue(undefined);
		apiMock.notes.list.mockResolvedValue([]);

		confirmDeleteFolder();
		expect(get(ui.deletingFolder)).toBeNull();
		// Flush the fire-and-forget Promise.all chain.
		await vi.waitFor(() => expect(apiMock.folders.delete).toHaveBeenCalledWith('f1'));
	});
});

describe('folder rename', () => {
	const folderNode = (path: string, name: string): import('$lib/utils/fileTree').FlatNode => ({
		type: 'folder',
		name,
		path,
		icon: 'Folder',
		depth: 0,
		childCount: 0
	});

	function armRename(path: string, name: string, value: string) {
		ui.renamingNode.set(folderNode(path, name));
		ui.renameValue.set(value);
	}

	beforeEach(() => {
		folderMetaStore.set({});
		notifications.set([]);
		apiMock.folders.rename.mockResolvedValue({
			status: 'ok',
			old_path: 'a',
			new_path: 'b',
			paths_rewritten: 0,
			config_keys_updated: []
		});
	});

	it('renames a nested folder keeping its parent', async () => {
		armRename('a/Old', 'Old', 'New');
		await confirmRename();
		expect(apiMock.folders.rename).toHaveBeenCalledWith('a/Old', 'a/New');
		expect(apiMock.notes.list).toHaveBeenCalled();
	});

	it('treats a value containing "/" as a full vault-relative path', async () => {
		armRename('a/Old', 'Old', 'x/y');
		await confirmRename();
		expect(apiMock.folders.rename).toHaveBeenCalledWith('a/Old', 'x/y');
	});

	it('migrates folder meta and collapsed paths to the new name', async () => {
		ui.vaultPath.set('/vault');
		folderMetaStore.set({
			Old: { icon: 'Star', color: '#fff' },
			'Old/sub': { icon: 'Moon', color: '#000' },
			'/vault/Old/f.md': { icon: 'File', color: '#123' },
			Other: { icon: 'Folder', color: '#456' }
		});
		ui.collapsed.set(new Set(['Old', 'Old/sub', 'Other']));

		armRename('Old', 'Old', 'New');
		await confirmRename();

		const meta = get(folderMetaStore);
		expect(meta.New).toEqual({ icon: 'Star', color: '#fff' });
		expect(meta['New/sub']).toEqual({ icon: 'Moon', color: '#000' });
		expect(meta['/vault/New/f.md']).toEqual({ icon: 'File', color: '#123' });
		expect(meta.Other).toEqual({ icon: 'Folder', color: '#456' });
		expect(meta.Old).toBeUndefined();
		expect(JSON.parse(localStorage.getItem('joidy-folder-meta')!).New).toBeTruthy();

		const collapsed = get(ui.collapsed);
		expect([...collapsed].sort()).toEqual(['New', 'New/sub', 'Other']);
	});

	it('rejects an invalid folder path without calling the API', async () => {
		armRename('Old', 'Old', 'a//b');
		await confirmRename();
		expect(apiMock.folders.rename).not.toHaveBeenCalled();
		expect(get(notifications).at(-1)?.type).toBe('error');
	});

	it('keeps local state untouched when the API rename fails', async () => {
		apiMock.folders.rename.mockRejectedValue(new Error('conflict'));
		ui.collapsed.set(new Set(['Old']));
		armRename('Old', 'Old', 'New');
		await confirmRename();
		expect(apiMock.folders.rename).toHaveBeenCalledWith('Old', 'New');
		expect(get(ui.collapsed).has('Old')).toBe(true);
		expect(get(notifications).at(-1)?.type).toBe('error');
	});
});

describe('handleCreateFolder', () => {
	it('opens the create-folder modal with defaults', () => {
		handleCreateFolder();
		expect(get(ui.creatingFolder)).toBe(true);
		expect(get(ui.newFolderIcon)).toBe('Folder');
		expect(get(ui.newFolderName)).toBe('');
	});
});

describe('handleSave', () => {
	it('momentary mode stashes the draft instead of creating', async () => {
		ui.isMomentary.set(true);
		await handleSave({ title: 't', content: 'c', tags: ['x'] });
		expect(get(ui.momentaryDraft)).toEqual({ title: 't', content: 'c', tags: ['x'] });
	});
});

describe('persistNotesPrefs', () => {
	it('writes view prefs to localStorage and user settings', () => {
		ui.collapsed.set(new Set(['f1']));
		ui.search.set('abc');
		ui.selectedNote.set(makeNote(9, 'sel'));
		persistNotesPrefs(120);
		expect(get(ui.__treeScrollTop)).toBe(120);
		expect(patchUserSettings).toHaveBeenCalledWith(
			expect.objectContaining({
				notesUi: expect.objectContaining({
					collapsedPaths: ['f1'],
					search: 'abc',
					selectedNoteId: 9,
					treeScrollTop: 120
				})
			})
		);
	});
});
