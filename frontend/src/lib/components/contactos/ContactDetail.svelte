<script lang="ts">
  // Contact detail panel — the right-hand column of the contacts layout.
  // Renders the loading state, the full detail card (emails/phones/orgs/
  // addresses/birthdays/urls/note/group badges), or the empty placeholder.
  // Edit/delete are delegated to the parent via callbacks.
  import type { Contact, ContactGroup } from '$lib/api';
  import {
    contactDisplayName,
    contactGroupLabel,
    formatBirthday,
    formatAddress,
    primaryOf,
  } from '$lib/utils/contacts';
  import ContactAvatar from './ContactAvatar.svelte';
  import { t } from 'svelte-i18n';
  import {
    Pencil,
    Trash2,
    Mail,
    Phone,
    Building2,
    Cake,
    Globe,
    MapPin,
    NotebookPen,
  } from '$lib/icons';

  interface Props {
    /** The loaded detail contact, or null while nothing is selected. */
    contact: Contact | null;
    loading: boolean;
    groups: ContactGroup[];
    canWrite: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onEdit: (contact: Contact) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDelete: (contact: Contact) => void;
  }

  const { contact, loading, groups, canWrite, onEdit, onDelete }: Props = $props();
</script>

<div class="contact-detail">
  {#if loading}
    <div class="loading-state caption">{$t('contacts.loading')}</div>
  {:else if contact}
    {const selName = $derived(contactDisplayName(contact))}
    {const selOrg = $derived(primaryOf(contact.organizations))}
    <div class="detail-card">
      <div class="detail-head">
        <ContactAvatar {contact} size="lg" lazy={false} />
        <div class="detail-title">
          <h4>{selName || $t('contacts.unnamed')}</h4>
          {#if selOrg?.name}
            <span class="detail-org caption">
              {[selOrg.name, selOrg.title].filter(Boolean).join(' · ')}
            </span>
          {/if}
        </div>
        {#if canWrite}
          <div class="detail-actions">
            <button
              class="icon-btn"
              title={$t('contacts.edit')}
              aria-label={$t('contacts.edit')}
              onclick={() => onEdit(contact!)}
            >
              <Pencil size={14} />
            </button>
            <button
              class="icon-btn danger"
              title={$t('contacts.delete')}
              aria-label={$t('contacts.delete')}
              onclick={() => onDelete(contact!)}
            >
              <Trash2 size={14} />
            </button>
          </div>
        {/if}
      </div>

      <div class="detail-body">
        {#if contact.emails.length > 0}
          <div class="detail-section">
            <div class="detail-label"><Mail size={12} /> {$t('contacts.emails')}</div>
            {#each contact.emails as email, i (email.value ?? `email-${i}`)}
              {#if email.value}
                <a class="detail-line" href="mailto:{email.value}">
                  {email.value}
                  {#if email.type}<span class="detail-tag">{email.type}</span>{/if}
                  {#if email.primary}<span class="detail-tag primary">{$t('contacts.primary')}</span>{/if}
                </a>
              {/if}
            {/each}
          </div>
        {/if}

        {#if contact.phones.length > 0}
          <div class="detail-section">
            <div class="detail-label"><Phone size={12} /> {$t('contacts.phones')}</div>
            {#each contact.phones as phone, i (phone.value ?? `phone-${i}`)}
              {#if phone.value}
                <a class="detail-line" href="tel:{phone.value}">
                  {phone.value}
                  {#if phone.type}<span class="detail-tag">{phone.type}</span>{/if}
                  {#if phone.primary}<span class="detail-tag primary">{$t('contacts.primary')}</span>{/if}
                </a>
              {/if}
            {/each}
          </div>
        {/if}

        {#if contact.organizations.length > 0}
          <div class="detail-section">
            <div class="detail-label"><Building2 size={12} /> {$t('contacts.organizations')}</div>
            {#each contact.organizations as org, i (i)}
              <div class="detail-line">
                {org.name ?? ''}{#if org.title}{org.name ? ' · ' : ''}{org.title}{/if}
                {#if org.primary}<span class="detail-tag primary">{$t('contacts.primary')}</span>{/if}
              </div>
            {/each}
          </div>
        {/if}

        {#if contact.addresses.length > 0}
          <div class="detail-section">
            <div class="detail-label"><MapPin size={12} /> {$t('contacts.addresses')}</div>
            {#each contact.addresses as addr, i (i)}
              <div class="detail-line">{formatAddress(addr)}</div>
            {/each}
          </div>
        {/if}

        {#if contact.birthdays.length > 0}
          <div class="detail-section">
            <div class="detail-label"><Cake size={12} /> {$t('contacts.birthdays')}</div>
            {#each contact.birthdays as bday, i (i)}
              <div class="detail-line">{formatBirthday(bday)}</div>
            {/each}
          </div>
        {/if}

        {#if contact.urls.length > 0}
          <div class="detail-section">
            <div class="detail-label"><Globe size={12} /> {$t('contacts.urls')}</div>
            {#each contact.urls as url, i (url.value ?? `url-${i}`)}
              {#if url.value}
                <a class="detail-line" href={url.value} target="_blank" rel="noopener noreferrer external">
                  {url.value}
                </a>
              {/if}
            {/each}
          </div>
        {/if}

        {#if contact.note}
          <div class="detail-section">
            <div class="detail-label"><NotebookPen size={12} /> {$t('contacts.note')}</div>
            <p class="detail-note">{contact.note}</p>
          </div>
        {/if}

        {#if contact.memberships.length > 0}
          <div class="detail-section">
            <div class="detail-label">{$t('contacts.groups')}</div>
            <div class="detail-tags">
              {#each contact.memberships as m (m)}
                {const g = $derived(groups.find((gr) => gr.resource_name === m))}
                <span class="group-badge">{g ? contactGroupLabel(g) : m.replace('contactGroups/', '')}</span>
              {/each}
            </div>
          </div>
        {/if}
      </div>
    </div>
  {:else}
    <div class="detail-empty caption">{$t('contacts.selectContact')}</div>
  {/if}
</div>

<style>
  .contact-detail {
    min-width: 0;
  }

  .detail-empty {
    padding: 48px 16px;
    text-align: center;
    color: var(--text-muted);
    border: 1px dashed var(--border);
    border-radius: var(--r);
  }

  .detail-card {
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    overflow: hidden;
  }

  .detail-head {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 16px;
    border-bottom: 1px solid var(--border);
  }

  .detail-title {
    flex: 1;
    min-width: 0;
  }

  .detail-title h4 {
    margin: 0;
    font-size: 15px;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .detail-org {
    color: var(--text-muted);
  }

  .detail-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }

  .icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-secondary);
    cursor: pointer;
    transition: all var(--t-fast);
  }

  .icon-btn:hover {
    color: var(--text-primary);
    border-color: var(--accent);
  }

  .icon-btn.danger:hover {
    color: var(--error, #e5484d);
    border-color: var(--error, #e5484d);
  }

  .detail-body {
    padding: 8px 16px 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .detail-section {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .detail-label {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }

  .detail-line {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    font-size: 13px;
    color: var(--text-primary);
    text-decoration: none;
  }

  a.detail-line {
    color: var(--accent);
  }

  a.detail-line:hover {
    text-decoration: underline;
  }

  .detail-tag {
    font-size: 10px;
    padding: 1px 6px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--text-muted);
    text-transform: lowercase;
  }

  .detail-tag.primary {
    color: var(--accent);
    border-color: color-mix(in srgb, var(--accent) 40%, transparent);
  }

  .detail-tags {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .group-badge {
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 999px;
    background: var(--elevated);
    border: 1px solid var(--border);
    color: var(--text-secondary);
  }

  .detail-note {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    white-space: pre-wrap;
    line-height: 1.6;
  }

  .loading-state {
    text-align: center;
    padding: 24px 0;
    color: var(--text-muted);
  }
</style>
