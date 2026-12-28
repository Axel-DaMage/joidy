import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';

const { getConditionsMock, updateConditionsMock, resetConditionsMock, getStatusMock } = vi.hoisted(
  () => ({
    getConditionsMock: vi.fn(),
    updateConditionsMock: vi.fn(),
    resetConditionsMock: vi.fn(),
    getStatusMock: vi.fn(),
  })
);

vi.mock('$lib/api', () => ({
  api: {
    vaultGit: {
      getConditions: getConditionsMock,
      updateConditions: updateConditionsMock,
      resetConditions: resetConditionsMock,
      getStatus: getStatusMock,
    },
  },
}));

import SettingsVaultGitConditions from './SettingsVaultGitConditions.svelte';

const DEFAULT_COND = {
  autoCommit: { enabled: true, intervalMin: 15, onChanges: 5, onSave: false, onIdleSec: null },
  autoPush: { enabled: true, intervalMin: 60, onCommit: false, onCommits: null },
  autoPull: { enabled: true, intervalMin: null, onStartup: true, beforePush: true },
  commitMessage: 'vault sync: {{date}}',
  ignoreObsidianGitConfig: false,
};

describe('SettingsVaultGitConditions (#772)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    getConditionsMock.mockResolvedValue(structuredClone(DEFAULT_COND));
    updateConditionsMock.mockImplementation(async (patch) => ({
      ...structuredClone(DEFAULT_COND),
      ...patch,
      autoCommit: { ...DEFAULT_COND.autoCommit, ...(patch.autoCommit ?? {}) },
      autoPush: { ...DEFAULT_COND.autoPush, ...(patch.autoPush ?? {}) },
      autoPull: { ...DEFAULT_COND.autoPull, ...(patch.autoPull ?? {}) },
    }));
    resetConditionsMock.mockResolvedValue(structuredClone(DEFAULT_COND));
    getStatusMock.mockResolvedValue({
      ok: true,
      linked: true,
      repo_url: 'https://github.com/o/v.git',
      detail: '',
      lastSync: {
        branch: 'main',
        ahead: 0,
        behind: 0,
        dirty: false,
        conflict_state: null,
        last_commit_at: null,
        last_push_at: null,
        last_pull_at: null,
      },
      worker: {
        enabled: true,
        obsidian_git_detected: true,
        schedule: {
          next_commit_in_sec: 180,
          next_push_in_sec: 1500,
          pending_changes: 2,
          pending_commits: 1,
        },
      },
    });
  });

  it('renders live schedule preview and obsidian-git toggle when detected', async () => {
    const { getByTestId, getByText } = render(SettingsVaultGitConditions);
    await waitFor(() => expect(getByText('Próximo commit en ~3 min')).toBeTruthy());
    expect(getByText('Próximo push en ~25 min')).toBeTruthy();
    expect(getByTestId('obsidian-git-toggle')).toBeTruthy();
  });

  it('saves updated conditions via PUT and resets via POST', async () => {
    const { getByLabelText, getByText } = render(SettingsVaultGitConditions);
    await waitFor(() => expect(getByText('Guardar condiciones')).toBeTruthy());

    const pushToggle = getByLabelText('Activar auto-push') as HTMLInputElement;
    await fireEvent.click(pushToggle);

    await fireEvent.click(getByText('Guardar condiciones'));
    await waitFor(() => expect(updateConditionsMock).toHaveBeenCalledTimes(1));
    expect(updateConditionsMock.mock.calls[0][0]).toEqual({
      autoPush: { enabled: false },
    });

    await fireEvent.click(getByText('Restablecer'));
    await waitFor(() => expect(resetConditionsMock).toHaveBeenCalledTimes(1));
  });
});
