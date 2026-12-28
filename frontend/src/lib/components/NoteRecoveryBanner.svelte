<script lang="ts">
  import { RotateCcw } from '$lib/icons';
  import { t } from 'svelte-i18n';

  interface Props {
    show: boolean;
    /** Prompt mode (default): offer to restore a found draft. */
    restored?: boolean;
    onApply?: () => void;
    /** Restored mode only: revert the just-applied draft. */
    onUndo?: () => void;
    onDismiss: () => void;
  }

  const { show = $bindable(), restored = false, onApply, onUndo, onDismiss }: Props = $props();
</script>

{#if show}
  <div class="recovery-banner">
    <RotateCcw size={12} />
    {#if restored}
      <span>{$t('noteEditor.draftRestored')}</span>
      {#if onUndo}
        <button class="recovery-btn" onclick={onUndo}>{$t('noteEditor.undoRestore')}</button>
      {/if}
      <button class="recovery-btn secondary" onclick={onDismiss}>{$t('noteEditor.dismissNotice')}</button>
    {:else}
      <span>{$t('noteEditor.recoverPrompt')}</span>
      <button class="recovery-btn" onclick={onApply}>{$t('noteEditor.recover')}</button>
      <button class="recovery-btn secondary" onclick={onDismiss}>{$t('noteEditor.discard')}</button>
    {/if}
  </div>
{/if}

<style>
  /* ── Recovery Banner ── */
  .recovery-banner {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 14px;
    background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    border-bottom: 1px solid color-mix(in srgb, var(--warning) 30%, var(--border));
    font-size: 12px;
    color: var(--text-primary);
  }

  .recovery-btn {
    padding: 3px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r-sm, 4px);
    background: var(--elevated);
    color: var(--text-primary);
    font-size: 11px;
    cursor: pointer;
    transition: all 0.1s;
  }

  .recovery-btn:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }

  .recovery-btn.secondary {
    background: transparent;
    color: var(--text-muted);
  }

  .recovery-btn.secondary:hover {
    color: var(--error);
    border-color: var(--error);
  }
</style>
