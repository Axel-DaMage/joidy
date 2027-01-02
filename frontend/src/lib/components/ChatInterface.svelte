<script lang="ts">
  import { onMount, onDestroy, tick } from 'svelte';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { Send, Sparkles, Trash2, LoaderCircle, RotateCcw, Brain, Wrench, Check, Smartphone } from '$lib/icons';
          import { Marked } from 'marked';
  import DOMPurify from 'dompurify';
  import { authorizeUploadUrls } from '$lib/utils/markdown';
  import {
    messages,
    isLoading,
    isStreaming,
    suggestions,
    chatError,
    sendMessage,
    retryLast,
    clearChat,
    abortChatStream,
    loadHistory,
    agentMode,
    type ChatMessage,
  } from '$lib/stores/chat';
  import { api } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import AgentActionCard from './AgentActionCard.svelte';
  import type { AiStatusView } from '$lib/utils/aiStatus';

  /** AI reachability from the page-level status pill (#1460) — the mobile
   * setup chip deep-links to Settings when the agent can't run (#2742). */
  const { aiStatus }: { aiStatus?: AiStatusView } = $props();

  // Restore the persisted conversation from the backend (#1131).
  onMount(() => {
    loadHistory();
  });

  // Navigating away cancels the in-flight stream — otherwise tokens keep
  // streaming into the store and sessionStorage writes continue (#2149).
  onDestroy(() => {
    abortChatStream();
  });

  // Instance-scoped parser — `marked.use()` on the global singleton would
  // leak this config into every other marked caller (#1317).
  const mdParser = new Marked({ gfm: true, breaks: true });

  let input = $state('');
  let scrollContainer: HTMLDivElement | null = $state(null);
  let confirmClearOpen = $state(false);
  let wasLoading = false;
  let liveAnnouncement = $state('');

  const defaultSuggestions = $derived([
    $t('chat.suggestions.learn'),
    $t('chat.suggestions.goal'),
    $t('chat.suggestions.organize'),
    $t('chat.suggestions.progress'),
  ]);

  const isEmpty = $derived($messages.length === 0);
  const activeSuggestions = $derived(isEmpty ? defaultSuggestions : $suggestions);

  // Mobile-setup chip (#2742, epic #2733): seeds the guided pairing flow when
  // the agent can run; otherwise deep-links to the manual Settings → Mobile
  // app section — graceful degradation, never a dead end.
  const mobileChipLabel = $derived($t('chat.suggestions.mobileSetup'));
  const agentUsable = $derived(
    $agentMode && aiStatus !== 'disabled' && aiStatus !== 'unavailable'
  );

  async function handleMobileSetup() {
    if ($isLoading) return;
    input = '';
    if (!agentUsable) {
      // eslint-disable-next-line svelte/no-navigation-without-resolve -- hash deep-link; resolve() cannot express fragments
      void goto(`${resolve('/settings')}#mobile`);
      return;
    }
    await sendMessage(mobileChipLabel);
  }

  async function scrollToBottom() {
    await tick();
    if (!scrollContainer) return;
    // Only auto-scroll when the user is already near the bottom — otherwise
    // every appended message yanks the view away from what they were
    // reading (#1309).
    const distanceFromBottom =
      scrollContainer.scrollHeight - scrollContainer.scrollTop - scrollContainer.clientHeight;
    if (distanceFromBottom < 120) {
      scrollContainer.scrollTop = scrollContainer.scrollHeight;
    }
  }

  $effect(() => {
    void $messages.length;
    void $isLoading;
    scrollToBottom();
  });

  // Scope screen-reader announcements to turn boundaries (thinking + response
  // ready) outside .chat-messages, which carries aria-busy while loading (#2056).
  $effect(() => {
    const loading = $isLoading;
    const msgs = $messages;
    const err = $chatError;
    if (loading) {
      if (!wasLoading) {
        wasLoading = true;
        liveAnnouncement = $t('chat.thinking');
      }
    } else if (wasLoading) {
      wasLoading = false;
      const last = msgs[msgs.length - 1];
      if (!err && last?.role === 'assistant' && last.content.trim()) {
        liveAnnouncement = $t('chat.responseReady');
      } else {
        liveAnnouncement = '';
      }
    }
  });

  function renderMarkdown(md: string): string {
    if (!md.trim()) return '';
    return authorizeUploadUrls(DOMPurify.sanitize(String(mdParser.parse(md))));
  }

  async function handleSend() {
    const text = input.trim();
    if (!text || $isLoading) return;
    input = '';
    await sendMessage(text);
  }

  async function handleSuggestion(text: string) {
    if ($isLoading) return;
    input = '';
    await sendMessage(text);
  }

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  }

  // One-click approval for a whole agent turn (#2552): resolves every still-
  // pending action in the message, then patches the store so the cards show
  // the outcome without a reload.
  let approvingAll = $state(false);

  async function approveAll(msg: ChatMessage) {
    const pending = (msg.pendingActions ?? []).filter((a) => a.status === 'pending');
    if (!pending.length || approvingAll) return;
    approvingAll = true;
    try {
      const res = await api.agentTools.confirm(pending.map((a) => a.id));
      const byId = new Map(res.results.map((r) => [r.id, r]));
      messages.update((list) =>
        list.map((m) =>
          m === msg
            ? {
                ...m,
                pendingActions: m.pendingActions?.map((a) => {
                  const r = byId.get(a.id);
                  if (!r) return a;
                  // Batch contract reports `already_resolved`/`error` too —
                  // normalize to a card status.
                  const resolved =
                    r.status === 'already_resolved'
                      ? ((r as { resolved_as?: string }).resolved_as ?? a.status)
                      : r.status === 'error'
                        ? 'failed'
                        : r.status;
                  return {
                    ...a,
                    status: resolved as typeof a.status,
                    error: r.error ?? a.error,
                    // Keep the execution payload — the QR card renders when
                    // it carries a joidy-pair:// pair_url (#2742).
                    result: r.result ?? a.result,
                  };
                }),
              }
            : m
        )
      );
    } catch (err) {
      logger.warn('Batch approve failed:', err);
      showNotification($t('chat.agent.actionFailed'), 'error');
    } finally {
      approvingAll = false;
    }
  }
