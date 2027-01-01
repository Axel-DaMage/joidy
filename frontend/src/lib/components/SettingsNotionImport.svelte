<script lang="ts">
  // Notion export import UI (#2527, phase 3 of #2493): two entry points —
  // a server-side export directory already staged inside the vault mount,
  // or a .zip upload the API unzips in a hidden staging dir. Both run the
  // same pipeline and return the same {created, updated, skipped, failed,
  // warnings} report, rendered below the controls.
  import { _, t } from 'svelte-i18n';
  import { api, type NotionImportReport } from '$lib/api';
  import { Upload, LoaderCircle } from '$lib/icons';
  import { rise } from '$lib/utils/motion';
  import ManagedFolderPicker from './ManagedFolderPicker.svelte';
  import { logger } from '$lib/utils/logger';

  interface Props {
    /** Existing vault folders for the target-folder picker (GET /folders/). */
    folders?: string[];
  }

  let { folders = [] }: Props = $props();

  let exportPath = $state('');
  // '' keeps the backend default ("Notion") — ManagedFolderPicker convention.
  let targetFolder = $state('');
  let dryRun = $state(false);
  // '', 'path' or 'zip' — which action is in flight (both stay disabled).
  let importing = $state<'' | 'path' | 'zip'>('');
  let report = $state<NotionImportReport | null>(null);
  let error = $state('');
  let zipInput: HTMLInputElement;

  const busy = $derived(importing !== '');
  const pathReady = $derived(exportPath.trim().length > 0);

  function fail(e: unknown) {
    logger.warn('[SettingsNotionImport] import failed:', e);
    report = null;
    error = e instanceof Error && e.message ? e.message : $t('settings.vault.import.error');
  }

  async function importFromPath() {
    if (busy || !pathReady) return;
    importing = 'path';
    error = '';
    report = null;
    try {
      report = await api.vaultImport.notion({
        export_path: exportPath.trim(),
        target_folder: targetFolder.trim() || null,
        dry_run: dryRun,
      });
    } catch (e) {
      fail(e);
    } finally {
      importing = '';
    }
  }

  async function importFromZip(file: File | undefined) {
    if (busy || !file) return;
    importing = 'zip';
    error = '';
    report = null;
    try {
      report = await api.vaultImport.notionUpload(file, {
        targetFolder: targetFolder.trim() || undefined,
        dryRun,
      });
    } catch (e) {
      fail(e);
    } finally {
      importing = '';
    }
  }

  function onZipPicked(e: Event) {
    const input = e.target as HTMLInputElement;
    const file = input.files?.[0];
    // Reset so picking the same file twice still fires change.
    input.value = '';
    void importFromZip(file);
  }
</script>

