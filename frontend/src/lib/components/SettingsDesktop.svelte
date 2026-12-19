<script lang="ts">
  import { onMount } from 'svelte';
  import { getVersion } from '@tauri-apps/api/app';
  import { invoke } from '@tauri-apps/api/core';
  import { check, type Update } from '@tauri-apps/plugin-updater';
  import {
    CircleCheck,
    Download,
    LoaderCircle,
    Monitor,
    RefreshCw,
    RotateCcw,
    TriangleAlert,
  } from '$lib/icons';
  import { isTauriRuntime } from '$lib/utils/tauri';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  // Update lifecycle (#1911): null → checking → up-to-date | available →
  // downloading → installed | error. `pendingUpdate` holds the Update resource
  // between the "available" confirmation and the download.
  type UpdateState =
    | 'checking'
    | 'up-to-date'
    | 'available'
    | 'downloading'
    | 'installed'
    | 'error';

  const isDesktop = isTauriRuntime();

  // __APP_VERSION__ (frontend package.json, injected by Vite) is the fallback
  // when the app plugin can't report the native bundle version.
  let appVersion = $state(__APP_VERSION__);
  let serverUrl = $state('');
  let updateState = $state<UpdateState | null>(null);
  let pendingUpdate = $state<Update | null>(null);
  let downloadPercent = $state<number | null>(null);
  let updateError = $state('');

  onMount(async () => {
    if (!isDesktop) return;
    serverUrl = window.location.origin;
    try {
      appVersion = await getVersion();
    } catch (e) {
      logger.warn('Tauri getVersion() failed, keeping bundled version:', e);
    }
  });

  async function checkForUpdates() {
    updateState = 'checking';
    updateError = '';
    pendingUpdate = null;
    downloadPercent = null;
    try {
      const update = await check();
      if (update) {
        pendingUpdate = update;
        updateState = 'available';
      } else {
        updateState = 'up-to-date';
      }
    } catch (e) {
      updateError = e instanceof Error ? e.message : String(e);
      updateState = 'error';
      logger.error('Tauri update check failed:', e);
    }
  }

  async function installUpdate() {
    if (!pendingUpdate) return;
    updateState = 'downloading';
    updateError = '';
    let downloaded = 0;
    let total = 0;
    try {
      await pendingUpdate.downloadAndInstall((event) => {
        if (event.event === 'Started' && event.data.contentLength) {
          total = event.data.contentLength;
        } else if (event.event === 'Progress') {
          downloaded += event.data.chunkLength;
          if (total > 0) {
            downloadPercent = Math.min(100, Math.round((downloaded / total) * 100));
          }
        }
      });
      updateState = 'installed';
    } catch (e) {
      updateError = e instanceof Error ? e.message : String(e);
      updateState = 'error';
      logger.error('Tauri update install failed:', e);
    }
  }

  async function relaunchApp() {
    try {
      // Raw IPC for tauri-plugin-process: its JS wrapper is a thin shim over
      // this command and is intentionally not a frontend dependency (#1911).
      // If the call resolves the process is already restarting.
      await invoke('plugin:process|restart');
    } catch (e) {
      // Plugin not registered in the scaffold — manual restart still applies
      // the update, so surface the failure instead of breaking the flow.
      updateError = e instanceof Error ? e.message : String(e);
      logger.warn('Tauri relaunch failed:', e);
    }
  }
</script>

