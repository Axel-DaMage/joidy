import { writable } from 'svelte/store';
import { browser } from '$app/env';
import { api } from '$lib/api';
import { getToken, SESSION_RESET_EVENT } from '$lib/stores/session';
import { logger } from './logger';
import type { ClockStyleId } from './clock';

export interface UserSettings {
  appearance?: {
    clockStyle?: ClockStyleId;
  };
  dashboard?: {
    moduleId?: string;
    panelWidth?: number;
    activityTab?: 'github' | 'recent-notes';
    githubFilter?: string;
    githubType?: string;
    githubState?: string;
    githubSearch?: string;
  };
  pomodoro?: {
    workMins?: number;
    breakMins?: number;
  };
  notesUi?: {
    panelWidth?: number;
    sortMode?: string;
    viewMode?: 'tree' | 'list';
    allCollapsed?: boolean;
    collapsedPaths?: string[];
    search?: string;
    selectedNoteId?: number | null;
    treeScrollTop?: number;
    listScrollTop?: number;
  };
  streaksUi?: {
    panelWidth?: number;
    /** Last streak open in the detail panel (#1504). */
    selectedId?: number | null;
    /** Whether the archived list was being viewed (#1504). */
    showArchived?: boolean;
  };
  goalsUi?: {
    pinnedGoalIds?: number[];
    editorFilter?: string | null;
    editorContextFilter?: string | null;
    editorSearch?: string;
    /** History-tab state filter (#1669). */
    historyState?: 'ALL' | 'COMPLETED' | 'FAILED' | 'CANCELLED';
    /** History-tab single-goal filter; null = all goals. */
    historyGoalId?: number | null;
    /** History-tab window in days (7|30|90|365); 0 = all time. */
    historyRangeDays?: number;
  };
  statusBarUi?: {
    showAssignedIssues?: boolean;
    showAssignedPRs?: boolean;
  };
  executionUi?: {
    /** Sacred-calendar picker selection (#1201); null = all calendars. */
    calendarId?: string | null;
    /** Visibility toggles for the execution-mode detail rail (undefined = on). */
    showQueue?: boolean;
    showCalendar?: boolean;
    showNotes?: boolean;
    /** Whether the linked-note editor body is expanded (undefined = open). */
    notesExpanded?: boolean;
  };
  analyticsUi?: {
    /** Active slide of the analytics page carousel (#1499). */
    slide?: number;
    /** Global analysis window in days (90 | 180 | 365) — applies to every slide. */
    rangeDays?: number;
    /** Whether the "how it's calculated" note is expanded. */
    methodOpen?: boolean;
  };
  calendarUi?: {
    /** Shared calendar view mode (#1660): month grid, week board or agenda. */
    view?: 'month' | 'week' | 'agenda';
    /** Per-layer visibility toggles for the unified calendar (#1660). */
    layers?: {
      planning?: boolean;
      tasks?: boolean;
      google?: boolean;
      streaks?: boolean;
      notes?: boolean;
    };
    /** Day-cell chip density: compact (2 chips), comfortable (5), full (all). */
    density?: 'compact' | 'comfortable' | 'full';
  };
  editorUi?: {
    /** Vim-style modal editing in the note editor (#1666); default off. */
    vimMode?: boolean;
  };
}

const KEY = 'joidy-user-settings-v1';

const CACHE_KEYS = {
  notes: 'joidy_data_notes',
  streaks: 'joidy_data_streaks',
  goals: 'joidy_data_goals',
  stats: 'joidy_data_stats',
  tags: 'joidy_data_tags',
} as const;

export function getCachedData<T>(key: keyof typeof CACHE_KEYS): T | null {
  if (typeof sessionStorage === 'undefined') return null;
  try {
    const raw = sessionStorage.getItem(CACHE_KEYS[key]);
    if (!raw) return null;
    const cached = JSON.parse(raw) as { data: T; ts: number };
    if (Date.now() - cached.ts > 300000) return null;
    return cached.data;
  } catch {
    return null;
  }
}

export function setCachedData<T>(key: keyof typeof CACHE_KEYS, data: T): void {
  if (typeof sessionStorage === 'undefined') return;
  try {
    sessionStorage.setItem(CACHE_KEYS[key], JSON.stringify({ data, ts: Date.now() }));
  } catch {}
}

