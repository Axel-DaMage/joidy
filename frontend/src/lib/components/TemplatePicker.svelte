<script module lang="ts">
  // Unique suffixes so multiple pickers never collide on listbox/option ids.
  let tpInstanceCount = 0;
</script>

<script lang="ts">
  import ModalDialog from './ModalDialog.svelte';
  import { Search, NotebookPen } from '$lib/icons';
  import { _ } from 'svelte-i18n';
  import { listTemplates } from '$lib/utils/templates';
  import { logger } from '$lib/utils/logger';
  import type { VaultTemplate } from '$lib/api';

  // Template picker modal (#2530): lists the .md files of the configured
  // vault templates folder and reports the chosen one to the caller, which
  // performs variable substitution + insertion.
  /* eslint-disable prefer-const -- destructure may gain $bindable props rebound inside this component; must stay let */
  let {
    open = false,
    onSelect,
    onClose,
  }: {
    open?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect?: (template: VaultTemplate) => void;
    onClose?: () => void;
  } = $props();
  /* eslint-enable prefer-const */

  // eslint-disable-next-line no-useless-assignment -- the stored increment is read by the next component instance
  const uid = `tp-${tpInstanceCount++}`;
  const listId = `${uid}-list`;

  let templates = $state<VaultTemplate[]>([]);
  let folder = $state('');
  let loading = $state(false);
  let loadError = $state(false);
  let query = $state('');
  let highlight = $state(0);

  const q = $derived(query.trim().toLowerCase());
  const results = $derived(
    (q ? templates.filter((tp) => tp.name.toLowerCase().includes(q)) : templates).slice(0, 50)
  );
  const activeOptionId = $derived(open && results[highlight] ? `${uid}-opt-${highlight}` : undefined);

  $effect(() => {
    if (!open) return;
    query = '';
    highlight = 0;
    void load();
  });

  async function load() {
    loading = true;
    loadError = false;
    try {
      const res = await listTemplates();
      templates = res.templates;
      folder = res.folder;
    } catch (e) {
      logger.warn('[templatePicker] template listing failed:', e);
      templates = [];
      loadError = true;
    } finally {
      loading = false;
    }
  }

  function pick(template: VaultTemplate) {
    onSelect?.(template);
    onClose?.();
  }

  function close() {
    onClose?.();
  }

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (results.length) highlight = (highlight + 1) % results.length;
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (results.length) highlight = (highlight - 1 + results.length) % results.length;
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (results[highlight]) pick(results[highlight]);
    }
  }
</script>

<ModalDialog {open} title={$_('templates.title')} size="sm" onClose={close}>
  <div class="tp-picker">
    <div class="tp-input-row">
      <Search size={14} />
      <input
        type="text"
        role="combobox"
        aria-expanded={results.length > 0}
        aria-controls={listId}
        aria-activedescendant={activeOptionId}
        aria-autocomplete="list"
        aria-label={$_('templates.searchLabel')}
        bind:value={query}
        placeholder={$_('templates.searchPlaceholder')}
        oninput={() => (highlight = 0)}
        onkeydown={handleKeydown}
        autocomplete="off"
        spellcheck="false"
      />
    </div>
    <div class="tp-list" role="listbox" id={listId} aria-label={$_('templates.listLabel')}>
      {#if loading}
        <div class="tp-state">{$_('templates.loading')}</div>
      {:else if loadError}
        <div class="tp-state">{$_('templates.loadError')}</div>
      {:else if results.length === 0}
        <div class="tp-state">
          {q ? $_('templates.noMatches') : $_('templates.empty', { values: { folder } })}
        </div>
      {:else}
        {#each results as template, i (template.name)}
          <button
            type="button"
            id="{uid}-opt-{i}"
            role="option"
            aria-selected={i === highlight}
            class={['tp-option', { active: i === highlight }]}
            onclick={() => pick(template)}
            onmouseenter={() => (highlight = i)}
          >
            <NotebookPen size={14} />
            <span class="tp-option-name">{template.name}</span>
          </button>
        {/each}
      {/if}
    </div>
  </div>
</ModalDialog>

<style>
  .tp-picker {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .tp-input-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
  }

  .tp-input-row:focus-within {
    border-color: var(--xp);
  }

  .tp-input-row input {
    flex: 1;
    min-width: 0;
    border: none;
    background: transparent;
    color: var(--text-primary);
    font-size: 14px;
    outline: none;
  }

  .tp-input-row input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .tp-list {
    max-height: 260px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
  }

  .tp-option {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 8px 12px;
    border: none;
    background: transparent;
    color: var(--text-secondary);
    font-size: 13px;
    text-align: left;
    cursor: pointer;
    border-radius: var(--r);
  }

  .tp-option.active {
    background: var(--hover);
    color: var(--text-primary);
  }

  .tp-option-name {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .tp-state {
    padding: 16px 12px;
    font-size: 12px;
    color: var(--text-muted);
    text-align: center;
  }
</style>
