<script lang="ts">
  import { splitInlineCode } from '$lib/utils/inlineCode';
  import { _ } from 'svelte-i18n';
  import { GitBranch, Link, SlidersHorizontal } from '$lib/icons';
  import RepoPicker from './RepoPicker.svelte';
  import VaultSyncStatus from './VaultSyncStatus.svelte';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { systemConfig = $bindable(), isConfigured }: Props = $props();

  let repoPickerOpen = $state(false);
  let showAdvancedGitSync = $state(false);

  const TRUTHY_BOOLS = ['1', 'true', 'yes', 'on', 't', 'y'];
  const gitSyncEnabled = $derived(
    TRUTHY_BOOLS.includes(
      (systemConfig.git_sync_enabled ?? '')
        .trim()
        .replace(/^['"]|['"]$/g, '')
        .toLowerCase()
    )
  );

  function toggleGitSync() {
    systemConfig.git_sync_enabled = gitSyncEnabled ? 'false' : 'true';
  }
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

  <!-- Vault Git Sync (#769) -->
  <div class="git-sync-section">
    <div class="git-sync-header">
      <div class="row-label">
        <GitBranch size={14} />
        <span class="git-sync-title">{$_('vaultGit.settings.sectionTitle')}</span>
      </div>
      <button
        type="button"
        class="git-sync-link-btn"
        onclick={() => (repoPickerOpen = true)}
      >
        <Link size={12} />
        <span>{$_('vaultGit.settings.linkRepoButton')}</span>
      </button>
    </div>

    <VaultSyncStatus onOpenPicker={() => (repoPickerOpen = true)} />

    <div class="row">
      <div class="row-label">
        <span id="sv-git-sync-enabled-label">{$_('vaultGit.settings.enableLabel')}</span>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={gitSyncEnabled}
        aria-labelledby="sv-git-sync-enabled-label"
        class="switch-btn"
        class:on={gitSyncEnabled}
        onclick={toggleGitSync}
      >
        <span class="switch-thumb"></span>
      </button>
    </div>
    <p class="hint" style="margin-top: 0;">{$_('vaultGit.settings.enableHint')}</p>

    <div>
      <button
        type="button"
        class="advanced-toggle"
        aria-expanded={showAdvancedGitSync}
        onclick={() => (showAdvancedGitSync = !showAdvancedGitSync)}
      >
        <SlidersHorizontal size={11} />
        <span>{$_('vaultGit.settings.advancedToggle')}</span>
      </button>
    </div>

    {#if showAdvancedGitSync}
      <div class="git-sync-advanced">
        <div class="adv-field">
          <label class="row-label" for="sv-commit-interval">
            {$_('vaultGit.settings.commitIntervalLabel')}
          </label>
          <input
            id="sv-commit-interval"
            type="number"
            min="5"
            step="5"
            class="setting-input mono"
            value={systemConfig.git_sync_commit_interval}
            oninput={(e) => (systemConfig.git_sync_commit_interval = e.currentTarget.value)}
          />
        </div>
        <div class="adv-field">
          <label class="row-label" for="sv-push-interval">
            {$_('vaultGit.settings.pushIntervalLabel')}
          </label>
          <input
            id="sv-push-interval"
            type="number"
            min="10"
            step="10"
            class="setting-input mono"
            value={systemConfig.git_sync_push_interval}
            oninput={(e) => (systemConfig.git_sync_push_interval = e.currentTarget.value)}
          />
        </div>
        <div class="adv-field">
          <label class="row-label" for="sv-merge-strategy">
            {$_('vaultGit.settings.mergeStrategyLabel')}
          </label>
          <select
            id="sv-merge-strategy"
            class="setting-input mono"
            bind:value={systemConfig.git_sync_merge_strategy}
          >
            <option value="merge">{$_('vaultGit.settings.strategyMerge')}</option>
            <option value="rebase">{$_('vaultGit.settings.strategyRebase')}</option>
          </select>
        </div>
      </div>
    {/if}
  </div>
</div>

<RepoPicker
  open={repoPickerOpen}
  onClose={() => (repoPickerOpen = false)}
  onLinked={() => (repoPickerOpen = false)}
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

  .git-sync-section {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-top: 16px;
    padding: 14px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .git-sync-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .git-sync-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .git-sync-link-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 10px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
    transition:
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .git-sync-link-btn:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }

  .switch-btn {
    position: relative;
    width: 34px;
    height: 18px;
    padding: 2px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
    transition:
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .switch-btn.on {
    background: var(--accent, var(--xp));
    border-color: var(--accent, var(--xp));
  }
  .switch-thumb {
    display: block;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--text-secondary);
    transition: transform var(--t-fast);
  }
  .switch-btn.on .switch-thumb {
    background: var(--bg);
    transform: translateX(16px);
  }

  .advanced-toggle {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 8px;
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    font-size: 10px;
    font-family: var(--font-mono);
    cursor: pointer;
  }
  .advanced-toggle:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .git-sync-advanced {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
    padding-top: 6px;
  }

  .adv-field {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  @media (max-width: 640px) {
    .git-sync-advanced {
      grid-template-columns: 1fr;
    }
  }
</style>
