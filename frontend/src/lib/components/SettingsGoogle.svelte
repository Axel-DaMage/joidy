<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { ExternalLink } from '$lib/icons';
  // Same brand-icon precedent as SettingsGithub (GithubLogoIcon): lucide has
  // no Google mark, phosphor-svelte ships the real "G" (#257/#1543).
  import { GoogleLogoIcon } from 'phosphor-svelte';
  import SettingsGmail from './SettingsGmail.svelte';
  import { api } from '$lib/api';
  import { openExternal } from '$lib/utils/openExternal';
  import { showNotification } from '$lib/stores/notifications';
  import { markGoogleIntentionallyDisconnected } from '$lib/stores/googleSession';
  import { t } from 'svelte-i18n';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  const { systemConfig = $bindable(), isConfigured }: Props = $props();

  let googleConnected = $state(false);
  // Server-confirmed dead grant (invalid_grant, #2483): the stored refresh
  // token is revoked — the row shows a reconnect CTA instead of looking
  // like it was never set up.
  let googleReauthRequired = $state(false);
  let googleConnecting = $state(false);
  let googleError = $state('');
  let testingGmail = $state(false);
  let showAdvancedGoogle = $state(false);

  let googlePollInterval: ReturnType<typeof setInterval> | null = null;
  let googlePollTimeout: ReturnType<typeof setTimeout> | null = null;
  let destroyed = false;

  onMount(async () => {
    window.addEventListener('message', onOAuthMessage);
    await checkGoogleStatus();
  });

  onDestroy(() => {
    destroyed = true;
    window.removeEventListener('message', onOAuthMessage);
    stopPolling();
  });

  /** Instant refresh: the OAuth callback page postMessages
   * `{type:'joidy-oauth', ok, provider}` to window.opener before closing
   * (#1897). The 3s poll below stays as fallback for blocked-closing or
   * missed messages. */
  function onOAuthMessage(event: MessageEvent) {
    const data = event.data as { type?: string; ok?: boolean; provider?: string } | null;
    if (!data || data.type !== 'joidy-oauth') return;
    // The additional-mailbox flow posts provider 'gmail' — SettingsGmail
    // owns that refresh; only the shared Google connection is handled here.
    if (data.provider && data.provider !== 'google') return;
    if (data.ok) {
      void checkGoogleStatus().then(() => {
        if (destroyed || !googleConnected) return;
        stopPolling();
        googleConnecting = false;
        showNotification($t('settings.google.connected'), 'success');
      });
    } else if (googleConnecting) {
      stopPolling();
      googleConnecting = false;
      googleError = $t('google.settings.authFailed');
    }
  }

  async function checkGoogleStatus() {
    try {
      const status = await api.google.status();
      googleConnected = status.connected;
      googleReauthRequired = !status.connected && status.reauth_required === true;
    } catch {
      googleConnected = false;
    }
  }

  function stopPolling() {
    if (googlePollInterval) {
      clearInterval(googlePollInterval);
      googlePollInterval = null;
    }
    if (googlePollTimeout) {
      clearTimeout(googlePollTimeout);
      googlePollTimeout = null;
    }
  }

  async function startGoogleAuth() {
    googleConnecting = true;
    googleError = '';
    try {
      // Persist credentials BEFORE opening the consent popup: the /auth
      // endpoint reads them from settings, and an unsaved form would 400
      // with "Google OAuth is not configured" (#1148).
      const creds: Record<string, string> = {};
      if (systemConfig.google_client_id?.trim())
        creds.google_client_id = systemConfig.google_client_id.trim();
      if (systemConfig.google_client_secret?.trim())
        creds.google_client_secret = systemConfig.google_client_secret.trim();
      if (systemConfig.google_redirect_uri?.trim())
        creds.google_redirect_uri = systemConfig.google_redirect_uri.trim();
      if (Object.keys(creds).length > 0) {
        await api.config.update(creds);
      }

      const data = await api.google.authUrl();
      // Browser opens keep window.opener for the instant callback (#1897);
      // Tauri opens the default browser and relies on the poll below.
      await openExternal(data.url, '');
      // The callback persists the tokens server-side; poll until status flips.
      googlePollInterval = setInterval(async () => {
        await checkGoogleStatus();
        if (destroyed || googlePollInterval === null) return;
        if (googleConnected) {
          stopPolling();
          googleConnecting = false;
          showNotification($t('settings.google.connected'), 'success');
        }
      }, 3000);
      googlePollTimeout = setTimeout(() => {
        stopPolling();
        googleConnecting = false;
        if (!googleConnected && !destroyed) {
          googleError = $t('settings.google.timeout');
        }
      }, 300000);
    } catch (e) {
      googleError = e instanceof Error ? e.message : $t('settings.google.authStartError');
      googleConnecting = false;
    }
  }

  async function disconnectGoogle() {
    stopPolling();
    googleConnecting = false;
    try {
      await api.google.disconnect();
      googleConnected = false;
      googleReauthRequired = false;
      // Intentional disconnect is not an expiry — keep the reconnect
      // banner (#2237) from treating it as a dropped grant.
      markGoogleIntentionallyDisconnected();
      showNotification($t('settings.google.disconnected'), 'info');
    } catch (e) {
      googleError = e instanceof Error ? e.message : $t('settings.google.disconnectError');
    }
  }

  async function testGmail() {
    testingGmail = true;
    try {
      await api.google.gmail(10);
      showNotification($t('settings.google.gmailOk'), 'success');
    } catch (e) {
      showNotification($t('settings.google.gmailFailed', { values: { error: e instanceof Error ? e.message : 'error' } }), 'error');
    } finally {
      testingGmail = false;
    }
  }
</script>

