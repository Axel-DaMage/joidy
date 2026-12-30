<script lang="ts">
  import { _ } from 'svelte-i18n';
  import { createNote } from '$lib/stores/notes';
  import { api } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { Send, Inbox } from '$lib/icons';

  // `compact` renders the single-row bar used by /today's demoted capture
  // (#2519): textarea + inline icon-only actions.
  const { compact = false }: { compact?: boolean } = $props();

  let text = $state('');
  let submitting = $state(false);
  let submittingInbox = $state(false);
  let textareaEl: HTMLTextAreaElement | null = $state(null);

  async function handleCapture(point?: { x: number; y: number }) {
    const trimmed = text.trim();
    if (!trimmed || submitting) return;
    submitting = true;
    const title = trimmed.split('\n')[0].slice(0, 60) || $_('quickCapture.defaultTitle');
    // For keyboard submits there is no pointer position — anchor the XP
    // float to the textarea that triggered the action (#1309). The amount
    // itself comes from the server response via applyGamificationResult:
    // hardcoding it here showed a wrong, duplicate float now that the XP
    // economy decays repeated events within the day (#1923).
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
    submitting = false;
    if (note) {
      text = '';
      showNotification($_('quickCapture.created'), 'success');
    } else {
      showNotification($_('quickCapture.error'), 'error');
    }
  }

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      handleCapture();
    }
  }

  // Capture straight into the goals Inbox (#1200): title-only ONEOFF goal,
  // triaged later from the inbox tab.
  async function handleInboxCapture() {
    const trimmed = text.trim();
    if (!trimmed || submittingInbox || submitting) return;
    submittingInbox = true;
    try {
      const title = trimmed.split('\n')[0].slice(0, 60) || $_('quickCapture.defaultTitle');
      await api.goals.create({
        title,
        description: trimmed,
        temporality: 'ONEOFF',
        context: 'ANY',
        state: 'INBOX',
      });
      text = '';
      showNotification($_('quickCapture.inboxCreated'), 'success', '/goals?tab=inbox');
    } catch (e) {
      logger.error('Failed to capture inbox goal:', e);
      showNotification($_('quickCapture.inboxError'), 'error');
    } finally {
      submittingInbox = false;
    }
  }
</script>

<div class={['quick-capture', { compact }]}>
  <textarea
    bind:value={text}
    bind:this={textareaEl}
    placeholder={$_('quickCapture.placeholder')}
    onkeydown={handleKeydown}
    rows="2"
    aria-label={$_('quickCapture.placeholder')}
  ></textarea>
  <div class="qc-actions">
    <button
      class="qc-btn qc-inbox-btn"
      onclick={handleInboxCapture}
      disabled={submitting || submittingInbox || !text.trim()}
      aria-label={$_('quickCapture.toInbox')}
      title={$_('quickCapture.toInbox')}
    >
      {#if submittingInbox}
        <span class="qc-spinner"></span>
      {:else}
        <Inbox size={14} />
      {/if}
      <span>{$_('quickCapture.toInbox')}</span>
    </button>
    <button
      class="qc-btn"
      onclick={(e) => handleCapture({ x: e.clientX, y: e.clientY })}
      disabled={submitting || submittingInbox || !text.trim()}
      aria-label={$_('common.save')}
    >
      {#if submitting}
        <span class="qc-spinner"></span>
      {:else}
        <Send size={14} />
      {/if}
      <span>{submitting ? $_('common.saving') : $_('common.save')}</span>
    </button>
  </div>
</div>

<style>
  .quick-capture {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px;
  }

  textarea {
    width: 100%;
    min-height: 44px;
    max-height: 120px;
    resize: vertical;
    background: var(--surface, rgba(255, 255, 255, 0.05));
    border: 1px solid var(--border, rgba(255, 255, 255, 0.1));
    border-radius: var(--r);
    padding: 8px 10px;
    font-size: 13px;
    font-family: inherit;
    color: var(--text-primary, inherit);
    line-height: 1.4;
  }

  textarea:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  textarea:focus {
    outline: none;
    border-color: var(--accent, #e0e0e0);
  }

  textarea::placeholder {
    color: var(--text-muted, rgba(255, 255, 255, 0.4));
  }

  .qc-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 6px 14px;
    border: none;
    border-radius: var(--r);
    background: var(--accent, #e0e0e0);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: opacity var(--t-fast);
    align-self: flex-end;
  }

  .qc-actions {
    display: flex;
    gap: 6px;
    justify-content: flex-end;
  }

  .qc-inbox-btn {
    background: var(--surface, rgba(255, 255, 255, 0.05));
    border: 1px solid var(--border, rgba(255, 255, 255, 0.1));
    color: var(--text-muted, rgba(255, 255, 255, 0.6));
  }

  .qc-inbox-btn:not(:disabled):hover {
    color: var(--text-primary, inherit);
    border-color: var(--accent, #e0e0e0);
  }

  .qc-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .qc-btn:not(:disabled):hover {
    opacity: 0.85;
  }

  .qc-spinner {
    width: 12px;
    height: 12px;
    border: 2px solid rgba(255, 255, 255, 0.3);
    border-top-color: white;
    border-radius: 50%;
    animation: qc-spin 0.6s linear infinite;
  }

  @keyframes qc-spin {
    to {
      transform: rotate(360deg);
    }
  }

  /* Compact single-row bar (#2519): textarea + inline icon-only actions for
     /today's demoted capture state. */
  .quick-capture.compact {
    flex-direction: row;
    align-items: center;
    gap: 6px;
    padding: 0;
  }
  .quick-capture.compact textarea {
    flex: 1;
    min-width: 0;
    min-height: 40px;
    max-height: 40px;
    resize: none;
  }
  .quick-capture.compact .qc-actions {
    flex-shrink: 0;
  }
  .quick-capture.compact .qc-btn {
    padding: 6px 10px;
  }
  .quick-capture.compact .qc-btn > span {
    display: none;
  }
</style>
