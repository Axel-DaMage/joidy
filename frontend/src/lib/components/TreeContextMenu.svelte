<script lang="ts">
  import { createEventDispatcher, onMount } from 'svelte';
  import type { FlatNode } from '$lib/utils/fileTree';
  import SquarePen from 'lucide-svelte/icons/square-pen';
  import MoveRight from 'lucide-svelte/icons/move-right';
  import Trash2 from 'lucide-svelte/icons/trash-2';
  import FilePlus from 'lucide-svelte/icons/file-plus';
  import FolderX from 'lucide-svelte/icons/folder-x';
  import { menuNav } from '$lib/actions/menuNav';
  import { t } from 'svelte-i18n';

  interface Props {
    x: number;
    y: number;
    node: FlatNode;
    onclose?: () => void;
    onrename?: (detail: { node: FlatNode }) => void;
    onmove?: (detail: { node: FlatNode }) => void;
    ondeleteNote?: (detail: { node: FlatNode }) => void;
    onnewNoteInFolder?: (detail: { node: FlatNode }) => void;
    ondeleteFolder?: (detail: { node: FlatNode }) => void;
  }

  let {
    x,
    y,
    node,
    onclose = undefined,
    onrename = undefined,
    onmove = undefined,
    ondeleteNote = undefined,
    onnewNoteInFolder = undefined,
    ondeleteFolder = undefined,
  }: Props = $props();

  // Dual-emit during the Svelte 5 migration: `dispatch` keeps legacy `on:*`
  // callers working, the `on*` props are the runes-style callback API (#1271).
  const dispatch = createEventDispatcher<{
    close: void;
    rename: { node: FlatNode };
    move: { node: FlatNode };
    deleteNote: { node: FlatNode };
    newNoteInFolder: { node: FlatNode };
    deleteFolder: { node: FlatNode };
  }>();

  type CtxAction = 'rename' | 'move' | 'deleteNote' | 'newNoteInFolder' | 'deleteFolder';

  function emitClose() {
    dispatch('close');
    onclose?.();
  }

  function handleItem(action: CtxAction) {
    return () => {
      dispatch(action, { node });
      const onAction = {
        rename: onrename,
        move: onmove,
        deleteNote: ondeleteNote,
        newNoteInFolder: onnewNoteInFolder,
        deleteFolder: ondeleteFolder,
      }[action];
      onAction?.({ node });
      emitClose();
    };
  }

  function adjustPos() {
    const w = menuEl?.offsetWidth ?? 160;
    const h = menuEl?.offsetHeight ?? 120;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let cx = x;
    let cy = y;
    if (cx + w > vw - 8) cx = vw - w - 8;
    if (cy + h > vh - 8) cy = vh - h - 8;
    if (cx < 8) cx = 8;
    if (cy < 8) cy = 8;
    style = `left:${cx}px;top:${cy}px;`;
  }

  let style = $state('');
  let menuEl: HTMLDivElement;

  onMount(() => {
    adjustPos();
    const close = emitClose;
    window.addEventListener('click', close, { once: true });
    window.addEventListener('contextmenu', close, { once: true });
    return () => {
      window.removeEventListener('click', close);
      window.removeEventListener('contextmenu', close);
    };
  });
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  class="ctx-menu"
  bind:this={menuEl}
  {style}
  role="menu"
  aria-label={node.name}
  tabindex="-1"
  use:menuNav={{ onClose: emitClose }}
  onclick={(e) => e.stopPropagation()}
  oncontextmenu={(e) => e.stopPropagation()}
  onkeydown={(e) => e.stopPropagation()}
>
  {#if node.type === 'file'}
    <button class="ctx-item" role="menuitem" tabindex="-1" onclick={handleItem('rename')}>
      <SquarePen size={12} /> {$t('treeContextMenu.rename')}
    </button>
    <button class="ctx-item" role="menuitem" tabindex="-1" onclick={handleItem('move')}>
      <MoveRight size={12} /> {$t('treeContextMenu.move')}
    </button>
    <div class="ctx-divider" role="separator"></div>
    <button
      class="ctx-item ctx-danger"
      role="menuitem"
      tabindex="-1"
      onclick={handleItem('deleteNote')}
    >
      <Trash2 size={12} /> {$t('treeContextMenu.delete')}
    </button>
  {:else}
    <button class="ctx-item" role="menuitem" tabindex="-1" onclick={handleItem('newNoteInFolder')}>
      <FilePlus size={12} /> {$t('treeContextMenu.newNoteHere')}
    </button>
    <button class="ctx-item" role="menuitem" tabindex="-1" onclick={handleItem('rename')}>
      <SquarePen size={12} /> {$t('treeContextMenu.rename')}
    </button>
    <button
      class="ctx-item ctx-danger"
      role="menuitem"
      tabindex="-1"
      onclick={handleItem('deleteFolder')}
    >
      <FolderX size={12} /> {$t('treeContextMenu.deleteFolder')}
    </button>
  {/if}
</div>

<style>
  .ctx-menu {
    position: fixed;
    z-index: var(--z-modal);
    min-width: 160px;
    background: var(--surface, #fff);
    border: 1px solid var(--border, #ddd);
    border-radius: 6px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.18);
    padding: 4px 0;
    display: flex;
    flex-direction: column;
  }
  .ctx-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 14px;
    font-size: 0.8rem;
    background: none;
    border: none;
    cursor: pointer;
    color: var(--text-primary, #222);
    text-align: left;
    width: 100%;
  }
  .ctx-item:hover {
    background: var(--hover, #f0f0f0);
  }
  .ctx-danger {
    color: var(--error, #ef4444);
  }
  .ctx-divider {
    height: 1px;
    background: var(--border-light, #eee);
    margin: 4px 0;
  }
</style>
