<script lang="ts">
  // Google Contacts page (#43) — list/search/group-filter/detail + CRUD over
  // the People API via /integrations/contacts. URL is the source of truth for
  // ?q= (search), ?group= (contactGroups/{id}) and ?contact= (people/{id}
  // deep link — also the target of [[Contact:Name]] note wikilinks).
  import { onMount, onDestroy } from 'svelte';
  import { SvelteURLSearchParams } from 'svelte/reactivity';
  import { page } from '$app/state';
  import { pushState, replaceState } from '$app/navigation';
  import { resolve } from '$app/paths';
  import type { ResolvedPathname } from '$app/types';
  import { api, type Contact, type ContactGroup } from '$lib/api';
  import { contactsStatus, loadContactsStatus } from '$lib/stores/contacts';
  import { startGoogleConnect, type GoogleConnectHandle } from '$lib/utils/googleConnect';
  import { contactDisplayName, httpStatusOf } from '$lib/utils/contacts';
  import ContactEditor from '$lib/components/ContactEditor.svelte';
  import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
  import EmptyState from '$lib/components/EmptyState.svelte';
  import ContactsToolbar from '$lib/components/contactos/ContactsToolbar.svelte';
  import ContactList from '$lib/components/contactos/ContactList.svelte';
  import ContactDetail from '$lib/components/contactos/ContactDetail.svelte';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';
  import { RefreshCw, Plus, Settings, Users } from '$lib/icons';

  // ── URL-derived state ────────────────────────────────────────────────────
  const urlQ = $derived(page.url.searchParams.get('q') ?? '');
  const urlGroup = $derived(page.url.searchParams.get('group') ?? '');
  const urlContact = $derived(page.url.searchParams.get('contact') ?? '');

  // ── Data state ───────────────────────────────────────────────────────────
  let groups = $state<ContactGroup[]>([]);
  let contacts = $state<Contact[]>([]);
  let nextPageToken = $state<string | null>(null);
  let loading = $state(true);
  let loadingMore = $state(false);
  let loadError = $state(false);
  let detailLoading = $state(false);
  let selected = $state<Contact | null>(null);
  let needsReconsent = $state(false);

  // ── UI state ─────────────────────────────────────────────────────────────
  let searchInput = $state('');
  let editorOpen = $state(false);
  let editingContact = $state<Contact | null>(null);
  let deleteTarget = $state<Contact | null>(null);
  let connecting = $state(false);
  let connectHandle: GoogleConnectHandle | null = null;

  const canRead = $derived(
    !!$contactsStatus?.connected && $contactsStatus.contacts_read !== false
  );
  const canWrite = $derived(
    !!$contactsStatus?.connected && $contactsStatus.contacts_write !== false
  );
  const isConnected = $derived(!!$contactsStatus?.connected);
  const readOnly = $derived(isConnected && $contactsStatus?.contacts_write === false);

  // ── Loaders ──────────────────────────────────────────────────────────────
  let listSeq = 0;
  let detailSeq = 0;

  async function loadList(q: string, group: string, append = false): Promise<void> {
    const seq = ++listSeq;
    if (append) {
      loadingMore = true;
    } else {
      loading = true;
      loadError = false;
    }
    try {
      const res = await api.contacts.list({
        q: q || undefined,
        group: group || undefined,
        pageSize: 100,
        pageToken: append ? (nextPageToken ?? undefined) : undefined,
      });
      if (seq !== listSeq) return; // a newer request superseded this one
      contacts = append ? [...contacts, ...res.contacts] : res.contacts;
      nextPageToken = res.next_page_token;
    } catch (e) {
      if (seq !== listSeq) return;
      logger.error(e);
      if (httpStatusOf(e) === 403) {
        needsReconsent = true;
      } else if (!append || contacts.length === 0) {
        loadError = true;
      } else {
        showNotification($t('contacts.loadMoreError'), 'error');
      }
    } finally {
      if (seq === listSeq) {
        loading = false;
        loadingMore = false;
      }
    }
  }

  async function loadDetail(resourceName: string): Promise<void> {
    const seq = ++detailSeq;
    detailLoading = true;
    try {
      const contact = await api.contacts.get(resourceName);
      if (seq !== detailSeq) return;
      selected = contact;
    } catch (e) {
      if (seq !== detailSeq) return;
      logger.error(e);
      if (httpStatusOf(e) === 403) {
        needsReconsent = true;
      } else {
        showNotification($t('contacts.detailLoadError'), 'error');
        selected = null;
      }
    } finally {
      if (seq === detailSeq) detailLoading = false;
    }
  }

  async function loadGroups(): Promise<void> {
    try {
      const res = await api.contacts.groups({ pageSize: 100 });
      groups = res.groups.filter((g) => !!g.resource_name);
    } catch (e) {
      // Groups only feed the filter chips — degrade silently.
      logger.error(e);
    }
  }

  async function refresh(): Promise<void> {
    try {
      await loadContactsStatus();
    } catch (e) {
      logger.error(e);
    }
    if (isConnected && canRead) {
      void loadGroups();
      void loadList(urlQ, urlGroup);
      if (urlContact) void loadDetail(urlContact);
    }
  }

  // ── URL sync ─────────────────────────────────────────────────────────────
  // External URL changes (wikilink deep links, back/forward) → input value.
  $effect(() => {
    const q = urlQ;
    if (searchInput !== q) searchInput = q;
  });

  // Input → debounced ?q= update (filters are replaceState — no history spam).
  let searchDebounce: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    const q = searchInput;
    if (searchDebounce) clearTimeout(searchDebounce);
    searchDebounce = setTimeout(() => {
      const params = new SvelteURLSearchParams();
      if (urlGroup) params.set('group', urlGroup);
      const trimmed = q.trim();
      if (trimmed) params.set('q', trimmed);
      // A new search invalidates the open detail — results changed.
      const qs = params.toString();
      const target = qs ? resolve(`/contactos?${qs}`) : resolve('/contactos');
      if (`${page.url.pathname}${page.url.search}` !== target) {
        replaceState(target, page.state);
      }
    }, 300);
    return () => {
      if (searchDebounce) clearTimeout(searchDebounce);
    };
  });

  // ?q=/?group= changes → reload the list (append=false resets pagination).
  $effect(() => {
    const q = urlQ;
    const g = urlGroup;
    if (!canRead) return;
    void loadList(q, g);
  });

  // ?contact= changes → load the detail (empty param clears the selection).
  $effect(() => {
    const rn = urlContact;
    if (!rn) {
      selected = null;
      return;
    }
    if (!canRead) return;
    void loadDetail(rn);
  });

  // ── Navigation helpers ───────────────────────────────────────────────────
  // eslint-disable-next-line no-unused-vars -- 'params' only names the callback signature
  function urlWithParams(mutate: (params: URLSearchParams) => void): ResolvedPathname {
    const params = new URLSearchParams(page.url.search);
    mutate(params);
    const qs = params.toString();
    return qs ? resolve(`/contactos?${qs}`) : resolve('/contactos');
  }

  function selectContact(resourceName: string): void {
    // eslint-disable-next-line svelte/no-navigation-without-resolve -- urlWithParams() already returns a resolve()d path
    pushState(urlWithParams((p) => p.set('contact', resourceName)), page.state);
  }

  function selectGroup(resourceName: string | null): void {
    replaceState(
      // eslint-disable-next-line svelte/no-navigation-without-resolve -- urlWithParams() already returns a resolve()d path
      urlWithParams((p) => {
        if (resourceName) p.set('group', resourceName);
        else p.delete('group');
        p.delete('contact');
      }),
      page.state
    );
  }

  // ── CRUD ─────────────────────────────────────────────────────────────────
  function openCreate(): void {
    editingContact = null;
    editorOpen = true;
  }

  async function openEdit(contact: Contact): Promise<void> {
    if (!contact.resource_name) return;
    // Always re-read the detail: the list payload lacks memberships/note and
    // may carry a stale etag — the editor needs the freshest one for PUT.
    // Abort on failure instead of falling back to the shallow list row: the
    // editor's PUT fully replaces managed sections, so saving from partial
    // data would silently wipe groups and the note.
    try {
      editingContact = await api.contacts.get(contact.resource_name);
    } catch (e) {
      logger.error(e);
      if (httpStatusOf(e) === 403) {
        needsReconsent = true;
      } else {
        showNotification($t('contacts.detailLoadError'), 'error');
      }
      return;
    }
    editorOpen = true;
  }

  async function reloadEditingContact(): Promise<void> {
    // 409 conflict path — refetch so the editor remounts with a fresh etag.
    if (!editingContact?.resource_name) return;
    try {
      editingContact = await api.contacts.get(editingContact.resource_name);
    } catch (e) {
      logger.error(e);
      showNotification($t('contacts.detailLoadError'), 'error');
    }
  }

  function handleSaved(saved: Contact): void {
    editorOpen = false;
    editingContact = null;
    const idx = contacts.findIndex((c) => c.resource_name === saved.resource_name);
    if (idx >= 0) {
      // Merge over the list row — the detail payload is a superset.
      contacts[idx] = { ...contacts[idx], ...saved };
    } else if (
      !urlQ &&
      (!urlGroup || (saved.memberships ?? []).includes(urlGroup))
    ) {
      // Only surface the new row when it matches the active filters — under
      // an active search the contact may not belong to the result set.
      contacts = [saved, ...contacts];
    }
    if (selected?.resource_name === saved.resource_name) {
      selected = saved;
    }
    showNotification($t('contacts.saved'), 'success');
  }

  function askDelete(contact: Contact): void {
    deleteTarget = contact;
  }

  async function confirmDelete(): Promise<void> {
    const target = deleteTarget;
    if (!target?.resource_name) return;
    try {
      await api.contacts.remove(target.resource_name);
      contacts = contacts.filter((c) => c.resource_name !== target.resource_name);
      if (selected?.resource_name === target.resource_name) {
        // eslint-disable-next-line svelte/no-navigation-without-resolve -- urlWithParams() already returns a resolve()d path
        replaceState(urlWithParams((p) => p.delete('contact')), page.state);
        selected = null;
      }
      showNotification($t('contacts.deleted'), 'success');
    } catch (e) {
      logger.error(e);
      if (httpStatusOf(e) === 403) {
        needsReconsent = true;
      } else {
        showNotification($t('contacts.deleteError'), 'error');
      }
    } finally {
      deleteTarget = null;
    }
  }

  // ── Google connect ───────────────────────────────────────────────────────
  async function connectGoogle(): Promise<void> {
    if (connecting) return;
    connecting = true;
    connectHandle = startGoogleConnect({
      isReady: async () => {
        const s = await loadContactsStatus();
        return !!(s.connected && s.contacts_read !== false);
      },
    });
    const result = await connectHandle.done;
    connectHandle = null;
    connecting = false;
    if (result === 'connected') {
      needsReconsent = false;
      showNotification($t('contacts.connectedOk'), 'success');
      void loadGroups();
      // The list/detail effects refire automatically via $contactsStatus.
    } else if (result === 'timeout') {
      showNotification($t('contacts.connectTimeout'), 'error');
    } else if (result === 'error') {
      showNotification($t('contacts.connectError'), 'error');
    }
    // 'cancelled' → silent (component destroyed mid-flow)
  }

  // ── Lifecycle ────────────────────────────────────────────────────────────
  onMount(async () => {
    try {
      await loadContactsStatus();
    } catch (e) {
      logger.error(e);
      loadError = true;
      loading = false;
      return;
    }
    if (isConnected && canRead) {
      void loadGroups();
      // List/detail loads are driven by the $effects above once the store
      // publishes — no manual call needed here.
    } else {
      loading = false;
    }
  });

  onDestroy(() => {
    connectHandle?.cancel();
    if (searchDebounce) clearTimeout(searchDebounce);
  });
