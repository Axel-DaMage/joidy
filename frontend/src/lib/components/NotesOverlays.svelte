<script lang="ts">
  import { api } from '$lib/api';
  import LazyIconPicker from './LazyIconPicker.svelte';
  import IconColorField from './IconColorField.svelte';
  import ModalDialog from './ModalDialog.svelte';
  import TreeContextMenu from './TreeContextMenu.svelte';
  import FolderPicker from './FolderPicker.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import { updateFolderMeta } from '$lib/stores/settings';
  import { updateNote } from '$lib/stores/notes';
  import { showNotification } from '$lib/stores/notifications';
  import {
    refreshTree,
    handleRename,
    confirmRename,
    handleMove,
    confirmMove,
    handleDeleteNote,
    handleNewNoteInFolder,
    handleDeleteFolder,
    confirmDeleteFolder,
  } from '$lib/utils/notesPage';
  import {
    flatNodes,
    ctxMenu,
    renamingNode,
    renameValue,
    movingNode,
    editingFolder,
    editingFolderNote,
    folderColor,
    folderIcon,
    creatingFolder,
    newFolderName,
    newFolderParent,
    newFolderIcon,
    newFolderColor,
    deletingFolder,
  } from '$lib/stores/notesUi';
  import { t } from 'svelte-i18n';

  // Derived once instead of an inline .filter() in {#each}, which would
  // reallocate the array on every invalidation (#2296).
  const folders = $derived($flatNodes.filter((n) => n.type === 'folder'));

  async function createFolder() {
    if (!$newFolderName.trim()) return;
    const targetPath = $newFolderParent
      ? `${$newFolderParent}/${$newFolderName.trim()}`
      : $newFolderName.trim();
    try {
      await api.folders.create(targetPath);
      updateFolderMeta(targetPath, { icon: $newFolderIcon, color: $newFolderColor });
      $creatingFolder = false;
      await refreshTree();
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('notesPage.createFolderError'), 'error');
    }
  }

  function closeCustomize() {
    $editingFolder = null;
    $editingFolderNote = null;
  }

  async function saveCustomize() {
    if ($editingFolder) {
      updateFolderMeta($editingFolder, { icon: $folderIcon, color: $folderColor });
      if ($editingFolderNote) {
        let content = $editingFolderNote.content;
        const match = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
        if (match) {
          let yaml = match[1];
          if (yaml.match(/(?:^|\n)icon:\s*([^\n]*)/)) {
            yaml = yaml.replace(/((?:^|\n)icon:\s*)([^\n]*)/, `$1${$folderIcon}`);
          } else {
            yaml += `\nicon: ${$folderIcon}`;
          }
          if (yaml.match(/(?:^|\n)iconColor:\s*([^\n]*)/)) {
            yaml = yaml.replace(/((?:^|\n)iconColor:\s*)([^\n]*)/, `$1${$folderColor}`);
          } else {
            yaml += `\niconColor: ${$folderColor}`;
          }
          content = content.replace(/^---\r?\n([\s\S]*?)\r?\n---/, `---\n${yaml}\n---`);
        } else {
          content = `---\nicon: ${$folderIcon}\niconColor: ${$folderColor}\n---\n\n${content}`;
        }
        await updateNote($editingFolderNote.id, { content });
      }
    }
    closeCustomize();
  }
</script>

<!-- Create folder modal -->
<ModalDialog
  open={$creatingFolder}
  title={$t('notesPage.createFolderTitle')}
  size="md"
  bodyClass="customize-body"
  onClose={() => ($creatingFolder = false)}
