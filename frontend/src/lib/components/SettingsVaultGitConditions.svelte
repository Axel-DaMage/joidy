<script lang="ts">
  import { onMount } from 'svelte';
  import { _ } from 'svelte-i18n';
  import {
    api,
    type GitSyncConditions,
    type GitSyncConditionsPatch,
    type VaultGitSchedule,
  } from '$lib/api';

  const DEFAULT_CONDITIONS: GitSyncConditions = {
    autoCommit: {
      enabled: true,
      intervalMin: 15,
      onChanges: 5,
      onSave: false,
      onIdleSec: null,
    },
    autoPush: {
      enabled: true,
      intervalMin: 60,
      onCommit: false,
      onCommits: null,
    },
    autoPull: {
      enabled: true,
      intervalMin: null,
      onStartup: true,
      beforePush: true,
    },
    commitMessage: 'vault sync: {{date}}',
    ignoreObsidianGitConfig: false,
  };

  let conditions = $state<GitSyncConditions>(structuredClone(DEFAULT_CONDITIONS));
  let savedConditions = $state<GitSyncConditions>(structuredClone(DEFAULT_CONDITIONS));
  let schedule = $state<VaultGitSchedule | null>(null);
  let obsidianGitDetected = $state(false);
  let gitignoreContent = $state('');
  let gitignoreExists = $state(false);
  let gitignoreUnavailable = $state(false);
  let gitignoreSaving = $state(false);
  let gitignoreFeedback = $state('');
  let gitignoreError = $state('');
  let loading = $state(true);
  let saving = $state(false);
  let feedback = $state('');
  let errorMsg = $state('');

  function formatCountdown(sec: number | null, enabled: boolean, fallbackMin: number | null): string {
    if (!enabled) return $_('settings.vault.gitConditions.countdownDisabled');
    const effectiveSec = sec !== null ? sec : fallbackMin !== null ? fallbackMin * 60 : null;
    if (effectiveSec === null) return $_('settings.vault.gitConditions.countdownEventDriven');
    if (effectiveSec < 60) return $_('settings.vault.gitConditions.countdownLessThanMinute');
    return $_('settings.vault.gitConditions.countdownMinutes', {
      values: { minutes: Math.max(1, Math.round(effectiveSec / 60)) },
    });
  }

  const nextCommitText = $derived(
    formatCountdown(
      schedule?.next_commit_in_sec ?? null,
      conditions.autoCommit.enabled,
      conditions.autoCommit.intervalMin
    )
  );

  const nextPushText = $derived(
    formatCountdown(
      schedule?.next_push_in_sec ?? null,
      conditions.autoPush.enabled,
      conditions.autoPush.intervalMin
    )
  );

  function selectAllOnFocus(event: FocusEvent) {
    const input = event.currentTarget as HTMLInputElement;
    setTimeout(() => input.select());
  }

  function handleOptionalIntInput(event: Event, current: number | null): number | null {
    const input = event.currentTarget as HTMLInputElement;
    const trimmed = input.value.trim();
    if (!trimmed) return null;
    if (!/^\d+$/.test(trimmed)) {
      input.value = current === null ? '' : String(current);
      return current;
    }
    const n = Number(trimmed);
    if (!Number.isSafeInteger(n) || n < 1) {
      input.value = '';
      return null;
    }
    return n;
  }

  function buildPatch(base: GitSyncConditions, next: GitSyncConditions): GitSyncConditionsPatch {
    const patch: GitSyncConditionsPatch = {};
    for (const section of ['autoCommit', 'autoPush', 'autoPull'] as const) {
      const subPatch: Record<string, unknown> = {};
      const baseSub = base[section] as unknown as Record<string, unknown>;
      const nextSub = next[section] as unknown as Record<string, unknown>;
      for (const key of Object.keys(nextSub)) {
        if (nextSub[key] !== baseSub[key]) {
          subPatch[key] = nextSub[key];
        }
      }
      if (Object.keys(subPatch).length > 0) {
        patch[section] = subPatch;
      }
    }
    if (next.commitMessage !== base.commitMessage) {
      patch.commitMessage = next.commitMessage;
    }
    if (next.ignoreObsidianGitConfig !== base.ignoreObsidianGitConfig) {
      patch.ignoreObsidianGitConfig = next.ignoreObsidianGitConfig;
    }
    return patch;
  }

  async function loadAll() {
    loading = true;
    errorMsg = '';
    try {
      const [condResult, status, gitignore] = await Promise.all([
        api.vaultGit.getConditions().then(
          (value) => ({ ok: true as const, value }),
          () => ({ ok: false as const })
        ),
        api.vaultGit.getStatus().catch(() => null),
        api.vaultGit.getGitignore().catch(() => null),
      ]);
      if (condResult.ok) {
        conditions = condResult.value;
        savedConditions = structuredClone(condResult.value);
      } else {
        errorMsg = $_('settings.vault.gitConditions.loadError');
      }
      obsidianGitDetected = Boolean(status?.worker?.obsidian_git_detected);
      schedule = status?.worker?.schedule ?? null;
      gitignoreUnavailable = gitignore === null;
      if (gitignore) {
        gitignoreContent = gitignore.content;
        gitignoreExists = gitignore.exists;
      }
    } finally {
      loading = false;
    }
  }

  async function saveConditions() {
    saving = true;
    feedback = '';
    errorMsg = '';
    try {
      const patch = buildPatch(savedConditions, conditions);
      if (Object.keys(patch).length === 0) {
        feedback = $_('settings.vault.gitConditions.noChanges');
        return;
      }
      const updated = await api.vaultGit.updateConditions(patch);
      conditions = updated;
      savedConditions = structuredClone(updated);
      const status = await api.vaultGit.getStatus().catch(() => null);
      schedule = status?.worker?.schedule ?? schedule;
      feedback = $_('settings.vault.gitConditions.saved');
    } catch {
      errorMsg = $_('settings.vault.gitConditions.saveError');
    } finally {
      saving = false;
    }
  }

  async function saveGitignore() {
    gitignoreSaving = true;
    gitignoreFeedback = '';
    gitignoreError = '';
    try {
      const updated = await api.vaultGit.updateGitignore({ content: gitignoreContent });
      gitignoreContent = updated.content;
      gitignoreExists = updated.exists;
      gitignoreUnavailable = false;
      gitignoreFeedback = $_('settings.vault.gitConditions.gitignoreSaved');
    } catch {
      gitignoreError = $_('settings.vault.gitConditions.gitignoreSaveError');
    } finally {
      gitignoreSaving = false;
    }
  }

  async function resetConditions() {
    saving = true;
    feedback = '';
    errorMsg = '';
    try {
      const reset = await api.vaultGit.resetConditions();
      conditions = reset;
      savedConditions = structuredClone(reset);
      const status = await api.vaultGit.getStatus().catch(() => null);
      schedule = status?.worker?.schedule ?? null;
      feedback = $_('settings.vault.gitConditions.resetDone');
    } catch {
      errorMsg = $_('settings.vault.gitConditions.resetError');
    } finally {
      saving = false;
    }
  }

  onMount(() => {
    void loadAll();
  });
