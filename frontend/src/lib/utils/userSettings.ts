import { writable } from 'svelte/store';
import { browser } from '$app/env';
import { api } from '$lib/api';
import { getToken, SESSION_RESET_EVENT } from '$lib/stores/session';
import { logger } from './logger';
import type { ClockStyleId } from './clock';
import type { PalettePrefs } from './palettes';

export interface UserSettings {
  appearance?: {
    clockStyle?: ClockStyleId;
    /** Palette preset + dynamic switching preferences (#1820). */
    palette?: PalettePrefs;
    /** UI locale (full BCP-47 tag, e.g. 'es-CL') — mirrors the `joidy:locale`
     *  device cache so the language pref syncs across devices (#2568). */
    locale?: string;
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
    allCollapsed?: boolean;
    collapsedPaths?: string[];
    search?: string;
    selectedNoteId?: number | null;
    treeScrollTop?: number;
    /** Show the `.trash` vault folder in the note tree — folded in from the
     *  standalone `joidy-show-trash` key (#2556); default on. */
    showTrash?: boolean;
    /** Show hidden `.dot` files in the note tree — folded in from the
     *  standalone `joidy-show-hidden` key (#2556); default off. */
    showHiddenFiles?: boolean;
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
    /** Editing surface applied when a note opens (#2556); default wysiwyg.
     *  `previewMode`/`zenMode` stay transient per session by design — see
     *  NoteEditor.svelte. */
    defaultMode?: 'wysiwyg' | 'raw';
    /** Show the YAML frontmatter block inline — folded in from the
     *  standalone `joidy-show-frontmatter` key (#2556); default off. */
    showFrontmatter?: boolean;
    /** Hide the `# Tags:` metadata line — folded in from the standalone
     *  `joidy-hide-tags-line` key (#2556); default on. */
    hideTagsLine?: boolean;
    /** Browser spellcheck in the editing surfaces (#2555); default off. */
    spellcheck?: boolean;
    /** Font stack for the raw markdown editor (#2555); default mono. */
    fontFamily?: 'mono' | 'sans' | 'serif';
    /** Editor font size in px — both surfaces (#2555); default 14. */
    fontSize?: number;
    /** Line-number gutter in raw mode (#2555); default on. */
    lineNumbers?: boolean;
    /** Soft word-wrap in raw mode (#2555); default on. */
    wordWrap?: boolean;
    /** Tab display width in raw mode — 2 | 4 | 8 (#2555); default 2. */
    tabSize?: number;
    /** Centered readable column with dimmed margins (#2555); default off. */
    typewriterMode?: boolean;
    /** Autosave debounce in ms (#2555); bounded 500–30000, default 2000. */
    autosaveDelayMs?: number;
  };
  keybindings?: {
    /** commandId → chord list override (#2558). Absent key = registry
     *  defaults; `[]` = the command is explicitly unbound. */
    overrides?: Record<string, string[]>;
    /** Extra per-vim-mode bindings — additive, never replace the primary
     *  scope's chords. scope → commandId → single chord (#2558). */
    vim?: Partial<Record<'vim-normal' | 'vim-insert', Record<string, string>>>;
  };
  onboarding?: {
    /** Optional wizard steps already answered or skipped (#1819). */
    completedSteps?: string[];
    /** True while a first-run pass was interrupted after core setup (#1819). */
    pending?: boolean;
    /** ISO timestamp of a fully completed wizard pass. */
    completedAt?: string;
  };
  vaultFolders?: {
    /** Joidy-managed vault folder names chosen during onboarding (#1819). */
    inbox?: string;
    objectives?: string;
    dailyNotes?: string;
    skills?: string;
  };
  ritual?: {
    /** Vault folder holding routine templates the Startup's Schedule step can
     * attach to a block (read-only reference, #1812). */
    templatesFolder?: string;
    /** Hour (0–23) when the day rolls over for the daily ritual (#1807). */
    dayCutoffHour?: number;
    /** Weekday of the weekly review — backend `date.weekday()` convention:
     * 0 = Monday … 6 = Sunday. */
    weeklyReviewDay?: number;
    /** Max concurrent secondary goals: 'auto' or a manual cap (#1807). */
    secondaryGoalLimit?: 'auto' | number;
    /** Whether the mandatory Startup lock is enabled (#1807). */
    startupLock?: boolean;
    /** Remembered Startup route from the takeover's mode picker (#2511) —
     * when set, the picker is skipped and the ritual opens straight on this
     * route. Cleared when the user picks a route without "remember". */
    startupRoute?: 'focus' | 'admin' | 'light' | 'decide_later';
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
  } catch {
    /* storage unavailable/full — cache is best-effort */
  }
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
    keybindings: { ...base.keybindings, ...overlay.keybindings },
    onboarding: { ...base.onboarding, ...overlay.onboarding },
    vaultFolders: { ...base.vaultFolders, ...overlay.vaultFolders },
    ritual: { ...base.ritual, ...overlay.ritual },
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
 * `true` once the boot hydration attempt has settled — success or failure.
 * The authenticated app shell and boot-time persistence effects gate on this
 * so defaults cannot overwrite remotely-saved preferences. NOTE: this flag
 * does NOT mean remote state is safe to write — that is tracked separately
 * (`remoteSynced`) so a failed boot fetch can never lead to a blind PUT over
 * the durable remote blob.
 */
export const userSettingsHydrated = writable(false);

/**
 * `true` only after a successful remote read/merge of `ui-preferences` —
 * the exact point where derived writes become safe. Separate mirrors (for
 * example `user_settings:pomodoro`) must gate on this, not merely on
 * authentication, so a stale boot cache can never overwrite the durable
 * remote state before reconciliation (#1764).
 */
export const userSettingsRemoteSynced = writable(false);

const HYDRATE_TIMEOUT_MS = 10_000;
const REMOTE_PERSIST_DEBOUNCE_MS = 1_000;
// After a failed remote read, a patch triggers at most one reconcile attempt
// per this window — never a write — so a persistent outage can't be hammered.
const RECONCILE_MIN_INTERVAL_MS = 30_000;

let hydrateSettled = false;
// Remote writes are enabled only after a successful remote read/merge —
// including a successful `value: null` response (review follow-up on #1764:
// a transient boot failure must never PUT an unreconciled local blob over
// the durable remote state).
let remoteSynced = false;
let hydratePromise: Promise<void> | null = null;
let reconcilePromise: Promise<void> | null = null;
let lastReconcileAt = 0;
// Generation guard: a hydrate in flight across a session reset must neither
// re-create the purged blob nor mark the (new) generation as hydrated.
let hydrateGen = 0;
let remotePersistTimer: ReturnType<typeof setTimeout> | null = null;
let remotePersistPending = false;

/** Merge a fetched remote blob over the local render cache (remote wins per
 * field; local-only fields survive). Non-object values are ignored. */
function applyRemoteBlob(remote: unknown): void {
  if (remote && typeof remote === 'object' && !Array.isArray(remote)) {
    const merged = mergeUserSettings(loadUserSettings(), remote as Partial<UserSettings>);
    localStorage.setItem(KEY, JSON.stringify(merged));
    // Notify mirror modules (e.g. stores/locale.ts mirrors
    // `appearance.locale` → `joidy:locale`) so remote values reach the live
    // app — a DOM event, not a callback registry, so listeners never need to
    // import this module (the same decoupled pattern as SESSION_RESET_EVENT).
    if (browser) {
      window.dispatchEvent(
        new CustomEvent<UserSettings>(USER_SETTINGS_APPLIED_EVENT, { detail: merged })
      );
    }
  }
}

function flushRemotePersist(): void {
  remotePersistTimer = null;
  // Unauthenticated (login screen / expired session): keep the local cache
  // only — a 401 here would burn a token refresh for nothing.
  if (!getToken()) return;
  remotePersistPending = false;
  api.userSettings.set(REMOTE_SETTINGS_KEY, loadUserSettings()).catch((e: unknown) => {
    // Re-mark so the next patch retries the push.
    remotePersistPending = true;
    logger.warn('[userSettings] remote persist failed:', e);
  });
}

function scheduleRemotePersist(): void {
  if (!browser) return;
  remotePersistPending = true;
  if (!hydrateSettled) {
    // Writes that land before hydration are replayed once the merge settles —
    // pushing a pre-merge blob would clobber remotely-saved preferences with
    // boot-time defaults (#1764).
    return;
  }
  if (!remoteSynced) {
    // Hydration settled but no successful remote read ever happened — never
    // PUT blindly. Retry a bounded read-before-write reconcile instead.
    if (Date.now() - lastReconcileAt >= RECONCILE_MIN_INTERVAL_MS) {
      void reconcileRemote();
    }
    return;
  }
  if (remotePersistTimer) clearTimeout(remotePersistTimer);
  remotePersistTimer = setTimeout(flushRemotePersist, REMOTE_PERSIST_DEBOUNCE_MS);
}

/**
 * Bounded read-before-write retry used when the boot hydrate failed: fetch
 * the remote blob, merge it, and only then allow queued writes to flush.
 * Never rejects — a persistent failure leaves the session local-only.
 */
function reconcileRemote(): Promise<void> {
  if (remoteSynced) return Promise.resolve();
  if (reconcilePromise) return reconcilePromise;
  if (!getToken()) return Promise.resolve();
  lastReconcileAt = Date.now();
  const gen = hydrateGen;
  reconcilePromise = api.userSettings
    .get<UserSettings>(REMOTE_SETTINGS_KEY, {
      signal: AbortSignal.timeout(HYDRATE_TIMEOUT_MS),
    })
    .then((res) => {
      if (gen !== hydrateGen) return; // session reset mid-flight — drop
      applyRemoteBlob(res?.value);
      remoteSynced = true;
      userSettingsRemoteSynced.set(true);
    })
    .catch((e: unknown) => logger.warn('[userSettings] remote reconcile failed:', e))
    .finally(() => {
      reconcilePromise = null;
      if (gen !== hydrateGen || !remoteSynced) return;
      if (remotePersistPending) scheduleRemotePersist();
    });
  return reconcilePromise;
}

/**
 * Fetch the remote settings blob once per session, deep-merge it over the
 * localStorage cache, and flush any pre-hydration writes back to the server.
 * Idempotent (in-flight dedup) and never rejects — failures still flag
 * `userSettingsHydrated` so boot is never blocked, but leave `remoteSynced`
 * false so no unreconciled blob is ever PUT (a later patch retries via a
 * bounded read-before-write reconcile).
 */
export function ensureUserSettingsHydrated(): Promise<void> {
  if (!browser) return Promise.resolve();
  if (hydratePromise) return hydratePromise;
  // No session → nothing to fetch; flag hydrated so consumers that gate on
  // it never deadlock. `remoteSynced` stays false — nothing may be written.
  if (!getToken()) {
    hydrateSettled = true;
    userSettingsRemoteSynced.set(false);
    userSettingsHydrated.set(true);
    return Promise.resolve();
  }
  // A previous unauthenticated call may have short-circuited the flag —
  // close the gate again while the real remote read is in flight so
  // persistence effects can't race reconciliation.
  hydrateSettled = false;
  userSettingsHydrated.set(false);
  const gen = ++hydrateGen;
  hydratePromise = api.userSettings
    .get<UserSettings>(REMOTE_SETTINGS_KEY, {
      signal: AbortSignal.timeout(HYDRATE_TIMEOUT_MS),
    })
    .then((res) => {
      if (gen !== hydrateGen) return; // session reset mid-flight — drop
      applyRemoteBlob(res?.value);
      // A successful read (including `value: null`, which seeds remote from
      // local on flush) is the only thing that enables remote writes.
      remoteSynced = true;
      userSettingsRemoteSynced.set(true);
    })
    .catch((e: unknown) =>
      logger.warn('[userSettings] remote hydrate failed, using local cache:', e)
    )
    .finally(() => {
      if (gen !== hydrateGen) return;
      hydrateSettled = true;
      userSettingsHydrated.set(true);
      // Flush queued writes only when a remote read actually succeeded —
      // on failure they wait for the next bounded reconcile.
      if (remoteSynced && remotePersistPending) scheduleRemotePersist();
    });
  return hydratePromise;
}

// ── Applied-blob event (#2568) ──────────────────────────────────────────────
// Dispatched on `window` (detail = the merged settings) after every remote
// blob merge — hydrate and reconcile. Modules that mirror a blob field into
// their own store/cache (e.g. stores/locale.ts mirrors `appearance.locale`
// → `joidy:locale`) listen for it, so they never need to import this module.
export const USER_SETTINGS_APPLIED_EVENT = 'joidy:user-settings-applied';

// ── Legacy standalone-key migration (#2556) ───────────────────────────────
// The pre-blob `joidy-*` UI prefs lived as standalone localStorage keys and
// never synced. Each key is folded into the synced blob ONCE — read, merged
// (only when the blob carries no value yet; an already-synced pref wins) and
// deleted — so the migration is silent, non-destructive and idempotent.
//
// Audit of the remaining standalone `joidy-*` localStorage surface: theme,
// icon pack, accent colors, dev mode, timezone, log level, the `joidy.*`
// persistedState view-prefs and onboarding/PWA flags are device-level prefs —
// not editor-adjacent — and stay put; `joidy-draft-*`/`joidy-goal-draft-*`
// hold user note text (purged with user data, unbounded per-note size) and
// must never ride the synced prefs blob.

interface LegacyKeyMigration {
  /** Standalone localStorage key. */
  key: string;
  /** Blob section the value folds into. */
  section: 'editorUi' | 'notesUi';
  /** Field inside that section. */
  field: string;
}

const LEGACY_UI_PREF_KEYS: LegacyKeyMigration[] = [
  { key: 'joidy-show-frontmatter', section: 'editorUi', field: 'showFrontmatter' },
  { key: 'joidy-hide-tags-line', section: 'editorUi', field: 'hideTagsLine' },
  { key: 'joidy-show-trash', section: 'notesUi', field: 'showTrash' },
  { key: 'joidy-show-hidden', section: 'notesUi', field: 'showHiddenFiles' },
];

/**
 * Fold the standalone `joidy-*` UI pref keys into the synced blob once and
 * delete them. Called lazily by the migrated stores' init path — cheap after
 * the first run because the deletes make every later pass a no-op.
 */
export function migrateLegacyUiPrefs(): void {
  if (typeof localStorage === 'undefined') return;
  const blob = loadUserSettings();
  const patch: {
    editorUi: Record<string, boolean>;
    notesUi: Record<string, boolean>;
  } = { editorUi: {}, notesUi: {} };
  for (const { key, section, field } of LEGACY_UI_PREF_KEYS) {
    const raw = localStorage.getItem(key);
    if (raw === null) continue;
    const existing = (blob[section] as Record<string, unknown> | undefined)?.[field];
    // Blob wins when the field is already defined — the standalone key is
    // only a fallback for installs that predate the sync.
    if (existing === undefined) patch[section][field] = raw === 'true';
    localStorage.removeItem(key);
  }
  if (Object.keys(patch.editorUi).length || Object.keys(patch.notesUi).length) {
    patchUserSettings(patch as Partial<UserSettings>);
  }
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
    reconcilePromise = null;
    lastReconcileAt = 0;
    hydrateGen++;
    hydrateSettled = false;
    remoteSynced = false;
    userSettingsRemoteSynced.set(false);
    userSettingsHydrated.set(false);
  });
}
