<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { tick } from 'svelte';
  import { ChevronRight, Settings } from '$lib/icons';
      import DynamicIcon from './DynamicIcon.svelte';
  import NoteCard from './NoteCard.svelte';
  import VirtualList from './VirtualList.svelte';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import {
    notesLoading,
    loadingMore,
    selectedNoteIds,
    bulkMode,
    toggleNoteSelection,
  } from '$lib/stores/notes';
  import {
    search,
    selectedNote,
    viewMode,
    sortMode,
    allCollapsed,
    collapsed,
    notesPrefsReady,
    scrollReady,
    filtered,
    flatNodes,
    listScrollEl,
    registerListScrollEl,
    virtualScrollTop,
    __treeScrollTop,
    __listScrollTop,
  } from '$lib/stores/notesUi';
  import {
    openNote,
    openFolderCustomizer,
    handleContextMenu,
    toggleFolder,
    onListScroll,
    onVirtualScrollChange,
    handleNearBottom,
    persist,
  } from '$lib/utils/notesPage';
  import { t } from 'svelte-i18n';

  let lastRestoredViewMode: 'tree' | 'list' = $state('tree');
  let scrollRestored = $state(false);

  const collapsedSignature = $derived(Array.from($collapsed).sort().join('|'));

  // Persist prefs whenever these change (mirrors the original page reactive block).
  $effect(() => {
    if ($notesPrefsReady) {
      void $viewMode;
      void $sortMode;
      void $allCollapsed;
      void collapsedSignature;
      void $search;
      void $selectedNote?.id;
      persist();
    }
  });

  // Restore scroll position when the view mode flips away from the restored one.
  $effect(() => {
    if ($notesPrefsReady && $viewMode !== lastRestoredViewMode) {
      lastRestoredViewMode = $viewMode;
      const target = $viewMode === 'tree' ? $__treeScrollTop : $__listScrollTop;
      $virtualScrollTop = target;
      tick().then(() => {
        const el = $listScrollEl;
        if (!el) return;
        el.scrollTop = target;
        $virtualScrollTop = target;
      });
    }
  });

  // Apply the restored scroll position once prefs are loaded (the page sets
  // notesPrefsReady after reading localStorage).
  $effect(() => {
    if ($notesPrefsReady && !scrollRestored) {
      scrollRestored = true;
      lastRestoredViewMode = $viewMode;
      tick().then(() => {
        const target = $viewMode === 'tree' ? $__treeScrollTop : $__listScrollTop;
        const el = $listScrollEl;
        if ($flatNodes.length > 50 || $filtered.length > 50) {
          $virtualScrollTop = target;
        } else if (el) {
          el.scrollTop = target;
        }
        $scrollReady = true;
      });
    }
  });
</script>

<div
  class={['list-scroll', { 'scroll-ready': $scrollReady }]}
  aria-busy={$notesLoading || $loadingMore}
  {@attach fromAction(registerListScrollEl)}
  onscroll={onListScroll}
