import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';

const { apiMock, showNotificationMock } = vi.hoisted(() => ({
  apiMock: {
    github: {
      vault: {
        status: vi.fn(),
        pull: vi.fn(),
        push: vi.fn(),
        commit: vi.fn(),
        unlink: vi.fn(),
      },
    },
  },
  showNotificationMock: vi.fn(),
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/stores/notifications', () => ({ showNotification: showNotificationMock }));
vi.mock('$lib/utils/openExternal', () => ({ openExternal: vi.fn() }));
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

const STRINGS: Record<string, string> = {
  'vaultGit.status.notLinkedTitle': 'No repository linked',
  'vaultGit.status.notLinkedDesc': 'Link a GitHub repository to synchronize your Obsidian vault via Git.',
  'vaultGit.settings.linkRepoButton': 'Link notes repo',
  'createRepo.button': 'Initialize vault on GitHub',
  'vaultGit.status.stateSynced': 'Synced',
  'vaultGit.status.pull': 'Pull',
  'vaultGit.status.push': 'Push',
  'vaultGit.status.commit': 'Commit',
  'vaultGit.status.unlink': 'Unlink',
  'vaultGit.status.lastCommit': 'Last commit',
  'vaultGit.status.lastPush': 'Last push',
  'vaultGit.status.lastPull': 'Last pull',
  'vaultGit.status.never': 'Never',
  'vaultGit.status.refresh': 'Refresh status',
  'vaultGit.status.pullSuccess': 'Pulled latest changes from remote',
  'vaultGit.status.pushSuccess': 'Pushed local commits to remote',
  'vaultGit.status.commitSuccess': 'Committed vault changes',
  'vaultGit.status.unlinkSuccess': 'Unlinked repository from vault',
};

vi.mock('svelte-i18n', () => ({
  t: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (fn: (v: (k: string, opts?: { values?: Record<string, unknown> }) => string) => void) => {
      fn((k: string, opts?: { values?: Record<string, unknown> }) => {
        if (k === 'vaultGit.status.ahead') return `${opts?.values?.count ?? 0} ahead`;
        if (k === 'vaultGit.status.behind') return `${opts?.values?.count ?? 0} behind`;
        return STRINGS[k] ?? k;
      });
      return { unsubscribe() {} };
    },
  },
}));

import VaultSyncStatus from './VaultSyncStatus.svelte';
import { resetVaultGit } from '$lib/stores/vaultGit';

const LINKED_RESPONSE = {
  ok: true,
  linked: true,
  repo_url: 'https://github.com/acme/notes',
  detail: 'ok',
  lastSync: {
    branch: 'main',
    ahead: 2,
    behind: 1,
    dirty: false,
    conflict_state: null,
    last_commit_at: '2026-12-27T10:00:00Z',
    last_push_at: '2026-12-27T10:05:00Z',
    last_pull_at: null,
  },
};

describe('VaultSyncStatus.svelte (#769)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    resetVaultGit();
  });

  it('shows empty state with link button when unlinked', async () => {
    apiMock.github.vault.status.mockResolvedValue({
      ok: true,
      linked: false,
      repo_url: null,
      detail: '',
      lastSync: {
        branch: null,
        ahead: 0,
        behind: 0,
        dirty: false,
        conflict_state: null,
        last_commit_at: null,
        last_push_at: null,
        last_pull_at: null,
      },
    });
    const onOpenPicker = vi.fn();

    const { getByText, getByRole } = render(VaultSyncStatus, { onOpenPicker });
    await waitFor(() => expect(getByText('No repository linked')).toBeTruthy());

    await fireEvent.click(getByRole('button', { name: 'Link notes repo' }));
    expect(onOpenPicker).toHaveBeenCalledTimes(1);
  });

  it('shows a create-repo entry point in the empty state when provided', async () => {
    apiMock.github.vault.status.mockResolvedValue({
      ok: true,
      linked: false,
      repo_url: null,
      detail: '',
      lastSync: {
        branch: null,
        ahead: 0,
        behind: 0,
        dirty: false,
        conflict_state: null,
        last_commit_at: null,
        last_push_at: null,
        last_pull_at: null,
      },
    });
    const onOpenCreate = vi.fn();

    const { getByText, getByRole } = render(VaultSyncStatus, {
      onOpenPicker: vi.fn(),
      onOpenCreate,
    });
    await waitFor(() => expect(getByText('No repository linked')).toBeTruthy());

    await fireEvent.click(getByRole('button', { name: 'Initialize vault on GitHub' }));
    expect(onOpenCreate).toHaveBeenCalledTimes(1);
  });

  it('renders linked repo metadata and triggers pull, push, commit, and unlink', async () => {
    apiMock.github.vault.status.mockResolvedValue(LINKED_RESPONSE);
    apiMock.github.vault.pull.mockResolvedValue({ ok: true, detail: 'pulled', lastSync: null });
    apiMock.github.vault.push.mockResolvedValue({ ok: true, detail: 'pushed', lastSync: null });
    apiMock.github.vault.commit.mockResolvedValue({ ok: true, detail: 'committed', lastSync: null });
    apiMock.github.vault.unlink.mockResolvedValue({ ok: true, detail: 'unlinked', lastSync: null });

    const { getByText, getByRole } = render(VaultSyncStatus);
    await waitFor(() => expect(getByText('acme/notes')).toBeTruthy());
    expect(getByText('main')).toBeTruthy();
    expect(getByText('Synced')).toBeTruthy();
    expect(getByText('2 ahead')).toBeTruthy();
    expect(getByText('1 behind')).toBeTruthy();

    await fireEvent.click(getByRole('button', { name: 'Pull' }));
    await waitFor(() => expect(apiMock.github.vault.pull).toHaveBeenCalledTimes(1));

    await fireEvent.click(getByRole('button', { name: 'Push' }));
    await waitFor(() => expect(apiMock.github.vault.push).toHaveBeenCalledTimes(1));

    await fireEvent.click(getByRole('button', { name: 'Commit' }));
    await waitFor(() => expect(apiMock.github.vault.commit).toHaveBeenCalledTimes(1));

    await fireEvent.click(getByRole('button', { name: 'Unlink' }));
    await waitFor(() => expect(apiMock.github.vault.unlink).toHaveBeenCalledTimes(1));
  });
});
