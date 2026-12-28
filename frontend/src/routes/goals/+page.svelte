<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import { page } from '$app/state';
  import { afterNavigate, goto, replaceState } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { Pencil, Inbox, Clock, Calendar } from '$lib/icons';
  import {
    api,
    type Goal,
    type GoalContext,
    type GoalReviewStatus,
    type Tag as TagType,
    type Note,
  } from '$lib/api';
  import {
    goPlanningToday,
    jumpToPlanningDay,
    loadAssignmentsForDate,
    planningSelectedDay,
    selectPlanningDay,
  } from '$lib/stores/planningCalendar';
  import GoalInbox from '$lib/components/GoalInbox.svelte';
  import NewGoalPanel from '$lib/components/goals/NewGoalPanel.svelte';
  import HistoryTab from '$lib/components/goals/HistoryTab.svelte';
  import PlanningTab from '$lib/components/goals/PlanningTab.svelte';
  import EditorTab from '$lib/components/goals/EditorTab.svelte';
  import OrphanGoalsModal from '$lib/components/goals/OrphanGoalsModal.svelte';
  import DeleteGoalDialog from '$lib/components/goals/DeleteGoalDialog.svelte';
  import { inboxCount, inboxTabVisible } from '$lib/utils/goalTriage';
  import { localDayKey } from '$lib/utils/date';
  import {
    HISTORY_DEFAULT_RANGE,
    type HistoryStateFilter,
  } from '$lib/utils/goalsHistory';
  import {
    ISO_DAY,
    VALID_TABS,
    deduplicateGoals,
    getGoalColor,
    restoreGoalsUserSettings,
    restoreGoalsViewPrefs,
    temporalityLabels,
    type GoalsPoolFilter,
    type GoalsTab,
  } from '$lib/utils/goalsDerived';
  import {
    getCachedData,
    setCachedData,
    patchUserSettings,
  } from '$lib/utils/userSettings';
  import { savePref, removePref } from '$lib/utils/persistedState';
  import { logger } from '$lib/utils/logger';
  import { isCreateIntent } from '$lib/utils/deepLinkIntent';
  import { t } from 'svelte-i18n';

  let goals = $state<Goal[]>([]);
  let tags = $state<TagType[]>([]);
  let notes = $state<Note[]>([]);
  let currentTab = $state<GoalsTab>('editor');

  // Page tabs live in the global app header (shared store, cleared on unmount).
  $effect(() => {
    appHeaderTabs.set({
      label: 'Goals sections',
      activeId: currentTab,
      onSelect: (id) => {
        if (id === 'editor' || id === 'inbox' || id === 'planning' || id === 'history') {
          // Entering the planning surface always lands on today — the
          // persisted selection only matters inside the session.
          if (id === 'planning' && currentTab !== 'planning') goPlanningToday();
          currentTab = id;
        }
      },
      tabs: [
        { id: 'editor', label: $t('goalEditor.tabEditor'), icon: Pencil },
        // Auto-hide (#2089): the Inbox tab only exists while there are
        // captures to triage — an empty inbox gets no header entry.
        ...(inboxTabVisible(goals)
          ? [
              {
                id: 'inbox',
                label: $t('goalsPage.inboxTab'),
                icon: Inbox,
                badge: inboxBadgeCount,
              },
            ]
          : []),
        { id: 'planning', label: $t('goalsPage.tabPlanning'), icon: Clock },
        { id: 'history', label: $t('goalsPage.tabHistory'), icon: Calendar },
      ],
    });
  });
  onDestroy(() => appHeaderTabs.set(null));
  let showAddForm = $state(false);
  // Bumped on every "open the new-goal form" request — including re-triggered
  // `?new=1` deep links while the panel is already open — so NewGoalPanel can
  // re-arm the icon/emoji suggestion (#1092).
  let newGoalOpenSignal = $state(0);
  let goalSearchQuery = $state('');
  let goalFilterState = $state<string | null>(null);
  // Energy-context filter for the editor list (#1200); persisted in goalsUi.
  let goalContextFilter = $state<GoalContext | null>(null);
  const inboxBadgeCount = $derived(inboxCount(goals));
  // Gate for the inbox auto-hide flip (#2089): `?tab=inbox` deep links and
  // the persisted tab must survive the initial goals fetch — until the list
  // has loaded once we can't tell "empty" from "not yet arrived".
  let goalsLoaded = $state(false);
  // Weekly goal review (#1817) — null until the status call lands; the
  // editor-tab banner shows only while `due`. EditorTab owns the skip
  // action and writes the completed-cycle status back through the bind.
  let reviewStatus = $state<GoalReviewStatus | null>(null);
  let pinnedGoals = $state<Set<number>>(new Set());
  // Last goal opened in the goal editor (/goals/[id]) — persisted so the
  // editor list can highlight it across sessions (#1673).
  let lastEditedGoalId = $state<number | null>(null);

  function togglePinned(goalId: number) {
    const newPinned = new Set(pinnedGoals);
    if (newPinned.has(goalId)) {
      newPinned.delete(goalId);
    } else {
      newPinned.add(goalId);
    }
    pinnedGoals = newPinned;
    patchUserSettings({ goalsUi: { pinnedGoalIds: [...newPinned] } });
  }

  // Deletion confirmation modal state
  let goalToDelete = $state<Goal | null>(null);

  // Goals orphaned by linked-note edits (pending_removal) — resolved through
  // the non-dismissible OrphanGoalsModal below.
  const pendingGoals = $derived(goals.filter((g) => g.pending_removal));

  // ── History tab state (#1669) ──
  // The page owns the four filter states so persistence (onMount restore,
  // savePref/patchUserSettings effects) and the syncToday midnight rollover
  // keep working unchanged; HistoryTab receives them as $bindable props
  // (#1271). Feed/stats logic lives in $lib/utils/goalsHistory.ts.
  let selectedHistoryDate = $state<string | null>(localDayKey(new Date()));
  let historyStateFilter = $state<HistoryStateFilter>('ALL');
  let historyRangeDays = $state<number>(HISTORY_DEFAULT_RANGE);

  let isLoading = $state(true);
  let loadError = $state('');

  onMount(() => {
    // Re-derive "today" on a poll + tab focus so highlights, daily lists and
    // planning buckets roll over at midnight without a reload (#1306).
    const todayTimer = setInterval(syncToday, 30_000);
    const onVisible = () => {
      if (document.visibilityState === 'visible') syncToday();
    };
    document.addEventListener('visibilitychange', onVisible);

    void (async () => {
    // Restore UI state immediately to prevent flash. All view prefs live
    // under the `joidy.goals.*` namespace (device-level, survives logout);
    // the legacy `goals.*` keys are migrated on first read (#1673). The
    // restore reads live in $lib/utils/goalsDerived (#1271).
    try {
      const prefs = restoreGoalsViewPrefs();
      // Analytics moved to its own page (#1499) — migrate the legacy tab.
      if (prefs.savedTab === 'analytics') {
        removePref('goals', 'tab');
        void goto(resolve('/analytics'), { replaceState: true });
      } else if (prefs.savedTab && (VALID_TABS as readonly string[]).includes(prefs.savedTab)) {
        currentTab = prefs.savedTab as GoalsTab;
      }
      // Planning selection, view and cursor restore through the shared
      // planning-calendar store (#1660) — it hydrates `joidy.calendar.*`
      // with `joidy.goals.*`/legacy-key migration (#1673).
      if (prefs.historyDate) selectedHistoryDate = prefs.historyDate;
      poolFilter = prefs.poolFilter;
      poolOpen = prefs.poolOpen;
      lastEditedGoalId = prefs.editorGoalId;
      // if we are on planning, pre-load assignments for the selected date
      if (currentTab === 'planning') {
        loadAssignmentsForDate(selDay).catch(logger.error);
      }
    } catch (e) {
      // ignore storage errors
    }

    const cachedGoals = getCachedData<Goal[]>('goals');
    const cachedTags = getCachedData<TagType[]>('tags');
    if (cachedGoals) {
      goals = deduplicateGoals(cachedGoals);
      isLoading = false;
    }
    if (cachedTags) tags = cachedTags;

    // Restore persisted UI state (pins, editor filter and search) from localStorage
    try {
      const saved = restoreGoalsUserSettings();
      if (saved.pinnedGoalIds) {
        pinnedGoals = new Set(saved.pinnedGoalIds);
      }
      goalFilterState = saved.editorFilter;
      if (saved.editorSearch !== undefined) {
        goalSearchQuery = saved.editorSearch;
      }
      goalContextFilter = saved.editorContextFilter;
      if (saved.historyState) {
        historyStateFilter = saved.historyState;
      }
      if (saved.historyRangeDays !== null) {
        historyRangeDays = saved.historyRangeDays;
      }
    } catch {
      // ignore storage errors
    }

    try {
      // Load essential data immediately (goals + tags + notes). Notes are
      // needed by the linked-note chip, NoteLinkPicker and the auto-track
      // select on every tab — previously they only loaded under the
      // analytics tab, leaving those controls silently empty (#1305).
      const [fetchedGoals, fetchedTags, fetchedNotes] = await Promise.all([
        api.goals.list(),
        api.tags.list(),
        api.notes.list(),
      ]);
      goals = deduplicateGoals(fetchedGoals);
      tags = fetchedTags;
      notes = fetchedNotes;
      setCachedData('goals', goals);
      setCachedData('tags', tags);
    } catch (e) {
      if (goals.length === 0) {
        loadError = $t('goalsPage.loadError');
        logger.error('[goals] onMount failed:', e);
      }
    } finally {
      goalsLoaded = true;
      isLoading = false;
    }

    // Weekly review banner (#1817) — independent fetch so an outage can
    // never break the goals load; silent option keeps failures quiet.
    try {
      reviewStatus = await api.goals.reviewStatus({ silent: true });
    } catch (e) {
      logger.debug('[goals] review status unavailable:', e);
    }

    })();

    // Entering the planning surface always lands on today — a selection
    // persisted days ago must not greet the user on return. Runs before
    // consumeDeepLinkParams so a ?date= deep-link still wins.
    if (currentTab === 'planning') goPlanningToday();
    // Kit 3: the initial 'enter' navigation never reaches afterNavigate —
    // consume a direct-load deep-link here (same caveat as routes/notes).
    // Runs after the pref restore above so the URL param wins over the
    // persisted tab.
    consumeDeepLinkParams(page.url);

    return () => {
      clearInterval(todayTimer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  });

  function confirmDeleteGoal(goal: Goal) {
    goalToDelete = goal;
  }

  async function handleConfirmDeleteGoal() {
    if (!goalToDelete) return;
    try {
      await api.goals.delete(goalToDelete.id);
      goals = goals.filter((g) => g.id !== goalToDelete!.id);
      goalToDelete = null;
    } catch (e) {
      logger.error('Error al eliminar objetivo:', e);
    }
  }

  // ── Modal de Consistencia (pending removal resolver) ──
  async function resolveRemoval(goalId: number, action: 'delete' | 'manual' | 'cancel') {
    try {
      const result = await api.goals.resolveRemoval(goalId, action);
      if (action === 'delete' || ('status' in result && result.status === 'deleted')) {
        goals = goals.filter((g) => g.id !== goalId);
      } else {
        goals = goals.map((g) => (g.id === goalId ? (result as Goal) : g));
      }
    } catch (e) {
      logger.error('Error al resolver objetivo huérfano:', e);
    }
  }

  function openGoalEditor(goal: Goal) {
    // Track the selection so the editor list can re-highlight it after a
    // reload (#1673). The [id] page also records it for direct URL loads.
    lastEditedGoalId = goal.id;
    savePref('goals', 'editorGoalId', goal.id);
    goto(resolve('/goals/[id]', { id: String(goal.id) }));
  }

  // Shared toggle for every "Nuevo Objetivo" entry point (editor toolbar,
  // today header, empty state). Re-enables the fail icon/emoji suggestion
  // each time the form opens (#1092).
  function toggleNewGoalForm() {
    if (!showAddForm) newGoalOpenSignal++;
    showAddForm = !showAddForm;
  }

  // Planning assignment state (frontend-only mapping date -> goal ids).
  // `todayIso` is $state — `syncToday()` bumps it across midnight so every
  // derived "today" highlight/list refreshes without a reload (#1306).
  let todayIso = $state(localDayKey(new Date()));

  function syncToday(): void {
    const next = localDayKey(new Date());
    if (next === todayIso) return;
    const prev = todayIso;
    todayIso = next;
    // Selections pinned to "today" follow the rollover; explicit picks stay.
    if (selectedHistoryDate === prev) selectedHistoryDate = next;
    if ($planningSelectedDay === prev) selectPlanningDay(next);
  }

  // Planning selection + assignments live in the shared planning-calendar
  // store (#1660). `selDay` resolves a concrete day for this surface (the
  // shared selection is nullable — /calendar unselects on re-click).
  const selDay = $derived($planningSelectedDay ?? todayIso);

  let poolFilter = $state<GoalsPoolFilter>('recent');
  let poolOpen = $state(true);

  // persist current tab and selected planning date in localStorage
  $effect(() => {
    savePref('goals', 'tab', currentTab);
  });

  // Inbox auto-hide (#2089): once the goals list has loaded, an emptied inbox
  // (fresh deep link, or the last capture triaged away) drops the user back
  // on the editor instead of a dead view.
  $effect(() => {
    if (goalsLoaded && currentTab === 'inbox' && !inboxTabVisible(goals)) {
      currentTab = 'editor';
    }
  });

  $effect(() => {
    // The store already persists the selection to `joidy.calendar.selectedDay`
    // (#1660/#1673) — this page just keeps the assignment buckets warm.
    if ($planningSelectedDay) {
      loadAssignmentsForDate($planningSelectedDay);
    }
    // Preload upcoming assignments for dashboard
    const today = new Date();
    for (let i = 0; i < 7; i++) {
      const d = new Date(today);
      d.setDate(today.getDate() + i);
      loadAssignmentsForDate(localDayKey(d));
    }
  });

  $effect(() => {
    if (selectedHistoryDate) {
      savePref('goals', 'historyDate', selectedHistoryDate);
    }
  });

  // Editor filters are device-level view prefs (#1673); the search text is
  // user-scoped and stays in userSettings (debounced below — a localStorage
  // write per keystroke otherwise).
  $effect(() => {
    savePref('goals', 'editorFilter', goalFilterState);
    savePref('goals', 'editorContextFilter', goalContextFilter);
  });

  // persist history tab filters in userSettings (#1669)
  $effect(() => {
    patchUserSettings({
      goalsUi: {
        historyState: historyStateFilter,
        historyRangeDays,
      },
    });
  });

  // Planning pool + cursor prefs (#1673).
  $effect(() => {
    savePref('goals', 'poolFilter', poolFilter);
  });
  $effect(() => {
    savePref('goals', 'poolOpen', poolOpen);
  });
  // planningCursor/view/selectedDay persist through the shared store
  // (`joidy.calendar.*`, #1660/#1673); assignments always mirror to the
  // calendar so there is no mirrorToCalendar pref anymore.

  // Deep-link support: /goals?tab=inbox (used by Quick Capture toasts, #1200),
  // /goals?tab=planning&date=YYYY-MM-DD (used by the /calendar quick-nav,
  // #1668) and /goals?new=1 (used by the command palette's "new goal" intent,
  // #1271). `tab` is persistent — it stays in the URL so reloads and shared
  // links restore the section; `date` is single-use and stripped once
  // consumed so manual navigation isn't overridden. `new` is event-like and
  // retriggerable — see the consumption note below.
  //
  // Kit 3 pitfall behind a Firefox crash loop: a shallow `replaceState`
  // updates `page.state`/`page.shallow` but NOT `page.url`. The old `$effect`
  // read `page.url` and passed `page.state` to replaceState — every call
  // mutated `page.state` (always a fresh object), re-invalidating the effect
  // while `page.url` still showed `?date=`: a self-triggering loop of
  // selectPlanningDay → replaceState until Firefox's History API rate limit
  // threw `SecurityError: The operation is insecure` as unhandled rejections.
  // Consumed imperatively instead: `afterNavigate` covers in-app navigations
  // (Kit skips navigation callbacks for `replaceState`/`pushState` callers,
  // so our own cleanup can't re-trigger it) and `onMount` covers the initial
  // 'enter' navigation, which Kit 3 never dispatches to afterNavigate — the
  // same caveat documented in routes/notes/+page.svelte.

  // Dedupes the two entry points: on SPA arrival both onMount and
  // afterNavigate observe the same target URL (`page.url` keeps `?date=`
  // because shallow replaceState never rewrites it). A deep-link with a
  // different query has a new href and is still consumed; re-navigating to
  // the same URL is a no-op. The dedupe covers the STATE-LIKE params only —
  // `new` bypasses it deliberately (see below).
  let lastDeepLinkHref: string | null = null;

  function stripDeepLinkParams(url: Pick<URL, 'href'>, params: readonly string[]): void {
    const clean = new URL(url.href);
    for (const param of params) clean.searchParams.delete(param);
    // eslint-disable-next-line svelte/no-navigation-without-resolve -- url.pathname already includes the base path; resolve() would prepend it twice
    void replaceState(`${clean.pathname}${clean.search}${clean.hash}`, page.state).catch((e) =>
      logger.error(e)
    );
  }

  function consumeDeepLinkParams(
    url: Pick<URL, 'href'> & { searchParams: Pick<URLSearchParams, 'get'> }
  ): void {
    // `new` is an event-like, retriggerable intent (#1271): it is consumed on
    // EVERY observation BEFORE the href dedupe, so a second /goals?new=1
    // intent — identical href — still reopens the form (keying the dedupe on
    // the full href swallowed re-triggers). Consumption is idempotent
    // (showAddForm = true), which keeps the onMount + afterNavigate
    // double-observation on SPA arrival harmless. Single-use: the param is
    // stripped once handled.
    const wantsNew = isCreateIntent(url);
    if (wantsNew) {
      // Same open-path reset toggleNewGoalForm applies (#1092).
      newGoalOpenSignal++;
      showAddForm = true;
    }
    if (url.href === lastDeepLinkHref) {
      if (wantsNew) stripDeepLinkParams(url, ['new', 'date']);
      return;
    }
    const tabParam = url.searchParams.get('tab');
    const dateParam = url.searchParams.get('date');
    if (tabParam === 'analytics') {
      // Analytics moved to its own page (#1499) — redirect legacy links.
      lastDeepLinkHref = url.href;
      void goto(resolve('/analytics'), { replaceState: true });
      return;
    }
    const validTab = tabParam !== null && (VALID_TABS as readonly string[]).includes(tabParam);
    const validDate = dateParam !== null && ISO_DAY.test(dateParam);
    if (!validTab && !validDate && !wantsNew) return;
    lastDeepLinkHref = url.href;
    if (validTab) {
      currentTab = tabParam as GoalsTab;
      // ?tab=planning without a date is still an "enter" — land on today.
      if (tabParam === 'planning' && !validDate) goPlanningToday();
    }
    if (validDate && dateParam) selectPlanningDay(dateParam);
    if (dateParam !== null || wantsNew) stripDeepLinkParams(url, ['date', 'new']);
  }

  afterNavigate((nav) => {
    if (nav.to?.url) consumeDeepLinkParams(nav.to.url);
  });

  $effect(() => {
    const query = goalSearchQuery;
    const timer = setTimeout(() => {
      patchUserSettings({ goalsUi: { editorSearch: query } });
    }, 300);
    return () => clearTimeout(timer);
  });

  function jumpToPlanning(iso: string) {
    jumpToPlanningDay(iso);
    currentTab = 'planning';
  }
</script>

<div class="goals-page">
  {#if loadError}
    <div class="error-banner">{loadError}</div>
  {/if}


  <div
    class={['goals-body framed', { 'full-width': currentTab === 'history' ||
      currentTab === 'planning' ||
      currentTab === 'inbox' ||
      currentTab === 'editor' }]}
  >
    {#if currentTab === 'inbox'}
      <div class="tab-content fade-in">
        <GoalInbox
          bind:goals
          loading={isLoading}
          onOpen={openGoalEditor}
          {getGoalColor}
          onCapture={toggleNewGoalForm}
        />
      </div>
    {/if}
    {#if currentTab === 'planning'}
      <!-- .pln layout shell stays here (same contract as .history-layout) so
           the page's scoped .tab-content rules keep applying (#1271). -->
      <div class="tab-content fade-in pln">
        <PlanningTab
          {goals}
          {notes}
          {todayIso}
          bind:poolFilter
          bind:poolOpen
          onOpenGoal={openGoalEditor}
          onGoalCreated={(g) => (goals = [g, ...goals])}
        />
      </div>
    {/if}

    {#if currentTab === 'history'}
      <!-- Layout shell stays here so the page's scoped .tab-content/
           .history-layout selectors keep applying; HistoryTab renders the
           two columns inside (#1271). -->
      <div class="tab-content fade-in history-layout">
        <HistoryTab
          {goals}
          {todayIso}
          bind:selectedHistoryDate
          bind:historyStateFilter
          bind:historyRangeDays
          {getGoalColor}
          TEMPORALITY_LABELS={temporalityLabels($t)}
          onOpen={openGoalEditor}
        />
      </div>
    {/if}
    {#if currentTab === 'editor'}
      <div class="tab-content fade-in editor-tab">
        <EditorTab
          bind:goals
          {tags}
          {notes}
          loading={isLoading}
          bind:query={goalSearchQuery}
          bind:filter={goalFilterState}
          bind:contextFilter={goalContextFilter}
          bind:reviewStatus
          {pinnedGoals}
          selectedId={lastEditedGoalId}
          {todayIso}
          onTogglePin={togglePinned}
          onOpen={openGoalEditor}
          onNew={toggleNewGoalForm}
          onDelete={confirmDeleteGoal}
          onJumpToPlanning={jumpToPlanning}
        />
      </div>
    {/if}
  </div>

  <!-- ── New Goal Slide-Down Panel (extracted component, #1271) ── -->
  <NewGoalPanel
    bind:open={showAddForm}
    openSignal={newGoalOpenSignal}
    {notes}
    {tags}
    onCreated={(g) => (goals = [g, ...goals])}
    onNoteCreated={(n) => (notes = [n, ...notes])}
  />

  {#if pendingGoals.length > 0}
    <OrphanGoalsModal goals={pendingGoals} onResolve={resolveRemoval} />
  {/if}

  <DeleteGoalDialog bind:goal={goalToDelete} onConfirm={handleConfirmDeleteGoal} />
</div>

<style>
  .goals-page {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
  }
  .error-banner {
    padding: 16px;
    color: var(--error);
    font-family: var(--font-mono);
    font-size: 12px;
  }
  .goals-body {
    flex: 1;
    overflow-y: auto;
    padding: var(--s5);
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    max-width: 800px;
    margin: 0 auto;
    width: 100%;
    transition: max-width 0.3s ease;
  }
  /* ── Planning v2 — layout shell (content lives in
     lib/components/goals/PlanningTab.svelte, #1271) ── */
  .pln {
    display: flex;
    flex-direction: column;
    flex: 1;
    width: 100%;
    max-width: none;
    gap: var(--s3);
    min-height: 0;
  }
  @media (max-width: 900px) {
    .pln {
      height: auto;
      overflow: visible;
    }
  }
  .goals-body.full-width {
    max-width: none;
    margin: 0;
    padding: 0 var(--s3) var(--s3);
    overflow: hidden;
    min-height: 0;
  }
  /* Framed canvas: the view area gets a mandatory border so inner components
     never visually collide with the app chrome. Testing in planning first. */
  .goals-body.framed {
    padding: var(--s3);
    width: auto;
  }
  /* Full-width tabs fill the whole tab height. */
  .goals-body.full-width .tab-content {
    flex: 1;
    min-height: 0;
  }
  .goals-body.full-width .tab-content:not(.pln):not(.history-layout) {
    display: flex;
    flex-direction: column;
  }

  /* Editor tab — layout shell (content lives in
     lib/components/goals/EditorTab.svelte, #1271). */
  .editor-tab {
    display: flex;
    flex-direction: column;
    padding: 0;
    overflow: hidden;
    box-sizing: border-box;
  }

  /* ── History Tab (#1669) layout shell — the grid wrapper is rendered here
     while its two columns live in components/goals/HistoryTab.svelte (#1271). */
  .history-layout {
    display: grid;
    grid-template-columns: 300px minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
    gap: var(--s3);
    align-items: stretch;
    flex: 1;
    min-height: 0;
    height: 100%;
  }

  @media (max-width: 1100px) {
    .history-layout {
      grid-template-columns: 260px minmax(0, 1fr);
    }
  }

  @media (max-width: 900px) {
    .history-layout {
      /* plain column flow: grid auto rows stretch to split the container
         height and the feed paints over the heatmap card */
      display: flex;
      flex-direction: column;
      height: auto;
      overflow-y: auto;
    }
  }

  @media (max-width: 768px) {
    .goals-body,
    .goals-body.full-width {
      padding: var(--s3);
      overflow: visible !important;
      flex: none;
      min-height: auto !important;
    }
    .tab-content {
      overflow-x: hidden;
      max-width: 100%;
    }
  }
</style>