</script>

<div class="chat">
  <div class="chat-header">
    <div class="chat-title">
      <Sparkles size={18} />
      <span>{$t('chat.assistantName')}</span>
    </div>
    <button
      class={['agent-toggle', { active: $agentMode }]}
      onclick={() => agentMode.update((v) => !v)}
      title={$t('chat.agentMode')}
      aria-pressed={$agentMode}
      aria-label={$t('chat.agentMode')}
    >
      <Brain size={15} />
    </button>
    {#if !isEmpty}
      <button
        class="clear-btn"
        onclick={() => (confirmClearOpen = true)}
        title={$t('chat.clearConversation')}
        aria-label={$t('chat.clearConversation')}
      >
        <Trash2 size={15} />
      </button>
    {/if}
  </div>

  <div
    class="chat-messages"
    bind:this={scrollContainer}
    role="region"
    aria-label={$t('chat.conversation')}
    aria-busy={$isLoading}
  >
    {#if isEmpty}
      <div class="empty-state">
        <div class="empty-icon"><Sparkles size={28} /></div>
        <h3>{$t('chat.welcomeTitle')}</h3>
        <p class="empty-hint">
          {$t('chat.emptyHint')}
        </p>
        <div class="suggestions">
          {#each defaultSuggestions as s (s)}
            <button
              class="suggestion-chip"
              onclick={() => handleSuggestion(s)}
              disabled={$isLoading}
            >
              {s}
            </button>
          {/each}
          <button
            class="suggestion-chip mobile-chip"
            onclick={handleMobileSetup}
            disabled={$isLoading}
          >
            <Smartphone size={14} /> {mobileChipLabel}
          </button>
        </div>
      </div>
    {:else}
      {#each $messages as msg, i (`${msg.timestamp}-${msg.role}-${i}`)}
        <div class="msg {msg.role}">
          <div class="bubble">
            <!-- Role prefix for screen readers — bubbles are visually
                 distinguished by position/color only (#1309) -->
            <span class="visually-hidden">
              {msg.role === 'user' ? $t('chat.you') : $t('chat.assistantName')}:
            </span>
            {#if msg.role === 'assistant'}
              <!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized upstream (DOMPurify/escapeHtml) -->
              <div class="markdown">{@html renderMarkdown(msg.content)}</div>
              {#if msg.sources?.length}
                <div class="sources">
                  {$t('chat.sourcesLabel')}: {msg.sources.join(', ')}
                </div>
              {/if}
              {#if msg.toolCalls?.length}
                <!-- Agent audit trail (#2552): name + outcome per call, digests
                     only — raw args never cross the wire. -->
                <div class="tool-calls">
                  {#each msg.toolCalls as tc, i (`${tc.iteration}-${i}`)}
                    <span
                      class="tool-chip"
                      data-status={tc.status}
                      title={`${tc.tool} · ${tc.args_digest} · ${tc.duration_ms}ms`}
                    >
                      <Wrench size={11} />
                      {tc.tool}
                    </span>
                  {/each}
                </div>
              {/if}
              {#if msg.pendingActions?.length}
                <div class="pending-actions">
                  {#each msg.pendingActions as action (action.id)}
                    <AgentActionCard {action} />
                  {/each}
                  {#if msg.pendingActions.filter((a) => a.status === 'pending').length > 1}
                    <button
                      class="approve-all"
                      type="button"
                      disabled={approvingAll}
                      onclick={() => approveAll(msg)}
                    >
                      <Check size={13} />
                      {$t('chat.agent.approveAll')}
                    </button>
                  {/if}
                </div>
              {/if}
            {:else}
              <p>{msg.content}</p>
            {/if}
          </div>
        </div>
      {/each}

      {#if $chatError}
        <div class="msg assistant" role="alert">
          <div class="bubble error-bubble">
            <span>{$t('chat.errorSend')}</span>
            <button class="retry-btn" onclick={retryLast} disabled={$isLoading}>
              <RotateCcw size={13} />
              {$t('chat.retry')}
            </button>
          </div>
        </div>
      {/if}

      {#if $isLoading && !$isStreaming}
        <div class="msg assistant">
          <div class="bubble loading-bubble">
            <LoaderCircle size={16} class="spin" aria-hidden="true" />
            <span>{$t('chat.thinking')}</span>
          </div>
        </div>
      {/if}

      {#if activeSuggestions.length && !$isLoading}
        <div class="followup-suggestions">
          {#each activeSuggestions as s, i (i)}
            <button class="suggestion-chip small" onclick={() => handleSuggestion(s)}>
              {s}
            </button>
          {/each}
          <button class="suggestion-chip small mobile-chip" onclick={handleMobileSetup}>
            <Smartphone size={12} /> {mobileChipLabel}
          </button>
        </div>
      {/if}
    {/if}
  </div>

  <div class="visually-hidden" role="status" aria-live="polite" aria-atomic="true">
    {liveAnnouncement}
  </div>

  <div class="chat-input">
    <textarea
      bind:value={input}
      onkeydown={handleKeydown}
      placeholder={$t('chat.inputPlaceholder')}
      aria-label={$t('chat.inputPlaceholder')}
      rows="1"
      disabled={$isLoading}></textarea>
    <button
      class="send-btn"
      onclick={handleSend}
      disabled={$isLoading || !input.trim()}
      title={$t('chat.send')}
      aria-label={$t('chat.send')}
    >
      <Send size={17} />
    </button>
  </div>
</div>

<ConfirmDialog
  open={confirmClearOpen}
  title={$t('chat.clearConfirmTitle')}
  message={$t('chat.clearConfirmMessage')}
  confirmLabel={$t('chat.clearConversation')}
  danger
  onConfirm={() => void clearChat()}
  onClose={() => (confirmClearOpen = false)}
/>

<style>
  .chat {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    background: var(--surface, #0c0c0c);
    border: 1px solid var(--border, #262626);
    border-radius: var(--r);
    overflow: hidden;
  }
  .chat-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--s3, 12px) var(--s4, 16px);
    border-bottom: 1px solid var(--border, #262626);
    flex-shrink: 0;
  }
  .chat-title {
    display: flex;
    align-items: center;
    gap: var(--s2, 8px);
    font-weight: 600;
    font-size: 0.95rem;
    color: var(--text-primary, #fff);
  }
  .clear-btn {
    background: none;
    border: none;
    color: var(--text-muted, #888);
    cursor: pointer;
    padding: var(--s1, 4px);
    border-radius: var(--r, 4px);
    display: flex;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .clear-btn:hover {
    color: var(--error, #ef4444);
    background: var(--hover, #1c1c1c);
  }
  .agent-toggle {
    background: none;
    border: 1px solid transparent;
    color: var(--text-muted, #888);
    cursor: pointer;
    padding: var(--s1, 4px);
    border-radius: var(--r, 4px);
    display: flex;
    align-items: center;
    transition:
      color var(--t-fast),
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .agent-toggle:hover {
    color: var(--text-primary, #fff);
    background: var(--hover, #1c1c1c);
  }
  .agent-toggle.active {
    color: var(--xp, #c8a96e);
    border-color: var(--xp, #c8a96e);
  }
  .tool-calls {
    display: flex;
    flex-wrap: wrap;
    gap: var(--s1, 4px);
    margin-top: var(--s2, 8px);
  }
  .tool-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--s1, 4px);
    font-size: 0.7rem;
    font-family: var(--font-mono, monospace);
    color: var(--text-muted, #888);
    border: 1px solid var(--border, #262626);
    border-radius: var(--r, 4px);
    padding: 2px var(--s2, 8px);
  }
  .tool-chip[data-status='error'],
  .tool-chip[data-status='failed'] {
    color: var(--error, #ef4444);
    border-color: var(--error, #ef4444);
  }
  .pending-actions {
    display: flex;
    flex-direction: column;
    gap: var(--s2, 8px);
  }
  .approve-all {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: var(--s1, 4px);
    min-height: 40px;
    background: var(--xp, #c8a96e);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    border-radius: var(--r, 4px);
    padding: var(--s2, 8px) var(--s3, 12px);
    font-size: 0.8rem;
    cursor: pointer;
    transition: opacity var(--t-fast);
  }
  .approve-all:hover:not(:disabled) {
    opacity: 0.9;
  }
  .approve-all:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  .chat-messages {
    flex: 1;
    overflow-y: auto;
    padding: var(--s4, 16px);
    display: flex;
    flex-direction: column;
    gap: var(--s3, 12px);
    min-height: 0;
  }
  .empty-state {
    margin: auto;
    text-align: center;
    max-width: 460px;
    padding: var(--s5, 24px);
  }
  .empty-icon {
    color: var(--xp, #c8a96e);
    margin-bottom: var(--s3, 12px);
    display: flex;
    justify-content: center;
  }
  .empty-state h3 {
    margin: 0 0 var(--s2, 8px);
    font-size: 1.05rem;
    color: var(--text-primary, #fff);
  }
  .empty-hint {
    color: var(--text-muted, #888);
    font-size: 0.85rem;
    margin: 0 0 var(--s5, 24px);
    line-height: 1.5;
  }
  .suggestions {
    display: flex;
    flex-direction: column;
    gap: var(--s2, 8px);
  }
  .suggestion-chip {
    text-align: left;
    background: var(--elevated, #161616);
    border: 1px solid var(--border, #262626);
    color: var(--text-secondary, #d0d0d0);
    padding: var(--s3, 12px) var(--s4, 16px);
    border-radius: var(--r-lg, 8px);
    cursor: pointer;
    font-size: 0.85rem;
    transition:
      border-color var(--t-fast),
      background var(--t-fast);
  }
  .suggestion-chip:hover:not(:disabled) {
    border-color: var(--xp, #c8a96e);
    background: var(--hover, #1c1c1c);
  }
  .suggestion-chip:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .suggestion-chip.small {
    padding: var(--s2, 8px) var(--s3, 12px);
    font-size: 0.8rem;
  }
  .suggestion-chip.mobile-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--s1, 4px);
  }
  .followup-suggestions {
    display: flex;
    flex-wrap: wrap;
    gap: var(--s2, 8px);
    padding-top: var(--s2, 8px);
  }
  .msg {
    display: flex;
    max-width: 100%;
  }
  .msg.user {
    justify-content: flex-end;
  }
  .msg.assistant {
    justify-content: flex-start;
  }
  .bubble {
    max-width: 80%;
    padding: var(--s3, 12px) var(--s4, 16px);
    border-radius: var(--r-lg, 8px);
    font-size: 0.875rem;
    line-height: 1.55;
    word-wrap: break-word;
    overflow-wrap: anywhere;
  }
  .msg.user .bubble {
    background: var(--xp, #c8a96e);
    color: var(--xp-contrast-text, #1a1a1a);
    border-bottom-right-radius: var(--r, 4px);
  }
  .msg.user .bubble p {
    margin: 0;
    white-space: pre-wrap;
  }
  .msg.assistant .bubble {
    background: var(--elevated, #161616);
    border: 1px solid var(--border, #262626);
    color: var(--text-primary, #fff);
    border-bottom-left-radius: var(--r, 4px);
  }
  .loading-bubble {
    display: flex;
    align-items: center;
    gap: var(--s2, 8px);
    color: var(--text-muted, #888);
    font-style: italic;
  }
  .error-bubble {
    display: flex;
    align-items: center;
    gap: var(--s3, 12px);
    color: var(--text-muted, #888);
    border-color: var(--error, #ef4444) !important;
  }
  .retry-btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1, 4px);
    background: var(--xp, #c8a96e);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    border-radius: var(--r, 4px);
    padding: var(--s1, 4px) var(--s2, 8px);
    font-size: 0.78rem;
    cursor: pointer;
    flex-shrink: 0;
  }
  .retry-btn:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  .sources {
    margin-top: var(--s2, 8px);
    padding-top: var(--s2, 8px);
    border-top: 1px solid var(--border, #1a1a1a);
    font-size: 0.72rem;
    color: var(--text-muted, #888);
  }
  .spin {
    animation: spin 1s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
  .markdown :global(p) {
    margin: 0 0 var(--s2, 8px);
  }
  .markdown :global(p:last-child) {
    margin-bottom: 0;
  }
  .markdown :global(ul),
  .markdown :global(ol) {
    margin: 0 0 var(--s2, 8px);
    padding-left: var(--s5, 24px);
  }
  .markdown :global(li) {
    margin: var(--s1, 4px) 0;
  }
  .markdown :global(h1),
  .markdown :global(h2),
  .markdown :global(h3) {
    margin: var(--s3, 12px) 0 var(--s2, 8px);
    font-size: 0.95rem;
  }
  .markdown :global(code) {
    background: var(--hover, #1c1c1c);
    padding: 2px var(--s1, 4px);
    border-radius: var(--r, 4px);
    font-family: var(--font-mono, monospace);
    font-size: 0.8rem;
  }
  .markdown :global(pre) {
    background: var(--hover, #1c1c1c);
    padding: var(--s3, 12px);
    border-radius: var(--r, 4px);
    overflow-x: auto;
    margin: 0 0 var(--s2, 8px);
  }
  .markdown :global(pre code) {
    background: none;
    padding: 0;
  }
  .markdown :global(blockquote) {
    border-left: 3px solid var(--xp, #c8a96e);
    margin: 0 0 var(--s2, 8px);
    padding-left: var(--s3, 12px);
    color: var(--text-muted, #888);
  }
  .markdown :global(a) {
    color: var(--link, #3b82f6);
  }
  .markdown :global(strong) {
    font-weight: 600;
  }
  .chat-input {
    display: flex;
    align-items: flex-end;
    gap: var(--s2, 8px);
    padding: var(--s3, 12px) var(--s4, 16px);
    border-top: 1px solid var(--border, #262626);
    flex-shrink: 0;
  }
  .chat-input textarea {
    flex: 1;
    resize: none;
    max-height: 120px;
    background: var(--elevated, #161616);
    border: 1px solid var(--border, #262626);
    border-radius: var(--r-lg, 8px);
    color: var(--text-primary, #fff);
    padding: var(--s3, 12px);
    font-family: var(--font-sans, sans-serif);
    font-size: 0.875rem;
    line-height: 1.5;
    outline: none;
    transition: border-color var(--t-fast);
  }
  .chat-input textarea:focus {
    border-color: var(--xp, #c8a96e);
  }
  .chat-input textarea:focus-visible {
    outline: 2px solid var(--xp, #c8a96e);
    outline-offset: 2px;
  }
  .chat-input textarea::placeholder {
    color: var(--text-muted, #888);
  }
  .send-btn {
    flex-shrink: 0;
    background: var(--xp, #c8a96e);
    color: var(--xp-contrast-text, #1a1a1a);
    border: none;
    border-radius: var(--r-lg, 8px);
    padding: var(--s3, 12px);
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    transition:
      opacity var(--t-fast),
      background var(--t-fast);
  }
  .send-btn:hover:not(:disabled) {
    opacity: 0.9;
  }
  .send-btn:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  @media (max-width: 768px) {
    .bubble {
      max-width: 90%;
    }
  }
</style>
