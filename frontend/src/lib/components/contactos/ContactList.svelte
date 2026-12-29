<script lang="ts">
  // Scrollable contact list column — rows keyed by resourceName plus the
  // "load more" pagination footer. Selection is delegated to the parent via
  // onSelect so the URL (?contact=) stays the single source of truth.
  // Past VIRTUALIZE_THRESHOLD rows render through the shared VirtualList so
  // accumulated "load more" pages keep the DOM bounded (#2291).
  import type { Contact } from '$lib/api';
  import { contactDisplayName, contactSubtitle } from '$lib/utils/contacts';
  import ContactAvatar from './ContactAvatar.svelte';
  import VirtualList from '../VirtualList.svelte';
  import { t } from 'svelte-i18n';

  interface Props {
    contacts: Contact[];
    /** resourceName of the open detail (drives the .active row highlight). */
    activeResourceName: string;
    nextPageToken: string | null;
    loadingMore: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect: (resourceName: string) => void;
    onLoadMore: () => void;
  }

  const {
    contacts,
    activeResourceName,
    nextPageToken,
    loadingMore,
    onSelect,
    onLoadMore,
  }: Props = $props();

  const VIRTUALIZE_THRESHOLD = 50;
  // Fallback row height only — VirtualList's ResizeObserver measures the real
  // (variable) row heights: rows without a subtitle are shorter.
  const ITEM_HEIGHT = 54;
  const useVirtual = $derived(contacts.length > VIRTUALIZE_THRESHOLD);

  const contactKey = (c: Contact, i: number): string => c.resource_name ?? `contact-${i}`;

  let virtualScrollTop = $state(0);
  let prevFirstKey: string | undefined;
  let prevLength = 0;

  $effect(() => {
    const firstKey = contacts[0] ? contactKey(contacts[0], 0) : undefined;
    const count = contacts.length;
    const listReplaced = prevFirstKey !== undefined && firstKey !== prevFirstKey;
    if (listReplaced) {
      // A new search/group replaced the result set — back to the top.
      virtualScrollTop = 0;
    } else if (
      prevLength > 0 &&
      prevLength <= VIRTUALIZE_THRESHOLD &&
      count > VIRTUALIZE_THRESHOLD
    ) {
      // First "Load more" crosses into VirtualList: position near the end of
      // the first page so the newly appended contacts stay in view instead of
      // jumping back to row 1 (GmailMessageList convention, #2022).
      virtualScrollTop = Math.max(0, (prevLength - 2) * ITEM_HEIGHT);
    }
    prevFirstKey = firstKey;
    prevLength = count;
  });
</script>

{#snippet contactRow(contact: Contact)}
  {const name = $derived(contactDisplayName(contact))}
  {const active = $derived(activeResourceName === contact.resource_name)}
  <button
    class={['contact-row', { active }]}
    aria-current={active ? 'true' : undefined}
    onclick={() => contact.resource_name && onSelect(contact.resource_name)}
  >
    <ContactAvatar {contact} />
    <span class="contact-row-main">
      <span class="contact-name">{name || $t('contacts.unnamed')}</span>
      {#if contactSubtitle(contact)}
        <span class="contact-subtitle caption">{contactSubtitle(contact)}</span>
      {/if}
    </span>
  </button>
{/snippet}

<div class={['contacts-list', { virtual: useVirtual }]} role="group" aria-label={$t('contacts.title')}>
  {#if useVirtual}
    <VirtualList
      items={contacts}
      itemHeight={ITEM_HEIGHT}
      getKey={contactKey}
      bind:scrollTop={virtualScrollTop}
    >
      {#snippet children(contact)}
        {@render contactRow(contact)}
      {/snippet}
    </VirtualList>
  {:else}
    {#each contacts as contact, i (contactKey(contact, i))}
      {@render contactRow(contact)}
    {/each}
  {/if}
  {#if nextPageToken}
    <button class="load-more" onclick={onLoadMore} disabled={loadingMore}>
      {loadingMore ? $t('contacts.loading') : $t('contacts.loadMore')}
    </button>
  {/if}
</div>

<style>
  .contacts-list {
    display: flex;
    flex-direction: column;
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
    background: var(--surface);
    max-height: 70vh;
    overflow-y: auto;
  }

  /* Virtualized mode: the wrapper stops scrolling and pins a definite height
     so VirtualList (height: 100%) becomes the bounded scroller. The "load
     more" footer stays reachable below the virtual viewport. */
  .contacts-list.virtual {
    height: 70vh;
    max-height: none;
    overflow: hidden;
  }

  .contacts-list.virtual > :global(.virtual-container) {
    flex: 1;
    min-height: 0;
  }

  .contact-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    border: none;
    border-bottom: 1px solid var(--border);
    background: transparent;
    color: var(--text-primary);
    text-align: left;
    cursor: pointer;
    transition: background var(--t-fast);
  }

  .contact-row:last-child {
    border-bottom: none;
  }

  .contact-row:hover {
    background: var(--hover);
  }

  .contact-row.active {
    background: color-mix(in srgb, var(--accent) 10%, transparent);
    box-shadow: inset 2px 0 0 var(--accent);
  }

  .contact-row-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .contact-name {
    font-size: 13px;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .contact-subtitle {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .load-more {
    flex-shrink: 0;
    padding: 8px;
    border: none;
    border-top: 1px solid var(--border);
    background: transparent;
    color: var(--accent);
    font-size: 12px;
    cursor: pointer;
  }

  .load-more:hover {
    background: var(--hover);
  }

  .load-more:disabled {
    opacity: 0.6;
    cursor: default;
  }
</style>