<div class="notion-import" data-testid="notion-import">
  <div class="row-label">
    <span id="ni-title-label">{$_('settings.vault.import.title')}</span>
  </div>

  <div class="import-actions">
    <button
      type="button"
      class="btn-secondary"
      disabled={busy}
      onclick={() => zipInput?.click()}
    >
      {#if importing === 'zip'}<span class="spin"><LoaderCircle size={11} /></span>{:else}<Upload
          size={11}
        />{/if}
      {importing === 'zip'
        ? $_('settings.vault.import.running')
        : $_('settings.vault.import.zipButton')}
    </button>
    <label class="dry-run">
      <input type="checkbox" bind:checked={dryRun} disabled={busy} />
      {$_('settings.vault.import.dryRun')}
    </label>
  </div>
  <input
    bind:this={zipInput}
    type="file"
    accept=".zip,application/zip,application/x-zip-compressed"
    class="file-input"
    aria-hidden="true"
    tabindex="-1"
    onchange={onZipPicked}
  />
  <p class="hint">{$_('settings.vault.import.hint')}</p>

  <details class="advanced">
    <summary>{$_('settings.vault.import.advanced')}</summary>
    <div class="advanced-body">
      <div class="row-label">
        <span id="ni-target-label">{$_('settings.vault.import.targetFolder')}</span>
      </div>
      <ManagedFolderPicker
        bind:value={targetFolder}
        {folders}
        labelId="ni-target-label"
        placeholder="Notion"
      />

      <div class="row-label">
        <span id="ni-path-label">{$_('settings.vault.import.pathLabel')}</span>
      </div>
      <div
        style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
        class="input-wrapper"
      >
        <input
          type="text"
          class="setting-input mono"
          style="border: none; background: transparent; flex: 1; padding-left: 2px;"
          placeholder={$_('settings.vault.import.pathPlaceholder')}
          aria-labelledby="ni-path-label"
          autocomplete="off"
          disabled={busy}
          bind:value={exportPath}
        />
      </div>
      <p class="hint">{$_('settings.vault.import.pathHint')}</p>

      <div class="import-actions">
        <button
          type="button"
          class="btn-secondary"
          disabled={busy || !pathReady}
          onclick={importFromPath}
        >
          {#if importing === 'path'}<span class="spin"><LoaderCircle size={11} /></span>{/if}
          {importing === 'path'
            ? $_('settings.vault.import.running')
            : $_('settings.vault.import.run')}
        </button>
      </div>
    </div>
  </details>

  {#if error}
    <p class="feedback-err" role="alert">{error}</p>
  {/if}

  {#if report}
    <div class="import-report" in:rise={{ y: 8 }}>
      <p class="report-title">
        {report.dry_run
          ? $t('settings.vault.import.dryRunReport')
          : $t('settings.vault.import.report')}
      </p>
      <div class="report-counts">
        <span class="count created"
          >{$t('settings.vault.import.created', {
            values: { count: report.created.length },
          })}</span
        >
        <span class="count updated"
          >{$t('settings.vault.import.updated', {
            values: { count: report.updated.length },
          })}</span
        >
        <span class="count skipped"
          >{$t('settings.vault.import.skipped', {
            values: { count: report.skipped.length },
          })}</span
        >
        <span class="count failed"
          >{$t('settings.vault.import.failed', {
            values: { count: report.failed.length },
          })}</span
        >
      </div>
      {#if report.failed.length}
        <ul class="report-list failed">
          {#each report.failed.slice(0, 10) as p (p)}<li class="mono">{p}</li>{/each}
          {#if report.failed.length > 10}
            <li>{$t('settings.vault.import.more', { values: { count: report.failed.length - 10 } })}</li>
          {/if}
        </ul>
      {/if}
      {#if report.warnings.length}
        <ul class="report-list">
          {#each report.warnings.slice(0, 10) as w (w)}<li>{w}</li>{/each}
          {#if report.warnings.length > 10}
            <li>{$t('settings.vault.import.more', { values: { count: report.warnings.length - 10 } })}</li>
          {/if}
        </ul>
      {/if}
    </div>
  {/if}
</div>

<style>
  .notion-import {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 6px 0;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
  }

  .input-wrapper:focus-within {
    border-color: var(--text-muted);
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

  .import-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .btn-secondary {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    padding: 6px 12px;
    border-radius: var(--r);
    cursor: pointer;
    border: 1px solid var(--border);
    background: var(--elevated);
    color: var(--text-secondary);
  }
  .btn-secondary:hover:not(:disabled) {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }
  .btn-secondary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .advanced {
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }
  .advanced summary {
    padding: 6px 10px;
    font-size: 11px;
    color: var(--text-secondary);
    cursor: pointer;
    user-select: none;
  }
  .advanced summary:hover {
    color: var(--text-primary);
  }
  .advanced-body {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 0 10px 10px;
  }

  .dry-run {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    color: var(--text-secondary);
    cursor: pointer;
  }

  .file-input {
    display: none;
  }

  .hint {
    margin: 0;
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
  }

  .feedback-err {
    margin: 0;
    font-size: 11px;
    color: var(--error, #ef4444);
  }

  .import-report {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px 10px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .report-title {
    margin: 0;
    font-size: 11px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .report-counts {
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
  }

  .count {
    font-size: 11px;
    font-family: var(--font-mono);
  }
  .count.created {
    color: var(--success);
  }
  .count.updated {
    color: var(--xp);
  }
  .count.skipped {
    color: var(--text-muted);
  }
  .count.failed {
    color: var(--error, #ef4444);
  }

  .report-list {
    margin: 0;
    padding-left: 16px;
    font-size: 10px;
    color: var(--text-secondary);
    max-height: 140px;
    overflow: auto;
    line-height: 1.5;
  }
  .report-list.failed li {
    color: var(--error, #ef4444);
  }
  .report-list .mono,
  .mono {
    font-family: var(--font-mono);
  }

  .spin {
    display: inline-flex;
    animation: spin 1s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
