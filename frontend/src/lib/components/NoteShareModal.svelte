<!-- SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

<script lang="ts">
  import { api, type NoteShare } from '$lib/api';
  import { Share2, Copy, Check, Trash2, X } from '$lib/icons';
  import { showNotification } from '$lib/stores/gamification';
  import { backdropIn, dialogIn } from '$lib/utils/motion';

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
      showNotification(e instanceof Error ? e.message : 'Error loading shares', 'error');
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    if (open && noteId) {
      void loadShares();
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
      showNotification('Share link created', 'success');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : 'Error creating share link', 'error');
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
      showNotification(e instanceof Error ? e.message : 'Error updating role', 'error');
    }
  }

  async function handleDelete(share: NoteShare) {
    if (!noteId) return;
    try {
      await api.notes.deleteShare(noteId, share.id);
      shares = shares.filter((s) => s.id !== share.id);
      showNotification('Share link revoked', 'success');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : 'Error revoking share link', 'error');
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

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Escape' && open) {
      onClose();
    }
  }
</script>

<svelte:window onkeydown={handleKeydown} />

{#if open}
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="share-backdrop" transition:backdropIn onclick={onClose}>
    <div
      class="share-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="Share note"
      tabindex="-1"
      transition:dialogIn
      onclick={(e) => e.stopPropagation()}
    >
      <div class="dialog-header">
        <div class="dialog-title">
          <Share2 size={16} />
          <span>Share "{noteTitle || 'Untitled'}"</span>
        </div>
        <button class="icon-btn" type="button" onclick={onClose} aria-label="Close">
          <X size={15} />
        </button>
      </div>

      <div class="create-row">
        <input
          class="text-input"
          type="text"
          bind:value={newLabel}
          placeholder="Collaborator name or label (optional)"
          aria-label="Collaborator label"
        />
        <select class="role-select" bind:value={newRole} aria-label="Collaborator role">
          <option value="editor">Editor</option>
          <option value="viewer">Viewer</option>
        </select>
        <button
          class="primary-btn"
          type="button"
          disabled={creating || !noteId}
          onclick={handleCreate}
        >
          Create link
        </button>
      </div>

      <div class="shares-list">
        {#if loading}
          <p class="empty-msg">Loading share links…</p>
        {:else if shares.length === 0}
          <p class="empty-msg">No active share links yet. Create one above to invite collaborators.</p>
        {:else}
          {#each shares as share (share.id)}
            <div class="share-item">
              <div class="share-meta">
                <span class="share-label">{share.label || 'Shared link'}</span>
                <code class="share-url">{shareUrlFor(share)}</code>
              </div>
              <div class="share-actions">
                <select
                  class="role-select compact"
                  value={share.role}
                  aria-label="Role for share"
                  onchange={(e) =>
                    handleRoleChange(share, (e.currentTarget as HTMLSelectElement).value as 'viewer' | 'editor')}
                >
                  <option value="editor">Editor</option>
                  <option value="viewer">Viewer</option>
                </select>
                <button
                  class="icon-btn"
                  type="button"
                  title="Copy share link"
                  aria-label="Copy share link"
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
                  title="Revoke share link"
                  aria-label="Revoke share link"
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
  </div>
{/if}

<style>
  .share-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.55);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: var(--z-modal, 1000);
    padding: var(--s3);
  }

  .share-dialog {
    width: 100%;
    max-width: 560px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    gap: 14px;
    color: var(--text-primary);
  }

  .dialog-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .dialog-title {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 15px;
    font-weight: 600;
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
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
  }

  .icon-btn:hover {
    background: var(--elevated);
    color: var(--text-primary);
  }

  .icon-btn.danger:hover {
    color: var(--error);
  }
</style>