>
  <div class="field">
    <span class="field-label">{$t('notesPage.name')}</span>
    <input
      type="text"
      class="input"
      bind:value={$newFolderName}
      placeholder={$t('notesPage.newFolderPlaceholder')}
      aria-label={$t('notesPage.name')}
    />
  </div>

  <div class="field">
    <span class="field-label">{$t('notesPage.location')}</span>
    <select class="input" bind:value={$newFolderParent} aria-label={$t('notesPage.location')}>
      <option value="">{$t('folderPicker.root')}</option>
      {#each folders as f (f.path)}
        <option value={f.path}>{f.path}</option>
      {/each}
    </select>
  </div>

  <div class="field">
    <span class="field-label">{$t('notesPage.color')}</span>
    <IconColorField bind:value={$newFolderColor} icon={$newFolderIcon} colorLabel={$t('notesPage.color')} />
  </div>

  <div class="field icon-field">
    <span class="field-label">{$t('notesPage.icon')}</span>
    <LazyIconPicker
      selected={$newFolderIcon}
      color={$newFolderColor}
      onSelect={(ic) => ($newFolderIcon = ic)}
    />
  </div>

  {#snippet footer()}
    <button class="btn btn-ghost" onclick={() => ($creatingFolder = false)}
      >{$t('notesPage.cancel')}</button
    >
    <button class="btn btn-primary" disabled={!$newFolderName.trim()} onclick={createFolder}
      >{$t('notesPage.create')}</button
    >
  {/snippet}
</ModalDialog>

{#key $ctxMenu}
  {#if $ctxMenu}
    <TreeContextMenu
      x={$ctxMenu.x}
      y={$ctxMenu.y}
      node={$ctxMenu.node}
      onClose={() => ($ctxMenu = null)}
      onRename={handleRename}
      onMove={handleMove}
      ondeleteNote={handleDeleteNote}
      onnewNoteInFolder={handleNewNoteInFolder}
      ondeleteFolder={handleDeleteFolder}
    />
  {/if}
{/key}

{#if $renamingNode}
  <ModalDialog
    open={true}
    title={$t('notesPage.renameTitle')}
    size="sm"
    onClose={() => ($renamingNode = null)}
  >
    <input
      type="text"
      class="input"
      bind:value={$renameValue}
      aria-label={$t('notesPage.renameTitle')}
      onkeydown={(e) => e.key === 'Enter' && confirmRename()}
    />
    {#snippet footer()}
      <button class="btn btn-ghost" onclick={() => ($renamingNode = null)}
        >{$t('notesPage.cancel')}</button
      >
      <button class="btn btn-primary" disabled={!$renameValue.trim()} onclick={confirmRename}
        >{$t('notesPage.save')}</button
      >
    {/snippet}
  </ModalDialog>
{/if}

{#if $movingNode}
  <FolderPicker
    flatNodes={$flatNodes}
    onClose={() => ($movingNode = null)}
    onSelect={confirmMove}
  />
{/if}

<!-- Folder delete confirmation (replaces window.confirm, #1308) -->
<ConfirmDialog
  open={$deletingFolder !== null}
  title={$t('notesPage.deleteFolderTitle')}
  message={$deletingFolder
    ? $t('notesPage.deleteFolderMessage', { values: { name: $deletingFolder.name } })
    : ''}
  confirmLabel={$t('notesPage.deleteFolder')}
  danger
  onConfirm={confirmDeleteFolder}
  onClose={() => ($deletingFolder = null)}
/>

<!-- Folder customize modal -->
<ModalDialog
  open={$editingFolder !== null}
  title={$t('notesPage.customizeFolderTitle')}
  size="lg"
  bodyClass="customize-body"
  onClose={closeCustomize}
>
  <div class="field">
    <span class="field-label">{$t('notesPage.color')}</span>
    <IconColorField bind:value={$folderColor} icon={$folderIcon} colorLabel={$t('notesPage.color')} />
  </div>

  <div class="field icon-field">
    <span class="field-label">{$t('notesPage.icon')}</span>
    <LazyIconPicker
      selected={$folderIcon}
      color={$folderColor}
      onSelect={(ic) => ($folderIcon = ic)}
    />
  </div>

  {#snippet footer()}
    <button class="btn btn-ghost" onclick={closeCustomize}>{$t('notesPage.cancel')}</button>
    <button class="btn btn-primary" onclick={saveCustomize}>{$t('notesPage.save')}</button>
  {/snippet}
</ModalDialog>

<style>
  .field {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .field-label {
    font-size: 10px;
    font-weight: 600;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }
  .field .input,
  .field select.input {
    width: 100%;
  }
</style>
