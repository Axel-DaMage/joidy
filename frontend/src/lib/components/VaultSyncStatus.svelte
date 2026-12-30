<script lang="ts">
  import { onMount } from 'svelte';
  import {
    ArrowDown,
    ArrowUp,
    Clock,
    ExternalLink,
    FolderGit2,
    GitBranch,
    GitCommitHorizontal,
    Link,
    LoaderCircle,
    Plus,
    RefreshCw,
    TriangleAlert,
    Unlink,
  } from '$lib/icons';
  import {
    commitVaultRepo,
    pullVaultRepo,
    pushVaultRepo,
    refreshVaultGitStatus,
    repoDisplayName,
    unlinkVaultRepo,
    vaultGit,
  } from '$lib/stores/vaultGit';
  import { showNotification } from '$lib/stores/notifications';
  import { openExternal } from '$lib/utils/openExternal';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  interface Props {
    onOpenPicker?: () => void;
    // #2505 — create-from-zero lives next to link-existing in the empty state.
    onOpenCreate?: () => void;
    autoLoad?: boolean;
  }

  const { onOpenPicker, onOpenCreate, autoLoad = true }: Props = $props();

  let actionFeedback = $state<{ kind: 'ok' | 'err'; text: string } | null>(null);

  onMount(() => {
    if (autoLoad) {
      void refreshVaultGitStatus(true);
    }
  });

  const displayName = $derived(repoDisplayName($vaultGit.repoUrl));
  const isBusy = $derived($vaultGit.actionLoading !== null);

  function formatTimestamp(iso: string | null): string {
    if (!iso) return $t('vaultGit.status.never');
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString();
  }

  function statusLabel(state: string): string {
    switch (state) {
      case 'synced':
        return $t('vaultGit.status.stateSynced');
      case 'syncing':
        return $t('vaultGit.status.stateSyncing');
      case 'conflict':
        return $t('vaultGit.status.stateConflict');
      case 'error':
        return $t('vaultGit.status.stateError');
      default:
        return $t('vaultGit.status.stateIdle');
    }
  }

  async function handlePull() {
    actionFeedback = null;
    const res = await pullVaultRepo();
    if (res.ok) {
      const msg = $t('vaultGit.status.pullSuccess');
      actionFeedback = { kind: 'ok', text: msg };
      showNotification(msg, 'success');
      logger.info('[VaultSyncStatus] Manual pull succeeded');
    } else {
      const msg = res.error || $t('vaultGit.status.pullError');
      actionFeedback = { kind: 'err', text: msg };
      logger.error('[VaultSyncStatus] Manual pull failed:', msg);
    }
  }

  async function handlePush() {
    actionFeedback = null;
    const res = await pushVaultRepo();
    if (res.ok) {
      const msg = $t('vaultGit.status.pushSuccess');
      actionFeedback = { kind: 'ok', text: msg };
      showNotification(msg, 'success');
      logger.info('[VaultSyncStatus] Manual push succeeded');
    } else {
      const msg = res.error || $t('vaultGit.status.pushError');
      actionFeedback = { kind: 'err', text: msg };
      logger.error('[VaultSyncStatus] Manual push failed:', msg);
    }
  }

  async function handleCommit() {
    actionFeedback = null;
    const res = await commitVaultRepo();
    if (res.ok) {
      const msg = $t('vaultGit.status.commitSuccess');
      actionFeedback = { kind: 'ok', text: msg };
      showNotification(msg, 'success');
      logger.info('[VaultSyncStatus] Manual commit succeeded');
    } else {
      const msg = res.error || $t('vaultGit.status.commitError');
      actionFeedback = { kind: 'err', text: msg };
      logger.error('[VaultSyncStatus] Manual commit failed:', msg);
    }
  }

  async function handleUnlink() {
    actionFeedback = null;
    const res = await unlinkVaultRepo();
    if (res.ok) {
      const msg = $t('vaultGit.status.unlinkSuccess');
      actionFeedback = { kind: 'ok', text: msg };
      showNotification(msg, 'info');
      logger.info('[VaultSyncStatus] Vault repo unlinked');
    } else {
      const msg = res.error || $t('vaultGit.status.unlinkError');
      actionFeedback = { kind: 'err', text: msg };
      logger.error('[VaultSyncStatus] Vault unlink failed:', msg);
    }
  }

  function handleOpenUrl(e: MouseEvent, url: string) {
    e.preventDefault();
    void openExternal(url);
  }
