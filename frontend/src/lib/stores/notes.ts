import { writable, get } from 'svelte/store';
import { browser } from '$app/env';
import { t } from 'svelte-i18n';
import { api, type Note, type AISuggestion } from '$lib/api';
import { applyGamificationResult } from './gamification';
import { markNoteLocallySaved } from '$lib/utils/localNoteEcho';
import { logger } from '$lib/utils/logger';
import { showNotification } from './notifications';
import { SESSION_RESET_EVENT } from './session';
import {
  isOnline as offlineIsOnline,
  queueChange,
  getAllNotes,
  putNote,
  putNotes,
  deleteNote as idbDeleteNote,
  onTempIdRemap,
} from './offlineSync';

export const notes        = writable<Note[]>([]);
export const currentNote  = writable<Note | null>(null);
export const aiSuggestions = writable<AISuggestion[]>([]);
export const notesLoading  = writable(false);
export const notesLoadedOnce = writable(false);
export const selectedNoteIds = writable<Set<number>>(new Set());
export const bulkMode = writable(false);
export const hasMoreNotes = writable(false);
export const loadingMore = writable(false);

let notesLoaded = false;
let lastTag: string | undefined = undefined;
let pendingLoad = false;
// Latest load request dropped while another load was in flight — re-run
// when it finishes so a different tag (or a forced refresh) is never
// silently swallowed (#2152).
let queuedLoad: { tag?: string; force: boolean } | null = null;
let cacheLoadDone = false;

// When an offline `create` is synced, its temp (negative) id is remapped to
// the real server id. Update the in-memory stores so the note doesn't
// duplicate and subsequent edits/deletes target the real id (#1304).
onTempIdRemap((tempId, realNote) => {
  notes.update((ns) => ns.map((n) => (n.id === tempId ? realNote : n)));
  currentNote.update((n) => (n && n.id === tempId ? realNote : n));
  selectedNoteIds.update((s) =>
    s.has(tempId) ? new Set(Array.from(s, (i) => (i === tempId ? realNote.id : i))) : s
  );
});

/** Page size for paginated note fetching. */
const NOTES_PAGE_SIZE = 200;

const CACHE_KEY = 'joidy_notes_cache';

function saveNotesCache(data: Note[]) {
  if (!browser) return;
  // Serializing ~200 notes is synchronous main-thread work; defer it to idle
  // time so WS-triggered refetches don't stall navigation (#1494).
  const write = () => {
    try {
      sessionStorage.setItem(CACHE_KEY, JSON.stringify({ data, ts: Date.now() }));
    } catch {
      /* storage unavailable/full — snapshot is best-effort */
    }
  };
  if ('requestIdleCallback' in window) {
    window.requestIdleCallback(write, { timeout: 2000 });
  } else {
    setTimeout(write, 0);
  }
}

function loadNotesCache(): Note[] | null {
  if (!browser) return null;
  try {
    const raw = sessionStorage.getItem(CACHE_KEY);
    if (!raw) return null;
    const cached = JSON.parse(raw);
    if (!cached.data || !Array.isArray(cached.data)) return null;
    if (Date.now() - cached.ts > 300000) return null;
    return cached.data;
  } catch {
    return null;
  }
}

