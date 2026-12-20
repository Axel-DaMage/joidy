import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';

// Regression coverage for #1819: backend hydration must fetch every managed
// folder key — vault_objectives_folder and vault_skills_folder were missing
// from the prefill, so a wizard re-run (or its Skip path, which re-applies
// the cached answer) could silently revert folder names the user had since
// renamed through Settings → Vault.

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    config: {
      get: vi.fn(),
      update: vi.fn(),
      setup: vi.fn(),
    },
    goals: {
      reviewStatus: vi.fn(),
      updateReviewSettings: vi.fn(),
    },
    userSettings: {
      get: vi.fn(),
      set: vi.fn(),
    },
    folders: {
      list: vi.fn(),
      create: vi.fn(),
    },
    auth: {
      login: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

vi.mock('$lib/stores/notifications', () => ({
  showNotification: vi.fn(),
}));

vi.mock('$lib/stores/ritual', () => ({
  refreshRitual: vi.fn().mockResolvedValue(undefined),
}));

import SetupWizard from './SetupWizard.svelte';
import { session } from '$lib/stores/session';
import { saveVaultFolders } from '$lib/utils/onboardingPrefs';

const SESSION_RESET_EVENT = 'joidy:session-reset';

function seedSession() {
  session.login({
    id: '1',
    username: 'user',
    token: 'tok',
    refreshToken: 'rtok',
    preferences: { theme: 'dark', timezone: 'UTC', language: 'en' },
    createdAt: new Date().toISOString(),
  });
}

function mockBackend(overrides: Record<string, unknown> = {}) {
  apiMock.config.get.mockResolvedValue({
    vault_inbox_folder: 'Inbox BE',
    vault_objectives_folder: 'Metas BE',
    daily_notes_folder: 'Diario BE',
    vault_skills_folder: 'Skills BE',
    ritual_day_cutoff_hour: '4',
    configured_keys: [],
    ...overrides,
  });
  apiMock.goals.reviewStatus.mockResolvedValue({ review_weekday: 0 });
  apiMock.userSettings.get.mockImplementation((key: string) =>
    Promise.resolve({ key, value: null })
  );
  apiMock.userSettings.set.mockResolvedValue({ key: 'x', value: null });
  apiMock.folders.list.mockResolvedValue({ folders: [] });
  apiMock.folders.create.mockResolvedValue({ status: 'ok' });
  apiMock.config.update.mockResolvedValue({ status: 'ok' });
  apiMock.goals.updateReviewSettings.mockResolvedValue({});
}

function inputValue(container: HTMLElement, id: string): string {
  return (container.querySelector<HTMLInputElement>(`#${id}`) as HTMLInputElement).value;
}

beforeEach(() => {
  vi.clearAllMocks();
  cleanup();
  localStorage.clear();
  window.dispatchEvent(new Event(SESSION_RESET_EVENT));
});

describe('SetupWizard — backend folder hydration (#1819)', () => {
  it('hydrates all four managed folders over a stale localStorage cache on re-run', async () => {
    // The user renamed the folders in Settings after the first wizard pass —
    // the blob is stale and must lose to the backend values.
    saveVaultFolders({
      inbox: 'Inbox viejo',
      objectives: 'Metas viejas',
      dailyNotes: 'Diario viejo',
      skills: 'Skills viejas',
    });
    seedSession();
    mockBackend();

    const { container } = render(SetupWizard, { mode: 'rerun', onClose: vi.fn() });

    await waitFor(() => {
      expect(inputValue(container, 'ob-objectives')).toBe('Metas BE');
    });
    expect(inputValue(container, 'ob-inbox')).toBe('Inbox BE');
    expect(inputValue(container, 'ob-daily')).toBe('Diario BE');
    expect(inputValue(container, 'ob-skills')).toBe('Skills BE');
  });

  it('skipping the folders step re-applies backend values, never the stale cache', async () => {
    saveVaultFolders({
      inbox: 'Inbox viejo',
      objectives: 'Metas viejas',
      dailyNotes: 'Diario viejo',
      skills: 'Skills viejas',
    });
    seedSession();
    mockBackend();

    const { container } = render(SetupWizard, { mode: 'rerun', onClose: vi.fn() });

    await waitFor(() => {
      expect(inputValue(container, 'ob-objectives')).toBe('Metas BE');
    });

    await fireEvent.click(container.querySelector('.skip-btn') as HTMLButtonElement);

    await waitFor(() => {
      expect(apiMock.config.update).toHaveBeenCalled();
    });
    expect(apiMock.config.update).toHaveBeenCalledWith({
      daily_notes_folder: 'Diario BE',
      vault_inbox_folder: 'Inbox BE',
      vault_objectives_folder: 'Metas BE',
      vault_skills_folder: 'Skills BE',
    });
    // The non-inbox managed folders are created best-effort (the loop runs
    // after the config update resolves); the inbox is deliberately left to
    // its server-side rename/adopt/create matrix.
    await waitFor(() => {
      expect(apiMock.folders.create).toHaveBeenCalledTimes(3);
    });
    const created = apiMock.folders.create.mock.calls.map((c) => c[0]);
    expect(created).toEqual(['Metas BE', 'Diario BE', 'Skills BE']);
  });

  it('a cleared backend key hydrates to the default instead of resurrecting a stale name', async () => {
    // daily_notes_folder is CLEARABLE: the user wiped it in Settings, so the
    // backend's effective folder is the default "Diario" — a wizard re-run
    // must not push the old cached name back.
    saveVaultFolders({
      inbox: 'Inbox viejo',
      objectives: 'Metas viejas',
      dailyNotes: 'Diario viejo',
      skills: 'Skills viejas',
    });
    seedSession();
    mockBackend({ daily_notes_folder: null });

    const { container } = render(SetupWizard, { mode: 'rerun', onClose: vi.fn() });

    await waitFor(() => {
      expect(inputValue(container, 'ob-daily')).toBe('Diario');
    });
  });
});