export function loadUserSettings(): UserSettings {
  if (typeof localStorage === 'undefined') return {};
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as UserSettings;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

/**
 * Deep-merge `overlay` into `base`, one level per section (plus
 * `calendarUi.layers`). Fields defined in `overlay` win; fields it leaves
 * undefined keep their `base` value. Shared by `patchUserSettings` (local
 * edits) and remote hydration (#1764), where the fetched blob overlays the
 * render cache.
 */
export function mergeUserSettings(
  base: UserSettings,
  overlay: Partial<UserSettings>
): UserSettings {
  return {
    ...base,
    ...overlay,
    appearance: { ...base.appearance, ...overlay.appearance },
    dashboard: { ...base.dashboard, ...overlay.dashboard },
    pomodoro: { ...base.pomodoro, ...overlay.pomodoro },
    notesUi: { ...base.notesUi, ...overlay.notesUi },
    streaksUi: { ...base.streaksUi, ...overlay.streaksUi },
    goalsUi: { ...base.goalsUi, ...overlay.goalsUi },
    statusBarUi: { ...base.statusBarUi, ...overlay.statusBarUi },
    executionUi: { ...base.executionUi, ...overlay.executionUi },
    analyticsUi: { ...base.analyticsUi, ...overlay.analyticsUi },
    calendarUi: {
      ...base.calendarUi,
      ...overlay.calendarUi,
      layers: { ...base.calendarUi?.layers, ...overlay.calendarUi?.layers },
    },
    editorUi: { ...base.editorUi, ...overlay.editorUi },
  };
}

export function patchUserSettings(patch: Partial<UserSettings>): void {
  if (typeof localStorage === 'undefined') return;
  const next = mergeUserSettings(loadUserSettings(), patch);
  localStorage.setItem(KEY, JSON.stringify(next));
  scheduleRemotePersist();
}

// ── Remote persistence (#1764) ──────────────────────────────────────────────
// The localStorage blob stays the instant render cache; the same blob is also
// mirrored to `PUT /user-settings/<REMOTE_SETTINGS_KEY>` (the generic per-user
// JSON store from #969) so UI preferences survive the session-reset purge and
// follow the account across devices. Once a remote blob exists it is the
// source of truth — same contract as the alarm store (stores/timers.ts).

export const REMOTE_SETTINGS_KEY = 'ui-preferences';

/**
 * `true` once the remote blob has been merged into the local cache (or the
 * fetch attempt settled — offline/failed hydration must not block the app
 * forever). The authenticated app shell and boot-time persistence effects
 * gate on this so defaults cannot overwrite remotely-saved preferences.
 */
export const userSettingsHydrated = writable(false);

const HYDRATE_TIMEOUT_MS = 10_000;
const REMOTE_PERSIST_DEBOUNCE_MS = 1_000;

let hydrated = false;
let hydratePromise: Promise<void> | null = null;
// Generation guard: a hydrate in flight across a session reset must neither
// re-create the purged blob nor mark the (new) generation as hydrated.
let hydrateGen = 0;
let remotePersistTimer: ReturnType<typeof setTimeout> | null = null;
let remotePersistPending = false;

function scheduleRemotePersist(): void {
  if (!browser) return;
  if (!hydrated) {
    // Writes that land before hydration are replayed once the merge settles —
    // pushing a pre-merge blob would clobber remotely-saved preferences with
    // boot-time defaults (#1764).
    remotePersistPending = true;
    return;
  }
  if (remotePersistTimer) clearTimeout(remotePersistTimer);
  remotePersistTimer = setTimeout(() => {
    remotePersistTimer = null;
    // Unauthenticated (login screen / expired session): keep the local cache
    // only — a 401 here would burn a token refresh for nothing.
    if (!getToken()) return;
    api.userSettings
      .set(REMOTE_SETTINGS_KEY, loadUserSettings())
      .catch((e: unknown) => logger.warn('[userSettings] remote persist failed:', e));
  }, REMOTE_PERSIST_DEBOUNCE_MS);
}

/**
 * Fetch the remote settings blob once per session, deep-merge it over the
 * localStorage cache, and flush any pre-hydration writes back to the server.
 * Idempotent (in-flight dedup) and never rejects — failures fall back to the
 * local cache and still flag `userSettingsHydrated` so boot is never blocked.
 */
export function ensureUserSettingsHydrated(): Promise<void> {
  if (!browser) return Promise.resolve();
  if (hydratePromise) return hydratePromise;
  // No session → nothing to fetch; flag hydrated so consumers that gate on
  // it never deadlock.
  if (!getToken()) {
    hydrated = true;
    userSettingsHydrated.set(true);
    return Promise.resolve();
  }
  const gen = ++hydrateGen;
  hydratePromise = api.userSettings
    .get<UserSettings>(REMOTE_SETTINGS_KEY, {
      signal: AbortSignal.timeout(HYDRATE_TIMEOUT_MS),
    })
    .then((res) => {
      if (gen !== hydrateGen) return; // session reset mid-flight — drop
      const remote = res?.value;
      if (remote && typeof remote === 'object' && !Array.isArray(remote)) {
        // Remote is source of truth per field; local-only fields survive the
        // merge so a never-synced device does not lose state.
        const merged = mergeUserSettings(loadUserSettings(), remote);
        localStorage.setItem(KEY, JSON.stringify(merged));
        // Push the merged blob back so local-only fields also reach remote.
        remotePersistPending = true;
      } else if (remote == null) {
        // Nothing saved remotely yet — seed it from the local cache so this
        // device's preferences are picked up by the account.
        remotePersistPending = true;
      }
    })
    .catch((e: unknown) =>
      logger.warn('[userSettings] remote hydrate failed, using local cache:', e)
    )
    .finally(() => {
      if (gen !== hydrateGen) return;
      hydrated = true;
      userSettingsHydrated.set(true);
      if (remotePersistPending) {
        remotePersistPending = false;
        scheduleRemotePersist();
      }
    });
  return hydratePromise;
}

// Session reset purges the localStorage blob (USER_DATA_KEYS in session.ts);
// drop the module's remote-sync state with it so a re-login re-hydrates and a
// pending debounced write can never push stale data into the next session.
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    if (remotePersistTimer) {
      clearTimeout(remotePersistTimer);
      remotePersistTimer = null;
    }
    remotePersistPending = false;
    hydratePromise = null;
    hydrateGen++;
    hydrated = false;
    userSettingsHydrated.set(false);
  });
}
