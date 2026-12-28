import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';

const {
  getConditionsMock,
  updateConditionsMock,
  resetConditionsMock,
  getStatusMock,
  getGitignoreMock,
  updateGitignoreMock,
} = vi.hoisted(() => ({
  getConditionsMock: vi.fn(),
  updateConditionsMock: vi.fn(),
  resetConditionsMock: vi.fn(),
  getStatusMock: vi.fn(),
  getGitignoreMock: vi.fn(),
  updateGitignoreMock: vi.fn(),
}));

vi.mock('$lib/api', () => ({
  api: {
    vaultGit: {
      getConditions: getConditionsMock,
      updateConditions: updateConditionsMock,
      resetConditions: resetConditionsMock,
      getStatus: getStatusMock,
      getGitignore: getGitignoreMock,
      updateGitignore: updateGitignoreMock,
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
    getGitignoreMock.mockResolvedValue({ content: '.obsidian/\n', exists: true });
    updateGitignoreMock.mockImplementation(async ({ content }) => ({ content, exists: true }));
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

  it('edits and saves the vault .gitignore from the auto-commit section', async () => {
    const { getByLabelText, getByText } = render(SettingsVaultGitConditions);
    await waitFor(() => expect(getByText('Editar .gitignore')).toBeTruthy());

    const editor = getByLabelText('Contenido de .gitignore') as HTMLTextAreaElement;
    await fireEvent.input(editor, { target: { value: '.obsidian/\n*.tmp\n' } });
    await fireEvent.click(getByText('Guardar .gitignore'));

    await waitFor(() => expect(updateGitignoreMock).toHaveBeenCalledTimes(1));
    expect(updateGitignoreMock.mock.calls[0][0]).toEqual({ content: '.obsidian/\n*.tmp\n' });
  });

  it('preserves loaded .gitignore content even when getConditions fails', async () => {
    getConditionsMock.mockRejectedValueOnce(new Error('network error'));
    getGitignoreMock.mockResolvedValueOnce({ content: '.obsidian/\nsecret/\n', exists: true });

    const { getByLabelText } = render(SettingsVaultGitConditions);
    await waitFor(() => {
      const editor = getByLabelText('Contenido de .gitignore') as HTMLTextAreaElement;
      expect(editor.value).toBe('.obsidian/\nsecret/\n');
    });
  });

  it('rejects non-digit pasted thresholds instead of truncating to a wrong number', async () => {
    const { getByLabelText, getByText } = render(SettingsVaultGitConditions);
    await waitFor(() => expect(getByText('Guardar condiciones')).toBeTruthy());

    const changesInput = getByLabelText('Al cambiar N archivos') as HTMLInputElement;
    expect(changesInput.value).toBe('5');

    await fireEvent.input(changesInput, { target: { value: '1,000' } });
    expect(changesInput.value).toBe('5');

    await fireEvent.click(getByText('Guardar condiciones'));
    expect(updateConditionsMock).not.toHaveBeenCalled();
  });
});
