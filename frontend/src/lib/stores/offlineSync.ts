/**
 * Offline sync store — manages online/offline status, the outbox queue, and
 * background sync of pending changes.
 */
import { writable, get } from 'svelte/store';
import { browser } from '$app/env';
import { t } from 'svelte-i18n';
import { api, type Note } from '$lib/api';
import {
  openDB,
  getAllNotes,
  putNote,
  putNotes,
  deleteNote,
  addToOutbox,
  getOutbox,
  removeFromOutbox,
  updateOutboxChange,
  setMeta,
  getMeta,
  type OutboxChange,
} from '$lib/utils/indexedDB';
import { logger } from '$lib/utils/logger';
import { markNoteLocallySaved } from '$lib/utils/localNoteEcho';
import { showNotification } from './notifications';
import { SESSION_RESET_EVENT } from './session';
import { isOnline } from './connection';

export type SyncStatus = 'idle' | 'syncing' | 'error' | 'offline';

// Single source of truth for connectivity: two separate `isOnline` stores
// (here and in stores/connection) listened on their own online/offline
// handlers and could diverge (#2152). This store re-exports the connection
// store's flag; initOfflineSync keeps setting it so the flag stays correct
// even if initConnectionStore never ran.
export { isOnline };
export const pendingChanges = writable(0);
export const syncStatus = writable<SyncStatus>('idle');

// The outbox is dropped with the rest of IndexedDB on session reset (logout /
// 401) — clear the counters so no stale "N pending" badge leaks (#1325).
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    pendingChanges.set(0);
    syncStatus.set('idle');
  });
}

const MAX_RETRIES = 5;
let syncTimer: ReturnType<typeof setInterval> | null = null;
let initialized = false;

// Re-entrancy guard for processOutbox (#2282). A dedicated flag — not the
// syncStatus store — because external writers (the session-reset listener,
// the `online` handler in initOfflineSync) can reset syncStatus mid-flush
// and reopen the race. It is set synchronously before the first await so
// two overlapping triggers can never both read "not flushing".
let flushing = false;

// Offline-created notes get a temporary negative id (-Date.now()) until the
// outbox `create` is synced and the server assigns the real id. The notes
// store registers a handler here so it can swap the id in memory (avoiding a
// circular import: stores/notes already imports this module) (#1304).
// eslint-disable-next-line no-unused-vars -- type-position param name is documentation
type TempIdRemapHandler = (tempId: number, realNote: Note) => void;
let tempIdRemapHandler: TempIdRemapHandler | null = null;

export function onTempIdRemap(handler: TempIdRemapHandler): void {
  tempIdRemapHandler = handler;
}

/** Refreshes the pending change count from the outbox. */
export async function refreshPendingCount(): Promise<void> {
  if (!browser) return;
  try {
    const outbox = await getOutbox();
    pendingChanges.set(outbox.length);
  } catch {
    /* ignore */
  }
}

/**
 * Processes pending changes in the outbox in FIFO order. For each change it
 * calls the appropriate API endpoint and removes the entry on success. On
 * failure the entry's retry count is incremented and retained.
 */
