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
  completeOnboarding,
  dismissOnboarding,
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
});

describe('resolveRitualPrefs', () => {
  it('returns defaults when nothing is stored', () => {
    expect(resolveRitualPrefs(null)).toEqual(DEFAULT_RITUAL_PREFS);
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

  it('treats a non-numeric secondaryGoalLimit as auto', () => {
    expect(resolveRitualPrefs({ secondaryGoalLimit: 'many' }).secondaryGoalLimit).toBe('auto');
    expect(resolveRitualPrefs({ secondaryGoalLimit: 4 }).secondaryGoalLimit).toBe(4);
  });
});

describe('isValidFolderPath', () => {
  it('accepts simple and nested vault-relative names', () => {
    expect(isValidFolderPath('0 - Inbox')).toBe(true);
    expect(isValidFolderPath('Objetivos')).toBe(true);
    expect(isValidFolderPath('Areas/Diario')).toBe(true);
  });

  it('rejects empty, traversal, hidden and internal segments', () => {
    expect(isValidFolderPath('')).toBe(false);
    expect(isValidFolderPath('.')).toBe(false);
    expect(isValidFolderPath('..')).toBe(false);
    expect(isValidFolderPath('a/../b')).toBe(false);
    expect(isValidFolderPath('.obsidian')).toBe(false);
    expect(isValidFolderPath('_joidy')).toBe(false);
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
