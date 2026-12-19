import { loadUserSettings, patchUserSettings } from './userSettings';

/**
 * Personalization answers collected by the setup wizard (#1819).
 *
 * The wizard's optional steps (vault folders, daily ritual, work style,
 * appearance) write through `patchUserSettings` so they ride the same
 * localStorage + remote `ui-preferences` blob as every other UI setting —
 * the blob acts as the wizard's prefill/cache. Values that already have a
 * first-class backend home are *also* pushed to it when a session is
 * available (the backend is the functional source): `vaultFolders.inbox` →
 * `vault_inbox_folder` (POST /config — owns the inbox rename/adopt/create
 * matrix server-side, #1811), `vaultFolders.dailyNotes` →
 * `daily_notes_folder`, `vaultFolders.objectives` →
 * `vault_objectives_folder`, `vaultFolders.skills` →
 * `vault_skills_folder`, `ritual.dayCutoffHour` → `ritual_day_cutoff_hour`,
 * `ritual.weeklyReviewDay` → `PUT /goals/review/settings`, and the ritual
 * secondary-limit / startup-lock toggles → dedicated `user_settings` keys
 * (`ritual_secondary_limit`, `ritual_startup_lock`, #1807). Pomodoro
 * minutes ride the existing `pomodoro` section consumed by
 * stores/pomodoro.ts.
 */

/** Optional wizard steps, in display order. The core steps (welcome,
 * password, vault path, done) are not tracked here — they cannot be
 * skipped and are driven by the server-side setup state instead. */
export const ONBOARDING_STEP_IDS = ['folders', 'ritual', 'workstyle', 'appearance'] as const;
export type OnboardingStepId = (typeof ONBOARDING_STEP_IDS)[number];

export interface VaultFolderNames {
  inbox: string;
  objectives: string;
  dailyNotes: string;
  skills: string;
}

/**
 * Defaults for the Joidy-managed vault folders. `objectives` mirrors the
 * backend `OBJECTIVES_DIR` constant; `inbox`/`dailyNotes`/`skills` are
 * forward-looking names for the managed-folders epic (#1811, #1821).
 */
export const DEFAULT_VAULT_FOLDERS: VaultFolderNames = {
  inbox: '0 - Inbox',
  objectives: 'Objetivos',
  dailyNotes: 'Diario',
  skills: 'Habilidades',
};

export interface RitualPrefs {
  /** Hour (0–23) before which the day still counts as "yesterday" (#1807). */
  dayCutoffHour: number;
  /** Weekday of the weekly review — backend `date.weekday()` convention:
   * 0 = Monday … 6 = Sunday. */
  weeklyReviewDay: number;
  /** Max concurrent secondary goals: 'auto' or a manual cap. */
  secondaryGoalLimit: 'auto' | number;
  /** Mandatory Startup lock enabled (#1807). */
  startupLock: boolean;
}

export const DEFAULT_RITUAL_PREFS: RitualPrefs = {
  dayCutoffHour: 4,
  // 0 = Monday in the backend `date.weekday()` convention — matches
  // DEFAULT_REVIEW_WEEKDAY in api/services/goal_service.py.
  weeklyReviewDay: 0,
  secondaryGoalLimit: 'auto',
  startupLock: true,
};