export async function loadNotes(tag?: string, force = false): Promise<void> {
  if (pendingLoad) {
    // A same-tag non-forced call is covered by the in-flight load; anything
    // else (different tag, force) must not be dropped — the list would show
    // tagA data while the UI believes it filtered to tagB (#2152).
    if (force || tag !== lastTag) queuedLoad = { tag, force };
    return;
  }
  if (!force && notesLoaded && get(notes).length > 0 && lastTag === tag) {
    // A previous drain may have been interrupted (offline, navigation) —
    // resume it if pages remain unfetched.
    if (get(hasMoreNotes)) void drainRemainingNotes();
    return;
  }
  
  if (!force && !cacheLoadDone) {
    const cached = loadNotesCache();
    if (cached && cached.length > 0) {
      notes.set(cached);
      notesLoaded = true;
      cacheLoadDone = true;
    }
  }
  
  pendingLoad = true;
  notesLoading.set(get(notes).length === 0);
  lastTag = tag;

  try {
    const data = await api.notes.list(tag, NOTES_PAGE_SIZE, 0);
    notes.set(data);
    hasMoreNotes.set(data.length >= NOTES_PAGE_SIZE);
    saveNotesCache(data);
    notesLoaded = true;
    cacheLoadDone = true;
    notesLoadedOnce.set(true);
    // Persist fetched notes into IndexedDB for offline access.
    if (browser) {
      putNotes(data).catch(() => {});
    }
    // Page 1 paints immediately; the remaining pages stream in behind it so
    // the tree, search and counters see the full set — loadMore lost its only
    // caller when the list view was removed (#2535), which left vaults with
    // >NOTES_PAGE_SIZE notes permanently truncated.
    void drainRemainingNotes();
  } catch (e) {
    logger.error('[notes] Failed to load:', e);
    // The load did NOT produce authoritative data — leave `notesLoaded` false
    // so a later non-forced loadNotes(sameTag) retries the API instead of
    // being short-circuited by the lastTag guard (#2283).
    notesLoaded = false;
    // Fallback to IndexedDB cache when the API is unreachable. The requested
    // tag filter must still apply — the server filters by Tag.name
    // (lowercased) — otherwise a filtered view silently shows every cached
    // note (#2283).
    if (browser) {
      try {
        const cached = await getAllNotes();
        if (cached.length > 0) {
          const filtered = tag
            ? cached.filter((n) =>
                n.tags.some((noteTag) => noteTag.toLowerCase() === tag.toLowerCase())
              )
            : cached;
          notes.set(filtered);
          hasMoreNotes.set(false);
          cacheLoadDone = true;
          notesLoadedOnce.set(true);
        }
      } catch (cacheErr) {
        logger.error('[notes] IndexedDB fallback failed:', cacheErr);
      }
    }
  } finally {
    notesLoading.set(false);
    pendingLoad = false;
    if (queuedLoad) {
      const next = queuedLoad;
      queuedLoad = null;
      await loadNotes(next.tag, next.force);
    }
  }
}

/**
 * Fetch the next page of notes (using `skip`) and append them to the existing
 * list. Resolves the "silent cap at 1000" issue (#648) by letting users load
 * older notes on demand.
 */
export async function loadMore(): Promise<void> {
  if (get(loadingMore) || !get(hasMoreNotes)) return;
  loadingMore.set(true);
  try {
    // Offline-created notes carry negative temp ids that don't exist
    // server-side — counting them in `skip` over-shoots the offset and drops
    // real server notes until a full reload (#2283).
    const skip = get(notes).filter((n) => n.id > 0).length;
    const data = await api.notes.list(lastTag, NOTES_PAGE_SIZE, skip);
    if (data.length > 0) {
      // Append, de-duplicating by id in case of overlap.
      const existingIds = new Set(get(notes).map((n) => n.id));
      const fresh = data.filter((n) => !existingIds.has(n.id));
      notes.update((ns) => [...ns, ...fresh]);
      if (browser) {
        putNotes(fresh).catch(() => {});
      }
    }
    hasMoreNotes.set(data.length >= NOTES_PAGE_SIZE);
  } catch (e) {
    logger.error('[notes] Failed to load more:', e);
    hasMoreNotes.set(false);
  } finally {
    loadingMore.set(false);
  }
}

// Serial guard: only one drain loop at a time — a forced reload landing
// mid-drain re-triggers drainRemainingNotes and must not start a second
// loop racing loadMore's in-flight guard.
let drainInFlight = false;
// Safety bound (~20k notes) so a pathological API can't loop forever.
const MAX_DRAIN_PAGES = 100;

/**
 * Fetch every remaining page after the first one so the store holds the
 * complete note set. Fire-and-forget: the first page already rendered, the
 * rest append incrementally via loadMore (which de-dupes by id).
 */
async function drainRemainingNotes(): Promise<void> {
  if (drainInFlight) return;
  drainInFlight = true;
  try {
    let fetched = 0;
    while (get(hasMoreNotes) && fetched < MAX_DRAIN_PAGES) {
      if (get(loadingMore)) {
        // A scroll-triggered page fetch is in flight — wait for it instead
        // of spinning on loadMore's in-flight early-return.
        await new Promise((resolve) => setTimeout(resolve, 100));
        continue;
      }
      await loadMore();
      fetched++;
    }
  } finally {
    drainInFlight = false;
  }
}

// Temp ids for offline-created notes must be unique even within the same
// millisecond — `-Date.now()` alone collides on rapid creates, and the
// outbox remap could then retarget the wrong queued changes (#2147).
let lastTempId = 0;
function nextTempId(): number {
  lastTempId = Math.max(Date.now(), lastTempId + 1);
  return -lastTempId;
}

