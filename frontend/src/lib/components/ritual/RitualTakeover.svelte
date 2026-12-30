<script lang="ts">
  /**
   * Daily Startup takeover (#1809): while `GET /ritual/today` reports
   * `startup_status: pending|in_progress` this is the ONLY thing rendered —
   * the root layout swaps the entire app shell for this overlay, so no route,
   * sidebar link, header tab, status-bar action or command-palette entry can
   * be reached until the ritual completes or is explicitly skipped.
   *
   * The surface is one large pre-filled structured "note" — a route-driven
   * step-by-step pipeline (`./pipeline.ts`, routes since #2511): the user
   * picks (or accepts the suggested/remembered) route at takeover start and
   * the wizard renders only that route's steps. Step progress persists
   * through `POST /ritual/startup/step` as a `"<route>:<step>"` pointer, so
   * a reload or a second device resumes inside the same route at the same
   * step.
   */
  import { onMount, tick, type Component } from 'svelte';
  import { fromAction } from 'svelte/attachments';

  import { get } from 'svelte/store';
  import { t } from 'svelte-i18n';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import {
    api,
    type CalendarTask,
    type Goal,
    type Note,
    type RitualInboxItem,
    type RitualShortlist,
  } from '$lib/api';
  import { rise, backdropIn, dialogIn, staggerDelay } from '$lib/utils/motion';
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
    ritualTakeoverOpen,
  } from '$lib/stores/ritual';
  import { ritualCalendarLock } from '$lib/stores/ritualScheduleLock';
  import { loadUserSettings, patchUserSettings } from '$lib/utils/userSettings';
  import {
    formatDailyDateKey,
    getTodayKey,
    isDailyNoteDateFormat,
    DEFAULT_DAILY_NOTE_DATE_FORMAT,
  } from '$lib/utils/clock';
  import { openDaily, resolveManagedFolder } from '$lib/utils/notesPage';
  import { dailyNotesConfigured } from '$lib/stores/notesUi';
  import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
  import StepCloseYesterday from './StepCloseYesterday.svelte';
  import StepCheckin from './StepCheckin.svelte';
  import StepEmpty from './StepEmpty.svelte';
  import StepChoose from './StepChoose.svelte';
  import StepSchedule from './StepSchedule.svelte';
  import StepLaunch from './StepLaunch.svelte';
  import StepGoalsReview from './StepGoalsReview.svelte';
  import StepDailyNote from './StepDailyNote.svelte';
  import StepEmails from './StepEmails.svelte';
  import { IMPLEMENTED_STEP_IDS } from './steps';
  import {
    applicableSteps,
    chosenGoalIds,
    effectiveSecondaryLimit,
    FOCUS_ROUTE,
    formatResumePointer,
    optionalTailSteps,
    parseResumePointer,
    resolvePlanMode,
    resumeStepIndex,
    RITUAL_ROUTES,
    routeById,
    suggestRoute,
    type RitualContext,
    type RitualRouteDef,
    type RitualRouteId,
    type RitualStepDef,
    type RitualStepId,
  } from './pipeline';
  import {
    Sunrise,
    Rocket,
    ChevronRight,
    ChevronLeft,
    Check,
    Target,
    ClipboardList,
    Feather,
    CalendarClock,
    Route,
  } from '$lib/icons';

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
    goalInboxCount: 0,
    goalsAvailable: false,
    scheduledGoalIds: new Set<number>(),
    orderedGoalIds: [],
    // `emails` auto-skips unless the probe below upgrades this to `true`
    // (#2513); an unreachable endpoint keeps the pessimistic default.
    gmailConnected: false,
  });

  // Entity data the steps render / mutate.
  let goals = $state<Goal[]>([]);
  let inboxItems = $state<RitualInboxItem[]>([]);
  let triagedKeys = $state(new Set<string>());
  // Goal-inbox rows already handled this pass (#2512) — snoozed goals keep
  // their INBOX state but leave the pending list, mirroring `triagedKeys`.
  let triagedGoalIds = $state(new Set<number>());
  let shortlist = $state<RitualShortlist | null>(null);
  let shortlistFailed = $state(false);
  let templateNotes = $state<{ id: number; title: string }[]>([]);

  // `daily_note`/`emails` orientation data (#2513): today's daily note row
  // when it exists (generated daily files are never imported — `openDaily`
  // is the fallback), daily-notes readiness, and the Gmail mailbox the
  // `emails` step links to.
  let dailyNote = $state<Note | null>(null);
  let dailyNoteConfigured = $state(false);
  let gmailAccount = $state<string | null>(null);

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
  // Route phase (#2511): 'pick' shows the mode picker until a route is
  // chosen; a persisted resume pointer or a remembered route skips it.
  let phase = $state<'pick' | 'steps'>('pick');
  let route = $state<RitualRouteDef | null>(null);
  let rememberRoute = $state(false);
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
  // Same hand-off for the route picker (#2511) — it replaces the step stage.
  let pickEl = $state<HTMLElement | null>(null);

  const currentStep = $derived(steps[stepIdx]);
  const canContinue = $derived(currentStep ? currentStep.canContinue(ctx) : false);
  const isLaunchStep = $derived(currentStep?.id === 'launch');
  const isLastStep = $derived(steps.length > 0 && stepIdx === steps.length - 1);
  // Optional tail (#2511): while the wizard sits on a tail step of the
  // active route — and it isn't the last step — the footer offers a
  // "finish early" escape instead of forcing the tail (admin's
  // `choose → launch`).
  const onOptionalTail = $derived(
    route !== null &&
      currentStep !== undefined &&
      optionalTailSteps(route).has(currentStep.id) &&
      !isLastStep
  );
  // Smart default (#2511): suggestion only, never forced.
  const suggested = $derived(suggestRoute(ctx));

  const ROUTE_ICONS: Record<RitualRouteId, Component> = {
    focus: Target,
    admin: ClipboardList,
    light: Feather,
    decide_later: CalendarClock,
  };

  // Move focus into each freshly rendered step (#2086 keyboard flow).
  $effect(() => {
    if (!currentStep || phase !== 'steps') return;
    void currentStep.id; // dependency: rerun on every step change
    void phase; // dependency: rerun when re-entering the steps phase
    void tick().then(() => stepEl?.focus({ preventScroll: true }));
  });

  // Focus hand-off into the picker when it (re)opens mid-flow.
  $effect(() => {
    if (loading || phase !== 'pick') return;
    void phase;
    void tick().then(() => pickEl?.focus({ preventScroll: true }));
  });

  const chosenGoals = $derived(
    chosenGoalIds(ctx)
      .map((id) => goals.find((g) => g.id === id))
      .filter((g): g is Goal => g !== undefined)
  );
  const primaryGoal = $derived(goals.find((g) => g.id === ctx.primaryGoalId) ?? null);

  // goals_review (#2512): pending goal-inbox captures (INBOX goals not yet
  // handled this pass) and the active set feeding the review strip.
  const pendingGoalInbox = $derived(
    goals.filter((g) => g.state === 'INBOX' && !triagedGoalIds.has(g.id))
  );
  const activeGoals = $derived(goals.filter((g) => g.state === 'ACTIVE'));

  // Launch recap detail (#2086 review): the routine template picked while
  // scheduling, resolved from the copy the takeover keeps.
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
    const [inboxRes, shortlistRes, goalsRes, calRes, notesRes, configRes, gmailRes] =
      await Promise.allSettled([
        api.ritual.inbox(),
        api.ritual.shortlist(),
        api.goals.list(undefined, undefined, undefined, { silent: true }),
        api.google.calendarStatus(),
        api.notes.list(),
        api.config.get(),
        api.gmail.status(),
      ]);
    void loadMood();

    if (inboxRes.status === 'fulfilled') {
      inboxItems = inboxRes.value;
      ctx.inboxAvailable = true;
    }
    if (shortlistRes.status === 'fulfilled') {
      shortlist = shortlistRes.value;
      ctx.secondaryLimit = effectiveSecondaryLimit(
        shortlistRes.value.limit,
        shortlistRes.value.limit_source
      );
    } else {
      shortlistFailed = true;
    }
    if (goalsRes.status === 'fulfilled') {
      goals = goalsRes.value;
      // goals_review (#2512): the goal surface is reachable — inbox triage
      // and inline capture are both on the table.
      ctx.goalsAvailable = true;
      ctx.goalInboxCount = goalsRes.value.filter((g) => g.state === 'INBOX').length;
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
    }

    // `daily_note` data (#2513): resolve today's note row the same way the
    // notes page builds the path — persisted folder through the backend's
    // safe-default policy + the configured filename preset (#2481/#2482).
    // The filename belongs to the cutoff-aware ritual day (`ritual_day`,
    // same source `write_daily` uses) — not wall-clock today. Stored
    // `source_path`s live on the canonical vault domain, so match on the
    // `<folder>/<file>.md` tail rather than an absolute prefix.
    if (configRes.status === 'fulfilled') {
      const cfg = configRes.value;
      dailyNoteConfigured = Boolean(
        cfg.obsidian_vault_path?.trim() && cfg.daily_notes_folder?.trim()
      );
      const dailyFolder = resolveManagedFolder(cfg.daily_notes_folder, 'Diario');
      const dateFormat = isDailyNoteDateFormat(cfg.daily_notes_date_format)
        ? cfg.daily_notes_date_format
        : DEFAULT_DAILY_NOTE_DATE_FORMAT;
      const isoDay = ctx.session?.ritual_day ?? getTodayKey();
      const dayKey = formatDailyDateKey(isoDay, dateFormat);
      const tail = `${dailyFolder}/${dayKey}.md`;
      if (notesRes.status === 'fulfilled') {
        dailyNote =
          notesRes.value.find((n) => {
            const sp = (n.source_path ?? '').replace(/\\/g, '/');
            return sp === tail || sp.endsWith(`/${tail}`);
          }) ?? null;
      }
    }

    // `emails` data (#2513): silent-fail like the other optional
    // integrations — a missing/old backend keeps `gmailConnected: false`
    // and the step auto-skips. The unread badge is best-effort: labels
    // 404 on pre-#2090 backends, which leaves `gmailUnread` unset and the
    // step degrades to a generic prompt.
    if (gmailRes.status === 'fulfilled' && gmailRes.value.connected) {
      ctx.gmailConnected = true;
      gmailAccount =
        gmailRes.value.accounts.find((a) => a.is_active)?.email_address ??
        gmailRes.value.accounts[0]?.email_address ??
        null;
      try {
        const labels = await api.gmail.labels();
        ctx.gmailUnread =
          labels.find((l) => l.id === 'INBOX')?.messages_unread ??
          labels.find((l) => l.id === 'UNREAD')?.messages_unread ??
          null;
      } catch (e) {
        logger.warn('[ritual] gmail labels probe failed:', e);
      }
    }

    ctx.inboxRemaining = inboxItems.length;
    ctx.orderedGoalIds = chosenGoalIds(ctx);
    // Route steps auto-skip while their component is unregistered (#2511).
    ctx.implementedSteps = IMPLEMENTED_STEP_IDS;
    loading = false;

    // Route resolution (#2511): a persisted `"<route>:<step>"` pointer
    // reopens inside its route (reload / second device); a legacy bare-step
    // pointer belongs to the pre-route pipeline — always `focus`; a
    // remembered route skips the picker; otherwise the user picks.
    const saved = parseResumePointer(ctx.session?.session.startup_step);
    const remembered = routeById(loadUserSettings().ritual?.startupRoute);
    rememberRoute = remembered !== undefined;
    if (saved.route !== null) {
      void enterRoute(routeById(saved.route) ?? FOCUS_ROUTE);
    } else if (saved.step !== null) {
      void enterRoute(FOCUS_ROUTE);
    } else if (remembered) {
      void enterRoute(remembered);
    }
    // No pointer and nothing remembered → `phase` stays 'pick'.
  }

  // ── Route selection (#2511) ──────────────────────────────────────────────
  function pickRoute(id: RitualRouteId): void {
    // "Remember my choice" persists via user settings (`ui-preferences`,
    // mirrored remotely since #1764) — an unchecked pick clears a stale
    // remembered route so the picker keeps appearing.
    const next = rememberRoute ? id : undefined;
    if (loadUserSettings().ritual?.startupRoute !== next) {
      patchUserSettings({ ritual: { startupRoute: next } });
    }
    void enterRoute(routeById(id) ?? FOCUS_ROUTE);
  }

  /** Enter a route: compute its applicable steps and the resume pointer,
   * then persist the position so reloads / second devices reopen in place. */
  async function enterRoute(r: RitualRouteDef): Promise<void> {
    route = r;
    steps = applicableSteps(ctx, r);
    stepIdx = resumeStepIndex(ctx, r);
    phase = 'steps';
    // Restore the check-in energy persisted earlier (reload / second device).
    const savedEnergy = ctx.session?.session.plan?.checkin?.energy;
    if (typeof savedEnergy === 'number') ctx.energy = savedEnergy;
    // Entering the takeover marks the session in_progress and persists the
    // resume pointer (#1809: reload / second device land on the same step).
    if (steps.length > 0) void persistStep(steps[stepIdx].id);
  }

  // ── Step persistence ─────────────────────────────────────────────────────
  // `POST /ritual/startup/step` stores the resume pointer — a
  // `"<route>:<step>"` encoded string since #2511 (stored verbatim
  // server-side); the plan itself is validated and stored by
  // `POST /ritual/startup/complete` (#1808).
  // `data` rides along as the step's payload — the check-in energy pick is
  // the only producer today (#1809); the backend merges it into
  // `plan.checkin` whatever step id the write arrives with.
  async function persistStep(stepId: RitualStepId, data?: Record<string, unknown>): Promise<void> {
    try {
      const pointer = route ? formatResumePointer(route, stepId) : stepId;
      const session = await api.ritual.startupStep(pointer, data);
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
      ...(plan.primary_goal_id != null ? [plan.primary_goal_id] : []),
      ...(plan.secondary_goal_ids ?? []),
      ...(plan.light_task_ids ?? []),
    ];
  }

  const yesterdayPendingCount = $derived(yesterdayPlanGoalIds().length);

  /** A goal created inline in Choose or goals_review joins the entity cache
   * immediately so scheduling, launch and the goal-inbox triage list can
   * resolve it without refetching the list. */
  function handleGoalCreated(goal: Goal): void {
    goals = [...goals.filter((g) => g.id !== goal.id), goal];
    if (goal.state === 'INBOX') ctx.goalInboxCount = pendingGoalInbox.length;
  }

  // ── Goal inbox triage (goals_review, #2512) — same deferrable contract
  // as the note inbox: snooze performs no mutation and untouched captures
  // stay INBOX for a later pass; the step never hard-blocks.
  async function goalReviewTriage(
    goal: Goal,
    action: 'activate' | 'dismiss' | 'snooze'
  ): Promise<void> {
    try {
      if (action !== 'snooze') {
        const updated = await api.goals.update(goal.id, {
          state: action === 'activate' ? 'ACTIVE' : 'CANCELLED',
        });
        goals = goals.map((g) => (g.id === updated.id ? updated : g));
      }
      triagedGoalIds = new Set([...triagedGoalIds, goal.id]);
      ctx.goalInboxCount = pendingGoalInbox.length;
    } catch (e) {
      logger.error('[ritual] goal triage failed:', e);
      showNotification($t('ritual.goalsReview.triageError'), 'error');
    }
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

      // Leaving a step hosting the check-in ships the check-in payload —
      // the mood pick already reached `/mood` through MoodPicker; the
      // energy pick rides the step `data`, which the backend merges into
      // `plan.checkin` whatever step id it arrives with (#1809), so reloads
      // and second devices resume the values and the daily note renders
      // them (#1814). Choose hosts the strip on `focus`/`admin`; the
      // standalone check-in step hosts it on `light` (#2511).
      const stepData =
        (currentStep.id === 'choose' || currentStep.id === 'checkin') && ctx.energy !== null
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
        plan_mode: 'committed',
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

  /** Complete the Startup without entering Focus Mode (#2511): how open
   * routes end (and how `admin` finishes early on its optional planning
   * tail). The plan mode resolves from the route — `auto` lands
   * `committed` when a primary goal was picked, `open` otherwise (#2510). */
  async function finish(): Promise<void> {
    if (advancing || !route) return;
    const planMode = resolvePlanMode(route, ctx);
    // `auto` only resolves `committed` with a primary picked, so this guard
    // can't trip through normal use — belt against a fixed `committed`
    // route ever reaching here without one (the backend would reject).
    if (planMode === 'committed' && ctx.primaryGoalId === null) return;
    advancing = true;
    try {
      // Light tasks chosen on the tail materialize before finishing — the
      // advance-time materialization only runs when leaving Choose.
      if (lightTasks.length > 0) await materializeLightTasks();
      await persistStep(currentStep?.id ?? route.steps[route.steps.length - 1]);
      const session = await api.ritual.startupComplete({
        plan_mode: planMode,
        primary_goal_id: ctx.primaryGoalId,
        secondary_goal_ids: ctx.secondaryGoalIds,
        light_task_ids: lightTaskIds,
      });
      applyRitualSession(session);
      if (ctx.session) ctx.session = { ...ctx.session, session };
      dismissTakeover();
      void refreshRitual();
    } catch (e) {
      logger.error('[ritual] startup complete failed:', e);
      showNotification($t('ritual.completeError'), 'error');
    } finally {
      advancing = false;
    }
  }

  // ── Deep-link steps (#2513) ──────────────────────────────────────────────
  // The takeover is a hard lock — no route is reachable while the session is
  // actionable, so the daily-note/Gmail deep-links are the escape valve the
  // epic describes: finish the route in its resolved plan mode (`open` for
  // light/decide_later; `auto` → `open` for admin's orientation head) and
  // only then navigate. If `finish()` fails the takeover stays on screen
  // and the navigation never happens.

  /** Today's daily note: existing row → the note editor; none yet → the
   * notes page's `openDaily` composer bound to the daily path (generated
   * daily files are never imported into the notes table). */
  async function openDailyNote(): Promise<void> {
    await finish();
    if (get(ritualTakeoverOpen)) return;
    if (dailyNote) {
      await goto(resolve(`/notes?id=${dailyNote.id}`));
      return;
    }
    // `openDaily` gates on `dailyNotesConfigured` — seed it from the probe
    // result: when unconfigured it detours to Settings (now reachable).
    dailyNotesConfigured.set(dailyNoteConfigured);
    await goto(resolve('/notes'));
    await openDaily();
  }

  async function openGmail(): Promise<void> {
    await finish();
    if (get(ritualTakeoverOpen)) return;
    await goto(resolve('/gmail'));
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
    if (isLaunchStep) void launch();
    else if (isLastStep) void finish();
    else void advance();
  }

  onMount(() => {
    // MoodPicker reads `todayMood`; keep ctx.moodLogged in sync so the
    // check-in strip inside Choose gates Continue (a pre-existing entry
    // counts too).
    const unsub = todayMood.subscribe((m) => {
      ctx.moodLogged = m !== null;
      ctx.moodScore = m?.score ?? null;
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
  {@attach fromAction(focusTrap, () => ({ initialFocus: '[data-ritual-autofocus]', restoreFocus: false }))}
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
        {#if phase === 'steps' && route}
          {const ChipIcon = $derived(ROUTE_ICONS[route.id])}
          <button
            type="button"
            class="ritual-route-chip"
            title={$t('ritual.routes.change')}
            onclick={() => (phase = 'pick')}
          >
            <ChipIcon size={12} />
            <span class="mono">{$t(`ritual.routes.${route.id}.name`)}</span>
          </button>
        {/if}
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
    {:else if phase === 'pick'}
      <!-- Route picker (#2511): "¿Cómo empezás hoy?" — pick a route, or take
           the suggested one. "Remember my choice" skips this screen from
           the next Startup on. -->
      <section class="ritual-body">
        <!-- tabindex=-1 is a programmatic focus target for the phase-change
             hand-off only — it never enters the tab cycle. -->
        <div class="ritual-step ritual-pick" tabindex="-1" bind:this={pickEl} in:rise>
          <header class="pick-head">
            <Route size={14} strokeWidth={1.8} color="var(--xp)" />
            <span class="label">{$t('ritual.routes.label')}</span>
          </header>
          <h2 class="pick-title">{$t('ritual.routes.title')}</h2>
          <p class="pick-hint">{$t('ritual.routes.hint')}</p>

          <div class="route-options" role="group" aria-label={$t('ritual.routes.title')}>
            {#each RITUAL_ROUTES as r, i (r.id)}
              {const RouteIcon = $derived(ROUTE_ICONS[r.id])}
              <button
                type="button"
                class={['route-option', { suggested: r.id === suggested }]}
                onclick={() => pickRoute(r.id)}
                data-ritual-autofocus={r.id === suggested ? true : undefined}
                in:rise={{ delay: staggerDelay(i, { step: 50 }) }}
              >
                <span class="route-option-icon"><RouteIcon size={16} /></span>
                <span class="route-option-text">
                  <strong>{$t(`ritual.routes.${r.id}.name`)}</strong>
                  <span class="caption">{$t(`ritual.routes.${r.id}.desc`)}</span>
                </span>
                {#if r.id === suggested}
                  <span class="route-badge label">{$t('ritual.routes.suggested')}</span>
                {/if}
              </button>
            {/each}
          </div>

          <label class="route-remember">
            <input type="checkbox" bind:checked={rememberRoute} />
            <span class="caption">{$t('ritual.routes.remember')}</span>
          </label>
        </div>
      </section>
    {:else if steps.length === 0}
      <div class="ritual-loading" role="status">
        <span class="caption">{$t('ritual.noSteps')}</span>
        {#if route && resolvePlanMode(route, ctx) === 'committed'}
          <button class="btn btn-primary" onclick={() => void launch()} disabled={advancing}>
            {$t('ritual.launch.launchBtn')}
          </button>
        {:else}
          <button
            class="btn btn-primary"
            onclick={() => void finish()}
            disabled={advancing}
            data-ritual-autofocus
          >
            {$t('ritual.routes.finishDay')}
          </button>
        {/if}
      </div>
    {:else}
      <!-- Step progress — segmented bar, one segment per applicable step. -->
      <ol class="ritual-progress" aria-label={$t('ritual.progress')}>
        {#each steps as step, i (step.id)}
          <li
            class={['ritual-seg', { done: i < stepIdx, active: i === stepIdx }]}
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
            class={['ritual-step', { 'calendar-step': currentStep.id === 'schedule' && ctx.calendarAvailable, 'fill-step': currentStep.id === 'choose' || currentStep.id === 'launch' }]}
            tabindex="-1"
            bind:this={stepEl}
            in:rise
          >
            {#if currentStep.id === 'close_yesterday'}
              <StepCloseYesterday
                pendingCount={yesterdayPendingCount}
                bind:carryOver
              />
            {:else if currentStep.id === 'checkin'}
              <StepCheckin bind:ctx />
            {:else if currentStep.id === 'empty'}
              <StepEmpty
                items={inboxItems.filter((i) => !triagedKeys.has(itemKey(i)))}
                onTriage={triage}
                onDump={dump}
              />
            {:else if currentStep.id === 'goals_review'}
              <StepGoalsReview
                inboxGoals={pendingGoalInbox}
                {activeGoals}
                onTriage={goalReviewTriage}
                onGoalCreated={handleGoalCreated}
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
                {primaryTemplateTitle} />
            {:else if currentStep.id === 'daily_note'}
              <StepDailyNote
                note={dailyNote}
                configured={dailyNoteConfigured}
                onOpen={openDailyNote}
              />
            {:else if currentStep.id === 'emails'}
              <StepEmails
                unread={ctx.gmailUnread ?? null}
                account={gmailAccount}
                onOpen={openGmail}
              />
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
          {#if onOptionalTail}
            <button
              type="button"
              class="btn btn-ghost ritual-finish-early"
              disabled={advancing}
              onclick={() => void finish()}
            >
              {$t('ritual.routes.finishEarly')}
            </button>
          {/if}
          {#if isLaunchStep}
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
          {:else if isLastStep}
            <button
              type="button"
              class="btn btn-primary ritual-continue"
              disabled={!canContinue || advancing}
              data-ritual-autofocus
              onclick={() => void finish()}
            >
              {$t('ritual.routes.finishDay')}
              <ChevronRight size={14} />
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
    transition: background var(--t-slow);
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
    width: 100%;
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

  /* The embedded real calendar fills the stage; its own panels are the only
     surfaces. */
  .ritual-step.calendar-step {
    width: 100%;
    height: 100%;
    min-height: 0;
    margin: 0;
    align-items: stretch;
    text-align: left;
    overflow: hidden;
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

  /* Route chip in the header meta — reopens the picker mid-flow (#2511). */
  .ritual-route-chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    min-height: 40px;
    padding: 0 var(--s2);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: transparent;
    color: var(--text-muted);
    font-size: 10px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      color var(--t-fast);
  }

  .ritual-route-chip:hover {
    border-color: var(--accent-border);
    color: var(--text-primary);
  }

  /* Route picker (#2511) — same flat step-card treatment as the other steps;
     option rows mirror the close-option radio-cards of StepCloseYesterday. */
  .ritual-pick {
    width: min(560px, 100%);
    margin: auto;
    gap: var(--s3);
  }

  .ritual-pick:focus {
    outline: none;
  }

  .pick-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .pick-title {
    margin: 0;
    font-size: 22px;
    font-weight: 700;
  }

  .pick-hint {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    max-width: 60ch;
    line-height: 1.55;
  }

  .route-options {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    width: 100%;
    margin-top: var(--s2);
  }

  .route-option {
    position: relative;
    display: flex;
    align-items: center;
    gap: var(--s3);
    min-height: 40px;
    padding: var(--s3) var(--s4);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    cursor: pointer;
    color: var(--text-secondary);
    text-align: left;
    transition:
      border-color var(--t-fast),
      background var(--t-fast),
      color var(--t-fast);
  }

  .route-option:hover {
    background: var(--hover);
    color: var(--text-primary);
  }

  .route-option.suggested {
    border-color: var(--accent-border);
  }

  .route-option-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    flex-shrink: 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-muted);
  }

  .route-option.suggested .route-option-icon {
    border-color: var(--accent-border);
    color: var(--xp);
  }

  .route-option-text {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1;
    font-size: 13px;
  }

  .route-badge {
    flex-shrink: 0;
    color: var(--xp);
  }

  .route-remember {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
    min-height: 40px;
    cursor: pointer;
    color: var(--text-secondary);
  }

  /* No explicit size on the input — the 40px label is the tap target and
     the native checkbox keeps its UA size (avoids the sub-40px tap-target
     gate on interactive-element selectors, #2055/#2118). */
  .route-remember input {
    accent-color: var(--accent);
  }

  .ritual-finish-early {
    color: var(--text-muted);
  }

  .ritual-finish-early:hover {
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
