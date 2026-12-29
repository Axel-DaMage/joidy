import { writable, get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { browser } from '$app/env';
import { api } from '$lib/api';
import { showNotification } from './notifications';
import { session } from './session';

export interface SyncConflict {
  note_id: number;
  title: string;
  source_path: string;
  local_mtime: string | null;
  remote_mtime: string | null;
  last_synced_at: string | null;
}

export type ConflictResolution = 'keep_local' | 'keep_remote' | 'merge';

interface SyncState {
  conflicts: SyncConflict[];
  loading: boolean;
  lastChecked: number | null;
  /** Note IDs the user has skipped this session — prevents the modal
   *  from re-opening on every navigation (#550 regression). */
  dismissed: Set<number>;
}

const POLL_INTERVAL = 30_000; // 30 seconds

function createSyncStore() {
  const { subscribe, set, update } = writable<SyncState>({
    conflicts: [],
    loading: false,
    lastChecked: null,
    dismissed: new Set(),
  });

  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let checking = false;
  // Conflicts already notified about — a fresh toast every 30s poll while
  // unresolved conflicts lingered was toast spam; the modal already
  // surfaces the state (#1548).
  let notifiedConflictIds = new Set<number>();

  async function checkConflicts(): Promise<void> {
    // Skip while hidden (no point polling a background tab) and never stack
    // overlapping checks if a request outlives the poll interval (#1305).
    if (checking) return;
    if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return;
    checking = true;
    update(s => ({ ...s, loading: true }));
    try {
      // Silent: a 30s background poll must not re-toast network errors on
      // every tick while the API is unreachable (#2285, same as #1545).
      const data = await api.sync.conflicts({ silent: true });
      update(s => ({
        ...s,
        conflicts: data.conflicts,
        loading: false,
        lastChecked: Date.now(),
      }));

      // Notify only when new conflicts appear — re-polling the same set
      // must not re-toast every interval.
      const currentIds = new Set(data.conflicts.map((c) => c.note_id));
      const newConflicts = data.conflicts.filter((c) => !notifiedConflictIds.has(c.note_id));
      if (newConflicts.length > 0) {
        showNotification(
          get(t)('conflict.pending', { values: { count: newConflicts.length } }),
          'info'
        );
      }
      notifiedConflictIds = currentIds;
    } catch {
      update(s => ({ ...s, loading: false }));
    } finally {
      checking = false;
    }
  }

  async function resolveConflict(
    noteId: number,
    resolution: ConflictResolution,
    mergedContent?: string
  ): Promise<boolean> {
    // 'merge' without content posts a malformed request — refuse it
    // client-side (#2151). The modal already gates its resolve button the
    // same way; this is the store-level backstop.
    if (resolution === 'merge' && !mergedContent?.trim()) {
      showNotification(get(t)('conflict.resolveError'), 'error');
      return false;
    }
    try {
      await api.sync.resolve(noteId, resolution, mergedContent);
      update(s => ({
        ...s,
        conflicts: s.conflicts.filter(c => c.note_id !== noteId),
      }));
      showNotification(get(t)('conflict.resolved'), 'success');
      return true;
    } catch {
      showNotification(get(t)('conflict.resolveError'), 'error');
      return false;
    }
  }

  function startPolling(): void {
    if (pollTimer) return;
    checkConflicts();
    pollTimer = setInterval(checkConflicts, POLL_INTERVAL);
  }

  function stopPolling(): void {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function reset(): void {
    set({ conflicts: [], loading: false, lastChecked: null, dismissed: new Set() });
    notifiedConflictIds = new Set();
  }

  // Start/stop polling with the session lifecycle so in-session logins start
  // conflict polling without a reload and logout tears it down (#1305 —
  // mirrors the achievements.ts session.subscribe pattern).
  if (browser) {
    session.subscribe((s) => {
      if (s) startPolling();
      else {
        stopPolling();
        reset();
      }
    });
  }

  /** Mark a conflict as dismissed so the modal doesn't re-open on
   *  subsequent navigations within the same session (#550). */
  function dismissConflict(noteId: number): void {
    update(s => ({
      ...s,
      dismissed: new Set([...s.dismissed, noteId]),
    }));
  }

  return {
    subscribe,
    checkConflicts,
    resolveConflict,
    dismissConflict,
    startPolling,
    stopPolling,
    reset,
  };
}

export const syncStore = createSyncStore();
