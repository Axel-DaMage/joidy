<!--
SPDX-FileCopyrightText: 2026 Axel-DaMage
SPDX-License-Identifier: AGPL-3.0-or-later
-->
<script lang="ts">
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import { page } from '$app/state';
  import { api, type SharedNoteResponse } from '$lib/api';
  import WysiwygEditor from '$lib/components/WysiwygEditor.svelte';
  import CollabPresence from '$lib/components/CollabPresence.svelte';
  import { rise } from '$lib/utils/motion';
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
      error = $t('sharedNote.missingToken');
      loading = false;
      return;
    }
    try {
      const res = await api.notes.getShared(token);
      shared = res;
      content = res.note.content;
    } catch (err) {
      error = err instanceof Error ? err.message : $t('sharedNote.loadError');
    } finally {
      loading = false;
    }
  });
</script>

<div class="shared-shell">
  {#if loading}
    <div class="shared-state">{$t('sharedNote.loading')}</div>
  {:else if error || !shared}
    <div class="shared-state error">{error || $t('sharedNote.notFound')}</div>
  {:else}
    <header class="shared-header" in:rise={{ duration: 200, y: 4 }}>
      <div class="shared-title-group">
        <h1 class="shared-title">{shared.note.title}</h1>
        <span class="role-badge" data-testid="shared-role-badge">
          {shared.role === 'editor' ? $t('sharedNote.canEdit') : $t('sharedNote.viewOnly')}
        </span>
      </div>
      <CollabPresence {collaborators} status={collabStatus} />
    </header>
    <main class="shared-editor" in:rise={{ duration: 240, y: 6, delay: 60 }}>
      <WysiwygEditor
        noteId={shared.note.id}
        collabEnabled={true}
        shareToken={token}
        collabWsUrl={shared.collab_ws_url}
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
    gap: var(--s3);
  }

  .shared-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    padding: var(--s3) var(--s4);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .shared-title-group {
    display: flex;
    align-items: center;
    gap: var(--s2_5);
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
    padding: var(--s0_5) var(--s2);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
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
    padding: var(--s5);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    font-size: 14px;
    color: var(--text-secondary);
  }

  .shared-state.error {
    color: var(--error);
  }
</style>
