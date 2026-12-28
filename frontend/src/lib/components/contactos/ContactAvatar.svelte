<script lang="ts">
  // Round contact avatar — photo when available, initials fallback.
  // Shared by the contact list rows and the detail card header.
  import type { Contact } from '$lib/api';
  import { contactDisplayName, contactInitials } from '$lib/utils/contacts';

  interface Props {
    contact: Contact;
    /** 'lg' renders the 56px variant used by the detail header. */
    size?: 'md' | 'lg';
    /** Detail-header avatars load eagerly; list rows defer via lazy. */
    lazy?: boolean;
  }

  const { contact, size = 'md', lazy = true }: Props = $props();

  const name = $derived(contactDisplayName(contact));
</script>

{#if contact.photo_url}
  <img
    class={['avatar', { 'avatar-lg': size === 'lg' }]}
    src={contact.photo_url}
    alt=""
    loading={lazy ? 'lazy' : undefined}
  />
{:else}
  <span class={['avatar avatar-initials', { 'avatar-lg': size === 'lg' }]}>
    {contactInitials(name)}
  </span>
{/if}

<style>
  .avatar {
    width: 36px;
    height: 36px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
  }

  .avatar-lg {
    width: 56px;
    height: 56px;
  }

  .avatar-initials {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: var(--elevated);
    border: 1px solid var(--border);
    color: var(--text-secondary);
    font-size: 13px;
    font-weight: 600;
  }

  .avatar-lg.avatar-initials {
    font-size: 20px;
  }
</style>
