<!-- SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

<script lang="ts">
  import { api, type NoteShare, type ShareTunnelStatus } from '$lib/api';
  import { Copy, Check, Trash2, Globe } from '$lib/icons';
  import { showNotification } from '$lib/stores/gamification';
  import { t } from 'svelte-i18n';
  import ModalDialog from './ModalDialog.svelte';

  interface Props {
    open: boolean;
    noteId: number | null;
    noteTitle: string;
    onClose: () => void;
  }

  const { open = false, noteId = null, noteTitle = '', onClose }: Props = $props();

  let shares = $state<NoteShare[]>([]);
  let loading = $state(false);
  let creating = $state(false);
  let newRole = $state<'viewer' | 'editor'>('editor');
  let newLabel = $state('');
  let copiedId = $state<number | null>(null);
  // Share-tunnel CTA (#2643): when public ingress is off, offer to enable it
  // so links are reachable beyond the local network.
  let tunnelStatus: ShareTunnelStatus | null = $state(null);
  let tunnelEnabling = $state(false);

  function shareUrlFor(share: NoteShare): string {
    // Prefer the server-computed absolute URL (built from the `public_url`
    // setting) so links copied while browsing via localhost/LAN still work
    // for remote collaborators; fall back to the current origin otherwise.
    if (share.share_url) return share.share_url;
    const encoded = encodeURIComponent(share.share_token);
    if (typeof window === 'undefined') return `/shared/${encoded}`;
    return `${window.location.origin}/shared/${encoded}`;
  }

  async function loadShares() {
    if (!noteId) return;
    loading = true;
    try {
      const res = await api.notes.listShares(noteId);
      shares = res.shares;
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('noteShare.loadError'), 'error');
    } finally {
      loading = false;
    }
  }

  async function loadTunnelStatus() {
    try {
      tunnelStatus = await api.shareTunnel.status();
    } catch {
      tunnelStatus = null;
    }
  }

  async function handleEnableTunnel() {
    if (tunnelEnabling) return;
    tunnelEnabling = true;
    try {
      tunnelStatus = await api.shareTunnel.enable();
      showNotification($t('shareModal.publicEnabled'), 'success');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('shareModal.publicEnableError'), 'error');
    } finally {
      tunnelEnabling = false;
    }
  }

  $effect(() => {
    if (open && noteId) {
      void loadShares();
      void loadTunnelStatus();
    }
  });

  async function handleCreate() {
    if (!noteId || creating) return;
    creating = true;
    try {
      const created = await api.notes.createShare(noteId, {
        role: newRole,
        label: newLabel.trim() || null,
      });
      shares = [created, ...shares];
      newLabel = '';
      showNotification($t('noteShare.created'), 'success');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('noteShare.createError'), 'error');
    } finally {
      creating = false;
    }
  }

  async function handleRoleChange(share: NoteShare, role: 'viewer' | 'editor') {
    if (!noteId || share.role === role) return;
    try {
      const updated = await api.notes.updateShare(noteId, share.id, { role });
      shares = shares.map((s) => (s.id === share.id ? updated : s));
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('noteShare.updateRoleError'), 'error');
    }
  }

  async function handleDelete(share: NoteShare) {
    if (!noteId) return;
    try {
      await api.notes.deleteShare(noteId, share.id);
      shares = shares.filter((s) => s.id !== share.id);
      showNotification($t('noteShare.revoked'), 'success');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('noteShare.revokeError'), 'error');
    }
  }

  async function copyLink(share: NoteShare) {
    const url = shareUrlFor(share);
    try {
      await navigator.clipboard.writeText(url);
      copiedId = share.id;
      setTimeout(() => {
        if (copiedId === share.id) copiedId = null;
      }, 2000);
    } catch {
      showNotification(url, 'info');
    }
  }
</script>

<ModalDialog
  {open}
  title={$t('noteShare.title', { values: { title: noteTitle || $t('noteShare.untitled') } })}
  size="md"
  {onClose}
