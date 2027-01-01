<script lang="ts">
  import { t } from 'svelte-i18n';
  import { splitInlineCode } from '$lib/utils/inlineCode';
  import { onMount } from 'svelte';
  import { LoaderCircle, Moon, Power, Sun, TriangleAlert, Copy, Check, Globe } from '$lib/icons';
  import { api, type ShareTunnelStatus } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';

  // Share tunnel (#2572, runtime toggle #2641): ephemeral public ingress
  // for shared notes, flipped on/off here instead of via .env.
  let tunnelStatus: ShareTunnelStatus | null = $state(null);
  let tunnelCopied = $state(false);
  let tunnelLoading = $state(false);
  let tunnelEnableConfirm = $state(false);
  let tunnelPollTimer: ReturnType<typeof setInterval> | null = null;

  let powerStatus: {
    docker_available: boolean;
    services: {
      name: string;
      status: 'running' | 'stopped' | 'unknown';
      healthy: boolean | null;
    }[];
    hibernating: boolean;
  } | null = $state(null);
  let powerLoading = $state(false);
  let powerActionLoading: 'sleep' | 'wake' | 'shutdown' | null = $state(null);
  let powerError = $state('');
  let powerMessage = $state('');
  let shutdownConfirm = $state(false);

  const SERVICE_LABELS: Record<string, string> = {
    postgres: 'PostgreSQL',
    api: 'API',
    'ai-service': 'AI Service',
    worker: 'Worker',
    frontend: 'Frontend',
  };

  onMount(async () => {
    await loadPowerStatus();
    try {
      tunnelStatus = await api.shareTunnel.status();
    } catch {
      tunnelStatus = null;
    }
  });

  // After enabling, cloudflared needs a few seconds to assign + register the
  // ephemeral URL — poll until `active` (or ~60s) so the URL appears in place.
  function pollTunnelUntilActive() {
    if (tunnelPollTimer) clearInterval(tunnelPollTimer);
    let attempts = 0;
    tunnelPollTimer = setInterval(async () => {
      attempts++;
      try {
        tunnelStatus = await api.shareTunnel.status();
      } catch {
        /* transient — keep polling */
      }
      if (tunnelStatus?.active || !tunnelStatus?.enabled || attempts >= 24) {
        if (tunnelPollTimer) clearInterval(tunnelPollTimer);
        tunnelPollTimer = null;
      }
    }, 2500);
  }

  async function enableTunnel() {
    tunnelLoading = true;
    try {
      tunnelStatus = await api.shareTunnel.enable();
      showNotification($t('settings.services.tunnelOnToast'), 'success');
      pollTunnelUntilActive();
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('settings.services.tunnelToggleError'), 'error');
    } finally {
      tunnelLoading = false;
      tunnelEnableConfirm = false;
    }
  }

  async function disableTunnel() {
    tunnelLoading = true;
    try {
      tunnelStatus = await api.shareTunnel.disable();
      showNotification($t('settings.services.tunnelOffToast'), 'info');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('settings.services.tunnelToggleError'), 'error');
    } finally {
      tunnelLoading = false;
    }
  }

  async function copyTunnelUrl() {
    if (!tunnelStatus?.url) return;
    try {
      await navigator.clipboard.writeText(tunnelStatus.url);
      tunnelCopied = true;
      setTimeout(() => (tunnelCopied = false), 2000);
    } catch {
      showNotification(tunnelStatus.url, 'info');
    }
  }

  async function loadPowerStatus() {
    powerLoading = true;
    powerError = '';
    try {
      powerStatus = await api.power.status();
    } catch (e) {
      powerStatus = null;
      powerError = e instanceof Error ? e.message : $t('settings.services.statusError');
    } finally {
      powerLoading = false;
    }
  }

  async function hibernateServices() {
    powerActionLoading = 'sleep';
    powerError = '';
    powerMessage = '';
    try {
      const result = await api.power.sleep();
      powerMessage = result.message;
      showNotification(result.message, 'success');
      await loadPowerStatus();
    } catch (e) {
      powerError = e instanceof Error ? e.message : $t('settings.services.hibernateError');
      showNotification(powerError, 'error');
    } finally {
      powerActionLoading = null;
    }
  }

  async function wakeServices() {
    powerActionLoading = 'wake';
    powerError = '';
    powerMessage = '';
    try {
      const result = await api.power.wake();
      powerMessage = result.message;
      showNotification(result.message, 'success');
      await loadPowerStatus();
    } catch (e) {
      powerError = e instanceof Error ? e.message : $t('settings.services.wakeError');
      showNotification(powerError, 'error');
    } finally {
      powerActionLoading = null;
    }
  }

  async function shutdownServices() {
    powerActionLoading = 'shutdown';
    powerError = '';
    powerMessage = '';
    try {
      const result = await api.power.shutdown();
      powerMessage = result.message;
      showNotification(result.message, 'info');
      await loadPowerStatus();
    } catch (e) {
      powerError = e instanceof Error ? e.message : $t('settings.services.shutdownError');
      showNotification(powerError, 'error');
    } finally {
      powerActionLoading = null;
      shutdownConfirm = false;
    }
  }
