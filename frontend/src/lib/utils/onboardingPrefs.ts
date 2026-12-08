import { loadUserSettings, patchUserSettings } from './userSettings';

/**
 * Personalization answers collected by the setup wizard (#1819).
 *
 * The wizard's optional steps (vault folders, daily ritual, work style,
 * appearance) write through `patchUserSettings` so they ride the same
 * localStorage + remote `ui-preferences` blob as every other UI setting —
 * no backend schema change is required while the ritual epic (#1807) and the
 * managed-folders epic (#1811) land in parallel.
 *
 * Values that already have a first-class backend home are *also* pushed to
 * it when a session is available: `vaultFolders.dailyNotes` mirrors into
 * `daily_notes_folder` (POST /config) and pomodoro minutes into the
 * existing `pomodoro` section consumed by stores/pomodoro.ts.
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
  /** Weekday of the weekly review: 0 = Sunday … 6 = Saturday. */
  weeklyReviewDay: number;
  /** Max concurrent secondary goals: 'auto' or a manual cap. */
  secondaryGoalLimit: 'auto' | number;
  /** Mandatory Startup lock enabled (#1807). */
  startupLock: boolean;
}

export const DEFAULT_RITUAL_PREFS: RitualPrefs = {
  dayCutoffHour: 4,
  weeklyReviewDay: 0,
  secondaryGoalLimit: 'auto',
  startupLock: true,
};

// Mirrors api/routers/folders.py — _INVALID_NAME_CHARS +
// _is_hidden_or_internal — so the wizard never proposes a name the folder
// API would reject on create.
const INVALID_NAME_CHARS = /[\\/:*?"<>|]/;
const INTERNAL_DIR = '_joidy';
const MAX_SEGMENT_LENGTH = 255;

/**
 * True when `path` is a vault-relative folder path the folders API accepts:
 * every segment non-empty, not "." / "..", free of Obsidian-forbidden
 * characters, and neither hidden (leading dot) nor internal (_joidy).
 */
export function isValidFolderPath(path: string): boolean {
  if (!path || typeof path !== 'string') return false;
  for (const part of path.split('/')) {
    if (!part || part === '.' || part === '..') return false;
    if (INVALID_NAME_CHARS.test(part)) return false;
    if (part.length > MAX_SEGMENT_LENGTH) return false;
    if (part.startsWith('.') || part === INTERNAL_DIR) return false;
  }
  return true;
}

function sanitizeFolderName(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback;
  const trimmed = value.trim();
  return isValidFolderPath(trimmed) ? trimmed : fallback;
}

/** Merge a (possibly partial/foreign) stored blob over the defaults. */
export function resolveVaultFolders(
  saved?: Partial<Record<keyof VaultFolderNames, unknown>> | null
): VaultFolderNames {
  return {
    inbox: sanitizeFolderName(saved?.inbox, DEFAULT_VAULT_FOLDERS.inbox),
    objectives: sanitizeFolderName(saved?.objectives, DEFAULT_VAULT_FOLDERS.objectives),
    dailyNotes: sanitizeFolderName(saved?.dailyNotes, DEFAULT_VAULT_FOLDERS.dailyNotes),
    skills: sanitizeFolderName(saved?.skills, DEFAULT_VAULT_FOLDERS.skills),
  };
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
      ? clampInt(rawLimit, 1, 20, 3)
      : 'auto';
  return {
    dayCutoffHour: clampInt(saved?.dayCutoffHour, 0, 23, DEFAULT_RITUAL_PREFS.dayCutoffHour),
    weeklyReviewDay: clampInt(saved?.weeklyReviewDay, 0, 6, DEFAULT_RITUAL_PREFS.weeklyReviewDay),
    secondaryGoalLimit: limit,
    startupLock:
      typeof saved?.startupLock === 'boolean' ? saved.startupLock : DEFAULT_RITUAL_PREFS.startupLock,
  };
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