</script>

<div class="contacts-page">
  <div class="contacts-header">
    <div>
      <h3>{$t('contacts.title')}</h3>
      <span class="caption">{$t('contacts.subtitle')}</span>
    </div>
    <div class="contacts-actions">
      {#if isConnected && canRead}
        <button
          class="filter-chip"
          onclick={refresh}
          aria-label={$t('contacts.refresh')}
          title={$t('contacts.refresh')}
        >
          <RefreshCw size={13} />
        </button>
        {#if canWrite}
          <button class="filter-chip new-chip" onclick={openCreate}>
            <Plus size={13} /> {$t('contacts.new')}
          </button>
        {/if}
      {/if}
    </div>
  </div>

  {#if connecting}
    <div class="connect-banner caption">{$t('contacts.connecting')}</div>
  {/if}

  {#if needsReconsent}
    <div class="reconsent-banner">
      <span>{$t('contacts.reconsentHint')}</span>
      <button class="link-btn" onclick={connectGoogle} disabled={connecting}>
        {$t('contacts.reconnect')}
      </button>
    </div>
  {/if}

  {#if !$contactsStatus}
    <div class="loading-state caption">{$t('contacts.loading')}</div>
  {:else if !isConnected}
    <div class="empty-wrap">
      <EmptyState
        title={$t('contacts.notConnected')}
        message={$t('contacts.notConnectedHint')}
        actionLabel={$t('contacts.connectGoogle')}
        onAction={connectGoogle}
      >
        {#snippet icon()}<Users size={44} />{/snippet}
      </EmptyState>
    </div>
  {:else if !canRead}
    <div class="empty-wrap">
      <EmptyState
        title={$t('contacts.scopeMissing')}
        message={$t('contacts.scopeMissingHint')}
        actionLabel={$t('contacts.reconnect')}
        onAction={connectGoogle}
      >
        {#snippet icon()}<Settings size={44} />{/snippet}
      </EmptyState>
    </div>
  {:else}
    {#if readOnly}
      <div class="readonly-banner caption">
        {$t('contacts.readOnlyHint')}
        <button class="link-btn link-btn-ghost" onclick={connectGoogle} disabled={connecting}>
          {$t('contacts.reconnect')}
        </button>
      </div>
    {/if}

    <ContactsToolbar
      bind:value={searchInput}
      {groups}
      activeGroup={urlGroup}
      onSelectGroup={selectGroup}
    />

    {#if loading}
      <div class="loading-state caption">{$t('contacts.loading')}</div>
    {:else if loadError}
      <div class="empty-wrap">
        <EmptyState
          title={$t('contacts.loadError')}
          actionLabel={$t('common.retry')}
          onAction={() => {
            loading = true;
            void loadList(urlQ, urlGroup);
          }}
        >
          {#snippet icon()}<Users size={44} />{/snippet}
        </EmptyState>
      </div>
    {:else if contacts.length === 0}
      <div class="empty-wrap">
        <EmptyState
          title={urlQ ? $t('contacts.noResults') : $t('contacts.empty')}
          message={urlQ ? '' : $t('contacts.emptyHint')}
        >
          {#snippet icon()}<Users size={44} />{/snippet}
        </EmptyState>
      </div>
    {:else}
      <div class="contacts-layout">
        <ContactList
          {contacts}
          activeResourceName={urlContact}
          {nextPageToken}
          {loadingMore}
          onSelect={selectContact}
          onLoadMore={() => void loadList(urlQ, urlGroup, true)}
        />

        <ContactDetail
          contact={selected}
          loading={detailLoading}
          {groups}
          {canWrite}
          onEdit={(c) => void openEdit(c)}
          onDelete={askDelete}
        />
      </div>
    {/if}
  {/if}
</div>

{#if editorOpen}
  {#key editingContact}
    <ContactEditor
      open={editorOpen}
      contact={editingContact}
      {groups}
      onSaved={handleSaved}
      onReload={reloadEditingContact}
      onClose={() => {
        editorOpen = false;
        editingContact = null;
      }}
    />
  {/key}
{/if}

<ConfirmDialog
  open={deleteTarget !== null}
  title={$t('contacts.deleteTitle')}
  message={$t('contacts.deleteConfirm', {
    values: { name: deleteTarget ? contactDisplayName(deleteTarget) || $t('contacts.unnamed') : '' },
  })}
  confirmLabel={$t('contacts.delete')}
  danger={true}
  onConfirm={confirmDelete}
  onClose={() => {
    deleteTarget = null;
  }}
/>

<style>
  .contacts-page {
    display: flex;
    flex-direction: column;
    gap: 12px;
    max-width: 960px;
    margin: 0 auto;
    padding: 16px 8px;
  }

  .contacts-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
  }

  h3 {
    margin: 0;
    color: var(--text-primary);
  }

  .contacts-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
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
    transition: all var(--t-fast);
  }

  .filter-chip:hover {
    border-color: var(--accent);
    color: var(--text-primary);
  }

  .new-chip {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
  }

  .connect-banner,
  .reconsent-banner,
  .readonly-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
    font-size: 12px;
  }

  .reconsent-banner {
    border-color: var(--error, #ef4444);
  }

  .link-btn {
    background: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    padding: 5px 12px;
    border-radius: var(--r);
    font-size: 11px;
    cursor: pointer;
    font-family: var(--font-mono);
    white-space: nowrap;
  }

  .link-btn:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .link-btn-ghost {
    background: transparent;
    color: var(--accent);
    border: 1px solid var(--border);
  }

  .contacts-layout {
    display: grid;
    grid-template-columns: minmax(240px, 320px) 1fr;
    gap: 12px;
    align-items: start;
  }

  @media (max-width: 720px) {
    .contacts-layout {
      grid-template-columns: 1fr;
    }
  }

  .loading-state {
    text-align: center;
    padding: 24px 0;
    color: var(--text-muted);
  }

  .empty-wrap {
    padding: 24px 0;
  }
</style>
