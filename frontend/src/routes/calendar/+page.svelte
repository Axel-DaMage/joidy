<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import { page } from '$app/state';
  import { afterNavigate, goto, replaceState } from '$app/navigation';
  import { resolve } from '$app/paths';
  import type { PlanSuggestion } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { loadPref, savePref } from '$lib/utils/persistedState';
  import { locale } from '$lib/stores/locale';
  import { localDayKey, parseLocalDate } from '$lib/utils/date';
  import { showNotification } from '$lib/stores/notifications';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import { ritualCalendarLock } from '$lib/stores/ritualScheduleLock';
  import { requestNotificationPermission } from '$lib/utils/taskReminders';
  import {
    buildItemsByDay,
    loadCalendarPrefs,
    metricsByDay as indexMetrics,
    saveCalendarPrefs,
    type CalendarView,
  } from '$lib/components/calendar/types';
  import { createCalendarData } from '$lib/components/calendar/calendarData.svelte';
  import { createCalendarRanges, AGENDA_DAYS } from '$lib/components/calendar/calendarRanges.svelte';
  import { createEventEditor } from '$lib/components/calendar/eventEditorController.svelte';
  import { createCalendarDnd } from '$lib/components/calendar/calendarDnd.svelte';
  import { createPlanSuggestions } from '$lib/components/calendar/planSuggestions.svelte';
  import { createRitualSchedule } from '$lib/components/calendar/ritualSchedule.svelte';
  import MonthGrid from '$lib/components/calendar/MonthGrid.svelte';
  import TimeGrid from '$lib/components/calendar/TimeGrid.svelte';
  import AgendaList from '$lib/components/calendar/AgendaList.svelte';
  import YearGrid from '$lib/components/calendar/YearGrid.svelte';
  import CalendarToolbar from '$lib/components/calendar/CalendarToolbar.svelte';
  import PlannerRail from '$lib/components/calendar/PlannerRail.svelte';
  import LockedGoalsRail from '$lib/components/calendar/LockedGoalsRail.svelte';
  import DayDetailPanel, {
    type QuickAddPayload,
  } from '$lib/components/calendar/DayDetailPanel.svelte';
  import EventEditor from '$lib/components/calendar/EventEditor.svelte';
  import { CalendarDays, CalendarRange, CalendarClock, ListTodo, Calendar, RefreshCw, Settings } from '$lib/icons';
  import EmptyState from '$lib/components/EmptyState.svelte';
  import GoalFromEventModal, { type GoalEventSeed } from '$lib/components/GoalFromEventModal.svelte';
  import { t } from 'svelte-i18n';

  /**
   * Locked scheduling mode for the Startup takeover (#1812): the SAME view,
   * pinned to today's day column — navigation chrome, view tabs, search,
   * layer toggles, AI planning and free-form task creation are hidden, and
   * the left rail offers only the goals chosen in the previous step for
   * placement. Route components cannot declare props, so the lock contract
   * arrives via `ritualCalendarLock` (set by the takeover's Schedule step
   * before embedding this view). Blocks created here are normal
   * `calendar_tasks`, so Google write-back still works when connected.
   */
  const lockState = $derived($ritualCalendarLock);
  const locked = $derived(lockState !== null);
  const lockedGoals = $derived(lockState?.goals ?? []);
  const lockedPrimaryId = $derived(lockState?.primaryId ?? null);
  const lockedTemplates = $derived(lockState?.templates ?? []);
  const templateNoteIds = $derived(lockState?.templateNoteIds ?? {});

  // ── Persisted view preferences (#1658) ─────────────────────────────────────
  const prefs = loadCalendarPrefs();

  // svelte-ignore state_referenced_locally
  // `locked` is fixed for the mount — the takeover never toggles it mid-life.
  let currentView = $state<CalendarView>(locked ? 'day' : prefs.view);
  let heatmap = $state(prefs.heatmap);
  let showMetrics = $state(prefs.showMetrics);
  let trayCollapsed = $state(prefs.trayCollapsed);
  let hiddenCalendarIds = $state<Set<string>>(new Set(prefs.hiddenCalendarIds));
  let showJoidyTasks = $state(true);
  let searchQuery = $state('');

  const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

  function currentDayKey(): string {
    return localDayKey(new Date());
  }

  // Single navigation anchor: every view derives its range from this day.
  // Persisted across sessions as `joidy.calendar.cursor` (#1673).
  // svelte-ignore state_referenced_locally
  let anchorKey = $state(
    locked
      ? currentDayKey()
      : (loadPref<string | null>('calendar', 'cursor', null, {
            isValid: (v) => v === null || (typeof v === 'string' && ISO_DAY.test(v)),
          }) ??
          currentDayKey())
  );
  // svelte-ignore state_referenced_locally
  let selectedDay = $state<string | null>(
    locked
      ? currentDayKey()
      : loadPref<string | null>('calendar', 'selectedDay', null, {
          isValid: (v) => v === null || (typeof v === 'string' && ISO_DAY.test(v)),
        })
  );

  let todayKey = $state(currentDayKey());

  // Re-derive "today" after a midnight rollover (#1306). A selection pinned
  // to the old "today" follows the new day; explicit picks are left alone.
  function syncToday(): boolean {
    const next = currentDayKey();
    if (next === todayKey) return false;
    const prev = todayKey;
    todayKey = next;
    if (selectedDay === prev) selectedDay = next;
    // Locked mode stays pinned to the (new) day across a midnight rollover.
    if (locked) anchorKey = next;
    return true;
  }

  // ── Data + controllers (see lib/components/calendar/*.svelte.ts) ──────────
  const data = createCalendarData({
    getRange: () => ranges.fetchRange,
    beforeRefresh: syncToday,
  });

  const dtFormatter = new Intl.DateTimeFormat(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  });

  // Per-calendar colors for Google chips (GoogleCalendarListItem.backgroundColor).
  const calendarColors = $derived(
    new Map(
      data.googleCalendars
        .filter((c) => c.backgroundColor)
        .map((c) => [c.id, c.backgroundColor as string])
    )
  );

  const itemsByDay = $derived(
    buildItemsByDay(data.events, showJoidyTasks ? data.tasks : [], {
      hiddenCalendarIds,
      calendarColors,
      dtFormatter,
      query: searchQuery,
    })
  );

  const ranges = createCalendarRanges({
    getView: () => currentView,
    getAnchorKey: () => anchorKey,
    getItemsByDay: () => itemsByDay,
  });

  const editor = createEventEditor({
    data,
    getDefaultDate: () => selectedDay ?? todayKey,
    // Ritual blocks land on the day the user sees selected, not on the
    // persisted navigation cursor.
    getAnchorKey: () => (locked ? (selectedDay ?? todayKey) : anchorKey),
  });
  const dnd = createCalendarDnd({
    data,
    onLockedGoalDrop: (goal) => editor.openForGoal(goal),
  });
  const plan = createPlanSuggestions({
    data,
    getBounds: () => ({
      start: ranges.gridCells[0].key,
      end: ranges.gridCells[ranges.gridCells.length - 1].key,
    }),
  });
  const ritual = createRitualSchedule({
    data,
    getLock: () => lockState,
    getAnchorKey: () => anchorKey,
  });

  const metricsMap = $derived(indexMetrics(data.dayMetrics));
  const selectedDayItems = $derived(
    selectedDay ? (itemsByDay.get(selectedDay) ?? []) : []
  );

  // Google event → quick goal creation (#goal-from-event)
  let goalFromEventSeed = $state<GoalEventSeed | null>(null);

  // Unscheduled queue ("sin planificar", #1234): tasks with no date.
  const unscheduledTasks = $derived(
    data.tasks
      .filter((t) => t.date === null)
      .sort((a, b) => a.created_at.localeCompare(b.created_at))
  );

  function persistPrefs(): void {
    saveCalendarPrefs({
      view: currentView,
      heatmap,
      showMetrics,
      hiddenCalendarIds: [...hiddenCalendarIds],
      trayCollapsed,
    });
  }

  function setView(view: CalendarView): void {
    if (locked) return; // locked mode is pinned to the day view (#1812)
    currentView = view;
    persistPrefs();
  }

  // Page tabs live in the global app header (cleared on unmount). In locked
  // ritual mode (#1812) there is no view switching — no tabs are published.
  $effect(() => {
    if (locked) return;
    appHeaderTabs.set({
      label: $t('calendar.viewsLabel'),
      activeId: currentView,
      onSelect: (id) => {
        if (id === 'month' || id === 'week' || id === 'day' || id === 'agenda' || id === 'year') {
          setView(id);
        }
      },
      tabs: [
        { id: 'month', label: $t('calendar.views.month'), icon: CalendarDays },
        { id: 'week', label: $t('calendar.views.week'), icon: CalendarRange },
        { id: 'day', label: $t('calendar.views.day'), icon: CalendarClock },
        { id: 'agenda', label: $t('calendar.views.agenda'), icon: ListTodo },
        { id: 'year', label: $t('calendar.views.year'), icon: Calendar },
      ],
    });
  });
  onDestroy(() => appHeaderTabs.set(null));

  // Persist the navigation anchor + selected day across sessions (#1673);
  // view/heatmap/metrics/tray prefs persist via persistPrefs() (#1658).
  // Locked mode never writes these — the ritual's forced "today" anchor must
  // not clobber the user's real calendar position.
  $effect(() => {
    if (!locked) savePref('calendar', 'cursor', anchorKey);
  });
  $effect(() => {
    if (!locked) savePref('calendar', 'selectedDay', selectedDay);
  });

  // Locked mode: the day-detail panel always mirrors the visible column, so
  // navigating days also moves the scheduling context (defaults to today).
  $effect(() => {
    if (locked) selectedDay = anchorKey;
  });

  // ── Labels ─────────────────────────────────────────────────────────────────
  const weekLabel = $derived.by(() => {
    const first = parseLocalDate(ranges.weekKeys[0]);
    const last = parseLocalDate(ranges.weekKeys[6]);
    const opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short' };
    return `${first.toLocaleDateString($locale, opts)} – ${last.toLocaleDateString($locale, { ...opts, year: 'numeric' })}`;
  });

  const rangeLabel = $derived.by(() => {
    switch (currentView) {
      case 'month':
        return `${$t(`calendar.months.${ranges.viewMonth}`)} ${ranges.viewYear}`;
      case 'week':
        return weekLabel;
      case 'day':
        return ranges.anchorDate.toLocaleDateString($locale, {
          weekday: 'long',
          day: 'numeric',
          month: 'long',
          year: 'numeric',
        });
      case 'agenda':
        return `${$t('calendar.views.agenda')} · ${AGENDA_DAYS} ${$t('calendar.agendaDays')}`;
      case 'year':
        return String(ranges.viewYear);
    }
  });

  // ── Navigation ─────────────────────────────────────────────────────────────
  function shiftAnchor(days: number, months: number, years: number): void {
    const d = parseLocalDate(anchorKey);
    const next = new Date(d.getFullYear(), d.getMonth() + months, d.getDate() + days);
    anchorKey = localDayKey(new Date(next.getFullYear() + years, next.getMonth(), next.getDate()));
  }

  function prevRange(): void {
    if (currentView === 'week') shiftAnchor(-7, 0, 0);
    else if (currentView === 'day') shiftAnchor(-1, 0, 0);
    else if (currentView === 'agenda') shiftAnchor(-AGENDA_DAYS, 0, 0);
    else if (currentView === 'year') shiftAnchor(0, 0, -1);
    else shiftAnchor(0, -1, 0);
    void data.refresh();
  }

  function nextRange(): void {
    if (currentView === 'week') shiftAnchor(7, 0, 0);
    else if (currentView === 'day') shiftAnchor(1, 0, 0);
    else if (currentView === 'agenda') shiftAnchor(AGENDA_DAYS, 0, 0);
    else if (currentView === 'year') shiftAnchor(0, 0, 1);
    else shiftAnchor(0, 1, 0);
    void data.refresh();
  }

  function goToday(): void {
    anchorKey = currentDayKey();
    todayKey = anchorKey;
    selectedDay = anchorKey;
    void data.refresh();
  }

  function selectDay(key: string): void {
    selectedDay = selectedDay === key ? null : key;
    // Selecting a day in month view also re-anchors, so day/week views
    // stay in sync.
    anchorKey = key;
  }

  function jumpToMonth(month: number, dayKey?: string): void {
    const d = dayKey ? parseLocalDate(dayKey) : new Date(ranges.viewYear, month, 1);
    anchorKey = localDayKey(new Date(d.getFullYear(), month, d.getDate()));
    setView('month');
  }

  // ── Calendar visibility filters (#1658) ─────────────────────────────────────
  function toggleCalendar(id: string): void {
    const next = new SvelteSet(hiddenCalendarIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    hiddenCalendarIds = next;
    persistPrefs();
  }

  function toggleHeatmap(): void {
    heatmap = !heatmap;
    persistPrefs();
  }

  function toggleMetrics(): void {
    showMetrics = !showMetrics;
    persistPrefs();
  }

  function toggleTray(): void {
    trayCollapsed = !trayCollapsed;
    persistPrefs();
  }

  // ── Quick-add handlers (forms live in DayDetailPanel / PlannerRail) ────────
  async function quickAddTask(payload: QuickAddPayload): Promise<boolean> {
    if (!selectedDay) return false;
    try {
      await data.createTask({
        title: payload.title,
        date: selectedDay,
        start_time: payload.time ? `${payload.time}:00` : null,
        priority: payload.priority,
        recurrence: payload.recurrence,
        reminder_minutes: payload.reminder,
      });
      if (payload.reminder !== null) void requestNotificationPermission();
      return true;
    } catch (e) {
      logger.error(e);
      showNotification($t('calendar.taskAddError'), 'error');
      return false;
    }
  }

  async function addUnscheduled(title: string): Promise<boolean> {
    try {
      await data.createTask({ title, date: null });
      return true;
    } catch (e) {
      logger.error(e);
      showNotification($t('calendar.taskAddError'), 'error');
      return false;
    }
  }

  // Locked rail: template-note pick per goal (#1812) — persisted on the lock
  // contract so the takeover's notes can reference the chosen templates.
  function onTemplateChange(goalId: number, rawValue: string): void {
    ritualCalendarLock.update((s) =>
      s
        ? {
            ...s,
            templateNoteIds: {
              ...s.templateNoteIds,
              [goalId]: rawValue === '' ? 0 : Number(rawValue),
            },
          }
        : s
    );
  }

  function openSettings(): void {
    window.dispatchEvent(new CustomEvent('joidy:open-settings'));
  }

  // ── Keyboard shortcuts (#1658) ─────────────────────────────────────────────
  function onGlobalKeydown(e: KeyboardEvent): void {
    if (locked) return; // the takeover owns keyboard flow (#1812)
    const el = e.target as HTMLElement | null;
    if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)) return;
    if (editor.open) return;
    if (e.key === 't' || e.key === 'T') goToday();
    else if (e.key === 'n' || e.key === 'N') editor.openCreate();
    else if (e.key === 'ArrowLeft') prevRange();
    else if (e.key === 'ArrowRight') nextRange();
    else if (e.key === '1') setView('month');
    else if (e.key === '2') setView('week');
    else if (e.key === '3') setView('day');
    else if (e.key === '4') setView('agenda');
    else if (e.key === '5') setView('year');
  }

  // Quick-nav to Goals → Planificación on the selected day (#1668). The date
  // is carried in the query param; the goals page consumes it on mount.
  function openInPlanning(): void {
    void goto(resolve(`/goals?tab=planning&date=${selectedDay ?? todayKey}`));
  }

  // Deep-link support: /calendar?date=YYYY-MM-DD (from Goals → Planificación,
  // #1668). The param is consumed once per navigation so manual navigation
  // isn't overridden. Every view derives its range from `anchorKey`, so
  // anchoring on the day is enough to bring it on screen.
  //
  // Kit 3 pitfall behind a Firefox crash loop: a shallow `replaceState`
  // updates `page.state`/`page.shallow` but NOT `page.url`. The old `$effect`
  // read `page.url` and passed `page.state` to replaceState — every call
  // mutated `page.state` (always a fresh object), re-invalidating the effect
  // while `page.url` still showed `?date=`: a self-triggering loop of
  // focusDay → refresh → replaceState until Firefox's History API rate limit
  // threw `SecurityError: The operation is insecure` as unhandled rejections.
  // Consumed imperatively instead: `afterNavigate` covers in-app navigations
  // (Kit skips navigation callbacks for `replaceState`/`pushState` callers,
  // so our own cleanup can't re-trigger it) and `onMount` covers the initial
  // 'enter' navigation, which Kit 3 never dispatches to afterNavigate — the
  // same caveat documented in routes/notes/+page.svelte.
  function focusDay(key: string): void {
    anchorKey = key;
    selectedDay = key;
    void data.refresh();
  }

  // Dedupes the two entry points: on SPA arrival both onMount and
  // afterNavigate observe the same target URL (`page.url` keeps `?date=`
  // because shallow replaceState never rewrites it). A deep-link to a
  // different day has a new href and is still consumed; re-linking the same
  // day is a no-op since that day is already focused.
  let lastDeepLinkHref: string | null = null;

  function consumeDateParam(
    url: Pick<URL, 'href'> & { searchParams: Pick<URLSearchParams, 'get'> }
  ): void {
    if (locked) return; // embedded in the takeover — owns no URL state (#1812)
    const dateParam = url.searchParams.get('date');
    if (!dateParam || !ISO_DAY.test(dateParam) || url.href === lastDeepLinkHref) return;
    lastDeepLinkHref = url.href;
    focusDay(dateParam);
    const clean = new URL(url.href);
    clean.searchParams.delete('date');
    // eslint-disable-next-line svelte/no-navigation-without-resolve -- url.pathname already includes the base path; resolve() would prepend it twice
    void replaceState(`${clean.pathname}${clean.search}${clean.hash}`, page.state).catch((e) =>
      logger.error(e)
    );
  }

  afterNavigate((nav) => {
    if (nav.to?.url) consumeDateParam(nav.to.url);
  });

  onMount(() => {
    // Kit 3: the initial 'enter' navigation never reaches afterNavigate —
    // consume a direct-load deep-link here (same caveat as routes/notes).
    consumeDateParam(page.url);
    void (async () => {
      await data.refresh();
      await data.loadAuxiliary();
      await data.maybeAutoSync();
    })();
    // The 30s reminder poll doubles as the midnight-rollover check: when the
    // day changed, ranges shift so events/tasks must be refetched (#1306). It
    // also drives autonomous Google sync — maybeAutoSync() self-throttles to
    // AUTO_SYNC_STALE_MS, so calling it on every tick is cheap.
    const timer = setInterval(() => {
      if (syncToday()) void data.refresh();
      data.checkTaskReminders();
      void data.maybeAutoSync();
    }, 30_000);
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      if (syncToday()) void data.refresh();
      void data.maybeAutoSync();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('keydown', onGlobalKeydown);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('keydown', onGlobalKeydown);
    };
  });

  // Props shared by every day-grid view (month / week / day).
  const gridProps = $derived({
    itemsByDay,
    metricsByDay: metricsMap,
    planByDay: plan.byDay,
    todayKey,
    selectedDay,
    dropTargetKey: dnd.targetKey,
    draggedTaskId: dnd.task?.id ?? null,
    showMetrics,
    onSelectDay: selectDay,
    onOpenItem: editor.openItem,
    onTaskDragStart: dnd.chipDragStart,
    onTaskDragEnd: dnd.chipDragEnd,
    onCellDragOver: dnd.cellDragOver,
    onCellDragLeave: dnd.cellDragLeave,
    onCellDrop: dnd.cellDrop,
    onAcceptSuggestion: (s: PlanSuggestion) => void plan.accept(s),
    taskTitle: plan.taskTitle,
  });
