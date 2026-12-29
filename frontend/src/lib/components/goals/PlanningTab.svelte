<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  // "Planificación" tab extracted from the /goals page (#1271 slice). The page
  // only mounts it while `currentTab === 'planning'`, so mount-gated effects
  // replace the old `currentTab === 'planning'` guards (same contract as
  // HistoryTab). Selection, view, cursor, layers and assignments live in the
  // shared planning-calendar store (#1660); `poolFilter`/`poolOpen` are
  // $bindable because the page owns their `joidy.goals.*` persistence.
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import {
    Check,
    ChevronLeft,
    ChevronRight,
    CalendarDays,
    FileText,
    List,
    Lock,
    Target,
    X,
  } from '$lib/icons';
  import {
    api,
    type CalendarEvent,
    type CalendarTask,
    type Goal,
    type Note,
    type PersonalStreak,
  } from '$lib/api';
  import PlanningCalendar, {
    type CalendarDayBadge,
    type CalendarDayChip,
  } from '$lib/components/calendar/PlanningCalendar.svelte';
  import CalendarLayerToggles from '$lib/components/calendar/CalendarLayerToggles.svelte';
  import {
    CHIP_DENSITY_LIMITS,
    PLAN_TEMPS,
    agendaDaysFor,
    assignGoal,
    assignedIdsForDate,
    calendarLayers,
    chipDensity,
    getNormalizedDate,
    jumpToPlanningDay,
    loadAssignmentsForRange,
    monthCellsFor,
    planningAssignments,
    planningCursor,
    planningEventSources,
    planningSelectedDay,
    planningView,
    refreshAssignmentsForDate,
    goPlanningToday,
    setPlanningView,
    shiftPlanningPeriod,
    unassignGoal,
    weekDaysFor,
  } from '$lib/stores/planningCalendar';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import GoalFromEventModal, {
    type GoalEventSeed,
  } from '$lib/components/GoalFromEventModal.svelte';
  import { marquee } from '$lib/actions/marquee';
  import { safeExternalUrl } from '$lib/utils/markdownFormat';
  import { localDayKey } from '$lib/utils/date';
  import { showNotification } from '$lib/stores/notifications';
  import {
    getGoalColor,
    getGoalStatusOnDate,
    isAssignedOnDate,
    isListGoal,
    temporalityLabels,
    type GoalsPoolFilter,
  } from '$lib/utils/goalsDerived';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';
  import { locale } from '$lib/stores/locale';

  interface Props {
    goals: Goal[];
    /** Already loaded for the linked-note controls — reused for the notes
     *  layer badge, no extra fetch needed. */
    notes: Note[];
    /** Local YYYY-MM-DD key for "today"; the page owns the midnight rollover
     *  (syncToday) that bumps it and re-points a today-pinned selection. */
    todayIso: string;
    /** Persisted by the page (`goals.poolFilter` pref, #1673). */
    poolFilter?: GoalsPoolFilter;
    /** Persisted by the page (`goals.poolOpen` pref, #1673). */
    poolOpen?: boolean;
    /** Opens the goal editor (/goals/[id]) for a chip/detail row. */
    onOpenGoal: (goal: Goal) => void;
    /** A goal created from a calendar event — the page prepends it to its
     *  goals list; the assignment refetch stays internal. */
    onGoalCreated: (goal: Goal) => void;
  }

  let {
    goals,
    notes,
    todayIso,
    poolFilter = $bindable<GoalsPoolFilter>('recent'),
    poolOpen = $bindable(true),
    onOpenGoal,
    onGoalCreated,
  }: Props = $props();

  // Planning selection + assignments live in the shared planning-calendar
  // store (#1660). `selDay` resolves a concrete day for this surface (the
  // shared selection is nullable — /calendar unselects on re-click).
  const selDay = $derived($planningSelectedDay ?? todayIso);
  // Read aliases for the agenda rail / day detail; writes go through the
  // store actions (assignGoal/unassignGoal/refreshAssignmentsForDate), which
  // also repost goal_event_ids so event-source links survive (#1645).
  const assignments = $derived($planningAssignments);
  const assignmentEventSources = $derived($planningEventSources);

  const filteredUnassignedGoals = $derived.by(() => {
    // PAUSED goals are shelved — they stay out of the assignment pool just
    // like they stay out of the execution queue (#1817).
    let unassigned = goals.filter(
      (g) => isListGoal(g) && g.state !== 'PAUSED' && !isAssignedOnDate(goals, assignments, g.id, selDay)
    );
    if (poolFilter === 'active') {
      unassigned = unassigned.filter((g) => g.state === 'ACTIVE');
    } else if (poolFilter === 'completed') {
      unassigned = unassigned.filter((g) => g.state === 'COMPLETED' || g.is_completed);
    } else if (poolFilter === 'failed') {
      unassigned = unassigned.filter((g) => g.state === 'FAILED');
    }
    unassigned.sort((a, b) => b.id - a.id);
    return unassigned;
  });

  async function assignGoalToDate(goalId: number, date: string) {
    if (!date) return;
    const goal = goals.find((g) => g.id === goalId);
    if (!goal) return;
    // The store mirrors into calendar_tasks by default and reposts sibling
    // goal_event_ids (#goal-planning-calendar/#1645); refresh the agenda
    // rail so the mirrored task shows up.
    await assignGoal(goal, date);
    void loadRangeAgenda();
  }

  async function unassignGoalFromDate(goalId: number, date: string) {
    if (!date) return;
    const goal = goals.find((g) => g.id === goalId);
    if (!goal) return;
    await unassignGoal(goal, date);
    void loadRangeAgenda();
  }

  // ── Planning v2 — shared calendar component + store (#1660) ──
  // The grid lives in lib/components/calendar/PlanningCalendar.svelte; the
  // goals surface keeps its own toolbar, goal pool and day-detail aside.
  let dragGoalId = $state<number | null>(null);

  // 'agenda' is a /calendar-only view — coerce back to the month grid here.
  const plnView = $derived<'month' | 'week'>($planningView === 'agenda' ? 'month' : $planningView);

  const planningPeriodLabel = $derived.by(() => {
    if (plnView === 'month') {
      const d = new Date($planningCursor + 'T12:00:00');
      const label = d.toLocaleDateString($locale, { month: 'long', year: 'numeric' });
      return label.charAt(0).toUpperCase() + label.slice(1);
    }
    const days = weekDaysFor($planningCursor);
    const first = new Date(days[0] + 'T12:00:00');
    const last = new Date(days[6] + 'T12:00:00');
    return `${first.toLocaleDateString($locale, { day: 'numeric', month: 'short' })} – ${last.toLocaleDateString($locale, { day: 'numeric', month: 'short', year: 'numeric' })}`;
  });

  // Union of every day iso currently visible across the three grid modes —
  // bounds the assignment prefetch and the tasks-layer fetch.
  const planningVisibleDays = $derived.by(() => {
    const days = new Set<string>();
    for (const c of monthCellsFor($planningCursor)) days.add(c.iso);
    for (const d of weekDaysFor($planningCursor)) days.add(d);
    for (const d of agendaDaysFor($planningCursor)) days.add(d);
    // Preload the upcoming week so the editor rail agenda never waits.
    const today = new Date();
    for (let i = 0; i < 7; i++) {
      const d = new Date(today);
      d.setDate(today.getDate() + i);
      days.add(localDayKey(d));
    }
    return [...days].sort();
  });

  $effect(() => {
    loadAssignmentsForRange(planningVisibleDays).catch(logger.error);
  });

  // ── Real-calendar agenda for the visible planning range ──
  // Events + tasks are fetched once for the whole visible range and bucketed
  // per day, so every day cell can show real titles and colors (#1645/#1668).
  // Clicks open a detail modal; Google events can also be deleted from the
  // day-detail rail — any other editing stays in /calendar.
  let rangeTasks = $state<CalendarTask[]>([]);
  let rangeEvents = $state<CalendarEvent[]>([]);
  let agendaLoading = $state(false);
  let agendaDetail = $state<
    { kind: 'event'; event: CalendarEvent } | { kind: 'task'; task: CalendarTask } | null
  >(null);
  // Google event pending delete confirmation (same pattern as goalToDelete).
  let eventToDelete = $state<CalendarEvent | null>(null);
  // Google event → quick goal creation (#goal-from-event)
  let goalFromEventSeed = $state<GoalEventSeed | null>(null);

  type PlanningAgendaEntry =
    | { kind: 'event'; sort: string; event: CalendarEvent }
    | { kind: 'task'; sort: string; task: CalendarTask };

  const AGENDA_PRIORITY_COLORS: Record<string, string> = {
    LOW: 'var(--text-muted)',
    MEDIUM: 'var(--link)',
    HIGH: 'var(--warning, #d9a13b)',
    URGENT: 'var(--error)',
  };
  const RECURRENCE_LABEL_KEYS: Record<string, string> = {
    NONE: 'calendar.recurrenceNone',
    DAILY: 'calendar.recurrenceDaily',
    WEEKLY: 'calendar.recurrenceWeekly',
    MONTHLY: 'calendar.recurrenceMonthly',
  };
  const REMINDER_LABEL_KEYS: Record<number, string> = {
    5: 'calendar.reminderMin5',
    15: 'calendar.reminderMin15',
    30: 'calendar.reminderMin30',
    60: 'calendar.reminderMin60',
  };

  function eventDayKey(ev: CalendarEvent): string {
    // All-day events are cached as UTC midnight — bucket by the raw date
    // prefix so they don't shift to the previous local day (same rule as
    // the /calendar page).
    if (ev.all_day) return ev.start_at.slice(0, 10);
    return localDayKey(new Date(ev.start_at));
  }

  function eventTimeLabel(ev: CalendarEvent): string {
    if (ev.all_day) return $t('calendar.allDay');
    const start = new Date(ev.start_at);
    if (!ev.end_at) return start.toLocaleTimeString($locale, { hour: '2-digit', minute: '2-digit' });
    const end = new Date(ev.end_at);
    return `${start.toLocaleTimeString($locale, { hour: '2-digit', minute: '2-digit' })} – ${end.toLocaleTimeString($locale, { hour: '2-digit', minute: '2-digit' })}`;
  }

  function taskTimeLabel(task: CalendarTask): string {
    if (!task.start_time) return '·';
    const start = task.start_time.slice(0, 5);
    return task.end_time ? `${start} – ${task.end_time.slice(0, 5)}` : start;
  }

  function reminderLabel(minutes: number | null): string {
    if (minutes === null) return '—';
    const key = REMINDER_LABEL_KEYS[minutes];
    return key ? $t(key) : `${minutes} min`;
  }

  async function loadRangeAgenda(): Promise<void> {
    const dates = planningVisibleDays;
    if (dates.length === 0) return;
    agendaLoading = true;
    const first = dates[0];
    const last = dates[dates.length - 1];
    // Pad both bounds a day: all-day events are cached at UTC midnight,
    // which lands on the adjacent local day in offset zones — the exact
    // day is filtered client-side by eventDayKey (same rule as /calendar).
    const start = new Date(`${first}T00:00:00`);
    start.setDate(start.getDate() - 1);
    const end = new Date(`${last}T23:59:59.999`);
    end.setDate(end.getDate() + 1);
    try {
      const [evts, taskRows] = await Promise.all([
        api.google.calendarEvents({
          start: start.toISOString(),
          end: end.toISOString(),
        }),
        api.calendarTasks.list({ start: first, end: last }),
      ]);
      rangeEvents = evts;
      rangeTasks = taskRows;
    } catch (e) {
      logger.error('Error loading planning agenda:', e);
    } finally {
      agendaLoading = false;
    }
  }

  // True when `task` is the auto-created calendar mirror of a goal assigned
  // on its own anchor date — the goal chip already represents it, so the
  // agenda must not render the same item twice. A mirror the user moved to
  // a non-anchor date keeps showing as a regular task.
  function isMirrorOfAssignedGoal(task: CalendarTask): boolean {
    if (task.goal_id === null || !task.date) return false;
    return PLAN_TEMPS.some((temp) => {
      const anchor = getNormalizedDate(task.date as string, temp);
      return anchor === task.date && (assignments[anchor] || []).includes(task.goal_id as number);
    });
  }

  // Merged, time-sorted read-only agenda bucketed by day. Tasks that mirror
  // a Google event (google_event_id) suppress the cached Google copy so each
  // item appears once — same dedup rule as /calendar. Events that seeded a
  // goal-from-event assignment are likewise represented by the goal chip.
  const agendaByDay = $derived.by(() => {
    const byDay = new Map<string, PlanningAgendaEntry[]>();
    const mirroredGoogleIds = new Set(
      rangeTasks.map((t) => t.google_event_id).filter((id): id is string => id !== null)
    );
    const sourcedEventIds = new Set(
      Object.values(assignmentEventSources).flatMap((m) => Object.values(m))
    );
    const push = (key: string, item: PlanningAgendaEntry) => {
      const list = byDay.get(key) ?? [];
      list.push(item);
      byDay.set(key, list);
    };
    for (const ev of rangeEvents) {
      if (mirroredGoogleIds.has(ev.google_id)) continue;
      if (sourcedEventIds.has(ev.google_id)) continue;
      push(eventDayKey(ev), {
        kind: 'event',
        sort: ev.all_day ? '00:00' : ev.start_at.slice(11, 16),
        event: ev,
      });
    }
    for (const task of rangeTasks) {
      if (!task.date) continue;
      if (isMirrorOfAssignedGoal(task)) continue;
      push(task.date, { kind: 'task', sort: task.start_time?.slice(0, 5) ?? '99:99', task });
    }
    for (const list of byDay.values()) {
      list.sort((a, b) => {
        if (a.sort !== b.sort) return a.sort.localeCompare(b.sort);
        const al = a.kind === 'event' ? (a.event.summary ?? '') : a.task.title;
        const bl = b.kind === 'event' ? (b.event.summary ?? '') : b.task.title;
        return al.localeCompare(bl);
      });
    }
    return byDay;
  });

  // Selected-day agenda for the detail rail.
  const dayAgendaItems = $derived.by(() => agendaByDay.get(selDay) ?? []);

  function agendaEntryColor(item: PlanningAgendaEntry): string {
    if (item.kind === 'event') return item.event.color ?? 'var(--text-muted)';
    return item.task.color ?? AGENDA_PRIORITY_COLORS[item.task.priority] ?? 'var(--text-muted)';
  }

  function agendaEntryTitle(item: PlanningAgendaEntry): string {
    return item.kind === 'event' ? item.event.summary || '—' : item.task.title;
  }

  function agendaEntryTime(item: PlanningAgendaEntry): string {
    return item.kind === 'event' ? eventTimeLabel(item.event) : taskTimeLabel(item.task);
  }

  function openAgendaDetail(item: PlanningAgendaEntry): void {
    agendaDetail =
      item.kind === 'event' ? { kind: 'event', event: item.event } : { kind: 'task', task: item.task };
  }

  function confirmDeleteAgendaEvent(ev: CalendarEvent): void {
    eventToDelete = ev;
  }

  async function handleConfirmDeleteAgendaEvent(): Promise<void> {
    if (!eventToDelete) return;
    const ev = eventToDelete;
    try {
      await api.google.calendarDeleteEvent(ev.google_id, ev.calendar_id);
      rangeEvents = rangeEvents.filter(
        (e) => !(e.google_id === ev.google_id && e.calendar_id === ev.calendar_id)
      );
      if (agendaDetail?.kind === 'event' && agendaDetail.event.google_id === ev.google_id) {
        agendaDetail = null;
      }
      eventToDelete = null;
      showNotification($t('goalsPage.eventDeleted'), 'success');
    } catch (e) {
      logger.error('Error deleting calendar event:', e);
      showNotification($t('goalsPage.eventDeleteError'), 'error');
    }
  }

  $effect(() => {
    // Anchor read keeps this effect subscribed to the visible range
    // (view switch, month/week navigation) so the agenda refetches.
    const anchor = planningVisibleDays[0];
    if (!anchor) return;
    loadRangeAgenda().catch(logger.error);
  });

  // Quick-nav to /calendar on the selected planning day (#1668). The date is
  // carried in the query param; the calendar consumes it on mount.
  function openPlanningInCalendar() {
    void goto(resolve(`/calendar?date=${selDay}`));
  }

  // Streaks layer: lazy — personal streaks only load when the layer is on.
  let planningStreaks = $state<PersonalStreak[]>([]);
  let streaksFetched = $state(false);
  $effect(() => {
    if (!$calendarLayers.streaks || streaksFetched) return;
    streaksFetched = true;
    api.personalStreaks
      .list()
      .then((list) => (planningStreaks = list))
      .catch((e) => {
        streaksFetched = false;
        logger.error('[goals] streaks fetch failed:', e);
      });
  });

  // Notes layer: badge counting notes created on each day — the notes list is
  // already loaded for the linked-note controls, no extra fetch needed.
  const notesCountByDay = $derived.by(() => {
    const byDay = new Map<string, number>();
    for (const note of notes) {
      const key = note.created_at.slice(0, 10);
      byDay.set(key, (byDay.get(key) ?? 0) + 1);
    }
    return byDay;
  });

  // Unified day chips: planning-assignment goal chips + real-agenda chips
  // (Google events, calendar tasks). agendaByDay already dedupes: a task
  // mirrored from an assignment and an event that seeded a goal render as
  // the goal chip only (#1234, #1645, #1660). Layer toggles gate events
  // (google) and tasks independently.
  function planningChipsForDay(iso: string): CalendarDayChip[] {
    const layers = $calendarLayers;
    const assigned = layers.planning ? assignedIdsForDate($planningAssignments, iso) : [];
    const chips: CalendarDayChip[] = [];

    for (const item of agendaByDay.get(iso) ?? []) {
      if (item.kind === 'event') {
        if (!layers.google) continue;
        chips.push({
          key: `ev-${item.event.google_id}`,
          kind: 'google',
          label: item.event.summary || '—',
          time: item.event.all_day ? null : item.event.start_at.slice(11, 16),
          allDay: item.event.all_day,
          locked: true,
          color: item.event.color ?? undefined,
          title: item.event.location
            ? `${item.event.summary} · ${item.event.location}`
            : item.event.summary || '—',
          payload: item,
        });
      } else {
        if (!layers.tasks) continue;
        chips.push({
          key: `ct-${item.task.id}`,
          kind: 'task',
          label: item.task.title,
          time: item.task.start_time ? item.task.start_time.slice(0, 5) : null,
          priority: item.task.priority,
          done: item.task.done,
          recurring: item.task.recurrence !== 'NONE',
          color: item.task.color ?? undefined,
          title: item.task.goal_title
            ? `${item.task.title} · ${item.task.goal_title}`
            : item.task.title,
          payload: item,
        });
      }
    }

    for (const id of assigned) {
      const g = goals.find((x) => x.id === id);
      if (!g) continue;
      const status = getGoalStatusOnDate(g, iso);
      chips.push({
        key: `g-${id}-${iso}`,
        kind: 'goal',
        label: g.title,
        color:
          status === 'FAILED'
            ? 'var(--error)'
            : status === 'COMPLETED'
              ? 'var(--success)'
              : getGoalColor(g),
        done: status === 'COMPLETED',
        removable: true,
        meta: temporalityLabels($t)[g.temporality] || g.temporality,
        title: g.title,
        payload: g,
      });
    }

    chips.sort((a, b) => (a.time ?? '99:99').localeCompare(b.time ?? '99:99'));
    return chips;
  }

  function planningBadgesForDay(iso: string): CalendarDayBadge[] {
    const layers = $calendarLayers;
    const badges: CalendarDayBadge[] = [];
    if (layers.streaks) {
      for (const streak of planningStreaks) {
        if (streak.is_archived) continue;
        const entry = streak.history?.find((h) => h.date === iso);
        badges.push({
          key: `s-${streak.id}`,
          kind: 'streak',
          icon: streak.icon || streak.emoji,
          color: streak.color || 'var(--xp)',
          checked: entry?.checked ?? false,
          title: streak.name,
        });
      }
    }
    if (layers.notes) {
      const count = notesCountByDay.get(iso) ?? 0;
      if (count > 0) {
        badges.push({
          key: 'notes',
          kind: 'note',
          count,
          title: $t('calendar.layer.notes'),
        });
      }
    }
    return badges;
  }

  function onPoolDragStart(e: DragEvent, goalId: number) {
    dragGoalId = goalId;
    e.dataTransfer?.setData('text/plain', String(goalId));
    if (e.dataTransfer) e.dataTransfer.effectAllowed = 'copy';
  }

  function onCellDrop(e: DragEvent, iso: string) {
    e.preventDefault();
    const id = Number(e.dataTransfer?.getData('text/plain')) || dragGoalId;
    if (id) assignGoalToDate(id, iso);
    dragGoalId = null;
  }

  function onPlanningChipClick(chip: CalendarDayChip) {
    if (chip.kind === 'goal' && chip.payload) {
      onOpenGoal(chip.payload as Goal);
    } else if ((chip.kind === 'google' || chip.kind === 'task') && chip.payload) {
      // Real-calendar entries open the read-only agenda detail (#1645).
      openAgendaDetail(chip.payload as PlanningAgendaEntry);
    }
  }

  function onPlanningChipRemove(chip: CalendarDayChip, iso: string) {
    if (chip.kind === 'goal' && chip.payload) {
      unassignGoalFromDate((chip.payload as Goal).id, iso);
    }
  }
