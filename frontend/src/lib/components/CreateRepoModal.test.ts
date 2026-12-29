import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import { readable } from 'svelte/store';

const mockOrgs = vi.fn();
const mockInitVaultRepo = vi.fn();
const mockOpenExternal = vi.fn();

vi.mock('svelte-i18n', () => ({
  t: readable((key: string) => key),
}));

vi.mock('$lib/api', () => ({
  api: {
    github: {
      orgs: (...args: unknown[]) => mockOrgs(...args),
      initVaultRepo: (...args: unknown[]) => mockInitVaultRepo(...args),
    },
  },
}));

vi.mock('$lib/utils/openExternal', () => ({
  openExternal: (...args: unknown[]) => mockOpenExternal(...args),
}));

vi.mock('$lib/actions/focusTrap', () => ({
  focusTrap: () => ({ destroy() {} }),
}));

import CreateRepoModal, { REPO_NAME_RE } from './CreateRepoModal.svelte';

describe('CreateRepoModal (#770)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mockOrgs.mockResolvedValue({
      orgs: [{ login: 'acme-org', name: 'Acme Org', id: 1, avatar_url: null, description: null, url: null }],
    });
  });

  it('validates repo name format against GitHub rules', () => {
    expect(REPO_NAME_RE.test('my-vault')).toBe(true);
    expect(REPO_NAME_RE.test('ab')).toBe(true);
    expect(REPO_NAME_RE.test('notes-2026')).toBe(true);
    expect(REPO_NAME_RE.test('a')).toBe(false);
    expect(REPO_NAME_RE.test('My-Vault')).toBe(false);
    expect(REPO_NAME_RE.test('-leading')).toBe(false);
    expect(REPO_NAME_RE.test('trailing-')).toBe(false);
    expect(REPO_NAME_RE.test('has space')).toBe(false);
  });

  it('shows validation error on invalid name and disables submit', async () => {
    const { container } = render(CreateRepoModal, { open: true, username: 'alice' });
    await tick();

    const nameInput = container.querySelector('#init-repo-name') as HTMLInputElement;
    await fireEvent.input(nameInput, { target: { value: 'Bad Name!' } });
    await fireEvent.blur(nameInput);
    await tick();

    expect(container.querySelector('.field-error')?.textContent).toBe('createRepo.nameError');
    const submitBtn = container.querySelector('.btn.primary') as HTMLButtonElement;
    expect(submitBtn.disabled).toBe(true);
  });

  it('submits form and displays success state with Open on GitHub link', async () => {
    mockInitVaultRepo.mockResolvedValue({
      ok: true,
      partial: false,
      repoUrl: 'https://github.com/alice/my-vault',
      cloneUrl: 'https://github.com/alice/my-vault.git',
      fullName: 'alice/my-vault',
      branch: 'main',
      commitSha: 'deadbeef1234',
      pushed: true,
      remote: 'origin',
      gitignoreCreated: true,
      failedStep: null,
      detail: 'pushed',
    });

    const onSuccess = vi.fn();
    const { container } = render(CreateRepoModal, { open: true, username: 'alice', onSuccess });
    await tick();

    const nameInput = container.querySelector('#init-repo-name') as HTMLInputElement;
    await fireEvent.input(nameInput, { target: { value: 'my-vault' } });
    await tick();

    const submitBtn = container.querySelector('.btn.primary') as HTMLButtonElement;
    expect(submitBtn.disabled).toBe(false);
    await fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(container.querySelector('[data-testid="create-repo-success"]')).not.toBeNull();
    });

    expect(mockInitVaultRepo).toHaveBeenCalledWith({
      name: 'my-vault',
      description: undefined,
      private: true,
      org: undefined,
      branch: 'main',
      commit_message: 'Initial commit from Joidy',
      auto_push: true,
    });
    const link = container.querySelector('.open-github-link') as HTMLAnchorElement;
    expect(link).not.toBeNull();
    expect(link.getAttribute('href')).toBe('https://github.com/alice/my-vault');
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('shows partial failure with failed step and preserves repo link', async () => {
    mockInitVaultRepo.mockResolvedValue({
      ok: false,
      partial: true,
      repoUrl: 'https://github.com/alice/partial-vault',
      cloneUrl: 'https://github.com/alice/partial-vault.git',
      fullName: 'alice/partial-vault',
      branch: 'main',
      commitSha: 'abc1234',
      pushed: false,
      remote: 'origin',
      gitignoreCreated: true,
      failedStep: 'push',
      detail: 'push: remote rejected',
    });

    const { container } = render(CreateRepoModal, { open: true, username: 'alice' });
    await tick();

    const nameInput = container.querySelector('#init-repo-name') as HTMLInputElement;
    await fireEvent.input(nameInput, { target: { value: 'partial-vault' } });
    await tick();

    await fireEvent.click(container.querySelector('.btn.primary') as HTMLButtonElement);

    await waitFor(() => {
      expect(container.querySelector('[data-testid="create-repo-partial"]')).not.toBeNull();
    });

    expect(container.querySelector('[data-step="push"]')?.getAttribute('data-state')).toBe('error');
    expect(container.querySelector('[data-step="commit"]')?.getAttribute('data-state')).toBe('done');
    const link = container.querySelector('.open-github-link') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('https://github.com/alice/partial-vault');
  });

  it('displays error banner when repo creation fails (e.g. already exists)', async () => {
    mockInitVaultRepo.mockRejectedValue(new Error("Repository 'dup-vault' already exists"));

    const { container } = render(CreateRepoModal, { open: true, username: 'alice' });
    await tick();

    const nameInput = container.querySelector('#init-repo-name') as HTMLInputElement;
    await fireEvent.input(nameInput, { target: { value: 'dup-vault' } });
    await tick();

    await fireEvent.click(container.querySelector('.btn.primary') as HTMLButtonElement);

    await waitFor(() => {
      expect(container.querySelector('[data-testid="create-repo-error"]')).not.toBeNull();
    });

    expect(container.querySelector('[data-testid="create-repo-error"]')?.textContent).toContain(
      "Repository 'dup-vault' already exists"
    );
  });
});
