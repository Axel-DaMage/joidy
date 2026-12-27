<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import {
    api,
    type EmailAccount,
    type GmailStatus,
    type GmailMessageSummary,
    type GmailMessage,
    type GmailSendInput,
  } from '$lib/api';
  import {
    loadGmailListCache,
    saveGmailListCache,
    loadGmailStatusCache,
    saveGmailStatusCache,
    sessionDetails,
    sessionHydration,
  } from '$lib/utils/gmailCache';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { openExternal } from '$lib/utils/openExternal';
  import {
    isGmailAuthError,
    parseAddress,
  } from '$lib/utils/gmail';
  import GmailMessageList from '$lib/components/gmail/GmailMessageList.svelte';
  import GmailMessageView from '$lib/components/gmail/GmailMessageView.svelte';
  import GmailComposeDialog from '$lib/components/gmail/GmailComposeDialog.svelte';
  import EmptyState from '$lib/components/EmptyState.svelte';
  import { t } from 'svelte-i18n';
  import { Search, Inbox, RefreshCw, Send, TriangleAlert } from '$lib/icons';

  // ── Gmail system labels exposed as filter chips ────────────────────────────
  const LABEL_FILTERS = [
    { id: 'INBOX', key: 'inbox' },
    { id: 'SENT', key: 'sent' },
    { id: 'IMPORTANT', key: 'important' },
    { id: 'UNREAD', key: 'unread' },
    { id: 'STARRED', key: 'starred' },
    { id: 'SPAM', key: 'spam' },
    { id: 'TRASH', key: 'trash' },
  ] as const;

  const PAGE_SIZE = 50;
  // The list endpoint returns stubs only (no subject/sender) — details are
  // hydrated in the background, capped to keep Gmail API quota sane.
  const HYDRATE_LIMIT = 30;
  const HYDRATE_CONCURRENCY = 4;

  // ── Connection status ──────────────────────────────────────────────────────
  let status = $state<GmailStatus | null>(null);
  let statusLoading = $state(true);
  let connecting = $state(false);
  let connectError = $state('');
  let connectPoll: ReturnType<typeof setInterval> | null = null;
  let connectTimeout: ReturnType<typeof setTimeout> | null = null;
  let destroyed = false;

  // ── Connected mailboxes (#1659) ────────────────────────────────────────────
  // selectedAccountId null = legacy shared Google connection path.
  let accounts = $state<EmailAccount[]>([]);
  let selectedAccountId = $state<number | null>(null);

  // ── Message list ───────────────────────────────────────────────────────────
  let messages = $state<GmailMessageSummary[]>([]);
  let nextPageToken = $state<string | null>(null);
  let totalEstimate = $state<number | null>(null);
  let listLoading = $state(false);
  let loadingMore = $state(false);
  let loadError = $state(false);
  let searchQuery = $state('');
  let labelFilter = $state<string>('INBOX');
  let debounceTimer: ReturnType<typeof setTimeout> | undefined;

  // ── Detail cache + hydration ───────────────────────────────────────────────
  // Session-scoped (#1948): hydrated sender/subject survive page remounts, so
  // re-entering the inbox paints rows instantly instead of showing "…" and
  // re-fetching details through the slow Gmail proxy.
  const details = sessionDetails;
  const detailInflight = sessionHydration.inflight;
  const hydrateQueue = sessionHydration.queue;
  let selected = $state<GmailMessage | null>(null);
  let detailLoading = $state(false);

  // ── Compose ────────────────────────────────────────────────────────────────
  let composeOpen = $state(false);
  let composePrefill = $state<{ to?: string; cc?: string; subject?: string; body?: string } | null>(null);
  let sending = $state(false);

  // ── Derived ────────────────────────────────────────────────────────────────
  const connected = $derived(status?.connected === true);
  // null capability = legacy token, unknown — attempt the call and let a 403
  // flip the UI into the reconnect state instead of pre-blocking.
  const canModify = $derived(status?.gmail_modify !== false);
  const canSend = $derived(status?.gmail_send !== false);
  const needsReconnect = $derived(
    connected &&
      (status?.gmail_read === false || status?.gmail_modify === false || status?.gmail_send === false)
  );
  const unreadInView = $derived(messages.filter((m) => m.label_ids?.includes('UNREAD')).length);

  // ── Status / OAuth ─────────────────────────────────────────────────────────
  async function loadAccounts(): Promise<void> {
    try {
      const list = await api.gmail.accounts.list();
      accounts = list;
      if (list.length === 0) {
        selectedAccountId = null;
      } else if (selectedAccountId === null || !list.some((a) => a.id === selectedAccountId)) {
        selectedAccountId = list[0].id;
      }
    } catch (e) {
      logger.error(e);
    }
  }

  async function loadStatus(autoRefresh = true): Promise<void> {
    try {
      status = await api.gmail.status(selectedAccountId ?? undefined);
      statusLoading = false;
      saveGmailStatusCache(selectedAccountId, status);
      // autoRefresh=false on the auth-error path: re-firing refreshList after
      // a 401 would just hit the same 401 and loop (list → status → list).
      if (status.connected && autoRefresh) void refreshList();
    } catch (e) {
      // A transient probe failure must not flip the page to "connect": keep
      // the last known (cached) status when we have one (#1948).
      logger.error(e);
      statusLoading = false;
    }
  }

  function pickAccount(accountId: number): void {
    if (selectedAccountId === accountId) return;
    selectedAccountId = accountId;
    selected = null;
    messages = [];
    nextPageToken = null;
    totalEstimate = null;
    details.clear();
    detailInflight.clear();
    hydrateQueue.length = 0;
    // Paint the new account's persisted list while its status/list revalidate (#1948).
    restoreCachedList();
    void loadStatus();
  }

  function accountChipLabel(account: EmailAccount): string {
    if (account.email_address && account.email_address !== '__pending__') {
      return account.display_name || account.email_address;
    }
    return account.display_name || $t('gmail.accounts.pending');
  }

  function stopConnectPolling(): void {
    if (connectPoll) {
      clearInterval(connectPoll);
      connectPoll = null;
    }
    if (connectTimeout) {
      clearTimeout(connectTimeout);
      connectTimeout = null;
    }
  }

  /** Connect/re-auth a mailbox through the email_accounts OAuth flow (#1659):
   * the grant lands on its own account row. A bumped row id or updated_at
   * signals the callback persisted (re-auth of an existing address updates
   * its row in place). */
  async function connectAccount(): Promise<void> {
    connecting = true;
    connectError = '';
    stopConnectPolling();
    try {
      const before = new Map(accounts.map((a) => [a.id, a.updated_at]));
      const { url } = await api.gmail.accounts.authUrl();
      await openExternal(url);
      connectPoll = setInterval(async () => {
        if (destroyed) return;
        try {
          const list = await api.gmail.accounts.list();
          const added = list.find((a) => !before.has(a.id));
          const refreshed = list.find((a) => before.has(a.id) && a.updated_at !== before.get(a.id));
          if (added || refreshed) {
            accounts = list;
            if (added) selectedAccountId = added.id;
            else if (refreshed) selectedAccountId = refreshed.id;
            stopConnectPolling();
            connecting = false;
            showNotification($t('gmail.connectOk'), 'success');
            await loadStatus();
          }
        } catch {
          /* transient poll failure — keep waiting */
        }
      }, 3000);
      connectTimeout = setTimeout(() => {
        stopConnectPolling();
        connecting = false;
        if (!destroyed) connectError = $t('gmail.connectTimeout');
      }, 300000);
    } catch (e) {
      logger.error(e);
      connectError = $t('gmail.connectError');
      connecting = false;
    }
  }

  /** Inline Google OAuth connect — same popup+poll pattern as SettingsGoogle.
   * Legacy first-connect path when no email_accounts row exists yet. */
  async function connectGoogle(): Promise<void> {
    if (accounts.length > 0) {
      // Account-scoped world: route every connect through the mailbox flow.
      return connectAccount();
    }
    connecting = true;
    connectError = '';
    stopConnectPolling();
    try {
      const { url } = await api.google.authUrl();
      await openExternal(url);
      connectPoll = setInterval(async () => {
        if (destroyed) return;
        try {
          const s = await api.gmail.status();
          status = s;
          if (s.connected) {
            stopConnectPolling();
            connecting = false;
            showNotification($t('gmail.connectOk'), 'success');
            await loadAccounts();
            await refreshList();
          }
        } catch {
          /* transient poll failure — keep waiting */
        }
      }, 3000);
      connectTimeout = setTimeout(() => {
        stopConnectPolling();
        connecting = false;
        if (!connected && !destroyed) connectError = $t('gmail.connectTimeout');
      }, 300000);
    } catch (e) {
      logger.error(e);
      connectError = $t('gmail.connectError');
      connecting = false;
    }
  }

  function openSettings(): void {
    window.dispatchEvent(new CustomEvent('joidy:open-settings'));
  }

  // ── List ───────────────────────────────────────────────────────────────────
  async function refreshList(append = false): Promise<void> {
    if (!connected) return;
    if (append) loadingMore = true;
    else {
      listLoading = true;
      loadError = false;
    }
    try {
      const page = await api.gmail.list({
        q: searchQuery.trim() || undefined,
        labelIds: labelFilter ? [labelFilter] : undefined,
        maxResults: PAGE_SIZE,
        pageToken: append ? nextPageToken : undefined,
        accountId: selectedAccountId ?? undefined,
      });
      messages = append ? [...messages, ...page.messages] : page.messages;
      nextPageToken = page.next_page_token;
      if (!append) {
        totalEstimate = page.result_size_estimate ?? null;
        // Drop queued hydration ids for rows that just left the view.
        hydrateQueue.length = 0;
        // Persist the fresh first page for the next visit (#1948). Appends and
        // searches are not cached: a partial token/page would skip messages.
        if (!searchQuery.trim()) {
          saveGmailListCache({
            accountId: selectedAccountId,
            labelFilter,
            messages: page.messages,
            nextPageToken: page.next_page_token,
            totalEstimate,
            ts: Date.now(),
          });
        }
      }
      scheduleHydration();
    } catch (e) {
      logger.error(e);
      if (isGmailAuthError(e)) {
        // Force a status re-check — scopes may have been revoked.
        void loadStatus(false);
      }
      if (!append && messages.length === 0) loadError = true;
      else showNotification($t('gmail.loadError'), 'error');
    } finally {
      listLoading = false;
      loadingMore = false;
    }
  }

  /** Paint the persisted list for the current account+label, if any (#1948).
   * Search results are never cached — they change with every keystroke. */
  function restoreCachedList(): void {
    if (searchQuery.trim()) return;
    const cached = loadGmailListCache(selectedAccountId, labelFilter);
    if (!cached) return;
    messages = cached.messages;
    nextPageToken = cached.nextPageToken;
    totalEstimate = cached.totalEstimate;
    scheduleHydration();
  }

  function onSearchInput(): void {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => void refreshList(), 300);
  }

  function pickLabel(labelId: string): void {
    if (labelFilter === labelId) return;
    labelFilter = labelId;
    selected = null;
    void refreshList();
  }

  // ── Detail hydration (subject/sender are not in list stubs) ────────────────
  function scheduleHydration(): void {
    const pending = messages
      .filter((m) => m.id && !details.has(m.id) && !detailInflight.has(m.id))
      .slice(0, HYDRATE_LIMIT)
      .map((m) => m.id as string);
    hydrateQueue.push(...pending);
    void pumpHydration();
  }

  async function pumpHydration(): Promise<void> {
    while (hydrateQueue.length > 0 && sessionHydration.active < HYDRATE_CONCURRENCY) {
      const id = hydrateQueue.shift();
      if (!id || details.has(id) || detailInflight.has(id)) continue;
      detailInflight.add(id);
      sessionHydration.active++;
      api
        .gmail.get(id, selectedAccountId ?? undefined)
        .then((msg) => {
          details.set(id, msg);
        })
        .catch((e) => {
          /* hydration is best-effort — the row keeps its snippet. On an
             auth failure every queued detail 403s the same way, so drain
             the queue and re-check status instead of spamming 30 requests
             that leave sender cells stuck on "…". */
          if (isGmailAuthError(e)) {
            hydrateQueue.length = 0;
            void loadStatus(false);
          }
        })
        .finally(() => {
          detailInflight.delete(id);
          sessionHydration.active--;
          void pumpHydration();
        });
    }
  }

  async function openMessage(message: GmailMessageSummary): Promise<void> {
    if (!message.id) return;
    const cached = details.get(message.id);
    if (cached) {
      selected = cached;
      if (canModify && cached.label_ids?.includes('UNREAD')) {
        void markReadSilent(message.id);
      }
      return;
    }
    detailLoading = true;
    try {
      const msg = await api.gmail.get(message.id, selectedAccountId ?? undefined);
      details.set(message.id, msg);
      selected = msg;
      // Gmail marks opened mail as read — mirror that when we may modify.
      if (canModify && msg.label_ids?.includes('UNREAD')) {
        void markReadSilent(message.id);
      }
    } catch (e) {
      logger.error(e);
      if (isGmailAuthError(e)) void loadStatus(false);
      else showNotification($t('gmail.loadError'), 'error');
    } finally {
      detailLoading = false;
    }
  }

  function closeMessage(): void {
    selected = null;
  }

  async function markReadSilent(id: string): Promise<void> {
    try {
      const res = await api.gmail.read(id, selectedAccountId ?? undefined);
      applyLabels(id, res.label_ids ?? []);
      if (selected?.id === id) {
        selected = { ...selected, label_ids: res.label_ids ?? [] };
      }
    } catch {
      /* non-fatal — the message simply stays unread */
    }
  }

  // ── Label actions ──────────────────────────────────────────────────────────
  function applyLabels(id: string, labelIds: string[]): void {
    messages = messages.map((m) => (m.id === id ? { ...m, label_ids: labelIds } : m));
    const cached = details.get(id);
    if (cached) details.set(id, { ...cached, label_ids: labelIds });
  }

  async function runLabelAction(
    message: GmailMessageSummary | GmailMessage,
    action: 'archive' | 'trash' | 'untrash' | 'read' | 'unread'
  ): Promise<void> {
    const id = message.id;
    if (!id || !canModify) return;
    try {
      const res = await api.gmail[action](id, selectedAccountId ?? undefined);
      applyLabels(id, res.label_ids ?? []);
      if (selected?.id === id) {
        selected = { ...selected, label_ids: res.label_ids ?? [] };
      }
      // archive/trash/untrash change set membership — refresh the list so the
      // row appears/disappears exactly like Gmail would.
      if (action !== 'read' && action !== 'unread') void refreshList();
    } catch (e) {
      logger.error(e);
      if (isGmailAuthError(e)) void loadStatus(false);
      showNotification($t('gmail.actionError'), 'error');
    }
  }

  function toggleRead(message: GmailMessageSummary | GmailMessage): void {
    const unread = message.label_ids?.includes('UNREAD');
    void runLabelAction(message, unread ? 'read' : 'unread');
  }

  // ── Compose / send ─────────────────────────────────────────────────────────
  function openCompose(prefill: { to?: string; cc?: string; subject?: string; body?: string } | null = null): void {
    composePrefill = prefill;
    composeOpen = true;
  }

  function replyTo(message: GmailMessage): void {
    const from = parseAddress(message.headers?.from);
    const subject = message.headers?.subject || '';
    openCompose({
      to: from.email,
      subject: subject.toLowerCase().startsWith('re:') ? subject : `Re: ${subject}`,
    });
  }

  async function handleSend(payload: GmailSendInput): Promise<void> {
    if (sending) return;
    sending = true;
    try {
      await api.gmail.send(payload, selectedAccountId ?? undefined);
      showNotification($t('gmail.sendOk'), 'success');
      composeOpen = false;
      composePrefill = null;
      void refreshList();
    } catch (e) {
      logger.error(e);
      if (isGmailAuthError(e)) void loadStatus(false);
      showNotification($t('gmail.sendError'), 'error');
    } finally {
      sending = false;
    }
  }

  // ── Lifecycle ──────────────────────────────────────────────────────────────
  onMount(async () => {
    // Accounts first — they decide which credential path status/list use.
    await loadAccounts();
    // Stale-while-revalidate (#1948): paint the last known status/list right
    // away so re-entering the inbox never shows an empty page, then let
    // loadStatus → refreshList revalidate everything in the background.
    const cachedStatus = loadGmailStatusCache(selectedAccountId);
    if (cachedStatus) {
      status = cachedStatus;
      statusLoading = false;
    }
    restoreCachedList();
    void loadStatus();
  });

  onDestroy(() => {
    destroyed = true;
    stopConnectPolling();
    clearTimeout(debounceTimer);
  });
