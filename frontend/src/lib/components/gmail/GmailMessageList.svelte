<script lang="ts">
  import type { SvelteMap } from 'svelte/reactivity';
  import type { GmailMessage, GmailMessageSummary } from '$lib/api';
  import VirtualList from '$lib/components/VirtualList.svelte';
  import { senderLabel, formatEmailDate } from '$lib/utils/gmail';
  import { t } from 'svelte-i18n';
  import { MailOpen, Archive, Trash2, ArchiveRestore, Star } from '$lib/icons';

  interface Props {
    messages: GmailMessageSummary[];
    /** Hydrated details keyed by message id (background-fetched for subject/sender). */
    details: SvelteMap<string, GmailMessage>;
    canModify: boolean;
    /** Current label filter — drives which row actions make sense. */
    labelFilter: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpen: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onArchive: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTrash: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onUntrash: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleRead: (message: GmailMessageSummary) => void;
    onNearBottom?: () => void;
  }

  const {
    messages,
    details,
    canModify,
    labelFilter,
    onOpen,
    onArchive,
    onTrash,
    onUntrash,
    onToggleRead,
    onNearBottom,
  }: Props = $props();

  const VIRTUALIZE_THRESHOLD = 50;
  const ITEM_HEIGHT = 58;
  const useVirtual = $derived(messages.length > VIRTUALIZE_THRESHOLD);

  let virtualScrollTop = $state(0);
  let prevFirstId: string | null | undefined;
  let prevLabelFilter: string | undefined;
  let prevLength = 0;

  $effect(() => {
    const firstId = messages[0]?.id;
    const count = messages.length;
    const labelChanged = prevLabelFilter !== undefined && labelFilter !== prevLabelFilter;
    const listReplaced = prevFirstId !== undefined && firstId !== prevFirstId;
    if (labelChanged || listReplaced) {
      virtualScrollTop = 0;
    } else if (
      prevLength > 0 &&
      prevLength <= VIRTUALIZE_THRESHOLD &&
      count > VIRTUALIZE_THRESHOLD
    ) {
      // First "Load more" crosses into VirtualList: position near the end of
      // the first page so the newly appended messages stay in view instead of
      // jumping back to message 1.
      virtualScrollTop = Math.max(0, (prevLength - 2) * ITEM_HEIGHT);
    }
    prevFirstId = firstId;
    prevLabelFilter = labelFilter;
    prevLength = count;
  });

  const messageKey = (m: GmailMessageSummary, i: number): string | number =>
    m.id ?? m.thread_id ?? m.snippet ?? i;

  const hasLabel = (m: GmailMessageSummary, label: string): boolean =>
    (m.label_ids || []).includes(label);

  const isUnread = (m: GmailMessageSummary): boolean => hasLabel(m, 'UNREAD');
  const inTrash = $derived(labelFilter === 'TRASH');

  /** Row title: hydrated subject wins; until then the Gmail snippet is the
   *  only text the list endpoint provides. */
  function titleFor(m: GmailMessageSummary): string {
    const detail = m.id ? details.get(m.id) : undefined;
    const subject = detail?.headers?.subject;
    if (subject) return subject;
    return m.snippet || $t('gmail.noSubject');
  }

  function senderFor(m: GmailMessageSummary): string {
    const detail = m.id ? details.get(m.id) : undefined;
    return senderLabel(detail?.headers) || '…';
  }
</script>

