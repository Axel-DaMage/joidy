<!--
SPDX-FileCopyrightText: 2026 Axel-DaMage
SPDX-License-Identifier: AGPL-3.0-or-later
-->
<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { t } from 'svelte-i18n';
  import type { PageProps } from './$types';
  import WysiwygEditor from '$lib/components/WysiwygEditor.svelte';
  import CollabPresence from '$lib/components/CollabPresence.svelte';
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import { rise } from '$lib/utils/motion';
  import {
    COLLAB_NAME_MAX_LENGTH,
    getStoredShareName,
    sanitizeCollabName,
    storeShareName,
    type CollabStatus,
    type CollabUser,
  } from '$lib/utils/collab';

  // Resolved server-side by +page.server.ts (#2572): the share token's note
  // data comes through SSR so the public ingress never has to expose an API
  // route — the browser only needs this page, its assets and the /yjs socket.
  const { data }: PageProps = $props();

  const shared = $derived(data.shared);
  // Share token still flows to WysiwygEditor → ?share_token= on the Yjs
  // WebSocket handshake (it is the guest's edit credential).
  const token = $derived(data.shared?.share_token ?? '');
  const error = $derived(data.error ? $t(data.error) : null);
  // Initial content seeds local editing state; `untrack` marks the one-time
  // capture as intentional (the SSR payload is immutable for this page).
  let content = $state(untrack(() => data.shared?.note.content ?? ''));
  let collaborators = $state<CollabUser[]>([]);
  let collabStatus = $state<CollabStatus>('disabled');

  // Self-chosen collaborator identity (#2575): the name prompt gates the
  // collab session so the editor mounts only after the visitor picked a
  // name (or chose to stay anonymous). Bumping identityEpoch remounts the
  // editor so a name change is re-announced through Yjs awareness.
  let chosenName = $state('');
  let nameInput = $state('');
  let namePromptOpen = $state(false);
  let identityReady = $state(false);
  let identityEpoch = $state(0);

  function openNamePrompt() {
    nameInput = chosenName;
    namePromptOpen = true;
  }

  function closeNamePrompt() {
    // Dismissing the prompt (X / backdrop / Escape) resolves the identity
    // gate: first-time visitors continue anonymously with the legacy
    // token-derived identity; returning visitors keep their stored name.
    namePromptOpen = false;
    identityReady = true;
  }

  function submitCollabName() {
    const clean = storeShareName(token, nameInput);
    if (!clean) return;
    const changed = clean !== chosenName;
    chosenName = clean;
    if (identityReady && changed) identityEpoch += 1;
    identityReady = true;
    namePromptOpen = false;
  }

  function continueAnonymously() {
    if (chosenName) {
      storeShareName(token, '');
      chosenName = '';
      if (identityReady) identityEpoch += 1;
    }
    identityReady = true;
    namePromptOpen = false;
  }

  // Identity gate over the SSR payload (#2575 on top of #2572): the note
  // data is already resolved by +page.server.ts, so mounting only needs
  // the client-side localStorage read for the stored collaborator name.
  onMount(() => {
    if (!token) return;
    const stored = getStoredShareName(token);
    if (stored) {
      chosenName = stored;
      identityReady = true;
    } else {
      namePromptOpen = true;
    }
  });
</script>

<div class="shared-shell">
  {#if error || !shared}
    <div class="shared-state error">{error || $t('sharedNote.notFound')}</div>
  {:else}
    <header class="shared-header" in:rise={{ y: 4 }}>
      <div class="shared-title-group">
        <h1 class="shared-title">{shared.note.title}</h1>
        <span class="role-badge" data-testid="shared-role-badge">
          {shared.role === 'editor' ? $t('sharedNote.canEdit') : $t('sharedNote.viewOnly')}
        </span>
      </div>
      <div class="shared-header-right">
        <button
          type="button"
          class={['name-badge', { anonymous: !chosenName }]}
          data-testid="shared-name-badge"
          title={$t('sharedNote.changeName')}
          onclick={openNamePrompt}
        >
          {chosenName || $t('sharedNote.setName')}
        </button>
        <CollabPresence {collaborators} status={collabStatus} />
      </div>
    </header>
    <main class="shared-editor" in:rise={{ y: 6, delay: 60 }}>
      {#if identityReady}
        {#key identityEpoch}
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
        {/key}
      {/if}
    </main>
  {/if}
</div>

<ModalDialog
  open={namePromptOpen}
  title={$t('sharedNote.namePromptTitle')}
  size="sm"
  onClose={closeNamePrompt}
>
  <form
    onsubmit={(e) => {
      e.preventDefault();
      submitCollabName();
    }}
  >
    <div class="name-prompt">
      <p class="name-prompt-copy">{$t('sharedNote.namePromptBody')}</p>
      <label class="name-prompt-label" for="share-name-input">
        {$t('sharedNote.nameLabel')}
      </label>
      <input
        id="share-name-input"
        type="text"
        class="name-prompt-input"
        bind:value={nameInput}
        placeholder={$t('sharedNote.namePlaceholder')}
        maxlength={COLLAB_NAME_MAX_LENGTH}
        autocomplete="off"
      />
    </div>
  </form>
  {#snippet footer()}
    <button class="btn ghost" type="button" onclick={continueAnonymously}>
      {$t('sharedNote.continueAnonymously')}
    </button>
    <button
      class="btn primary"
      type="button"
      disabled={!sanitizeCollabName(nameInput)}
      onclick={submitCollabName}
    >
      {$t('sharedNote.nameContinue')}
    </button>
  {/snippet}
</ModalDialog>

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

  .shared-header-right {
    display: flex;
    align-items: center;
    gap: var(--s2);
    flex-shrink: 0;
  }

  .name-badge {
    display: inline-flex;
    align-items: center;
    min-height: 40px;
    padding: var(--s0_5) var(--s2_5);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    font-size: 11px;
    color: var(--text-primary);
    background: var(--elevated);
    cursor: pointer;
    flex-shrink: 0;
  }

  .name-badge:hover {
    border-color: var(--text-muted);
  }

  .name-badge.anonymous {
    color: var(--text-secondary);
    border-style: dashed;
  }

  .name-prompt {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .name-prompt-copy {
    margin: 0 0 var(--s2);
    font-size: 13px;
    color: var(--text-secondary);
  }

  .name-prompt-label {
    font-size: 12px;
    color: var(--text-secondary);
  }

  .name-prompt-input {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 8px 10px;
    font-size: 13px;
    color: var(--text-primary);
    outline: none;
    width: 100%;
    box-sizing: border-box;
  }

  .name-prompt-input:focus {
    border-color: var(--xp);
  }

  .name-prompt-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .btn {
    padding: 8px 14px;
    border-radius: var(--r);
    font-size: 12px;
    cursor: pointer;
    border: 1px solid var(--border);
  }

  .btn.ghost {
    background: var(--bg);
    color: var(--text-secondary);
  }

  .btn.ghost:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .btn.primary {
    background: var(--xp);
    border-color: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
  }

  .btn.primary:hover:not(:disabled) {
    opacity: 0.85;
  }

  .btn.primary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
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