<!-- Escritorio (Tauri) — el marco (título/descripción/borde) lo aporta
     SettingsSection (#1671). Fuera del shell de escritorio no renderiza nada:
     la sección además está gated en SettingsPanel vía `desktopOnly`. -->
{#if isDesktop}
  <div class="section-content">
    <div class="row">
      <div class="row-label">
        <Monitor size={13} />
        <span>{$t('settings.desktop.version')}</span>
      </div>
      <span class="value mono">v{appVersion}</span>
    </div>

    {#if serverUrl}
      <div class="row">
        <div class="row-label">
          <span>{$t('settings.desktop.server')}</span>
        </div>
        <span class="value mono">{serverUrl}</span>
      </div>
    {/if}

    <div class="row">
      <div class="update-status" data-testid="desktop-update-status">
        {#if updateState === 'up-to-date'}
          <CircleCheck size={13} class="ok" />
          <span>{$t('settings.desktop.upToDate')}</span>
        {:else if updateState === 'available' && pendingUpdate}
          <Download size={13} />
          <span>
            {$t('settings.desktop.available', {
              values: { version: pendingUpdate.version },
            })}
          </span>
        {:else if updateState === 'installed'}
          <CircleCheck size={13} class="ok" />
          <span>{$t('settings.desktop.installed')}</span>
        {:else if updateState === 'error'}
          <TriangleAlert size={13} class="err" />
          <span>{$t('settings.desktop.error')}</span>
        {:else}
          <span class="hint-inline">{$t('settings.desktop.hint')}</span>
        {/if}
      </div>

      {#if updateState === 'available' && pendingUpdate}
        <button class="power-btn primary" onclick={installUpdate}>
          <Download size={12} />
          {$t('settings.desktop.install')}
        </button>
      {:else if updateState === 'installed'}
        <button class="power-btn primary" onclick={relaunchApp}>
          <RotateCcw size={12} />
          {$t('settings.desktop.restart')}
        </button>
      {:else}
        <button
          class="power-btn"
          onclick={checkForUpdates}
          disabled={updateState === 'checking' || updateState === 'downloading'}
        >
          {#if updateState === 'checking'}
            <LoaderCircle size={12} class="spin" />
            {$t('settings.desktop.checking')}
          {:else if updateState === 'downloading'}
            <LoaderCircle size={12} class="spin" />
            {#if downloadPercent !== null}
              {$t('settings.desktop.downloadingPercent', {
                values: { percent: downloadPercent },
              })}
            {:else}
              {$t('settings.desktop.downloading')}
            {/if}
          {:else}
            <RefreshCw size={12} />
            {$t('settings.desktop.check')}
          {/if}
        </button>
      {/if}
    </div>

    {#if updateState === 'available' && pendingUpdate?.body}
      <p class="hint">{pendingUpdate.body}</p>
    {/if}
    {#if updateError}
      <p class="hint error-detail">{updateError}</p>
    {/if}
  </div>
{/if}

<style>
  /* Idioms shared with SettingsSession/SettingsServices (#1671). */
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    padding: 6px 0;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
  }

  .value {
    font-size: 11px;
    color: var(--text-muted);
    overflow-wrap: anywhere;
    text-align: right;
  }

  .update-status {
    display: flex;
    align-items: center;
    gap: 7px;
    min-width: 0;
    font-size: 12px;
    color: var(--text-secondary);
  }
  .update-status :global(svg.ok) {
    color: var(--success, #22c55e);
    flex-shrink: 0;
  }
  .update-status :global(svg.err) {
    color: var(--error, #ef4444);
    flex-shrink: 0;
  }

  .hint-inline {
    font-size: 11px;
    color: var(--text-muted);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin: 8px 0 0;
  }
  .hint.error-detail {
    color: var(--error, #ef4444);
    overflow-wrap: anywhere;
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
    white-space: nowrap;
    flex-shrink: 0;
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
  .power-btn.primary {
    border-color: color-mix(in srgb, var(--xp, var(--accent)) 40%, var(--border));
    color: var(--xp, var(--accent));
  }
  .power-btn.primary:hover:not(:disabled) {
    background: color-mix(in srgb, var(--xp, var(--accent)) 10%, transparent);
    border-color: var(--xp, var(--accent));
  }

  /* class="spin" lands on the icon's root svg; scoped styles can't reach into
     the component, so match it as a global inside our own subtree. */
  .power-btn :global(.spin) {
    animation: spin 1s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
