<script lang="ts">
  // Statusbar toggle for the sticky quick-capture note (#2468): lives in the
  // right cluster next to the focus-mode trigger, mirrors the .mini-focus-btn
  // chrome, and surfaces a draft dot while unsent text is parked. Owns focus
  // return — every close path (toggle, minimize, Escape, hotkey) lands the
  // user back on this button.
  import { t } from 'svelte-i18n';
  import { NotebookPen } from '$lib/icons';
  import {
    stickyNoteDraft,
    stickyNoteOpen,
    toggleStickyNote,
  } from '$lib/stores/stickyNote';

  let btn: HTMLButtonElement | null = $state(null);

  const hasDraft = $derived($stickyNoteDraft.trim().length > 0);

  // Plain (non-reactive) flag: the effect only re-runs on open/btn changes —
  // mutating it inside must not retrigger.
  let prevOpen = $stickyNoteOpen;
  $effect(() => {
    const open = $stickyNoteOpen;
    const wasOpen = prevOpen;
    prevOpen = open;
    if (wasOpen && !open) btn?.focus();
  });
</script>

<button
  type="button"
  bind:this={btn}
  class={['sticky-note-btn', { open: $stickyNoteOpen }]}
  onclick={toggleStickyNote}
  aria-expanded={$stickyNoteOpen}
  aria-controls="sticky-note-panel"
  aria-label={$t('stickyNote.toggle')}
  title={$t('stickyNote.toggleTitle')}
>
  <NotebookPen size={14} />
  {#if hasDraft}
    <!-- Parked-draft dot: decorative — the toggle label already describes
         the control; sighted users get the affordance, screen readers are
         spared a redundant "dot" announcement. -->
    <span class="sticky-note-dot" aria-hidden="true"></span>
  {/if}
</button>

<style>
  /* Mirrors .mini-focus-btn (layout.css) — kept scoped so the control carries
     its own chrome without touching the shared statusbar stylesheet. */
  .sticky-note-btn {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-left: 6px;
    padding: 4px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--elevated);
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-normal);
  }
  .sticky-note-btn:hover {
    color: var(--accent);
    border-color: var(--accent);
    background: color-mix(in srgb, var(--accent) 5%, transparent);
  }
  .sticky-note-btn:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 1px;
  }
  .sticky-note-btn.open {
    color: var(--accent);
    border-color: var(--accent);
    background: color-mix(in srgb, var(--accent) 8%, transparent);
  }
  .sticky-note-dot {
    position: absolute;
    top: -3px;
    right: -3px;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--warning);
    border: 1px solid var(--bg);
  }
</style>