export async function processOutbox(): Promise<void> {
  if (!browser) return;
  // The flag is checked AND set before the first await — the old syncStatus
  // check ran before `await getOutbox()` but only set 'syncing' after it, so
  // two overlapping triggers (background timer + online event + SW message +
  // forceSync) both passed the guard and replayed the same outbox, doubling
  // creates/updates/deletes (#2282).
  if (flushing) return;
  flushing = true;
  try {
    if (!navigator.onLine) {
      syncStatus.set('offline');
      return;
    }

    let outbox: OutboxChange[];
    try {
      outbox = await getOutbox();
    } catch (e) {
      logger.error('[offlineSync] Failed to read outbox:', e);
      syncStatus.set('error');
      return;
    }

    if (outbox.length === 0) {
      syncStatus.set('idle');
      pendingChanges.set(0);
      return;
    }

    syncStatus.set('syncing');

    let hadError = false;
    for (const change of outbox) {
      if (change.id === undefined) continue;
      // Connectivity may have dropped mid-flush: stop instead of burning a
      // retry slot on every remaining entry (#2147).
      if (!navigator.onLine) break;
      try {
        switch (change.type) {
          case 'create': {
            const result = await api.notes.create({
              title: change.note.title,
              content: change.note.content,
              tags: change.note.tags,
              source_path: change.note.source_path ?? undefined,
            });
            // The flush replays a change this client queued — silence the WS
            // broadcast echo of it (#1947).
            markNoteLocallySaved(result.id);
            const tempId = change.note.id;
            await putNote(result);
            if (tempId < 0 && tempId !== result.id) {
              // The note was created offline with a temp id: drop the temp
              // cache copy (otherwise it duplicates on next load) and retarget
              // queued changes still pointing at the temp id — an update/delete
              // against a negative id 404s and is dropped after MAX_RETRIES,
              // silently losing the user's edits (#1304).
              await deleteNote(tempId);
              for (const later of outbox) {
                if (later.id !== change.id && later.note.id === tempId) {
                  later.note = { ...later.note, id: result.id };
                  await updateOutboxChange(later);
                }
              }
              tempIdRemapHandler?.(tempId, result);
            }
            break;
          }
          case 'update': {
            const result = await api.notes.update(change.note.id, {
              title: change.note.title,
              content: change.note.content,
              tags: change.note.tags,
            });
            markNoteLocallySaved(change.note.id);
            await putNote(result);
            break;
          }
          case 'delete': {
            await api.notes.delete(change.note.id);
            await deleteNote(change.note.id);
            break;
          }
        }
        await removeFromOutbox(change.id);
      } catch (e) {
        hadError = true;
        logger.warn(`[offlineSync] Failed to process change ${change.id} (${change.type}):`, e);
        const retries = (change.retries ?? 0) + 1;
        if (retries >= MAX_RETRIES) {
          logger.error(`[offlineSync] Dropping change ${change.id} after ${retries} retries`);
          await removeFromOutbox(change.id);
        } else {
          // Persist the incremented counter — keeping it only in memory reset
          // it to 0 on every pass, so a poisoned change retried forever and
          // MAX_RETRIES was dead code (#2147).
          await updateOutboxChange({ ...change, retries });
        }
        // Skip past the failed change: one poisoned entry must not
        // head-of-line block every later queued edit (#2147).
        continue;
      }
    }
  
    await refreshPendingCount();
  
    if (hadError) {
      syncStatus.set('error');
    } else {
      syncStatus.set('idle');
      await setMeta('lastSyncAt', Date.now());
    }
  } catch (e) {
    // A durable-layer throw (IDB put/delete/outbox write) escapes the
    // per-change catch — surface it as an error state instead of leaving
    // syncStatus stuck on 'syncing' (#2282).
    syncStatus.set('error');
    throw e;
  } finally {
    flushing = false;
  }
}

/** Manually triggers outbox processing. */
export async function forceSync(): Promise<void> {
  if (!browser) return;
  if (!navigator.onLine) {
    syncStatus.set('offline');
    return;
  }
  await processOutbox();
}

/**
 * Collapses a new change against entries already queued for the same note so
 * a long offline session doesn't append a full-snapshot `update` per
 * autosave (#2147):
 *   update + queued update → keep the latest snapshot only
 *   update + queued create → fold the snapshot into the create
 *   update + queued delete → the delete supersedes: drop the update (#2283)
 *   delete + queued create → the note never reached the server: drop both
 *   delete + queued update → the delete supersedes the updates
 * Returns:
 *   'append'    — queue the change as a new outbox entry and apply the cache
 *                 write normally
 *   'coalesced' — the change was folded into existing entries; the note is
 *                 still alive so the IndexedDB cache write must proceed
 *   'dropped'   — a queued delete already removes the note: skip both the
 *                 outbox entry and the cache write. Re-putting the note would
 *                 resurrect it in IndexedDB, and an appended update would 404
 *                 on flush and be dropped after MAX_RETRIES (#2283).
 */
