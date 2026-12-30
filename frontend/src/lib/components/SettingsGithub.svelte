<script lang="ts">
  import { t } from 'svelte-i18n';
  import { onMount } from 'svelte';
  import { FolderGit2, SlidersHorizontal } from '$lib/icons';
  // Lucide dropped brand icons, so DynamicIcon name="Github" never resolved —
  // it pulled the full ~855 kB lucide chunk just to render a Circle fallback
  // (#1543). Phosphor ships the real GitHub mark; import it directly (#257).
  import { GithubLogoIcon } from 'phosphor-svelte';
  import CreateRepoModal from './CreateRepoModal.svelte';
  import GithubDeviceAuthDialog from './GithubDeviceAuthDialog.svelte';
  import SettingsGithubAdvanced from './SettingsGithubAdvanced.svelte';
  import { api } from '$lib/api';
  import { getGithubStatus } from '$lib/stores/github';
  import { showNotification } from '$lib/stores/notifications';
  import type { GithubDeviceAuthResult } from '$lib/utils/githubDeviceAuth';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { systemConfig = $bindable(), isConfigured }: Props = $props();

  let githubConnected = $state(false);
  // #2489 — token predates read:org: the connect button doubles as the
  // reconnect flow; the hint explains why it's needed.
  let githubReauth = $state(false);
  let githubUsername = $state('');
  let githubAuthLoading = $state(false);
  let githubAuthError = $state('');
  // Inline code display stays as the degraded fallback while the connect
  // dialog is open — e.g. when the browser blocked the auto-opened
  // verification tab (#2504).
  let githubUserCode = $state('');
  let showGithubConnectDialog = $state(false);
  let githubUsernameInput = $state('');
  let githubConnectingUsername = $state(false);
  let showAdvancedGithub = $state(false);
  let showCreateRepoModal = $state(false);

  onMount(async () => {
    await checkGithubStatus();
  });

  async function checkGithubStatus() {
    try {
      // force: this runs right after connect/disconnect mutations and must
      // observe the fresh state — it also re-seeds the shared cache before
      // joidy:github-* events wake the other consumers (#1545).
      const status = await getGithubStatus(true);
      githubConnected = status.connected;
      githubReauth = status.reauthRequired === true;
      githubUsername = status.username || '';
      if (githubUsername && !githubUsernameInput) {
        githubUsernameInput = githubUsername;
      }
    } catch {
      githubConnected = false;
      githubReauth = false;
      githubUsername = '';
    }
  }

  async function connectGithubByUsername() {
    const trimmed = (githubUsernameInput || '').trim();
    if (!trimmed) {
      githubAuthError = $t('settings.github.usernameRequired');
      return;
    }
    githubConnectingUsername = true;
    githubAuthError = '';
    try {
      await api.config.update({ github_username: trimmed, github_token: '' });
      systemConfig.github_username = trimmed;
      await checkGithubStatus();
      if (githubConnected) {
        showNotification($t('settings.github.connectedAs', { values: { username: githubUsername || trimmed } }), 'success');
        window.dispatchEvent(new CustomEvent('joidy:github-connected'));
      } else {
        githubAuthError = $t('settings.github.userNotFound', { values: { username: trimmed } });
      }
    } catch (e) {
      githubAuthError = e instanceof Error ? e.message : $t('settings.github.connectError');
    } finally {
      githubConnectingUsername = false;
    }
  }

  // The connect dialog owns the device-flow polling lifecycle
  // (lib/utils/githubDeviceAuth.ts); the panel only mirrors its callbacks.
  function startGithubAuth() {
    githubAuthLoading = true;
    githubAuthError = '';
    githubUserCode = '';
    showGithubConnectDialog = true;
  }

  function onGithubAuthCode(code: string) {
    githubUserCode = code;
  }

  async function onGithubAuthResult(result: GithubDeviceAuthResult) {
    if (result !== 'authorized') return;
    // Backend persists GITHUB_TOKEN server-side during the OAuth exchange
    // (#2144 / #2189) and the flow already force-refreshed the shared status
    // cache past any stale in-flight poll (#2504) — re-read it so the badge
    // flips without a manual refresh.
    await checkGithubStatus();
    // Flip the badge immediately — the dialog keeps its success state for
    // ~1s before auto-closing, but the row must not wait on it (#2504).
    githubAuthLoading = false;
    showNotification($t('settings.github.connected'), 'success');
    // Notify other components (e.g. the dashboard) to refresh GitHub data
    // without requiring a manual page reload.
    window.dispatchEvent(new CustomEvent('joidy:github-connected'));
  }

  function onGithubAuthClose() {
    showGithubConnectDialog = false;
    githubAuthLoading = false;
    githubUserCode = '';
  }

  async function disconnectGithub() {
    try {
      await api.github.revoke();
    } catch {
      // Ignorar errores de revoke; de todos modos borramos el token
    }
    await api.config.update({ github_token: '', github_username: '' });
    await checkGithubStatus();
    showNotification($t('settings.github.disconnected'), 'info');
    window.dispatchEvent(new CustomEvent('joidy:github-disconnected'));
  }
