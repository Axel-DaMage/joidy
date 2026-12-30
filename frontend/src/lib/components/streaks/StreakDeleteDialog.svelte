<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { dialogIn } from '$lib/utils/motion';
  import { X } from '$lib/icons';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { t } from 'svelte-i18n';

  // /streaks delete confirmation (#1271): bespoke themed modal — the dialog
  // picks up the streak's theme (sketch/glow/gradient/neon/lcd) so it can't
  // use the generic ConfirmDialog.

  interface Props {
    open: boolean;
    name: string;
    theme: string;
    onEscape: () => void;
    onCancel: () => void;
    onConfirm: () => void;
  }

  const { open, name, theme, onEscape, onCancel, onConfirm }: Props = $props();
</script>

{#if open}
  <div class="modal-backdrop" role="presentation">
    <div
      class={['delete-modal', { 'theme-sketch': theme === 'sketch', 'theme-glow': theme === 'glow', 'theme-gradient': theme === 'gradient', 'theme-neon': theme === 'neon', 'theme-lcd': theme === 'lcd' }]}
      role="dialog"
      aria-modal="true"
      aria-labelledby="streak-delete-title"
      tabindex="-1"
      {@attach fromAction(focusTrap, () => ({ onEscape }))}
      transition:dialogIn
    >
      <div class="delete-modal-content">
        <div class="delete-modal-icon">
          <X size={32} />
        </div>
        <h2 id="streak-delete-title" class="delete-modal-title">{$t('streaks.deleteStreak')}</h2>
        <p class="delete-modal-text">
          {$t('streaks.deleteConfirmPrefix')} <strong>{name}</strong>{$t(
            'streaks.deleteConfirmSuffix'
          )}
        </p>
        <p class="delete-modal-warning">{$t('streaks.deleteWarning')}</p>
      </div>
      <div class="delete-modal-buttons">
        <button class="btn-cancel" onclick={onCancel}>{$t('common.cancel')}</button>
        <button class="btn-danger" onclick={onConfirm}>{$t('common.delete')}</button>
      </div>
    </div>
  </div>
{/if}

<style>
  .modal-backdrop {
    position: fixed;
    inset: 0;
    z-index: var(--z-overlay);
    background: rgba(0, 0, 0, 0.75);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .delete-modal {
    width: 90%;
    max-width: 400px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r-xl);
    overflow: hidden;
    box-shadow: 0 20px 60px rgba(0, 0, 0, 0.3);
    display: flex;
    flex-direction: column;
  }

  .delete-modal-content {
    padding: 32px 24px 24px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    align-items: center;
    text-align: center;
  }

  .delete-modal-icon {
    color: var(--error);
    opacity: 0.8;
    display: flex;
  }

  .delete-modal-title {
    font-size: 18px;
    font-weight: 600;
    color: var(--text-primary);
    margin: 0;
  }

  .delete-modal-text {
    font-size: 14px;
    color: var(--text-secondary);
    margin: 0;
    line-height: 1.5;
  }

  .delete-modal-text strong {
    color: var(--text-primary);
    font-weight: 600;
  }

  .delete-modal-warning {
    font-size: 12px;
    color: var(--text-muted);
    margin: 0;
    line-height: 1.4;
    font-style: italic;
  }

  .delete-modal-buttons {
    display: flex;
    gap: 8px;
    padding: 16px 24px;
    border-top: 1px solid var(--border-light);
    background: var(--elevated);
  }

  .btn-cancel {
    flex: 1;
    padding: 10px 16px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r-lg-md);
    color: var(--text-secondary);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .btn-cancel:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .btn-danger {
    flex: 1;
    padding: 10px 16px;
    background: var(--error);
    border: none;
    border-radius: var(--r-lg-md);
    color: var(--surface);
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .btn-danger:hover {
    opacity: 0.9;
  }

  /* Sketch theme for delete modal */
  .delete-modal.theme-sketch {
    border: 1px dashed var(--text-muted);
  }
  .delete-modal.theme-sketch .btn-danger,
  .delete-modal.theme-sketch .btn-cancel {
    border: 1px dashed var(--text-muted);
    background: transparent;
    color: var(--text-primary);
  }
  .delete-modal.theme-sketch .btn-danger {
    border-color: var(--error);
    color: var(--error);
  }
  .delete-modal.theme-sketch .btn-danger:hover {
    background: color-mix(in srgb, var(--error) 10%, transparent);
  }
  .delete-modal.theme-sketch .btn-cancel:hover {
    background: color-mix(in srgb, var(--text-muted) 10%, transparent);
  }

  /* Glow, Gradient & Neon theme for delete modal */
  .delete-modal.theme-glow .btn-danger,
  .delete-modal.theme-glow .btn-cancel,
  .delete-modal.theme-gradient .btn-danger,
  .delete-modal.theme-gradient .btn-cancel,
  .delete-modal.theme-neon .btn-danger,
  .delete-modal.theme-neon .btn-cancel {
    border-color: transparent;
    background: transparent;
    color: var(--text-primary);
  }
  .delete-modal.theme-glow .btn-danger,
  .delete-modal.theme-gradient .btn-danger,
  .delete-modal.theme-neon .btn-danger {
    color: var(--error);
  }
  .delete-modal.theme-glow .btn-danger:hover,
  .delete-modal.theme-gradient .btn-danger:hover,
  .delete-modal.theme-neon .btn-danger:hover {
    border-color: transparent;
    background: color-mix(in srgb, var(--error) 10%, transparent);
  }
  .delete-modal.theme-glow .btn-cancel:hover,
  .delete-modal.theme-gradient .btn-cancel:hover,
  .delete-modal.theme-neon .btn-cancel:hover {
    border-color: transparent;
    background: color-mix(in srgb, var(--text-muted) 10%, transparent);
  }

  /* LCD theme for delete modal */
  .delete-modal.theme-lcd {
    background-color: var(--theme-ac);
    background-image:
      linear-gradient(rgba(0, 0, 0, 0.1) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0, 0, 0, 0.1) 1px, transparent 1px);
    background-size: 3px 3px;
    border: 1px solid color-mix(in srgb, var(--theme-ac) 70%, black);
    box-shadow: inset 0 0 10px rgba(0, 0, 0, 0.15);
  }
  .delete-modal.theme-lcd .delete-modal-icon,
  .delete-modal.theme-lcd .delete-modal-title,
  .delete-modal.theme-lcd .delete-modal-text,
  .delete-modal.theme-lcd .delete-modal-text strong,
  .delete-modal.theme-lcd .delete-modal-warning {
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
    text-shadow: none;
    opacity: 1;
  }
  .delete-modal.theme-lcd .delete-modal-icon {
    filter: grayscale(1) brightness(0) opacity(0.8);
  }
  .delete-modal.theme-lcd .delete-modal-buttons {
    background: transparent;
    border-top: 1px solid color-mix(in srgb, var(--theme-ac) 70%, black);
  }
  .delete-modal.theme-lcd .btn-danger,
  .delete-modal.theme-lcd .btn-cancel {
    border-color: color-mix(in srgb, var(--theme-ac) 70%, black);
    background: transparent;
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
  }
  .delete-modal.theme-lcd .btn-danger:hover {
    border-color: color-mix(in srgb, var(--theme-ac) 20%, black);
    background: color-mix(in srgb, black 30%, transparent);
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
  }
  .delete-modal.theme-lcd .btn-cancel:hover {
    border-color: color-mix(in srgb, var(--theme-ac) 20%, black);
    background: color-mix(in srgb, black 15%, transparent);
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
  }

  /* ── Responsive ── */

  @media (max-width: 768px) {
    .delete-modal {
      width: 95%;
    }
  }

  @media (max-width: 480px) {
    .delete-modal-content {
      padding: var(--s4) var(--s3) var(--s3);
    }
  }
</style>
