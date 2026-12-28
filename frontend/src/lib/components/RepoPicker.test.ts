import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';

const { apiMock, showNotificationMock } = vi.hoisted(() => ({
  apiMock: {
    github: {
      repos: vi.fn(),
      orgs: vi.fn(),
      orgRepos: vi.fn(),
      vault: {
        link: vi.fn(),
        status: vi.fn(),
      },
    },
  },
  showNotificationMock: vi.fn(),
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/stores/notifications', () => ({ showNotification: showNotificationMock }));
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

const STRINGS: Record<string, string> = {
  'vaultGit.picker.title': 'Link a repository',
  'vaultGit.picker.scopeTabs': 'Repository scope',
  'vaultGit.picker.tabAll': 'All',
  'vaultGit.picker.tabPersonal': 'Personal',
  'vaultGit.picker.searchPlaceholder': 'Search repositories by name or description...',
  'vaultGit.picker.empty': 'No repositories found',
  'vaultGit.picker.linkButton': 'Link',
  'vaultGit.picker.linking': 'Linking…',
  'vaultGit.picker.linkedBadge': 'Linked',
  'vaultGit.picker.linkedConfirmation': 'Repository linked',
  'vaultGit.picker.linkedToast': 'Repository linked',
  'vaultGit.picker.retry': 'Retry',
  'vaultGit.picker.linkError': 'Could not link repository',
  'modalDialog.close': 'Close',
};

vi.mock('svelte-i18n', () => ({
  t: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (fn: (v: (k: string) => string) => void) => {
      fn((k: string) => STRINGS[k] ?? k);
      return { unsubscribe() {} };
    },
  },
}));

import RepoPicker from './RepoPicker.svelte';
import { resetVaultGit } from '$lib/stores/vaultGit';

const PERSONAL_REPOS = [
  {
    id: 1,
    name: 'my-vault',
    full_name: 'alice/my-vault',
    description: 'Personal Obsidian notes',
    private: true,
    url: 'https://github.com/alice/my-vault',
    default_branch: 'main',
    stargazers_count: 5,
    updated_at: '2026-12-27T10:00:00Z',
    color: '#888',
  },
  {
    id: 2,
    name: 'dotfiles',
    full_name: 'alice/dotfiles',
    description: 'Shell config',
    private: false,
    url: 'https://github.com/alice/dotfiles',
    default_branch: 'main',
    stargazers_count: 12,
    updated_at: '2026-12-26T10:00:00Z',
    color: '#888',
  },
];

const ORG_REPOS = [
  {
    id: 3,
    name: 'team-wiki',
    full_name: 'acme/team-wiki',
    description: 'Shared engineering handbook',
    private: true,
    url: 'https://github.com/acme/team-wiki',
    default_branch: 'main',
    stargazers_count: 3,
    updated_at: '2026-12-27T08:00:00Z',
    color: '#888',
  },
];

describe('RepoPicker.svelte (#769)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    resetVaultGit();
    apiMock.github.repos.mockResolvedValue({ repos: PERSONAL_REPOS });
    apiMock.github.orgs.mockResolvedValue({
      orgs: [{ login: 'acme', id: 99, avatar_url: null, avatarUrl: null, name: 'Acme' }],
    });
    apiMock.github.orgRepos.mockResolvedValue({ repos: ORG_REPOS });
    apiMock.github.vault.status.mockResolvedValue({
      ok: true,
      linked: true,
      repo_url: 'https://github.com/alice/my-vault',
      detail: 'linked',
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
    });
  });

  it('loads personal and org repos, switches tabs, and filters by search', async () => {
    const { getByText, queryByText, getByRole } = render(RepoPicker, { open: true });

    await waitFor(() => expect(getByText('alice/my-vault')).toBeTruthy());
    // "All" tab shows both personal and org repos
    expect(getByText('acme/team-wiki')).toBeTruthy();

    // Switch to Personal tab
    await fireEvent.click(getByRole('tab', { name: 'Personal' }));
    expect(getByText('alice/my-vault')).toBeTruthy();
    expect(queryByText('acme/team-wiki')).toBeNull();

    // Switch to Org tab
    await fireEvent.click(getByRole('tab', { name: 'acme' }));
    expect(getByText('acme/team-wiki')).toBeTruthy();
    expect(queryByText('alice/my-vault')).toBeNull();

    // Search filters by description in real time, and shows exact empty state
    const search = getByRole('searchbox');
    await fireEvent.input(search, { target: { value: 'handbook' } });
    expect(getByText('acme/team-wiki')).toBeTruthy();

    await fireEvent.input(search, { target: { value: 'no-such-repo-xyz' } });
    expect(getByText('No repositories found')).toBeTruthy();
  });

  it('links a repository on click and displays confirmation', async () => {
    apiMock.github.vault.link.mockResolvedValue({ ok: true, detail: 'linked', lastSync: null });
    const onLinked = vi.fn();

    const { getAllByRole, getByText } = render(RepoPicker, { open: true, onLinked });
    await waitFor(() => expect(getByText('alice/my-vault')).toBeTruthy());

    const linkButtons = getAllByRole('button', { name: 'Link' });
    await fireEvent.click(linkButtons[0]);

    await waitFor(() =>
      expect(apiMock.github.vault.link).toHaveBeenCalledWith(
        'https://github.com/alice/my-vault',
        'main',
        { silent: true }
      )
    );
    expect(onLinked).toHaveBeenCalledTimes(1);
    expect(getByText('Repository linked')).toBeTruthy();
  });

  it('shows error message with retry option when linking fails', async () => {
    apiMock.github.vault.link
      .mockRejectedValueOnce(new Error('Network error'))
      .mockResolvedValueOnce({ ok: true, detail: 'linked', lastSync: null });

    const { getAllByRole, getByText, getByRole } = render(RepoPicker, { open: true });
    await waitFor(() => expect(getByText('alice/my-vault')).toBeTruthy());

    await fireEvent.click(getAllByRole('button', { name: 'Link' })[0]);
    await waitFor(() => expect(getByText('Network error')).toBeTruthy());

    await fireEvent.click(getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(apiMock.github.vault.link).toHaveBeenCalledTimes(2));
  });
});
