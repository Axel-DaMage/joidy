<script lang="ts">
  // Contacts toolbar — search input (bound to the parent's debounced ?q=
  // sync) plus the contact-group filter chips (?group=).
  import type { ContactGroup } from '$lib/api';
  import { contactGroupLabel } from '$lib/utils/contacts';
  import { Search } from '$lib/icons';
  import { t } from 'svelte-i18n';

  interface Props {
    /** Bindable search input value — the parent debounces it into ?q=. */
    value: string;
    groups: ContactGroup[];
    /** Active ?group= filter (resourceName, '' = all). */
    activeGroup: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelectGroup: (resourceName: string | null) => void;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    value = $bindable(''),
    groups,
    activeGroup,
    onSelectGroup,
  }: Props = $props();
  /* eslint-enable prefer-const */
</script>

<div class="contacts-toolbar">
  <div class="search-wrap">
    <Search size={15} />
    <input
      class="search-input"
      type="text"
      placeholder={$t('contacts.searchPlaceholder')}
      aria-label={$t('contacts.searchPlaceholder')}
      bind:value
    />
  </div>
  {#if groups.length > 0}
    <div class="group-chips">
      <button
        class="filter-chip"
        class:active={!activeGroup}
        onclick={() => onSelectGroup(null)}
      >
        {$t('contacts.allGroups')}
      </button>
      {#each groups as group (group.resource_name)}
        <button
          class="filter-chip"
          class:active={activeGroup === group.resource_name}
          onclick={() => onSelectGroup(group.resource_name)}
          title={group.member_count != null
            ? $t('contacts.groupCount', { values: { count: group.member_count } })
            : undefined}
        >
          {contactGroupLabel(group)}
        </button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .contacts-toolbar {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .search-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    background: var(--surface);
  }

  .search-input {
    flex: 1;
    background: transparent;
    border: none;
    outline: none;
    color: var(--text-primary);
    font-size: 13px;
  }

  .search-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
    border-radius: var(--r-sm);
  }

  .group-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .filter-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: transparent;
    color: var(--text-secondary);
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .filter-chip:hover {
    border-color: var(--accent);
    color: var(--text-primary);
  }

  .filter-chip.active {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
  }
</style>