async function coalesceOutboxEntry(
  type: 'create' | 'update' | 'delete',
  note: Note
): Promise<'append' | 'coalesced' | 'dropped'> {
  const outbox = await getOutbox();
  const queued = outbox.filter((c) => c.note.id === note.id);
  if (queued.length === 0) return 'append';

  if (type === 'update') {
    const create = queued.find((c) => c.type === 'create');
    if (create) {
      await updateOutboxChange({ ...create, note });
      return 'coalesced';
    }
    if (queued.some((c) => c.type === 'delete')) {
      return 'dropped';
    }
    const updates = queued.filter((c) => c.type === 'update');
    if (updates.length > 0) {
      // Fold into the newest queued update; drop any older duplicates.
      const latest = updates[updates.length - 1];
      await updateOutboxChange({ ...latest, note });
      for (const stale of updates.slice(0, -1)) {
        if (stale.id !== undefined) await removeFromOutbox(stale.id);
      }
      return 'coalesced';
    }
    return 'append';
  }

  if (type === 'delete') {
    const hasCreate = queued.some((c) => c.type === 'create');
    // A delete makes every queued update for the note moot.
    for (const update of queued.filter((c) => c.type === 'update')) {
      if (update.id !== undefined) await removeFromOutbox(update.id);
    }
    if (hasCreate) {
      // Created and deleted while offline — nothing ever reached the
      // server, so the whole queue for this note evaporates.
      for (const create of queued.filter((c) => c.type === 'create')) {
        if (create.id !== undefined) await removeFromOutbox(create.id);
      }
      return 'coalesced';
    }
    return 'append';
  }

  return 'append';
}

/**
 * Queues a change in the outbox and updates the IndexedDB cache so the UI
 * reflects the change immediately even while offline.
 *
 * Throws when the change could not be durably queued (e.g. IndexedDB quota)
 * — callers must keep the optimistic update unapplied / surface the error,
 * otherwise the edit exists in no durable layer and silently vanishes on
 * reload, indistinguishable from a successful save (#2147). The failure is
 * also surfaced to the user as an error toast.
 */
export async function queueChange(
  type: 'create' | 'update' | 'delete',
  note: Note
): Promise<void> {
  if (!browser) return;
  try {
    await openDB();
    const outcome = await coalesceOutboxEntry(type, note);
    if (outcome === 'append') {
      await addToOutbox({ type, note, timestamp: Date.now(), retries: 0 });
    }
    if (type === 'delete') {
      await deleteNote(note.id);
    } else if (outcome !== 'dropped') {
      // 'dropped' = update superseded by a queued delete — the note must stay
      // deleted in IndexedDB too (#2283).
      await putNote(note);
    }
    await refreshPendingCount();
    try {
      if ('serviceWorker' in navigator && navigator.serviceWorker.controller) {
        navigator.serviceWorker.controller.postMessage({ type: 'joidy:register-sync' });
      }
    } catch {
      /* SW registration is best-effort — the change is already durable */
    }
  } catch (e) {
    logger.error('[offlineSync] Failed to queue change:', e);
    showNotification(get(t)('sync.offlineQueueError'), 'error');
    throw e;
  }
}

function startBackgroundSync(): void {
  if (!browser) return;
  if (syncTimer) return;
  syncTimer = setInterval(() => {
    if (navigator.onLine && get(pendingChanges) > 0) {
      processOutbox().catch((e) => logger.error('[offlineSync] background sync failed:', e));
    }
  }, 30_000);
}

function stopBackgroundSync(): void {
  if (syncTimer) {
    clearInterval(syncTimer);
    syncTimer = null;
  }
}

/**
 * Initializes offline sync: sets up online/offline listeners, loads the
 * pending count, and starts the background sync timer. Safe to call once.
 * Returns a cleanup function.
 */
export function initOfflineSync(): () => void {
  if (!browser) return () => {};
  if (initialized) return () => {};
  initialized = true;

  const updateStatus = () => {
    const online = navigator.onLine;
    isOnline.set(online);
    if (online) {
      syncStatus.set('idle');
      processOutbox().catch((e) =>
        logger.error('[offlineSync] post-online sync failed:', e)
      );
    } else {
      syncStatus.set('offline');
    }
  };

  isOnline.set(navigator.onLine);
  if (!navigator.onLine) syncStatus.set('offline');

  refreshPendingCount().catch(() => {});
  startBackgroundSync();

  window.addEventListener('online', updateStatus);
  window.addEventListener('offline', updateStatus);

  const handleSWMessage = (event: MessageEvent) => {
    if (event.data?.type === 'joidy:sync') {
      forceSync().catch((e) => logger.error('[offlineSync] SW-triggered sync failed:', e));
    }
  };
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', handleSWMessage);
  }

  return () => {
    stopBackgroundSync();
    window.removeEventListener('online', updateStatus);
    window.removeEventListener('offline', updateStatus);
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.removeEventListener('message', handleSWMessage);
    }
    initialized = false;
  };
}

export { getAllNotes, putNote, putNotes, deleteNote, getMeta, setMeta };
