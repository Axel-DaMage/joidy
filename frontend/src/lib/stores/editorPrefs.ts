// Resolved editor preferences (#2555) + the synced `editorUi.defaultMode`
// surface choice (#2556).
//
// Every value resolves out of the shared `joidy-user-settings-v1` blob
// (`editorUi.*`, utils/userSettings.ts) so preferences follow the user across
// devices. `editorPrefs` is the live view the components subscribe to —
// changes take effect without reload; `patch` writes through to the blob.
// `previewMode`/`zenMode` stay deliberately out of this store — transient
// per-session view state, not a preference (documented in #2556).

import { writable, type Subscriber } from 'svelte/store';
import { browser } from '$app/env';
import {
  loadUserSettings,
  migrateLegacyUiPrefs,
  patchUserSettings,
  type UserSettings,
} from '$lib/utils/userSettings';

export type EditorFontFamily = 'mono' | 'sans' | 'serif';
export type EditorDefaultMode = 'wysiwyg' | 'raw';

/** CSS font stack per `fontFamily` pref — consumed by `--editor-font-family`
 *  plumbing (`NoteEditorContent`, `WysiwygEditor`, preview surfaces). */
export const FONT_STACKS: Record<EditorFontFamily, string> = {
  mono: 'var(--font-mono)',
  sans: 'var(--font-sans)',
  serif: "Georgia, 'Times New Roman', serif",
};

export interface EditorPrefs {
  defaultMode: EditorDefaultMode;
  fontFamily: EditorFontFamily;
  fontSize: number;
  spellcheck: boolean;
  lineNumbers: boolean;
  wordWrap: boolean;
  tabSize: number;
  typewriterMode: boolean;
  autosaveDelayMs: number;
}

export const EDITOR_FONT_SIZE_MIN = 10;
export const EDITOR_FONT_SIZE_MAX = 24;
export const EDITOR_FONT_SIZE_DEFAULT = 14;
export const EDITOR_TAB_SIZES = [2, 4, 8] as const;
export const EDITOR_AUTOSAVE_MIN_MS = 500;
export const EDITOR_AUTOSAVE_MAX_MS = 30_000;
export const EDITOR_AUTOSAVE_DEFAULT_MS = 2_000;

export const EDITOR_PREFS_DEFAULTS: EditorPrefs = {
  defaultMode: 'wysiwyg',
  fontFamily: 'mono',
  fontSize: EDITOR_FONT_SIZE_DEFAULT,
  spellcheck: false,
  lineNumbers: true,
  wordWrap: true,
  tabSize: 2,
  typewriterMode: false,
  autosaveDelayMs: EDITOR_AUTOSAVE_DEFAULT_MS,
};

export function clampEditorFontSize(v: unknown): number {
  const n = typeof v === 'number' ? v : Number(v);
  if (!Number.isFinite(n)) return EDITOR_FONT_SIZE_DEFAULT;
  return Math.min(EDITOR_FONT_SIZE_MAX, Math.max(EDITOR_FONT_SIZE_MIN, Math.round(n)));
}

export function clampEditorTabSize(v: unknown): number {
  const n = typeof v === 'number' ? v : Number(v);
  return (EDITOR_TAB_SIZES as readonly number[]).includes(n)
    ? n
    : EDITOR_PREFS_DEFAULTS.tabSize;
}

export function clampAutosaveDelayMs(v: unknown): number {
  const n = typeof v === 'number' ? v : Number(v);
  if (!Number.isFinite(n)) return EDITOR_AUTOSAVE_DEFAULT_MS;
  return Math.min(EDITOR_AUTOSAVE_MAX_MS, Math.max(EDITOR_AUTOSAVE_MIN_MS, Math.round(n)));
}

/**
 * Read `editorUi` out of the blob and resolve it against the defaults —
 * unknown enum values and out-of-range numbers fall back so a hand-edited or
 * stale blob can't break the editor.
 */
export function resolveEditorPrefs(settings: UserSettings): EditorPrefs {
  const e = settings.editorUi;
  return {
    defaultMode: e?.defaultMode === 'raw' ? 'raw' : 'wysiwyg',
    fontFamily:
      e?.fontFamily === 'sans' || e?.fontFamily === 'serif' ? e.fontFamily : 'mono',
    fontSize: clampEditorFontSize(e?.fontSize ?? EDITOR_FONT_SIZE_DEFAULT),
    spellcheck: e?.spellcheck === true,
    lineNumbers: e?.lineNumbers !== false,
    wordWrap: e?.wordWrap !== false,
    tabSize: clampEditorTabSize(e?.tabSize ?? EDITOR_PREFS_DEFAULTS.tabSize),
    typewriterMode: e?.typewriterMode === true,
    autosaveDelayMs: clampAutosaveDelayMs(e?.autosaveDelayMs ?? EDITOR_AUTOSAVE_DEFAULT_MS),
  };
}

export function loadEditorPrefs(): EditorPrefs {
  // Fold the retired standalone keys into the blob before resolving (#2556).
  migrateLegacyUiPrefs();
  return resolveEditorPrefs(loadUserSettings());
}

function createEditorPrefsStore() {
  const { subscribe, set, update } = writable<EditorPrefs>(EDITOR_PREFS_DEFAULTS);
  let _initialized = false;

  function ensureInit() {
    if (_initialized || !browser) return;
    _initialized = true;
    set(loadEditorPrefs());
  }

  return {
    subscribe: (run: Subscriber<EditorPrefs>, invalidate?: () => void) => {
      ensureInit();
      return subscribe(run, invalidate);
    },
    /** Merge a partial update into the prefs — fields are clamped to their
     *  sane bounds before they reach the blob or the subscribers. */
    patch: (prefs: Partial<EditorPrefs>) => {
      ensureInit();
      update((current) => {
        const next = resolveEditorPrefs({ editorUi: { ...current, ...prefs } });
        patchUserSettings({ editorUi: next });
        return next;
      });
    },
    init: () => {
      _initialized = true;
      set(loadEditorPrefs());
    },
  };
}

export const editorPrefs = createEditorPrefsStore();

/**
 * Factory for a persisted boolean backed by a blob field — the synced
 * replacement for the standalone-key `createBooleanStore` in settings.ts
 * (#2556). First read runs the one-time legacy-key fold-in so an old install
 * carries its value over silently.
 */
export function createSyncedBooleanStore(
  section: 'editorUi' | 'notesUi',
  field: string,
  defaultValue: boolean
) {
  const { subscribe, set, update } = writable<boolean>(defaultValue);
  let _initialized = false;

  function loadValue(): boolean {
    migrateLegacyUiPrefs();
    const s = loadUserSettings()[section] as Record<string, unknown> | undefined;
    const v = s?.[field];
    return typeof v === 'boolean' ? v : defaultValue;
  }

  function persist(v: boolean) {
    patchUserSettings({ [section]: { [field]: v } } as Partial<UserSettings>);
  }

  function ensureInit() {
    if (_initialized || !browser) return;
    _initialized = true;
    set(loadValue());
  }

  return {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (run: (v: boolean) => void, invalidate?: () => void) => {
      ensureInit();
      return subscribe(run, invalidate);
    },
    set: (val: boolean) => {
      ensureInit();
      _initialized = true;
      persist(val);
      set(val);
    },
    toggle: () => {
      ensureInit();
      update((v) => {
        const next = !v;
        persist(next);
        return next;
      });
    },
  };
}
