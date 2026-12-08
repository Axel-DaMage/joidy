<script lang="ts">
  import { onMount } from 'svelte';
  import { get } from 'svelte/store';
  import { api } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';
  import { session, getToken } from '$lib/stores/session';
  import { getLocale } from '$lib/stores/locale';
  import { themeMode, type ThemeMode } from '$lib/stores/settings';
  import { workMins, breakMins } from '$lib/stores/pomodoro';
  import { loadUserSettings, patchUserSettings } from '$lib/utils/userSettings';
  import {
    ONBOARDING_STEP_IDS,
    DEFAULT_VAULT_FOLDERS,
    isValidFolderPath,
    resolveVaultFolders,
    resolveRitualPrefs,
    loadOnboardingState,
    firstIncompleteStepIndex,
    markOnboardingPending,
    markStepCompleted,
    completeOnboarding,
    dismissOnboarding,
    saveVaultFolders,
    saveRitualPrefs,
    type OnboardingStepId,
    type RitualPrefs,
    type VaultFolderNames,
  } from '$lib/utils/onboardingPrefs';
  import { enter } from '$lib/utils/motion';
  import { logger } from '$lib/utils/logger';
  import { CircleCheckBig, FolderRoot, Moon, Sparkles, Sun, X } from 'lucide-svelte';
  import { t } from 'svelte-i18n';

  /**
   * First-run setup wizard + re-runnable personalization overlay (#1819).
   *
   * 'setup'  — rendered by +layout while needs_setup: welcome → password →
   *            vault path → (POST /config/setup + auto-login) → optional
   *            personalization steps → done → reload (lands authenticated).
   * 'rerun'  — mounted as an overlay over the app shell (Settings →
   *            Advanced, or auto-resume of an interrupted first-run):
   *            optional steps only → done → onClose.
   */
  export let mode: 'setup' | 'rerun' = 'setup';
  export let onClose: (() => void) | undefined = undefined;

  type StepId = 'welcome' | 'password' | 'vault' | OnboardingStepId | 'done';

  const SETUP_STEPS: StepId[] = [
    'welcome',
    'password',
    'vault',
    ...ONBOARDING_STEP_IDS,
    'done',
  ];
  const RERUN_STEPS: StepId[] = [...ONBOARDING_STEP_IDS, 'done'];
  $: steps = mode === 'setup' ? SETUP_STEPS : RERUN_STEPS;

  let stepIndex = 0;
  $: step = steps[stepIndex];
  $: isOptionalStep = (ONBOARDING_STEP_IDS as readonly string[]).includes(step);

  // ── Core setup state ────────────────────────────────────────────────────
  let password = '';
  let confirmPassword = '';
  let vaultPath = '';
  let loading = false;
  let restartNotice = '';
  let passwordError = '';

  /** True once the just-created password was exchanged for a session —
   *  unlocks folder detection + backend persistence during the wizard. */
  let authed = false;

  // ── Personalization state (pre-filled with saved answers / defaults) ────
  const saved = loadUserSettings();
  let folderNames: VaultFolderNames = resolveVaultFolders(saved.vaultFolders);
  let ritual: RitualPrefs = resolveRitualPrefs(saved.ritual);
  let secondaryMode: 'auto' | 'manual' =
    typeof ritual.secondaryGoalLimit === 'number' ? 'manual' : 'auto';
  let secondaryManualLimit =
    typeof ritual.secondaryGoalLimit === 'number' ? ritual.secondaryGoalLimit : 3;
  let workMinsVal = saved.pomodoro?.workMins ?? 25;
  let breakMinsVal = saved.pomodoro?.breakMins ?? 5;
  let themeChoice: ThemeMode = get(themeMode);
  let applying = false;
  let doneMarked = false;

  // Folder detection (authenticated only — GET /folders requires a session).
  let existingFolders: Set<string> = new Set();
  let foldersLoadState: 'idle' | 'loading' | 'ok' | 'error' = 'idle';

  onMount(() => {
    // An interrupted first-run resumes at its first unanswered optional
    // step; an explicit re-run starts over with fields pre-filled.
    if (mode === 'rerun' && loadOnboardingState().pending) {
      stepIndex = firstIncompleteStepIndex(
        ONBOARDING_STEP_IDS,
        loadOnboardingState().completedSteps
      );
    }
    authed = !!getToken();
    maybeDetectFolders();
  });

  /** Lazy vault-folder listing — fired once per mount when the folders step
   *  becomes visible (detectExistingFolders guards on 'idle' itself). */
  function maybeDetectFolders() {
    if (steps[stepIndex] === 'folders' && foldersLoadState === 'idle') {
      void detectExistingFolders();
    }
  }

  async function detectExistingFolders() {
    if (!authed) {
      foldersLoadState = 'error';
      return;
    }
    foldersLoadState = 'loading';
    try {
      const res = await api.folders.list();
      existingFolders = new Set(res.folders);
      foldersLoadState = 'ok';
    } catch (e) {
      // No vault configured / unreachable API — detection is optional, the
      // chosen names are still persisted and applied best-effort.
      foldersLoadState = 'error';
      logger.warn('[setupWizard] vault folder detection failed:', e);
    }
  }

  $: foldersValid =
    isValidFolderPath(folderNames.inbox) &&
    isValidFolderPath(folderNames.objectives) &&
    isValidFolderPath(folderNames.dailyNotes) &&
    isValidFolderPath(folderNames.skills);

  function validatePassword(): boolean {
    if (password.length < MIN_PASSWORD_LENGTH) {
      passwordError = $t('setupWizard.passwordTooShort', { values: { min: MIN_PASSWORD_LENGTH } });
      return false;
    }
    if (password !== confirmPassword) {
      passwordError = $t('setupWizard.passwordMismatch');
      return false;
    }
    passwordError = '';
    return true;
  }

  // Password policy mirrors POST /config/setup (#1284): minimum 12 chars,
  // common-password denylist enforced server-side.
  const MIN_PASSWORD_LENGTH = 12;

  // Lightweight strength score (0-4): rewards length and character variety.
  // Indicator only — the server remains the authority.
  function scorePassword(pw: string): number {
    if (!pw) return 0;
    let score = 0;
    if (pw.length >= MIN_PASSWORD_LENGTH) score++;
    if (pw.length >= 16) score++;
    if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score++;
    if (/\d/.test(pw) && /[^a-zA-Z0-9]/.test(pw)) score++;
    return score;
  }

  $: passwordScore = scorePassword(password);
  $: passwordTooShort = password.length > 0 && password.length < MIN_PASSWORD_LENGTH;
  $: passwordsMatch = !confirmPassword || password === confirmPassword;
  $: canProceed = password.length >= MIN_PASSWORD_LENGTH && password === confirmPassword;
  $: strengthLabel =
    passwordScore <= 1
      ? $t('setupWizard.strengthWeak')
      : passwordScore === 2
        ? $t('setupWizard.strengthFair')
        : passwordScore === 3
          ? $t('setupWizard.strengthGood')
          : $t('setupWizard.strengthStrong');

  const dayFmt = new Intl.DateTimeFormat(getLocale(), { weekday: 'long' });
  // 2024-01-07 was a Sunday — weekday labels come from Intl so they follow
  // the active locale without duplicating day names in the locale files.
  const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6].map((d) => ({
    value: d,
    label: dayFmt.format(new Date(2024, 0, 7 + d)),
  }));

  async function handleSetup() {
    if (!validatePassword()) {
      stepIndex = steps.indexOf('password');
      return;
    }

    loading = true;
    try {
      const res = await api.config.setup(password, vaultPath || undefined);
      showNotification('¡Configuración completada!', 'success');
      restartNotice = res.requires_restart ? res.restart_reason || '' : '';
      // Flag the personalization pass as pending *before* moving on — an
      // interrupted run auto-resumes on the next authenticated boot (#1819).
      markOnboardingPending();
      await tryAutoLogin();
      stepIndex++;
      maybeDetectFolders();
    } catch (e: any) {
      showNotification(e.message || 'Error al configurar el sistema', 'error');
    } finally {
      loading = false;
    }
  }

  async function tryAutoLogin(): Promise<void> {
    try {
      const res = await api.auth.login(password, 'user');
      session.setTokens(res.access_token, res.refresh_token);
      session.login({
        id: '1',
        username: 'user',
        token: res.access_token,
        refreshToken: res.refresh_token,
        preferences: { theme: 'dark', timezone: 'UTC', language: getLocale() },
        createdAt: new Date().toISOString(),
      });
      authed = true;
    } catch (e) {
      // Non-fatal: personalization still writes the user-settings blob and
      // the reload lands on the normal login screen as before (#1819).
      authed = false;
      logger.warn('[setupWizard] auto-login after setup failed:', e);
    }
  }

  /** Persist the folder names and, when a session exists, push them to the
   *  backend: `daily_notes_folder` via POST /config (the only name with a
   *  first-class key today) + best-effort creation of the managed folders.
   *  Sanitized through resolveVaultFolders so a skipped step never stores
   *  an invalid name. */
  async function applyFolderChoices() {
    const names = resolveVaultFolders(folderNames);
    folderNames = names;
    saveVaultFolders(names);
    if (!authed) return;
    try {
      await api.config.update({ daily_notes_folder: names.dailyNotes });
    } catch (e) {
      logger.warn('[setupWizard] daily_notes_folder update failed:', e);
    }
    for (const name of Object.values(names)) {
      if (existingFolders.has(name)) continue;
      try {
        await api.folders.create(name);
      } catch (e) {
        // "Already exists" races and permission errors are non-fatal — the
        // backend creates managed folders lazily anyway.
        logger.warn('[setupWizard] folder create failed:', name, e);
      }
    }
  }

  function applyRitualPrefs() {
    ritual = resolveRitualPrefs({
      ...ritual,
      secondaryGoalLimit: secondaryMode === 'auto' ? 'auto' : secondaryManualLimit,
    });
    saveRitualPrefs(ritual);
  }

  function applyWorkstyle() {
    const w = Math.max(1, Math.min(180, Math.round(workMinsVal) || 25));
    const b = Math.max(1, Math.min(120, Math.round(breakMinsVal) || 5));
    workMinsVal = w;
    breakMinsVal = b;
    // Keep the live stores in sync (re-run mode: the pomodoro UI is already
    // mounted); their debounced persist lands in the same blob (#1819).
    workMins.set(w);
    breakMins.set(b);
    patchUserSettings({ pomodoro: { workMins: w, breakMins: b } });
  }

  function applyAppearance() {
    themeMode.set(themeChoice);
  }

  async function nextStep() {
    if (applying) return;
    applying = true;
    try {
      if (step === 'folders') {
        if (!foldersValid) return;
        markStepCompleted('folders');
        await applyFolderChoices();
      } else if (step === 'ritual') {
        markStepCompleted('ritual');
        applyRitualPrefs();
      } else if (step === 'workstyle') {
        markStepCompleted('workstyle');
        applyWorkstyle();
      } else if (step === 'appearance') {
        markStepCompleted('appearance');
        applyAppearance();
      }
      if (stepIndex < steps.length - 1) stepIndex++;
      if (steps[stepIndex] === 'done') finishWizard();
    } finally {
      applying = false;
    }
  }

  /** Individual skip: the step is marked answered and its strong defaults
   *  are persisted — "make every decision mechanically, with good
   *  defaults" (#1819). */
  async function skipStep() {
    if (!isOptionalStep || applying) return;
    markStepCompleted(step as OnboardingStepId);
    if (step === 'folders') {
      folderNames = { ...DEFAULT_VAULT_FOLDERS };
      applying = true;
      try {
        await applyFolderChoices();
      } finally {
        applying = false;
      }
    } else if (step === 'ritual') {
      applyRitualPrefs();
    } else if (step === 'workstyle') {
      applyWorkstyle();
    } else if (step === 'appearance') {
      applyAppearance();
    }
    if (stepIndex < steps.length - 1) stepIndex++;
    if (steps[stepIndex] === 'done') finishWizard();
  }

  function prevStep() {
    if (stepIndex > 0) stepIndex--;
    maybeDetectFolders();
  }

  /** Reaching the done step seals the pass: clear the pending flag so the
   *  overlay never auto-opens again, and stamp the completion time. */
  function finishWizard() {
    if (doneMarked) return;
    doneMarked = true;
    completeOnboarding();
    if (mode === 'setup') scheduleFinishReload();
  }

  function scheduleFinishReload() {
    // Wait longer when a restart is pending so the notice stays readable.
    // intentional: the reload tears down the whole document anyway (#1003)
    setTimeout(
      () => {
        window.location.reload();
      },
      restartNotice ? 6000 : 2000
    );
  }

  function closeOverlay() {
    dismissOnboarding();
    onClose?.();
  }
