import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

// Mock $app/env so `browser` is true (jsdom) and we control localStorage.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    userSettings: {
      get: vi.fn(),
      set: vi.fn(),
    },
  },
}));
vi.mock('$lib/api', () => ({ api: apiMock }));

import {
  editorPrefs,
  loadEditorPrefs,
  resolveEditorPrefs,
  createSyncedBooleanStore,
  clampEditorFontSize,
  clampEditorTabSize,
  clampAutosaveDelayMs,
  EDITOR_PREFS_DEFAULTS,
  EDITOR_FONT_SIZE_MIN,
  EDITOR_FONT_SIZE_MAX,
  EDITOR_AUTOSAVE_MIN_MS,
  EDITOR_AUTOSAVE_MAX_MS,
} from './editorPrefs';
import { loadUserSettings, migrateLegacyUiPrefs } from '../utils/userSettings';

const BLOB_KEY = 'joidy-user-settings-v1';

describe('resolveEditorPrefs (#2555)', () => {
  it('returns the defaults when the blob has no editorUi section', () => {
    expect(resolveEditorPrefs({})).toEqual(EDITOR_PREFS_DEFAULTS);
  });

  it('resolves every stored field', () => {
    const prefs = resolveEditorPrefs({
      editorUi: {
        defaultMode: 'raw',
        fontFamily: 'serif',
        fontSize: 18,
        spellcheck: true,
        lineNumbers: false,
        wordWrap: false,
        tabSize: 4,
        typewriterMode: true,
        autosaveDelayMs: 5000,
      },
    });
    expect(prefs).toEqual({
      defaultMode: 'raw',
      fontFamily: 'serif',
      fontSize: 18,
      spellcheck: true,
      lineNumbers: false,
      wordWrap: false,
      tabSize: 4,
      typewriterMode: true,
      autosaveDelayMs: 5000,
    });
  });

  it('falls back on unknown enum values', () => {
    const prefs = resolveEditorPrefs({
      editorUi: { defaultMode: 'side-by-side', fontFamily: 'cursive' } as never,
    });
    expect(prefs.defaultMode).toBe('wysiwyg');
    expect(prefs.fontFamily).toBe('mono');
  });

  it('clamps numeric prefs to their bounds', () => {
    expect(clampEditorFontSize(4)).toBe(EDITOR_FONT_SIZE_MIN);
    expect(clampEditorFontSize(99)).toBe(EDITOR_FONT_SIZE_MAX);
    expect(clampEditorFontSize(Number.NaN)).toBe(14);
    expect(clampEditorTabSize(7)).toBe(2);
    expect(clampEditorTabSize(8)).toBe(8);
    expect(clampAutosaveDelayMs(10)).toBe(EDITOR_AUTOSAVE_MIN_MS);
    expect(clampAutosaveDelayMs(999_999)).toBe(EDITOR_AUTOSAVE_MAX_MS);
    expect(clampAutosaveDelayMs('not-a-number')).toBe(2000);
  });
});

describe('editorPrefs store', () => {
  beforeEach(() => {
    localStorage.clear();
    editorPrefs.init();
  });

  it('patch persists into the blob and updates subscribers', () => {
    editorPrefs.patch({ spellcheck: true, fontSize: 16 });
    expect(get(editorPrefs).spellcheck).toBe(true);
    expect(get(editorPrefs).fontSize).toBe(16);
    const blob = loadUserSettings();
    expect(blob.editorUi?.spellcheck).toBe(true);
    expect(blob.editorUi?.fontSize).toBe(16);
  });

  it('patch clamps out-of-range numbers before persisting', () => {
    editorPrefs.patch({ fontSize: 72, autosaveDelayMs: 1 });
    expect(get(editorPrefs).fontSize).toBe(EDITOR_FONT_SIZE_MAX);
    expect(get(editorPrefs).autosaveDelayMs).toBe(EDITOR_AUTOSAVE_MIN_MS);
    const blob = loadUserSettings();
    expect(blob.editorUi?.fontSize).toBe(EDITOR_FONT_SIZE_MAX);
    expect(blob.editorUi?.autosaveDelayMs).toBe(EDITOR_AUTOSAVE_MIN_MS);
  });

  it('loadEditorPrefs reads the stored blob values', () => {
    localStorage.setItem(
      BLOB_KEY,
      JSON.stringify({ editorUi: { defaultMode: 'raw', tabSize: 8 } })
    );
    const prefs = loadEditorPrefs();
    expect(prefs.defaultMode).toBe('raw');
    expect(prefs.tabSize).toBe(8);
  });
});

describe('legacy standalone-key migration (#2556)', () => {
  beforeEach(() => localStorage.clear());

  it('folds the retired keys into the blob and deletes them', () => {
    localStorage.setItem('joidy-show-frontmatter', 'true');
    localStorage.setItem('joidy-hide-tags-line', 'false');
    localStorage.setItem('joidy-show-trash', 'false');
    localStorage.setItem('joidy-show-hidden', 'true');

    migrateLegacyUiPrefs();

    const blob = loadUserSettings();
    expect(blob.editorUi?.showFrontmatter).toBe(true);
    expect(blob.editorUi?.hideTagsLine).toBe(false);
    expect(blob.notesUi?.showTrash).toBe(false);
    expect(blob.notesUi?.showHiddenFiles).toBe(true);
    for (const key of [
      'joidy-show-frontmatter',
      'joidy-hide-tags-line',
      'joidy-show-trash',
      'joidy-show-hidden',
    ]) {
      expect(localStorage.getItem(key), key).toBeNull();
    }
  });

  it('is a no-op when no legacy keys exist', () => {
    migrateLegacyUiPrefs();
    expect(localStorage.getItem(BLOB_KEY)).toBeNull();
  });

  it('keeps an already-synced blob value over the legacy key', () => {
    localStorage.setItem(
      BLOB_KEY,
      JSON.stringify({ editorUi: { hideTagsLine: false } })
    );
    localStorage.setItem('joidy-hide-tags-line', 'true');

    migrateLegacyUiPrefs();

    expect(loadUserSettings().editorUi?.hideTagsLine).toBe(false);
    expect(localStorage.getItem('joidy-hide-tags-line')).toBeNull();
  });

  it('the migrated boolean stores carry the legacy value on first read', () => {
    localStorage.setItem('joidy-show-frontmatter', 'true');
    const store = createSyncedBooleanStore('editorUi', 'showFrontmatter', false);
    expect(get(store)).toBe(true);
    expect(localStorage.getItem('joidy-show-frontmatter')).toBeNull();
    expect(loadUserSettings().editorUi?.showFrontmatter).toBe(true);
  });
});

describe('createSyncedBooleanStore', () => {
  beforeEach(() => localStorage.clear());

  it('starts at the default when nothing is stored', () => {
    const store = createSyncedBooleanStore('editorUi', 'showFrontmatter', false);
    expect(get(store)).toBe(false);
  });

  it('reads a stored blob value on init', () => {
    localStorage.setItem(
      BLOB_KEY,
      JSON.stringify({ notesUi: { showTrash: false } })
    );
    const store = createSyncedBooleanStore('notesUi', 'showTrash', true);
    expect(get(store)).toBe(false);
  });

  it('set + toggle write through to the blob', () => {
    const store = createSyncedBooleanStore('editorUi', 'hideTagsLine', true);
    store.set(false);
    expect(get(store)).toBe(false);
    expect(loadUserSettings().editorUi?.hideTagsLine).toBe(false);

    store.toggle();
    expect(get(store)).toBe(true);
    expect(loadUserSettings().editorUi?.hideTagsLine).toBe(true);
  });
});
