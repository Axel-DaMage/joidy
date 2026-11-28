<script lang="ts">
  import { createEventDispatcher } from 'svelte';
  import { goto } from '$app/navigation';
  import TagChip from './TagChip.svelte';
  import { findNoteByTitle } from '$lib/stores/notes';
  import { folderMetaStore, updateFolderMeta } from '$lib/stores/settings';
  import Settings from 'lucide-svelte/icons/settings';
  import type { Note } from '$lib/api';
  import DynamicIcon from './DynamicIcon.svelte';
  import { extractFrontmatter, getFileIcon } from '$lib/utils/fileTree';
  import { getLocale } from '$lib/stores/locale';
  import { t } from 'svelte-i18n';

  interface Props {
    note: Note;
    active?: boolean;
    showTags?: boolean;
    selected?: boolean;
    bulkMode?: boolean;
    // Dual-emit during the Svelte 5 migration: `dispatch` keeps legacy `on:*`
    // callers working, these `on*` props are the runes-style callback API (#1271).
    onselect?: (note: Note) => void;
    ondelete?: (id: number) => void;
    oncustomize?: (detail: {
      path: string;
      icon: string | null;
      color: string | null;
      note?: Note;
    }) => void;
    ontoggleSelect?: (id: number) => void;
  }

  let {
    note,
    active = false,
    showTags = true,
    selected = false,
    bulkMode = false,
    onselect = undefined,
    oncustomize = undefined,
    ontoggleSelect = undefined,
  }: Props = $props();

  const dispatch = createEventDispatcher<{
    select: Note;
    delete: number;
    customize: { path: string; icon: string | null; color: string | null; note?: Note };
    toggleSelect: number;
  }>();

  function emitSelect() {
    if (bulkMode) {
      dispatch('toggleSelect', note.id);
      ontoggleSelect?.(note.id);
    } else {
      dispatch('select', note);
      onselect?.(note);
    }
  }

  function formatDate(iso: string): string {
    const d = new Date(iso);
    const now = new Date();
    const diffMs = now.getTime() - d.getTime();
    const diffDays = Math.floor(diffMs / 86400000);
    if (diffDays <= 0) return 'hoy'; // ≤0 handles timezone-naive UTC strings
    if (diffDays === 1) return 'ayer';
    if (diffDays < 7) return `hace ${diffDays} días`;
    return d.toLocaleDateString(getLocale(), { day: 'numeric', month: 'short' });
  }

  function getFileMeta() {
    const key = note.source_path || `note-${note.id}`;
    const meta = $folderMetaStore[key] || {};
    const fm = extractFrontmatter(note.content || '');
    return {
      icon: meta.icon || fm.icon || getFileIcon(note.title, note.content || ''),
      color: meta.color || fm.color || undefined,
      pack: fm.pack || undefined,
    };
  }

  function getMetaKey(): string {
    return note.source_path || `note-${note.id}`;
  }

  function onCustomize(e: Event) {
    e.stopPropagation();
    const detail = {
      path: getMetaKey(),
      icon: getFileMeta().icon,
      color: getFileMeta().color ?? null,
      note,
    };
    dispatch('customize', detail);
    oncustomize?.(detail);
  }

  let meta = $derived(getFileMeta());
</script>

<div
  class="note-card"
  class:active
  class:bulk-selected={selected}
  role="button"
  tabindex="0"
  aria-label={note.title}
  aria-pressed={selected}
  onclick={emitSelect}
  onkeydown={(e) =>
    // Ignore keydowns bubbled from inner controls (checkbox, customize
    // button) — they own their Enter/Space activation; preventDefault here
    // would kill their native click (#1268).
    e.target === e.currentTarget &&
    (e.key === 'Enter' || e.key === ' ') &&
    (e.preventDefault(), emitSelect())}
>
  <div class="note-header">
    {#if bulkMode}
      <input
        type="checkbox"
        class="note-checkbox"
        checked={selected}
        aria-label={$t('noteCard.select', { values: { title: note.title } })}
        onclick={(e) => e.stopPropagation()}
        onchange={() => {
          dispatch('toggleSelect', note.id);
          ontoggleSelect?.(note.id);
        }}
      />
    {/if}
    <div class="note-icon">
      <DynamicIcon name={meta.icon} size={12} color={meta.color} pack={meta.pack} />
    </div>
    <span class="note-title truncate">{note.title}</span>
    <span class="note-date caption">{formatDate(note.created_at)}</span>
    {#if !bulkMode}
      <button
        type="button"
        class="note-settings-btn"
        title={$t('noteCard.customize')}
        aria-label={$t('noteCard.customize')}
        onclick={onCustomize}
      >
        <Settings size={10} />
      </button>
    {/if}
  </div>
  {#if showTags && note.tags.length > 0}
    <div class="note-tags">
      {#each note.tags.slice(0, 4) as tag}
        <TagChip
          {tag}
          onclick={(tag) => {
            const linkedNote = findNoteByTitle(tag);
            if (linkedNote) {
              goto(`/notes?id=${linkedNote.id}`);
            }
          }}
        />
      {/each}
      {#if note.tags.length > 4}
        <span class="caption">+{note.tags.length - 4}</span>
      {/if}
    </div>
  {/if}
</div>

<style>
  .note-card {
    padding: var(--s3) var(--s4);
    border-bottom: 1px solid var(--border-light);
    cursor: pointer;
    transition: background var(--t-normal);
    position: relative;
  }

  .note-card:hover {
    background: var(--elevated);
  }
  .note-card.active {
    background: var(--elevated);
    border-left: 2px solid var(--text-secondary);
  }
  .note-card.bulk-selected {
    background: var(--elevated);
    border-left: 2px solid var(--accent);
  }

  .note-header {
    display: flex;
    align-items: center;
    gap: var(--s3);
    margin-bottom: 4px;
  }

  .note-title {
    font-size: 13px;
    color: var(--text-primary);
    font-weight: 400;
    flex: 1;
  }

  .note-date {
    flex-shrink: 0;
  }

  .note-icon {
    flex-shrink: 0;
    margin-right: 4px;
  }

  .note-checkbox {
    flex-shrink: 0;
    width: 14px;
    height: 14px;
    accent-color: var(--accent);
    cursor: pointer;
  }

  /* Keep the button in the tab order (opacity, not display:none) and reveal
     it on card hover, card focus-within or its own focus (#1268). */
  .note-settings-btn {
    flex-shrink: 0;
    display: flex;

    padding: 2px;
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    border-radius: 3px;
    /* Stay tabbable but visually hidden until hover/focus (#1308). */
    opacity: 0;
    pointer-events: none;
    transition: opacity var(--t-fast);
  }

  .note-card:hover .note-settings-btn,
  .note-card:focus-within .note-settings-btn,
  .note-settings-btn:focus-visible {
    opacity: 1;
    pointer-events: auto;
  }

  .note-settings-btn:hover {
    color: var(--accent);
    background: var(--border-light);
  }

  .note-tags {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-top: 4px;
  }
</style>