</script>

<div class="pln-toolbar">
  <button
    class={['pln-pool-toggle', { active: poolOpen }]}
    onclick={() => (poolOpen = !poolOpen)}
    title={$t('goalsPage.togglePool')}
    aria-label={$t('goalsPage.togglePool')}
    aria-pressed={poolOpen}
  >
    <List size={14} />
    {$t('goalsPage.poolTitle')}
    <span class="pln-pool-count">{filteredUnassignedGoals.length}</span>
  </button>

  <div class="pln-center">
    <div class="pln-nav">
      <button
        class="pln-nav-btn"
        onclick={() => shiftPlanningPeriod(-1)}
        title={$t('goalsPage.prevPeriod')}
        aria-label={$t('goalsPage.prevPeriod')}><ChevronLeft size={15} /></button
      >
      <span class="pln-period">{planningPeriodLabel}</span>
      <button
        class="pln-nav-btn"
        onclick={() => shiftPlanningPeriod(1)}
        title={$t('goalsPage.nextPeriod')}
        aria-label={$t('goalsPage.nextPeriod')}><ChevronRight size={15} /></button
      >
      <button class="pln-today-btn" onclick={goPlanningToday}
        >{$t('goalsPage.todayBtn')}</button
      >
    </div>
  </div>

  <div class="pln-right">
    <CalendarLayerToggles layers={['planning', 'google', 'tasks', 'streaks', 'notes']} />

    <div class="pln-view-toggle" role="group" aria-label={$t('goalsPage.calendar')}>
      <button
        class={{ active: plnView === 'month' }}
        aria-pressed={plnView === 'month'}
        onclick={() => setPlanningView('month')}>{$t('goalsPage.viewMonth')}</button
      >
      <button
        class={{ active: plnView === 'week' }}
        aria-pressed={plnView === 'week'}
        onclick={() => setPlanningView('week')}>{$t('goalsPage.viewWeek')}</button
      >
    </div>

    <button
      class="pln-nav-btn"
      onclick={openPlanningInCalendar}
      title={$t('goalsPage.openInCalendar')}
      aria-label={$t('goalsPage.openInCalendar')}
    >
      <CalendarDays size={15} />
    </button>
  </div>
