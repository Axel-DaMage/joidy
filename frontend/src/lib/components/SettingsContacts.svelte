<script lang="ts">
  // Google Contacts status/connect row for Settings → Integrations (#43).
  // Consumes GET /integrations/contacts/status via the shared contacts store
  // and reuses the Google OAuth flow (the contacts scope ships in the same
  // consent — users granted before the scope bump must re-consent once for
  // write access; reads keep working with contacts.readonly).
  import { onMount, onDestroy } from 'svelte';
  import { resolve } from '$app/paths';
  import { contactsStatus, loadContactsStatus } from '$lib/stores/contacts';
  import { startGoogleConnect, type GoogleConnectHandle } from '$lib/utils/googleConnect';
  import { api } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  const { systemConfig = $bindable(), isConfigured }: Props = $props();

  let connecting = $state(false);
  let connectHandle: GoogleConnectHandle | null = null;

  const isConnected = $derived(!!$contactsStatus?.connected);
  const needsReadScope = $derived(isConnected && $contactsStatus?.contacts_read === false);
  const readOnly = $derived(isConnected && $contactsStatus?.contacts_write === false);
  const fullyReady = $derived(isConnected && $contactsStatus?.contacts_write !== false);

  onMount(async () => {
    try {
      await loadContactsStatus();
    } catch (e) {
      logger.error(e);
    }
  });

  onDestroy(() => {
    connectHandle?.cancel();
  });

  /** Same pre-auth credential persistence as SettingsGoogle (#1148). */
  async function persistGoogleCredentials(): Promise<void> {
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
  }

  async function connect(): Promise<void> {
    if (connecting) return;
    connecting = true;
    connectHandle = startGoogleConnect({
      persistCredentials: persistGoogleCredentials,
      isReady: async () => {
        const s = await loadContactsStatus();
        return !!(s.connected && s.contacts_read !== false);
      },
    });
    const result = await connectHandle.done;
    connectHandle = null;
    connecting = false;
    if (result === 'connected') {
      showNotification($t('contacts.settings.connectedOk'), 'success');
    } else if (result === 'timeout') {
      showNotification($t('contacts.settings.connectTimeout'), 'error');
    } else if (result === 'error') {
      showNotification($t('contacts.settings.connectError'), 'error');
    }
  }
</script>

<div class="settings-contacts">
  <div class="row-label">
    <span>Google Contacts</span>
    {#if fullyReady}
      <span class="intg-status on"><span class="dot"></span>{$t('contacts.settings.connected')}</span>
    {:else if readOnly}
      <span class="intg-status warn"><span class="dot"></span>{$t('contacts.settings.readOnly')}</span>
    {:else if needsReadScope}
      <span class="intg-status warn"><span class="dot"></span>{$t('contacts.settings.noScope')}</span>
    {:else if isConnected}
      <span class="intg-status on"><span class="dot"></span>{$t('contacts.settings.connected')}</span>
    {:else if $contactsStatus === null}
      <span class="intg-status off"><span class="dot"></span>…</span>
    {:else}
      <span class="intg-status off"><span class="dot"></span>{$t('contacts.settings.disconnected')}</span>
    {/if}
  </div>
  <div class="row-actions">
    {#if connecting}
      <span class="connecting-hint">{$t('contacts.settings.connecting')}</span>
    {:else if !isConfigured('google_client_id') && !isConnected}
      <span class="connecting-hint">{$t('contacts.settings.needsGoogleConfig')}</span>
    {:else if !isConnected || needsReadScope || readOnly}
      <button class="intg-btn" onclick={connect}>
        {isConnected ? $t('contacts.settings.reconnect') : $t('contacts.settings.connect')}
      </button>
    {:else}
      <a class="intg-btn ghost" href={resolve('/contactos')}>{$t('contacts.settings.open')}</a>
    {/if}
  </div>
</div>
{#if readOnly}
  <p class="hint">{$t('contacts.settings.readOnlyHint')}</p>
{/if}

<style>
  /* Same row convention as the other integration rows: label + status chip on
     the left, action(s) on the right. */
  .settings-contacts {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 6px 0;
    flex-wrap: wrap;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
  }

  .row-actions {
    display: flex;
    gap: 8px;
    align-items: center;
  }

  .connecting-hint {
    font-size: 11px;
    color: var(--text-muted);
    font-family: var(--font-mono);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin: 0 0 4px;
  }
</style>
