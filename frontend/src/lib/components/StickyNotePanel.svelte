<script lang="ts">
  // Sticky quick-capture note panel (#2468): a floating scratch pad anchored
  // above the statusbar bottom-right (same fixed positioning family as
  // .update-toast-stack). Mounted top-level from +layout so it stays usable
  // on narrow viewports where the statusbar itself is hidden. Saves go
  // through createNote() — offline queueing, dedup, XP float and toasts come
  // for free, exactly like QuickCaptureWidget.
  //
  // Since #2498 the closed state is not invisible: while a draft is parked a
  // "post-it" chip shows a live text preview in the same corner and expands
  // back on click. Save is save-and-keep — the pad retains its text until the
  // explicit footer clear action (ConfirmDialog) empties it.
  import { get } from 'svelte/store';
  import { t } from 'svelte-i18n';
  import { enter, MOTION_DURATION } from '$lib/utils/motion';
  import { ChevronDown, ChevronUp, NotebookPen, Send, Trash2 } from '$lib/icons';
  import { createNote } from '$lib/stores/notes';
  import { showNotification } from '$lib/stores/notifications';
  import { setupWizardOpen } from '$lib/stores/setupWizard';
  import {
    clearStickyNoteDraft,
    setStickyNoteDraft,
    setStickyNoteOpen,
    stickyNoteDraft,
    stickyNoteOpen,
    toggleStickyNote,
  } from '$lib/stores/stickyNote';
  import ConfirmDialog from './ConfirmDialog.svelte';

  let textareaEl: HTMLTextAreaElement | null = $state(null);
  let saving = $state(false);
  let clearConfirmOpen = $state(false);

  const hasText = $derived($stickyNoteDraft.trim().length > 0);

  // Post-it preview for the collapsed chip: trimmed draft capped at a char
  // budget; plain text (Svelte escapes it), no markdown render. The visual
  // 2-line truncation is CSS line-clamp on .sticky-note-chip-text.
  const CHIP_PREVIEW_MAX = 140;
  const chipPreview = $derived.by(() => {
    const text = $stickyNoteDraft.trim();
    return text.length > CHIP_PREVIEW_MAX
      ? `${text.slice(0, CHIP_PREVIEW_MAX).trimEnd()}…`
      : text;
  });

  // (Re)opening mounts the textarea: focus it and size it to a restored
  // draft. Runs only when open/textareaEl change — never mid-typing.
  $effect(() => {
    if ($stickyNoteOpen && textareaEl) {
      textareaEl.focus();
      autosize();
    }
  });

  // Auto-growing textarea: free height up to a cap, then scrolls.
  function autosize() {
    const el = textareaEl;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }

  function minimize() {
    // Focus return to the footer toggle is owned by StickyNoteButton —
    // it refocuses itself on the open→closed edge.
    setStickyNoteOpen(false);
  }

  // Same flow as QuickCaptureWidget.handleCapture (#1309, #1923): first line
  // becomes the title, keyboard submits anchor the XP float to the textarea.
  async function save(point?: { x: number; y: number }) {
    const trimmed = get(stickyNoteDraft).trim();
    if (!trimmed || saving) return;
    saving = true;
    const title = trimmed.split('\n')[0].slice(0, 60) || $t('stickyNote.defaultTitle');
    let x = point?.x;
    let y = point?.y;
    if (x === undefined || y === undefined) {
      const rect = textareaEl?.getBoundingClientRect();
      if (rect) {
        x = rect.left + rect.width / 2;
        y = rect.top;
      }
    }
    const xpAnchor = x !== undefined && y !== undefined ? { x, y } : undefined;
    const note = await createNote(title, trimmed, ['inbox'], null, xpAnchor);
    saving = false;
    if (note) {
      // Save-and-keep (#2498): the text becomes a real note but the pad
      // retains it — emptying is the explicit footer clear action below.
      textareaEl?.focus();
      showNotification($t('stickyNote.created'), 'success');
    } else {
      showNotification($t('stickyNote.error'), 'error');
    }
  }

  // Deliberate clear: gated behind ConfirmDialog so the parked draft can't
  // be lost to a stray click.
  function confirmClear() {
    clearStickyNoteDraft();
    autosize();
    textareaEl?.focus();
  }

  // Panel-scoped keys: Escape minimizes, Cmd/Ctrl+Enter saves. stopPropagation
  // keeps the window-level handler from double-acting (input blur /
  // `joidy:escape` broadcast to unrelated overlays).
  function handlePanelKeydown(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      // While the clear-confirmation dialog is open, Escape belongs to it.
      if (clearConfirmOpen) return;
      e.preventDefault();
      e.stopPropagation();
      minimize();
    } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      void save();
    }
  }

  // Global toggle: Cmd/Ctrl+Shift+N. Free in-app — the only existing global
  // modified shortcut is Cmd/Ctrl+K (command palette). Some browsers reserve
  // it (Chrome incognito, Firefox undo-close-window); in those the footer
  // button remains the guaranteed affordance. Inert while the setup wizard
  // or the clear-confirmation dialog owns the screen, mirroring the
  // Cmd/Ctrl+K guard; the ritual takeover unmounts this component entirely.
  function handleGlobalKeydown(e: KeyboardEvent) {
    if (get(setupWizardOpen) || clearConfirmOpen) return;
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'n' || e.key === 'N')) {
      e.preventDefault();
      toggleStickyNote();
    }
  }