</script>

<div class="setup-wrapper" class:overlay={mode === 'rerun'}>
  <div class="setup-card">
    <div class="card-top">
      <div class="logo mono">JOIDY</div>
      <span class="step-indicator mono"
        >{$t('setupWizard.stepIndicator', {
          values: { current: stepIndex + 1, total: steps.length },
        })}</span
      >
      {#if mode === 'rerun'}
        <button
          class="close-btn"
          aria-label={$t('setupWizard.close')}
          onclick={closeOverlay}><X size={16} /></button
        >
      {/if}
    </div>

    {#key step}
      <div class="step-content" in:enter={{ x: 20 }}>
        {#if step === 'welcome'}
          <div class="icon-wrap">
            <Sparkles size={32} color="var(--xp)" />
          </div>
          <h2 class="title">¡Bienvenido a Joidy!</h2>
          <p class="desc">{$t('setupWizard.introDesc')}</p>
          <button class="btn btn-primary" onclick={() => stepIndex++}
            >{$t('setupWizard.startSetup')}</button
          >
        {:else if step === 'password'}
          <h2 class="title">{$t('setupWizard.secureTitle')}</h2>
          <p class="desc">{$t('setupWizard.secureDesc')}</p>

          <form
            onsubmit={(e) => {
              e.preventDefault();
              if (password && confirmPassword && validatePassword()) stepIndex++;
            }}
          >
            <div class="field">
              <label for="pwd">{$t('setupWizard.masterPassword')}</label>
              <input
                id="pwd"
                type="password"
                bind:value={password}
                class="input"
                autocomplete="new-password"
                minlength={MIN_PASSWORD_LENGTH}
                required
                aria-invalid={passwordError ? 'true' : undefined}
                aria-describedby={passwordError ? 'pwd-error' : undefined}
              />
              <span class="field-hint"
                >{$t('setupWizard.passwordHint', {
                  values: { min: MIN_PASSWORD_LENGTH },
                })}</span
              >
              {#if password}
                <div class="strength" aria-live="polite">
                  <div class="strength-bar">
                    {#each [0, 1, 2, 3] as i (i)}
                      <span
                        class="segment"
                        class:filled={i < passwordScore}
                        class:weak={passwordScore <= 1}
                        class:fair={passwordScore === 2}
                        class:strong={passwordScore >= 3}
                      ></span>
                    {/each}
                  </div>
                  <span class="strength-label"
                    >{$t('setupWizard.strengthLabel')}: {strengthLabel}</span
                  >
                </div>
              {/if}
              {#if passwordTooShort}
                <span class="field-error"
                  >{$t('setupWizard.passwordTooShort', {
                    values: { min: MIN_PASSWORD_LENGTH },
                  })}</span
                >
              {/if}
            </div>
            <div class="field" style="margin-top: 12px;">
              <label for="pwd2">{$t('setupWizard.confirmPassword')}</label>
              <input
                id="pwd2"
                type="password"
                bind:value={confirmPassword}
                class="input"
                autocomplete="new-password"
                minlength={MIN_PASSWORD_LENGTH}
                required
                aria-invalid={passwordError ? 'true' : undefined}
                aria-describedby={passwordError ? 'pwd-error' : undefined}
              />
              {#if !passwordsMatch}
                <span class="field-error">{$t('setupWizard.passwordMismatch')}</span>
              {/if}
            </div>

            {#if passwordError}
              <p id="pwd-error" class="field-error" role="alert">{passwordError}</p>
            {/if}

            <div class="actions">
              <button type="button" class="btn btn-ghost" onclick={prevStep}
                >{$t('setupWizard.back')}</button
              >
              <button type="submit" class="btn btn-primary" disabled={!canProceed}
                >{$t('setupWizard.next')}</button
              >
            </div>
          </form>
        {:else if step === 'vault'}
          <h2 class="title">{$t('setupWizard.vaultTitle')}</h2>
          <p class="desc">{$t('setupWizard.vaultDesc')}</p>

          <form
            onsubmit={(e) => {
              e.preventDefault();
              handleSetup();
            }}
          >
            <div class="field">
              <label for="vault">{$t('setupWizard.vaultPath')}</label>
              <input
                id="vault"
                type="text"
                bind:value={vaultPath}
                class="input mono"
                placeholder="~/Documentos/notas/mi-vault"
              />
              <span class="field-hint mono"
                >Ej: ~/Documentos/notas/mi-vault — <code>joidy up</code> expande
                <code>~</code> automáticamente</span
              >
            </div>

            <div class="actions">
              <button
                type="button"
                class="btn btn-ghost"
                onclick={prevStep}
                disabled={loading}>{$t('setupWizard.back')}</button
              >
              <button type="submit" class="btn btn-primary" disabled={loading}>
                {loading ? $t('setupWizard.saving') : $t('setupWizard.next')}
              </button>
            </div>
          </form>
        {:else if step === 'folders'}
          <div class="icon-wrap">
            <FolderRoot size={28} color="var(--xp)" />
          </div>
          <h2 class="title">{$t('setupWizard.foldersTitle')}</h2>
          <p class="desc">{$t('setupWizard.foldersDesc')}</p>

          <form
            onsubmit={(e) => {
              e.preventDefault();
              void nextStep();
            }}
          >
            <div class="field">
              <label for="ob-inbox">{$t('setupWizard.folderInbox')}</label>
              <input
                id="ob-inbox"
                type="text"
                class="input mono"
                bind:value={folderNames.inbox}
                aria-invalid={!isValidFolderPath(folderNames.inbox)}
              />
              {#if existingFolders.has(folderNames.inbox)}
                <span class="field-hint exists">{$t('setupWizard.folderExists')}</span>
              {:else if !isValidFolderPath(folderNames.inbox)}
                <span class="field-error">{$t('setupWizard.folderInvalid')}</span>
              {/if}
            </div>
            <div class="field">
              <label for="ob-objectives">{$t('setupWizard.folderObjectives')}</label>
              <input
                id="ob-objectives"
                type="text"
                class="input mono"
                bind:value={folderNames.objectives}
                aria-invalid={!isValidFolderPath(folderNames.objectives)}
              />
              {#if existingFolders.has(folderNames.objectives)}
                <span class="field-hint exists">{$t('setupWizard.folderExists')}</span>
              {:else if !isValidFolderPath(folderNames.objectives)}
                <span class="field-error">{$t('setupWizard.folderInvalid')}</span>
              {/if}
            </div>
            <div class="field">
              <label for="ob-daily">{$t('setupWizard.folderDailyNotes')}</label>
              <input
                id="ob-daily"
                type="text"
                class="input mono"
                bind:value={folderNames.dailyNotes}
                aria-invalid={!isValidFolderPath(folderNames.dailyNotes)}
              />
              {#if existingFolders.has(folderNames.dailyNotes)}
                <span class="field-hint exists">{$t('setupWizard.folderExists')}</span>
              {:else if !isValidFolderPath(folderNames.dailyNotes)}
                <span class="field-error">{$t('setupWizard.folderInvalid')}</span>
              {/if}
            </div>
            <div class="field">
              <label for="ob-skills">{$t('setupWizard.folderSkills')}</label>
              <input
                id="ob-skills"
                type="text"
                class="input mono"
                bind:value={folderNames.skills}
                aria-invalid={!isValidFolderPath(folderNames.skills)}
              />
              {#if existingFolders.has(folderNames.skills)}
                <span class="field-hint exists">{$t('setupWizard.folderExists')}</span>
              {:else if !isValidFolderPath(folderNames.skills)}
                <span class="field-error">{$t('setupWizard.folderInvalid')}</span>
              {/if}
            </div>

            {#if foldersLoadState === 'error'}
              <p class="field-hint">{$t('setupWizard.foldersDetectionFailed')}</p>
            {/if}

            <div class="actions">
              <button type="button" class="btn btn-ghost" onclick={prevStep} disabled={applying}
                >{$t('setupWizard.back')}</button
              >
              <button
                type="button"
                class="btn btn-ghost skip-btn"
                onclick={() => void skipStep()}
                disabled={applying}>{$t('setupWizard.skip')}</button
              >
              <button type="submit" class="btn btn-primary" disabled={!foldersValid || applying}>
                {applying ? $t('setupWizard.saving') : $t('setupWizard.next')}
              </button>
            </div>
          </form>
        {:else if step === 'ritual'}
          <h2 class="title">{$t('setupWizard.ritualTitle')}</h2>
          <p class="desc">{$t('setupWizard.ritualDesc')}</p>

          <form
            onsubmit={(e) => {
              e.preventDefault();
              void nextStep();
            }}
          >
            <div class="field">
              <label for="ob-cutoff">{$t('setupWizard.cutoffHour')}</label>
              <input
                id="ob-cutoff"
                type="number"
                class="input"
                min="0"
                max="23"
                bind:value={ritual.dayCutoffHour}
              />
              <span class="field-hint">{$t('setupWizard.cutoffHourHint')}</span>
            </div>

            <div class="field">
              <label for="ob-review-day">{$t('setupWizard.weeklyReviewDay')}</label>
              <select id="ob-review-day" class="input" bind:value={ritual.weeklyReviewDay}>
                {#each WEEKDAYS as d (d.value)}
                  <option value={d.value}>{d.label}</option>
                {/each}
              </select>
            </div>

            <div class="field">
              <span class="field-label" id="ob-secondary-label"
                >{$t('setupWizard.secondaryLimit')}</span
              >
              <div class="segmented" role="group" aria-labelledby="ob-secondary-label">
                <button
                  type="button"
                  class="seg"
                  class:active={secondaryMode === 'auto'}
                  onclick={() => (secondaryMode = 'auto')}
                  >{$t('setupWizard.secondaryAuto')}</button
                >
                <button
                  type="button"
                  class="seg"
                  class:active={secondaryMode === 'manual'}
                  onclick={() => (secondaryMode = 'manual')}
                  >{$t('setupWizard.secondaryManual')}</button
                >
                {#if secondaryMode === 'manual'}
                  <input
                    type="number"
                    class="input seg-input"
                    min="1"
                    max="20"
                    aria-label={$t('setupWizard.secondaryLimit')}
                    bind:value={secondaryManualLimit}
                  />
                {/if}
              </div>
            </div>

            <div class="field toggle-row">
              <div class="toggle-labels">
                <span class="field-label">{$t('setupWizard.startupLock')}</span>
                <span class="field-hint">{$t('setupWizard.startupLockHint')}</span>
              </div>
              <button
                type="button"
                class="toggle-switch"
                role="switch"
                aria-checked={ritual.startupLock}
                aria-label={$t('setupWizard.startupLock')}
                onclick={() => (ritual = { ...ritual, startupLock: !ritual.startupLock })}
              >
                <span class="knob" class:on={ritual.startupLock}></span>
              </button>
            </div>

            <div class="actions">
              <button type="button" class="btn btn-ghost" onclick={prevStep}
                >{$t('setupWizard.back')}</button
              >
              <button
                type="button"
                class="btn btn-ghost skip-btn"
                onclick={() => void skipStep()}>{$t('setupWizard.skip')}</button
              >
              <button type="submit" class="btn btn-primary">{$t('setupWizard.next')}</button>
            </div>
          </form>
        {:else if step === 'workstyle'}
          <h2 class="title">{$t('setupWizard.workstyleTitle')}</h2>
          <p class="desc">{$t('setupWizard.workstyleDesc')}</p>

          <form
            onsubmit={(e) => {
              e.preventDefault();
              void nextStep();
            }}
          >
            <div class="field-pair">
              <div class="field">
                <label for="ob-work">{$t('setupWizard.workMinutes')}</label>
                <input
                  id="ob-work"
                  type="number"
                  class="input"
                  min="1"
                  max="180"
                  bind:value={workMinsVal}
                />
              </div>
              <div class="field">
                <label for="ob-break">{$t('setupWizard.breakMinutes')}</label>
                <input
                  id="ob-break"
                  type="number"
                  class="input"
                  min="1"
                  max="120"
                  bind:value={breakMinsVal}
                />
              </div>
            </div>

            <div class="actions">
              <button type="button" class="btn btn-ghost" onclick={prevStep}
                >{$t('setupWizard.back')}</button
              >
              <button
                type="button"
                class="btn btn-ghost skip-btn"
                onclick={() => void skipStep()}>{$t('setupWizard.skip')}</button
              >
              <button type="submit" class="btn btn-primary">{$t('setupWizard.next')}</button>
            </div>
          </form>
        {:else if step === 'appearance'}
          <h2 class="title">{$t('setupWizard.appearanceTitle')}</h2>
          <p class="desc">{$t('setupWizard.appearanceDesc')}</p>

          <form
            onsubmit={(e) => {
              e.preventDefault();
              void nextStep();
            }}
          >
            <div class="theme-options" role="radiogroup" aria-label={$t('setupWizard.appearanceTitle')}>
              <button
                type="button"
                class="theme-option"
                class:active={themeChoice === 'dark'}
                role="radio"
                aria-checked={themeChoice === 'dark'}
                onclick={() => {
                  themeChoice = 'dark';
                  themeMode.set('dark');
                }}
              >
                <Moon size={18} />
                <span>{$t('setupWizard.themeDark')}</span>
              </button>
              <button
                type="button"
                class="theme-option"
                class:active={themeChoice === 'light'}
                role="radio"
                aria-checked={themeChoice === 'light'}
                onclick={() => {
                  themeChoice = 'light';
                  themeMode.set('light');
                }}
              >
                <Sun size={18} />
                <span>{$t('setupWizard.themeLight')}</span>
              </button>
            </div>

            <div class="actions">
              <button type="button" class="btn btn-ghost" onclick={prevStep}
                >{$t('setupWizard.back')}</button
              >
              <button
                type="button"
                class="btn btn-ghost skip-btn"
                onclick={() => void skipStep()}>{$t('setupWizard.skip')}</button
              >
              <button type="submit" class="btn btn-primary">
                {mode === 'setup' ? $t('setupWizard.finishSetup') : $t('setupWizard.next')}
              </button>
            </div>
          </form>
        {:else if step === 'done'}
          <div class="icon-wrap">
            <CircleCheckBig size={40} color="var(--success)" />
          </div>
          <h2 class="title" style="color: var(--success);">¡Todo Listo!</h2>
          <p class="desc">
            {mode === 'setup' ? $t('setupWizard.doneDesc') : $t('setupWizard.doneRerun')}
          </p>
          {#if restartNotice}
            <p class="restart-notice mono">{restartNotice}</p>
          {/if}
          {#if mode === 'rerun'}
            <button class="btn btn-primary" onclick={() => onClose?.()}
              >{$t('setupWizard.close')}</button
            >
          {/if}
        {/if}
      </div>
    {/key}
  </div>
</div>

<style>
  .setup-wrapper {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    background: var(--bg);
    color: var(--text-primary);
  }

  /* Re-run mode (#1819): the same card floats as an overlay over the app
     shell — Settings re-entry point and interrupted-run auto-resume. */
  .setup-wrapper.overlay {
    position: fixed;
    inset: 0;
    z-index: var(--z-modal, 1000);
    min-height: 0;
    background: color-mix(in srgb, var(--bg) 80%, transparent);
    backdrop-filter: blur(4px);
    overflow-y: auto;
    padding: var(--s3, 24px);
  }

  .setup-card {
    position: relative;
    background: var(--surface);
    border: 1px solid var(--border);
    padding: 40px;
    border-radius: var(--r);
    width: 100%;
    max-width: 440px;
    box-shadow: 0 12px 40px rgba(0, 0, 0, 0.3);
    text-align: center;
    overflow: hidden;
    margin: auto;
  }

  .card-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 24px;
    gap: 12px;
  }

  .logo {
    font-size: 20px;
    letter-spacing: 0.12em;
    font-weight: 700;
    background: var(--accent-gradient, var(--xp));
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
  }

  .step-indicator {
    font-size: 10px;
    color: var(--text-muted);
    letter-spacing: 0.06em;
    margin-left: auto;
  }

  .close-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    background: none;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    padding: 4px;
    border-radius: var(--r);
    transition: color var(--t-fast, 0.15s);
  }

  .close-btn:hover {
    color: var(--text-primary);
  }

  .icon-wrap {
    margin-bottom: 16px;
    display: flex;
    justify-content: center;
  }

  .title {
    font-size: 20px;
    font-weight: 600;
    margin: 0 0 12px 0;
    color: var(--text-primary);
  }

  .desc {
    color: var(--text-secondary);
    font-size: 13px;
    line-height: 1.5;
    margin-bottom: 24px;
  }

  .restart-notice {
    color: var(--text-muted);
    font-size: 11px;
    line-height: 1.5;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--elevated);
  }

  .step-content {
    display: flex;
    flex-direction: column;
    text-align: left;
  }

  .field {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-bottom: 14px;
  }

  .field label,
  .field-label {
    font-size: 12px;
    font-weight: 500;
    color: var(--text-secondary);
  }

  .field-hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.5;
  }

  .field-hint.exists {
    color: var(--success, #3fb950);
  }

  .field-error {
    font-size: 11px;
    color: var(--error, #e5534b);
    line-height: 1.5;
  }

  .strength {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 2px;
  }

  .strength-bar {
    display: flex;
    gap: 4px;
    flex: 1;
  }

  .segment {
    height: 4px;
    flex: 1;
    border-radius: 2px;
    background: var(--border);
    transition: background 0.2s;
  }

  .segment.filled.weak {
    background: var(--error, #e5534b);
  }

  .segment.filled.fair {
    background: var(--xp);
  }

  .segment.filled.strong {
    background: var(--success, #3fb950);
  }

  .strength-label {
    font-size: 11px;
    color: var(--text-muted);
    white-space: nowrap;
  }

  .field-hint code {
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--text-secondary);
    background: var(--elevated);
    padding: 1px 4px;
    border-radius: 3px;
  }

  .input {
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--text-primary);
    padding: 10px 12px;
    border-radius: var(--r);
    font-size: 14px;
    outline: none;
    transition: border-color 0.2s;
    width: 100%;
    box-sizing: border-box;
  }

  .input:focus {
    border-color: var(--xp);
  }

  .input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .input[aria-invalid='true'] {
    border-color: var(--error);
  }

  .field-pair {
    display: flex;
    gap: 12px;
  }

  .field-pair .field {
    flex: 1;
  }

  .segmented {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .seg {
    flex: 0 0 auto;
    padding: 8px 14px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 12px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition:
      border-color var(--t-fast, 0.15s),
      color var(--t-fast, 0.15s);
  }

  .seg.active {
    border-color: var(--xp);
    color: var(--text-primary);
  }

  .seg-input {
    width: 80px;
    flex: 0 0 auto;
  }

  .toggle-row {
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }

  .toggle-labels {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .toggle-switch {
    flex: 0 0 auto;
    width: 36px;
    height: 20px;
    border-radius: 999px;
    background: var(--elevated);
    border: 1px solid var(--border);
    cursor: pointer;
    padding: 2px;
    display: flex;
    align-items: center;
    transition: background var(--t-fast, 0.15s);
  }

  .toggle-switch .knob {
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: var(--text-muted);
    transition:
      transform var(--t-fast, 0.15s),
      background var(--t-fast, 0.15s);
  }

  .toggle-switch .knob.on {
    transform: translateX(16px);
    background: var(--xp);
  }

  .theme-options {
    display: flex;
    gap: 12px;
  }

  .theme-option {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    padding: 18px 12px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 13px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition:
      border-color var(--t-fast, 0.15s),
      color var(--t-fast, 0.15s);
  }

  .theme-option.active {
    border-color: var(--xp);
    color: var(--text-primary);
  }

  .actions {
    display: flex;
    justify-content: space-between;
    margin-top: 24px;
    gap: 12px;
  }

  .btn {
    padding: 10px 16px;
    border-radius: var(--r);
    font-weight: 600;
    font-size: 13px;
    cursor: pointer;
    transition: all 0.2s;
    border: none;
    flex: 1;
  }

  .btn-primary {
    background: var(--xp);
    color: #000;
  }

  .btn-primary:hover:not(:disabled) {
    opacity: 0.9;
    transform: translateY(-1px);
  }

  .btn-primary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .btn-ghost {
    background: transparent;
    color: var(--text-muted);
    border: 1px solid var(--border);
  }

  .btn-ghost:hover:not(:disabled) {
    background: var(--elevated);
    color: var(--text-primary);
  }

  .skip-btn {
    flex: 0 0 auto;
    border-color: transparent;
  }
</style>
