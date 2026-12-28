<script lang="ts">
  /**
   * Docked compose window (#2090) — Gmail-style bottom-right card, minimizable
   * and dismissible. Narrow screens fall back to GmailComposeDialog instead.
   */
  import GmailComposeForm from './GmailComposeForm.svelte';
  import type { GmailSendInput } from '$lib/api';
  import { dialogIn } from '$lib/utils/motion';
  import { t } from 'svelte-i18n';
  import { Minus, X } from '$lib/icons';

  interface Props {
    open: boolean;
    /** Reply prefill — applied once when the dock opens. */
    prefill?: { to?: string; cc?: string; subject?: string; body?: string } | null;
    sending?: boolean;
    onClose: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSend: (payload: GmailSendInput) => void;
  }

  const { open = false, prefill = null, sending = false, onClose, onSend }: Props = $props();

  let minimized = $state(false);

  // Re-expand and reset the minimized state on each open.
  let wasOpen = false;
  $effect(() => {
    if (open && !wasOpen) minimized = false;
    wasOpen = open;
  });
</script>

{#if open}
  <section
    class="compose-dock"
    class:minimized
    aria-label={$t('gmail.compose')}
    transition:dialogIn={{ duration: 180 }}
  >
    <header class="dock-head">
      <button
        class="dock-title"
        onclick={() => (minimized = !minimized)}
        aria-expanded={!minimized}
        title={minimized ? $t('gmail.expand') : $t('gmail.minimize')}
      >
        {prefill?.subject ? prefill.subject : $t('gmail.newMessage')}
      </button>
      <div class="dock-ops">
        <button
          class="dock-btn"
          onclick={() => (minimized = !minimized)}
          aria-label={minimized ? $t('gmail.expand') : $t('gmail.minimize')}
        >
          <Minus size={14} />
        </button>
        <button class="dock-btn" onclick={onClose} aria-label={$t('modalDialog.close')}>
          <X size={14} />
        </button>
      </div>
    </header>
    {#if !minimized}
      <div class="dock-body">
        <GmailComposeForm {open} {prefill} {sending} {onClose} {onSend} compact />
      </div>
    {/if}
  </section>
{/if}

<style>
  .compose-dock {
    position: fixed;
    right: var(--s4);
    bottom: var(--statusbar-h);
    width: min(420px, calc(100vw - 2 * var(--s3)));
    display: flex;
    flex-direction: column;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-bottom: none;
    border-radius: var(--r) var(--r) 0 0;
    z-index: var(--z-sticky);
    max-height: min(70vh, 640px);
    box-shadow: 0 -4px 24px rgba(0, 0, 0, 0.25);
  }

  .dock-head {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .compose-dock.minimized .dock-head {
    border-bottom: none;
  }

  .dock-title {
    flex: 1;
    min-width: 0;
    background: transparent;
    border: none;
    text-align: left;
    font-size: 12px;
    font-weight: 700;
    color: var(--text-primary);
    cursor: pointer;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 2px 0;
  }

  .dock-ops {
    display: flex;
    gap: 2px;
    flex-shrink: 0;
  }

  .dock-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    background: transparent;
    border: none;
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
  }

  .dock-btn:hover {
    color: var(--text-primary);
    background: color-mix(in srgb, var(--text-primary) 8%, transparent);
  }

  .dock-body {
    padding: 10px 12px 12px;
    overflow-y: auto;
    min-height: 0;
  }
</style>
