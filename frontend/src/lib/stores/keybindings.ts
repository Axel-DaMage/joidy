// Keybinding store (#2558) — the live view over the synced `keybindings`
// section of the `joidy-user-settings-v1` blob (utils/userSettings.ts), so
// custom bindings follow the user across devices like every other UI pref.
//
// `keybindingState` holds the raw stored shape (overrides + per-vim-mode
// extras); `resolvedBindings` derives the effective chord map — registry
// defaults merged with overrides — that editorKeys/globalShortcuts dispatch
// on. Writes go through patchUserSettings, which handles the debounced
// remote mirror (PUT /user-settings/ui-preferences).

import { writable, derived, type Subscriber } from 'svelte/store';
import { browser } from '$app/env';
import {
  loadUserSettings,
  patchUserSettings,
  USER_SETTINGS_APPLIED_EVENT,
} from '$lib/utils/userSettings';
import {
  resolveBindings,
  normalizeChord,
  VIM_SCOPES,
  type BindingOverrides,
  type VimOverrides,
  type VimScope,
} from '$lib/utils/keybindings';

export interface KeybindingState {
  overrides: BindingOverrides;
  vim: VimOverrides;
}

function loadKeybindings(): KeybindingState {
  const kb = loadUserSettings().keybindings;
  const overrides: BindingOverrides = {};
  if (kb?.overrides && typeof kb.overrides === 'object') {
    for (const [id, chords] of Object.entries(kb.overrides)) {
      if (Array.isArray(chords)) overrides[id] = chords.filter((c) => typeof c === 'string');
    }
  }
  const vim: VimOverrides = {};
  if (kb?.vim && typeof kb.vim === 'object') {
    for (const scope of VIM_SCOPES) {
      const entries = kb.vim[scope];
      if (!entries || typeof entries !== 'object') continue;
      const clean: Record<string, string> = {};
      for (const [id, chord] of Object.entries(entries)) {
        if (typeof chord === 'string' && chord) clean[id] = chord;
      }
      if (Object.keys(clean).length) vim[scope] = clean;
    }
  }
  return { overrides, vim };
}

function persist(state: KeybindingState): void {
  patchUserSettings({
    keybindings: { overrides: state.overrides, vim: state.vim },
  });
}

function createKeybindingStore() {
  const { subscribe, set, update } = writable<KeybindingState>({ overrides: {}, vim: {} });
  let _initialized = false;

  function ensureInit() {
    if (_initialized || !browser) return;
    _initialized = true;
    set(loadKeybindings());
    // Remote merge → live re-read: when the hydrate/reconcile pass applies a
    // remote blob (USER_SETTINGS_APPLIED_EVENT), adopt its bindings — same
    // mirror pattern as stores/locale.ts. No re-patch: the blob already
    // carries the values.
    window.addEventListener(USER_SETTINGS_APPLIED_EVENT, () => set(loadKeybindings()));
  }

  function mutate(fn: (_state: KeybindingState) => KeybindingState): void {
    ensureInit();
    update((current) => {
      const next = fn({ overrides: { ...current.overrides }, vim: { ...current.vim } });
      persist(next);
      return next;
    });
  }

  return {
    subscribe: (run: Subscriber<KeybindingState>, invalidate?: () => void) => {
      ensureInit();
      return subscribe(run, invalidate);
    },
    init: () => {
      _initialized = true;
      set(loadKeybindings());
    },

    /** Replace a command's primary-scope chords. `null` removes the override
     *  (back to defaults); `[]` explicitly unbinds the command. */
    setCommandChords: (commandId: string, chords: string[] | null) => {
      mutate((s) => {
        if (chords === null) {
          delete s.overrides[commandId];
        } else {
          const clean: string[] = [];
          for (const raw of chords) {
            const c = normalizeChord(raw);
            if (c && !clean.includes(c)) clean.push(c);
          }
          s.overrides[commandId] = clean;
        }
        return s;
      });
    },

    /** Set or clear (`null`) a command's extra binding in a vim mode. */
    setVimChord: (scope: VimScope, commandId: string, chord: string | null) => {
      mutate((s) => {
        const entries = { ...(s.vim[scope] ?? {}) };
        if (chord === null) {
          delete entries[commandId];
        } else {
          const c = normalizeChord(chord);
          if (!c) return s;
          entries[commandId] = c;
        }
        if (Object.keys(entries).length) s.vim[scope] = entries;
        else delete s.vim[scope];
        return s;
      });
    },

    /** Drop every override — factory defaults everywhere. */
    resetAll: () => {
      mutate(() => ({ overrides: {}, vim: {} }));
    },
  };
}

export const keybindingState = createKeybindingStore();

/** Effective chord map — registry defaults merged with the stored overrides.
 *  This is what dispatchers and the palette read. */
export const resolvedBindings = derived(keybindingState, ($s) =>
  resolveBindings($s.overrides, $s.vim)
);
