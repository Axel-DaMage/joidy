<script lang="ts">
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import { SlidersHorizontal } from '$lib/icons';
  import RepoPicker from './RepoPicker.svelte';
  import VaultSyncStatus from './VaultSyncStatus.svelte';
  import CreateRepoModal from './CreateRepoModal.svelte';
  import { api } from '$lib/api';
  import { refreshVaultGitStatus } from '$lib/stores/vaultGit';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';

  const TRUTHY_BOOLS = ['1', 'true', 'yes', 'on', 't', 'y'];

  let repoPickerOpen = $state(false);
  let createRepoOpen = $state(false);
  let githubUsername = $state('');
  let showAdvanced = $state(false);

  let enabled = $state(false);
  let commitInterval = $state('900');
  let pushInterval = $state('3600');
  let mergeStrategy = $state('merge');
  let loading = $state(true);
  let savingToggle = $state(false);
  let savingAdvanced = $state(false);
  let loadError = $state(false);

  function isTruthy(v: string | null | undefined): boolean {
    return TRUTHY_BOOLS.includes(
      (v ?? '')
        .trim()
        .replace(/^['"]|['"]$/g, '')
        .toLowerCase()
    );
  }

  onMount(async () => {
    try {
      const cfg = await api.config.get();
      enabled = isTruthy(cfg.git_sync_enabled);
      commitInterval = (cfg.git_sync_commit_interval ?? '').trim() || '900';
      pushInterval = (cfg.git_sync_push_interval ?? '').trim() || '3600';
      const ms = (cfg.git_sync_merge_strategy ?? '').trim().toLowerCase();
      mergeStrategy = ms === 'rebase' ? 'rebase' : 'merge';
    } catch (e) {
      loadError = true;
      logger.error('[SettingsVaultGit] Failed to load git sync config:', e);
    } finally {
      loading = false;
    }
  });

  function notifySaved(res: { requires_restart?: boolean; restart_reason?: string }) {
    if (res.requires_restart && res.restart_reason) {
      showNotification(res.restart_reason, 'info');
    } else {
      showNotification($t('vaultGit.settings.saved'), 'success');
    }
  }

  async function toggleEnabled() {
    if (savingToggle) return;
    const next = !enabled;
    enabled = next;
    savingToggle = true;
    try {
      const res = await api.config.update({ git_sync_enabled: next ? 'true' : 'false' });
      notifySaved(res);
      logger.info('[SettingsVaultGit] git_sync_enabled =', next);
    } catch (e) {
      enabled = !next;
      showNotification($t('vaultGit.settings.saveError'), 'error');
      logger.error('[SettingsVaultGit] Failed to toggle git sync:', e);
    } finally {
      savingToggle = false;
    }
  }

  async function saveAdvanced() {
    if (savingAdvanced) return;
    savingAdvanced = true;
    try {
      const res = await api.config.update({
        git_sync_commit_interval: commitInterval.trim(),
        git_sync_push_interval: pushInterval.trim(),
        git_sync_merge_strategy: mergeStrategy,
      });
      notifySaved(res);
      logger.info('[SettingsVaultGit] Advanced git sync settings saved');
    } catch (e) {
      showNotification($t('vaultGit.settings.saveError'), 'error');
      logger.error('[SettingsVaultGit] Failed to save advanced settings:', e);
    } finally {
      savingAdvanced = false;
    }
  }

  // #2505 — create-from-zero entry point on the Vault Git card. The backend
  // init-repo endpoint creates + inits + links atomically, so a success only
  // needs a status refresh and a toast.
  async function openCreateRepo() {
    // Username only labels the personal-account option in the modal's owner
    // select — a failed status probe must not block repo creation.
    try {
      const status = await api.github.status({ silent: true });
      githubUsername = status.username || '';
    } catch {
      githubUsername = '';
    }
    createRepoOpen = true;
  }

  async function handleCreateRepoSuccess(res: { pushed: boolean }) {
    showNotification(
      res.pushed ? $t('createRepo.successPushed') : $t('createRepo.successCommitted'),
      'success'
    );
    await refreshVaultGitStatus(true);
  }
</script>

<div class="vsg-card" data-testid="vault-git-panel">
  <div class="card-header">
    <div>
      <h4 class="card-title">{$t('vaultGit.settings.sectionTitle')}</h4>
    </div>
    <div class="enable-row">
      <span id="vsg-enabled-label" class="enable-label"
        >{$t('vaultGit.settings.enableLabel')}</span
      >
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-labelledby="vsg-enabled-label"
        class={['switch-btn', { on: enabled }]}
        disabled={loading || savingToggle}
        onclick={toggleEnabled}
      >
        <span class="switch-thumb"></span>
      </button>
    </div>
  </div>

  {#if loadError}
    <p class="feedback-err">{$t('vaultGit.settings.loadError')}</p>
  {:else}
    <VaultSyncStatus
      onOpenPicker={() => (repoPickerOpen = true)}
      onOpenCreate={openCreateRepo}
    />

    <div>
      <button
        type="button"
        class="advanced-toggle"
        aria-expanded={showAdvanced}
        onclick={() => (showAdvanced = !showAdvanced)}
      >
        <SlidersHorizontal size={11} />
        <span>{$t('vaultGit.settings.advancedToggle')}</span>
      </button>
    </div>

    {#if showAdvanced}
      <div class="advanced-group">
        <div class="advanced-grid">
          <div class="adv-field">
            <label class="field-label" for="vsg-commit-interval">
              {$t('vaultGit.settings.commitIntervalLabel')}
            </label>
            <input
              id="vsg-commit-interval"
              type="number"
              min="1"
              class="setting-input mono"
              bind:value={commitInterval}
            />
          </div>
          <div class="adv-field">
            <label class="field-label" for="vsg-push-interval">
              {$t('vaultGit.settings.pushIntervalLabel')}
            </label>
            <input
              id="vsg-push-interval"
              type="number"
              min="1"
              class="setting-input mono"
              bind:value={pushInterval}
            />
          </div>
          <div class="adv-field">
            <label class="field-label" for="vsg-merge-strategy">
              {$t('vaultGit.settings.mergeStrategyLabel')}
            </label>
            <select id="vsg-merge-strategy" class="setting-input mono" bind:value={mergeStrategy}>
              <option value="merge">{$t('vaultGit.settings.strategyMerge')}</option>
              <option value="rebase">{$t('vaultGit.settings.strategyRebase')}</option>
            </select>
          </div>
        </div>
        <div class="advanced-actions">
          <button
            type="button"
            class="btn-secondary"
            disabled={savingAdvanced}
            onclick={saveAdvanced}
          >
            {savingAdvanced ? $t('vaultGit.settings.saving') : $t('vaultGit.settings.save')}
          </button>
        </div>
        <p class="hint">{$t('vaultGit.settings.advancedHint')}</p>
      </div>
    {/if}
  {/if}
</div>

<RepoPicker
  open={repoPickerOpen}
  onClose={() => (repoPickerOpen = false)}
  onLinked={() => (repoPickerOpen = false)}
/>

<CreateRepoModal
  open={createRepoOpen}
  username={githubUsername}
  onClose={() => (createRepoOpen = false)}
  onSuccess={handleCreateRepoSuccess}
/>

<style>
  .vsg-card {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .card-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .card-title {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .enable-row {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .enable-label {
    font-size: 12px;
    color: var(--text-secondary);
    white-space: nowrap;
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
  .switch-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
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

  .hint {
    margin: 0;
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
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
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
  }
  .advanced-toggle:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .advanced-group {
    padding: 8px 10px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .advanced-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 8px;
  }

  .adv-field {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .field-label {
    font-size: 11px;
    color: var(--text-muted);
  }

  .setting-input {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 5px 8px;
    font-size: 11px;
    color: var(--text-primary);
    outline: none;
    width: 100%;
  }
  .setting-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .advanced-actions {
    display: flex;
    justify-content: flex-end;
  }

  .btn-secondary {
    font-size: 11px;
    padding: 6px 12px;
    border-radius: var(--r);
    cursor: pointer;
    border: 1px solid var(--border);
    background: var(--elevated);
    color: var(--text-secondary);
  }
  .btn-secondary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .feedback-err {
    margin: 0;
    font-size: 11px;
    color: var(--error, #ef4444);
  }

  @media (max-width: 640px) {
    .advanced-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
