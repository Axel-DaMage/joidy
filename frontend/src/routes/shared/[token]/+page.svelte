<!--
SPDX-FileCopyrightText: 2026 Axel-DaMage
SPDX-License-Identifier: AGPL-3.0-or-later
-->
<script lang="ts">
  import { onMount } from 'svelte';
  import { page } from '$app/state';
  import { api, type SharedNoteResponse } from '$lib/api';
  import WysiwygEditor from '$lib/components/WysiwygEditor.svelte';
  import CollabPresence from '$lib/components/CollabPresence.svelte';
  import type { CollabStatus, CollabUser } from '$lib/utils/collab';

  const token = $derived(page.params.token ?? '');

  let shared = $state<SharedNoteResponse | null>(null);
  let loading = $state(true);
  let error = $state<string | null>(null);
  let content = $state('');
  let collaborators = $state<CollabUser[]>([]);
  let collabStatus = $state<CollabStatus>('disabled');

  onMount(async () => {
    if (!token) {
      error = 'Missing share token';
      loading = false;
      return;
    }
    try {
      const res = await api.notes.getShared(token);
      shared = res;
      content = res.note.content;
    } catch (err) {
      error = err instanceof Error ? err.message : 'Unable to load shared note';
    } finally {
      loading = false;
    }
  });
</script>

<div class="shared-shell">
  {#if loading}
    <div class="shared-state">Loading shared note…</div>
  {:else if error || !shared}
    <div class="shared-state error">{error || 'Shared note not found'}</div>
  {:else}
    <header class="shared-header">
      <div class="shared-title-group">
        <h1 class="shared-title">{shared.note.title}</h1>
        <span class="role-badge" data-testid="shared-role-badge">
          {shared.role === 'editor' ? 'Can edit' : 'View only'}
        </span>
      </div>
      <CollabPresence {collaborators} status={collabStatus} />
    </header>
    <main class="shared-editor">
      <WysiwygEditor
        noteId={shared.note.id}
        collabEnabled={true}
        shareToken={token}
        readOnly={shared.role !== 'editor'}
        {content}
        onContentChange={(md) => (content = md)}
        onCollaboratorsChange={(users) => (collaborators = users)}
        onCollabStatusChange={(status) => (collabStatus = status)}
      />
    </main>
  {/if}
</div>

<style>
  .shared-shell {
    display: flex;
    flex-direction: column;
    min-height: 100vh;
    background: var(--bg);
    color: var(--text-primary);
    padding: var(--s3);
    gap: 12px;
  }

  .shared-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 16px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .shared-title-group {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }

  .shared-title {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .role-badge {
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 999px;
    font-size: 11px;
    color: var(--text-secondary);
    background: var(--elevated);
    flex-shrink: 0;
  }

  .shared-editor {
    flex: 1;
    display: flex;
    flex-direction: column;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
  }

  .shared-state {
    margin: auto;
    padding: 24px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    font-size: 14px;
    color: var(--text-secondary);
  }

  .shared-state.error {
    color: var(--danger, #e11d48);
  }
</style>
