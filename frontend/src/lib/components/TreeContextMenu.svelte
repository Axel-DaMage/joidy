<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { onMount } from 'svelte';
  import type { FlatNode } from '$lib/utils/fileTree';
  import { SquarePen, MoveRight, Trash2, FilePlus, FolderX } from '$lib/icons';
          import { menuNav } from '$lib/actions/menuNav';
  import { t } from 'svelte-i18n';

  interface Props {
    x: number;
    y: number;
    node: FlatNode;
    onClose?: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onRename?: (detail: { node: FlatNode }) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onMove?: (detail: { node: FlatNode }) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    ondeleteNote?: (detail: { node: FlatNode }) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onnewNoteInFolder?: (detail: { node: FlatNode }) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    ondeleteFolder?: (detail: { node: FlatNode }) => void;
  }

  const {
    x,
    y,
    node,
    onClose = undefined,
    onRename = undefined,
    onMove = undefined,
    ondeleteNote = undefined,
    onnewNoteInFolder = undefined,
    ondeleteFolder = undefined,
  }: Props = $props();

  type CtxAction = 'rename' | 'move' | 'deleteNote' | 'newNoteInFolder' | 'deleteFolder';

  function emitClose() {
    onClose?.();
  }

  function handleItem(action: CtxAction) {
    return () => {
      const onAction = {
        rename: onRename,
        move: onMove,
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

<div
  class="ctx-menu"
  bind:this={menuEl}
  {style}
  role="menu"
  aria-label={node.name}
  tabindex="-1"
  {@attach fromAction(menuNav, () => ({ onClose: emitClose }))}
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
    border-radius: var(--r);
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
