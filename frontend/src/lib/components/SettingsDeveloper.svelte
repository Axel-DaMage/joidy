<script lang="ts">
  import { t } from 'svelte-i18n';
  import { onMount } from 'svelte';
  import { FileText, Gauge, RotateCcw, Wrench } from '$lib/icons';
  import { devMode } from '$lib/stores/settings';
  import { onboarding } from '$lib/stores/onboarding';
  import { showNotification } from '$lib/stores/notifications';
  import { api } from '$lib/api';
  import { browser } from '$app/env';
  import DevLogViewer from './settings/DevLogViewer.svelte';
  import DevTools from './settings/DevTools.svelte';

  // ── Frontend log level (#2553) — writes the same localStorage key
  // lib/utils/logger.ts reads. The logger captures its level at module init,
  // so a reload is required for a change to take effect.
  const FE_LOG_KEY = 'joidy-log-level';
  const FE_LEVELS = ['error', 'warn', 'info', 'log', 'debug'] as const;
  const BE_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'] as const;

  let feLevel = $state<string>(browser ? (localStorage.getItem(FE_LOG_KEY) ?? '') : '');
  let beLevel = $state<string>('');
  let bePersisted = $state<boolean | null>(null);
  let beLoading = $state(false);

  onMount(async () => {
    try {
      const data = await api.diagnostics.getLogLevel();
      beLevel = data.configured;
    } catch {
      beLevel = '';
    }
  });

  function setFrontendLevel(value: string) {
    feLevel = value;
    if (!browser) return;
    if (value) {
      localStorage.setItem(FE_LOG_KEY, value);
    } else {
      localStorage.removeItem(FE_LOG_KEY);
    }
  }

  async function setBackendLevel(value: string) {
    if (!value) return;
    beLoading = true;
    try {
      const result = await api.diagnostics.setLogLevel(value);
      beLevel = result.level;
      bePersisted = result.persisted;
      showNotification(
        result.persisted
          ? $t('developer.logLevelSaved')
          : $t('developer.logLevelRuntimeOnly'),
        result.persisted ? 'success' : 'info'
      );
    } catch (e) {
      showNotification(
        e instanceof Error ? e.message : $t('developer.logLevelError'),
        'error'
      );
    } finally {
      beLoading = false;
    }
  }
</script>

<!-- Desarrollador — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <div class="row">
    <div class="row-label"><span>{$t('settings.developer.repository')}</span></div>
    <a
      href="https://github.com/Axel-DaMage/joidy"
      target="_blank"
      rel="noopener noreferrer"
      class="mono"
      style="font-size:11px; color: var(--text-secondary);">github.com/Axel-DaMage/joidy</a
    >
  </div>

  <div class="row">
    <div class="row-label">
      <Wrench size={13} />
      <span>{$t('settings.developer.devMode')}</span>
    </div>
    <button class="toggle" onclick={() => devMode.toggle()}>
      <span class={{ active: !$devMode }}>{$t('settings.developer.off')}</span>
      <span class="sep">/</span>
      <span class={{ active: $devMode }}>{$t('settings.developer.on')}</span>
    </button>
  </div>
  <p class="hint">{$t('settings.developer.devModeHint')}</p>

  <div class="row">
    <div class="row-label">
      <RotateCcw size={13} />
      <span>{$t('settings.developer.tour')}</span>
    </div>
    <button class="toggle" onclick={() => onboarding.startTour()}>{$t('settings.developer.restartTour')}</button>
  </div>
  <p class="hint">{$t('settings.developer.tourHint')}</p>

  <!-- Log levels (#2553) -->
  <div class="row">
    <div class="row-label">
      <Gauge size={13} />
      <span>{$t('developer.logLevelFrontend')}</span>
    </div>
    <select class="level-select" value={feLevel} onchange={(e) => setFrontendLevel(e.currentTarget.value)}>
      <option value="">{$t('developer.logLevelDefault')}</option>
      {#each FE_LEVELS as lvl (lvl)}
        <option value={lvl}>{lvl}</option>
      {/each}
    </select>
  </div>
  <p class="hint">{$t('developer.logLevelFrontendHint')}</p>

  <div class="row">
    <div class="row-label">
      <Gauge size={13} />
      <span>{$t('developer.logLevelBackend')}</span>
    </div>
    <select
      class="level-select"
      value={beLevel}
      disabled={beLoading || !beLevel}
      onchange={(e) => setBackendLevel(e.currentTarget.value)}
    >
      {#if !beLevel}<option value="">—</option>{/if}
      {#each BE_LEVELS as lvl (lvl)}
        <option value={lvl}>{lvl}</option>
      {/each}
    </select>
  </div>
  <p class="hint">
    {$t('developer.logLevelBackendHint')}
    {#if bePersisted === false}<span class="warn-note">{$t('developer.logLevelRuntimeOnly')}</span>{/if}
  </p>

  <!-- Log viewer (#2553) -->
  <div class="row">
    <div class="row-label">
      <FileText size={13} />
      <span>{$t('developer.logs')}</span>
    </div>
  </div>
  <DevLogViewer />

  <!-- Diagnostics, agent context, /debug, docs links (#2553) -->
  <DevTools />
</div>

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

  .warn-note {
    color: var(--warning, #d8a657);
  }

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
  .toggle .active {
    color: var(--text-primary);
  }
  .toggle .sep {
    color: var(--border);
  }

  .level-select {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-mono);
    padding: 3px 6px;
    cursor: pointer;
  }
  .level-select:disabled {
    opacity: 0.5;
  }
</style>
