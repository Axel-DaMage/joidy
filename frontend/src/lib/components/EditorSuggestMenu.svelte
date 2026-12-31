<script module lang="ts">
  // Unique suffixes so multiple editors never collide on listbox/option ids.
  let esmInstanceCount = 0;

  /**
   * Reserve a fresh id prefix for a suggest menu. Hosts call this once per
   * owning control (textarea / contenteditable) and pass it back as `uid` so
   * their aria-controls / aria-activedescendant attributes can point at the
   * rendered list/option ids (#2557).
   */
  export function nextSuggestMenuId(): string {
    return `esm-${esmInstanceCount++}`;
  }
</script>

<script lang="ts">
  import { FilePlus } from '$lib/icons';
  import type { SuggestMenuItem } from '$lib/utils/editorSuggest';

  // Floating suggestion list anchored under the editor caret (#2557): shared
  // by the raw textarea (`[[` and `/` triggers in NoteEditorContent) and the
  // TipTap surface (same triggers in WysiwygEditor). Viewport-fixed so it
  // escapes `overflow: hidden` editor containers; `flip` mirrors it above the
  // caret near the viewport bottom.
  const {
    items,
    activeIndex,
    x,
    y,
    flip = false,
    ariaLabel,
    emptyLabel,
    onSelect,
    onHoverIndex,
    // Hosts pass a prefix reserved via nextSuggestMenuId() so their
    // aria-controls / aria-activedescendant wiring references real ids; the
    // default keeps standalone use working.
    uid = nextSuggestMenuId(),
  }: {
    items: SuggestMenuItem[];
    activeIndex: number;
    x: number;
    y: number;
    flip?: boolean;
    ariaLabel: string;
    emptyLabel: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect?: (item: SuggestMenuItem) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onHoverIndex?: (index: number) => void;
    uid?: string;
  } = $props();

  const listId = $derived(`${uid}-list`);

  let listEl = $state<HTMLElement | undefined>();

  // Keep the highlighted row visible while ArrowUp/Down cycles long lists.
  $effect(() => {
    const i = activeIndex;
    if (!listEl || i < 0) return;
    const el = listEl.querySelector(`[data-esm-index="${i}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  });
</script>

<div
  class={['esm-menu', { flip }]}
  style="left: {Math.round(x)}px; top: {Math.round(y)}px;"
  role="presentation"
>
  <ul class="esm-list" role="listbox" id={listId} aria-label={ariaLabel} bind:this={listEl}>
    {#if items.length === 0}
      <li class="esm-empty" role="presentation">{emptyLabel}</li>
    {:else}
      {#each items as item, i (item.id)}
        <li role="presentation">
          <button
            type="button"
            id="{uid}-opt-{i}"
            data-esm-index={i}
            role="option"
            aria-selected={i === activeIndex}
            class={['esm-option', { active: i === activeIndex, create: item.action }]}
            onpointerdown={(e) => {
              // pointerdown + preventDefault: fires before blur so the
              // editor keeps focus — click would arrive after the menu
              // already closed on textarea blur.
              e.preventDefault();
              onSelect?.(item);
            }}
            onmouseenter={() => onHoverIndex?.(i)}
          >
            {#if item.icon}
              <item.icon size={14} />
            {:else if item.action}
              <FilePlus size={14} />
            {/if}
            <span class="esm-label">{item.label}</span>
            {#if item.hint}
              <span class="esm-hint">{item.hint}</span>
            {/if}
          </button>
        </li>
      {/each}
    {/if}
  </ul>
</div>

<style>
  .esm-menu {
    position: fixed;
    z-index: var(--z-tooltip);
    min-width: 180px;
    max-width: 320px;
    /* Panel Border Standard: boxed internal panel on --surface. */
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
  }

  .esm-menu.flip {
    transform: translateY(calc(-100% - 4px));
  }

  .esm-list {
    list-style: none;
    margin: 0;
    padding: 4px;
    max-height: 240px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
  }

  .esm-option {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 6px 10px;
    border: none;
    background: transparent;
    color: var(--text-secondary);
    font-size: 13px;
    text-align: left;
    cursor: pointer;
    border-radius: var(--r);
    min-height: 28px;
  }

  .esm-option.active {
    background: var(--hover);
    color: var(--text-primary);
  }

  .esm-option.create {
    color: var(--xp);
  }

  .esm-label {
    flex: 1;
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .esm-hint {
    flex-shrink: 0;
    font-size: 10px;
    color: var(--text-muted);
    max-width: 40%;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .esm-empty {
    padding: 8px 12px;
    font-size: 12px;
    color: var(--text-muted);
    text-align: center;
  }
</style>