</script>

<div class="gmail-page">
  <div class="gmail-header">
    <div class="gmail-actions">
      {#if connected && canSend}
        <button class="compose-btn" onclick={() => openCompose()}>
          <Send size={13} /> {$t('gmail.compose')}
        </button>
      {/if}
      <button class="filter-chip refresh" onclick={() => void refreshList()} aria-label={$t('gmail.refresh')}>
        <RefreshCw size={13} />
      </button>
    </div>
  </div>

  {#if statusLoading}
    <div class="loading-state caption">{$t('gmail.loading')}</div>
  {:else if !connected}
    <div class="empty-wrap">
      <EmptyState
        title={$t('gmail.connectTitle')}
        message={connectError || $t('gmail.connectHint')}
        actionLabel={connecting ? $t('gmail.connecting') : $t('gmail.connectCta')}
        onAction={() => void connectGoogle()}
      >
        {#snippet icon()}<Inbox size={44} />{/snippet}
      </EmptyState>
      <div class="connect-secondary">
        <button class="filter-chip" onclick={openSettings}>{$t('gmail.openSettings')}</button>
      </div>
    </div>
  {:else}
    {#if needsReconnect}
      <div class="reconnect-banner" role="alert">
        <TriangleAlert size={15} />
        <span>{$t('gmail.scopeWarning')}</span>
        <button class="filter-chip" onclick={() => void connectAccount()} disabled={connecting}>
          {connecting ? $t('gmail.connecting') : $t('gmail.reconnect')}
        </button>
      </div>
    {/if}

    {#if accounts.length > 0}
      <div class="account-chips">
        {#each accounts as account (account.id)}
          <button
            class="filter-chip"
            class:active={selectedAccountId === account.id}
            onclick={() => pickAccount(account.id)}
          >
            {accountChipLabel(account)}
          </button>
        {/each}
        <button class="filter-chip add-account" onclick={() => void connectAccount()} disabled={connecting}>
          + {$t('gmail.accounts.add')}
        </button>
      </div>
    {/if}

    <div class="gmail-filters">
      <div class="search-wrap">
        <Search size={15} />
        <input
          class="search-input"
          type="text"
          placeholder={$t('gmail.searchPlaceholder')}
          aria-label={$t('gmail.searchPlaceholder')}
          bind:value={searchQuery}
          oninput={onSearchInput}
        />
      </div>
      <div class="label-chips">
        {#each LABEL_FILTERS as label (label.id)}
          <button
            class="filter-chip"
            class:active={labelFilter === label.id}
            onclick={() => pickLabel(label.id)}
          >
            {$t(`gmail.labels.${label.key}`)}
            {#if label.id === 'UNREAD' && unreadInView > 0}
              <span class="unread-count">{unreadInView}</span>
            {/if}
          </button>
        {/each}
      </div>
    </div>

    {#if selected}
      <GmailMessageView
        message={selected}
        {canModify}
        {canSend}
        loading={detailLoading}
        onBack={closeMessage}
        onArchive={(m) => void runLabelAction(m, 'archive')}
        onTrash={(m) => void runLabelAction(m, 'trash')}
        onUntrash={(m) => void runLabelAction(m, 'untrash')}
        onToggleRead={toggleRead}
        onReply={replyTo}
      />
    {:else if detailLoading}
      <div class="loading-state caption">{$t('gmail.loading')}</div>
    {:else if listLoading && messages.length === 0}
      <div class="loading-state caption">{$t('gmail.loading')}</div>
    {:else if loadError}
      <div class="empty-wrap">
        <EmptyState
          title={$t('gmail.loadError')}
          actionLabel={$t('common.retry')}
          onAction={() => {
            void refreshList();
          }}
        >
          {#snippet icon()}<RefreshCw size={44} />{/snippet}
        </EmptyState>
      </div>
    {:else if messages.length === 0}
      <div class="empty-wrap">
        <EmptyState
          title={searchQuery.trim() ? $t('gmail.noResults') : $t('gmail.empty')}
          message={searchQuery.trim() ? '' : $t('gmail.emptyHint')}
        >
          {#snippet icon()}<Inbox size={44} />{/snippet}
        </EmptyState>
      </div>
    {:else}
      <GmailMessageList
        {messages}
        {details}
        {canModify}
        {labelFilter}
        onOpen={(m) => void openMessage(m)}
        onArchive={(m) => void runLabelAction(m, 'archive')}
        onTrash={(m) => void runLabelAction(m, 'trash')}
        onUntrash={(m) => void runLabelAction(m, 'untrash')}
        onToggleRead={toggleRead}
      />
      {#if nextPageToken}
        <div class="load-more">
          <button class="filter-chip" onclick={() => void refreshList(true)} disabled={loadingMore}>
            {loadingMore ? $t('gmail.loading') : $t('gmail.loadMore')}
          </button>
        </div>
      {/if}
      {#if totalEstimate != null && totalEstimate > messages.length}
        <div class="caption more-hint">
          {$t('gmail.showingCount', { values: { shown: messages.length, total: totalEstimate } })}
        </div>
      {/if}
    {/if}
  {/if}
</div>

<GmailComposeDialog
  open={composeOpen}
  prefill={composePrefill}
  {sending}
  onClose={() => {
    composeOpen = false;
    composePrefill = null;
  }}
  onSend={(payload) => void handleSend(payload)}
/>

<style>
  /* Outer view spacing standard: the body uses padding: var(--s3). Width is
     responsive — capped at 1200px so the reader stays readable on ultrawide. */
  .gmail-page {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    width: 100%;
    max-width: min(1200px, 100%);
    margin: 0 auto;
    padding: var(--s3);
    flex: 1;
    min-height: 0;
    box-sizing: border-box;
    overflow-y: auto;
  }

  .gmail-header {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 12px;
    flex-shrink: 0;
  }

  .gmail-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }

  .compose-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 12px;
    border: none;
    border-radius: var(--r-full);
    background: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }

  .compose-btn:hover {
    opacity: 0.9;
  }

  .filter-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s ease;
    white-space: nowrap;
    flex-shrink: 0;
  }

  .filter-chip:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--text-primary);
  }

  .filter-chip:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .filter-chip.active {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
  }

  .unread-count {
    background: var(--xp, #c8a96e);
    color: var(--xp-contrast-text, var(--bg));
    border-radius: var(--r-full);
    font-size: 10px;
    font-weight: 700;
    padding: 0 6px;
  }

  /* Chip rows scroll instead of wrapping (pattern: .header-tabs / .gf-group) —
     chip labels must never split across two lines inside a chip. */
  .account-chips {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    scrollbar-width: none;
    flex-shrink: 0;
  }

  .account-chips::-webkit-scrollbar {
    display: none;
  }

  .add-account {
    border-style: dashed;
  }

  .gmail-filters {
    display: flex;
    flex-direction: column;
    gap: 8px;
    flex-shrink: 0;
  }

  .search-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r-lg);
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

  .label-chips {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    scrollbar-width: none;
  }

  .label-chips::-webkit-scrollbar {
    display: none;
  }

  .reconnect-banner {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 14px;
    border: 1px solid var(--xp, #c8a96e);
    border-radius: var(--r);
    background: color-mix(in srgb, var(--xp, #c8a96e) 10%, transparent);
    color: var(--text-primary);
    font-size: 12px;
    flex-shrink: 0;
  }

  .reconnect-banner span {
    flex: 1;
  }

  .loading-state {
    text-align: center;
    padding: 24px 0;
    color: var(--text-muted);
  }

  .empty-wrap {
    padding: 24px 0;
  }

  .connect-secondary {
    display: flex;
    justify-content: center;
    margin-top: -12px;
  }

  .load-more {
    display: flex;
    justify-content: center;
    flex-shrink: 0;
  }

  .more-hint {
    text-align: center;
    color: var(--text-muted);
    flex-shrink: 0;
  }
</style>
