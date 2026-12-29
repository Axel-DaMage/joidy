<script lang="ts">
  /**
   * One-click Google reconnect banner (#2237).
   *
   * Shown by the layout when `googleReconnectNeeded` fires — i.e. the
   * account previously held a live Google grant and it is now gone (OAuth
   * app in Testing status expires refresh tokens after ~7 days, or the
   * user revoked access). The action reuses the shared popup connect flow
   * (`startGoogleConnect`): consent URL → popup → server-side token
   * persist → status poll, so reconnecting is a single click.
   */
  import { onDestroy } from 'svelte';
  import { GoogleLogoIcon } from 'phosphor-svelte';
  import { X } from '$lib/icons';
  import { api } from '$lib/api';
  import { t } from 'svelte-i18n';
  import { showNotification } from '$lib/stores/notifications';
  import {
    googleReconnectNeeded,
    dismissGoogleReconnect,
    refreshGoogleSession,
  } from '$lib/stores/googleSession';
  import { startGoogleConnect, type GoogleConnectHandle } from '$lib/utils/googleConnect';

  let connecting = $state(false);
  let connectHandle: GoogleConnectHandle | null = null;

  onDestroy(() => connectHandle?.cancel());

  async function reconnect() {
    if (connecting) return;
    connecting = true;
    connectHandle = startGoogleConnect({
      isReady: async () => (await api.google.status()).connected,
    });
    const result = await connectHandle.done;
    connecting = false;
    connectHandle = null;
    if (result === 'connected') {
      await refreshGoogleSession();
      showNotification($t('settings.google.connected'), 'success');
    } else if (result === 'error') {
      showNotification($t('settings.google.authStartError'), 'error');
    }
    // 'timeout'/'cancelled' leave the banner up — the grant is still dead.
  }
</script>

{#if $googleReconnectNeeded}
  <div class="google-reconnect" role="alert">
    <GoogleLogoIcon size={14} />
    <span class="google-reconnect-text">
      <strong>{$t('google.sessionExpiredTitle')}</strong>
      <span class="google-reconnect-hint">{$t('google.sessionExpiredHint')}</span>
    </span>
    <button class="google-reconnect-btn" onclick={reconnect} disabled={connecting}>
      {connecting ? $t('google.reconnecting') : $t('google.reconnect')}
    </button>
    <button
      class="google-reconnect-dismiss"
      onclick={dismissGoogleReconnect}
      aria-label={$t('common.close')}
      title={$t('common.close')}
    >
      <X size={12} />
    </button>
  </div>
{/if}

<style>
  .google-reconnect {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 16px;
    background: color-mix(in srgb, var(--xp, #7c5cff) 10%, var(--elevated));
    border-bottom: 1px solid var(--border);
    color: var(--text-primary);
    font-size: 12px;
    flex-shrink: 0;
  }
  .google-reconnect-text {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
    flex: 1;
  }
  .google-reconnect-hint {
    color: var(--text-muted);
    font-size: 11px;
  }
  .google-reconnect-btn {
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    border-radius: var(--r, 6px);
    padding: 5px 12px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    transition: opacity var(--t-fast, 120ms);
  }
  .google-reconnect-btn:hover:not(:disabled) {
    opacity: 0.88;
  }
  .google-reconnect-btn:disabled {
    opacity: 0.6;
    cursor: default;
  }
  .google-reconnect-dismiss {
    background: none;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    padding: 4px;
    border-radius: var(--r, 6px);
    display: inline-flex;
    align-items: center;
  }
  .google-reconnect-dismiss:hover {
    color: var(--text-primary);
    background: var(--elevated);
  }
</style>
