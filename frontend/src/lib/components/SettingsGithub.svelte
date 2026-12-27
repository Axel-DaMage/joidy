<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { t } from 'svelte-i18n';
  import { FolderGit2, SlidersHorizontal } from '$lib/icons';
  // Lucide dropped brand icons, so DynamicIcon name="Github" never resolved —
  // it pulled the full ~855 kB lucide chunk just to render a Circle fallback
  // (#1543). Phosphor ships the real GitHub mark; import it directly (#257).
  import { GithubLogoIcon } from 'phosphor-svelte';
  import CreateRepoModal from './CreateRepoModal.svelte';
  import SettingsGithubAdvanced from './SettingsGithubAdvanced.svelte';
  import { api } from '$lib/api';
  import { getGithubStatus } from '$lib/stores/github';
  import { showNotification } from '$lib/stores/notifications';
  import { openExternal } from '$lib/utils/openExternal';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { systemConfig = $bindable(), isConfigured }: Props = $props();

  let githubConnected = $state(false);
  let githubUsername = $state('');
  let githubAuthLoading = $state(false);
  let githubAuthError = $state('');
  let githubUserCode = $state('');
  let githubVerificationUri = $state('');
  let githubPollToken = '';
  let githubPollInterval = 5;
  let githubExpiresAt = 0;
  let githubPollTimer: ReturnType<typeof setTimeout> | null = null;
  // Set in onDestroy so in-flight async poll callbacks stop rescheduling and
  // stop mutating state after teardown (#1003).
  let destroyed = false;
  let githubUsernameInput = $state('');
  let githubConnectingUsername = $state(false);
  let showAdvancedGithub = $state(false);
  let showCreateRepoModal = $state(false);

  onMount(async () => {
    await checkGithubStatus();
  });

  onDestroy(() => {
    destroyed = true;
    if (githubPollTimer) {
      clearTimeout(githubPollTimer);
      githubPollTimer = null;
    }
  });

  async function checkGithubStatus() {
    try {
      // force: this runs right after connect/disconnect mutations and must
      // observe the fresh state — it also re-seeds the shared cache before
      // joidy:github-* events wake the other consumers (#1545).
      const status = await getGithubStatus(true);
      githubConnected = status.connected;
      githubUsername = status.username || '';
      if (githubUsername && !githubUsernameInput) {
        githubUsernameInput = githubUsername;
      }
    } catch {
      githubConnected = false;
      githubUsername = '';
    }
  }

  async function connectGithubByUsername() {
    const trimmed = (githubUsernameInput || '').trim();
    if (!trimmed) {
      githubAuthError = 'Ingresa un nombre de usuario de GitHub';
      return;
    }
    githubConnectingUsername = true;
    githubAuthError = '';
    try {
      await api.config.update({ github_username: trimmed, github_token: '' });
      systemConfig.github_username = trimmed;
      await checkGithubStatus();
      if (githubConnected) {
        showNotification(`GitHub conectado con @${githubUsername || trimmed}`, 'success');
        window.dispatchEvent(new CustomEvent('joidy:github-connected'));
      } else {
        githubAuthError = `No se encontró el usuario @${trimmed} en GitHub`;
      }
    } catch (e) {
      githubAuthError = e instanceof Error ? e.message : 'Error al conectar con usuario de GitHub';
    } finally {
      githubConnectingUsername = false;
    }
  }

  function clearGithubAuth() {
    githubAuthLoading = false;
    githubAuthError = '';
    githubUserCode = '';
    githubVerificationUri = '';
    githubPollToken = '';
    githubPollInterval = 5;
    githubExpiresAt = 0;
    if (githubPollTimer) {
      clearTimeout(githubPollTimer);
      githubPollTimer = null;
    }
  }

  async function startGithubAuth() {
    githubAuthLoading = true;
    githubAuthError = '';
    try {
      const data = await api.github.startDeviceAuth();
      githubPollToken = data.poll_token;
      githubUserCode = data.user_code;
      githubVerificationUri = data.verification_uri;
      githubPollInterval = data.interval || 5;
      githubExpiresAt = Date.now() + (data.expires_in || 900) * 1000;
      if (githubVerificationUri) {
        await openExternal(githubVerificationUri);
      }
      await pollGithubDeviceCode();
    } catch (e) {
      githubAuthError = e instanceof Error ? e.message : 'Error iniciando autenticación con GitHub';
      githubAuthLoading = false;
    }
  }

  async function pollGithubDeviceCode() {
    if (!githubPollToken) {
      clearGithubAuth();
      return;
    }
    if (Date.now() >= githubExpiresAt) {
      githubAuthError = 'El código de verificación expiró. Intenta de nuevo.';
      githubAuthLoading = false;
      return;
    }
    try {
      const result = await api.github.pollDeviceCode(githubPollToken);
      if (result.status === 'authorized') {
        await api.config.update({ github_token: result.access_token, github_username: '' });
        await checkGithubStatus();
        clearGithubAuth();
        showNotification('GitHub conectado correctamente', 'success');
        // Notify other components (e.g. the dashboard) to refresh GitHub data
        // without requiring a manual page reload.
        window.dispatchEvent(new CustomEvent('joidy:github-connected'));
        return;
      }
      if (result.status === 'denied') {
        githubAuthError = 'Acceso denegado. No se concedieron permisos.';
        githubAuthLoading = false;
        return;
      }
      if (result.status === 'expired') {
        githubAuthError = 'El código expiró. Intenta de nuevo.';
        githubAuthLoading = false;
        return;
      }
      if (result.status === 'slowdown') {
        githubPollInterval += 5;
      }
      // Don't reschedule if the panel was destroyed mid-poll (#1003).
      if (destroyed || !githubPollToken) return;
      githubPollTimer = setTimeout(pollGithubDeviceCode, githubPollInterval * 1000);
    } catch (e) {
      if (githubPollTimer) {
        clearTimeout(githubPollTimer);
        githubPollTimer = null;
      }
      githubAuthError = e instanceof Error ? e.message : 'Error verificando autorización de GitHub';
      githubAuthLoading = false;
    }
  }

  async function disconnectGithub() {
    try {
      await api.github.revoke();
    } catch {
      // Ignorar errores de revoke; de todos modos borramos el token
    }
    await api.config.update({ github_token: '', github_username: '' });
    await checkGithubStatus();
    showNotification('GitHub desconectado', 'info');
    window.dispatchEvent(new CustomEvent('joidy:github-disconnected'));
  }
