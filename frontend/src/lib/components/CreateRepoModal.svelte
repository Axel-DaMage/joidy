<script module lang="ts">
  export const REPO_NAME_RE = /^[a-z0-9]([a-z0-9-])*[a-z0-9]$/;
</script>

<script lang="ts">
  import { onDestroy } from 'svelte';
  import { t } from 'svelte-i18n';
  import {
    CheckCircle2,
    ExternalLink,
    GitBranch,
    Globe,
    LoaderCircle,
    Lock,
    XCircle,
  } from '$lib/icons';
  import ModalDialog from './ModalDialog.svelte';
  import { api } from '$lib/api';
  import { openExternal } from '$lib/utils/openExternal';

  interface OrgOption {
    login: string;
    name: string | null;
  }

  interface InitResult {
    ok: boolean;
    partial: boolean;
    repoUrl: string;
    cloneUrl: string;
    fullName: string;
    branch: string;
    commitSha: string | null;
    pushed: boolean;
    remote: string;
    gitignoreCreated: boolean;
    failedStep: string | null;
    detail: string;
  }

  type StepId = 'create' | 'init' | 'commit' | 'push';
  type StepState = 'pending' | 'active' | 'done' | 'error';

  interface Props {
    open?: boolean;
    username?: string;
    onClose?: () => void;
    // eslint-disable-next-line no-unused-vars -- callback signature param
    onSuccess?: (result: InitResult) => void;
  }

  const { open = false, username = '', onClose, onSuccess }: Props = $props();

  let name = $state('');
  let description = $state('');
  let isPrivate = $state(true);
  let selectedOrg = $state('');
  let branch = $state('main');
  let commitMessage = $state('Initial commit from Joidy');
  let autoPush = $state(true);

  let orgs = $state<OrgOption[]>([]);
  let orgsLoaded = $state(false);
  let touchedName = $state(false);

  let submitting = $state(false);
  let errorMsg = $state('');
  let result = $state<InitResult | null>(null);
  let stepStates = $state<Record<StepId, StepState>>({
    create: 'pending',
    init: 'pending',
    commit: 'pending',
    push: 'pending',
  });

  let progressTimers: ReturnType<typeof setTimeout>[] = [];

  const trimmedName = $derived(name.trim());
  const isNameValid = $derived(REPO_NAME_RE.test(trimmedName));
  const showNameError = $derived((touchedName || trimmedName.length > 0) && !isNameValid);
  const canSubmit = $derived(isNameValid && branch.trim().length > 0 && !submitting);

  const visibleSteps = $derived<StepId[]>(
    autoPush ? ['create', 'init', 'commit', 'push'] : ['create', 'init', 'commit']
  );

  function clearTimers() {
    for (const id of progressTimers) clearTimeout(id);
    progressTimers = [];
  }

  function resetForm() {
    clearTimers();
    name = '';
    description = '';
    isPrivate = true;
    selectedOrg = '';
    branch = 'main';
    commitMessage = 'Initial commit from Joidy';
    autoPush = true;
    touchedName = false;
    submitting = false;
    errorMsg = '';
    result = null;
    stepStates = { create: 'pending', init: 'pending', commit: 'pending', push: 'pending' };
  }

  async function loadOrgs() {
    if (orgsLoaded) return;
    orgsLoaded = true;
    try {
      const res = await api.github.orgs({ silent: true });
      orgs = (res.orgs || []).map((o) => ({ login: o.login, name: o.name }));
    } catch {
      orgs = [];
    }
  }

  $effect(() => {
    if (open) {
      loadOrgs();
    }
  });

  onDestroy(() => {
    clearTimers();
  });

  function handleClose() {
    if (submitting) return;
    resetForm();
    onClose?.();
  }

  function stepLabel(step: StepId): string {
    if (step === 'create') return $t('createRepo.stepCreate');
    if (step === 'init') return $t('createRepo.stepInit');
    if (step === 'commit') return $t('createRepo.stepCommit');
    return $t('createRepo.stepPush');
  }

  function startProgressSimulation() {
    clearTimers();
    stepStates = {
      create: 'active',
      init: 'pending',
      commit: 'pending',
      push: 'pending',
    };
    const steps = visibleSteps;
    steps.forEach((_, idx) => {
      if (idx === 0) return;
      const timer = setTimeout(() => {
        if (!submitting) return;
        const next: Record<StepId, StepState> = { ...stepStates };
        for (let i = 0; i < idx; i++) next[steps[i]] = 'done';
        next[steps[idx]] = 'active';
        stepStates = next;
      }, idx * 450);
      progressTimers.push(timer);
    });
  }

  function finalizeStepsForPartial(failedStep: string | null) {
    const order: StepId[] = ['create', 'init', 'commit', 'push'];
    const mapped: StepId =
      failedStep === 'push'
        ? 'push'
        : failedStep === 'commit'
          ? 'commit'
          : failedStep === 'create'
            ? 'create'
            : 'init';
    const failIdx = order.indexOf(mapped);
    const next: Record<StepId, StepState> = {
      create: 'done',
      init: 'pending',
      commit: 'pending',
      push: 'pending',
    };
    for (let i = 0; i < order.length; i++) {
      if (i < failIdx) next[order[i]] = 'done';
      else if (i === failIdx) next[order[i]] = 'error';
      else next[order[i]] = 'pending';
    }
    stepStates = next;
  }

  async function handleSubmit(e?: SubmitEvent) {
    e?.preventDefault();
    touchedName = true;
    if (!canSubmit) return;

    submitting = true;
    errorMsg = '';
    result = null;
    startProgressSimulation();

    try {
      const res = await api.github.initVaultRepo({
        name: trimmedName,
        description: description.trim() || undefined,
        private: isPrivate,
        org: selectedOrg || undefined,
        branch: branch.trim() || 'main',
        commit_message: commitMessage.trim() || 'Initial commit from Joidy',
        auto_push: autoPush,
      });
      clearTimers();
      result = res;
      if (res.ok) {
        stepStates = {
          create: 'done',
          init: 'done',
          commit: 'done',
          push: autoPush ? 'done' : 'pending',
        };
        onSuccess?.(res);
      } else {
        finalizeStepsForPartial(res.failedStep);
        errorMsg = res.detail || $t('createRepo.errorGeneric');
      }
    } catch (err) {
      clearTimers();
      stepStates = {
        create: 'error',
        init: 'pending',
        commit: 'pending',
        push: 'pending',
      };
      errorMsg = err instanceof Error ? err.message : $t('createRepo.errorGeneric');
    } finally {
      submitting = false;
    }
  }

  async function handleOpenExternal(e: MouseEvent, url: string) {
    e.preventDefault();
    await openExternal(url);
  }
