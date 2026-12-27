<script lang="ts">
  /**
   * Daily Startup takeover (#1809): while `GET /ritual/today` reports
   * `startup_status: pending|in_progress` this is the ONLY thing rendered —
   * the root layout swaps the entire app shell for this overlay, so no route,
   * sidebar link, header tab, status-bar action or command-palette entry can
   * be reached until the ritual completes or is explicitly skipped.
   *
   * The surface is one large pre-filled structured "note" — a fixed
   * step-by-step pipeline (`./pipeline.ts`). Step progress persists through
   * `POST /ritual/startup/step`, so a reload or a second device resumes at
   * the same step.
   */
  import { onMount, tick } from 'svelte';
  import { SvelteMap } from 'svelte/reactivity';
  import { get } from 'svelte/store';
  import { t } from 'svelte-i18n';
  import {
    api,
    type CalendarTask,
    type Goal,
    type RitualInboxItem,
    type RitualShortlist,
  } from '$lib/api';
  import { rise, backdropIn, dialogIn } from '$lib/utils/motion';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { logger } from '$lib/utils/logger';
  import { locale } from '$lib/stores/locale';
  import { showNotification } from '$lib/stores/notifications';
  import { loadMood, todayMood } from '$lib/stores/mood';
  import { startFocusMode } from '$lib/stores/focusMode';
  import { workMins } from '$lib/stores/pomodoro';
  import { createNote } from '$lib/stores/notes';
  import {
    applyRitualSession,
    dismissTakeover,
    refreshRitual,
    ritualSession,
  } from '$lib/stores/ritual';
  import { ritualCalendarLock } from '$lib/stores/ritualScheduleLock';
  import { loadUserSettings } from '$lib/utils/userSettings';
  import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
  import StepCloseYesterday from './StepCloseYesterday.svelte';
  import StepEmpty from './StepEmpty.svelte';
  import StepChoose from './StepChoose.svelte';
  import StepSchedule from './StepSchedule.svelte';
  import StepLaunch from './StepLaunch.svelte';
  import {
    applicableSteps,
    chosenGoalIds,
    resumeStepIndex,
    type RitualContext,
    type RitualStepDef,
    type RitualStepId,
  } from './pipeline';
  import { Sunrise, Rocket, ChevronRight, ChevronLeft, Check } from '$lib/icons';

  // ── Wizard context (the pipeline's decision surface) ─────────────────────
  let ctx = $state<RitualContext>({
    session: get(ritualSession),
    moodLogged: false,
    energy: null,
    inboxAvailable: false,
    inboxRemaining: 0,
    primaryGoalId: null,
    secondaryGoalIds: [],
    secondaryLimit: 3,
    calendarAvailable: false,
    scheduledGoalIds: new Set<number>(),
    orderedGoalIds: [],
  });

  // Entity data the steps render / mutate.
  let goals = $state<Goal[]>([]);
  let inboxItems = $state<RitualInboxItem[]>([]);
  let triagedKeys = $state(new Set<string>());
  let shortlist = $state<RitualShortlist | null>(null);
  let shortlistFailed = $state(false);
  let templateNotes = $state<{ id: number; title: string }[]>([]);
  const noteTitles = new SvelteMap<number, string>();
  let carryOver = $state(true);
  // Routine-template picks captured inside the locked calendar (schedule
  // step) — the store is cleared when that step unmounts, so the takeover
  // keeps the last known map to show the chosen template at Launch.
  let templatePicks = $state<Record<number, number>>({});
  let lightTasks = $state<string[]>([]);
  let lightTaskIds = $state<number[]>([]);
  // First-pomodoro length picked on the Launch step (default = the user's
  // configured pomodoro work duration, which may differ from 25 — #1890).
  let focusMins = $state(get(workMins));

  let loading = $state(true);
  let steps = $state<RitualStepDef[]>([]);
  let stepIdx = $state(0);
  let advancing = $state(false);
  let skipOpen = $state(false);
  let skipBusy = $state(false);

  // Soft per-step timer — visual only; the target is <10 min total (#1809).
  let stepSeconds = $state(0);
  let totalSeconds = $state(0);
  let timer: ReturnType<typeof setInterval> | null = null;

  // Focus hand-off (#2086): every step change moves focus onto the freshly
  // mounted step container (tabindex=-1, never in the tab cycle) so keyboard
  // and screen-reader users land inside the new step. Tab from there reaches
  // the step's own controls in DOM order.
  let stepEl = $state<HTMLElement | null>(null);

  const currentStep = $derived(steps[stepIdx]);
  const canContinue = $derived(currentStep ? currentStep.canContinue(ctx) : false);
  const isLastStep = $derived(currentStep?.id === 'launch');

  // Move focus into each freshly rendered step (#2086 keyboard flow).
  $effect(() => {
    if (!currentStep) return;
    void currentStep.id; // dependency: rerun on every step change
    void tick().then(() => stepEl?.focus({ preventScroll: true }));
  });

  const chosenGoals = $derived(
    chosenGoalIds(ctx)
      .map((id) => goals.find((g) => g.id === id))
      .filter((g): g is Goal => g !== undefined)
  );
  const primaryGoal = $derived(goals.find((g) => g.id === ctx.primaryGoalId) ?? null);

  // Launch recap detail (#2086 review): the primary goal's linked note title
  // (goal.note_id → notes list) and the routine template picked while
  // scheduling, resolved from the copies the takeover keeps.
  const primaryNoteTitle = $derived(
    primaryGoal?.note_id != null ? (noteTitles.get(primaryGoal.note_id) ?? null) : null
  );
  const primaryTemplateTitle = $derived.by(() => {
    if (ctx.primaryGoalId === null) return null;
    const noteId = templatePicks[ctx.primaryGoalId];
    if (!noteId) return null;
    return templateNotes.find((n) => n.id === noteId)?.title ?? null;
  });

  const dayLabel = $derived.by(() => {
    const day = ctx.session?.ritual_day;
    if (!day) return '';
    const d = new Date(`${day}T12:00:00`);
    return d.toLocaleDateString($locale, {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
    });
  });

  function formatClock(total: number): string {
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, '0')}`;
  }

  // ── Context bootstrap ────────────────────────────────────────────────────
  // Every probe is independent: any failure degrades that facet only — the
  // wizard always opens. (`/ritual/inbox` 404 → Empty step not applicable;
  // `/ritual/shortlist` 404 → top active goals by priority; no calendar
  // integration → ordering mode.)
  async function loadContext(): Promise<void> {
    const [inboxRes, shortlistRes, goalsRes, calRes, notesRes] = await Promise.allSettled([
      api.ritual.inbox(),
      api.ritual.shortlist(),
      api.goals.list(undefined, undefined, undefined, { silent: true }),
      api.google.calendarStatus(),
      api.notes.list(),
    ]);
    void loadMood();

    if (inboxRes.status === 'fulfilled') {
      inboxItems = inboxRes.value;
      ctx.inboxAvailable = true;
    }
    if (shortlistRes.status === 'fulfilled') {
      shortlist = shortlistRes.value;
      ctx.secondaryLimit = Math.max(0, shortlistRes.value.limit);
    } else {
      shortlistFailed = true;
    }
    if (goalsRes.status === 'fulfilled') {
      goals = goalsRes.value;
      if (shortlistFailed) {
        // #1810 contract fallback: top active goals by priority.
        ctx.secondaryLimit = Math.min(Math.max(Math.ceil(goalsRes.value.length / 5), 2), 6);
      }
    }
    if (calRes.status === 'fulfilled') {
      // `connected` answers "can the grant produce a token right now"
      // (#1888): an expired/revoked grant reports false even though the user
      // has a synced calendar. The locked schedule view works off cached
      // events and Joidy tasks, so the real calendar stays available
      // whenever the integration has anything on record — the ordering
      // fallback is only for users with no calendar usage at all.
      ctx.calendarAvailable =
        calRes.value.connected ||
        calRes.value.calendars > 0 ||
        calRes.value.cached_events > 0;
    }
    if (notesRes.status === 'fulfilled') {
      // Optional per-block routine templates (#1812): notes under the
      // configured templates folder (default "5 - Plantillas").
      const folder = loadUserSettings().ritual?.templatesFolder ?? '5 - Plantillas';
      templateNotes = notesRes.value
        .filter((n) => n.source_path?.startsWith(`${folder}/`))
        .map((n) => ({ id: n.id, title: n.title }));
      // Goal-linked note titles for the Launch recap ("la nota").
      for (const n of notesRes.value) noteTitles.set(n.id, n.title);
    }

    ctx.inboxRemaining = inboxItems.length;
    ctx.orderedGoalIds = chosenGoalIds(ctx);
    steps = applicableSteps(ctx);
    stepIdx = resumeStepIndex(ctx);
    // Restore the check-in energy persisted earlier (reload / second device).
    const savedEnergy = ctx.session?.session.plan?.checkin?.energy;
    if (typeof savedEnergy === 'number') ctx.energy = savedEnergy;
    loading = false;

    // Entering the takeover marks the session in_progress and persists the
    // resume pointer (#1809: reload / second device land on the same step).
    if (steps.length > 0) void persistStep(steps[stepIdx].id);
  }

  // ── Step persistence ─────────────────────────────────────────────────────
  // `POST /ritual/startup/step` stores the step id resume pointer; the plan
  // itself is validated and stored by `POST /ritual/startup/complete` (#1808).
  // `data` rides along as the step's payload — the check-in energy pick is
  // the only producer today (#1809); the backend merges it into
  // `plan.checkin` whatever step id the write arrives with.
  async function persistStep(stepId: RitualStepId, data?: Record<string, unknown>): Promise<void> {
    try {
      const session = await api.ritual.startupStep(stepId, data);
      applyRitualSession(session);
      if (ctx.session) ctx.session = { ...ctx.session, session };
    } catch (e) {
      logger.error('[ritual] startup step persist failed:', e);
    }
  }

  /** Yesterday's plan goal ids — the items step 0 carries over or drops. */
  function yesterdayPlanGoalIds(): number[] {
    const plan = ctx.session?.previous_session?.plan;
    if (!plan) return [];
    return [
      ...(plan.primary_goal_id !== undefined ? [plan.primary_goal_id] : []),
      ...(plan.secondary_goal_ids ?? []),
      ...(plan.light_task_ids ?? []),
    ];
  }

  const yesterdayPendingCount = $derived(yesterdayPlanGoalIds().length);

  /** A goal created inline in Choose joins the entity cache immediately so
   * scheduling and launch can resolve it without refetching the list. */
  function handleGoalCreated(goal: Goal): void {
    goals = [...goals.filter((g) => g.id !== goal.id), goal];
  }

  // ── Step actions ─────────────────────────────────────────────────────────
  async function materializeLightTasks(): Promise<void> {
    // "Unlimited light tasks" are real day blocks: all-day calendar tasks
    // dated today so they surface on the calendar and execution queue.
    for (const title of lightTasks) {
      const trimmed = title.trim();
      if (!trimmed) continue;
      try {
        const task: CalendarTask = await api.calendarTasks.create({
          title: trimmed,
          date: ctx.session?.ritual_day ?? null,
        });
        lightTaskIds = [...lightTaskIds, task.id];
      } catch (e) {
        logger.warn('[ritual] light task create failed:', e);
      }
    }
    lightTasks = [];
  }

  async function advance(): Promise<void> {
    if (!currentStep || !canContinue || advancing) return;
    advancing = true;
    try {
      if (currentStep.id === 'close_yesterday') {
        // Resolve yesterday's still-open session: passing its day makes the
        // backend record close_mode=auto; carry-over is the default (#1813).
        const prevDay = ctx.session?.previous_session?.day;
        if (prevDay) {
          const ids = yesterdayPlanGoalIds();
          try {
            await api.ritual.close({
              day: prevDay,
              carry_over_goal_ids: carryOver ? ids : [],
              dropped_goal_ids: carryOver ? [] : ids,
            });
          } catch (e) {
            logger.error('[ritual] close yesterday failed:', e);
          }
        }
      }
      if (currentStep.id === 'choose') await materializeLightTasks();

      // Leaving Choose ships the check-in payload — the mood pick already
      // reached `/mood` through MoodPicker; the energy pick rides the step
      // `data`, which the backend merges into `plan.checkin` whatever step
      // id it arrives with (#1809), so reloads and second devices resume
      // the values and the daily note renders them (#1814).
      const stepData =
        currentStep.id === 'choose' && ctx.energy !== null
          ? { energy: ctx.energy }
          : undefined;

      const next = stepIdx + 1;
      if (next < steps.length) {
        stepIdx = next;
        stepSeconds = 0;
        await persistStep(steps[next].id, stepData);
      }
    } finally {
      advancing = false;
    }
  }

  /** Back navigation — moves the resume pointer too, so a reload or second
   * device reopens on the same step the user is looking at. */
  async function goBack(): Promise<void> {
    if (stepIdx === 0 || advancing) return;
    advancing = true;
    try {
      stepIdx -= 1;
      stepSeconds = 0;
      await persistStep(steps[stepIdx].id);
    } finally {
      advancing = false;
    }
  }

  async function launch(): Promise<void> {
    if (advancing || ctx.primaryGoalId === null) return;
    advancing = true;
    try {
      await persistStep(currentStep?.id ?? 'launch');
      const session = await api.ritual.startupComplete({
        primary_goal_id: ctx.primaryGoalId,
        secondary_goal_ids: ctx.secondaryGoalIds,
        light_task_ids: lightTaskIds,
      });
      applyRitualSession(session);
      if (ctx.session) ctx.session = { ...ctx.session, session };
      dismissTakeover();
      void refreshRitual();
      // Land in Focus Mode on the primary goal with the first pomodoro
      // already running — never on the dashboard (#1809 AC).
      startFocusMode(
        primaryGoal?.note_id !== null && primaryGoal?.note_id !== undefined
          ? String(primaryGoal.note_id)
          : undefined,
        focusMins
      );
    } catch (e) {
      logger.error('[ritual] startup complete failed:', e);
      showNotification($t('ritual.completeError'), 'error');
    } finally {
      advancing = false;
    }
  }

  async function confirmSkip(): Promise<void> {
    if (skipBusy) return;
    skipBusy = true;
    try {
      const session = await api.ritual.startupSkip();
      applyRitualSession(session);
      if (ctx.session) ctx.session = { ...ctx.session, session };
      dismissTakeover();
      void refreshRitual();
    } catch (e) {
      logger.error('[ritual] skip failed:', e);
      showNotification($t('ritual.skipError'), 'error');
    } finally {
      skipBusy = false;
    }
  }

  // ── Inbox triage (step 2) — existing endpoints only; untouched items stay
  // for tomorrow (#1811). vault_note items only expose create-side actions:
  // Joidy never renames/deletes vault files it doesn't own.
  function itemKey(item: RitualInboxItem): string {
    return `${item.kind}:${item.id}`;
  }

  async function triage(item: RitualInboxItem, action: 'today' | 'goal' | 'keep' | 'delete'): Promise<void> {
    try {
      if (action === 'today') {
        await api.calendarTasks.create({
          title: item.title,
          date: ctx.session?.ritual_day ?? null,
        });
        if (item.kind === 'note') await api.notes.bulkUntag([item.id], ['inbox']);
        if (item.kind === 'goal') await api.goals.update(item.id, { state: 'ACTIVE' });
      } else if (action === 'goal') {
        if (item.kind === 'goal') {
          await api.goals.update(item.id, { state: 'ACTIVE' });
        } else {
          await api.goals.create({ title: item.title, description: item.preview || undefined });
          if (item.kind === 'note') await api.notes.bulkUntag([item.id], ['inbox']);
        }
      } else if (action === 'keep') {
        if (item.kind === 'note') await api.notes.bulkUntag([item.id], ['inbox']);
      } else if (action === 'delete') {
        if (item.kind === 'note') await api.notes.delete(item.id);
        else if (item.kind === 'goal') await api.goals.delete(item.id);
      }
      triagedKeys = new Set([...triagedKeys, itemKey(item)]);
      ctx.inboxRemaining = Math.max(0, ctx.inboxRemaining - 1);
    } catch (e) {
      logger.error('[ritual] inbox triage failed:', e);
      showNotification($t('ritual.empty.triageError'), 'error');
    }
  }

  async function dump(lines: string): Promise<void> {
    // Brain dump: each non-empty line becomes an inbox capture for a later
    // triage round — it does not join today's list (#1811).
    for (const line of lines.split('\n')) {
      const text = line.trim();
      if (!text) continue;
      try {
        await createNote(text.slice(0, 60), text, ['inbox'], null);
      } catch (e) {
        logger.warn('[ritual] brain dump capture failed:', e);
      }
    }
  }

  function onOverlayKeydown(e: KeyboardEvent): void {
    if (e.key !== 'Enter' || !canContinue || advancing) return;
    const el = e.target as HTMLElement | null;
    // Native Enter semantics win on real controls — the global advance only
    // fires from inert surfaces so "Enter always advances" (#1809).
    if (el && el.closest('button, a, input, select, textarea, [contenteditable="true"], .ql-editor')) {
      return;
    }
    e.preventDefault();
    if (isLastStep) void launch();
    else void advance();
  }

  onMount(() => {
    // MoodPicker reads `todayMood`; keep ctx.moodLogged in sync so the
    // check-in strip inside Choose gates Continue (a pre-existing entry
    // counts too).
    const unsub = todayMood.subscribe((m) => {
      ctx.moodLogged = m !== null;
    });
    const unsubSession = ritualSession.subscribe((s) => {
      ctx.session = s;
    });
    // Capture the locked calendar's template picks before the Schedule step
    // clears the store on unmount — Launch renders them in the recap.
    const unsubLock = ritualCalendarLock.subscribe((s) => {
      if (s) templatePicks = s.templateNoteIds;
    });

    void loadContext();
    timer = setInterval(() => {
      stepSeconds += 1;
      totalSeconds += 1;
    }, 1000);

    return () => {
      unsub();
      unsubSession();
      unsubLock();
      if (timer) clearInterval(timer);
    };
  });
</script>

<div
  class="ritual-overlay"
  role="dialog"
  aria-modal="true"
  aria-label={$t('ritual.title')}
  tabindex="-1"
  use:focusTrap={{ initialFocus: '[data-ritual-autofocus]', restoreFocus: false }}
  onkeydown={onOverlayKeydown}
  in:backdropIn
>
  <div class="ritual-sheet" in:dialogIn>
    <header class="ritual-head">
      <div class="ritual-brand">
        <Sunrise size={15} strokeWidth={1.8} color="var(--xp)" />
        <span class="mono ritual-logo">JOIDY</span>
        <span class="label ritual-eyebrow">{$t('ritual.title')}</span>
        <span class="ritual-day">{dayLabel}</span>
      </div>
      <div class="ritual-meta">
        <span class="ritual-timer mono" title={$t('ritual.timerHint')}>
          {formatClock(stepSeconds)} · {formatClock(totalSeconds)}
        </span>
      </div>
    </header>

    {#if loading}
      <div class="ritual-loading" role="status">
        <div class="ritual-spinner" aria-hidden="true"></div>
        <span class="caption">{$t('ritual.loading')}</span>
      </div>
    {:else if steps.length === 0}
      <div class="ritual-loading" role="status">
        <span class="caption">{$t('ritual.noSteps')}</span>
        <button class="btn btn-primary" onclick={() => void launch()} disabled={advancing}>
          {$t('ritual.launch.launchBtn')}
        </button>
      </div>
    {:else}
      <!-- Step progress — segmented bar, one segment per applicable step. -->
      <ol class="ritual-progress" aria-label={$t('ritual.progress')}>
        {#each steps as step, i (step.id)}
          <li
            class="ritual-seg"
            class:done={i < stepIdx}
            class:active={i === stepIdx}
            aria-current={i === stepIdx ? 'step' : undefined}
          >
            <span class="ritual-seg-bar"></span>
            <span class="ritual-seg-label">
              {#if i < stepIdx}
                <Check size={10} strokeWidth={2.5} />
              {/if}
              {$t(`ritual.steps.${step.id}.label`)}
            </span>
          </li>
        {/each}
      </ol>

      <p class="ritual-stepcount caption">
        {$t('ritual.stepOf', { values: { current: stepIdx + 1, total: steps.length } })}
      </p>

      <section class="ritual-body" aria-live="polite">
        {#key currentStep.id}
          <!-- tabindex=-1 is a programmatic focus target for the step-change
               hand-off only — it never enters the tab cycle. -->
          <div
            class="ritual-step"
            class:calendar-step={currentStep.id === 'schedule' && ctx.calendarAvailable}
            class:fill-step={currentStep.id === 'choose'}
            tabindex="-1"
            bind:this={stepEl}
            in:rise={{ duration: 280 }}
          >
            {#if currentStep.id === 'close_yesterday'}
              <StepCloseYesterday
                pendingCount={yesterdayPendingCount}
                bind:carryOver
              />
            {:else if currentStep.id === 'empty'}
              <StepEmpty
                items={inboxItems.filter((i) => !triagedKeys.has(itemKey(i)))}
                onTriage={triage}
                onDump={dump}
              />
            {:else if currentStep.id === 'choose'}
              <StepChoose bind:ctx {shortlist} {goals} bind:lightTasks onGoalCreated={handleGoalCreated} />
            {:else if currentStep.id === 'schedule'}
              <StepSchedule
                bind:ctx
                {chosenGoals}
                {templateNotes}
                onScheduledChange={(ids) => (ctx.scheduledGoalIds = new Set(ids))}
              />
            {:else if currentStep.id === 'launch'}
              <StepLaunch {primaryGoal} secondaryCount={ctx.secondaryGoalIds.length}
                blockCount={ctx.scheduledGoalIds.size} {lightTaskIds} bind:focusMins
                {primaryNoteTitle} {primaryTemplateTitle} />
            {/if}
          </div>
        {/key}
      </section>

      <footer class="ritual-foot">
        <button
          type="button"
          class="btn btn-ghost ritual-skip"
          onclick={() => (skipOpen = true)}
        >
          {$t('ritual.skipToday')}
        </button>

        <div class="ritual-actions">
          {#if stepIdx > 0}
            <button
              type="button"
              class="btn btn-ghost ritual-back"
              disabled={advancing}
              onclick={() => void goBack()}
            >
              <ChevronLeft size={14} />
              {$t('ritual.back')}
            </button>
          {/if}
          {#if isLastStep}
            <button
              type="button"
              class="btn btn-primary ritual-continue"
              disabled={!canContinue || advancing}
              data-ritual-autofocus
              onclick={() => void launch()}
            >
              <Rocket size={14} />
              {$t('ritual.launch.launchBtn')}
            </button>
          {:else}
            <button
              type="button"
              class="btn btn-primary ritual-continue"
              disabled={!canContinue || advancing}
              data-ritual-autofocus
              onclick={() => void advance()}
            >
              {$t('ritual.continue')}
              <ChevronRight size={14} />
            </button>
          {/if}
        </div>
      </footer>
    {/if}
  </div>

  <ConfirmDialog
    open={skipOpen}
    title={$t('ritual.skipConfirmTitle')}
    message={$t('ritual.skipConfirmMessage')}
    confirmLabel={$t('ritual.skipConfirm')}
    onConfirm={() => void confirmSkip()}
    onClose={() => (skipOpen = false)}
  />
</div>

<style>
  .ritual-overlay {
    position: fixed;
    inset: 0;
    z-index: var(--z-modal);
    background: var(--bg);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--s4) var(--s3);
    overflow-y: auto;
  }

  /* The takeover IS the page (#1809): it owns the whole viewport like the
     production views do, instead of a small centered card. Head/body/foot
     are full-width bands; steps center themselves inside the body. */
  .ritual-sheet {
    width: 100%;
    height: 100%;
    display: flex;
    flex-direction: column;
    background: var(--bg);
    padding: var(--s3) var(--s4);
    gap: var(--s2);
    box-sizing: border-box;
  }

  .ritual-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
    flex-shrink: 0;
  }

  .ritual-brand {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-width: 0;
  }

  .ritual-logo {
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.08em;
  }

  .ritual-eyebrow {
    padding-left: var(--s2);
    border-left: 1px solid var(--border);
  }

  .ritual-day {
    font-size: 12px;
    color: var(--text-muted);
    text-transform: capitalize;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .ritual-meta {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .ritual-timer {
    font-size: 11px;
    color: var(--text-muted);
  }

  .ritual-loading {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
  }

  .ritual-spinner {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    border: 2px solid var(--border);
    border-top-color: var(--xp);
    animation: ritual-spin 0.9s linear infinite;
  }

  @keyframes ritual-spin {
    to {
      transform: rotate(360deg);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .ritual-spinner {
      animation: none;
      border-top-color: var(--border);
    }
  }

  .ritual-progress {
    display: flex;
    gap: var(--s2);
    list-style: none;
    margin: 0;
    padding: 0;
    flex-shrink: 0;
  }

  .ritual-seg {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
  }

  .ritual-seg-bar {
    height: 3px;
    border-radius: var(--r-full);
    background: var(--border);
    transition: background var(--t-slow) var(--ease-out);
  }

  .ritual-seg.done .ritual-seg-bar {
    background: var(--xp);
  }

  .ritual-seg.active .ritual-seg-bar {
    background: var(--accent-border);
  }

  .ritual-seg-label {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .ritual-seg.done .ritual-seg-label {
    color: var(--xp);
  }

  .ritual-seg.active .ritual-seg-label {
    color: var(--text-primary);
    font-weight: 600;
  }

  .ritual-stepcount {
    margin: 0;
    flex-shrink: 0;
  }

  /* Flat single-surface stage (#2093 + #2086 round 2): the body is plain
     app background and the steps render directly on it — no inner boxed
     surface; the takeover itself is the container. */
  .ritual-body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    padding: var(--s4) var(--s3);
  }

  /* Keep short steps optically centered without clipping tall ones: auto
     margins absorb spare space, but collapse to zero once the content needs
     the full height and the body starts scrolling. */
  .ritual-step {
    width: min(960px, 100%);
    margin: auto;
    flex: none;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    overflow: visible;
  }

  /* Steps whose inner list scrolls itself (Elegir enfoque, #2086 owner
     review): bound the step to the body height so chrome (check-in strip,
     title) stays fixed and only .choose-list scrolls internally. The step
     root is a flex item with min-height:0, so it shrinks to fit. */
  .ritual-step.fill-step {
    width: 100%;
    height: 100%;
    min-height: 0;
    margin: 0;
    align-items: stretch;
    text-align: left;
  }

  /* Programmatic focus target only — never draw a ring on the container. */
  .ritual-step:focus {
    outline: none;
  }

  /* The embedded real calendar keeps its own boxed panel — it IS the
     calendar view, so that surface stays (#2086 round 2); the compact
     ordering fallback renders flat like the other steps. */
  .ritual-step.calendar-step {
    width: 100%;
    height: 100%;
    min-height: 0;
    margin: 0;
    align-items: stretch;
    text-align: left;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    padding: var(--s3);
    box-sizing: border-box;
  }

  .ritual-foot {
    display: flex;
    align-items: center;
    gap: var(--s3);
    flex-shrink: 0;
    padding-top: var(--s2);
    border-top: 1px solid var(--border-light);
  }

  /* ≥40px touch targets on the wizard chrome (#2055). */
  .ritual-foot .btn {
    min-height: 40px;
  }

  .ritual-skip {
    color: var(--text-muted);
    font-size: 12px;
  }

  .ritual-actions {
    margin-left: auto;
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .ritual-continue {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }

  .ritual-back {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    color: var(--text-muted);
  }

  .ritual-back:hover {
    color: var(--text-primary);
  }

  @media (max-width: 720px) {
    .ritual-sheet {
      padding: var(--s3);
    }
    .ritual-seg-label {
      display: none;
    }
    .ritual-foot {
      flex-wrap: wrap;
    }
  }
</style>