>
  {#if $notesLoading}
    <div class="notes-skeleton" role="status">
      <span class="visually-hidden">{$t('notesPage.loading')}</span>
      {#each [0, 1, 2, 3, 4, 5] as i (i)}
        <!-- Shared `m-skeleton` shimmer (motion system, #1657). -->
        <div
          class={['notes-skeleton-row m-skeleton', { tree: $viewMode === 'tree' }]}
          aria-hidden="true"
        ></div>
      {/each}
    </div>
  {:else if $viewMode === 'tree'}
    {#if $flatNodes.length === 0}
      <div class="empty-msg">
        {$search ? $t('notesPage.noResults') : $t('notesPage.emptyNotes')}
      </div>
    {:else if $flatNodes.length > 50}
      <VirtualList
        items={$flatNodes}
        itemHeight={26}
        getKey={(n, i) => n.path ?? i}
        bind:scrollTop={$virtualScrollTop}
        onScrollChange={onVirtualScrollChange}
        role="tree"
        ariaLabel={$t('notesPage.treeLabel')}
      >
        {#snippet children(item, index)}
        {#if item.type === 'folder'}
          <div
            class="tree-row folder-row"
            style="padding-left: {8 + item.depth * 14}px"
            role="treeitem"
            tabindex="0"
            aria-expanded={!$collapsed.has(item.path)}
            aria-selected="false"
            aria-level={item.depth + 1}
            aria-setsize={$flatNodes.length}
            aria-posinset={index + 1}
            onclick={() => toggleFolder(item.path)}
            onkeydown={(e) =>
              (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), toggleFolder(item.path))}
            oncontextmenu={(e) => handleContextMenu(e, item)}
          >
            <span class={['chevron', { open: !$collapsed.has(item.path) }]}>
              <ChevronRight size={11} />
            </span>
            <div class="t-icon">
              <DynamicIcon name={item.icon} size={13} color={item.color} pack={item.pack} />
            </div>
            <span class="t-name folder-name">{item.name}</span>
            <button
              class="folder-settings-btn"
              title={$t('notesPage.customizeFolder')}
              aria-label={$t('notesPage.customizeFolder')}
              onclick={() => openFolderCustomizer(item)}
            >
              <Settings size={10} />
            </button>
            <span class="t-count">{item.childCount}</span>
          </div>
        {:else}
          <div
            class={['tree-row file-row', { active: item.note?.id === $selectedNote?.id }]}
            style="padding-left: {20 + item.depth * 14}px"
            role="treeitem"
            tabindex="0"
            aria-selected={item.note?.id === $selectedNote?.id}
            aria-level={item.depth + 1}
            aria-setsize={$flatNodes.length}
            aria-posinset={index + 1}
            onclick={() => item.note && openNote(item.note)}
            onkeydown={(e) =>
              (e.key === 'Enter' || e.key === ' ') &&
              item.note &&
              (e.preventDefault(), openNote(item.note))}
            oncontextmenu={(e) => handleContextMenu(e, item)}
          >
            <div class="t-icon file-icon">
              <DynamicIcon name={item.icon} size={11} color={item.color} pack={item.pack} />
            </div>
            <span class="t-name file-name">{item.name}</span>
            <button
              class="folder-settings-btn"
              title={$t('notesPage.customizeNote')}
              aria-label={$t('notesPage.customizeNote')}
              onclick={() =>
                openFolderCustomizer({
                  path: item.note?.source_path || item.path,
                  icon: item.icon,
                  color: item.color,
                  note: item.note,
                })}
            >
              <Settings size={10} />
            </button>
          </div>
        {/if}
        {/snippet}
      </VirtualList>
    {:else}
      <div class="tree-wrap" role="tree" aria-label={$t('notesPage.treeLabel')}>
        {#each $flatNodes as node, i (node.path)}
          {#if node.type === 'folder'}
            <div
              class="tree-row folder-row"
              style="padding-left: {8 + node.depth * 14}px"
              role="treeitem"
              tabindex="0"
              aria-expanded={!$collapsed.has(node.path)}
              aria-selected="false"
              aria-level={node.depth + 1}
              aria-setsize={$flatNodes.length}
              aria-posinset={i + 1}
              onclick={() => toggleFolder(node.path)}
              onkeydown={(e) =>
                (e.key === 'Enter' || e.key === ' ') &&
                (e.preventDefault(), toggleFolder(node.path))}
              oncontextmenu={(e) => handleContextMenu(e, node)}
            >
              <span class={['chevron', { open: !$collapsed.has(node.path) }]}>
                <ChevronRight size={11} />
              </span>
              <div class="t-icon">
                <DynamicIcon name={node.icon} size={13} color={node.color} pack={node.pack} />
              </div>
              <span class="t-name folder-name">{node.name}</span>
              <button
                class="folder-settings-btn"
                title={$t('notesPage.customizeFolder')}
                aria-label={$t('notesPage.customizeFolder')}
                onclick={() => openFolderCustomizer(node)}
              >
                <Settings size={10} />
              </button>
              <span class="t-count">{node.childCount}</span>
            </div>
          {:else}
            <div
              class={['tree-row file-row', { active: node.note?.id === $selectedNote?.id }]}
              style="padding-left: {20 + node.depth * 14}px"
              role="treeitem"
              tabindex="0"
              aria-selected={node.note?.id === $selectedNote?.id}
              aria-level={node.depth + 1}
              aria-setsize={$flatNodes.length}
              aria-posinset={i + 1}
              onclick={() => node.note && openNote(node.note)}
              onkeydown={(e) =>
                (e.key === 'Enter' || e.key === ' ') &&
                node.note &&
                (e.preventDefault(), openNote(node.note))}
              oncontextmenu={(e) => handleContextMenu(e, node)}
            >
              <div class="t-icon file-icon">
                <DynamicIcon name={node.icon} size={11} color={node.color} pack={node.pack} />
              </div>
              <span class="t-name file-name">{node.name}</span>
              <button
                class="folder-settings-btn"
                title={$t('notesPage.customizeNote')}
                aria-label={$t('notesPage.customizeNote')}
                onclick={() =>
                  openFolderCustomizer({
                    path: node.note?.source_path || node.path,
                    icon: node.icon,
                    color: node.color,
                    note: node.note,
                  })}
              >
                <Settings size={10} />
              </button>
            </div>
          {/if}
        {/each}
      </div>
    {/if}
  {:else}
    {#if $filtered.length === 0}
      <div class="empty-msg">
        {$search ? $t('notesPage.noResults') : $t('notesPage.emptyNotes')}
      </div>
    {:else if $filtered.length > 50}
      <VirtualList
        items={$filtered}
        itemHeight={52}
        bind:scrollTop={$virtualScrollTop}
        onScrollChange={onVirtualScrollChange}
        onNearBottom={handleNearBottom}
      >
        {#snippet children(item)}
          <NoteCard
            note={item}
            active={$selectedNote?.id === item.id}
            selected={$selectedNoteIds.has(item.id)}
            bulkMode={$bulkMode}
            onSelect={openNote}
            onToggleSelect={toggleNoteSelection}
            onCustomize={openFolderCustomizer}
          />
        {/snippet}
      </VirtualList>
    {:else}
      {#each $filtered as note, i (note.id)}
        <!-- Staggered rise entrance (shared motion system, #1657). Only the
             non-virtualized branch animates — VirtualList mounts rows on
             scroll, where an entrance would replay endlessly. -->
        <div in:rise={{ delay: staggerDelay(i, { step: 20 }), duration: 260 }}>
          <NoteCard
            {note}
            active={$selectedNote?.id === note.id}
            selected={$selectedNoteIds.has(note.id)}
            bulkMode={$bulkMode}
            onSelect={openNote}
            onToggleSelect={toggleNoteSelection}
            onCustomize={openFolderCustomizer}
          />
        </div>
      {/each}
    {/if}
  {/if}

  {#if $loadingMore}
    <div class="loading-more-indicator" role="status">{$t('notesPage.loading')}</div>
  {/if}
</div>

<style>
  .list-scroll {
    flex: 1;
    overflow-y: auto;
    overflow-x: hidden;
  }
  .list-scroll:not(.scroll-ready) {
    visibility: hidden;
  }

  .tree-wrap {
    padding: 4px 0;
  }

  .empty-msg {
    padding: 32px 16px;
    text-align: center;
    color: var(--text-muted);
    font-size: 12px;
  }

  .notes-skeleton {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px;
  }
  /* Gradient sweep + border-radius come from the shared `m-skeleton`
     utility (app.css); this class only keeps the geometry. */
  .notes-skeleton-row {
    height: 44px;
    flex-shrink: 0;
  }
  .notes-skeleton-row.tree {
    height: 24px;
  }

  .loading-more-indicator {
    text-align: center;
    padding: 10px 12px;
    font-size: 12px;
    color: var(--text-muted);
    font-family: var(--font-mono);
  }

  /* ── Tree rows ──
     Each .tree-row wraps its own content + settings button; the button stays
     in the tab order and is revealed on row hover / focus-within (#1268). */
  .tree-row {
    display: flex;
    align-items: center;
    gap: 5px;
    padding-right: 8px;
    height: 26px;
    margin: 0 4px;
    border-radius: 3px;
    cursor: pointer;
    user-select: none;
    flex: 1;
    min-width: 0;
    transition: background var(--t-fast);
  }
  .tree-row:hover,
  .tree-row:focus-within {
    background: var(--hover);
  }
  .file-row.active {
    background: var(--elevated);
  }

  .chevron {
    color: var(--text-muted);
    display: flex;
    align-items: center;
    flex-shrink: 0;
    transition: transform var(--t-fast);
  }
  .chevron.open {
    transform: rotate(90deg);
  }

  .t-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    width: 16px;
    height: 16px;
  }
  .file-icon {
    opacity: 0.9;
  }

  .t-name {
    font-size: 12px;
    font-family: var(--font-sans);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    flex: 1;
    min-width: 0;
    color: var(--text-secondary);
  }
  .file-row.active .t-name {
    color: var(--text-primary);
  }

  .t-count {
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    flex-shrink: 0;
  }

  /* Folder/note settings button — hidden visually but kept in the tab order
     (opacity, not display:none) and revealed on row hover, row focus-within
     or its own focus (#1268). */
  .folder-settings-btn {
    display: flex;
    align-items: center;
    opacity: 0;
    pointer-events: none;
    padding: 2px;
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    border-radius: 3px;
    margin: 0 8px 0 4px;
    flex-shrink: 0;
    transition: opacity var(--t-fast);
  }
  .tree-row:hover .folder-settings-btn,
  .tree-row:focus-within .folder-settings-btn,
  .folder-settings-btn:focus-visible {
    opacity: 1;
    pointer-events: auto;
  }
  .folder-settings-btn:hover {
    color: var(--accent);
    background: var(--border-light);
  }

  /* ── Responsive ── */
</style>
