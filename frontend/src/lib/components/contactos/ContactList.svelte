<script lang="ts">
  // Scrollable contact list column — rows keyed by resourceName plus the
  // "load more" pagination footer. Selection is delegated to the parent via
  // onSelect so the URL (?contact=) stays the single source of truth.
  import type { Contact } from '$lib/api';
  import { contactDisplayName, contactSubtitle } from '$lib/utils/contacts';
  import ContactAvatar from './ContactAvatar.svelte';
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
</script>

<div class="contacts-list" role="group" aria-label={$t('contacts.title')}>
  {#each contacts as contact, i (contact.resource_name ?? `contact-${i}`)}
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
  {/each}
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
    transition: background 0.15s ease;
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