</script>

<ModalDialog {open} title={$t('createRepo.title')} size="md" onClose={handleClose}>
  {#if result && result.ok}
    <div class="outcome-card success" data-testid="create-repo-success">
      <div class="outcome-header">
        <CheckCircle2 size={18} />
        <strong>{$t('createRepo.successTitle')}</strong>
      </div>
      <p class="outcome-desc">
        {result.pushed ? $t('createRepo.successPushed') : $t('createRepo.successCommitted')}
      </p>
      <div class="repo-meta">
        <code class="repo-url">{result.repoUrl}</code>
        {#if result.commitSha}
          <span class="meta-chip mono">
            <GitBranch size={11} />
            {result.branch} · {result.commitSha.slice(0, 7)}
          </span>
        {/if}
      </div>
      {#if result.repoUrl}
        <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- external GitHub URL -->
        <a href={result.repoUrl} target="_blank" rel="noopener noreferrer" class="open-github-link" onclick={(e) => handleOpenExternal(e, result!.repoUrl)}>
          <span>{$t('createRepo.openOnGithub')}</span>
          <ExternalLink size={13} />
        </a>
      {/if}
    </div>
  {:else}
    <form class="create-repo-form" onsubmit={handleSubmit} novalidate>
      <div class="field">
        <label for="init-repo-name">{$t('createRepo.nameLabel')}</label>
        <input
          id="init-repo-name"
          type="text"
          class={['input', 'mono', { invalid: showNameError }]}
          placeholder={$t('createRepo.namePlaceholder')}
          autocomplete="off"
          disabled={submitting}
          bind:value={name}
          onblur={() => (touchedName = true)}
        />
        {#if showNameError}
          <p class="field-error" role="alert">{$t('createRepo.nameError')}</p>
        {/if}
      </div>

      <div class="field">
        <label for="init-repo-desc">{$t('createRepo.descriptionLabel')}</label>
        <input
          id="init-repo-desc"
          type="text"
          class="input"
          placeholder={$t('createRepo.descriptionPlaceholder')}
          disabled={submitting}
          bind:value={description}
        />
      </div>

      <div class="field-row">
        <div class="field">
          <span class="label-text">{$t('createRepo.visibilityLabel')}</span>
          <div class="segmented" role="radiogroup" aria-label={$t('createRepo.visibilityLabel')}>
            <button
              type="button"
              class={['seg-btn', { active: isPrivate }]}
              disabled={submitting}
              onclick={() => (isPrivate = true)}
            >
              <Lock size={12} />
              <span>{$t('createRepo.private')}</span>
            </button>
            <button
              type="button"
              class={['seg-btn', { active: !isPrivate }]}
              disabled={submitting}
              onclick={() => (isPrivate = false)}
            >
              <Globe size={12} />
              <span>{$t('createRepo.public')}</span>
            </button>
          </div>
        </div>

        <div class="field">
          <label for="init-repo-org">{$t('createRepo.orgLabel')}</label>
          <select id="init-repo-org" class="input" disabled={submitting} bind:value={selectedOrg}>
            <option value="">
              {username ? `@${username} (${$t('createRepo.personalAccount')})` : $t('createRepo.personalAccount')}
            </option>
            {#each orgs as org (org.login)}
              <option value={org.login}>{org.login}{org.name ? ` (${org.name})` : ''}</option>
            {/each}
          </select>
        </div>
      </div>

      <div class="field-row">
        <div class="field">
          <label for="init-repo-branch">{$t('createRepo.branchLabel')}</label>
          <input
            id="init-repo-branch"
            type="text"
            class="input mono"
            disabled={submitting}
            bind:value={branch}
          />
        </div>
        <div class="field">
          <label for="init-repo-msg">{$t('createRepo.commitMessageLabel')}</label>
          <input
            id="init-repo-msg"
            type="text"
            class="input"
            disabled={submitting}
            bind:value={commitMessage}
          />
        </div>
      </div>

      <label class="checkbox-row">
        <input type="checkbox" disabled={submitting} bind:checked={autoPush} />
        <span>{$t('createRepo.autoPushLabel')}</span>
      </label>

      {#if submitting || result?.partial || errorMsg}
        <ol class="steps-list" aria-label={$t('createRepo.initProgress')}>
          {#each visibleSteps as step (step)}
            <li
              class={[
                'step-item',
                {
                  active: stepStates[step] === 'active',
                  done: stepStates[step] === 'done',
                  error: stepStates[step] === 'error',
                },
              ]}
              data-step={step}
              data-state={stepStates[step]}
            >
              <span class="step-icon">
                {#if stepStates[step] === 'done'}
                  <CheckCircle2 size={14} />
                {:else if stepStates[step] === 'error'}
                  <XCircle size={14} />
                {:else if stepStates[step] === 'active'}
                  <span class="spin"><LoaderCircle size={14} /></span>
                {:else}
                  <span class="step-dot"></span>
                {/if}
              </span>
              <span>{stepLabel(step)}</span>
            </li>
          {/each}
        </ol>
      {/if}

      {#if result && result.partial}
        <div class="outcome-card partial" role="alert" data-testid="create-repo-partial">
          <div class="outcome-header">
            <XCircle size={16} />
            <strong>{$t('createRepo.partialTitle')}</strong>
          </div>
          <p class="outcome-desc">{$t('createRepo.partialHint')}</p>
          <p class="error-detail mono">{errorMsg}</p>
          {#if result.repoUrl}
            <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- external GitHub URL -->
            <a href={result.repoUrl} target="_blank" rel="noopener noreferrer" class="open-github-link" onclick={(e) => handleOpenExternal(e, result!.repoUrl)}>
              <span>{$t('createRepo.openOnGithub')}</span>
              <ExternalLink size={13} />
            </a>
          {/if}
        </div>
      {:else if errorMsg}
        <div class="error-banner" role="alert" data-testid="create-repo-error">
          <XCircle size={15} />
          <span>{errorMsg}</span>
        </div>
      {/if}
    </form>
  {/if}

  {#snippet footer()}
    {#if result && result.ok}
      <button type="button" class="btn primary" onclick={handleClose}>
        {$t('createRepo.done')}
      </button>
    {:else}
      <button type="button" class="btn ghost" disabled={submitting} onclick={handleClose}>
        {$t('createRepo.cancel')}
      </button>
      <button type="button" class="btn primary" disabled={!canSubmit} onclick={() => handleSubmit()}>
        {autoPush ? $t('createRepo.submitPush') : $t('createRepo.submitCommit')}
      </button>
    {/if}
  {/snippet}
</ModalDialog>

<style>
  .create-repo-form {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .field {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 1;
  }

  .field label,
  .label-text {
    font-size: 11px;
    font-weight: 500;
    color: var(--text-secondary);
  }

  .field-row {
    display: flex;
    gap: 10px;
  }

  .input {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 7px 10px;
    font-size: 12px;
    color: var(--text-primary);
    outline: none;
    width: 100%;
    transition: border-color var(--t-fast);
  }

  .input:focus-visible {
    border-color: var(--accent, var(--xp));
  }

  .input.invalid {
    border-color: var(--error);
  }

  .field-error {
    margin: 0;
    font-size: 11px;
    color: var(--error);
  }

  .segmented {
    display: flex;
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
    background: var(--surface);
  }

  .seg-btn {
    flex: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 7px 8px;
    font-size: 11px;
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    transition: background var(--t-fast), color var(--t-fast);
  }

  .seg-btn.active {
    background: var(--hover);
    color: var(--text-primary);
    font-weight: 600;
  }

  .checkbox-row {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    color: var(--text-secondary);
    cursor: pointer;
  }

  .steps-list {
    list-style: none;
    margin: 4px 0 0;
    padding: 10px 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .step-item {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    color: var(--text-muted);
  }

  .step-item.active {
    color: var(--text-primary);
    font-weight: 500;
  }

  .step-item.done {
    color: var(--success);
  }

  .step-item.error {
    color: var(--error);
    font-weight: 500;
  }

  .step-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    flex-shrink: 0;
  }

  .step-dot {
    width: 6px;
    height: 6px;
    border-radius: var(--r-full);
    background: var(--border);
  }

  .spin {
    display: inline-flex;
    animation: spin 1s linear infinite;
  }

  @keyframes spin {
    from {
      transform: rotate(0deg);
    }
    to {
      transform: rotate(360deg);
    }
  }

  .outcome-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .outcome-card.success .outcome-header {
    color: var(--success);
  }

  .outcome-card.partial {
    border-color: var(--error);
  }

  .outcome-card.partial .outcome-header {
    color: var(--error);
  }

  .outcome-header {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 13px;
  }

  .outcome-desc {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.5;
  }

  .repo-meta {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .repo-url {
    font-size: 12px;
    color: var(--text-primary);
    word-break: break-all;
  }

  .meta-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    color: var(--text-muted);
  }

  .open-github-link {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    font-weight: 500;
    color: var(--accent, var(--xp));
    text-decoration: none;
    align-self: flex-start;
  }

  .open-github-link:hover {
    text-decoration: underline;
  }

  .error-banner {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    padding: 10px 12px;
    border: 1px solid var(--error);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--error);
    font-size: 12px;
  }

  .error-detail {
    margin: 0;
    font-size: 11px;
    color: var(--error);
    word-break: break-word;
  }

  .btn {
    padding: 7px 14px;
    border-radius: var(--r);
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    border: 1px solid var(--border);
    transition: opacity var(--t-fast), border-color var(--t-fast);
  }

  .btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .btn.ghost {
    background: transparent;
    color: var(--text-secondary);
  }

  .btn.primary {
    background: var(--accent, var(--xp));
    border-color: var(--accent, var(--xp));
    color: var(--bg, #0b0d11);
  }

  @media (max-width: 520px) {
    .field-row {
      flex-direction: column;
    }
  }
</style>