<!-- Google integration — ONE unified card: the OAuth row owns the shared
     connection and Gmail lives inside it as a sub-block (icon-differentiated),
     matching the GitHub single-row anatomy (#1897). -->
<div class="google-card">
  <div class="row">
    <div class="row-label">
      <GoogleLogoIcon size={13} />
      <span>Google (Calendar · Tasks · Gmail · Contacts)</span>
      {#if googleConnected}
        <span class="intg-status on"><span class="dot"></span>{$t('settings.status.connected')}</span>
      {:else if googleReauthRequired}
        <span class="intg-status warn"><span class="dot"></span>{$t('settings.google.reauthRequired')}</span>
      {:else if isConfigured('google_client_id')}
        <span class="intg-status warn"><span class="dot"></span>{$t('settings.google.configured')}</span>
      {:else}
        <span class="intg-status off"><span class="dot"></span>{$t('settings.status.disconnected')}</span>
      {/if}
    </div>

    <div class="row-actions">
      {#if googleConnecting}
        <span class="mono" style="font-size: 12px; color: var(--text-muted);">
          {$t('settings.google.waiting')}
        </span>
      {:else if googleConnected}
        <button class="intg-btn ghost" onclick={testGmail} disabled={testingGmail}>
          {testingGmail ? $t('settings.google.testing') : $t('settings.google.testGmail')}
        </button>
        <button class="intg-btn ghost" onclick={disconnectGoogle}>{$t('settings.status.disconnect')}</button>
      {:else if googleReauthRequired}
        <button class="intg-btn" onclick={startGoogleAuth}>{$t('google.reconnect')}</button>
      {:else if isConfigured('google_client_id')}
        <button class="intg-btn" onclick={startGoogleAuth}>{$t('settings.google.connect')}</button>
      {:else}
        <button
          class="intg-btn"
          onclick={() => {
            showAdvancedGoogle = true;
            showNotification($t('settings.google.pasteCredentials'), 'info');
          }}
        >
          {$t('settings.google.configure')}
        </button>
      {/if}
    </div>
  </div>

  {#if googleError}
    <p class="hint" style="color: var(--error); margin: 0;">{googleError}</p>
  {/if}

  {#if googleReauthRequired}
    <p class="hint" style="margin: 0;">{$t('settings.google.reauthRequiredHint')}</p>
  {/if}

  {#if showAdvancedGoogle}
    <div
      style="display: flex; flex-direction: column; gap: 8px; border-left: 2px solid var(--border); padding-left: 12px; margin-left: 4px;"
    >
      <p class="hint" style="margin: 0; font-weight: 500;">
        {$t('settings.google.advancedCredentials')}
      </p>
      <div style="display: flex; flex-direction: column; gap: 4px;">
        <div class="row-label" style="font-size: 11px;">
          <a
            href="https://console.cloud.google.com/apis/credentials"
            target="_blank"
            rel="noopener noreferrer"
            class="external-setting-link"
            title={$t('settings.google.openConsole')}
          >
            <span>Google OAuth Client ID</span>
            <ExternalLink size={10} />
          </a>
          {#if isConfigured('google_client_id') || systemConfig.google_client_id}<span
              class="configured-badge">✓</span
            >{/if}
        </div>
        <input
          type="text"
          class="setting-input mono"
          style="font-size: 11px; padding: 4px 8px;"
          placeholder={isConfigured('google_client_id')
            ? `•••••••••••••••••••••••• (${$t('settings.google.configuredShort')})`
            : '1234567890-abc.apps.googleusercontent.com'}
          aria-label={$t('settings.google.clientIdLabel')}
          autocomplete="off"
          bind:value={systemConfig.google_client_id}
        />
      </div>

      <div style="display: flex; flex-direction: column; gap: 4px;">
        <div class="row-label" style="font-size: 11px;">
          <a
            href="https://console.cloud.google.com/apis/credentials"
            target="_blank"
            rel="noopener noreferrer"
            class="external-setting-link"
          >
            <span>Google OAuth Client Secret</span>
            <ExternalLink size={10} />
          </a>
          {#if isConfigured('google_client_secret') || systemConfig.google_client_secret}<span
              class="configured-badge">✓</span
            >{/if}
        </div>
        <input
          type="password"
          class="setting-input mono"
          style="font-size: 11px; padding: 4px 8px;"
          placeholder={isConfigured('google_client_secret') && !systemConfig.google_client_secret
            ? `•••••••••••••••• (${$t('settings.google.configuredShort')})`
            : 'GOCSPX-...'}
          aria-label={$t('settings.google.clientSecretLabel')}
          autocomplete="off"
          bind:value={systemConfig.google_client_secret}
        />
      </div>

      <div style="display: flex; flex-direction: column; gap: 4px;">
        <div class="row-label" style="font-size: 11px;">
          <span>Redirect URI</span>
        </div>
        <input
          type="text"
          class="setting-input mono"
          style="font-size: 11px; padding: 4px 8px;"
          placeholder="http://localhost:8000/integrations/google/callback"
          aria-label={$t('settings.google.redirectUriLabel')}
          autocomplete="off"
          bind:value={systemConfig.google_redirect_uri}
        />
        <p class="hint" style="margin: 0;">
          {$t('settings.google.redirectHint')}
        </p>
      </div>
    </div>
  {/if}

  <!-- Gmail capability + watch status (#42) — sub-block inside the Google card
       since it reuses the same connection; reconnect re-runs this flow. -->
  <SettingsGmail googleConnected={googleConnected} onReconnect={startGoogleAuth} />
</div>

<style>
  /* Flat block inside SettingsSection's card — the section frame already
     draws the border, so this only owns layout (matches SettingsGmail). */
  .google-card {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .row {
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
  .row-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }
  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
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
  .configured-badge {
    font-size: 10px;
    color: var(--success);
    margin-left: 4px;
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
</style>