</script>

<svelte:window onkeydown={handleGlobalKeydown} />

{#if $stickyNoteOpen}
  <div
    id="sticky-note-panel"
    class="sticky-note-panel"
    role="dialog"
    tabindex={-1}
    aria-label={$t('stickyNote.toggle')}
    transition:enter={{ y: 6, duration: MOTION_DURATION.fade }}
    onkeydown={handlePanelKeydown}
  >
    <div class="sticky-note-head">
      <span class="sticky-note-title">
        <NotebookPen size={12} />
        {$t('stickyNote.toggle')}
      </span>
      <button
        type="button"
        class="sticky-note-min"
        onclick={minimize}
        aria-label={$t('stickyNote.minimize')}
        title={$t('stickyNote.minimize')}
      >
        <ChevronDown size={13} />
      </button>
    </div>
    <textarea
      bind:this={textareaEl}
      value={$stickyNoteDraft}
      oninput={(e) => {
        setStickyNoteDraft(e.currentTarget.value);
        autosize();
      }}
      placeholder={$t('stickyNote.placeholder')}
      aria-label={$t('stickyNote.placeholder')}
      rows="3"
    ></textarea>
    <div class="sticky-note-foot">
      <button
        type="button"
        class="sticky-note-clear"
        onclick={() => (clearConfirmOpen = true)}
        disabled={!hasText}
        aria-label={$t('stickyNote.clear')}
        title={$t('stickyNote.clear')}
      >
        <Trash2 size={13} />
      </button>
      <span class="sticky-note-hint">{$t('stickyNote.hint')}</span>
      <button
        type="button"
        class="sticky-note-save"
        onclick={(e) => void save({ x: e.clientX, y: e.clientY })}
        disabled={saving || !hasText}
        aria-label={$t('common.save')}
      >
        {#if saving}
          <span class="sticky-note-spinner"></span>
        {:else}
          <Send size={13} />
        {/if}
        <span>{saving ? $t('common.saving') : $t('common.save')}</span>
      </button>
    </div>
  </div>
{:else if hasText}
  <!-- Collapsed "post-it" chip (#2498): the minimized pad stays on screen as
       a live draft preview; click re-expands the panel. Survives SPA
       navigation because this component is mounted in +layout. -->
  <button
    type="button"
    class="sticky-note-chip"
    onclick={() => setStickyNoteOpen(true)}
    aria-expanded={$stickyNoteOpen}
    aria-controls="sticky-note-panel"
    aria-label={$t('stickyNote.expandPreview', { values: { preview: chipPreview } })}
    title={$t('stickyNote.expand')}
    transition:enter={{ y: 6, duration: MOTION_DURATION.fade }}
  >
    <span class="sticky-note-chip-ico"><NotebookPen size={12} /></span>
    <span class="sticky-note-chip-text">{chipPreview}</span>
    <span class="sticky-note-chip-ico"><ChevronUp size={12} /></span>
  </button>
{/if}

<ConfirmDialog
  open={clearConfirmOpen}
  title={$t('stickyNote.clearConfirmTitle')}
  message={$t('stickyNote.clearConfirmMessage')}
  confirmLabel={$t('stickyNote.clear')}
  danger
  portal
  onConfirm={confirmClear}
  onClose={() => (clearConfirmOpen = false)}
/>

<style>
  /* Anchored above the statusbar, bottom-right — the fixed-overlay family of
     .update-toast-stack (layout.css). */
  .sticky-note-panel {
    position: fixed;
    right: var(--s4);
    bottom: calc(var(--statusbar-h) + var(--s3));
    z-index: var(--z-dropdown);
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    width: 300px;
    max-width: calc(100vw - var(--s6));
    padding: var(--s3);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }
  /* ≤768px the statusbar is hidden and the nav rail becomes the bottom bar —
     lift the panel above it and let it span the width (like .update-toast-stack).
     The collapsed chip degrades to a bottom strip in the same place. */
  @media (max-width: 768px) {
    .sticky-note-panel {
      left: var(--s3);
      right: var(--s3);
      width: auto;
      max-width: none;
      bottom: calc(60px + var(--s3) + env(safe-area-inset-bottom, 0px));
    }
    .sticky-note-chip {
      left: var(--s3);
      right: var(--s3);
      max-width: none;
      bottom: calc(60px + var(--s3) + env(safe-area-inset-bottom, 0px));
    }
  }
  /* Landscape phones keep the left rail — the panel can sit flush at the corner. */
  @media (max-height: 500px) and (orientation: landscape) {
    .sticky-note-panel,
    .sticky-note-chip {
      bottom: var(--s3);
    }
  }

  /* Collapsed "post-it" chip (#2498): same corner/elevation as the panel —
     a compact button with the live draft preview. */
  .sticky-note-chip {
    position: fixed;
    right: var(--s4);
    bottom: calc(var(--statusbar-h) + var(--s3));
    z-index: var(--z-dropdown);
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    width: 240px;
    max-width: calc(100vw - var(--s6));
    padding: var(--s2) var(--s3);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.3);
    color: var(--text-muted);
    font-family: inherit;
    font-size: 12px;
    text-align: left;
    cursor: pointer;
    transition:
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .sticky-note-chip:hover {
    color: var(--text-primary);
    border-color: var(--accent);
  }
  .sticky-note-chip:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 1px;
  }
  .sticky-note-chip-ico {
    display: flex;
    flex: none;
    color: var(--accent);
  }
  .sticky-note-chip-text {
    flex: 1;
    min-width: 0;
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
    white-space: pre-line;
    word-break: break-word;
    line-height: 1.35;
  }

  .sticky-note-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
  }
  .sticky-note-title {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }
  .sticky-note-min {
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 2px;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .sticky-note-min:hover {
    color: var(--text-primary);
    background: var(--surface-hover);
  }
  .sticky-note-min:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 1px;
  }

  textarea {
    width: 100%;
    min-height: 56px;
    max-height: 180px;
    resize: none;
    overflow-y: auto;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 8px 10px;
    font-size: 13px;
    font-family: inherit;
    color: var(--text-primary);
    line-height: 1.4;
  }
  textarea:focus {
    outline: none;
    border-color: var(--accent);
  }
  textarea:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  textarea::placeholder {
    color: var(--text-muted);
  }

  .sticky-note-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
  }
  /* Explicit draft clear (#2498) — trash mirrors the .sticky-note-min ghost
     chrome; save keeps the text, so this is the only way to empty the pad. */
  .sticky-note-clear {
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .sticky-note-clear:hover:not(:disabled) {
    color: var(--error);
    background: var(--surface-hover);
  }
  .sticky-note-clear:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .sticky-note-clear:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 1px;
  }
  .sticky-note-hint {
    font-size: 10px;
    color: var(--text-muted);
    opacity: 0.8;
    /* Absorb the free space so [clear + hint] stay grouped on the left. */
    margin-right: auto;
  }
  .sticky-note-save {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 6px 14px;
    border: none;
    border-radius: var(--r);
    background: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: opacity var(--t-fast);
  }
  .sticky-note-save:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .sticky-note-save:not(:disabled):hover {
    opacity: 0.85;
  }
  .sticky-note-save:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 1px;
  }

  .sticky-note-spinner {
    width: 12px;
    height: 12px;
    border: 2px solid rgba(255, 255, 255, 0.3);
    border-top-color: white;
    border-radius: 50%;
    animation: sn-spin 0.6s linear infinite;
  }
  @keyframes sn-spin {
    to {
      transform: rotate(360deg);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .sticky-note-spinner {
      animation-duration: 1.5s;
    }
  }
</style>