</script>

<!-- GitHub Integration -->
<div class="row">
  <div class="row-label">
    <GithubLogoIcon size={13} />
    <span>GitHub</span>
    <span class={['intg-status', { on: githubConnected, off: !githubConnected }]}>
      <span class="dot"></span>{githubConnected ? $t('settings.status.connected') : $t('settings.status.disconnected')}
    </span>
  </div>
  {#if githubAuthLoading}
    <span class="mono" style="font-size:12px; color: var(--text-muted);">
      {#if githubUserCode}
        {$t('settings.github.code')} <code
          style="margin-left:4px; color: var(--accent); font-weight:600; letter-spacing:0.05em;"
          >{githubUserCode}</code
        >
      {:else}
        {$t('settings.github.connecting')}
      {/if}
    </span>
  {:else if githubConnected}
    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
      <span class="mono" style="font-size:12px; color: var(--xp);">@{githubUsername}</span>
      <button
        type="button"
        class="intg-btn"
        onclick={() => (showCreateRepoModal = true)}
      >
        <FolderGit2 size={12} />
        <span>{$t('createRepo.button')}</span>
      </button>
      <button class="intg-btn ghost" onclick={disconnectGithub}>{$t('settings.status.disconnect')}</button>
    </div>
  {:else}
    <button class="intg-btn" onclick={startGithubAuth} disabled={githubAuthLoading}
      >{$t('settings.github.connectOauth')}</button
    >
  {/if}
</div>

{#if githubReauth}
  <p class="hint" style="color: var(--warning, #f59e0b); margin-top: 4px;">
    {$t('vaultGit.picker.reauthOrgsHint')}
  </p>
{/if}

{#if !githubConnected}
  <!-- Conexión rápida por usuario -->
  <div style="margin-top: 8px; display: flex; gap: 8px; align-items: center;">
    <input
      type="text"
      class="setting-input mono"
      style="font-size: 12px; padding: 6px 10px; flex: 1;"
      placeholder={$t('settings.github.usernamePlaceholder')}
      aria-label={$t('settings.github.usernameLabel')}
      autocomplete="off"
      bind:value={githubUsernameInput}
      onkeydown={(e) => {
        if (e.key === 'Enter') connectGithubByUsername();
      }}
    />
    <button
      class="intg-btn"
      style="white-space: nowrap;"
      onclick={connectGithubByUsername}
      disabled={githubConnectingUsername || !githubUsernameInput.trim()}
    >
      {githubConnectingUsername ? $t('settings.github.verifying') : $t('settings.github.connectUser')}
    </button>
  </div>
  <p class="hint" style="margin-top: 4px;">
    {$t('settings.github.usernameHint')}
  </p>
{/if}

{#if githubAuthError && !githubAuthLoading}
  <p class="hint" style="color:var(--error); margin-top: 6px;">{githubAuthError}</p>
{/if}

<!-- Botón para alternar configuración manual/avanzada -->
<div style="margin-top: 10px;">
  <button
    type="button"
    class="toggle"
    style="font-size: 10px; padding: 3px 8px;"
    aria-expanded={showAdvancedGithub}
    onclick={() => (showAdvancedGithub = !showAdvancedGithub)}
  >
    <SlidersHorizontal size={11} />
    <span
      >{showAdvancedGithub
        ? $t('settings.github.hideAdvanced')
        : $t('settings.github.showAdvanced')}</span
    >
  </button>
</div>

{#if showAdvancedGithub}
  <SettingsGithubAdvanced bind:systemConfig {isConfigured} />
{/if}

<GithubDeviceAuthDialog
  open={showGithubConnectDialog}
  onClose={onGithubAuthClose}
  onCode={onGithubAuthCode}
  onResult={(result) => void onGithubAuthResult(result)}
/>

<CreateRepoModal
  open={showCreateRepoModal}
  username={githubUsername}
  onClose={() => (showCreateRepoModal = false)}
  onSuccess={(res) => {
    showNotification(
      res.pushed ? $t('createRepo.successPushed') : $t('createRepo.successCommitted'),
      'success'
    );
  }}
/>

<style>
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 0;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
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

  /* Restaurado: se perdió en el split #1067 (vivía en SettingsPanel). */
  .toggle {
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 3px 8px;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 4px;
    white-space: nowrap;
    transition: border-color var(--t-fast);
  }

  .toggle:hover {
    border-color: var(--text-muted);
  }

</style>