// Mirrors api/routers/folders.py — _INVALID_NAME_CHARS +
// hidden-segment validation — so the wizard never proposes a name the folder
// API would reject on create.
const INVALID_NAME_CHARS = /[\\/:*?"<>|]/;
const MAX_SEGMENT_LENGTH = 255;

/**
 * True when `path` is a vault-relative folder path the folders API accepts:
 * every segment non-empty, not "." / "..", free of Obsidian-forbidden
 * characters, or hidden (leading dot).
 */
export function isValidFolderPath(path: string): boolean {
  if (!path || typeof path !== 'string') return false;
  // Tilde-prefixed names look like shell home paths, but the backend treats
  // them as invalid vault-relative folder names rather than expanding them.
  if (path.startsWith('~')) return false;
  for (const part of path.split('/')) {
    if (!part || part === '.' || part === '..') return false;
    if (INVALID_NAME_CHARS.test(part)) return false;
    if (part.length > MAX_SEGMENT_LENGTH) return false;
    if (part.startsWith('.')) return false;
  }
  return true;
}

function sanitizeFolderName(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback;
  const trimmed = value.trim();
  return isValidFolderPath(trimmed) ? trimmed : fallback;
}

/**
 * Fields of `names` whose effective vault path collides with another field
 * (same name after trim + case-fold) — used by the wizard to reject
 * duplicate folder names per-input, since the folders API would collapse
 * both onto a single directory. Empty/blank names are skipped; they are
 * already rejected by `isValidFolderPath`.
 */
export function duplicateFolderFields(names: VaultFolderNames): Set<keyof VaultFolderNames> {
  const seen = new Map<string, keyof VaultFolderNames>();
  const dups = new Set<keyof VaultFolderNames>();
  for (const key of Object.keys(names) as (keyof VaultFolderNames)[]) {
    const norm = names[key].trim().toLowerCase();
    if (!norm) continue;
    const prev = seen.get(norm);
    if (prev !== undefined) {
      dups.add(prev);
      dups.add(key);
    } else {
      seen.set(norm, key);
    }
  }
  return dups;
}

/** First collision-free variant of `base` (`base`, then `base 2`, `base 3`…).
 * Folder identity is case-folded by the wizard because a duplicate would
 * collapse onto one directory for most users' filesystems. */
function uniqueFallbackFolder(base: string, used: Set<string>): string {
  if (!used.has(base.trim().toLowerCase())) return base;
  for (let n = 2; n < 100; n++) {
    const candidate = `${base} ${n}`;
    if (!used.has(candidate.trim().toLowerCase())) return candidate;
  }
  return base;
}

/** Merge a (possibly partial/foreign) stored blob over the defaults. A
 * stored name colliding with an earlier field falls back to a collision-free
 * default variant — duplicates would collapse onto a single directory on
 * apply. The wizard still validates the final visible names before writing. */
export function resolveVaultFolders(
  saved?: Partial<Record<keyof VaultFolderNames, unknown>> | null
): VaultFolderNames {
  const resolved = {} as VaultFolderNames;
  const used = new Set<string>();
  for (const key of ['inbox', 'objectives', 'dailyNotes', 'skills'] as const) {
    const fallback = DEFAULT_VAULT_FOLDERS[key];
    let name = sanitizeFolderName(saved?.[key], fallback);
    if (used.has(name.trim().toLowerCase())) name = uniqueFallbackFolder(fallback, used);
    used.add(name.trim().toLowerCase());
    resolved[key] = name;
  }
  return resolved;
}

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, Math.round(n)));
}

/** Merge a stored blob over the ritual defaults, clamping into range. */
export function resolveRitualPrefs(
  saved?: Partial<Record<keyof RitualPrefs, unknown>> | null
): RitualPrefs {
  const rawLimit = saved?.secondaryGoalLimit;
  const limit: RitualPrefs['secondaryGoalLimit'] =
    typeof rawLimit === 'number' && Number.isFinite(rawLimit)
      ? clampInt(rawLimit, 0, 20, 3)
      : 'auto';
  return {
    dayCutoffHour: clampInt(saved?.dayCutoffHour, 0, 23, DEFAULT_RITUAL_PREFS.dayCutoffHour),
    weeklyReviewDay: clampInt(saved?.weeklyReviewDay, 0, 6, DEFAULT_RITUAL_PREFS.weeklyReviewDay),
    secondaryGoalLimit: limit,
    startupLock:
      typeof saved?.startupLock === 'boolean' ? saved.startupLock : DEFAULT_RITUAL_PREFS.startupLock,
  };
}

// ── Backend hydration (#1819) ────────────────────────────────────────────
// The ui-preferences blob is only a cache: on a re-run it can be stale
// compared to the first-class backend homes the wizard writes through to.
// `backendPrefill` maps raw backend responses into the same partial shapes
// `resolveVaultFolders`/`resolveRitualPrefs` consume, so the wizard can
// hydrate its fields authoritatively on mount. Every field is optional and
// malformed values simply produce no override — the local value stands.

export interface BackendPrefillInput {
  /** GET /config `vault_inbox_folder`. */
  vaultInboxFolder?: unknown;
  /** GET /config `vault_objectives_folder`. */
  vaultObjectivesFolder?: unknown;
  /** GET /config `daily_notes_folder`. */
  dailyNotesFolder?: unknown;
  /** GET /config `vault_skills_folder`. */
  vaultSkillsFolder?: unknown;
  /** GET /config `ritual_day_cutoff_hour` (stored as a string). */
  cutoffHour?: unknown;
  /** GET /goals/review/status `review_weekday` (date.weekday(): Mon = 0). */
  reviewWeekday?: unknown;
  /** GET /user-settings/ritual_secondary_limit `value`. */
  secondaryLimit?: unknown;
  /** GET /user-settings/ritual_startup_lock `value`. */
  startupLock?: unknown;
}

export interface BackendPrefill {
  vaultFolders: Partial<Record<keyof VaultFolderNames, string>>;
  ritual: Partial<Record<keyof RitualPrefs, unknown>>;
}

function parseHour(value: unknown, max: number): number | undefined {
  if (value === null || value === undefined) return undefined;
  if (typeof value === 'string' && !value.trim()) return undefined;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 0 || n > max) return undefined;
  return n;
}

/** `ritual_secondary_limit`: a finite number in the backend's 0–20 range means a
 *  manual cap; explicit null (the backend's unset marker) means "back to
 *  auto". `undefined` — i.e. the fetch failed or never ran — emits no
 *  override, as does any malformed/out-of-range value. */
