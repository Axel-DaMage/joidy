/**
 * Reactive store for Vault Git Sync state (#769).
 *
 * Wraps the `/vault/git/*` endpoints (link, unlink, status, pull, push, commit)
 * and accepts live `vault.git.status` broadcasts from `websocketClient.ts`.
 * Every mutation refetches `GET /vault/git/status` so timestamps and
 * ahead/behind counters stay authoritative.
 */
import { browser } from '$app/env';
import { writable } from 'svelte/store';
import { api } from '$lib/api';
import { logger } from '$lib/utils/logger';
import { SESSION_RESET_EVENT } from './session';

export type VaultSyncIndicator = 'idle' | 'synced' | 'syncing' | 'conflict' | 'error';
export type VaultGitAction = 'pull' | 'push' | 'commit' | 'link' | 'unlink' | null;

export interface VaultGitLastSync {
  branch: string | null;
  ahead: number;
  behind: number;
  dirty: boolean;
  conflict_state: string | null;
  last_commit_at: string | null;
  last_push_at: string | null;
  last_pull_at: string | null;
}

export interface VaultGitState {
  loaded: boolean;
  loading: boolean;
  linked: boolean;
  repoUrl: string | null;
  branch: string | null;
  ahead: number;
  behind: number;
  dirty: boolean;
  conflictState: string | null;
  detail: string;
  lastCommitAt: string | null;
  lastPushAt: string | null;
  lastPullAt: string | null;
  actionLoading: VaultGitAction;
  error: string | null;
  syncState: VaultSyncIndicator;
}

const INITIAL_STATE: VaultGitState = {
  loaded: false,
  loading: false,
  linked: false,
  repoUrl: null,
  branch: null,
  ahead: 0,
  behind: 0,
  dirty: false,
  conflictState: null,
  detail: '',
  lastCommitAt: null,
  lastPushAt: null,
  lastPullAt: null,
  actionLoading: null,
  error: null,
  syncState: 'idle',
};

function computeSyncState(s: Omit<VaultGitState, 'syncState'>): VaultSyncIndicator {
  if (s.actionLoading) return 'syncing';
  if (s.conflictState) return 'conflict';
  if (s.error) return 'error';
  if (s.linked) return 'synced';
  return 'idle';
}

function withSyncState(s: Omit<VaultGitState, 'syncState'>): VaultGitState {
  return { ...s, syncState: computeSyncState(s) };
}

/** Extract `owner/repo` from a GitHub HTTPS URL for display. */
export function repoDisplayName(repoUrl: string | null): string {
  if (!repoUrl) return '';
  try {
    const parsed = new URL(repoUrl);
    const cleaned = parsed.pathname.replace(/^\/+/, '').replace(/\.git$/, '');
    return cleaned || repoUrl;
  } catch {
    return repoUrl.replace(/\.git$/, '');
  }
}

export const vaultGit = writable<VaultGitState>({ ...INITIAL_STATE });

export function resetVaultGit(): void {
  vaultGit.set({ ...INITIAL_STATE });
}

if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    resetVaultGit();
  });
}

export async function refreshVaultGitStatus(silent = true): Promise<boolean> {
  vaultGit.update((s) => withSyncState({ ...s, loading: true }));
  try {
    const res = await api.github.vault.status({ silent });
    const ls = res.lastSync;
    vaultGit.update((s) =>
      withSyncState({
        ...s,
        loaded: true,
        loading: false,
        linked: Boolean(res.linked),
        repoUrl: res.repo_url ?? null,
        branch: ls?.branch ?? null,
        ahead: ls?.ahead ?? 0,
        behind: ls?.behind ?? 0,
        dirty: Boolean(ls?.dirty),
        conflictState: ls?.conflict_state ?? null,
        detail: res.detail || '',
        lastCommitAt: ls?.last_commit_at ?? null,
        lastPushAt: ls?.last_push_at ?? null,
        lastPullAt: ls?.last_pull_at ?? null,
        error: null,
      })
    );
    return true;
  } catch (e) {
    const message = e instanceof Error ? e.message : 'Failed to load vault git status';
    logger.error('[vaultGit] Failed to refresh status:', e);
    vaultGit.update((s) =>
      withSyncState({
        ...s,
        loaded: true,
        loading: false,
        error: message,
      })
    );
    return false;
  }
}