>
  <div class="share-body">
    <div class="create-row">
      <input
        class="text-input"
        type="text"
        bind:value={newLabel}
        placeholder={$t('noteShare.labelPlaceholder')}
        aria-label={$t('noteShare.labelAria')}
      />
      <select class="role-select" bind:value={newRole} aria-label={$t('noteShare.roleAria')}>
        <option value="editor">{$t('noteShare.roleEditor')}</option>
        <option value="viewer">{$t('noteShare.roleViewer')}</option>
      </select>
      <button
        class="primary-btn"
        type="button"
        disabled={creating || !noteId}
        onclick={handleCreate}
      >
        {$t('noteShare.createLink')}
      </button>
    </div>

    {#if tunnelStatus && !tunnelStatus.enabled}
      <div class="public-cta">
        <div class="public-cta-head">
          <Globe size={14} />
          <span class="public-cta-text">{$t('shareModal.publicHint')}</span>
        </div>
        <button
          class="public-cta-btn"
          type="button"
          disabled={tunnelEnabling}
          onclick={handleEnableTunnel}
        >
          {tunnelEnabling ? $t('shareModal.publicEnabling') : $t('shareModal.publicEnable')}
        </button>
      </div>
    {/if}

    <div class="shares-list">
      {#if loading}
        <p class="empty-msg">{$t('noteShare.loading')}</p>
      {:else if shares.length === 0}
        <p class="empty-msg">{$t('noteShare.empty')}</p>
      {:else}
        {#each shares as share (share.id)}
          <div class="share-item">
            <div class="share-meta">
              <span class="share-label">{share.label || $t('noteShare.defaultLabel')}</span>
              <code class="share-url">{shareUrlFor(share)}</code>
            </div>
            <div class="share-actions">
              <select
                class="role-select compact"
                value={share.role}
                aria-label={$t('noteShare.shareRoleAria')}
                onchange={(e) =>
                  handleRoleChange(share, (e.currentTarget as HTMLSelectElement).value as 'viewer' | 'editor')}
              >
                <option value="editor">{$t('noteShare.roleEditor')}</option>
                <option value="viewer">{$t('noteShare.roleViewer')}</option>
              </select>
              <button
                class="icon-btn"
                type="button"
                title={$t('noteShare.copyLink')}
                aria-label={$t('noteShare.copyLink')}
                onclick={() => copyLink(share)}
              >
                {#if copiedId === share.id}
                  <Check size={14} />
                {:else}
                  <Copy size={14} />
                {/if}
              </button>
              <button
                class="icon-btn danger"
                type="button"
                title={$t('noteShare.revokeLink')}
                aria-label={$t('noteShare.revokeLink')}
                onclick={() => handleDelete(share)}
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>
        {/each}
      {/if}
    </div>
  </div>
</ModalDialog>

<style>
  .share-body {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .create-row {
    display: flex;
    gap: 8px;
    align-items: center;
  }

  .text-input {
    flex: 1;
    min-width: 0;
    padding: 7px 10px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 13px;
  }

  .role-select {
    padding: 7px 10px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 13px;
  }

  .role-select.compact {
    padding: 4px 8px;
    font-size: 12px;
  }

  .primary-btn {
    padding: 7px 12px;
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    border: 1px solid transparent;
    border-radius: var(--r);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
  }

  .primary-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .public-cta {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px 14px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .public-cta-head {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    color: var(--text-muted);
    font-size: 12px;
    line-height: 1.5;
  }

  .public-cta-head :global(svg) {
    flex-shrink: 0;
    margin-top: 1px;
  }

  .public-cta-text {
    flex: 1;
    min-width: 0;
    color: var(--text-secondary);
  }

  .public-cta-btn {
    align-self: flex-end;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 12px;
    cursor: pointer;
    white-space: nowrap;
  }

  .public-cta-btn:hover:not(:disabled) {
    background: var(--elevated);
    color: var(--text-primary);
  }

  .public-cta-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .shares-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    max-height: 260px;
    overflow-y: auto;
  }

  .empty-msg {
    margin: 8px 0;
    font-size: 13px;
    color: var(--text-muted);
  }

  .share-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 8px 10px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .share-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1;
  }

  .share-label {
    font-size: 13px;
    font-weight: 500;
  }

  .share-url {
    font-size: 11px;
    color: var(--text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .share-actions {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    position: relative;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
  }

  /* 40px tap target (#2288): transparent overlay grows the hit area
     without growing the 28px visual. */
  .icon-btn::before {
    content: '';
    position: absolute;
    inset: -6px;
  }

  .icon-btn:hover {
    background: var(--elevated);
    color: var(--text-primary);
  }

  .icon-btn.danger:hover {
    color: var(--error);
  }
</style>