</script>

<div class="git-cond-card" data-testid="git-sync-conditions">
  <div class="card-header">
    <div>
      <h4 class="card-title">{$_('settings.vault.gitConditions.title')}</h4>
      <p class="card-sub">{$_('settings.vault.gitConditions.subtitle')}</p>
    </div>
    <div class="preview-pills" data-testid="git-sync-preview">
      <span class="preview-pill">
        {$_('settings.vault.gitConditions.nextCommitIn', { values: { time: nextCommitText } })}
      </span>
      <span class="preview-pill">
        {$_('settings.vault.gitConditions.nextPushIn', { values: { time: nextPushText } })}
      </span>
    </div>
  </div>

  {#if loading}
    <p class="hint">{$_('settings.vault.gitConditions.loading')}</p>
  {:else}
    <!-- Auto-Commit -->
    <div class="group">
      <label class="toggle-row">
        <span class="group-title">{$_('settings.vault.gitConditions.autoCommit')}</span>
        <input
          type="checkbox"
          bind:checked={conditions.autoCommit.enabled}
          aria-label={$_('settings.vault.gitConditions.enableAutoCommit')}
        />
      </label>
      {#if conditions.autoCommit.enabled}
        <div class="fields-grid">
          <label class="field">
            <span>{$_('settings.vault.gitConditions.intervalMin')}</span>
            <input
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              class="setting-input mono"
              value={conditions.autoCommit.intervalMin ?? ''}
              onfocus={selectAllOnFocus}
              oninput={(e) => {
                conditions.autoCommit.intervalMin = handleOptionalIntInput(
                  e,
                  conditions.autoCommit.intervalMin
                );
              }}
            />
          </label>
          <label class="field">
            <span>{$_('settings.vault.gitConditions.onChanges')}</span>
            <input
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              class="setting-input mono"
              value={conditions.autoCommit.onChanges ?? ''}
              onfocus={selectAllOnFocus}
              oninput={(e) => {
                conditions.autoCommit.onChanges = handleOptionalIntInput(
                  e,
                  conditions.autoCommit.onChanges
                );
              }}
            />
          </label>
          <label class="field">
            <span>{$_('settings.vault.gitConditions.onIdleSec')}</span>
            <input
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              class="setting-input mono"
              placeholder={$_('settings.vault.gitConditions.optional')}
              value={conditions.autoCommit.onIdleSec ?? ''}
              onfocus={selectAllOnFocus}
              oninput={(e) => {
                conditions.autoCommit.onIdleSec = handleOptionalIntInput(
                  e,
                  conditions.autoCommit.onIdleSec
                );
              }}
            />
          </label>
        </div>
        <details class="gitignore-quick">
          <summary>
            <span>{$_('settings.vault.gitConditions.gitignoreQuick')}</span>
            {#if !gitignoreExists && !gitignoreUnavailable}
              <span class="gitignore-badge">{$_('settings.vault.gitConditions.gitignoreNew')}</span>
            {/if}
          </summary>
          <p class="hint">{$_('settings.vault.gitConditions.gitignoreHelp')}</p>
          {#if gitignoreUnavailable}
            <p class="feedback-err">{$_('settings.vault.gitConditions.gitignoreLoadError')}</p>
          {:else}
            <textarea
              class="setting-input mono gitignore-input"
              rows="7"
              bind:value={gitignoreContent}
              aria-label={$_('settings.vault.gitConditions.gitignoreEditor')}
              placeholder=".obsidian/&#10;*.tmp&#10;trash/"
            ></textarea>
            <div class="gitignore-actions">
              <button
                type="button"
                class="btn-secondary"
                disabled={gitignoreSaving}
                onclick={saveGitignore}
              >
                {gitignoreSaving
                  ? $_('settings.vault.gitConditions.saving')
                  : $_('settings.vault.gitConditions.saveGitignore')}
              </button>
            </div>
            {#if gitignoreFeedback}
              <p class="feedback-ok">{gitignoreFeedback}</p>
            {/if}
            {#if gitignoreError}
              <p class="feedback-err">{gitignoreError}</p>
            {/if}
          {/if}
        </details>
        <label class="toggle-row sub-toggle">
          <span>{$_('settings.vault.gitConditions.onSave')}</span>
          <input type="checkbox" bind:checked={conditions.autoCommit.onSave} />
        </label>
      {/if}
    </div>

    <!-- Auto-Push -->
    <div class="group">
      <label class="toggle-row">
        <span class="group-title">{$_('settings.vault.gitConditions.autoPush')}</span>
        <input
          type="checkbox"
          bind:checked={conditions.autoPush.enabled}
          aria-label={$_('settings.vault.gitConditions.enableAutoPush')}
        />
      </label>
      {#if conditions.autoPush.enabled}
        <div class="fields-grid">
          <label class="field">
            <span>{$_('settings.vault.gitConditions.intervalMin')}</span>
            <input
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              class="setting-input mono"
              value={conditions.autoPush.intervalMin ?? ''}
              onfocus={selectAllOnFocus}
              oninput={(e) => {
                conditions.autoPush.intervalMin = handleOptionalIntInput(
                  e,
                  conditions.autoPush.intervalMin
                );
              }}
            />
          </label>
          <label class="field">
            <span>{$_('settings.vault.gitConditions.onCommits')}</span>
            <input
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              class="setting-input mono"
              placeholder={$_('settings.vault.gitConditions.optional')}
              value={conditions.autoPush.onCommits ?? ''}
              onfocus={selectAllOnFocus}
              oninput={(e) => {
                conditions.autoPush.onCommits = handleOptionalIntInput(
                  e,
                  conditions.autoPush.onCommits
                );
              }}
            />
          </label>
        </div>
        <label class="toggle-row sub-toggle">
          <span>{$_('settings.vault.gitConditions.onCommit')}</span>
          <input type="checkbox" bind:checked={conditions.autoPush.onCommit} />
        </label>
      {/if}
    </div>

    <!-- Auto-Pull -->
    <div class="group">
      <label class="toggle-row">
        <span class="group-title">{$_('settings.vault.gitConditions.autoPull')}</span>
        <input
          type="checkbox"
          bind:checked={conditions.autoPull.enabled}
          aria-label={$_('settings.vault.gitConditions.enableAutoPull')}
        />
      </label>
      {#if conditions.autoPull.enabled}
        <div class="fields-grid">
          <label class="field">
            <span>{$_('settings.vault.gitConditions.intervalMin')}</span>
            <input
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              class="setting-input mono"
              placeholder={$_('settings.vault.gitConditions.disabled')}
              value={conditions.autoPull.intervalMin ?? ''}
              onfocus={selectAllOnFocus}
              oninput={(e) => {
                conditions.autoPull.intervalMin = handleOptionalIntInput(
                  e,
                  conditions.autoPull.intervalMin
                );
              }}
            />
          </label>
        </div>
        <label class="toggle-row sub-toggle">
          <span>{$_('settings.vault.gitConditions.onStartup')}</span>
          <input type="checkbox" bind:checked={conditions.autoPull.onStartup} />
        </label>
        <label class="toggle-row sub-toggle">
          <span>{$_('settings.vault.gitConditions.beforePush')}</span>
          <input type="checkbox" bind:checked={conditions.autoPull.beforePush} />
        </label>
      {/if}
    </div>

    <!-- Commit message & obsidian-git override -->
    <div class="group">
      <label class="field">
        <span>{$_('settings.vault.gitConditions.commitMessage')}</span>
        <input
          type="text"
          class="setting-input mono"
          bind:value={conditions.commitMessage}
          placeholder="vault sync: &#123;&#123;date&#125;&#125;"
        />
      </label>
      {#if obsidianGitDetected}
        <label class="toggle-row sub-toggle" data-testid="obsidian-git-toggle">
          <span>{$_('settings.vault.gitConditions.applyObsidianGit')}</span>
          <input
            type="checkbox"
            checked={!conditions.ignoreObsidianGitConfig}
            onchange={(e) => {
              conditions.ignoreObsidianGitConfig = !(e.currentTarget as HTMLInputElement).checked;
            }}
          />
        </label>
      {/if}
    </div>

    <div class="actions">
      <button type="button" class="btn-secondary" disabled={saving} onclick={resetConditions}>
        {$_('settings.vault.gitConditions.reset')}
      </button>
      <button type="button" class="btn-primary" disabled={saving} onclick={saveConditions}>
        {saving
          ? $_('settings.vault.gitConditions.saving')
          : $_('settings.vault.gitConditions.save')}
      </button>
    </div>

    {#if feedback}
      <p class="feedback-ok">{feedback}</p>
    {/if}
    {#if errorMsg}
      <p class="feedback-err">{errorMsg}</p>
    {/if}
  {/if}
</div>

<style>
  .git-cond-card {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .card-header {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    justify-content: space-between;
    gap: 8px;
  }

  .card-title {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .card-sub {
    margin: 2px 0 0;
    font-size: 11px;
    color: var(--text-muted);
  }

  .preview-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .preview-pill {
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-secondary);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    padding: 2px 8px;
  }

  .group {
    padding: 8px 10px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .group-title {
    font-size: 12px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 12px;
    color: var(--text-secondary);
    cursor: pointer;
  }

  .sub-toggle {
    font-size: 11px;
  }

  .fields-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 8px;
  }

  .gitignore-quick {
    border-top: 1px solid var(--border);
    padding-top: 7px;
  }

  .gitignore-quick summary {
    display: flex;
    align-items: center;
    gap: 6px;
    width: fit-content;
    font-size: 11px;
    font-weight: 600;
    color: var(--text-secondary);
    cursor: pointer;
  }

  .gitignore-badge {
    padding: 1px 6px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: var(--surface);
    color: var(--text-muted);
    font-size: 9px;
    font-weight: 500;
  }

  .gitignore-input {
    margin-top: 6px;
    min-height: 110px;
    resize: vertical;
    line-height: 1.45;
    white-space: pre;
  }

  .gitignore-actions {
    display: flex;
    justify-content: flex-end;
    margin-top: 6px;
  }

  .field {
    display: flex;
    flex-direction: column;
    gap: 4px;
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

  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
  }

  .btn-primary,
  .btn-secondary {
    font-size: 11px;
    padding: 6px 12px;
    border-radius: var(--r);
    cursor: pointer;
    border: 1px solid var(--border);
  }

  .btn-primary {
    background: var(--xp);
    color: var(--bg);
    border-color: transparent;
    font-weight: 600;
  }

  .btn-secondary {
    background: var(--elevated);
    color: var(--text-secondary);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
  }

  .feedback-ok {
    margin: 0;
    font-size: 11px;
    color: var(--success);
  }

  .feedback-err {
    margin: 0;
    font-size: 11px;
    color: var(--danger);
  }
</style>