export async function linkVaultRepo(
  repoUrl: string,
  branch?: string | null
): Promise<{ ok: boolean; error?: string }> {
  vaultGit.update((s) => withSyncState({ ...s, actionLoading: 'link', error: null }));
  try {
    await api.github.vault.link(repoUrl, branch ?? null, { silent: true });
    logger.info('[vaultGit] Linked vault repository:', repoUrl);
    vaultGit.update((s) => withSyncState({ ...s, actionLoading: null }));
    await refreshVaultGitStatus(true);
    return { ok: true };
  } catch (e) {
    const message = e instanceof Error ? e.message : 'Failed to link repository';
    logger.error('[vaultGit] Failed to link repository:', e);
    vaultGit.update((s) => withSyncState({ ...s, actionLoading: null, error: message }));
    return { ok: false, error: message };
  }
}

export async function unlinkVaultRepo(): Promise<{ ok: boolean; error?: string }> {
  vaultGit.update((s) => withSyncState({ ...s, actionLoading: 'unlink', error: null }));
  try {
    await api.github.vault.unlink({ silent: true });
    logger.info('[vaultGit] Unlinked vault repository');
    vaultGit.update((s) => withSyncState({ ...s, actionLoading: null }));
    await refreshVaultGitStatus(true);
    return { ok: true };
  } catch (e) {
    const message = e instanceof Error ? e.message : 'Failed to unlink repository';
    logger.error('[vaultGit] Failed to unlink repository:', e);
    vaultGit.update((s) => withSyncState({ ...s, actionLoading: null, error: message }));
    return { ok: false, error: message };
  }
}

async function runSyncOp(
  action: 'pull' | 'push' | 'commit',
  fn: () => Promise<{ ok: boolean; detail: string }>
): Promise<{ ok: boolean; detail?: string; error?: string }> {
  vaultGit.update((s) => withSyncState({ ...s, actionLoading: action, error: null }));
  try {
    const res = await fn();
    logger.info(`[vaultGit] ${action} completed:`, res.detail || 'ok');
    vaultGit.update((s) =>
      withSyncState({
        ...s,
        actionLoading: null,
        detail: res.detail || s.detail,
        error: res.ok ? null : res.detail || `Vault ${action} failed`,
      })
    );
    await refreshVaultGitStatus(true);
    return res.ok ? { ok: true, detail: res.detail } : { ok: false, error: res.detail };
  } catch (e) {
    const message = e instanceof Error ? e.message : `Vault ${action} failed`;
    logger.error(`[vaultGit] ${action} failed:`, e);
    vaultGit.update((s) => withSyncState({ ...s, actionLoading: null, error: message }));
    return { ok: false, error: message };
  }
}

export function pullVaultRepo(): Promise<{ ok: boolean; detail?: string; error?: string }> {
  return runSyncOp('pull', () => api.github.vault.pull({ silent: true }));
}

export function pushVaultRepo(): Promise<{ ok: boolean; detail?: string; error?: string }> {
  return runSyncOp('push', () => api.github.vault.push({ silent: true }));
}

export function commitVaultRepo(
  message?: string
): Promise<{ ok: boolean; detail?: string; error?: string }> {
  return runSyncOp('commit', () => api.github.vault.commit(message, { silent: true }));
}

/** Merge a live `vault.git.status` WebSocket broadcast into the store (#768). */
export function applyVaultGitWsState(state: Partial<VaultGitLastSync> | null | undefined): void {
  if (!state || typeof state !== 'object') return;
  vaultGit.update((s) =>
    withSyncState({
      ...s,
      loaded: true,
      branch: state.branch !== undefined ? state.branch : s.branch,
      ahead: typeof state.ahead === 'number' ? state.ahead : s.ahead,
      behind: typeof state.behind === 'number' ? state.behind : s.behind,
      dirty: typeof state.dirty === 'boolean' ? state.dirty : s.dirty,
      conflictState:
        state.conflict_state !== undefined ? state.conflict_state : s.conflictState,
      lastCommitAt:
        state.last_commit_at !== undefined ? state.last_commit_at : s.lastCommitAt,
      lastPushAt: state.last_push_at !== undefined ? state.last_push_at : s.lastPushAt,
      lastPullAt: state.last_pull_at !== undefined ? state.last_pull_at : s.lastPullAt,
    })
  );
}
