// Sticky quick-capture note (#2468): a statusbar-anchored scratch pad whose
// draft text and open/minimized state persist to localStorage, so a reload
// never loses a half-typed note. Since #2498 the minimized pad surfaces as a
// floating preview chip (derived: closed + non-empty draft — no extra
// snapshot field needed) and save() keeps the draft: the pad empties only
// via its explicit clear action or on session reset — a parked draft is
// unsaved note content, same privacy contract as the notes store (#1305).
import { get, writable } from 'svelte/store';
import { browser } from '$app/env';
import { SESSION_RESET_EVENT } from './session';

export const STICKY_NOTE_STORAGE_KEY = 'joidy.stickyNote';

interface StickyNoteSnapshot {
  draft: string;
  open: boolean;
}

function loadPersisted(): StickyNoteSnapshot {
  if (!browser) return { draft: '', open: false };
  try {
    const raw = localStorage.getItem(STICKY_NOTE_STORAGE_KEY);
    if (!raw) return { draft: '', open: false };
    const parsed = JSON.parse(raw) as Partial<StickyNoteSnapshot> | null;
    return {
      draft: typeof parsed?.draft === 'string' ? parsed.draft : '',
      open: parsed?.open === true,
    };
  } catch {
    return { draft: '', open: false };
  }
}

const persisted = loadPersisted();

/** Unsaved scratch text — survives minimize, navigation and reload. */
export const stickyNoteDraft = writable<string>(persisted.draft);
/** Panel visibility: false = minimized to the statusbar toggle. */
export const stickyNoteOpen = writable<boolean>(persisted.open);

function persist(): void {
  if (!browser) return;
  try {
    const snapshot: StickyNoteSnapshot = {
      draft: get(stickyNoteDraft),
      open: get(stickyNoteOpen),
    };
    localStorage.setItem(STICKY_NOTE_STORAGE_KEY, JSON.stringify(snapshot));
  } catch {
    // Storage unavailable/full — draft persistence is best-effort.
  }
}

// Mutators persist explicitly instead of a blanket subscribe() side-effect —
// the pattern focusMode settled on for #1305: writes happen only on real
// mutations, never as a side effect of a new subscriber.
export function setStickyNoteDraft(draft: string): void {
  stickyNoteDraft.set(draft);
  persist();
}

export function setStickyNoteOpen(open: boolean): void {
  stickyNoteOpen.set(open);
  persist();
}

export function toggleStickyNote(): void {
  setStickyNoteOpen(!get(stickyNoteOpen));
}

/** Clear the parked draft — explicit user action or session reset only;
 *  save() intentionally keeps it since #2498 (save-and-keep). */
export function clearStickyNoteDraft(): void {
  stickyNoteDraft.set('');
  persist();
}

export function resetStickyNote(): void {
  stickyNoteDraft.set('');
  stickyNoteOpen.set(false);
  persist();
}

if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, resetStickyNote);
}
