<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import {
    api,
    type EmailAccount,
    type GmailLabel,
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
  import { loadPref, savePref } from '$lib/utils/persistedState';
  import {
    isGmailAuthError,
    parseAddress,
  } from '$lib/utils/gmail';
  import GmailSidebar, { ALL_MAIL_ID } from '$lib/components/gmail/GmailSidebar.svelte';
  import GmailMessageList from '$lib/components/gmail/GmailMessageList.svelte';
  import GmailMessageView from '$lib/components/gmail/GmailMessageView.svelte';
  import GmailComposeDialog from '$lib/components/gmail/GmailComposeDialog.svelte';
  import GmailComposeDock from '$lib/components/gmail/GmailComposeDock.svelte';
  import EmptyState from '$lib/components/EmptyState.svelte';
  import { t } from 'svelte-i18n';
  import {
    Search,
    Inbox,
    RefreshCw,
    Send,
    TriangleAlert,
    List,
    MailOpen,
    Archive,
    Trash2,
    ArchiveRestore,
    X,
  } from '$lib/icons';

  const PAGE_SIZE = 50;
  // The list endpoint returns stubs only (no subject/sender) — details are
  // hydrated in the background, capped to keep Gmail API quota sane.
  const HYDRATE_LIMIT = 30;
  const HYDRATE_CONCURRENCY = 4;
  // Bulk actions run in small parallel batches — Gmail quota is per-second,
  // and 50 concurrent modify calls would trip rate limits.
  const BULK_CONCURRENCY = 5;
  // Below this width the rail becomes a drawer and the reader goes
  // full-screen (#2090 mobile fallbacks).
  const NARROW_QUERY = '(max-width: 900px)';

  // Rail resize bounds (notes .list-panel / .resize-handle pattern).
  const RAIL_MIN_W = 180;
  const RAIL_MAX_W = 320;
  const RAIL_DEFAULT_W = 224;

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

  // ── Layout ─────────────────────────────────────────────────────────────────
  let railWidth = $state(RAIL_DEFAULT_W);
  let dragging = $state(false);
  let railOpen = $state(false); // mobile drawer
  let isNarrow = $state(false);
  let narrowMq: MediaQueryList | null = null;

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

  // ── Mailbox labels (rail counters + user labels, #2090) ────────────────────
  // The /labels endpoint does not exist on older backends — a 404/501 keeps
  // labelsSupported=false and the rail falls back to system labels only.
  let mailboxLabels = $state<GmailLabel[]>([]);
  let labelsSupported = $state(true);

  // ── Detail cache + hydration ───────────────────────────────────────────────
  // Session-scoped (#1948): hydrated sender/subject survive page remounts, so
  // re-entering the inbox paints rows instantly instead of showing skeleton
  // rows and re-fetching details through the slow Gmail proxy.
  const details = sessionDetails;
  const detailInflight = sessionHydration.inflight;
  const hydrateQueue = sessionHydration.queue;
  let selected = $state<GmailMessage | null>(null);
  let detailLoading = $state(false);

  // ── Selection / bulk actions (#2090) ───────────────────────────────────────
  const checkedIds = new SvelteSet<string>();
  let bulkBusy = $state(false);

  // ── Star mutation (workstream B) ───────────────────────────────────────────
  // Present on this codebase's backend; older deployments answer 404/501 and
  // the star control degrades to a passive glyph.
  let starSupported = $state(true);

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
  const userLabels = $derived(mailboxLabels.filter((l) => l.type === 'user' && l.id));
  const unreadByLabel = $derived.by(() => {
    const map: Record<string, number> = {};
    for (const l of mailboxLabels) {
      if (l.id && typeof l.messages_unread === 'number') map[l.id] = l.messages_unread;
    }
    return map;
  });
  const inTrash = $derived(labelFilter === 'TRASH');
  const allChecked = $derived(
    messages.length > 0 && messages.every((m) => m.id != null && checkedIds.has(m.id))
  );
  const someChecked = $derived(
    !allChecked && messages.some((m) => m.id != null && checkedIds.has(m.id))
  );

  /** true when an api.gmail call failed because the endpoint doesn't exist on
   *  this backend (404/501) — degrade the control instead of erroring. */
  function isMissingEndpoint(error: unknown): boolean {
    const message = error instanceof Error ? error.message : String(error ?? '');
    return /→\s*(404|501)\b/.test(message);
  }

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
      // Persist the resolved selection so the next mount can key the
      // stale-while-revalidate caches before accounts finish loading.
      savePref('gmail', 'accountId', selectedAccountId);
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
      if (status.connected && autoRefresh) {
        void refreshList();
        void loadLabels();
      }
    } catch (e) {
      // A transient probe failure must not flip the page to "connect": keep
      // the last known (cached) status when we have one (#1948).
      logger.error(e);
      statusLoading = false;
    }
  }

  function pickAccount(accountId: number): void {
    railOpen = false;
    if (selectedAccountId === accountId) return;
    selectedAccountId = accountId;
    savePref('gmail', 'accountId', accountId);
    selected = null;
    messages = [];
    nextPageToken = null;
    totalEstimate = null;
    checkedIds.clear();
    mailboxLabels = [];
    details.clear();
    detailInflight.clear();
    hydrateQueue.length = 0;
    // Paint the new account's persisted list while its status/list revalidate (#1948).
    restoreCachedList();
    void loadStatus();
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
            await loadLabels();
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

  // ── Labels (rail data, #2090) ──────────────────────────────────────────────
  async function loadLabels(): Promise<void> {
    if (!labelsSupported) return;
    try {
      mailboxLabels = await api.gmail.labels(selectedAccountId ?? undefined);
    } catch (e) {
      if (isMissingEndpoint(e)) {
        // Older backend — hide user labels and unread counters.
        labelsSupported = false;
        mailboxLabels = [];
        return;
      }
      if (isGmailAuthError(e)) void loadStatus(false);
      logger.error(e);
    }
  }

  // ── List ───────────────────────────────────────────────────────────────────
  /** "All mail" is a no-filter list; any other id goes through label_ids. */
  function listLabelIds(): string[] | undefined {
    return labelFilter === ALL_MAIL_ID ? undefined : [labelFilter];
  }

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
        labelIds: listLabelIds(),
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
        // Rows that left the view can't stay selected.
        pruneSelection();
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
    railOpen = false;
    if (labelFilter === labelId) return;
    labelFilter = labelId;
    selected = null;
    checkedIds.clear();
    // Paint this label's persisted first page while it revalidates (#1948).
    messages = [];
    nextPageToken = null;
    totalEstimate = null;
    restoreCachedList();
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
             that leave sender cells stuck on skeleton rows. */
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

  // ── Star (workstream B) ────────────────────────────────────────────────────
  async function toggleStar(message: GmailMessageSummary | GmailMessage): Promise<void> {
    const id = message.id;
    if (!id || !canModify || !starSupported) return;
    const wasStarred = message.label_ids?.includes('STARRED') ?? false;
    const before = [...(message.label_ids ?? [])];
    // Optimistic paint — the row flips instantly like Gmail's star.
    applyLabels(
      id,
      wasStarred ? before.filter((l) => l !== 'STARRED') : [...before, 'STARRED']
    );
    try {
      const res = await api.gmail[wasStarred ? 'unstar' : 'star'](
        id,
        selectedAccountId ?? undefined
      );
      applyLabels(id, res.label_ids ?? []);
      if (selected?.id === id) {
        selected = { ...selected, label_ids: res.label_ids ?? [] };
      }
    } catch (e) {
      applyLabels(id, before);
      if (selected?.id === id) selected = { ...selected, label_ids: before };
      if (isMissingEndpoint(e)) {
        // Older backend without the star endpoint — degrade to passive glyph.
        starSupported = false;
        return;
      }
      logger.error(e);
      if (isGmailAuthError(e)) void loadStatus(false);
      else showNotification($t('gmail.actionError'), 'error');
    }
  }

  // ── Selection / bulk (#2090) ───────────────────────────────────────────────
  function pruneSelection(): void {
    const live = new Set(messages.map((m) => m.id));
    for (const id of [...checkedIds]) {
      if (!live.has(id)) checkedIds.delete(id);
    }
  }

  function toggleCheck(message: GmailMessageSummary): void {
    if (!message.id) return;
    if (checkedIds.has(message.id)) checkedIds.delete(message.id);
    else checkedIds.add(message.id);
  }

  function toggleCheckAll(): void {
    if (allChecked) {
      checkedIds.clear();
    } else {
      for (const m of messages) if (m.id) checkedIds.add(m.id);
    }
  }

  function clearSelection(): void {
    checkedIds.clear();
  }

  async function runBulkAction(action: 'archive' | 'trash' | 'untrash' | 'read' | 'unread'): Promise<void> {
    if (!canModify || bulkBusy) return;
    const ids = [...checkedIds];
    if (!ids.length) return;
    bulkBusy = true;
    let failures = 0;
    try {
      for (let i = 0; i < ids.length; i += BULK_CONCURRENCY) {
        const batch = ids.slice(i, i + BULK_CONCURRENCY);
        const results = await Promise.allSettled(
          batch.map((id) => api.gmail[action](id, selectedAccountId ?? undefined))
        );
        results.forEach((res, j) => {
          const id = batch[j];
          if (res.status === 'fulfilled') {
            applyLabels(id, res.value.label_ids ?? []);
            if (selected?.id === id) selected = { ...selected, label_ids: res.value.label_ids ?? [] };
          } else {
            failures++;
            if (isGmailAuthError(res.reason)) void loadStatus(false);
          }
        });
      }
      if (failures) showNotification($t('gmail.actionError'), 'error');
      checkedIds.clear();
      // Membership-changing actions re-shape the list — re-sync like Gmail.
      if (action !== 'read' && action !== 'unread') void refreshList();
      void loadLabels();
    } finally {
      bulkBusy = false;
    }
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

  /** Client-side forward: reuses the already-fetched plain-text body as a
   *  quoted block — no threading headers until the backend ships them (#2090). */
  function forwardMessage(message: GmailMessage): void {
    const subject = message.headers?.subject || '';
    const quoted = (message.body_text || '')
      .split('\n')
      .map((line) => `> ${line}`)
      .join('\n');
    const header = [
      '',
      '',
      `${$t('gmail.forwardedHeader')}:`,
      `${$t('gmail.from')}: ${message.headers?.from || '—'}`,
      `${$t('gmail.dateLabel')}: ${message.headers?.date || ''}`,
      `${$t('gmail.subject')}: ${subject}`,
      '',
    ].join('\n');
    openCompose({
      subject: subject.toLowerCase().startsWith('fwd:') ? subject : `Fwd: ${subject}`,
      body: quoted ? `${header}${quoted}` : undefined,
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

  // ── Rail resize (notes .resize-handle pattern) ─────────────────────────────
  function startResize(e: MouseEvent) {
    e.preventDefault();
    dragging = true;
    const startX = e.clientX;
    const startW = railWidth;
    function onMove(ev: MouseEvent) {
      railWidth = Math.max(RAIL_MIN_W, Math.min(RAIL_MAX_W, startW + (ev.clientX - startX)));
    }
    function onUp() {
      dragging = false;
      savePref('gmail', 'railWidth', railWidth);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    }
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }

  // Keyboard resize (APG window-splitter pattern, same as notes #1268).
  function handleSeparatorKeydown(e: KeyboardEvent) {
    const step = e.shiftKey ? 50 : 10;
    let next: number | null = null;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = railWidth - step;
    else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = railWidth + step;
    else if (e.key === 'Home') next = RAIL_MIN_W;
    else if (e.key === 'End') next = RAIL_MAX_W;
    if (next === null) return;
    e.preventDefault();
    railWidth = Math.max(RAIL_MIN_W, Math.min(RAIL_MAX_W, next));
    savePref('gmail', 'railWidth', railWidth);
  }

  // ── Keyboard shortcuts (stretch, #2090): e archive · Del trash · r reply ·
  //    c compose · Esc close. Skipped while typing or composing. ──────────────
  function isEditableTarget(target: EventTarget | null): boolean {
    if (!(target instanceof HTMLElement)) return false;
    const tag = target.tagName;
    return (
      tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
    );
  }

  function onGlobalKeydown(e: KeyboardEvent): void {
    if (!connected || isEditableTarget(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'Escape') {
      if (composeOpen) {
        composeOpen = false;
        composePrefill = null;
      } else if (checkedIds.size > 0) {
        clearSelection();
      } else if (selected) {
        closeMessage();
      } else if (railOpen) {
        railOpen = false;
      }
      return;
    }
    if (composeOpen) return;
    switch (e.key) {
      case 'c':
        if (canSend) {
          e.preventDefault();
          openCompose();
        }
        break;
      case 'e':
        if (canModify) {
          e.preventDefault();
          if (checkedIds.size > 0) void runBulkAction('archive');
          else if (selected) void runLabelAction(selected, 'archive');
        }
        break;
      case 'Delete':
      case 'Backspace':
      case '#':
        if (canModify) {
          e.preventDefault();
          if (checkedIds.size > 0) void runBulkAction('trash');
          else if (selected) void runLabelAction(selected, 'trash');
        }
        break;
      case 'r':
        if (canSend && selected) {
          e.preventDefault();
          replyTo(selected);
        }
        break;
    }
  }

  function onNarrowChange(e: MediaQueryListEvent): void {
    isNarrow = e.matches;
    if (!e.matches) railOpen = false;
  }

  /** Paint the persisted status/list for the current account synchronously
   * (#1948). With no cached status the loading spinner stays up; with one,
   * the last known state is on screen before any network round-trip. */
  function paintCachedState(): void {
    const cachedStatus = loadGmailStatusCache(selectedAccountId);
    status = cachedStatus;
    statusLoading = cachedStatus === null;
    restoreCachedList();
  }

  // ── Lifecycle ──────────────────────────────────────────────────────────────
  onMount(() => {
    const savedWidth = loadPref<number | undefined>('gmail', 'railWidth', undefined, {
      isValid: (v) => Number.isFinite(Number(v)),
    });
    if (savedWidth !== undefined) {
      railWidth = Math.max(RAIL_MIN_W, Math.min(RAIL_MAX_W, Number(savedWidth)));
    }

    narrowMq = window.matchMedia(NARROW_QUERY);
    isNarrow = narrowMq.matches;
    narrowMq.addEventListener('change', onNarrowChange);
    window.addEventListener('keydown', onGlobalKeydown);

    // Restore the last account selection first so the caches below key
    // correctly — accounts resolve asynchronously and may still override it.
    const savedAccountId = loadPref<number | null>('gmail', 'accountId', null, {
      isValid: (v) => v === null || Number.isFinite(v),
    });
    if (savedAccountId !== null) selectedAccountId = savedAccountId;
    // Stale-while-revalidate (#1948): paint the last known status/list right
    // away — BEFORE awaiting loadAccounts — so re-entering the inbox never
    // shows a loading flash, then let loadStatus → refreshList revalidate.
    paintCachedState();
    void loadAccounts().then(() => {
      // Account resolution may have switched selectedAccountId (removed
      // account, first-ever visit) — repaint caches for the real account.
      if (selectedAccountId !== savedAccountId) paintCachedState();
      void loadStatus();
    });
  });

  onDestroy(() => {
    destroyed = true;
    stopConnectPolling();
    clearTimeout(debounceTimer);
    narrowMq?.removeEventListener('change', onNarrowChange);
    window.removeEventListener('keydown', onGlobalKeydown);
  });
</script>

<div class={['gmail-page', { dragging }]} style="--rail-w: {railWidth}px">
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
        <button class="btn-ghost" onclick={openSettings}>{$t('gmail.openSettings')}</button>
      </div>
    </div>
  {:else}
    <!-- ── Region 1: mailbox rail ──────────────────────────────────────────── -->
    {#if railOpen}
      <button
        class="rail-scrim"
        aria-label={$t('gmail.closeRail')}
        onclick={() => (railOpen = false)}
      ></button>
    {/if}
    <div class={['rail-wrap', { open: railOpen }]}>
      <GmailSidebar
        {accounts}
        {selectedAccountId}
        {unreadByLabel}
        {userLabels}
        activeLabel={labelFilter}
        {connecting}
        onPickAccount={pickAccount}
        onAddAccount={() => void connectAccount()}
        onPickLabel={pickLabel}
      />
    </div>

    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div
      class="resize-handle"
      role="separator"
      aria-orientation="vertical"
      aria-label={$t('gmail.resizeRail')}
      aria-valuenow={Math.round(railWidth)}
      aria-valuemin={RAIL_MIN_W}
      aria-valuemax={RAIL_MAX_W}
      tabindex="0"
      onmousedown={startResize}
      onkeydown={handleSeparatorKeydown}
    ></div>

    <!-- ── Regions 2+3: message list + reading pane ────────────────────────── -->
    <div class="gmail-main">
      {#if needsReconnect}
        <div class="reconnect-banner" role="alert">
          <TriangleAlert size={15} />
          <span>{$t('gmail.scopeWarning')}</span>
          <button class="banner-btn" onclick={() => void connectAccount()} disabled={connecting}>
            {connecting ? $t('gmail.connecting') : $t('gmail.reconnect')}
          </button>
        </div>
      {/if}

      <div class="gmail-toolbar">
        <button
          class="tool-btn menu-btn"
          onclick={() => (railOpen = true)}
          aria-label={$t('gmail.openRail')}
        >
          <List size={15} />
        </button>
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
        <button
          class="tool-btn"
          onclick={() => {
            void refreshList();
            void loadLabels();
          }}
          aria-label={$t('gmail.refresh')}
          title={$t('gmail.refresh')}
        >
          <RefreshCw size={15} />
        </button>
        {#if canSend}
          <button class="compose-btn" onclick={() => openCompose()}>
            <Send size={13} /> {$t('gmail.compose')}
          </button>
        {/if}
      </div>

      <div class={['gmail-body', { 'reader-open': !!selected }]}>
        <section class="list-col" aria-label={$t('gmail.rail.labels')}>
          {#if canModify}
            <div class="list-head">
              <label class="check-all">
                <input
                  type="checkbox"
                  checked={allChecked}
                  indeterminate={someChecked}
                  onchange={toggleCheckAll}
                  aria-label={$t('gmail.bulk.selectAll')}
                />
              </label>
              {#if checkedIds.size > 0}
                <span class="sel-count">{$t('gmail.bulk.selected', { values: { count: checkedIds.size } })}</span>
                <div class="bulk-ops">
                  <button
                    onclick={() => void runBulkAction('read')}
                    disabled={bulkBusy}
                    title={$t('gmail.markRead')}
                    aria-label={$t('gmail.markRead')}
                  >
                    <MailOpen size={14} />
                  </button>
                  <button
                    onclick={() => void runBulkAction('unread')}
                    disabled={bulkBusy}
                    title={$t('gmail.markUnread')}
                    aria-label={$t('gmail.markUnread')}
                  >
                    <Inbox size={14} />
                  </button>
                  {#if inTrash}
                    <button
                      onclick={() => void runBulkAction('untrash')}
                      disabled={bulkBusy}
                      title={$t('gmail.untrash')}
                      aria-label={$t('gmail.untrash')}
                    >
                      <ArchiveRestore size={14} />
                    </button>
                  {:else}
                    <button
                      onclick={() => void runBulkAction('archive')}
                      disabled={bulkBusy}
                      title={$t('gmail.archive')}
                      aria-label={$t('gmail.archive')}
                    >
                      <Archive size={14} />
                    </button>
                    <button
                      onclick={() => void runBulkAction('trash')}
                      disabled={bulkBusy}
                      title={$t('gmail.trash')}
                      aria-label={$t('gmail.trash')}
                    >
                      <Trash2 size={14} />
                    </button>
                  {/if}
                  <button
                    onclick={clearSelection}
                    title={$t('gmail.bulk.clear')}
                    aria-label={$t('gmail.bulk.clear')}
                  >
                    <X size={14} />
                  </button>
                </div>
              {:else}
                <span class="list-head-hint caption">
                  {#if totalEstimate != null}
                    {$t('gmail.showingCount', { values: { shown: messages.length, total: totalEstimate } })}
                  {/if}
                </span>
              {/if}
            </div>
          {/if}

          {#if listLoading && messages.length === 0}
            <div class="gmail-list skel-list" aria-busy="true">
              {#each Array(8) as _, i (i)}
                <div class="gmail-item skel-row">
                  <span class="sender-skel m-skeleton"></span>
                  <span class="subject-skel m-skeleton"></span>
                </div>
              {/each}
            </div>
          {:else if loadError}
            <div class="pane-state">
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
            <div class="pane-state">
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
              canStar={starSupported}
              {labelFilter}
              selectedId={selected?.id ?? null}
              {checkedIds}
              onOpen={(m) => void openMessage(m)}
              onToggleCheck={toggleCheck}
              onArchive={(m) => void runLabelAction(m, 'archive')}
              onTrash={(m) => void runLabelAction(m, 'trash')}
              onUntrash={(m) => void runLabelAction(m, 'untrash')}
              onToggleRead={toggleRead}
              onToggleStar={(m) => void toggleStar(m)}
              onNearBottom={() => {
                if (nextPageToken && !loadingMore && !listLoading) void refreshList(true);
              }}
            />
            {#if nextPageToken}
              <div class="load-more">
                <button class="btn-ghost" onclick={() => void refreshList(true)} disabled={loadingMore}>
                  {loadingMore ? $t('gmail.loading') : $t('gmail.loadMore')}
                </button>
              </div>
            {/if}
          {/if}
        </section>

        <section class="reader-col" aria-label={$t('gmail.reader.title')}>
          {#if selected}
            <GmailMessageView
              message={selected}
              accountId={selectedAccountId}
              {canModify}
              {canSend}
              canStar={starSupported}
              loading={detailLoading}
              showBack={isNarrow}
              onBack={closeMessage}
              onArchive={(m) => void runLabelAction(m, 'archive')}
              onTrash={(m) => void runLabelAction(m, 'trash')}
              onUntrash={(m) => void runLabelAction(m, 'untrash')}
              onToggleRead={toggleRead}
              onToggleStar={(m) => void toggleStar(m)}
              onReply={replyTo}
              onForward={forwardMessage}
            />
          {:else if detailLoading}
            <div class="pane-state">
              <div class="reader-skel">
                <span class="m-skeleton skel-title"></span>
                <span class="m-skeleton skel-line"></span>
                <span class="m-skeleton skel-line"></span>
                <span class="m-skeleton skel-line short"></span>
              </div>
            </div>
          {:else}
            <div class="pane-state reader-empty">
              <Inbox size={40} />
              <p class="caption">{$t('gmail.reader.empty')}</p>
            </div>
          {/if}
        </section>
      </div>
    </div>
  {/if}
</div>

{#if isNarrow}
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
{:else}
  <GmailComposeDock
    open={composeOpen}
    prefill={composePrefill}
    {sending}
    onClose={() => {
      composeOpen = false;
      composePrefill = null;
    }}
    onSend={(payload) => void handleSend(payload)}
  />
{/if}

<style>
  /* 3-region mail-client layout (#2090): rail | handle | list+reader.
     Outer view spacing standard: padding var(--s3), no extra margins. */
  .gmail-page {
    display: grid;
    grid-template-columns: var(--rail-w, 224px) 5px 1fr;
    gap: var(--s3);
    width: 100%;
    height: 100%;
    min-height: 0;
    padding: var(--s3);
    box-sizing: border-box;
    overflow: hidden;
  }

  .gmail-page.dragging {
    user-select: none;
  }

  .gmail-page.dragging * {
    cursor: col-resize;
  }

  .rail-wrap {
    min-width: 0;
    min-height: 0;
    overflow: hidden;
  }

  .rail-scrim {
    display: none;
  }

  .tool-btn.menu-btn {
    display: none;
  }

  .gmail-main {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-width: 0;
    min-height: 0;
    overflow: hidden;
  }

  .gmail-toolbar {
    display: flex;
    align-items: center;
    gap: var(--s2);
    flex-shrink: 0;
  }

  .search-wrap {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r-lg);
    color: var(--text-muted);
    background: var(--surface);
  }

  .search-input {
    flex: 1;
    min-width: 0;
    background: transparent;
    border: none;
    outline: none;
    color: var(--text-primary);
    font-size: 13px;
  }

  .tool-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    flex-shrink: 0;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    cursor: pointer;
  }

  .tool-btn:hover {
    color: var(--text-primary);
    border-color: var(--accent);
  }

  .compose-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 7px 14px;
    border: none;
    border-radius: var(--r-full);
    background: var(--accent);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    flex-shrink: 0;
  }

  .compose-btn:hover {
    opacity: 0.9;
  }

  .btn-ghost {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12px;
    cursor: pointer;
    white-space: nowrap;
  }

  .btn-ghost:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--text-primary);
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

  .banner-btn {
    display: inline-flex;
    align-items: center;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12px;
    cursor: pointer;
    white-space: nowrap;
  }

  .banner-btn:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--text-primary);
  }

  .banner-btn:disabled {
    opacity: 0.5;
  }

  /* ── Body: list column + reading pane ─────────────────────────────────────── */
  .gmail-body {
    display: flex;
    gap: var(--s3);
    flex: 1;
    min-height: 0;
    min-width: 0;
    position: relative;
  }

  .list-col {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    flex: 0 1 420px;
    min-width: 300px;
    min-height: 0;
  }

  .reader-col {
    flex: 1;
    min-width: 0;
    min-height: 0;
    overflow-y: auto;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    padding: var(--s3);
  }

  .list-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-height: 30px;
    flex-shrink: 0;
  }

  .check-all {
    display: inline-flex;
    align-items: center;
    padding: 0 4px;
    cursor: pointer;
  }

  .check-all input {
    accent-color: var(--accent);
    cursor: pointer;
    margin: 0;
  }

  .sel-count {
    font-size: 12px;
    font-weight: 600;
    color: var(--text-primary);
    white-space: nowrap;
  }

  .list-head-hint {
    color: var(--text-muted);
    font-size: 11px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .bulk-ops {
    display: flex;
    gap: 4px;
    align-items: center;
  }

  .bulk-ops button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    cursor: pointer;
  }

  .bulk-ops button:hover:not(:disabled) {
    color: var(--text-primary);
    border-color: var(--accent);
  }

  .bulk-ops button:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .skel-list {
    display: flex;
    flex-direction: column;
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
    background: var(--surface);
    flex: 1;
  }

  .skel-row {
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 6px;
    padding: 8px 12px;
    min-height: 44px;
    border-bottom: 1px solid var(--border);
    box-sizing: border-box;
  }

  .skel-row:last-child {
    border-bottom: none;
  }

  .sender-skel {
    display: inline-block;
    height: 10px;
    width: 38%;
  }

  .subject-skel {
    display: inline-block;
    height: 9px;
    width: 62%;
  }

  .pane-state {
    padding: var(--s4) var(--s3);
    display: flex;
    justify-content: center;
  }

  .reader-empty {
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    color: var(--text-muted);
    height: 100%;
    justify-content: center;
  }

  .reader-empty p {
    margin: 0;
  }

  .reader-skel {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    width: 100%;
  }

  .skel-title {
    display: inline-block;
    height: 16px;
    width: 55%;
  }

  .skel-line {
    display: inline-block;
    height: 10px;
    width: 100%;
  }

  .skel-line.short {
    width: 40%;
  }

  .loading-state {
    text-align: center;
    padding: 24px 0;
    color: var(--text-muted);
    grid-column: 1 / -1;
  }

  .empty-wrap {
    padding: 24px 0;
    grid-column: 1 / -1;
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

  /* ── Narrow screens: rail becomes a drawer, reader goes full-screen ──────── */
  @media (max-width: 900px) {
    .gmail-page {
      grid-template-columns: 1fr;
      gap: 0;
    }

    .resize-handle {
      display: none;
    }

    .tool-btn.menu-btn {
      display: inline-flex;
    }

    .rail-wrap {
      position: fixed;
      top: 0;
      left: 0;
      bottom: 0;
      width: min(280px, 82vw);
      padding: var(--s3);
      background: var(--elevated);
      border-right: 1px solid var(--border);
      transform: translateX(-100%);
      transition: transform var(--t-normal) var(--ease-out);
      z-index: var(--z-modal);
      overflow-y: auto;
    }

    .rail-wrap.open {
      transform: translateX(0);
    }

    .rail-scrim {
      display: block;
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.5);
      border: none;
      padding: 0;
      z-index: calc(var(--z-modal) - 1);
      cursor: default;
    }

    .gmail-main {
      grid-column: 1;
    }

    .list-col {
      flex: 1;
      min-width: 0;
    }

    .reader-col {
      display: none;
    }

    .gmail-body.reader-open .reader-col {
      display: block;
      position: absolute;
      inset: calc(-1 * var(--s3));
      z-index: var(--z-sticky);
      border: none;
      border-radius: 0;
      background: var(--bg);
      padding: var(--s3);
      overflow-y: auto;
    }
  }
</style>