</script>

<div class="vss-card">
  {#if $vaultGit.loading && !$vaultGit.loaded}
    <div class="vss-skeleton" aria-hidden="true">
      <div class="m-skeleton vss-sk-head"></div>
      <div class="m-skeleton vss-sk-body"></div>
    </div>
  {:else if !$vaultGit.linked}
    <div class="vss-empty">
      <div class="vss-empty-info">
        <FolderGit2 size={16} />
        <div>
          <div class="vss-empty-title">{$t('vaultGit.status.notLinkedTitle')}</div>
          <p class="vss-empty-desc">{$t('vaultGit.status.notLinkedDesc')}</p>
        </div>
      </div>
      <div class="vss-empty-actions">
        {#if onOpenPicker}
          <button type="button" class="vss-primary-btn" onclick={onOpenPicker}>
            <Link size={12} />
            <span>{$t('vaultGit.settings.linkRepoButton')}</span>
          </button>
        {/if}
        {#if onOpenCreate}
          <button type="button" class="vss-btn" onclick={onOpenCreate}>
            <Plus size={12} />
            <span>{$t('createRepo.button')}</span>
          </button>
        {/if}
      </div>
    </div>
  {:else}
    <!-- Header: repo name, branch, sync badge -->
    <div class="vss-header">
      <div class="vss-repo-meta">
        <div class="vss-repo-row">
          <FolderGit2 size={15} />
          <span class="vss-repo-name mono">{displayName}</span>
          {#if $vaultGit.branch}
            <span class="vss-branch mono">
              <GitBranch size={11} />
              <span>{$vaultGit.branch}</span>
            </span>
          {/if}
        </div>
        {#if $vaultGit.repoUrl}
          <!-- eslint-disable svelte/no-navigation-without-resolve -- external GitHub URL -->
          <a
            class="vss-repo-url mono"
            href={$vaultGit.repoUrl}
            target="_blank"
            rel="noopener noreferrer"
            onclick={(e) => $vaultGit.repoUrl && handleOpenUrl(e, $vaultGit.repoUrl)}
          >
            <span>{$vaultGit.repoUrl}</span>
            <ExternalLink size={11} />
          </a>
          <!-- eslint-enable svelte/no-navigation-without-resolve -->
        {/if}
      </div>

      <div class="vss-header-right">
        <span
          class={['vss-badge mono', {
            synced: $vaultGit.syncState === 'synced',
            syncing: $vaultGit.syncState === 'syncing',
            conflict: $vaultGit.syncState === 'conflict',
            error: $vaultGit.syncState === 'error'
          }]}
        >
          <span class="vss-dot"></span>
          <span>{statusLabel($vaultGit.syncState)}</span>
        </span>
        <button
          type="button"
          class="vss-icon-btn"
          title={$t('vaultGit.status.refresh')}
          aria-label={$t('vaultGit.status.refresh')}
          onclick={() => refreshVaultGitStatus(true)}
          disabled={$vaultGit.loading || isBusy}
        >
          <RefreshCw size={12} class={$vaultGit.loading ? 'vss-spin' : ''} />
        </button>
      </div>
    </div>

    <!-- Counters: ahead / behind / dirty -->
    <div class="vss-counters mono">
      <span class="vss-counter">
        <ArrowUp size={11} />
        <span>{$t('vaultGit.status.ahead', { values: { count: $vaultGit.ahead } })}</span>
      </span>
      <span class="vss-counter">
        <ArrowDown size={11} />
        <span>{$t('vaultGit.status.behind', { values: { count: $vaultGit.behind } })}</span>
      </span>
      {#if $vaultGit.dirty}
        <span class="vss-counter vss-counter-dirty">
          {$t('vaultGit.status.uncommittedChanges')}
        </span>
      {/if}
    </div>

    <!-- Timestamps -->
    <div class="vss-timestamps">
      <div class="vss-ts-item">
        <span class="vss-ts-label">
          <Clock size={11} />
          <span>{$t('vaultGit.status.lastCommit')}</span>
        </span>
        <span class="vss-ts-val mono">{formatTimestamp($vaultGit.lastCommitAt)}</span>
      </div>
      <div class="vss-ts-item">
        <span class="vss-ts-label">
          <Clock size={11} />
          <span>{$t('vaultGit.status.lastPush')}</span>
        </span>
        <span class="vss-ts-val mono">{formatTimestamp($vaultGit.lastPushAt)}</span>
      </div>
      <div class="vss-ts-item">
        <span class="vss-ts-label">
          <Clock size={11} />
          <span>{$t('vaultGit.status.lastPull')}</span>
        </span>
        <span class="vss-ts-val mono">{formatTimestamp($vaultGit.lastPullAt)}</span>
      </div>
    </div>

    {#if $vaultGit.conflictState}
      <div class="vss-alert vss-alert-warn" role="alert">
        <TriangleAlert size={13} />
        <span>{$t('vaultGit.status.conflictNotice')}</span>
      </div>
    {/if}

    {#if $vaultGit.error || actionFeedback?.kind === 'err'}
      <div class="vss-alert vss-alert-err" role="alert">
        <TriangleAlert size={13} />
        <span>{actionFeedback?.kind === 'err' ? actionFeedback.text : $vaultGit.error}</span>
      </div>
    {:else if actionFeedback?.kind === 'ok'}
      <div class="vss-alert vss-alert-ok" role="status">
        <span>{actionFeedback.text}</span>
      </div>
    {/if}

    <!-- Actions: Pull, Push, Commit, Change, Unlink -->
    <div class="vss-actions">
      <div class="vss-sync-btns">
        <button type="button" class="vss-btn" onclick={handlePull} disabled={isBusy}>
          {#if $vaultGit.actionLoading === 'pull'}
            <LoaderCircle size={12} class="vss-spin" />
          {:else}
            <ArrowDown size={12} />
          {/if}
          <span>{$t('vaultGit.status.pull')}</span>
        </button>
        <button type="button" class="vss-btn" onclick={handlePush} disabled={isBusy}>
          {#if $vaultGit.actionLoading === 'push'}
            <LoaderCircle size={12} class="vss-spin" />
          {:else}
            <ArrowUp size={12} />
          {/if}
          <span>{$t('vaultGit.status.push')}</span>
        </button>
        <button type="button" class="vss-btn" onclick={handleCommit} disabled={isBusy}>
          {#if $vaultGit.actionLoading === 'commit'}
            <LoaderCircle size={12} class="vss-spin" />
          {:else}
            <GitCommitHorizontal size={12} />
          {/if}
          <span>{$t('vaultGit.status.commit')}</span>
        </button>
      </div>

      <div class="vss-link-btns">
        {#if onOpenPicker}
          <button type="button" class="vss-btn" onclick={onOpenPicker} disabled={isBusy}>
            <Link size={12} />
            <span>{$t('vaultGit.status.changeRepo')}</span>
          </button>
        {/if}
        <button
          type="button"
          class="vss-btn vss-btn-danger"
          onclick={handleUnlink}
          disabled={isBusy}
        >
          {#if $vaultGit.actionLoading === 'unlink'}
            <LoaderCircle size={12} class="vss-spin" />
          {:else}
            <Unlink size={12} />
          {/if}
          <span>{$t('vaultGit.status.unlink')}</span>
        </button>
      </div>
    </div>
  {/if}
</div>

<style>
  .vss-card {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 12px 14px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .vss-empty {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }

  .vss-empty-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .vss-empty-info {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    color: var(--text-secondary);
  }

  .vss-empty-title {
    font-size: 12px;
    font-weight: 500;
    color: var(--text-primary);
  }

  .vss-empty-desc {
    margin: 2px 0 0;
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.5;
  }

  .vss-primary-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    background: var(--accent, var(--xp));
    border: none;
    border-radius: var(--r);
    color: var(--bg);
    font-size: 11px;
    font-family: var(--font-mono);
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: opacity var(--t-fast);
  }
  .vss-primary-btn:hover {
    opacity: 0.9;
  }

  .vss-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }

  .vss-repo-meta {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    flex: 1;
  }

  .vss-repo-row {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    color: var(--text-primary);
  }

  .vss-repo-name {
    font-size: 13px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .vss-branch {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 6px;
    font-size: 10px;
    color: var(--text-secondary);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .vss-repo-url {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    color: var(--text-muted);
    text-decoration: none;
    word-break: break-all;
  }
  .vss-repo-url:hover {
    color: var(--text-primary);
    text-decoration: underline;
  }

  .vss-header-right {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .vss-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 8px;
    font-size: 10px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--elevated);
    color: var(--text-secondary);
  }
  .vss-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--text-muted);
  }
  .vss-badge.synced {
    color: var(--success, #22c55e);
    border-color: color-mix(in srgb, var(--success, #22c55e) 35%, transparent);
  }
  .vss-badge.synced .vss-dot {
    background: var(--success, #22c55e);
  }
  .vss-badge.syncing {
    color: var(--xp);
    border-color: color-mix(in srgb, var(--xp) 35%, transparent);
  }
  .vss-badge.syncing .vss-dot {
    background: var(--xp);
  }
  .vss-badge.conflict {
    color: var(--warning, #f59e0b);
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 35%, transparent);
  }
  .vss-badge.conflict .vss-dot {
    background: var(--warning, #f59e0b);
  }
  .vss-badge.error {
    color: var(--error, #ef4444);
    border-color: color-mix(in srgb, var(--error, #ef4444) 35%, transparent);
  }
  .vss-badge.error .vss-dot {
    background: var(--error, #ef4444);
  }

  .vss-icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 5px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .vss-icon-btn:hover:not(:disabled) {
    background: var(--hover);
    color: var(--text-primary);
  }
  .vss-icon-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .vss-counters {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    font-size: 11px;
    color: var(--text-secondary);
  }

  .vss-counter {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 7px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .vss-counter-dirty {
    color: var(--warning, #f59e0b);
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 35%, transparent);
  }

  .vss-timestamps {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
    gap: 8px;
  }

  .vss-ts-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 7px 9px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .vss-ts-label {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 10px;
    color: var(--text-muted);
  }

  .vss-ts-val {
    font-size: 11px;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .vss-alert {
    display: flex;
    align-items: center;
    gap: 7px;
    padding: 7px 10px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    font-size: 11px;
  }
  .vss-alert-warn {
    background: color-mix(in srgb, var(--warning, #f59e0b) 12%, var(--elevated));
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 35%, transparent);
    color: var(--text-primary);
  }
  .vss-alert-err {
    background: color-mix(in srgb, var(--error, #ef4444) 12%, var(--elevated));
    border-color: color-mix(in srgb, var(--error, #ef4444) 35%, transparent);
    color: var(--text-primary);
  }
  .vss-alert-ok {
    background: color-mix(in srgb, var(--success, #22c55e) 12%, var(--elevated));
    border-color: color-mix(in srgb, var(--success, #22c55e) 35%, transparent);
    color: var(--text-primary);
  }

  .vss-actions {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .vss-sync-btns,
  .vss-link-btns {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }

  .vss-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 10px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
    white-space: nowrap;
    transition:
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .vss-btn:hover:not(:disabled) {
    background: var(--hover);
    border-color: var(--text-muted);
  }
  .vss-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .vss-btn-danger {
    color: var(--error, #ef4444);
    border-color: color-mix(in srgb, var(--error, #ef4444) 35%, var(--border));
  }
  .vss-btn-danger:hover:not(:disabled) {
    background: color-mix(in srgb, var(--error, #ef4444) 12%, var(--elevated));
    border-color: var(--error, #ef4444);
  }

  .vss-skeleton {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .vss-sk-head {
    height: 18px;
    width: 45%;
    border-radius: 3px;
  }
  .vss-sk-body {
    height: 44px;
    width: 100%;
    border-radius: var(--r);
  }

  .vss-card :global(.vss-spin) {
    animation: vss-spin 1s linear infinite;
  }

  @keyframes vss-spin {
    from {
      transform: rotate(0deg);
    }
    to {
      transform: rotate(360deg);
    }
  }

</style>
