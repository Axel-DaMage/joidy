<script lang="ts">
  /**
   * GitHub reconnect banner (#2489).
   *
   * Shown when the shared status probe sees a 428 `reauth_required` — the
   * stored OAuth token predates the read:org scope (#766). The CTA reuses
   * the existing device-code OAuth flow (`startGithubDeviceAuth`): the
   * verification page opens externally and the banner surfaces the user
   * code while it polls. Dismissal is sticky until the next successful
   * connect (same semantics as GoogleReconnectBanner, #2237).
   */
  import { onDestroy } from 'svelte';
  import { GithubLogoIcon } from 'phosphor-svelte';
  import { X } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { showNotification } from '$lib/stores/notifications';
  import { githubReauthNeeded, dismissGithubReauth } from '$lib/stores/github';
  import {
    startGithubDeviceAuth,
    type GithubDeviceAuthHandle,
  } from '$lib/utils/githubDeviceAuth';

  let connecting = $state(false);
  let userCode = $state('');
  let error = $state('');
  let connectHandle: GithubDeviceAuthHandle | null = null;

  onDestroy(() => connectHandle?.cancel());

  async function reconnect() {
    if (connecting) return;
    connecting = true;
    error = '';
    userCode = '';
    connectHandle = startGithubDeviceAuth({
      onCode: (code) => {
        userCode = code;
      },
    });
    const result = await connectHandle.done;
    connecting = false;
    connectHandle = null;
    if (result === 'authorized') {
      userCode = '';
      showNotification($t('settings.github.connected'), 'success');
      // The device-flow already force-refreshed the shared status cache —
      // wake the dashboard/status-bar consumers (#1545 contract).
      window.dispatchEvent(new CustomEvent('joidy:github-connected'));
    } else if (result === 'denied') {
      error = $t('settings.github.accessDenied');
    } else if (result === 'expired') {
      error = $t('settings.github.codeExpired');
    } else if (result === 'error') {
      error = $t('settings.github.authStartError');
    }
    // 'cancelled' leaves the banner up — the grant is still missing a scope.
  }
</script>

{#if $githubReauthNeeded}
  <div class="gh-reconnect" role="alert">
    <GithubLogoIcon size={14} />
    <span class="gh-reconnect-text">
      <strong>{$t('settings.github.reauthTitle')}</strong>
      <span class="gh-reconnect-hint">{$t('vaultGit.picker.reauthOrgsHint')}</span>
      {#if userCode}
        <span class="gh-reconnect-code">
          {$t('settings.github.reauthCodeHint')}
          <code class="mono">{userCode}</code>
        </span>
      {/if}
      {#if error}
        <span class="gh-reconnect-hint gh-reconnect-error">{error}</span>
      {/if}
    </span>
    <button class="gh-reconnect-btn" onclick={reconnect} disabled={connecting}>
      {connecting ? $t('settings.github.reconnecting') : $t('settings.github.reconnect')}
    </button>
    <button
      class="gh-reconnect-dismiss"
      onclick={dismissGithubReauth}
      aria-label={$t('common.close')}
      title={$t('common.close')}
    >
      <X size={12} />
    </button>
  </div>
{/if}

<style>
  .gh-reconnect {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    background: color-mix(in srgb, var(--warning, #f59e0b) 10%, var(--elevated));
    border: 1px solid color-mix(in srgb, var(--warning, #f59e0b) 45%, var(--border));
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 12px;
    flex-shrink: 0;
  }
  .gh-reconnect-text {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
    flex: 1;
  }
  .gh-reconnect-hint {
    color: var(--text-muted);
    font-size: 11px;
  }
  .gh-reconnect-code {
    color: var(--text-secondary);
    font-size: 11px;
  }
  .gh-reconnect-code code {
    color: var(--accent);
    font-weight: 600;
    letter-spacing: 0.05em;
    margin-left: 4px;
  }
  .gh-reconnect-error {
    color: var(--error);
  }
  .gh-reconnect-btn {
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    border-radius: var(--r, 6px);
    padding: 5px 12px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    transition: opacity var(--t-fast);
  }
  .gh-reconnect-btn:hover:not(:disabled) {
    opacity: 0.88;
  }
  .gh-reconnect-btn:disabled {
    opacity: 0.6;
    cursor: default;
  }
  .gh-reconnect-dismiss {
    background: none;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    padding: 4px;
    border-radius: var(--r, 6px);
    display: inline-flex;
    align-items: center;
  }
  .gh-reconnect-dismiss:hover {
    color: var(--text-primary);
    background: var(--elevated);
  }
</style>