function parseSecondaryLimit(value: unknown): 'auto' | number | undefined {
  if (value === undefined) return undefined;
  if (value === null) return 'auto';
  const n = Number(value);
  if (Number.isInteger(n) && n >= 0 && n <= 20) return n;
  return undefined;
}

/**
 * Translate raw backend payloads into partial prefill blobs. Only fields
 * with a usable backend value are emitted; callers merge the result over
 * the local state and re-run the resolvers for sanitization/dedup.
 */
export function backendPrefill(input: BackendPrefillInput): BackendPrefill {
  const vaultFolders: BackendPrefill['vaultFolders'] = {};
  const folderInputs = [
    ['inbox', input.vaultInboxFolder],
    ['objectives', input.vaultObjectivesFolder],
    ['dailyNotes', input.dailyNotesFolder],
    ['skills', input.vaultSkillsFolder],
  ] as const;
  for (const [key, raw] of folderInputs) {
    if (typeof raw === 'string' && raw.trim()) {
      vaultFolders[key] = raw.trim();
    } else if (raw === null) {
      // The backend answered and reports the key as unset: its effective
      // folder is the server-side default, NOT whatever a stale cache still
      // holds — emitting the default here keeps a Settings clear / a
      // never-configured key from being resurrected on wizard re-run.
      // `undefined` (fetch failed, key absent from the payload) still emits
      // no override.
      vaultFolders[key] = DEFAULT_VAULT_FOLDERS[key];
    }
  }

  const ritual: BackendPrefill['ritual'] = {};
  const cutoff = parseHour(input.cutoffHour, 23);
  if (cutoff !== undefined) ritual.dayCutoffHour = cutoff;
  const weekday = parseHour(input.reviewWeekday, 6);
  if (weekday !== undefined) ritual.weeklyReviewDay = weekday;
  const limit = parseSecondaryLimit(input.secondaryLimit);
  if (limit !== undefined) ritual.secondaryGoalLimit = limit;
  if (typeof input.startupLock === 'boolean') ritual.startupLock = input.startupLock;
  return { vaultFolders, ritual };
}

/** Current wizard progress: which optional steps were already answered or
 * skipped, and whether a first-run was interrupted after the core setup. */
export function loadOnboardingState(): {
  completedSteps: string[];
  pending: boolean;
  completedAt: string | null;
} {
  const ob = loadUserSettings().onboarding;
  return {
    completedSteps: Array.isArray(ob?.completedSteps) ? ob!.completedSteps! : [],
    pending: ob?.pending === true,
    completedAt: typeof ob?.completedAt === 'string' ? ob.completedAt : null,
  };
}

/**
 * Index of the first step in `steps` the user has not completed yet —
 * where an interrupted wizard pass resumes. Returns 0 when every step was
 * already completed (a deliberate re-run starts over, fields pre-filled).
 */
export function firstIncompleteStepIndex(steps: readonly string[], completed: string[]): number {
  const done = new Set(completed);
  const idx = steps.findIndex((s) => !done.has(s));
  return idx === -1 ? 0 : idx;
}

/** Record an optional step as answered-or-skipped (idempotent). */
export function markStepCompleted(step: OnboardingStepId): void {
  const { completedSteps, pending, completedAt } = loadOnboardingState();
  const next = completedSteps.includes(step) ? completedSteps : [...completedSteps, step];
  patchUserSettings({
    onboarding: { completedSteps: next, pending, ...(completedAt ? { completedAt } : {}) },
  });
}

/** Flag the first-run personalization pass as unfinished — set right after
 * the core setup POST so an interrupted wizard auto-resumes on the next
 * authenticated boot (#1819). */
export function markOnboardingPending(): void {
  const { completedSteps, completedAt } = loadOnboardingState();
  patchUserSettings({
    onboarding: { pending: true, completedSteps, ...(completedAt ? { completedAt } : {}) },
  });
}

/** The wizard ran to its done step: clear the pending flag and stamp it. */
export function completeOnboarding(): void {
  const { completedSteps } = loadOnboardingState();
  patchUserSettings({
    onboarding: {
      completedSteps,
      pending: false,
      completedAt: new Date().toISOString(),
    },
  });
}

/** Deliberate dismissal of a re-run overlay: clear `pending` so the wizard
 * does not auto-reopen on the next boot. Answers collected so far survive
 * in `completedSteps` and the per-section blobs. */
export function dismissOnboarding(): void {
  const { completedSteps, completedAt } = loadOnboardingState();
  patchUserSettings({
    onboarding: { pending: false, completedSteps, ...(completedAt ? { completedAt } : {}) },
  });
}

export function saveVaultFolders(names: VaultFolderNames): void {
  patchUserSettings({ vaultFolders: { ...names } });
}

export function saveRitualPrefs(prefs: RitualPrefs): void {
  patchUserSettings({ ritual: { ...prefs } });
}
