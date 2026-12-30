import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

// Mock $app/env so `browser` is true (jsdom provides sessionStorage).
vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock, offlineMock } = vi.hoisted(() => ({
  apiMock: {
    notes: {
      list: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      delete: vi.fn(),
      bulkDelete: vi.fn(),
      bulkTag: vi.fn(),
      bulkUntag: vi.fn(),
    },
    ai: { classify: vi.fn() },
  },
  offlineMock: {
    queueChange: vi.fn(async () => {}),
    getAllNotes: vi.fn(async () => [] as import('$lib/api').Note[]),
    putNote: vi.fn(async () => {}),
    putNotes: vi.fn(async () => {}),
    deleteNote: vi.fn(async () => {}),
    onTempIdRemap: vi.fn(),
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

// The real offlineSync pulls in IndexedDB (absent in jsdom); mock the module
// and drive connectivity through a real `isOnline` writable so the offline
// code paths in notes.ts are exercisable (#2283).
vi.mock('./offlineSync', async () => {
  const { writable } = await import('svelte/store');
  return { ...offlineMock, isOnline: writable(true) };
});

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

// Keep the real notifications store but spy on showNotification — identical
// messages are deduped for 3s, so asserting toast count can't tell repeated
// calls apart (#2283 tests).
vi.mock('./notifications', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./notifications')>();
  return { ...actual, showNotification: vi.fn(actual.showNotification) };
});

vi.mock('./gamification', () => ({
  applyGamificationResult: vi.fn(),
  // re-export the real stores that notes.test doesn't need, but gamification
  // module exports notifications; not needed here.
}));

import {
  notes,
  currentNote,
  aiSuggestions,
  notesLoading,
  notesLoadedOnce,
  selectedNoteIds,
  bulkMode,
  hasMoreNotes,
  loadingMore,
  loadNotes,
  loadMore,
  createNote,
  updateNote,
  deleteNote,
  toggleNoteSelection,
  selectAllNotes,
  clearNoteSelection,
  deleteSelectedNotes,
  tagSelectedNotes,
  untagSelectedNotes,
  fetchAISuggestions,
  findNoteByTitle,
} from './notes';
import { applyGamificationResult } from './gamification';
import { isOnline } from './offlineSync';
import { notifications, showNotification } from './notifications';
import type { Note } from '$lib/api';

function makeNote(overrides: Partial<Note> & Record<string, unknown> = {}): Note {
  return {
    id: 1,
    title: 'Test Note',
    content: 'Some content',
    source: 'manual',
    source_path: '/vault/test.md',
    tags: ['work'],
    created_at: '2024-01-01T10:00:00',
    updated_at: '2024-01-02T10:00:00',
    ...overrides,
  };
}

function resetState() {
  notes.set([]);
  currentNote.set(null);
  aiSuggestions.set([]);
  notesLoading.set(false);
  notesLoadedOnce.set(false);
  selectedNoteIds.set(new Set());
  bulkMode.set(false);
  hasMoreNotes.set(false);
  loadingMore.set(false);
  notifications.set([]);
  isOnline.set(true);
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(applyGamificationResult).mockReset();
  offlineMock.getAllNotes.mockResolvedValue([]);
  offlineMock.queueChange.mockResolvedValue(undefined);
}

describe('loadNotes', () => {
  beforeEach(() => resetState());

  it('loads notes from the API and updates the store', async () => {
    const data = [makeNote({ id: 1 }), makeNote({ id: 2, title: 'Second' })];
    apiMock.notes.list.mockResolvedValue(data);
    await loadNotes();
    expect(get(notes)).toEqual(data);
    expect(get(notesLoadedOnce)).toBe(true);
    expect(get(notesLoading)).toBe(false);
  });

  it('passes the tag filter to the API', async () => {
    apiMock.notes.list.mockResolvedValue([]);
    await loadNotes('work');
    expect(apiMock.notes.list).toHaveBeenCalledWith('work', 200, 0);
  });

  it('does not throw when the API fails', async () => {
    apiMock.notes.list.mockRejectedValue(new Error('network'));
    await expect(loadNotes(undefined, true)).resolves.toBeUndefined();
    expect(get(notes)).toEqual([]);
  });

  it('uses cached notes from sessionStorage when available', async () => {
    const cached = [makeNote({ id: 9, title: 'Cached' })];
    sessionStorage.setItem(
      'joidy_notes_cache',
      JSON.stringify({ data: cached, ts: Date.now() })
    );
    apiMock.notes.list.mockResolvedValue([makeNote({ id: 1, title: 'Fresh' })]);
    await loadNotes();
    // Cache is applied first (instant), then fresh data overwrites
    expect(get(notes).length).toBe(1);
    expect(get(notes)[0].title).toBe('Fresh');
  });

  it('ignores stale cache older than 5 minutes', async () => {
    const stale = [makeNote({ id: 9, title: 'Stale' })];
    sessionStorage.setItem(
      'joidy_notes_cache',
      JSON.stringify({ data: stale, ts: Date.now() - 400000 })
    );
    apiMock.notes.list.mockResolvedValue([makeNote({ id: 1, title: 'Fresh' })]);
    await loadNotes();
    expect(get(notes)[0].title).toBe('Fresh');
  });

  // #2152 — a load for a different tag arriving while another load is in
  // flight must re-run after it, not be silently dropped.
  it('re-runs a dropped load for a different tag once the in-flight load finishes', async () => {
    let resolveFirst!: (_data: Note[]) => void;
    apiMock.notes.list
      .mockImplementationOnce(
        () => new Promise<Note[]>((resolve) => { resolveFirst = resolve; })
      )
      .mockResolvedValueOnce([makeNote({ id: 2, title: 'TagB note' })]);

    const first = loadNotes('tagA', true);
    const second = loadNotes('tagB');
    resolveFirst([makeNote({ id: 1, title: 'TagA note' })]);
    await first;
    await second;

    expect(apiMock.notes.list).toHaveBeenCalledTimes(2);
    expect(apiMock.notes.list).toHaveBeenNthCalledWith(2, 'tagB', 200, 0);
    expect(get(notes)[0].title).toBe('TagB note');
  });

  it('re-runs a forced load arriving while another load is in flight', async () => {
    let resolveFirst!: (_data: Note[]) => void;
    apiMock.notes.list
      .mockImplementationOnce(
        () => new Promise<Note[]>((resolve) => { resolveFirst = resolve; })
      )
      .mockResolvedValueOnce([makeNote({ id: 3, title: 'Refreshed' })]);

    const first = loadNotes('tagA', true);
    const forced = loadNotes('tagA', true);
    resolveFirst([makeNote({ id: 1 })]);
    await first;
    await forced;

    expect(apiMock.notes.list).toHaveBeenCalledTimes(2);
    expect(get(notes)[0].title).toBe('Refreshed');
  });
});

describe('findNoteByTitle', () => {
  beforeEach(() => resetState());

  it('finds a note by exact title (case insensitive)', () => {
    notes.set([makeNote({ id: 1, title: 'My Note' }), makeNote({ id: 2, title: 'Other' })]);
    expect(findNoteByTitle('my note')?.id).toBe(1);
  });

  it('finds a note by source_path substring', () => {
    notes.set([makeNote({ id: 1, title: 'A', source_path: '/vault/special.md' })]);
    expect(findNoteByTitle('special')?.id).toBe(1);
  });

  it('returns undefined when no match', () => {
    notes.set([makeNote({ id: 1, title: 'A' })]);
    expect(findNoteByTitle('nope')).toBeUndefined();
  });

  it('trims and lowercases the query', () => {
    notes.set([makeNote({ id: 1, title: 'Hello' })]);
    expect(findNoteByTitle('  HELLO  ')?.id).toBe(1);
  });
});

describe('createNote', () => {
  beforeEach(() => resetState());

  it('creates a note, prepends it and applies gamification', async () => {
    const created = makeNote({ id: 5, title: 'New', gamification: { xp_awarded: 10 } });
    apiMock.notes.create.mockResolvedValue(created);
    notes.set([makeNote({ id: 1 })]);
    const result = await createNote('New', 'body', ['tag']);
    expect(result?.id).toBe(5);
    expect(get(notes)[0].id).toBe(5);
    expect(applyGamificationResult).toHaveBeenCalled();
  });

  it('returns null when the API fails', async () => {
    apiMock.notes.create.mockRejectedValue(new Error('boom'));
    const result = await createNote('x', 'y', []);
    expect(result).toBeNull();
  });
});

describe('updateNote', () => {
  beforeEach(() => resetState());

  it('replaces the matching note in the store', async () => {
    notes.set([makeNote({ id: 1, title: 'Old' }), makeNote({ id: 2, title: 'Keep' })]);
    const updated = makeNote({ id: 1, title: 'New', gamification: { xp_awarded: 5 } });
    apiMock.notes.update.mockResolvedValue(updated);
    await updateNote(1, { title: 'New' });
    expect(get(notes).find(n => n.id === 1)?.title).toBe('New');
    expect(get(notes).find(n => n.id === 2)?.title).toBe('Keep');
    expect(applyGamificationResult).toHaveBeenCalled();
  });

  it('does not throw when the API fails', async () => {
    apiMock.notes.update.mockRejectedValue(new Error('boom'));
    await expect(updateNote(1, { title: 'x' })).resolves.toBeUndefined();
  });
});

describe('deleteNote', () => {
  beforeEach(() => resetState());

  it('removes the note from the store', async () => {
    notes.set([makeNote({ id: 1 }), makeNote({ id: 2 })]);
    apiMock.notes.delete.mockResolvedValue(undefined);
    await deleteNote(1);
    expect(get(notes).map(n => n.id)).toEqual([2]);
  });

  it('clears currentNote if it was the deleted one', async () => {
    const n = makeNote({ id: 1 });
    notes.set([n]);
    currentNote.set(n);
    apiMock.notes.delete.mockResolvedValue(undefined);
    await deleteNote(1);
    expect(get(currentNote)).toBeNull();
  });

  it('keeps currentNote if it was a different one', async () => {
    const a = makeNote({ id: 1 });
    const b = makeNote({ id: 2 });
    notes.set([a, b]);
    currentNote.set(b);
    apiMock.notes.delete.mockResolvedValue(undefined);
    await deleteNote(1);
    expect(get(currentNote)?.id).toBe(2);
  });
});

describe('selection / bulk operations', () => {
  beforeEach(() => resetState());

  it('toggleNoteSelection adds and removes ids', () => {
    toggleNoteSelection(1);
    expect(get(selectedNoteIds).has(1)).toBe(true);
    toggleNoteSelection(1);
    expect(get(selectedNoteIds).has(1)).toBe(false);
  });

  it('selectAllNotes selects all note ids', () => {
    notes.set([makeNote({ id: 1 }), makeNote({ id: 2 })]);
    selectAllNotes();
    expect(get(selectedNoteIds).size).toBe(2);
  });

  it('clearNoteSelection empties the set', () => {
    selectedNoteIds.set(new Set([1, 2]));
    clearNoteSelection();
    expect(get(selectedNoteIds).size).toBe(0);
  });

  it('deleteSelectedNotes removes selected and clears selection', async () => {
    notes.set([makeNote({ id: 1 }), makeNote({ id: 2 }), makeNote({ id: 3 })]);
    selectedNoteIds.set(new Set([1, 3]));
    apiMock.notes.bulkDelete.mockResolvedValue({ deleted: 2, total: 2 });
    await deleteSelectedNotes();
    expect(get(notes).map(n => n.id)).toEqual([2]);
    expect(get(selectedNoteIds).size).toBe(0);
  });

  it('deleteSelectedNotes does nothing with empty selection', async () => {
    await deleteSelectedNotes();
    expect(apiMock.notes.bulkDelete).not.toHaveBeenCalled();
  });

  it('tagSelectedNotes merges tags into selected notes', async () => {
    notes.set([makeNote({ id: 1, tags: ['a'] }), makeNote({ id: 2, tags: ['b'] })]);
    selectedNoteIds.set(new Set([1]));
    apiMock.notes.bulkTag.mockResolvedValue({ added: 1, notes: 1, tags: ['c'] });
    await tagSelectedNotes(['c']);
    expect(get(notes).find(n => n.id === 1)?.tags).toContain('c');
    expect(get(notes).find(n => n.id === 2)?.tags).not.toContain('c');
  });

  it('untagSelectedNotes removes tags from selected notes', async () => {
    notes.set([makeNote({ id: 1, tags: ['a', 'b'] }), makeNote({ id: 2, tags: ['a'] })]);
    selectedNoteIds.set(new Set([1]));
    apiMock.notes.bulkUntag.mockResolvedValue({ removed: 1, notes: 1, tags: ['a'] });
    await untagSelectedNotes(['a']);
    expect(get(notes).find(n => n.id === 1)?.tags).toEqual(['b']);
    expect(get(notes).find(n => n.id === 2)?.tags).toEqual(['a']);
  });
});

describe('fetchAISuggestions', () => {
  beforeEach(() => resetState());

  it('sets suggestions from the API', async () => {
    apiMock.ai.classify.mockResolvedValue({ suggestions: [{ tag: 'x', confidence: 0.9 }] });
    await fetchAISuggestions(1, 'content', []);
    expect(get(aiSuggestions).length).toBe(1);
  });

  it('clears suggestions on error', async () => {
    aiSuggestions.set([{ tag: 'old', confidence: 0, is_new: false }]);
    apiMock.ai.classify.mockRejectedValue(new Error('boom'));
    await fetchAISuggestions(1, 'content', []);
    expect(get(aiSuggestions)).toEqual([]);
  });
});

// #2283 — offline updateNote/deleteNote used to look up the note only in the
// in-memory list, so edits to notes excluded by the active tag filter,
// pagination, or opened via deep link were silently dropped.
describe('offline edits to notes outside the loaded list (#2283)', () => {
  beforeEach(() => {
    resetState();
    isOnline.set(false);
  });

  it('queues an update for a note only present in the IndexedDB cache', async () => {
    const cached = makeNote({ id: 7, title: 'Cached' });
    notes.set([makeNote({ id: 1, title: 'Listed' })]);
    offlineMock.getAllNotes.mockResolvedValue([makeNote({ id: 1 }), cached]);

    await updateNote(7, { title: 'Edited offline' });

    expect(offlineMock.queueChange).toHaveBeenCalledWith(
      'update',
      expect.objectContaining({ id: 7, title: 'Edited offline' })
    );
    // The note was never in the visible list — nothing to map there.
    expect(get(notes).map((n) => n.id)).toEqual([1]);
  });

  it('queues a delete for a note only present in the IndexedDB cache', async () => {
    const cached = makeNote({ id: 7 });
    notes.set([makeNote({ id: 1 })]);
    offlineMock.getAllNotes.mockResolvedValue([cached]);

    await deleteNote(7);

    expect(offlineMock.queueChange).toHaveBeenCalledWith('delete', cached);
    expect(get(notes).map((n) => n.id)).toEqual([1]);
  });

  it('surfaces a notification instead of silently dropping a truly unknown note', async () => {
    notes.set([makeNote({ id: 1 })]);
    offlineMock.getAllNotes.mockResolvedValue([]);

    await updateNote(99, { title: 'x' });
    await deleteNote(99);

    expect(offlineMock.queueChange).not.toHaveBeenCalled();
    expect(showNotification).toHaveBeenCalledTimes(2);
    expect(get(notifications).some((n) => n.type === 'error')).toBe(true);
  });
});

// #2283 — the IndexedDB fallback in loadNotes returned every cached note,
// ignoring the requested tag, and marked the load complete so a later
// same-tag reload was short-circuited by the lastTag guard.
describe('loadNotes IndexedDB fallback (#2283)', () => {
  beforeEach(() => resetState());

  it('filters the fallback by the requested tag', async () => {
    apiMock.notes.list.mockRejectedValue(new Error('network'));
    offlineMock.getAllNotes.mockResolvedValue([
      makeNote({ id: 1, tags: ['work'] }),
      makeNote({ id: 2, tags: ['personal'] }),
    ]);

    await loadNotes('work', true);

    expect(get(notes).map((n) => n.id)).toEqual([1]);
    expect(get(hasMoreNotes)).toBe(false);
  });

  it('retries the API on the next same-tag load after serving the fallback', async () => {
    apiMock.notes.list.mockRejectedValueOnce(new Error('network'));
    offlineMock.getAllNotes.mockResolvedValue([makeNote({ id: 1, tags: ['work'] })]);
    await loadNotes('work', true);
    expect(get(notes).map((n) => n.id)).toEqual([1]);

    apiMock.notes.list.mockResolvedValue([makeNote({ id: 9, tags: ['work'] })]);
    await loadNotes('work'); // non-forced — must not be short-circuited

    expect(apiMock.notes.list).toHaveBeenCalledTimes(2);
    expect(get(notes).map((n) => n.id)).toEqual([9]);
  });
});

// #2283 — loadMore's `skip` counted offline-created notes with negative temp
// ids, over-shooting the server offset and dropping real notes.
describe('loadMore offset (#2283)', () => {
  beforeEach(() => resetState());

  it('counts only server-persisted notes in the skip offset', async () => {
    apiMock.notes.list.mockResolvedValue([makeNote({ id: 10 }), makeNote({ id: 11 })]);
    await loadNotes(undefined, true);

    notes.set([makeNote({ id: -5, title: 'Offline temp' }), ...get(notes)]);
    hasMoreNotes.set(true);
    apiMock.notes.list.mockResolvedValue([makeNote({ id: 12 })]);

    await loadMore();

    expect(apiMock.notes.list).toHaveBeenLastCalledWith(undefined, 200, 2);
  });
});

// loadMore was reachable only via list-mode scrolling, so vaults with more
// than NOTES_PAGE_SIZE notes stayed truncated in the default tree view. The
// store now drains the remaining pages in the background after page 1.
describe('loadNotes page drain', () => {
  beforeEach(() => resetState());

  it('fetches the remaining pages so notes beyond the first 200 all load', async () => {
    const page1 = Array.from({ length: 200 }, (_, i) => makeNote({ id: i + 1 }));
    const page2 = Array.from({ length: 50 }, (_, i) => makeNote({ id: i + 201 }));
    apiMock.notes.list
      .mockResolvedValueOnce(page1)
      .mockResolvedValueOnce(page2);

    await loadNotes();

    await vi.waitFor(() => {
      expect(get(notes)).toHaveLength(250);
    });
    expect(apiMock.notes.list).toHaveBeenNthCalledWith(2, undefined, 200, 200);
    expect(get(hasMoreNotes)).toBe(false);
  });

  it('stops draining when a page returns fewer than NOTES_PAGE_SIZE notes', async () => {
    const page1 = Array.from({ length: 200 }, (_, i) => makeNote({ id: i + 1 }));
    const page2 = Array.from({ length: 200 }, (_, i) => makeNote({ id: i + 201 }));
    apiMock.notes.list
      .mockResolvedValueOnce(page1)
      .mockResolvedValueOnce(page2)
      .mockResolvedValueOnce([makeNote({ id: 401 })]);

    await loadNotes();

    await vi.waitFor(() => {
      expect(get(notes)).toHaveLength(401);
    });
    expect(apiMock.notes.list).toHaveBeenCalledTimes(3);
    expect(get(hasMoreNotes)).toBe(false);
  });

  it('does not drain when the first page is the only page', async () => {
    apiMock.notes.list.mockResolvedValue([makeNote({ id: 1 })]);

    await loadNotes();
    // Give any stray drain loop a chance to run before asserting.
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(apiMock.notes.list).toHaveBeenCalledTimes(1);
    expect(get(hasMoreNotes)).toBe(false);
  });
});
