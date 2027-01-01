<script lang="ts">
  import { onMount } from 'svelte';
  import { splitInlineCode } from '$lib/utils/inlineCode';
  import { _ } from 'svelte-i18n';
  import { api } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { DAILY_NOTE_DATE_FORMATS } from '$lib/utils/clock';
  import ManagedFolderPicker from './ManagedFolderPicker.svelte';
  import SettingsNotionImport from './SettingsNotionImport.svelte';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { systemConfig = $bindable(), isConfigured }: Props = $props();

  // Existing vault folders for the managed-folder pickers (#2481). The
  // listing is a convenience — failure still leaves the "new folder" input,
  // but it must be surfaced: an empty list otherwise looks like "the vault
  // has no folders".
  let vaultFolders: string[] = $state([]);
  let foldersLoadFailed = $state(false);

  onMount(async () => {
    try {
      const res = await api.folders.list();
      vaultFolders = res.folders;
    } catch (e) {
      foldersLoadFailed = true;
      logger.warn('[settingsVault] vault folder listing failed:', e);
    }
  });
</script>

<!-- Vault — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-vault-dir-label">{$_('settings.vault.directory')}</span>
      {#if isConfigured('vault_path')}<span class="configured-badge">✓</span>{/if}
    </div>
    <div
      style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
      class="input-wrapper"
    >
      <input
        type="text"
        class="setting-input mono"
        style="border: none; background: transparent; flex: 1; padding-left: 2px;"
        placeholder={$_('settings.vault.directoryPlaceholder')}
        aria-labelledby="sv-vault-dir-label"
        autocomplete="off"
        bind:value={systemConfig.vault_path}
      />
    </div>
    <p class="hint">
      {#each splitInlineCode($_('settings.vault.directoryHint')) as part, i (i)}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}
    </p>
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-daily-folder-label">{$_('settings.vault.dailyFolder')}</span>
      {#if isConfigured('daily_notes_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <ManagedFolderPicker
      bind:value={systemConfig.daily_notes_folder}
      folders={vaultFolders}
      labelId="sv-daily-folder-label"
      placeholder="Diario"
    />
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-daily-date-format-label">{$_('settings.vault.dailyDateFormat')}</span>
      {#if isConfigured('daily_notes_date_format')}<span class="configured-badge">✓</span>{/if}
    </div>
    <select
      class="setting-input mono picker-select"
      aria-labelledby="sv-daily-date-format-label"
      bind:value={systemConfig.daily_notes_date_format}
    >
      {#each DAILY_NOTE_DATE_FORMATS as fmt (fmt)}
        <option value={fmt}>{fmt}</option>
      {/each}
    </select>
    <p class="hint" style="margin-top: 2px;">
      {$_('settings.vault.dailyDateFormatHint')}
    </p>
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-objectives-folder-label">{$_('settings.vault.objectivesFolder')}</span>
      {#if isConfigured('vault_objectives_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <ManagedFolderPicker
      bind:value={systemConfig.vault_objectives_folder}
      folders={vaultFolders}
      labelId="sv-objectives-folder-label"
      placeholder="Objetivos"
    />
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-skills-folder-label">{$_('settings.vault.skillsFolder')}</span>
      {#if isConfigured('vault_skills_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <ManagedFolderPicker
      bind:value={systemConfig.vault_skills_folder}
      folders={vaultFolders}
      labelId="sv-skills-folder-label"
      placeholder="Habilidades"
    />
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-inbox-folder-label">{$_('settings.vault.inboxFolder')}</span>
      {#if isConfigured('vault_inbox_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <ManagedFolderPicker
      bind:value={systemConfig.vault_inbox_folder}
      folders={vaultFolders}
      labelId="sv-inbox-folder-label"
      placeholder="0 - Inbox"
    />
    <p class="hint">
      {$_('settings.vault.inboxFolderHint')}
    </p>
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-templates-folder-label">{$_('settings.vault.templatesFolder')}</span>
      {#if isConfigured('vault_templates_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <ManagedFolderPicker
      bind:value={systemConfig.vault_templates_folder}
      folders={vaultFolders}
      labelId="sv-templates-folder-label"
      placeholder="Templates"
    />
    <p class="hint">
      {$_('settings.vault.templatesFolderHint')}
    </p>
  </div>
  {#if foldersLoadFailed}
    <p class="hint load-error" role="alert">
      {$_('settings.vault.foldersLoadError')}
    </p>
  {/if}
  <p class="hint">
    {$_('settings.vault.writeHint')}
  </p>
  <!-- Notion export import (#2527): staged path + zip upload. -->
  <SettingsNotionImport folders={vaultFolders} />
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
  .hint code {
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--text-secondary);
    background: var(--elevated);
    padding: 1px 4px;
    border-radius: 2px;
  }
  .hint.load-error {
    color: var(--warning);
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

  .picker-select {
    cursor: pointer;
  }

  .input-wrapper:focus-within {
    border-color: var(--text-muted);
  }

  .configured-badge {
    font-size: 10px;
    color: var(--success);
    margin-left: 4px;
  }
</style>
