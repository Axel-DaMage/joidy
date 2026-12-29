import { describe, it, expect, vi, beforeEach } from 'vitest';
import { get } from 'svelte/store';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    github: {
      vault: {
        status: vi.fn(),
        link: vi.fn(),
        unlink: vi.fn(),
        pull: vi.fn(),
        push: vi.fn(),
        commit: vi.fn(),
      },
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import {
  vaultGit,
  resetVaultGit,
  refreshVaultGitStatus,
  linkVaultRepo,
  unlinkVaultRepo,
  pullVaultRepo,
  pushVaultRepo,
  commitVaultRepo,
  applyVaultGitWsState,
  repoDisplayName,
} from './vaultGit';

const LINKED_STATUS = {
  ok: true,
  linked: true,
  repo_url: 'https://github.com/acme/notes.git',
  detail: 'synced',
  lastSync: {
    branch: 'main',
    ahead: 2,
    behind: 1,
    dirty: true,
    conflict_state: null,
    last_commit_at: '2026-12-27T10:00:00Z',
    last_push_at: '2026-12-27T10:05:00Z',
    last_pull_at: '2026-12-27T09:50:00Z',
  },
};

describe('vaultGit store (#769)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetVaultGit();
  });

  it('extracts owner/repo from HTTPS git URLs', () => {
    expect(repoDisplayName('https://github.com/acme/notes.git')).toBe('acme/notes');
    expect(repoDisplayName('https://github.com/acme/notes')).toBe('acme/notes');
    expect(repoDisplayName(null)).toBe('');
  });

  it('refreshes status and computes synced state', async () => {
    apiMock.github.vault.status.mockResolvedValue(LINKED_STATUS);

    const ok = await refreshVaultGitStatus();
    expect(ok).toBe(true);

    const state = get(vaultGit);
    expect(state.linked).toBe(true);
    expect(state.repoUrl).toBe('https://github.com/acme/notes.git');
    expect(state.branch).toBe('main');
    expect(state.ahead).toBe(2);
    expect(state.behind).toBe(1);
    expect(state.dirty).toBe(true);
    expect(state.syncState).toBe('synced');
  });

  it('links repo and refetches status post-action', async () => {
    apiMock.github.vault.link.mockResolvedValue({ ok: true, detail: 'linked', lastSync: null });
    apiMock.github.vault.status.mockResolvedValue(LINKED_STATUS);

    const res = await linkVaultRepo('https://github.com/acme/notes', 'main');
    expect(res.ok).toBe(true);
    expect(apiMock.github.vault.link).toHaveBeenCalledWith('https://github.com/acme/notes', 'main', {
      silent: true,
    });
    expect(apiMock.github.vault.status).toHaveBeenCalledTimes(1);
    expect(get(vaultGit).linked).toBe(true);
  });

  it('records error state when link fails', async () => {
    apiMock.github.vault.link.mockRejectedValue(new Error('Host not allowed'));

    const res = await linkVaultRepo('https://evil.example/repo');
    expect(res.ok).toBe(false);
    expect(res.error).toBe('Host not allowed');
    expect(get(vaultGit).syncState).toBe('error');
  });

  it('unlinks repo and refetches status', async () => {
    apiMock.github.vault.unlink.mockResolvedValue({ ok: true, detail: 'unlinked', lastSync: null });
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

    const res = await unlinkVaultRepo();
    expect(res.ok).toBe(true);
    expect(apiMock.github.vault.unlink).toHaveBeenCalledTimes(1);
    expect(apiMock.github.vault.status).toHaveBeenCalledTimes(1);
    expect(get(vaultGit).linked).toBe(false);
    expect(get(vaultGit).syncState).toBe('idle');
  });

  it('runs pull, push, and commit and refetches status after each op', async () => {
    apiMock.github.vault.pull.mockResolvedValue({ ok: true, detail: 'pulled', lastSync: null });
    apiMock.github.vault.push.mockResolvedValue({ ok: true, detail: 'pushed', lastSync: null });
    apiMock.github.vault.commit.mockResolvedValue({ ok: true, detail: 'committed', lastSync: null });
    apiMock.github.vault.status.mockResolvedValue(LINKED_STATUS);

    expect((await pullVaultRepo()).ok).toBe(true);
    expect((await pushVaultRepo()).ok).toBe(true);
    expect((await commitVaultRepo('manual save')).ok).toBe(true);

    expect(apiMock.github.vault.commit).toHaveBeenCalledWith('manual save', { silent: true });
    expect(apiMock.github.vault.status).toHaveBeenCalledTimes(3);
  });

  it('merges live WebSocket vault.git.status updates and flags conflicts', () => {
    applyVaultGitWsState({
      branch: 'main',
      ahead: 3,
      behind: 2,
      conflict_state: 'conflict',
    });

    const state = get(vaultGit);
    expect(state.ahead).toBe(3);
    expect(state.behind).toBe(2);
    expect(state.conflictState).toBe('conflict');
    expect(state.syncState).toBe('conflict');
  });
});
