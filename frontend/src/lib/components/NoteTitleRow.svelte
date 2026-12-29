<script lang="ts">
  import DynamicIcon from './DynamicIcon.svelte';
  import NoteIconSettingsModal from './NoteIconSettingsModal.svelte';
  import CollabPresence from './CollabPresence.svelte';
  import { Share2 } from '$lib/icons';
  import { extractFrontmatter, getFileIcon } from '$lib/utils/fileTree';
  import { updateFrontmatterInContent } from '$lib/utils/noteContent';
  import { t } from 'svelte-i18n';
  import type { Note } from '$lib/api';
  import type { CollabStatus, CollabUser } from '$lib/utils/collab';

  interface Props {
    note: Note | null;
    title: string;
    content: string;
    collaborators?: CollabUser[];
    collabStatus?: CollabStatus;
    onShareClick?: () => void;
    triggerAutosave: () => void;
    onContentChange: () => void;
    handleSave: () => void;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    note,
    title = $bindable(),
    content = $bindable(),
    collaborators = [],
    collabStatus = 'disabled',
    onShareClick = undefined,
    triggerAutosave,
    onContentChange,
    handleSave,
  }: Props = $props();
  /* eslint-enable prefer-const */

  let showIconSettings = $state(false);
  let customColor = $state('#ffffff');

  $effect(() => {
    const fm = extractFrontmatter(content || note?.content || '');
    customColor = fm.color || '#ffffff';
  });

  const iconMeta = $derived(extractFrontmatter(content || note?.content || ''));
  const noteIcon = $derived(
    iconMeta.icon || (note ? getFileIcon(note.title, content || note.content || '') : 'File')
  );
  const noteIconColor = $derived(iconMeta.color || undefined);
  const noteIconPack = $derived(iconMeta.pack || undefined);

  function pickIcon(ic: string) {
    // Write only the canonical lucide icon name; the active icon pack is
    // resolved at render time.
    updateFrontmatterMany([
      ['icon', ic],
    ]);
  }

  function updateFrontmatter(key: string, value: string) {
    updateFrontmatterMany([[key, value]]);
  }

  function updateFrontmatterMany(entries: [string, string][]) {
    content = entries.reduce(
      (c, [key, value]) => updateFrontmatterInContent(c, key, value),
      content
    );
    onContentChange();
    handleSave();
  }
</script>

<!-- Title -->
<div class="title-row">
  <button
    class="note-icon-btn"
    title={$t('noteEditor.customizeIcon')}
    aria-label={$t('noteEditor.customizeIcon')}
    type="button"
    onclick={() => (showIconSettings = true)}
  >
    <DynamicIcon name={noteIcon} size={16} color={noteIconColor} pack={noteIconPack} />
  </button>
  <input
    class="title-input"
    bind:value={title}
    placeholder={$t('noteEditor.titlePlaceholder')}
    aria-label={$t('noteEditor.titleLabel')}
    onkeydown={(e) => e.key === 'Enter' && handleSave()}
    oninput={triggerAutosave}
  />
  <CollabPresence {collaborators} status={collabStatus} />
  {#if note && onShareClick}
    <button
      class="share-note-btn"
      type="button"
      title={$t('noteEditor.shareNote')}
      aria-label={$t('noteEditor.shareNote')}
      data-testid="share-note-btn"
      onclick={onShareClick}
    >
      <Share2 size={14} />
      <span>{$t('noteEditor.share')}</span>
    </button>
  {/if}
</div>

<NoteIconSettingsModal
  bind:open={showIconSettings}
  bind:customColor
  {updateFrontmatter}
  {updateFrontmatterMany}
  {pickIcon}
/>

<style>
  .note-icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    position: relative;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-muted);
    cursor: pointer;
    flex-shrink: 0;
  }

  /* 40px tap target (#2288): transparent overlay grows the hit area
     without growing the 28px visual. */
  .note-icon-btn::before {
    content: '';
    position: absolute;
    inset: -6px;
  }

  .note-icon-btn:hover {
    background: var(--elevated);
    color: var(--text-primary);
  }

  .title-input {
    flex: 1;
    background: transparent;
    border: none;
    outline: none;
    font-size: 22px;
    font-weight: 400;
    font-family: var(--font-sans);
    color: var(--text-primary);
    line-height: 1.3;
  }
  .title-input::placeholder {
    color: var(--text-muted);
  }
  .title-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
    border-radius: 4px;
  }

  .title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 20px 24px 12px;
    border-bottom: 1px solid var(--border-light, var(--border));
    flex-shrink: 0;
  }

  .share-note-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-primary);
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    flex-shrink: 0;
  }

  .share-note-btn:hover {
    background: var(--elevated);
  }
</style>