</script>

<!-- GitHub Integration -->
<div class="row">
  <div class="row-label">
    <GithubLogoIcon size={13} />
    <span>GitHub</span>
    <span class="intg-status" class:on={githubConnected} class:off={!githubConnected}>
      <span class="dot"></span>{githubConnected ? 'Conectado' : 'No conectado'}
    </span>
  </div>
  {#if githubAuthLoading}
    <span class="mono" style="font-size:12px; color: var(--text-muted);">
      {#if githubUserCode}
        Código: <code
          style="margin-left:4px; color: var(--accent); font-weight:600; letter-spacing:0.05em;"
          >{githubUserCode}</code
        >
      {:else}
        Conectando…
      {/if}
    </span>
  {:else if githubConnected}
    <div style="display:flex; align-items:center; gap:8px;">
      <span class="mono" style="font-size:12px; color: var(--xp);">@{githubUsername}</span>
      <button
        type="button"
        class="intg-btn"
        onclick={() => (showCreateRepoModal = true)}
      >
        <FolderGit2 size={12} />
        <span>{$t('createRepo.button')}</span>
      </button>
      <button class="intg-btn ghost" onclick={disconnectGithub}>Desconectar</button>
    </div>
  {:else}
    <button class="intg-btn" onclick={startGithubAuth} disabled={githubAuthLoading}
      >Conectar OAuth</button
    >
  {/if}
</div>

{#if !githubConnected}
  <!-- Conexión rápida por usuario -->
  <div style="margin-top: 8px; display: flex; gap: 8px; align-items: center;">
    <input
      type="text"
      class="setting-input mono"
      style="font-size: 12px; padding: 6px 10px; flex: 1;"
      placeholder="Tu usuario de GitHub (ej: torvalds)"
      aria-label="Usuario de GitHub"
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
      {githubConnectingUsername ? 'Verificando…' : 'Conectar usuario'}
    </button>
  </div>
  <p class="hint" style="margin-top: 4px;">
    Conecta sólo con tu nombre de usuario para ver repositorios, issues y pulls públicos sin
    requerir tokens ni OAuth.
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
        ? 'Ocultar configuración avanzada'
        : 'Configuración avanzada (Tokens / OAuth App)'}</span
    >
  </button>
</div>

{#if showAdvancedGithub}
  <SettingsGithubAdvanced bind:systemConfig {isConfigured} />
{/if}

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