</div>

<div class="pln-main">
  {#if poolOpen}
    <aside class="pln-pool">
      <div class="pln-pool-head">
        <div class="pln-pool-filter" role="group" aria-label={$t('goalsPage.sortBy')}>
          <button
            class={{ active: poolFilter === 'recent' }}
            aria-pressed={poolFilter === 'recent'}
            onclick={() => (poolFilter = 'recent')}>{$t('goalsPage.poolRecent')}</button
          >
          <button
            class={{ active: poolFilter === 'active' }}
            aria-pressed={poolFilter === 'active'}
            onclick={() => (poolFilter = 'active')}>{$t('goalsPage.poolActive')}</button
          >
          <button
            class={{ active: poolFilter === 'completed' }}
            aria-pressed={poolFilter === 'completed'}
            onclick={() => (poolFilter = 'completed')}>{$t('goalsPage.poolCompleted')}</button
          >
          <button
            class={{ active: poolFilter === 'failed' }}
            aria-pressed={poolFilter === 'failed'}
            onclick={() => (poolFilter = 'failed')}>{$t('goalsPage.poolFailed')}</button
          >
        </div>
      </div>
      <div class="pln-pool-list">
        {#each filteredUnassignedGoals as goal (goal.id)}
          <div
            class="pln-pool-item"
            style="border-left: 3px solid {getGoalColor(goal)}"
            role="button"
            tabindex="0"
            draggable="true"
            ondragstart={(e) => onPoolDragStart(e, goal.id)}
            onclick={() => assignGoalToDate(goal.id, selDay)}
            onkeydown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                assignGoalToDate(goal.id, selDay);
              }
            }}
            title={$t('goalsPage.assignToDay')}
          >
            {#if goal.fail_emoji}
              <span class="pln-item-icon">
                <StreakIcon name={goal.fail_emoji} size={14} color={getGoalColor(goal)} />
              </span>
            {/if}
            <span class="pln-item-title pln-mq" {@attach fromAction(marquee)}>
              <span class="pln-mq-track">
                <span class="pln-mq-text">{goal.title}</span>
                <span class="pln-mq-text pln-mq-dup" aria-hidden="true">{goal.title}</span>
              </span>
            </span>
            {#if goal.temporality !== 'ONEOFF'}
              <span class="pln-item-temp" style="color: {getGoalColor(goal)}"
                >{temporalityLabels($t)[goal.temporality] || goal.temporality}</span
              >
            {/if}
            {#if goal.note_id}
              <button
                class="pln-pool-note"
                title={$t('goalsPage.openNote')}
                aria-label={$t('goalsPage.openNote')}
                onclick={(e) => {
                  e.stopPropagation();
                  void goto(resolve(`/notes?id=${goal.note_id}`));
                }}
              >
                <FileText size={13} />
              </button>
            {/if}
          </div>
        {:else}
          <div class="pln-pool-empty caption">{$t('goalsPage.unassignedEmpty')}</div>
        {/each}
      </div>
    </aside>
  {/if}

  <div class="pln-cal-wrap">
    <PlanningCalendar
      view={plnView}
      cursor={$planningCursor}
      {todayIso}
      selectedDay={$planningSelectedDay}
      chipsForDay={planningChipsForDay}
      badgesForDay={planningBadgesForDay}
      maxChips={CHIP_DENSITY_LIMITS[$chipDensity]}
      onSelectDay={(iso) => jumpToPlanningDay(iso)}
      onChipClick={onPlanningChipClick}
      onChipRemove={onPlanningChipRemove}
      onCellDragOver={(e) => e.preventDefault()}
      onCellDrop={onCellDrop}
    />
  </div>

  <aside class="pln-detail">
    <div class="history-detail-header">
      <div class="history-detail-date" style="text-transform:none;">
        {$t('goalsPage.assignedOn', {
          values: {
            date: new Date(selDay + 'T12:00:00').toLocaleDateString(
              undefined,
              { day: 'numeric' }
            ),
          },
        })}
      </div>
    </div>

    <div class="history-goal-list" style="width:100%">
      {#each PLAN_TEMPS as temp (temp)}
        {const normDate = $derived(getNormalizedDate(selDay, temp))}
        {const assignedIds = $derived(Array.from(new Set(assignments[normDate] || [])))}
        {const filteredGoals = $derived(assignedIds
          .map((id) => goals.find((g) => g.id === id))
          .filter((g): g is Goal => g !== undefined && Boolean(g) && g.temporality === temp))}

        {#if filteredGoals.length > 0}
          <div class="planning-section-header">
            {temp === 'DAILY'
              ? $t('goalsPage.periodDay')
              : temp === 'WEEKLY'
                ? $t('goalsPage.viewWeek')
                : temp === 'MONTHLY'
                  ? $t('goalsPage.viewMonth')
                  : temp === 'ANNUAL'
                    ? $t('goalsPage.periodYear')
                    : $t('goalsPage.temporality.ONEOFF')}
          </div>
          {#each filteredGoals as g (g.id)}
            {const status = $derived(getGoalStatusOnDate(g, selDay))}
            {const rowColor =
              $derived(status === 'FAILED'
                ? 'var(--error)'
                : status === 'COMPLETED'
                  ? 'var(--success)'
                  : getGoalColor(g))}
            <div class="pln-detail-item" style="border-left: 3px solid {rowColor}">
              <button
                class="pln-day-unassign"
                onclick={() => unassignGoalFromDate(g.id, selDay)}
                title={$t('goalsPage.remove')}
                aria-label={$t('goalsPage.remove')}><X size={12} /></button
              >
              {#if g.fail_emoji}
                <span class="pln-item-icon">
                  <StreakIcon name={g.fail_emoji} size={13} color={rowColor} />
                </span>
              {/if}
              <button
                class={['pln-day-name', { 'line-through': status === 'COMPLETED' }]}
                onclick={() => onOpenGoal(g)}
              >
                <span class="pln-mq" {@attach fromAction(marquee)}>
                  <span class="pln-mq-track">
                    <span class="pln-mq-text">{g.title}</span>
                    <span class="pln-mq-text pln-mq-dup" aria-hidden="true">{g.title}</span>
                  </span>
                </span>
              </button>
              {#if status === 'COMPLETED'}
                <span class="status-badge success">{$t('goalsPage.completed')}</span>
              {:else if status === 'FAILED'}
                <span class="status-badge error">{$t('goalsPage.failed')}</span>
              {/if}
              {#if g.max_assignment_days}
                <span class="pln-item-temp" style="color: var(--text-muted)"
                  >{$t('goalsPage.limit', {
                    values: { days: g.max_assignment_days },
                  })}</span
                >
              {/if}
            </div>
          {/each}
        {/if}
      {/each}

      {#if !PLAN_TEMPS.some( (temp) => (assignments[getNormalizedDate(selDay, temp)] || []).some((id) => goals.find((g) => g.id === id)?.temporality === temp) )}
        <div
          class="history-detail-empty"
          style="padding: 2rem; border: 1px dashed var(--border); border-radius: var(--r); margin: 1rem;"
        >
          <span
            class="history-detail-msg"
            style="font-size: 12px; text-align: center; display: block;"
            >{$t('goalsPage.noGoalsForPeriod')}</span
          >
        </div>
      {/if}

      <!-- Real-calendar agenda merged into the same list: Google
           events + joidy tasks for the selected day, right after the
           assigned goals. Icons differentiate them (Lock = real
           event, check/dot = task); clicks open a detail modal and
           events carry the same X-delete affordance as goal rows. -->
      {#if agendaLoading}
        <div class="pln-agenda-empty caption">{$t('goalsPage.agendaLoading')}</div>
      {:else}
        {#each dayAgendaItems as item (item.kind === 'event' ? `e-${item.event.google_id}` : `t-${item.task.id}`)}
          <div
            class="pln-agenda-item"
            style="border-left: 3px solid {agendaEntryColor(item)}"
          >
            {#if item.kind === 'event'}
              <button
                class="pln-day-unassign"
                onclick={() => confirmDeleteAgendaEvent(item.event)}
                title={$t('goalsPage.deleteEvent')}
                aria-label={$t('goalsPage.deleteEvent')}><X size={12} /></button
              >
            {/if}
            <button class="pln-agenda-open" onclick={() => openAgendaDetail(item)}>
              {#if item.kind === 'event'}
                <span class="pln-agenda-icon"><Lock size={11} /></span>
              {:else if item.task.done}
                <span class="pln-agenda-icon pln-agenda-done"><Check size={11} /></span>
              {:else}
                <span
                  class="pln-agenda-dot"
                  style="background: {agendaEntryColor(item)}"
                ></span>
              {/if}
              <span class="pln-agenda-time caption">{agendaEntryTime(item)}</span>
              <span class="pln-agenda-body">
                <span class="pln-agenda-label">{agendaEntryTitle(item)}</span>
                {#if item.kind === 'task' && item.task.goal_title}
                  <span class="pln-agenda-goal"
                    ><Target size={9} />{item.task.goal_title}</span
                  >
                {:else if item.kind === 'event' && item.event.location}
                  <span class="pln-agenda-sub caption">{item.event.location}</span>
                {/if}
              </span>
            </button>
          </div>
        {/each}
      {/if}
    </div>
  </aside>
</div>

{#if eventToDelete}
  <ModalDialog
    open={true}
    title={$t('goalsPage.deleteEventConfirmTitle')}
    size="sm"
    onClose={() => (eventToDelete = null)}
  >
    <p style="margin: 0 0 16px; font-size: 14px; line-height: 1.5; color: var(--text-primary);">
      {$t('goalsPage.deleteEventConfirmMessage', {
        values: { title: eventToDelete.summary || '—' },
      })}
    </p>
    {#snippet footer()}
      <button
        type="button"
        class="btn btn-ghost"
        onclick={() => (eventToDelete = null)}
      >
        {$t('goalsPage.cancel')}
      </button>
      <button
        type="button"
        class="btn btn-danger"
        onclick={handleConfirmDeleteAgendaEvent}
      >
        {$t('goalsPage.delete')}
      </button>
    {/snippet}
  </ModalDialog>
{/if}

{#if agendaDetail}
  {const detail = $derived(agendaDetail)}
  {const detailColor = $derived(detail.kind === 'event'
    ? (detail.event.color ?? 'var(--text-muted)')
    : (detail.task.color ?? AGENDA_PRIORITY_COLORS[detail.task.priority] ?? 'var(--text-muted)'))}
  <ModalDialog
    open={true}
    title={detail.kind === 'event'
      ? detail.event.summary || '—'
      : detail.task.title}
    size="md"
    footerAlign="center"
    titleAlign="center"
    onClose={() => (agendaDetail = null)}
  >
    <p class="agenda-detail-hint caption">
      <span class="agenda-detail-swatch" style="background: {detailColor}"></span
      >{$t('goalsPage.agendaReadOnly')}
    </p>
    <dl class="agenda-detail-list">
      {#if detail.kind === 'event'}
        {const ev = $derived(detail.event)}
        <div class="agenda-detail-row">
          <dt>{$t('goalsPage.fieldDate')}</dt>
          <dd>{new Date(`${eventDayKey(ev)}T12:00:00`).toLocaleDateString($locale, { weekday: 'long', day: 'numeric', month: 'long' })}</dd>
        </div>
        <div class="agenda-detail-row">
          <dt>{$t('goalsPage.fieldSchedule')}</dt>
          <dd>{eventTimeLabel(ev)}</dd>
        </div>
        {#if ev.location}
          <div class="agenda-detail-row">
            <dt>{$t('goalsPage.fieldLocation')}</dt>
            <dd>{ev.location}</dd>
          </div>
        {/if}
        {#if ev.description}
          <div class="agenda-detail-row">
            <dt>{$t('goalsPage.fieldDescription')}</dt>
            <dd class="agenda-detail-desc">{ev.description}</dd>
          </div>
        {/if}
      {:else}
        {const task = $derived(detail.task)}
        <div class="agenda-detail-row">
          <dt>{$t('goalsPage.fieldDate')}</dt>
          <dd>{task.date
            ? new Date(`${task.date}T12:00:00`).toLocaleDateString($locale, {
                weekday: 'long',
                day: 'numeric',
                month: 'long',
              })
            : '—'}</dd>
        </div>
        <div class="agenda-detail-row">
          <dt>{$t('goalsPage.fieldSchedule')}</dt>
          <dd>{taskTimeLabel(task)}</dd>
        </div>
        <div class="agenda-detail-row">
          <dt>{$t('calendar.priority')}</dt>
          <dd>{task.priority}</dd>
        </div>
        <div class="agenda-detail-row">
          <dt>{$t('goalsPage.fieldStatus')}</dt>
          <dd>{task.done ? $t('goalsPage.statusDone') : $t('goalsPage.statusPending')}</dd>
        </div>
        {#if task.recurrence !== 'NONE'}
          <div class="agenda-detail-row">
            <dt>{$t('calendar.recurrence')}</dt>
            <dd>{$t(RECURRENCE_LABEL_KEYS[task.recurrence] ?? 'calendar.recurrenceNone')}</dd>
          </div>
        {/if}
        {#if task.reminder_minutes !== null}
          <div class="agenda-detail-row">
            <dt>{$t('calendar.reminder')}</dt>
            <dd>{reminderLabel(task.reminder_minutes)}</dd>
          </div>
        {/if}
        {#if task.goal_title}
          <div class="agenda-detail-row">
            <dt>{$t('goalsPage.linkedGoal')}</dt>
            <dd>{task.goal_title}</dd>
          </div>
        {/if}
      {/if}
    </dl>
    {#snippet footer()}
      {#if detail.kind === 'event' && safeExternalUrl(detail.event.html_link)}
        <a
          class="btn btn-ghost"
          href={safeExternalUrl(detail.event.html_link)}
          target="_blank"
          rel="noopener noreferrer external">{$t('goalsPage.openInGoogle')}</a
        >
      {/if}
      {#if detail.kind === 'task' && detail.task.goal_id}
        <button
          type="button"
          class="btn btn-ghost"
          onclick={() => {
            const gid = detail.task.goal_id;
            agendaDetail = null;
            if (gid) goto(resolve('/goals/[id]', { id: String(gid) }));
          }}
        >
          {$t('goalsPage.viewGoal')}
        </button>
      {/if}
      <button
        type="button"
        class="btn btn-ghost"
        onclick={() => {
          agendaDetail = null;
          goto(resolve('/calendar'));
        }}
      >
        {$t('goalsPage.openCalendar')}
      </button>
      {#if detail.kind === 'event'}
        <button
          type="button"
          class="btn btn-primary"
          onclick={() => {
            const ev = detail.event;
            agendaDetail = null;
            goalFromEventSeed = {
              title: ev.summary || '—',
              description: ev.description,
              location: ev.location,
              color: ev.color,
              day: eventDayKey(ev),
              eventId: ev.google_id,
            };
          }}
        >
          <Target size={14} /> {$t('goalFromEvent.action')}
        </button>
      {/if}
    {/snippet}
  </ModalDialog>
{/if}

{#if goalFromEventSeed}
  <GoalFromEventModal
    event={goalFromEventSeed}
    onClose={() => (goalFromEventSeed = null)}
    onCreated={(goal) => {
      onGoalCreated(goal);
      // The modal wrote the assignment (with its goal_event_ids link)
      // directly — force a refetch so the shared cache picks it up.
      void refreshAssignmentsForDate(goalFromEventSeed?.day ?? '');
      void loadRangeAgenda();
    }}
  />
{/if}

<style>
  /* ── Planning v2 — toolbar + calendar/week board + detail + pool ── */
  .pln-toolbar {
    display: flex;
    align-items: center;
    gap: var(--s3);
    flex-wrap: wrap;
    flex-shrink: 0;
  }
  .pln-pool-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: calc(290px - var(--s3) * 2);
    margin-left: var(--s3);
    height: 28px;
    box-sizing: border-box;
    gap: 6px;
    padding: 0 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-muted);
    font-size: 11px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    cursor: pointer;
    transition:
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .pln-pool-toggle:hover {
    color: var(--text-primary);
  }
  .pln-pool-toggle.active {
    color: var(--text-primary);
    border-color: color-mix(in srgb, var(--link) 45%, var(--border));
  }
  .pln-pool-count {
    padding: 0 6px;
    border-radius: 999px;
    background: color-mix(in srgb, var(--link) 15%, transparent);
    color: var(--link);
    font-size: 10px;
  }

  .pln-nav {
    display: flex;
    align-items: center;
    gap: 4px;
    height: 28px;
  }
  .pln-nav-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    flex: 0 0 28px;
    width: 28px;
    height: 28px;
    padding: 0;
    box-sizing: border-box;
    position: relative;
    border-radius: var(--r);
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      border-color var(--t-fast);
  }
  /* 40px tap target (#2288): transparent overlay grows the hit area
     without growing the 28px visual. */
  .pln-nav-btn::before {
    content: '';
    position: absolute;
    inset: -6px;
  }
  .pln-nav-btn:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
  }
  .pln-period {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    height: 28px;
    min-width: 170px;
    text-align: center;
    font-size: 13px;
    font-weight: 600;
    font-family: var(--font-mono);
    line-height: 1;
    color: var(--text-primary);
    white-space: nowrap;
  }
  .pln-today-btn {
    display: inline-flex;
    align-items: center;
    height: 28px;
    box-sizing: border-box;
    margin-left: 6px;
    padding: 0 10px;
    font-size: 11px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .pln-today-btn:hover {
    color: var(--xp);
    border-color: color-mix(in srgb, var(--xp) 45%, var(--border));
  }
  .pln-center {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .pln-right {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: var(--s3);
    flex-wrap: wrap;
  }

  .pln-view-toggle {
    display: flex;
    align-items: center;
    height: 28px;
    box-sizing: border-box;
    flex-shrink: 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
  }
  .pln-view-toggle button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    box-sizing: border-box;
    min-width: 64px;
    padding: 0 14px;
    font-size: 11px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    white-space: nowrap;
    background: var(--surface);
    color: var(--text-muted);
    border: none;
    cursor: pointer;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .pln-view-toggle button + button {
    border-left: 1px solid var(--border);
  }
  .pln-view-toggle button.active {
    color: var(--xp);
    background: color-mix(in srgb, var(--xp) 10%, transparent);
  }

  .pln-main {
    flex: 1;
    min-height: 0;
    display: flex;
    gap: var(--s3);
    align-items: stretch;
  }

  /* Goal pool (unassigned, draggable) */
  .pln-pool {
    width: 290px;
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    min-height: 0;
    overflow: hidden;
  }
  .pln-pool-head {
    padding: var(--s2);
    border-bottom: 1px solid var(--border-light);
    display: flex;
  }
  .pln-pool-filter {
    display: flex;
    flex: 1;
    min-width: 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
  }
  .pln-pool-filter button {
    flex: 8;
    min-width: 0;
    padding: 5px 2px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-size: 10.5px;
    font-family: inherit;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    transition: all var(--t-fast);
  }
  .pln-pool-filter button + button {
    border-left: 1px solid var(--border);
  }
  .pln-pool-filter button:nth-child(1) {
    flex-grow: 9;
  }
  .pln-pool-filter button:nth-child(2) {
    flex-grow: 8;
  }
  .pln-pool-filter button:nth-child(3) {
    flex-grow: 10;
  }
  .pln-pool-filter button:hover {
    color: var(--text-secondary);
  }
  .pln-pool-filter button.active {
    color: var(--xp);
    background: color-mix(in srgb, var(--xp) 12%, transparent);
    font-weight: 600;
  }
  .pln-pool-list {
    flex: 1;
    overflow-y: auto;
    padding: var(--s2) var(--s3) var(--s3);
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-height: 0;
  }
  .pln-pool-item {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    text-align: left;
    padding: 11px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-primary);
    font-size: 13px;
    cursor: grab;
    transition:
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .pln-pool-item:hover {
    background: var(--surface-hover);
    border-color: var(--text-muted);
  }
  .pln-pool-item:active {
    cursor: grabbing;
  }
  .pln-item-icon {
    display: flex;
    flex-shrink: 0;
  }
  .pln-item-title {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 600;
  }
  .pln-item-temp {
    font-size: 9px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    white-space: nowrap;
    opacity: 0.85;
  }
  .pln-pool-note {
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    flex-shrink: 0;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .pln-pool-note:hover {
    color: var(--link);
    background: color-mix(in srgb, var(--link) 12%, transparent);
  }

  /* Infinite horizontal auto-scroll for overflowing goal titles. The track
     holds two copies; translating -50% loops seamlessly because the copy's
     trailing padding is the loop gap. Activated only when the text overflows
     (marquee action toggles the class). The action drives the loop via the
     Web Animations API so each cycle dwells --mq-dwell (default 1s) with the
     title start in view; the pln-marquee CSS animation below is a scroll-only
     fallback for engines without WAAPI. */
  .pln-mq {
    display: block;
    flex: 1;
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
  }
  .pln-mq:global(.marquee-on) {
    mask-image: linear-gradient(
      90deg,
      transparent,
      #000 10px,
      #000 calc(100% - 10px),
      transparent
    );
    -webkit-mask-image: linear-gradient(
      90deg,
      transparent,
      #000 10px,
      #000 calc(100% - 10px),
      transparent
    );
  }
  .pln-mq-track {
    display: inline-flex;
    white-space: nowrap;
    will-change: transform;
  }
  .pln-mq-text {
    padding-right: 28px;
  }
  .pln-mq-dup {
    display: none;
  }
  .pln-mq:global(.marquee-on) .pln-mq-dup {
    display: inline;
  }
  .pln-mq:global(.marquee-on) .pln-mq-track {
    animation: pln-marquee linear infinite;
  }
  @keyframes pln-marquee {
    from {
      transform: translateX(0);
    }
    to {
      transform: translateX(-50%);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .pln-mq:global(.marquee-on) .pln-mq-track {
      animation: none;
    }
  }
  .pln-pool-empty {
    text-align: center;
    padding: 12px 4px;
  }

  /* Month calendar */
  .pln-cal-wrap {
    flex: 1;
    min-width: 0;
    display: flex;
    min-height: 0;
  }
  /* Detail panel (selected day, grouped by temporality) */
  .pln-detail {
    width: 370px;
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
    min-height: 0;
  }
  .pln-detail .history-goal-list {
    flex: 1;
    overflow-y: auto;
    padding: var(--s3);
    min-height: 0;
  }
  .pln-detail-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 12px;
    margin-bottom: 6px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    font-size: 13px;
  }
  .pln-day-name.line-through {
    text-decoration: line-through;
    color: var(--text-muted);
  }
  .pln-detail-item .status-badge {
    margin-left: 0;
    flex-shrink: 0;
  }

  /* Real-calendar agenda merged into the day list: Google events + joidy
     tasks. The row is a container — the inner .pln-agenda-open button opens
     the detail modal, events also carry a .pln-day-unassign delete X. */
  .pln-agenda-item {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 8px 12px;
    margin-bottom: 6px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-primary);
    font-size: 13px;
  }
  .pln-agenda-item:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }
  .pln-agenda-open {
    display: flex;
    align-items: center;
    gap: 8px;
    flex: 1;
    min-width: 0;
    padding: 0;
    border: none;
    background: transparent;
    color: var(--text-primary);
    font-size: 13px;
    text-align: left;
    cursor: pointer;
  }
  .pln-agenda-icon {
    flex-shrink: 0;
    color: var(--text-muted);
  }
  .pln-agenda-done {
    color: var(--success);
  }
  .pln-agenda-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
  }
  .pln-agenda-time {
    flex-shrink: 0;
    min-width: 44px;
    color: var(--text-muted);
  }
  .pln-agenda-body {
    display: flex;
    flex-direction: column;
    min-width: 0;
    flex: 1;
  }
  .pln-agenda-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .pln-agenda-goal {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    color: var(--link);
    font-size: 11px;
  }
  .pln-agenda-sub {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text-muted);
  }
  .pln-agenda-empty {
    padding: 8px 12px;
    color: var(--text-muted);
  }
  .agenda-detail-hint {
    margin: 0 0 12px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    text-align: center;
  }
  .agenda-detail-swatch {
    width: 10px;
    height: 10px;
    border-radius: 3px;
    flex-shrink: 0;
    border: 1px solid var(--border);
  }
  .agenda-detail-list {
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .agenda-detail-row {
    display: flex;
    justify-content: center;
    gap: 12px;
    font-size: 13px;
  }
  .agenda-detail-row dt {
    color: var(--text-muted);
    min-width: 90px;
    flex-shrink: 0;
  }
  .agenda-detail-row dd {
    margin: 0;
    color: var(--text-primary);
  }
  .agenda-detail-desc {
    white-space: pre-wrap;
    word-break: break-word;
  }

  /* Goal rows inside the detail panel */
  .pln-day-unassign {
    display: flex;
    padding: 2px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    flex-shrink: 0;
  }
  .pln-day-unassign:hover {
    color: var(--error);
  }
  .pln-day-name {
    flex: 1;
    min-width: 0;
    background: none;
    border: none;
    color: var(--text-primary);
    font-size: 12px;
    font-weight: 600;
    text-align: left;
    cursor: pointer;
    padding: 0;
    display: flex;
    min-width: 0;
  }
  .pln-day-name:hover {
    color: var(--link);
  }

  @media (max-width: 1100px) {
    .pln-detail {
      width: 320px;
    }
    .pln-right {
      width: 320px;
    }
    .pln-pool {
      width: 250px;
    }
    .pln-pool-toggle {
      width: 250px;
    }
  }

  @media (max-width: 900px) {
    .pln-main {
      flex-direction: column;
      overflow-y: auto;
    }
    .pln-pool,
    .pln-detail {
      width: 100%;
      flex-shrink: 0;
    }
    .pln-cal-wrap {
      min-height: 380px;
    }
  }

  /* Left/Right columns sizing and scroll behaviour */
  .planning-section-header {
    font-size: 10px;
    text-transform: uppercase;
    color: var(--text-muted);
    letter-spacing: 0.1em;
    padding: 16px 16px 8px;
    border-bottom: 1px solid var(--border-light);
    margin-bottom: 8px;
    background: color-mix(in srgb, var(--text-primary) 2%, transparent);
  }

  .status-badge {
    font-size: 9px;
    padding: 1px 6px;
    border-radius: 4px;
    text-transform: uppercase;
    font-weight: 600;
    margin-left: 8px;
  }
  .status-badge.success {
    background: color-mix(in srgb, var(--success) 10%, transparent);
    color: var(--success);
    border: 1px solid color-mix(in srgb, var(--success) 20%, transparent);
  }
  .status-badge.error {
    background: color-mix(in srgb, var(--error) 10%, transparent);
    color: var(--error);
    border: 1px solid color-mix(in srgb, var(--error) 20%, transparent);
  }

  .history-detail-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s3);
    flex: 1;
    height: 100%;
    padding: var(--s5);
    text-align: center;
  }

  .history-detail-msg {
    font-size: 12px;
    color: var(--text-muted);
    line-height: 1.6;
    max-width: 220px;
  }

  .history-detail-header {
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--s3) 0;
    border-bottom: 1px solid var(--border);
    margin-bottom: var(--s3);
  }

  .history-detail-date {
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
    text-align: center;
  }

  .history-goal-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
</style>
