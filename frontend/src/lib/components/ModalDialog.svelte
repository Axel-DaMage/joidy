<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { backdropIn, dialogIn } from '$lib/utils/motion';
  import { X } from '$lib/icons';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { t } from 'svelte-i18n';

  const {
    open = false,
    title = '',
    size = 'md',
    footerAlign = 'end',
    titleAlign = 'left',
    portal = false,
    bodyClass = '',
    onClose,
    children,
    footer,
  }: {
    open?: boolean;
    title?: string;
    size?: 'sm' | 'md' | 'lg';
    footerAlign?: 'start' | 'center' | 'end';
    titleAlign?: 'left' | 'center';
    portal?: boolean;
    /** Extra class on .modal-body — e.g. a flex-column body that lets a
     * child (icon grid) fill the available height and scroll internally. */
    bodyClass?: string;
    onClose?: () => void;
    children?: import('svelte').Snippet;
    footer?: import('svelte').Snippet;
  } = $props();

  const uid = $props.id();
  const titleId = `${uid}-modal-title`;

  // Optional document.body portal so modals opened inside an ancestor stacking
  // context (e.g. .app-header's z-index: var(--z-sticky) vs .graph-container)
  // paint above page content.
  function maybePortal(node: HTMLElement, enabled: boolean) {
    if (!enabled) return {};
    // Child actions (focusTrap) may have already focused an element inside the
    // dialog; moving `node` via appendChild blurs it in browsers, so restore it.
    const focused =
      document.activeElement instanceof HTMLElement && node.contains(document.activeElement)
        ? document.activeElement
        : null;
    document.body.appendChild(node);
    focused?.focus();
    return {
      destroy() {
        node.remove();
      },
    };
  }
</script>

{#if open}
  <div
    class="modal-overlay"
    role="presentation"
    {@attach fromAction(maybePortal, () => portal)}
    transition:backdropIn={{ duration: 150 }}
    onclick={(e) => e.target === e.currentTarget && onClose?.()}
  >
    <div
      class="modal modal-{size}"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      tabindex="-1"
      transition:dialogIn={{ duration: 200 }}
      {@attach fromAction(focusTrap, () => ({ onEscape: () => onClose?.() }))}
    >
      <div class="modal-header">
        <h3 id={titleId} class="modal-title" style:text-align={titleAlign}>{title}</h3>
        <button class="modal-close" onclick={() => onClose?.()} aria-label={$t('modalDialog.close')}>
          <X size={18} />
        </button>
      </div>
      <div class={['modal-body', bodyClass]}>
        {@render children?.()}
      </div>
      {#if footer}
        <div class={['modal-footer', { 'modal-footer-center': footerAlign === 'center', 'modal-footer-start': footerAlign === 'start' }]}>
          {@render footer()}
        </div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .modal-overlay {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.6);
    backdrop-filter: blur(2px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: var(--z-modal);
    padding: 20px;
  }

  .modal {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-xl);
    width: 100%;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.5);
  }

  .modal-sm {
    max-width: 400px;
  }
  .modal-md {
    max-width: 560px;
  }
  .modal-lg {
    max-width: 800px;
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 16px 20px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .modal-title {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .modal-close {
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    padding: 4px;
    border-radius: var(--r);
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .modal-close:hover {
    background: var(--hover);
    color: var(--text-primary);
  }

  .modal-body {
    padding: 20px;
    overflow-y: auto;
    flex: 1;
  }

  /* Opt-in body variant (bodyClass="customize-body"): flex column so a
     child — e.g. the lazy icon grid — fills the remaining height and
     scrolls internally instead of stretching the whole dialog. */
  :global(.modal-body.customize-body) {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  :global(.modal-body.customize-body .icon-picker) {
    flex: 1;
    min-height: 260px;
    height: auto;
  }

  .modal-footer {
    padding: 16px 20px;
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: 12px;
    flex-shrink: 0;
  }

  /* class:-directive classes are dynamic — Svelte prunes their selectors
     unless marked :global, so these must opt out of scoping. */
  .modal-footer:global(.modal-footer-center) {
    justify-content: center;
  }

  .modal-footer:global(.modal-footer-start) {
    justify-content: flex-start;
  }

  @media (max-width: 480px) {
    .modal-overlay {
      padding: var(--s2);
    }
    .modal {
      max-height: calc(100vh - 16px);
      border-radius: var(--r);
    }
    .modal-sm,
    .modal-md,
    .modal-lg {
      max-width: 100%;
    }
    .modal-header,
    .modal-body,
    .modal-footer {
      padding-left: var(--s3);
      padding-right: var(--s3);
    }
    .modal-title {
      font-size: 14px;
    }
  }
</style>