export async function createNote(title: string, content: string, tags: string[], sourcePath?: string | null, xpAnchor?: { x: number; y: number }): Promise<Note | null> {
  // When offline, queue the change instead of failing.
  if (browser && !get(offlineIsOnline)) {
    try {
      const tempNote: Note = {
        id: nextTempId(),
        title,
        content,
        source: 'manual',
        source_path: sourcePath ?? null,
        tags,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      // Queue first, then apply the optimistic update: if queueChange
      // throws (IndexedDB quota) the note exists in no durable layer and
      // must NOT appear in the visible store as if it had saved (#2147).
      await queueChange('create', tempNote);
      notes.update((ns) => [tempNote, ...ns]);
      return tempNote;
    } catch (e) {
      logger.error('[notes] Failed to queue create while offline:', e);
      return null;
    }
  }

  try {
    const result = await api.notes.create({ title, content, tags, source_path: sourcePath ?? undefined });
    // The server broadcasts note_updated/note_created back to this client too —
    // mark the id so the WS echo of our own save stays toast-silent (#1947).
    markNoteLocallySaved(result.id);
    // Creation is idempotent by source_path on the backend (#1099): a dedup
    // response returns an already-listed note, so upsert by id instead of
    // pushing a duplicate row into the list.
    notes.update((ns) =>
      ns.some((n) => n.id === result.id)
        ? ns.map((n) => (n.id === result.id ? result : n))
        : [result, ...ns]
    );
    applyGamificationResult(result.gamification, xpAnchor?.x, xpAnchor?.y);
    if (browser) putNote(result).catch(() => {});
    return result;
  } catch (e) {
    logger.error('[notes] Failed to create:', e);
    return null;
  }
}

// Offline edits/deletes looked up the note only in the in-memory list, so a
// note open via `currentNote`/deep link or excluded by the active tag
// filter / pagination silently dropped the change with 'unknown note' (#2283).
// Fall back to the IndexedDB cache, which holds every note ever loaded.
async function findOfflineNote(id: number): Promise<Note | null> {
  const listed = get(notes).find((n) => n.id === id);
  if (listed) return listed;
  const open = get(currentNote);
  if (open?.id === id) return open;
  const cached = await getAllNotes();
  return cached.find((n) => n.id === id) ?? null;
}

export async function updateNote(id: number, data: Partial<{ title: string; content: string; tags: string[]; source_path: string | null }>): Promise<void> {
  // When offline, queue the change instead of failing.
  if (browser && !get(offlineIsOnline)) {
    try {
      const existing = await findOfflineNote(id);
      if (!existing) {
        logger.error('[notes] Cannot update unknown note while offline:', id);
        showNotification(get(t)('sync.offlineQueueError'), 'error');
        return;
      }
      const updated: Note = {
        ...existing,
        title: data.title ?? existing.title,
        content: data.content ?? existing.content,
        tags: data.tags ?? existing.tags,
        source_path: data.source_path !== undefined ? data.source_path : existing.source_path,
        updated_at: new Date().toISOString(),
      };
      // Queue before mutating the visible store so a failed queueChange
      // leaves no phantom edit (#2147).
      await queueChange('update', updated);
      notes.update((ns) => ns.map((n) => (n.id === id ? updated : n)));
      currentNote.update((n) => (n?.id === id ? updated : n));
    } catch (e) {
      logger.error('[notes] Failed to queue update while offline:', e);
    }
    return;
  }

  try {
    const result = await api.notes.update(id, data);
    markNoteLocallySaved(id);
    notes.update(ns => ns.map(n => (n.id === id ? result : n)));
    applyGamificationResult(result.gamification);
    if (browser) putNote(result).catch(() => {});
  } catch (e) {
    logger.error('[notes] Failed to update:', e);
  }
}

export async function deleteNote(id: number): Promise<void> {
  // When offline, queue the change instead of failing.
  if (browser && !get(offlineIsOnline)) {
    try {
      const existing = await findOfflineNote(id);
      if (!existing) {
        logger.error('[notes] Cannot delete unknown note while offline:', id);
        showNotification(get(t)('sync.offlineQueueError'), 'error');
        return;
      }
      // Queue before mutating the visible store so a failed queueChange
      // leaves no phantom delete (#2147).
      await queueChange('delete', existing);
      notes.update((ns) => ns.filter((n) => n.id !== id));
      currentNote.update((n) => (n?.id === id ? null : n));
    } catch (e) {
      logger.error('[notes] Failed to queue delete while offline:', e);
    }
    return;
  }

  try {
    await api.notes.delete(id);
    notes.update(ns => ns.filter(n => n.id !== id));
    currentNote.update(n => (n?.id === id ? null : n));
    if (browser) idbDeleteNote(id).catch(() => {});
  } catch (e) {
    logger.error('[notes] Failed to delete:', e);
  }
}

export function toggleNoteSelection(id: number) {
  selectedNoteIds.update(s => {
    const next = new Set(s);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });
}

export function selectAllNotes() {
  selectedNoteIds.update(() => new Set(get(notes).map(n => n.id)));
}

export function clearNoteSelection() {
  selectedNoteIds.update(() => new Set());
}

export async function deleteSelectedNotes(): Promise<void> {
  const ids = Array.from(get(selectedNoteIds));
  if (ids.length === 0) return;
  // Offline the bulk endpoints would throw and lose the change — queue one
  // outbox delete per note instead so they replay on reconnect (#2147).
  if (browser && !get(offlineIsOnline)) {
    for (const id of ids) {
      await deleteNote(id);
    }
    clearNoteSelection();
    return;
  }
  try {
    await api.notes.bulkDelete(ids);
    notes.update(ns => ns.filter(n => !ids.includes(n.id)));
    currentNote.update(n => (n && ids.includes(n.id)) ? null : n);
    clearNoteSelection();
  } catch (e) {
    logger.error('[notes] Failed to bulk delete:', e);
  }
}

export async function tagSelectedNotes(tags: string[]): Promise<void> {
  const ids = Array.from(get(selectedNoteIds));
  if (ids.length === 0 || tags.length === 0) return;
  // Offline: queue a per-note update carrying the merged tag set (#2147).
  if (browser && !get(offlineIsOnline)) {
    for (const id of ids) {
      const existing = get(notes).find(n => n.id === id);
      if (!existing) continue;
      await updateNote(id, { tags: [...new Set([...existing.tags, ...tags])] });
    }
    return;
  }
  try {
    await api.notes.bulkTag(ids, tags);
    notes.update(ns => ns.map(n => ids.includes(n.id) ? { ...n, tags: [...new Set([...n.tags, ...tags])] } : n));
  } catch (e) {
    logger.error('[notes] Failed to bulk tag:', e);
  }
}

export async function untagSelectedNotes(tags: string[]): Promise<void> {
  const ids = Array.from(get(selectedNoteIds));
  if (ids.length === 0 || tags.length === 0) return;
  const tagSet = new Set(tags.map(t => t.toLowerCase().trim()));
  // Offline: queue a per-note update carrying the filtered tag set (#2147).
  if (browser && !get(offlineIsOnline)) {
    for (const id of ids) {
      const existing = get(notes).find(n => n.id === id);
      if (!existing) continue;
      await updateNote(id, { tags: existing.tags.filter(t => !tagSet.has(t.toLowerCase().trim())) });
    }
    return;
  }
  try {
    await api.notes.bulkUntag(ids, tags);
    notes.update(ns => ns.map(n => ids.includes(n.id) ? { ...n, tags: n.tags.filter(t => !tagSet.has(t.toLowerCase().trim())) } : n));
  } catch (e) {
    logger.error('[notes] Failed to bulk untag:', e);
  }
}

export async function fetchAISuggestions(noteId: number, content: string, existingTags: string[]): Promise<void> {
  try {
    const result = await api.ai.classify(noteId, content, existingTags);
    aiSuggestions.set(result.suggestions ?? []);
  } catch {
    aiSuggestions.set([]);
  }
}

/** Returns the first note matching the title or path (case insensitive) */
export function findNoteByTitle(title: string): Note | undefined {
  let found: Note | undefined;
  const clean = title.toLowerCase().trim();
  notes.subscribe(ns => {
    found = ns.find(n => 
      n.title.toLowerCase().trim() === clean ||
      (n.source_path && n.source_path.toLowerCase().includes(clean))
    );
  })();
  return found;
}

// Drop all note state when the session resets (logout / 401) so the next
// user on the same browser profile never sees the previous notes (#1305).
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    notes.set([]);
    currentNote.set(null);
    aiSuggestions.set([]);
    selectedNoteIds.set(new Set());
    bulkMode.set(false);
    hasMoreNotes.set(false);
    loadingMore.set(false);
    notesLoadedOnce.set(false);
    notesLoaded = false;
    cacheLoadDone = false;
    lastTag = undefined;
    queuedLoad = null;
    drainInFlight = false;
  });
}

