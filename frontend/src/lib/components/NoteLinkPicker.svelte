<script module lang="ts">
  // Unique suffixes so multiple pickers never collide on listbox/option ids.
  let nlpInstanceCount = 0;
</script>

<script lang="ts">
  import type { Note } from '$lib/api';
  import { FilePlus2, Search, X } from '$lib/icons';
      import { _ } from 'svelte-i18n';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    notes = [],
    value = $bindable(null),
    id = undefined,
    placeholder = '',
    onCreateNote,
  }: {
    notes?: Note[];
    value?: number | null;
    id?: string;
    placeholder?: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCreateNote?: (title: string) => void | Note | Promise<void | Note>;
  } = $props();
  /* eslint-enable prefer-const */

  let query = $state('');
  let open = $state(false);
  let highlight = $state(0);
  let container: HTMLDivElement | undefined = $state();

  // Stable per-instance ids for the listbox/options (aria-controls /
  // aria-activedescendant). Falls back to a counter when `id` is not provided
  // so `aria-controls` never renders "nlp-list-undefined" (#1308).
  // eslint-disable-next-line no-useless-assignment -- the stored increment is read by the next component instance
  const uid = `nlp-${nlpInstanceCount++}`;
  const listId = $derived(`${id ?? uid}-list`);
  const activeOptionId = $derived.by(() => {
    if (!open) return undefined;
    if (canCreate && highlight >= results.length) return `${uid}-create`;
    if (results[highlight]) return `${uid}-opt-${highlight}`;
    return undefined;
  });

  const selected = $derived(notes.find((n) => n.id === value) ?? null);
  const q = $derived(query.trim().toLowerCase());

  // Ordered: exact title matches first, then the rest (recent notes first as
  // the API returns them newest-first).
  const results = $derived.by(() => {
    const pool = q ? notes.filter((n) => n.title.toLowerCase().includes(q)) : notes;
    return pool.slice(0, 8);
  });

  const hasExactMatch = $derived(!!q && notes.some((n) => n.title.trim().toLowerCase() === q));
  const canCreate = $derived(!!q && !hasExactMatch && !!onCreateNote);

  function pick(note: Note) {
    value = note.id;
    query = '';
    open = false;
  }

  function clear() {
    value = null;
    query = '';
  }

  function create() {
    if (!canCreate || !onCreateNote) return;
    onCreateNote(query.trim());
    query = '';
    open = false;
  }

  function handleKeydown(e: KeyboardEvent) {
    const max = results.length + (canCreate ? 1 : 0);
    if (e.key === 'Escape') {
      open = false;
      query = '';
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      open = true;
      highlight = (highlight + 1) % Math.max(max, 1);
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      highlight = (highlight - 1 + Math.max(max, 1)) % Math.max(max, 1);
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      if (canCreate && highlight >= results.length) {
        create();
      } else if (results[highlight]) {
        pick(results[highlight]);
      }
    }
  }

  function onWindowPointerDown(e: PointerEvent) {
    if (container && !container.contains(e.target as Node)) open = false;
  }
</script>

<svelte:window onpointerdown={onWindowPointerDown} />

{#if selected}
  <div class="nlp-selected">
    <span class="nlp-selected-title">{selected.title}</span>
    <button type="button" class="nlp-clear" onclick={clear} aria-label={$_('goalsPage.unlinkNote')}>
      <X size={14} />
    </button>
  </div>
{:else}
  <div class="nlp-picker" bind:this={container}>
    <div class="nlp-input-row">
      <Search size={14} />
      <input
        {id}
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-activedescendant={activeOptionId}
        aria-autocomplete="list"
        aria-label={$_('goalsPage.searchNote')}
        bind:value={query}
        {placeholder}
        onfocus={() => (open = true)}
        oninput={() => {
          open = true;
          highlight = 0;
        }}
        onkeydown={handleKeydown}
        autocomplete="off"
      />
    </div>
    {#if open}
      <div class="nlp-list" role="listbox" id={listId}>
        {#each results as note, i (note.id)}
          <button
            type="button"
            id="{uid}-opt-{i}"
            role="option"
            aria-selected={value === note.id}
            class="nlp-option"
            class:active={i === highlight}
            onpointerdown={() => pick(note)}
            onclick={() => pick(note)}
            onkeydown={(e) => {
              // pointerdown covers the mouse; Enter/Space activate the option
              // for keyboard users whose focus lands here via Tab (#1268).
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                pick(note);
              }
            }}
            onmouseenter={() => (highlight = i)}
          >
            {note.title}
          </button>
        {:else}
          <div class="nlp-empty">{$_('goalsPage.noNotesMatch')}</div>
        {/each}
        {#if canCreate}
          <button
            type="button"
            id="{uid}-create"
            role="option"
            aria-selected="false"
            class="nlp-option nlp-create"
            class:active={highlight >= results.length}
            onpointerdown={create}
            onclick={create}
            onkeydown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                create();
              }
            }}
            onmouseenter={() => (highlight = results.length)}
          >
            <FilePlus2 size={14} />
            {$_('goalsPage.createNote')} “{query.trim()}”
          </button>
        {/if}
      </div>
    {/if}
  </div>
{/if}

<style>
  .nlp-picker {
    position: relative;
  }
  .nlp-input-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
  }
  .nlp-input-row:focus-within {
    border-color: var(--xp);
  }
  .nlp-input-row input {
    flex: 1;
    min-width: 0;
    border: none;
    background: transparent;
    color: var(--text-primary);
    font-size: 14px;
    outline: none;
  }
  .nlp-input-row input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .nlp-list {
    position: absolute;
    top: calc(100% + 4px);
    left: 0;
    right: 0;
    z-index: var(--z-dropdown);
    max-height: 240px;
    overflow-y: auto;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.25);
  }
  .nlp-option {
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
    max-width: none;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .nlp-option.active {
    background: rgba(var(--primary-rgb, 224, 224, 224), 0.1);
    color: var(--primary);
  }
  .nlp-create {
    border-top: 1px solid var(--border);
  }
  .nlp-empty {
    padding: 8px 12px;
    font-size: 12px;
    color: var(--text-muted);
  }
  .nlp-selected {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    max-width: 100%;
    padding: 6px 10px;
    background: rgba(var(--primary-rgb, 224, 224, 224), 0.1);
    border: 1px solid var(--primary);
    border-radius: 999px;
    color: var(--primary);
  }
  .nlp-selected-title {
    font-size: 13px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .nlp-clear {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 2px;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: inherit;
    cursor: pointer;
    flex-shrink: 0;
  }
  .nlp-clear:hover {
    background: rgba(var(--primary-rgb, 224, 224, 224), 0.2);
  }
</style>
