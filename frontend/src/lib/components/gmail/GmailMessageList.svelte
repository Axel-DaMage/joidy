<script lang="ts">
  import type { SvelteMap, SvelteSet } from 'svelte/reactivity';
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
    /** Star endpoint exists on this backend — interactive star control. */
    canStar?: boolean;
    /** Current label filter — drives which row actions make sense. */
    labelFilter: string;
    /** Open message id — the reading-pane highlight. */
    selectedId?: string | null;
    /** Checkbox selection (bulk actions). */
    checkedIds?: SvelteSet<string>;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpen: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleCheck?: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onArchive: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTrash: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onUntrash: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleRead: (message: GmailMessageSummary) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleStar?: (message: GmailMessageSummary) => void;
    onNearBottom?: () => void;
  }

  const {
    messages,
    details,
    canModify,
    canStar = false,
    labelFilter,
    selectedId = null,
    checkedIds,
    onOpen,
    onToggleCheck,
    onArchive,
    onTrash,
    onUntrash,
    onToggleRead,
    onToggleStar,
    onNearBottom,
  }: Props = $props();

  const VIRTUALIZE_THRESHOLD = 50;
  const ITEM_HEIGHT = 44;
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
  const detailFor = (m: GmailMessageSummary): GmailMessage | undefined =>
    m.id ? details.get(m.id) : undefined;

  /** Row title: hydrated subject wins; until then the Gmail snippet is the
   *  only text the list endpoint provides. */
  function titleFor(m: GmailMessageSummary): string {
    const subject = detailFor(m)?.headers?.subject;
    if (subject) return subject;
    return m.snippet || $t('gmail.noSubject');
  }

  /** Sender renders as a skeleton bar until the detail lands — never a
   *  literal "…" placeholder (#2090). */
  function senderFor(m: GmailMessageSummary): string {
    return senderLabel(detailFor(m)?.headers);
  }
</script>

{#snippet messageRow(message: GmailMessageSummary)}
  {const unread = $derived(isUnread(message))}
  {const starred = $derived(hasLabel(message, 'STARRED'))}
  {const checked = $derived(message.id != null && (checkedIds?.has(message.id) ?? false))}
  {const detail = $derived(detailFor(message))}
  {const title = $derived(titleFor(message))}
  {const sender = $derived(senderFor(message))}
  <div
    class={['gmail-item', { unread, checked, open: selectedId != null && selectedId === message.id }]}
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
    {#if onToggleCheck && message.id}
      <input
        class="row-check"
        type="checkbox"
        checked={checked}
        onclick={(e) => e.stopPropagation()}
        onchange={() => onToggleCheck(message)}
        aria-label={$t('gmail.bulk.select')}
      />
    {/if}

    {#if canModify && canStar && onToggleStar}
      <button
        class={['star-btn', { starred }]}
        onclick={(e) => {
          e.stopPropagation();
          onToggleStar(message);
        }}
        title={starred ? $t('gmail.unstar') : $t('gmail.star')}
        aria-label={starred ? $t('gmail.unstar') : $t('gmail.star')}
        aria-pressed={starred}
      >
        <Star size={14} />
      </button>
    {:else if starred}
      <span class="star-passive" title={$t('gmail.labels.starred')}><Star size={14} /></span>
    {/if}

    <div class="gmail-main">
      <div class="gmail-top">
        {#if detail}
          <span class={['sender', { 'unread-text': unread }]}>{sender || '—'}</span>
        {:else}
          <span class="sender-skel m-skeleton" aria-hidden="true"></span>
        {/if}
        <span class="when">{formatEmailDate(message.internal_date)}</span>
      </div>
      <div class={['subject-line', { 'unread-text': unread }]}>
        <span class="subject-text">{title}</span>
        {#if message.snippet && title !== message.snippet}
          <span class="snippet caption">— {message.snippet}</span>
        {/if}
      </div>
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
    flex: 1;
    min-height: 0;
  }

  .gmail-item {
    position: relative;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 10px;
    min-height: 44px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
    box-sizing: border-box;
  }

  .gmail-list:not(.virtual) > .gmail-item:last-child {
    border-bottom: none;
  }

  .gmail-item.unread {
    background: color-mix(in srgb, var(--accent) 6%, transparent);
  }

  .gmail-item.checked {
    background: color-mix(in srgb, var(--accent) 14%, transparent);
  }

  .gmail-item.open {
    box-shadow: inset 2px 0 0 var(--accent);
  }

  .row-check {
    flex-shrink: 0;
    accent-color: var(--accent);
    cursor: pointer;
    margin: 0;
  }

  .star-btn,
  .star-passive {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    width: 24px;
    height: 24px;
    border-radius: var(--r-full);
    color: var(--text-muted);
  }

  .star-btn {
    background: transparent;
    border: none;
    cursor: pointer;
    padding: 0;
  }

  .star-btn:hover {
    color: var(--xp, #c8a96e);
    background: color-mix(in srgb, var(--xp, #c8a96e) 12%, transparent);
  }

  .star-btn.starred,
  .star-passive {
    color: var(--xp, #c8a96e);
  }

  .star-btn.starred :global(svg) {
    fill: currentColor;
  }

  .gmail-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .gmail-top {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
  }

  .sender {
    font-size: 12px;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .sender-skel {
    display: inline-block;
    height: 10px;
    width: 38%;
    border-radius: var(--r);
  }

  .when {
    flex-shrink: 0;
    font-size: 11px;
    color: var(--text-muted);
  }

  .subject-line {
    display: flex;
    align-items: baseline;
    gap: 4px;
    font-size: 12.5px;
    color: var(--text-secondary);
    min-width: 0;
  }

  .subject-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex-shrink: 1;
    min-width: 0;
  }

  .snippet {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text-muted);
  }

  .unread-text {
    font-weight: 700;
    color: var(--text-primary);
  }

  .gmail-side {
    display: flex;
    align-items: center;
    gap: 8px;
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
    /* Overlaid on hover so the resting row keeps its full width. */
    position: absolute;
    top: 50%;
    right: 0;
    transform: translateY(-50%);
    padding: 4px 10px;
    background: var(--elevated);
    opacity: 0;
    pointer-events: none;
    transition: opacity var(--t-fast);
  }

  .gmail-item:hover .gmail-ops,
  .gmail-item:focus-within .gmail-ops {
    opacity: 1;
    pointer-events: auto;
  }

  /* Touch devices have no hover: keep the row actions reachable. */
  @media (hover: none) {
    .gmail-ops {
      position: static;
      transform: none;
      padding: 0;
      background: none;
      opacity: 1;
      pointer-events: auto;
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
