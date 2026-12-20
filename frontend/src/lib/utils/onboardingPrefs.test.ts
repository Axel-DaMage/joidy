import { beforeEach, describe, expect, it, vi } from 'vitest';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    userSettings: {
      get: vi.fn(),
      set: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import {
  DEFAULT_RITUAL_PREFS,
  DEFAULT_VAULT_FOLDERS,
  ONBOARDING_STEP_IDS,
  backendPrefill,
  completeOnboarding,
  dismissOnboarding,
  duplicateFolderFields,
  firstIncompleteStepIndex,
  isValidFolderPath,
  loadOnboardingState,
  markOnboardingPending,
  markStepCompleted,
  resolveRitualPrefs,
  resolveVaultFolders,
  saveRitualPrefs,
  saveVaultFolders,
} from './onboardingPrefs';
import { loadUserSettings, mergeUserSettings } from './userSettings';

const SESSION_RESET_EVENT = 'joidy:session-reset';

beforeEach(() => {
  localStorage.clear();
  window.dispatchEvent(new Event(SESSION_RESET_EVENT));
});

describe('resolveVaultFolders', () => {
  it('returns strong defaults when nothing is stored', () => {
    expect(resolveVaultFolders(null)).toEqual(DEFAULT_VAULT_FOLDERS);
    expect(resolveVaultFolders(undefined)).toEqual(DEFAULT_VAULT_FOLDERS);
    expect(resolveVaultFolders({})).toEqual(DEFAULT_VAULT_FOLDERS);
  });

  it('keeps valid overrides and falls back per-field on invalid names', () => {
    const resolved = resolveVaultFolders({
      inbox: 'Entrada',
      objectives: '../escape',
      dailyNotes: '   ',
      skills: 'Custom/Skills',
    });
    expect(resolved.inbox).toBe('Entrada');
    expect(resolved.objectives).toBe('Objetivos');
    expect(resolved.dailyNotes).toBe('Diario');
    expect(resolved.skills).toBe('Custom/Skills');
  });

  it('falls back to the default when a stored name duplicates an earlier field', () => {
    const resolved = resolveVaultFolders({
      inbox: 'Shared',
      objectives: ' shared ',
      skills: 'Shared',
    });
    expect(resolved.inbox).toBe('Shared');
    expect(resolved.objectives).toBe('Objetivos'); // collided → default
    expect(resolved.skills).toBe('Habilidades'); // collided → default
    expect(resolved.dailyNotes).toBe('Diario');
  });
});

describe('duplicateFolderFields', () => {
  it('returns an empty set when every name is distinct', () => {
    expect(duplicateFolderFields(DEFAULT_VAULT_FOLDERS).size).toBe(0);
    expect(
      duplicateFolderFields({
        inbox: 'A',
        objectives: 'B',
        dailyNotes: 'C',
        skills: 'D',
      }).size
    ).toBe(0);
  });

  it('flags every field involved in a collision, case-insensitive after trim', () => {
    const dups = duplicateFolderFields({
      inbox: 'Shared',
      objectives: ' shared ',
      dailyNotes: 'Otro',
      skills: 'SHARED',
    });
    expect(dups).toEqual(new Set(['inbox', 'objectives', 'skills']));
  });

  it('ignores blank names — they are rejected by isValidFolderPath instead', () => {
    const dups = duplicateFolderFields({
      inbox: '',
      objectives: '   ',
      dailyNotes: 'C',
      skills: 'D',
    });
    expect(dups.size).toBe(0);
  });
});

describe('resolveRitualPrefs', () => {
  it('returns defaults when nothing is stored', () => {
    expect(resolveRitualPrefs(null)).toEqual(DEFAULT_RITUAL_PREFS);
  });

  it('defaults the weekly review to Monday in the backend convention', () => {
    // review_weekday follows date.weekday(): 0 = Monday … 6 = Sunday —
    // the same convention as PUT /goals/review/settings.
    expect(DEFAULT_RITUAL_PREFS.weeklyReviewDay).toBe(0);
    expect(resolveRitualPrefs(null).weeklyReviewDay).toBe(0);
  });

  it('clamps out-of-range numbers and normalizes the goal limit', () => {
    const resolved = resolveRitualPrefs({
      dayCutoffHour: 99,
      weeklyReviewDay: -3,
      secondaryGoalLimit: 7,
      startupLock: false,
    });
    expect(resolved).toEqual({
      dayCutoffHour: 23,
      weeklyReviewDay: 0,
      secondaryGoalLimit: 7,
      startupLock: false,
    });
  });

  it('rejects tilde-prefixed folder names like the backend', () => {
    expect(isValidFolderPath('~inbox')).toBe(false);
    expect(isValidFolderPath('~/Inbox')).toBe(false);
    expect(isValidFolderPath('valid~name')).toBe(true);
  });

  it('uses a collision-free fallback when a default would duplicate an earlier field', () => {
    const resolved = resolveVaultFolders({ inbox: 'Objetivos' });
    expect(resolved.inbox).toBe('Objetivos');
    expect(resolved.objectives).toBe('Objetivos 2');
    expect(duplicateFolderFields(resolved).size).toBe(0);
  });

  it('treats a non-numeric secondaryGoalLimit as auto', () => {
    expect(resolveRitualPrefs({ secondaryGoalLimit: 'many' }).secondaryGoalLimit).toBe('auto');
    expect(resolveRitualPrefs({ secondaryGoalLimit: 4 }).secondaryGoalLimit).toBe(4);
    expect(resolveRitualPrefs({ secondaryGoalLimit: 0 }).secondaryGoalLimit).toBe(0);
  });
});

describe('backendPrefill', () => {
  it('emits no overrides for empty input', () => {
    expect(backendPrefill({})).toEqual({ vaultFolders: {}, ritual: {} });
  });

  it('maps non-empty config folder names and skips blank/missing ones', () => {
    const pre = backendPrefill({
      vaultInboxFolder: '  Entrada  ',
      dailyNotesFolder: '   ',
    });
    expect(pre.vaultFolders).toEqual({ inbox: 'Entrada' });
    expect(pre.vaultFolders.dailyNotes).toBeUndefined();
  });

  it('maps all four managed folder keys end-to-end', () => {
    const pre = backendPrefill({
      vaultInboxFolder: 'Inbox BE',
      vaultObjectivesFolder: '  Metas BE ',
      dailyNotesFolder: 'Diario BE',
      vaultSkillsFolder: 'Habilidades BE',
    });
    expect(pre.vaultFolders).toEqual({
      inbox: 'Inbox BE',
      objectives: 'Metas BE',
      dailyNotes: 'Diario BE',
      skills: 'Habilidades BE',
    });
  });

  it('an explicit backend null emits the default — a cleared/never-set key cannot be resurrected by a stale cache', () => {
    // GET /config reports unset public keys as null. The backend's effective
    // folder is then its own default, so the wizard must hydrate to that —
    // not to whatever the ui-preferences blob still holds (#1819).
    const pre = backendPrefill({
      vaultObjectivesFolder: null,
      dailyNotesFolder: null,
      vaultSkillsFolder: null,
    });
    expect(pre.vaultFolders).toEqual({
      objectives: DEFAULT_VAULT_FOLDERS.objectives,
      dailyNotes: DEFAULT_VAULT_FOLDERS.dailyNotes,
      skills: DEFAULT_VAULT_FOLDERS.skills,
    });
    const folders = resolveVaultFolders({
      inbox: 'Inbox viejo',
      objectives: 'Metas viejas',
      dailyNotes: 'Diario viejo',
      skills: 'Skills viejas',
      ...pre.vaultFolders,
    });
    expect(folders.objectives).toBe('Objetivos');
    expect(folders.dailyNotes).toBe('Diario');
    expect(folders.skills).toBe('Habilidades');
    expect(folders.inbox).toBe('Inbox viejo'); // untouched: no override emitted
  });

  it('malformed and non-string folder values emit no override', () => {
    const pre = backendPrefill({
      vaultObjectivesFolder: 42,
      vaultSkillsFolder: { name: 'Skills' },
    });
    expect(pre.vaultFolders.objectives).toBeUndefined();
    expect(pre.vaultFolders.skills).toBeUndefined();
  });

  it('parses the cutoff hour string into an int and rejects out-of-range', () => {
    expect(backendPrefill({ cutoffHour: '6' }).ritual.dayCutoffHour).toBe(6);
    expect(backendPrefill({ cutoffHour: '99' }).ritual.dayCutoffHour).toBeUndefined();
    expect(backendPrefill({ cutoffHour: 'abc' }).ritual.dayCutoffHour).toBeUndefined();
    // null/absent must not collapse into 0 via Number(null).
    expect(backendPrefill({ cutoffHour: null }).ritual.dayCutoffHour).toBeUndefined();
    expect(backendPrefill({ cutoffHour: '' }).ritual.dayCutoffHour).toBeUndefined();
  });

  it('keeps the backend Monday=0 weekday convention', () => {
    expect(backendPrefill({ reviewWeekday: 5 }).ritual.weeklyReviewDay).toBe(5);
    expect(backendPrefill({ reviewWeekday: 7 }).ritual.weeklyReviewDay).toBeUndefined();
  });

  it('maps the secondary limit: number → manual cap, null → auto, malformed → no override', () => {
    expect(backendPrefill({ secondaryLimit: 3 }).ritual.secondaryGoalLimit).toBe(3);
    // 0 is a valid backend manual cap: no secondary goals for the day.
    expect(backendPrefill({ secondaryLimit: 0 }).ritual.secondaryGoalLimit).toBe(0);
    expect(backendPrefill({ secondaryLimit: null }).ritual.secondaryGoalLimit).toBe('auto');
    expect(backendPrefill({ secondaryLimit: 'many' }).ritual.secondaryGoalLimit).toBeUndefined();
    expect(backendPrefill({ secondaryLimit: 99 }).ritual.secondaryGoalLimit).toBeUndefined();
    // undefined = fetch failed / key absent from the payload → no override.
    expect(backendPrefill({ secondaryLimit: undefined }).ritual.secondaryGoalLimit).toBeUndefined();
  });

  it('only honors a real boolean for the startup lock', () => {
    expect(backendPrefill({ startupLock: false }).ritual.startupLock).toBe(false);
    expect(backendPrefill({ startupLock: 'yes' }).ritual.startupLock).toBeUndefined();
  });

  it('feeds the resolvers: sanitized names, clamped ritual, no stale leftovers', () => {
    const pre = backendPrefill({
      vaultInboxFolder: 'Inbox BE',
      dailyNotesFolder: 'bad:name',
      cutoffHour: '2',
      reviewWeekday: 4,
      secondaryLimit: 5,
      startupLock: false,
    });
    const folders = resolveVaultFolders({ ...DEFAULT_VAULT_FOLDERS, ...pre.vaultFolders });
    expect(folders.inbox).toBe('Inbox BE');
    expect(folders.dailyNotes).toBe('Diario'); // invalid backend name → default
    const ritual = resolveRitualPrefs({ ...DEFAULT_RITUAL_PREFS, ...pre.ritual });
    expect(ritual).toEqual({
      dayCutoffHour: 2,
      weeklyReviewDay: 4,
      secondaryGoalLimit: 5,
      startupLock: false,
    });
  });
});

describe('isValidFolderPath', () => {
  it('accepts simple and nested vault-relative names', () => {
    expect(isValidFolderPath('0 - Inbox')).toBe(true);
    expect(isValidFolderPath('Objetivos')).toBe(true);
    expect(isValidFolderPath('Areas/Diario')).toBe(true);
  });

  it('rejects empty, traversal and hidden segments', () => {
    expect(isValidFolderPath('')).toBe(false);
    expect(isValidFolderPath('.')).toBe(false);
    expect(isValidFolderPath('..')).toBe(false);
    expect(isValidFolderPath('a/../b')).toBe(false);
    expect(isValidFolderPath('.obsidian')).toBe(false);
    expect(isValidFolderPath('a//b')).toBe(false);
    expect(isValidFolderPath('bad:name')).toBe(false);
    expect(isValidFolderPath('bad\\name')).toBe(false);
  });
});

describe('wizard progress (pending / completedSteps)', () => {
  it('starts with an empty progress record', () => {
    expect(loadOnboardingState()).toEqual({
      completedSteps: [],
      pending: false,
      completedAt: null,
    });
  });

  it('markOnboardingPending flags the pass without touching step progress', () => {
    markStepCompleted('folders');
    markOnboardingPending();
    const state = loadOnboardingState();
    expect(state.pending).toBe(true);
    expect(state.completedSteps).toEqual(['folders']);
  });

  it('markStepCompleted accumulates steps without duplicates', () => {
    markStepCompleted('folders');
    markStepCompleted('ritual');
    markStepCompleted('folders');
    expect(loadOnboardingState().completedSteps).toEqual(['folders', 'ritual']);
  });

  it('completeOnboarding clears pending and stamps the pass', () => {
    markOnboardingPending();
    markStepCompleted('folders');
    completeOnboarding();
    const state = loadOnboardingState();
    expect(state.pending).toBe(false);
    expect(state.completedAt).not.toBeNull();
    expect(state.completedSteps).toEqual(['folders']);
  });

  it('dismissOnboarding clears pending while keeping answers', () => {
    markOnboardingPending();
    markStepCompleted('folders');
    dismissOnboarding();
    const state = loadOnboardingState();
    expect(state.pending).toBe(false);
    expect(state.completedSteps).toEqual(['folders']);
    expect(state.completedAt).toBeNull();
  });

  it('firstIncompleteStepIndex finds the resume point', () => {
    expect(firstIncompleteStepIndex(ONBOARDING_STEP_IDS, [])).toBe(0);
    expect(firstIncompleteStepIndex(ONBOARDING_STEP_IDS, ['folders', 'ritual'])).toBe(2);
    // A fully completed pass restarts from the top (deliberate re-run).
    expect(firstIncompleteStepIndex(ONBOARDING_STEP_IDS, [...ONBOARDING_STEP_IDS])).toBe(0);
  });
});

describe('persistence into the userSettings blob', () => {
  it('saves folder names and ritual prefs under their own namespaces', () => {
    saveVaultFolders({ inbox: 'In', objectives: 'Obj', dailyNotes: 'Dia', skills: 'Ski' });
    saveRitualPrefs({
      dayCutoffHour: 6,
      weeklyReviewDay: 5,
      secondaryGoalLimit: 2,
      startupLock: false,
    });

    const blob = loadUserSettings();
    expect(blob.vaultFolders).toEqual({
      inbox: 'In',
      objectives: 'Obj',
      dailyNotes: 'Dia',
      skills: 'Ski',
    });
    expect(blob.ritual).toEqual({
      dayCutoffHour: 6,
      weeklyReviewDay: 5,
      secondaryGoalLimit: 2,
      startupLock: false,
    });
  });

  it('mergeUserSettings deep-merges the new sections instead of replacing them', () => {
    const merged = mergeUserSettings(
      {
        vaultFolders: { inbox: 'A', objectives: 'B' },
        ritual: { dayCutoffHour: 2, startupLock: false },
        onboarding: { completedSteps: ['folders'], pending: true },
      },
      {
        vaultFolders: { skills: 'C' },
        ritual: { weeklyReviewDay: 1 },
        onboarding: { pending: false },
      }
    );
    expect(merged.vaultFolders).toEqual({ inbox: 'A', objectives: 'B', skills: 'C' });
    expect(merged.ritual).toEqual({ dayCutoffHour: 2, weeklyReviewDay: 1, startupLock: false });
    expect(merged.onboarding).toEqual({ completedSteps: ['folders'], pending: false });
  });

  it('patches do not leak across namespaces', () => {
    saveRitualPrefs(DEFAULT_RITUAL_PREFS);
    const blob = loadUserSettings();
    expect(blob.ritual).toEqual(DEFAULT_RITUAL_PREFS);
    expect(blob.vaultFolders).toEqual({});
  });
});