</script>

<!-- Servicios (Power Management) — el marco lo aporta SettingsSection (#1671). -->
<div class="section-content">
  {#if powerLoading}
    <p class="hint">{$t('settings.services.loading')}</p>
  {:else if !powerStatus || !powerStatus.docker_available}
    <p class="hint">
      {#each splitInlineCode($t('settings.services.dockerUnavailable')) as part, i (i)}{#if part.code}<span class="mono">{part.text}</span>{:else}{part.text}{/if}{/each}
    </p>
  {:else}
    <!-- Service status list -->
    <div class="power-service-list">
      {#each powerStatus.services as svc (svc.name)}
        <div class="power-service-row">
          <span class="power-service-name">{SERVICE_LABELS[svc.name] || svc.name}</span>
          <span
            class={['power-service-badge', { running: svc.status === 'running', stopped: svc.status !== 'running' }]}
          >
            {#if svc.status === 'running'}
              {#if svc.healthy === false}
                {$t('settings.services.unhealthy')}
              {:else}
                {$t('settings.services.running')}
              {/if}
            {:else}
              {$t('settings.services.stopped')}
            {/if}
          </span>
        </div>
      {/each}
    </div>

    {#if powerError}
      <p class="hint" style="color: var(--error);">{powerError}</p>
    {/if}
    {#if powerMessage}
      <p class="hint" style="color: var(--success);">{powerMessage}</p>
    {/if}

    <!-- Action buttons -->
    <div class="power-actions">
      {#if powerStatus.hibernating}
        <button
          class="power-btn wake"
          onclick={wakeServices}
          disabled={powerActionLoading !== null}
        >
          {#if powerActionLoading === 'wake'}
            <LoaderCircle size={12} /> {$t('settings.services.waking')}
          {:else}
            <Sun size={12} /> {$t('settings.services.wake')}
          {/if}
        </button>
      {:else}
        <button
          class="power-btn sleep"
          onclick={hibernateServices}
          disabled={powerActionLoading !== null}
          title={$t('settings.services.hibernateTitle')}
        >
          {#if powerActionLoading === 'sleep'}
            <LoaderCircle size={12} /> {$t('settings.services.hibernating')}
          {:else}
            <Moon size={12} /> {$t('settings.services.hibernate')}
          {/if}
        </button>
      {/if}

      {#if !shutdownConfirm}
        <button
          class="power-btn shutdown"
          onclick={() => (shutdownConfirm = true)}
          disabled={powerActionLoading !== null}
          title={$t('settings.services.shutdownTitle')}
        >
          <Power size={12} /> {$t('settings.services.shutdown')}
        </button>
      {:else}
        <button
          class="power-btn shutdown-confirm"
          onclick={shutdownServices}
          disabled={powerActionLoading !== null}
        >
          {#if powerActionLoading === 'shutdown'}
            <LoaderCircle size={12} /> {$t('settings.services.shuttingDown')}
          {:else}
            <TriangleAlert size={12} /> {$t('settings.services.confirmShutdown')}
          {/if}
        </button>
        <button
          class="power-btn cancel"
          onclick={() => (shutdownConfirm = false)}
          disabled={powerActionLoading !== null}
        >
          {$t('common.cancel')}
        </button>
      {/if}
    </div>

    <p class="hint">
      {#each splitInlineCode($t('settings.services.hint')) as part, i (i)}{#if part.code}<span class="mono">{part.text}</span>{:else}{part.text}{/if}{/each}
    </p>
  {/if}

  <!-- Share tunnel (#2572, runtime toggle #2641): ephemeral public ingress
       for shared notes, flipped on/off here instead of via .env. -->
  <div class="tunnel-block">
    <div class="tunnel-title"><Globe size={12} /> {$t('settings.services.tunnelTitle')}</div>
    {#if tunnelStatus === null}
      <p class="hint">{$t('settings.services.tunnelStatusError')}</p>
    {:else}
      {#if tunnelStatus.active && tunnelStatus.url}
        <div class="tunnel-url-row">
          <span class="tunnel-url mono">{tunnelStatus.url}</span>
          <button
            class="power-btn tunnel-copy"
            onclick={copyTunnelUrl}
            title={$t('settings.services.tunnelCopy')}
            aria-label={$t('settings.services.tunnelCopy')}
          >
            {#if tunnelCopied}<Check size={12} />{:else}<Copy size={12} />{/if}
          </button>
        </div>
      {:else if tunnelStatus.enabled}
        <p class="hint">
          {#each splitInlineCode($t('settings.services.tunnelPending')) as part, i (i)}{#if part.code}<span class="mono">{part.text}</span>{:else}{part.text}{/if}{/each}
        </p>
      {:else}
        <p class="hint">
          {#each splitInlineCode($t('settings.services.tunnelDisabled')) as part, i (i)}{#if part.code}<span class="mono">{part.text}</span>{:else}{part.text}{/if}{/each}
        </p>
      {/if}
      {#if tunnelStatus.enabled}
        <p class="hint">
          {#each splitInlineCode($t('settings.services.tunnelHint')) as part, i (i)}{#if part.code}<span class="mono">{part.text}</span>{:else}{part.text}{/if}{/each}
        </p>
      {/if}
      <div class="power-actions">
        {#if tunnelStatus.enabled}
          <button class="power-btn shutdown" onclick={disableTunnel} disabled={tunnelLoading}>
            {#if tunnelLoading}
              <LoaderCircle size={12} /> {$t('settings.services.tunnelWorking')}
            {:else}
              <Power size={12} /> {$t('settings.services.tunnelDisable')}
            {/if}
          </button>
        {:else if !tunnelEnableConfirm}
          <button class="power-btn" onclick={() => (tunnelEnableConfirm = true)} disabled={tunnelLoading}>
            <Globe size={12} /> {$t('settings.services.tunnelEnable')}
          </button>
        {:else}
          <button class="power-btn shutdown-confirm" onclick={enableTunnel} disabled={tunnelLoading}>
            {#if tunnelLoading}
              <LoaderCircle size={12} /> {$t('settings.services.tunnelWorking')}
            {:else}
              <TriangleAlert size={12} /> {$t('settings.services.tunnelEnableConfirm')}
            {/if}
          </button>
          <button class="power-btn cancel" onclick={() => (tunnelEnableConfirm = false)} disabled={tunnelLoading}>
            {$t('common.cancel')}
          </button>
        {/if}
      </div>
    {/if}
  </div>
</div>

<style>
  /* Restaurada: se perdió en el split #1067; el markup usaba la clase
     inválida ":global(hint)" que nunca matcheaba. */
  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }

  /* ── Power management ──────────────────────────────────────────────────── */
  .power-service-list {
    display: flex;
    flex-direction: column;
    gap: 4px;
    margin-bottom: 10px;
  }

  .power-service-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 4px 8px;
    border-radius: var(--r);
    background: var(--surface);
    font-size: 11px;
  }

  .power-service-name {
    color: var(--text-secondary);
    font-weight: 500;
  }

  .power-service-badge {
    font-size: 10px;
    font-family: var(--font-mono);
    letter-spacing: 0.02em;
  }

  .power-service-badge.running {
    color: var(--success);
  }

  .power-service-badge.stopped {
    color: var(--text-muted);
  }

  .power-actions {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    margin-bottom: 8px;
  }

  .power-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }

  .power-btn:hover:not(:disabled) {
    background: var(--elevated);
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .power-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .power-btn.sleep:hover:not(:disabled) {
    border-color: var(--info, var(--accent));
    color: var(--info, var(--accent));
  }

  .power-btn.wake:hover:not(:disabled) {
    border-color: var(--success);
    color: var(--success);
  }

  .power-btn.shutdown {
    border-color: color-mix(in srgb, var(--error) 40%, var(--border));
    color: var(--error);
  }

  .power-btn.shutdown:hover:not(:disabled) {
    background: color-mix(in srgb, var(--error) 10%, transparent);
    border-color: var(--error);
  }

  .power-btn.shutdown-confirm {
    background: var(--error);
    border-color: var(--error);
    color: var(--surface);
    font-weight: 600;
  }

  .power-btn.shutdown-confirm:hover:not(:disabled) {
    opacity: 0.9;
  }

  .power-btn.cancel {
    font-size: 10px;
    padding: 6px 10px;
  }

  /* ── Share tunnel (#2572) ─────────────────────────────────────────────── */
  .tunnel-block {
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
  }

  .tunnel-title {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    font-weight: 600;
    color: var(--text-secondary);
    margin-bottom: 6px;
  }

  .tunnel-url-row {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 4px;
  }

  .tunnel-url {
    font-size: 11px;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
