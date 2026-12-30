<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { Mail, ExternalLink, ChevronDown, ListOrdered } from '$lib/icons';
  import { api, type EmailAccount, type GmailStatus, type GmailWatchState } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';
  import { locale } from '$lib/stores/locale';
  import { logger } from '$lib/utils/logger';
  import { openExternal } from '$lib/utils/openExternal';
  import { t } from 'svelte-i18n';

  interface Props {
    /** Parent's live Google-connection flag — refetches status on change. */
    googleConnected: boolean;
    /** Re-runs the Google OAuth flow (owned by SettingsGoogle). */
    onReconnect?: () => void;
  }

  const { googleConnected, onReconnect }: Props = $props();

  let status = $state<GmailStatus | null>(null);
  let loading = $state(true);
  let watchBusy = $state(false);
  let topicDraft = $state('');
  let topicBusy = $state(false);
  // Guided Pub/Sub setup (#2506): expanded by default while unconfigured —
  // that is exactly the state a first-time user needs the steps for.
  let pushGuideOpen = $state(true);

  // ── Per-account mailboxes (#1659) ─────────────────────────────────────────
  let accounts = $state<EmailAccount[]>([]);
  let connectBusy = $state(false);
  let busyAccountId = $state<number | null>(null);
  let connectPoll: ReturnType<typeof setInterval> | null = null;
  let connectTimeout: ReturnType<typeof setTimeout> | null = null;

  // Refetch on mount and whenever the parent Google connection flips — a fresh
  // connect may upgrade the granted Gmail scopes (#42).
  $effect(() => {
    void googleConnected;
    void load();
  });

  onMount(() => {
    window.addEventListener('message', onOAuthMessage);
  });

  onDestroy(() => {
    window.removeEventListener('message', onOAuthMessage);
    stopConnectPolling();
  });

  /** Instant refresh: the OAuth callback page postMessages
   * `{type:'joidy-oauth', ok, provider}` to window.opener before closing
   * (#1897). Any Google-family result can change Gmail state (a fresh
   * consent may upgrade scopes), so reload unconditionally; the 3s connect
   * poll below stays as fallback. */
  function onOAuthMessage(event: MessageEvent): void {
    const data = event.data as { type?: string; ok?: boolean; provider?: string } | null;
    if (!data || data.type !== 'joidy-oauth') return;
    // Only the Google connection or a gmail-mailbox grant can change state
    // here — strava/spotify results are irrelevant to this block.
    if (data.provider && data.provider !== 'google' && data.provider !== 'gmail') return;
    if (data.provider === 'gmail' && connectBusy) {
      stopConnectPolling();
      connectBusy = false;
      showNotification(
        data.ok ? $t('gmail.connectOk') : $t('gmail.connectError'),
        data.ok ? 'success' : 'error'
      );
    }
    void load();
  }

  async function load(): Promise<void> {
    loading = true;
    try {
      const [s, list] = await Promise.all([api.gmail.status(), api.gmail.accounts.list()]);
      status = s;
      accounts = list;
    } catch (e) {
      logger.error(e);
      status = null;
    } finally {
      loading = false;
    }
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

  /** Popup OAuth to connect an additional mailbox — the callback postMessages
   * its result back (instant path); the accounts-list poll stays as fallback
   * (same popup+poll pattern as the page). */
  async function connectAccount(): Promise<void> {
    if (connectBusy) return;
    connectBusy = true;
    stopConnectPolling();
    try {
      const before = new Map(accounts.map((a) => [a.id, a.updated_at]));
      const { url } = await api.gmail.accounts.authUrl();
      await openExternal(url, '');
      connectPoll = setInterval(async () => {
        try {
          const list = await api.gmail.accounts.list();
          const changed = list.some((a) => !before.has(a.id) || a.updated_at !== before.get(a.id));
          if (changed) {
            stopConnectPolling();
            connectBusy = false;
            accounts = list;
            showNotification($t('gmail.connectOk'), 'success');
          }
        } catch {
          /* transient poll failure — keep waiting */
        }
      }, 3000);
      connectTimeout = setTimeout(() => {
        stopConnectPolling();
        connectBusy = false;
      }, 300000);
    } catch (e) {
      logger.error(e);
      showNotification($t('gmail.connectError'), 'error');
      connectBusy = false;
    }
  }

  async function disconnectAccount(account: EmailAccount): Promise<void> {
    if (busyAccountId !== null) return;
    busyAccountId = account.id;
    try {
      await api.gmail.accounts.disconnect(account.id);
      accounts = accounts.filter((a) => a.id !== account.id);
      showNotification($t('gmail.accounts.disconnected'), 'info');
    } catch (e) {
      logger.error(e);
      showNotification($t('gmail.accounts.disconnectError'), 'error');
    } finally {
      busyAccountId = null;
    }
  }

  function accountLabel(account: EmailAccount): string {
    const address = account.email_address === '__pending__' ? '' : account.email_address;
    return account.display_name || address || $t('gmail.accounts.pending');
  }

  const connected = $derived(status?.connected === true);
  const missingCaps = $derived(
    connected &&
      (status?.gmail_read === false || status?.gmail_modify === false || status?.gmail_send === false)
  );
  const watchState = $derived<GmailWatchState | null>(status?.watch.state ?? null);

  function capLabel(value: boolean | null | undefined): string {
    return value === true ? $t('gmail.settings.capOk') : value === false ? $t('gmail.settings.capMissing') : '—';
  }

  async function registerWatch(): Promise<void> {
    watchBusy = true;
    try {
      await api.gmail.watchRegister();
      showNotification($t('gmail.settings.watchOk'), 'success');
      await load();
    } catch (e) {
      logger.error(e);
      showNotification($t('gmail.settings.watchError'), 'error');
    } finally {
      watchBusy = false;
    }
  }

  async function stopWatch(): Promise<void> {
    watchBusy = true;
    try {
      await api.gmail.watchStop();
      showNotification($t('gmail.settings.watchStopped'), 'info');
      await load();
    } catch (e) {
      logger.error(e);
      showNotification($t('gmail.settings.watchError'), 'error');
    } finally {
      watchBusy = false;
    }
  }

  /** GCP Pub/Sub topic resource name (#2506). Validated inline so a
   * malformed value is rejected before it ever reaches /config. */
  const TOPIC_RE = /^projects\/[a-z0-9-]+\/topics\/[A-Za-z0-9\-_.~+%]+$/;
  const topicValue = $derived(topicDraft.trim());
  const topicValid = $derived(TOPIC_RE.test(topicValue));
  const topicInvalid = $derived(topicValue.length > 0 && !topicValid);

  /** Save the Pub/Sub topic through /config — no .env hand-editing (#1897).
   * The topic is a public (non-secret) config key, so it round-trips through
   * the same update endpoint as the other integration settings. */
  async function saveTopic(): Promise<void> {
    const value = topicValue;
    if (!value || topicBusy || !topicValid) return;
    topicBusy = true;
    try {
      await api.config.update({ google_gmail_pubsub_topic: value });
      topicDraft = '';
      showNotification($t('gmail.settings.watchTopicSaved'), 'success');
      await load();
    } catch (e) {
      logger.error(e);
      showNotification($t('gmail.settings.watchTopicError'), 'error');
    } finally {
      topicBusy = false;
    }
  }
</script>

<div class="gmail-settings">
  <div class="gmail-head">
    <div class="row-label">
      <Mail size={12} />
      <span>{$t('gmail.settings.title')}</span>
      <span class={['intg-status', { on: connected, off: !connected }]}>
        <span class="dot"></span>{connected
          ? $t('settings.status.connected')
          : $t('settings.status.disconnected')}
      </span>
    </div>
    {#if connected}
      <div class="cap-row">
        <span class={['cap', { 'cap-ok': status?.gmail_read === true, 'cap-miss': status?.gmail_read === false }]}>
          {$t('gmail.settings.capRead')} · {capLabel(status?.gmail_read)}
        </span>
        <span class={['cap', { 'cap-ok': status?.gmail_modify === true, 'cap-miss': status?.gmail_modify === false }]}>
          {$t('gmail.settings.capModify')} · {capLabel(status?.gmail_modify)}
        </span>
        <span class={['cap', { 'cap-ok': status?.gmail_send === true, 'cap-miss': status?.gmail_send === false }]}>
          {$t('gmail.settings.capSend')} · {capLabel(status?.gmail_send)}
        </span>
      </div>
    {/if}
  </div>

  {#if loading}
    <p class="hint">{$t('gmail.loading')}</p>
  {:else}
    {#if !connected && accounts.length === 0}
      <p class="hint">{$t('gmail.settings.notConnectedHint')}</p>
    {/if}

    {#if missingCaps}
      <p class="hint warn">{$t('gmail.settings.missingCaps')}</p>
      {#if onReconnect}
        <button class="intg-btn" onclick={onReconnect}>{$t('gmail.reconnect')}</button>
      {/if}
    {/if}

    <!-- Connected mailboxes (#1659) — each account holds its own OAuth grant,
         sync cursor and watch registration. The block always renders once the
         status fetch resolves so the user can add a mailbox in any state.
         The block is the single bordered panel; rows are flat inside it with
         hairline dividers (#2508), matching in-panel list treatments. -->
    <div class="accounts-block">
      <span class="watch-title">{$t('gmail.accounts.title')}</span>
      {#if accounts.length === 0}
        <span class="hint">{$t('gmail.accounts.none')}</span>
      {:else}
        <div class="account-list">
          {#each accounts as account (account.id)}
            <div class="account-row">
              <span class="account-id">
                <Mail size={11} />
                <span class={['account-name', { inactive: !account.is_active }]}>{accountLabel(account)}</span>
              </span>
              <span class="account-side">
                <span class={['intg-status', { on: account.is_active, off: !account.is_active }]}>
                  <span class="dot"></span>{account.is_active
                    ? $t('gmail.accounts.active')
                    : $t('gmail.accounts.inactive')}
                </span>
                <button class="intg-btn ghost" onclick={() => void disconnectAccount(account)} disabled={busyAccountId !== null}>
                  {busyAccountId === account.id ? $t('gmail.accounts.disconnecting') : $t('gmail.accounts.disconnect')}
                </button>
              </span>
            </div>
          {/each}
        </div>
      {/if}
      <button class="intg-btn ghost" onclick={() => void connectAccount()} disabled={connectBusy}>
        {connectBusy ? $t('gmail.connecting') : $t('gmail.accounts.connect')}
      </button>
    </div>

    {#if status}
      <!-- Push watch (#42): always visible once status is known — a
           disconnected account must still show a state, not hide the block.
           When GOOGLE_GMAIL_PUBSUB_TOPIC is unset the row offers an inline
           input that saves it through /config — no .env editing (#1897). -->
      <div class="watch-block">
        <span class="watch-title">{$t('gmail.settings.watchTitle')}</span>
        {#if !status.watch.configured}
          <!-- Guided Pub/Sub setup (#2506): the raw input alone assumed GCP
               fluency — a collapsible stepper walks through project → topic →
               IAM → reachability, and the topic is format-validated inline
               before it ever hits /config. -->
          <div class="push-guide">
            <button
              type="button"
              class="push-guide-toggle"
              aria-expanded={pushGuideOpen}
              onclick={() => (pushGuideOpen = !pushGuideOpen)}
            >
              <ListOrdered size={12} />
              <span>{$t('gmail.settings.pushGuideTitle')}</span>
              <span class={['push-guide-chev', { open: pushGuideOpen }]}>
                <ChevronDown size={12} />
              </span>
            </button>
            {#if pushGuideOpen}
              <ol class="push-steps">
                <li class="push-step">
                  <span class="step-num" aria-hidden="true">1</span>
                  <div class="step-body">
                    <p class="hint step-text">{$t('gmail.settings.pushStep1')}</p>
                    <a
                      href="https://console.cloud.google.com/apis/library/gmail.googleapis.com"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="external-setting-link"
                    >
                      <span>{$t('gmail.settings.pushStep1Link')}</span>
                      <ExternalLink size={10} />
                    </a>
                  </div>
                </li>
                <li class="push-step">
                  <span class="step-num" aria-hidden="true">2</span>
                  <div class="step-body">
                    <p class="hint step-text">{$t('gmail.settings.pushStep2')}</p>
                    <a
                      href="https://console.cloud.google.com/cloudpubsub/topic/list"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="external-setting-link"
                    >
                      <span>{$t('gmail.settings.pushStep2Link')}</span>
                      <ExternalLink size={10} />
                    </a>
                    <div class="watch-topic-row">
                      <input
                        type="text"
                        class={['setting-input', 'mono', { invalid: topicInvalid }]}
                        placeholder="projects/<project>/topics/<topic>"
                        aria-label={$t('gmail.settings.watchTopicLabel')}
                        aria-invalid={topicInvalid}
                        autocomplete="off"
                        bind:value={topicDraft}
                        onkeydown={(e) => {
                          if (e.key === 'Enter') void saveTopic();
                        }}
                      />
                      <button
                        class="intg-btn"
                        style="white-space: nowrap;"
                        onclick={() => void saveTopic()}
                        disabled={topicBusy || !topicValid}
                      >
                        {topicBusy ? $t('common.saving') : $t('common.save')}
                      </button>
                    </div>
                    {#if topicInvalid}
                      <p class="hint error" role="alert">{$t('gmail.settings.watchTopicInvalid')}</p>
                    {/if}
                  </div>
                </li>
                <li class="push-step">
                  <span class="step-num" aria-hidden="true">3</span>
                  <div class="step-body">
                    <p class="hint step-text">{$t('gmail.settings.pushStep3')}</p>
                  </div>
                </li>
                <li class="push-step">
                  <span class="step-num" aria-hidden="true">4</span>
                  <div class="step-body">
                    <p class="hint step-text">{$t('gmail.settings.pushStep4')}</p>
                  </div>
                </li>
              </ol>
            {/if}
          </div>
        {:else if !connected}
          <span class="hint">{$t('gmail.settings.notConnectedHint')}</span>
          <span class="watch-actions">
            <button class="intg-btn ghost" disabled>{$t('gmail.settings.watchRegister')}</button>
          </span>
        {:else}
          {#if watchState?.expiration}
            <span class="hint">
              {$t('gmail.settings.watchActive', {
                values: { date: new Date(watchState.expiration).toLocaleString($locale) },
              })}
            </span>
          {:else}
            <span class="hint">{$t('gmail.settings.watchNone')}</span>
          {/if}
          <span class="watch-actions">
            {#if watchState}
              <button class="intg-btn ghost" onclick={stopWatch} disabled={watchBusy}>
                {$t('gmail.settings.watchStop')}
              </button>
            {:else}
              <button class="intg-btn ghost" onclick={registerWatch} disabled={watchBusy}>
                {$t('gmail.settings.watchRegister')}
              </button>
            {/if}
          </span>
        {/if}
      </div>
    {/if}
  {/if}
</div>

<style>
  /* Sub-block inside the unified Google card (#1897): no second card header —
     just the Mail icon + status badge so it reads as the Gmail facet of the
     shared Google connection. */
  .gmail-settings {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .gmail-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
    min-width: 0;
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.5;
    margin: 0;
  }

  .hint.warn {
    color: var(--xp, #c8a96e);
  }

  .cap-row {
    display: flex;
    flex-wrap: nowrap;
    gap: 6px;
    flex-shrink: 0;
  }

  .cap {
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--text-muted);
    white-space: nowrap;
  }

  .cap-ok {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 40%, transparent);
  }

  .cap-miss {
    color: var(--xp, #c8a96e);
    border-color: color-mix(in srgb, var(--xp, #c8a96e) 40%, transparent);
  }

  /* The mailboxes list is ONE bordered panel (panel border standard); the
     rows inside it are flat, separated by hairline dividers (#2508). */
  .accounts-block {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  .account-list {
    display: flex;
    flex-direction: column;
  }

  /* Same row anatomy as the integration rows: icon + identity + status on the
     left, action on the right — flat inside the parent panel (#2508). */
  .account-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 7px 0;
    border-bottom: 1px solid var(--border-light);
  }

  .account-row:last-child {
    border-bottom: none;
  }

  .account-id {
    display: flex;
    align-items: center;
    gap: 7px;
    min-width: 0;
    color: var(--text-muted);
  }

  .account-name {
    font-size: 11px;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .account-name.inactive {
    opacity: 0.5;
  }

  .account-side {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .accounts-block > .intg-btn {
    align-self: flex-start;
  }

  .watch-block {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .watch-title {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-secondary);
  }

  /* Guided Pub/Sub setup card (#2506) — one bordered panel holding the
     collapsible stepper; the topic input lives inside step 2. */
  .push-guide {
    display: flex;
    flex-direction: column;
    gap: 8px;
    flex: 1 1 100%;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  .push-guide-toggle {
    display: flex;
    align-items: center;
    gap: 6px;
    width: 100%;
    padding: 0;
    border: none;
    background: none;
    font: inherit;
    font-size: 11px;
    color: var(--text-secondary);
    cursor: pointer;
    text-align: left;
  }

  .push-guide-toggle:hover {
    color: var(--text-primary);
  }

  .push-guide-chev {
    display: inline-flex;
    margin-left: auto;
    transition: transform var(--t-fast);
  }

  .push-guide-chev.open {
    transform: rotate(180deg);
  }

  .push-steps {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .push-step {
    display: flex;
    align-items: flex-start;
    gap: 8px;
  }

  .step-num {
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    margin-top: 1px;
    border: 1px solid var(--border);
    border-radius: 999px;
    font-size: 9px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }

  .step-body {
    display: flex;
    flex-direction: column;
    gap: 6px;
    flex: 1;
    min-width: 0;
  }

  .hint.error {
    color: var(--error);
  }

  .setting-input.invalid {
    border-color: var(--error);
  }

  .watch-topic-row {
    display: flex;
    gap: 8px;
    align-items: center;
  }

  .setting-input {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 6px 10px;
    font-size: 11px;
    color: var(--text-primary);
    outline: none;
    transition: border-color var(--t-fast);
    width: 100%;
  }
  .setting-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .external-setting-link {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    color: var(--accent);
    text-decoration: none;
    font-size: 11px;
  }

  .external-setting-link:hover {
    text-decoration: underline;
  }

  .watch-actions {
    margin-left: auto;
  }
</style>
