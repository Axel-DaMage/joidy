<script lang="ts">
  import { splitInlineCode } from '$lib/utils/inlineCode';
  import { _ } from 'svelte-i18n';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { systemConfig = $bindable(), isConfigured }: Props = $props();
</script>

<!-- Vault — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-vault-dir-label">{$_('settings.vault.directory')}</span>
      {#if isConfigured('obsidian_vault_path')}<span class="configured-badge">✓</span>{/if}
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
        bind:value={systemConfig.obsidian_vault_path}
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
    <div
      style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
      class="input-wrapper"
    >
      <span class="mono" style="color: var(--text-muted); font-size: 11px;">~</span>
      <input
        type="text"
        class="setting-input mono"
        style="border: none; background: transparent; flex: 1; padding-left: 2px;"
        placeholder={$_('settings.vault.dailyPlaceholder')}
        aria-labelledby="sv-daily-folder-label"
        autocomplete="off"
        bind:value={systemConfig.daily_notes_folder}
      />
    </div>
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-objectives-folder-label">{$_('settings.vault.objectivesFolder')}</span>
      {#if isConfigured('vault_objectives_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <div
      style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
      class="input-wrapper"
    >
      <input
        type="text"
        class="setting-input mono"
        style="border: none; background: transparent; flex: 1; padding-left: 2px;"
        placeholder="Objetivos"
        aria-labelledby="sv-objectives-folder-label"
        autocomplete="off"
        bind:value={systemConfig.vault_objectives_folder}
      />
    </div>
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-skills-folder-label">{$_('settings.vault.skillsFolder')}</span>
      {#if isConfigured('vault_skills_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <div
      style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
      class="input-wrapper"
    >
      <input
        type="text"
        class="setting-input mono"
        style="border: none; background: transparent; flex: 1; padding-left: 2px;"
        placeholder="Habilidades"
        aria-labelledby="sv-skills-folder-label"
        autocomplete="off"
        bind:value={systemConfig.vault_skills_folder}
      />
    </div>
  </div>
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sv-inbox-folder-label">{$_('settings.vault.inboxFolder')}</span>
      {#if isConfigured('vault_inbox_folder')}<span class="configured-badge">✓</span>{/if}
    </div>
    <div
      style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
      class="input-wrapper"
    >
      <input
        type="text"
        class="setting-input mono"
        style="border: none; background: transparent; flex: 1; padding-left: 2px;"
        placeholder="0 - Inbox"
        aria-labelledby="sv-inbox-folder-label"
        autocomplete="off"
        bind:value={systemConfig.vault_inbox_folder}
      />
    </div>
    <p class="hint">
      {$_('settings.vault.inboxFolderHint')}
    </p>
  </div>
  <p class="hint">
    {$_('settings.vault.writeHint')}
  </p>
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

  .input-wrapper:focus-within {
    border-color: var(--text-muted);
  }

  .configured-badge {
    font-size: 10px;
    color: var(--success);
    margin-left: 4px;
  }
</style>