</script>

<svelte:head>
  <title>{$t('calendar.pageTitle')}</title>
</svelte:head>

<div class="calendar-page">
  {#if data.loading}
    <div class="loading-state caption">{$t('calendar.loading')}</div>
  {:else if data.loadError}
    <div class="empty-wrap">
      <EmptyState
        title={$t('calendar.loadError')}
        message={$t('calendar.loadErrorHint')}
        actionLabel={$t('common.retry')}
        onAction={() => {
          data.loading = true;
          void data.refresh();
        }}
      >
        {#snippet icon()}<RefreshCw size={44} />{/snippet}
      </EmptyState>
    </div>
  {:else if !locked && data.status && !data.status.connected && data.googleCalendars.length === 0 && data.events.length === 0 && data.tasks.length === 0}
    <div class="empty-wrap">
      <EmptyState
        title={$t('calendar.notConnected')}
        message={$t('calendar.notConnectedHint')}
        actionLabel={$t('calendar.goToSettings')}
        onAction={openSettings}
      >
        {#snippet icon()}<Settings size={44} />{/snippet}
      </EmptyState>
    </div>
  {:else}
    <div class="planner-body">
      <!-- Left rail: calendar filters + unscheduled tray (normal mode), or
           the ritual's chosen-goal placement list (locked mode, #1812). -->
      <aside class="planner-rail" class:locked-rail={locked}>
        {#if locked}
          <LockedGoalsRail
            goals={lockedGoals}
            primaryId={lockedPrimaryId}
            templates={lockedTemplates}
            {templateNoteIds}
            tasks={data.tasks}
            {todayKey}
            onDragStart={dnd.lockedGoalDragStart}
            onDragEnd={dnd.lockedGoalDragEnd}
            onOpenEditor={(goal) => editor.openForGoal(goal)}
            onScheduleAllDay={(goal) => void ritual.scheduleAllDay(goal)}
            onRemoveTask={(task) => void data.removeTask(task)}
            {onTemplateChange}
          />
        {:else}
          <PlannerRail
            googleCalendars={data.googleCalendars}
            {hiddenCalendarIds}
            bind:showJoidyTasks
            {trayCollapsed}
            {unscheduledTasks}
            draggedTaskId={dnd.task?.id ?? null}
            dragActive={dnd.task !== null}
            onToggleCalendar={toggleCalendar}
            onToggleTray={toggleTray}
            onToggleDone={(task) => void data.toggleDone(task)}
            onOpenItem={editor.openItem}
            onRemoveTask={(task) => void data.removeTask(task)}
            onAddTask={addUnscheduled}
            onTaskDragStart={dnd.chipDragStart}
            onTaskDragEnd={dnd.chipDragEnd}
            onDropTask={dnd.trayDrop}
          />
        {/if}
      </aside>

      <!-- Main view card -->
      <div class="calendar-card">
        <CalendarToolbar
          {locked}
          {rangeLabel}
          {heatmap}
          {showMetrics}
          planLoading={plan.loading}
          bind:searchQuery
          onPrev={prevRange}
          onNext={nextRange}
          onToday={goToday}
          onToggleHeatmap={toggleHeatmap}
          onToggleMetrics={toggleMetrics}
          onSuggestPlan={() => void plan.suggest()}
          onOpenInPlanning={openInPlanning}
          onNewEvent={() => editor.openCreate()}
        />

        {#if currentView === 'month'}
          <MonthGrid cells={ranges.gridCells} {heatmap} {...gridProps} />
        {:else if currentView === 'week'}
          <TimeGrid
            columns={ranges.weekKeys.map((key) => ({
              key,
              label: `${$t(`calendar.weekDays.${(parseLocalDate(key).getDay() + 6) % 7}`)} ${parseLocalDate(key).getDate()}`,
            }))}
            {...gridProps}
          />
        {:else if currentView === 'day'}
          <TimeGrid
            columns={[{ key: anchorKey, label: rangeLabel }]}
            showHeader={false}
            {...gridProps}
          />
        {:else if currentView === 'agenda'}
          <AgendaList
            days={ranges.agendaDays}
            metricsByDay={metricsMap}
            planByDay={plan.byDay}
            {todayKey}
            {selectedDay}
            {showMetrics}
            onSelectDay={selectDay}
            onOpenItem={editor.openItem}
            onAcceptSuggestion={(s) => void plan.accept(s)}
            taskTitle={plan.taskTitle}
          />
        {:else if currentView === 'year'}
          <YearGrid
            year={ranges.viewYear}
            {todayKey}
            {selectedDay}
            metricsByDay={metricsMap}
            onSelectDay={(key) => {
              selectedDay = key;
              jumpToMonth(parseLocalDate(key).getMonth(), key);
            }}
            onJumpToMonth={jumpToMonth}
          />
        {/if}
      </div>

      <!-- Day detail panel -->
      <DayDetailPanel
        {locked}
        view={currentView}
        {selectedDay}
        items={selectedDayItems}
        planCount={plan.suggestions.length}
        planApplying={plan.applying}
        onAcceptAll={() => void plan.acceptAll()}
        onDismissPlan={plan.dismiss}
        onOpenItem={editor.openItem}
        onToggleDone={(task) => void data.toggleDone(task)}
        onCyclePriority={data.cyclePriority}
        onRemoveTask={(task) => void data.removeTask(task)}
        onRemoveGoogleEvent={(event) => void data.removeGoogleEvent(event)}
        onGoalFromEvent={(seed) => (goalFromEventSeed = seed)}
        onQuickAdd={quickAddTask}
        onOpenFullEditor={() => editor.openCreate()}
      />
    </div>

    <EventEditor
      open={editor.open}
      mode={editor.mode}
      task={editor.task}
      googleEvent={editor.googleEvent}
      initialDate={editor.initialDate}
      initialTime={editor.initialTime}
      initialGoalId={editor.initialGoalId}
      initialTitle={editor.initialTitle}
      goals={locked ? lockedGoals : data.goals}
      connected={data.status?.connected ?? false}
      googleDisconnected={data.status?.connected === false && (data.status.calendars > 0 || data.status.cached_events > 0)}
      defaultPublish={locked}
      saving={editor.saving}
      onClose={editor.close}
      onSaveTask={editor.saveTask}
      onSaveGoogle={editor.saveGoogle}
      onDelete={editor.deleteTask}
      onDuplicate={editor.duplicate}
      onCreateNote={editor.createNote}
    />
  {/if}
</div>

{#if goalFromEventSeed}
  <GoalFromEventModal
    event={goalFromEventSeed}
    onClose={() => (goalFromEventSeed = null)}
  />
{/if}

<style>
  .calendar-page {
    display: flex;
    flex-direction: column;
    gap: 12px;
    max-width: none;
    margin: 0 auto;
    padding: var(--s4) var(--s3);
    width: 100%;
    flex: 1;
    min-height: 0;
    box-sizing: border-box;
    overflow: hidden;
  }

  .planner-body {
    display: grid;
    /* The left rail is capped tighter than the day-detail panel so the
       calendar's 1fr middle track absorbs the spare width; the rail cards
       stay readable while the grid gets the room. */
    grid-template-columns: minmax(240px, 300px) minmax(0, 1fr) minmax(300px, 380px);
    gap: 12px;
    flex: 1;
    min-height: 0;
  }

  .planner-rail {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-height: 0;
    overflow-y: auto;
  }

  .calendar-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    min-height: 0;
    min-width: 0;
  }

  .empty-wrap {
    padding: var(--s4) 0;
  }

  @media (max-width: 1000px) {
    .planner-body {
      grid-template-columns: 1fr minmax(300px, 380px);
    }

    .planner-rail {
      display: none;
    }

    /* The locked rail carries the placement list — it must never collapse. */
    .planner-rail.locked-rail {
      display: flex;
    }
  }

  @media (max-width: 640px) {
    .planner-body {
      grid-template-columns: 1fr;
      grid-template-rows: minmax(0, 3fr) minmax(0, 2fr);
    }
  }
</style>