{#snippet messageRow(message: GmailMessageSummary)}
  {const unread = $derived(isUnread(message))}
  {const starred = $derived(hasLabel(message, 'STARRED'))}
  {const title = $derived(titleFor(message))}
  {const sender = $derived(senderFor(message))}
  <div
    class={['gmail-item', { unread }]}
    role="button"
    tabindex="0"
    onclick={() => onOpen(message)}
    onkeydown={(e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        onOpen(message);
      }
    }}
  >
    <div class="gmail-main">
      <div class="gmail-top">
        <span class={['sender', { 'unread-text': unread }]}>{sender}</span>
        <span class="when">{formatEmailDate(message.internal_date)}</span>
      </div>
      <div class={['subject', { 'unread-text': unread }]}>
        {#if starred}<span class="star"><Star size={11} /></span>{/if}
        {title}
      </div>
      {#if message.snippet && title !== message.snippet}
        <div class="snippet caption">{message.snippet}</div>
      {/if}
    </div>
    <div class="gmail-side">
      {#if unread}<span class="dot unread-dot" title={$t('gmail.labels.unread')}></span>{/if}
      {#if canModify}
        <div class="gmail-ops">
          <button
            onclick={(e) => {
              e.stopPropagation();
              onToggleRead(message);
            }}
            title={unread ? $t('gmail.markRead') : $t('gmail.markUnread')}
            aria-label={unread ? $t('gmail.markRead') : $t('gmail.markUnread')}
          >
            <MailOpen size={13} />
          </button>
          {#if inTrash}
            <button
              onclick={(e) => {
                e.stopPropagation();
                onUntrash(message);
              }}
              title={$t('gmail.untrash')}
              aria-label={$t('gmail.untrash')}
            >
              <ArchiveRestore size={13} />
            </button>
          {:else}
            <button
              onclick={(e) => {
                e.stopPropagation();
                onArchive(message);
              }}
              title={$t('gmail.archive')}
              aria-label={$t('gmail.archive')}
            >
              <Archive size={13} />
            </button>
            <button
              onclick={(e) => {
                e.stopPropagation();
                onTrash(message);
              }}
              title={$t('gmail.trash')}
              aria-label={$t('gmail.trash')}
            >
              <Trash2 size={13} />
            </button>
          {/if}
        </div>
      {/if}
    </div>
  </div>
{/snippet}

<div class={['gmail-list', { virtual: useVirtual }]}>
  {#if useVirtual}
    <VirtualList
      items={messages}
      itemHeight={ITEM_HEIGHT}
      getKey={messageKey}
      bind:scrollTop={virtualScrollTop}
      {onNearBottom}
    >
      {#snippet children(item)}
        {@render messageRow(item)}
      {/snippet}
    </VirtualList>
  {:else}
    {#each messages as message, i (messageKey(message, i))}
      {@render messageRow(message)}
    {/each}
  {/if}
</div>

<style>
  .gmail-list {
    display: flex;
    flex-direction: column;
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
    background: var(--surface);
    flex-shrink: 0;
  }

  .gmail-list.virtual {
    flex: 1 1 0;
    min-height: 320px;
  }

  .gmail-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding: 10px 14px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
  }

  .gmail-list:not(.virtual) > .gmail-item:last-child {
    border-bottom: none;
  }

  @media (max-width: 768px) {
    .gmail-list.virtual {
      flex: none;
      height: 65vh;
    }
  }

  .gmail-item.unread {
    background: color-mix(in srgb, var(--accent) 6%, transparent);
  }

  .gmail-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .gmail-top {
    display: flex;
    justify-content: space-between;
    gap: 8px;
  }

  .sender {
    font-size: 12px;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .when {
    flex-shrink: 0;
    font-size: 11px;
    color: var(--text-muted);
  }

  .subject {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .star {
    color: var(--xp, #c8a96e);
    flex-shrink: 0;
  }

  .unread-text {
    font-weight: 700;
    color: var(--text-primary);
  }

  .snippet {
    display: -webkit-box;
    -webkit-line-clamp: 1;
    line-clamp: 1;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  .gmail-side {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-shrink: 0;
  }

  .unread-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
  }

  .gmail-ops {
    display: flex;
    gap: 4px;
    opacity: 0;
    transition: opacity 0.15s ease;
  }

  .gmail-item:hover .gmail-ops,
  .gmail-item:focus-within .gmail-ops {
    opacity: 1;
  }

  /* Touch devices have no hover: keep the row actions reachable. */
  @media (hover: none) {
    .gmail-ops {
      opacity: 1;
    }
  }

  .gmail-ops button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r-lg);
    color: var(--text-secondary);
    padding: 4px 6px;
    cursor: pointer;
  }

  .gmail-ops button:hover {
    color: var(--text-primary);
    border-color: var(--accent);
  }
</style>
