<script lang="ts">
  // "Historial" tab extracted from the /goals page (#1271 slice). The four
  // filter states arrive as $bindable props — the page keeps owning their
  // persistence (onMount restore, savePref/patchUserSettings effects and the
  // syncToday midnight rollover); this component owns all render/interaction.
  import { Calendar, Check, X, Ban, Flame, Percent, SlidersHorizontal, History as HistoryIcon } from '$lib/icons';
  import type { Goal } from '$lib/api';
  import { SvelteMap } from 'svelte/reactivity';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import {
    buildHistoryEvents,
    computeHistoryStats,
    daysBeforeKey,
    groupHistoryEvents,
    HISTORY_DEFAULT_RANGE,
    HISTORY_RANGE_LABEL_KEYS,
    HISTORY_RANGE_OPTIONS,
    HISTORY_STATE_FILTERS,
    HISTORY_STATE_LABEL_KEYS,
    type HistoryEvent,
    type HistoryStateFilter,
  } from '$lib/utils/goalsHistory';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  interface Props {
    goals: Goal[];
    /** Local YYYY-MM-DD key for "today"; the page owns the midnight rollover
     *  (syncToday) that bumps it. */
    todayIso: string;
    /** Persisted by the page (`goals.historyDate` pref + rollover tracking). */
    selectedHistoryDate: string | null;
    /** Persisted by the page in `goalsUi` (#1669). */
    historyStateFilter: HistoryStateFilter;
    /** Persisted by the page in `goalsUi` (#1669). */
    historyGoalFilter: number | null;
    /** Persisted by the page in `goalsUi` (#1669). */
    historyRangeDays: number;
    getGoalColor: (goal: Goal) => string;
    TEMPORALITY_LABELS: Record<string, string>;
    /** Opens the goal editor for a feed event's goal. */
    onOpen: (goal: Goal) => void;
  }

  let {
    goals,
    todayIso,
    selectedHistoryDate = $bindable(),
    historyStateFilter = $bindable(),
    historyGoalFilter = $bindable(),
    historyRangeDays = $bindable(),
    getGoalColor,
    TEMPORALITY_LABELS,
    onOpen,
  }: Props = $props();

  // Lazy-load the StreakHeatmap (calendar family) so it is split into a
  // separate chunk and only downloaded when the history tab is active — the
  // only tab that renders it (#347). A failed chunk surfaces an
  // error + retry instead of leaving the slot empty forever (#1459).
  let StreakHeatmap = $state<typeof import('$lib/components/StreakHeatmap.svelte').default | null>(
    null
  );
  let heatmapChunkError = $state(false);
  let heatmapChunkLoading = $state(false);
  function loadStreakHeatmap() {
    if (StreakHeatmap || heatmapChunkLoading) return;
    heatmapChunkLoading = true;
    heatmapChunkError = false;
    import('$lib/components/StreakHeatmap.svelte')
      .then((m) => (StreakHeatmap = m.default))
      .catch((err) => {
        logger.error('[goals] StreakHeatmap chunk failed:', err);
        heatmapChunkError = true;
      })
      .finally(() => (heatmapChunkLoading = false));
  }
  // Mounting this component IS the history tab becoming active (the page only
  // renders it under `currentTab === 'history'`), so mount triggers the load.
  $effect(() => {
    if (!StreakHeatmap && !heatmapChunkError) {
      loadStreakHeatmap();
    }
  });

  interface HistoryDay {
    date: string;
    checked: boolean;
    failed: boolean;
    failEmoji: string | null;
  }
  let historyData = $state<HistoryDay[]>([]);
  $effect(() => {
    const dataMap = new SvelteMap<string, HistoryDay>();
    // Procesar fallidos
    for (const g of goals) {
      if (g.state === 'FAILED' && g.updated_at) {
        const date = g.updated_at.split('T')[0];
        if (!dataMap.has(date)) {
          dataMap.set(date, { date, checked: false, failed: true, failEmoji: g.fail_emoji });
        } else {
          dataMap.get(date)!.failed = true;
          dataMap.get(date)!.failEmoji = g.fail_emoji;
        }
      }
    }
    // Procesar completados (los completados se superponen y tienen prioridad sobre fallidos)
    for (const g of goals) {
      if ((g.state === 'COMPLETED' || g.is_completed) && g.completed_at) {
        const date = g.completed_at.split('T')[0];
        if (!dataMap.has(date)) {
          dataMap.set(date, { date, checked: true, failed: false, failEmoji: null });
        } else {
          dataMap.get(date)!.checked = true;
        }
      }
    }
    historyData = Array.from(dataMap.values());
  });

  // ── Feed model (#1669) ──
  // Timeline/agenda model: each goal contributes at most one feed entry from
  // its terminal state. The feed groups entries by local day (newest first)
  // and the heatmap acts as a navigator that scrolls the feed to the day.
  const historyEvents: HistoryEvent[] = $derived(buildHistoryEvents(goals));

  const historyRangeStart = $derived.by(() =>
    historyRangeDays <= 0 ? null : daysBeforeKey(todayIso, historyRangeDays)
  );

  // Events scoped by period + goal — the summary strip ignores the state
  // filter so it always describes the whole selected period.
  const historyScopedEvents = $derived(
    historyEvents.filter(
      (e) =>
        (historyGoalFilter === null || e.goal.id === historyGoalFilter) &&
        (!historyRangeStart || e.date >= historyRangeStart)
    )
  );

  const filteredHistoryEvents = $derived(
    historyScopedEvents.filter(
      (e) => historyStateFilter === 'ALL' || e.kind === historyStateFilter
    )
  );

  // Chronological agenda groups for the feed column.
  const historyGroups = $derived(groupHistoryEvents(filteredHistoryEvents));

  // Goal filter only lists goals that actually produced history entries.
  const historyGoalOptions = $derived(
    [...new Map(historyEvents.map((e) => [e.goal.id, e.goal])).values()].sort((a, b) =>
      a.title.localeCompare(b.title)
    )
  );

  // Summary strip: per-period KPIs in the analytics card language.
  const historyStats = $derived(computeHistoryStats(historyScopedEvents));

  const historyFiltersActive = $derived(
    historyStateFilter !== 'ALL' ||
      historyGoalFilter !== null ||
      historyRangeDays !== HISTORY_DEFAULT_RANGE
  );

  function clearHistoryFilters() {
    historyStateFilter = 'ALL';
    historyGoalFilter = null;
    historyRangeDays = HISTORY_DEFAULT_RANGE;
  }

  let historyFeedEl = $state<HTMLElement | null>(null);

  // Heatmap → feed navigation: picking a day scrolls its agenda group into
  // view and marks it selected. Honors prefers-reduced-motion (#1657).
  $effect(() => {
    const el = historyFeedEl;
    const date = selectedHistoryDate;
    const groups = historyGroups;
    if (!el || !date || groups.length === 0) return;
    const group = el.querySelector(`[data-hist-date="${date}"]`);
    if (!(group instanceof HTMLElement)) return;
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    group.scrollIntoView({ block: 'nearest', behavior: reduce ? 'auto' : 'smooth' });
  });

  function formatHistoryDate(iso: string | null): string {
    if (!iso) return '';
    const [y, m, d] = iso.split('-').map(Number);
    const date = new Date(y, m - 1, d);
    const DAYS = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'];
    const MONTHS = [
      'enero',
      'febrero',
      'marzo',
      'abril',
      'mayo',
      'junio',
      'julio',
      'agosto',
      'septiembre',
      'octubre',
      'noviembre',
      'diciembre',
    ];
    return `${DAYS[date.getDay()]}, ${d} de ${MONTHS[m - 1]} de ${y}`;
  }
</script>

<!-- Navigator column: annual heatmap + filters -->
<div class="history-nav-col">
  <div class="hist-card hist-map-card">
    <div class="hist-card-header">
      <span class="hist-card-title">
        <Calendar size={11} />
        {$t('goalsPage.yearMap')}
      </span>
    </div>
    {#if historyData.length === 0}
      <div class="empty-state">{$t('goalsPage.noActivityYet')}</div>
    {:else}
      <div class="history-heatmap-wrap">
        {#if StreakHeatmap}
          <StreakHeatmap
            history={historyData}
            color="var(--success)"
            selectedDate={selectedHistoryDate}
            onselect={(date) => (selectedHistoryDate = date)}
          />
        {:else if heatmapChunkError}
          <div class="heatmap-chunk-error caption">
            <span>{$t('common.loadFailed')}</span>
            <button class="btn btn-ghost" onclick={loadStreakHeatmap}
              >{$t('common.retry')}</button
            >
          </div>
        {/if}
      </div>
    {/if}
  </div>

  <div class="hist-card hist-filters-card">
    <div class="hist-card-header">
      <span class="hist-card-title">
        <SlidersHorizontal size={11} />
        {$t('goalsPage.history.filters')}
      </span>
      {#if historyFiltersActive}
        <button class="hist-clear-btn" onclick={clearHistoryFilters}>
          {$t('goalsPage.history.clear')}
        </button>
      {/if}
    </div>

    <div
      class="hist-filter-group"
      role="group"
      aria-label={$t('goalsPage.history.stateLabel')}
    >
      {#each HISTORY_STATE_FILTERS as s (s)}
        <button
          class="hist-chip"
          class:active={historyStateFilter === s}
          aria-pressed={historyStateFilter === s}
          title={$t(HISTORY_STATE_LABEL_KEYS[s])}
          onclick={() => (historyStateFilter = s)}
        >
          {$t(HISTORY_STATE_LABEL_KEYS[s])}
        </button>
      {/each}
    </div>

    <label class="hist-field">
      <span class="hist-field-label">{$t('goalsPage.history.goalLabel')}</span>
      <select class="input" bind:value={historyGoalFilter}>
        <option value={null}>{$t('goalsPage.history.allGoals')}</option>
        {#each historyGoalOptions as g (g.id)}
          <option value={g.id}>{g.title}</option>
        {/each}
      </select>
    </label>

    <div
      class="hist-filter-group"
      role="group"
      aria-label={$t('goalsPage.history.rangeLabel')}
    >
      {#each HISTORY_RANGE_OPTIONS as r (r)}
        <button
          class="hist-chip"
          class:active={historyRangeDays === r}
          aria-pressed={historyRangeDays === r}
          title={$t(HISTORY_RANGE_LABEL_KEYS[r])}
          onclick={() => (historyRangeDays = r)}
        >
          {$t(HISTORY_RANGE_LABEL_KEYS[r])}
        </button>
      {/each}
    </div>
  </div>
</div>

<!-- Main column: compact summary bar + chronological agenda feed -->
<div class="history-main-col">
  <div class="hist-card hist-feed-card">
    <div class="hist-card-header">
      <span class="hist-card-title">
        <HistoryIcon size={11} />
        {$t('goalsPage.history.timeline')}
      </span>
      <span class="hist-feed-count"
        >{$t('goalsPage.history.events', {
          values: { count: filteredHistoryEvents.length },
        })}</span
      >
    </div>
    <div class="hist-stats" aria-label={$t('goalsPage.history.statsLabel')}>
      <span class="hist-stat success">
        <span class="hist-stat-icon"><Check size={11} /></span>
        <span class="hist-stat-val">{historyStats.completed}</span>
        <span class="hist-stat-label">{$t('goalsPage.history.statCompleted')}</span>
      </span>
      <span class="hist-stat failed">
        <span class="hist-stat-icon"><X size={11} /></span>
        <span class="hist-stat-val">{historyStats.failed}</span>
        <span class="hist-stat-label">{$t('goalsPage.history.statFailed')}</span>
      </span>
      <span class="hist-stat cancelled">
        <span class="hist-stat-icon"><Ban size={11} /></span>
        <span class="hist-stat-val">{historyStats.cancelled}</span>
        <span class="hist-stat-label">{$t('goalsPage.history.statCancelled')}</span>
      </span>
      <span class="hist-stat rate">
        <span class="hist-stat-icon"><Percent size={11} /></span>
        <span class="hist-stat-val"
          >{historyStats.effectiveness === null
            ? '—'
            : `${historyStats.effectiveness}%`}</span
        >
        <span class="hist-stat-label">{$t('goalsPage.history.statRate')}</span>
      </span>
      <span class="hist-stat streak">
        <span class="hist-stat-icon"><Flame size={11} /></span>
        <span class="hist-stat-val"
          >{$t('goalsPage.history.streakDays', {
            values: { count: historyStats.bestStreak },
          })}</span
        >
        <span class="hist-stat-label">{$t('goalsPage.history.statStreak')}</span>
      </span>
    </div>
    <div class="hist-feed" bind:this={historyFeedEl}>
      {#each historyGroups as group (group.date)}
        {@const doneCount = group.items.filter((e) => e.kind === 'COMPLETED').length}
        {@const failedCount = group.items.filter((e) => e.kind === 'FAILED').length}
        {@const cancelledCount = group.items.filter(
          (e) => e.kind === 'CANCELLED'
        ).length}
        <div
          class="hist-day"
          data-hist-date={group.date}
          class:selected={group.date === selectedHistoryDate}
          class:today={group.date === todayIso}
        >
          <button
            class="hist-day-head"
            onclick={() => (selectedHistoryDate = group.date)}
            aria-current={group.date === selectedHistoryDate ? 'date' : undefined}
          >
            <span class="hist-day-date">{formatHistoryDate(group.date)}</span>
            <span class="hist-day-badges">
              {#if doneCount > 0}
                <span class="hist-mini success"><Check size={9} />{doneCount}</span>
              {/if}
              {#if failedCount > 0}
                <span class="hist-mini failed"><X size={9} />{failedCount}</span>
              {/if}
              {#if cancelledCount > 0}
                <span class="hist-mini cancelled"><Ban size={9} />{cancelledCount}</span>
              {/if}
            </span>
          </button>
          <div class="hist-day-items">
            {#each group.items as ev (`${ev.goal.id}-${ev.kind}`)}
              <div
                class="hist-event"
                class:completed={ev.kind === 'COMPLETED'}
                class:failed={ev.kind === 'FAILED'}
                class:cancelled={ev.kind === 'CANCELLED'}
              >
                {#if ev.goal.fail_emoji}
                  <span class="hist-ev-emoji">
                    <StreakIcon
                      name={ev.goal.fail_emoji}
                      size={13}
                      color={getGoalColor(ev.goal)}
                    />
                  </span>
                {/if}
                <button
                  class="hist-ev-title"
                  onclick={() => onOpen(ev.goal)}
                  title="{ev.goal.title} · {TEMPORALITY_LABELS[ev.goal.temporality] ||
                    ev.goal.temporality}"
                >
                  {ev.goal.title}
                </button>
                {#if ev.time}<span class="hist-ev-time">{ev.time}</span>{/if}
                <span
                  class="hist-ev-status"
                  class:success={ev.kind === 'COMPLETED'}
                  class:error={ev.kind === 'FAILED'}
                  class:warning={ev.kind === 'CANCELLED'}
                >
                  {#if ev.kind === 'COMPLETED'}
                    <Check size={10} />{$t('goalsPage.completed')}
                  {:else if ev.kind === 'FAILED'}
                    <X size={10} />{$t('goalsPage.failed')}
                  {:else}
                    <Ban size={10} />{$t('goalsPage.history.cancelled')}
                  {/if}
                </span>
              </div>
            {/each}
          </div>
        </div>
      {:else}
        <div class="history-detail-empty">
          <div class="history-detail-icon">
            <HistoryIcon size={40} strokeWidth={1} />
          </div>
          <span class="history-detail-msg">{$t('goalsPage.history.empty')}</span>
          <span class="history-detail-msg hist-empty-hint"
            >{$t('goalsPage.history.emptyHint')}</span
          >
        </div>
      {/each}
    </div>
  </div>
</div>

<style>
  /* ── History Tab (#1669): navigator rail + summary strip + agenda feed ──
     NOTE: the outer .history-layout wrapper is rendered by the page (so its
     scoped selectors keep matching); this block styles everything inside it.
     The .history-detail-* rules are shared with the planning tab — they also
     live scoped in the page for that surface. */
  .empty-state {
    padding: 32px;
    text-align: center;
    color: var(--text-muted);
    font-size: 14px;
    background: var(--surface-hover);
    border-radius: var(--r);
    border: 1px dashed var(--border);
  }
  .heatmap-chunk-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    padding: 24px;
    color: var(--text-muted);
  }
.history-nav-col {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  min-height: 0;
  overflow-y: auto;
}

/* Card shell in the analytics .ac-card visual language. */
.hist-card {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--r);
  padding: var(--s3) var(--s4);
  min-height: 0;
  transition:
    border-color var(--t-normal),
    background var(--t-normal);
}
.hist-card:hover {
  border-color: var(--primary);
}
.hist-card-header {
  display: flex;
  align-items: center;
  gap: var(--s2);
  min-width: 0;
  flex-shrink: 0;
}
.hist-card-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--text-muted);
  font-family: var(--font-mono);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}
.hist-clear-btn {
  margin-left: auto;
  flex-shrink: 0;
  background: none;
  border: none;
  padding: 0;
  color: var(--link);
  font-size: 10px;
  font-family: var(--font-mono);
  text-transform: uppercase;
  letter-spacing: 0.06em;
  cursor: pointer;
}
.hist-clear-btn:hover {
  text-decoration: underline;
}

.hist-map-card {
  flex: none;
  padding: var(--s2) var(--s3);
  gap: var(--s2);
}
.hist-filters-card {
  padding: var(--s2) var(--s3);
  gap: var(--s2);
}
.history-heatmap-wrap {
  flex: 1;
  display: flex;
  align-items: stretch;
  min-height: 0;
}

/* Filters */
.hist-filter-group {
  display: flex;
  flex-wrap: nowrap;
  border: 1px solid var(--border);
  border-radius: var(--r);
  overflow: hidden;
  flex-shrink: 0;
}
.hist-chip {
  flex: 1;
  min-width: 0;
  padding: 4px 2px;
  font-size: 10px;
  font-family: var(--font-mono);
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--text-muted);
  background: transparent;
  border: none;
  border-right: 1px solid var(--border);
  border-radius: 0;
  cursor: pointer;
  transition:
    color var(--t-fast),
    background var(--t-fast);
}
.hist-chip:last-child {
  border-right: none;
}
.hist-chip:hover {
  color: var(--text-primary);
  background: var(--hover);
}
.hist-chip.active {
  color: var(--text-primary);
  background: color-mix(in srgb, var(--xp) 12%, transparent);
}
.hist-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex-shrink: 0;
}
.hist-field-label {
  font-size: 9px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--text-muted);
  font-family: var(--font-mono);
}
.hist-field .input {
  width: 100%;
}

.history-main-col {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  min-height: 0;
}

/* Compact summary bar: five inline KPIs on a single hairline row inside
   the feed card — same metrics, a fraction of the vertical cost. */
.hist-stats {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  column-gap: var(--s4);
  row-gap: 4px;
  flex-shrink: 0;
  padding-bottom: var(--s2);
  border-bottom: 1px solid var(--border-light);
  animation: hist-in 0.45s cubic-bezier(0.2, 0.7, 0.2, 1) both;
}
.hist-stat {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  white-space: nowrap;
}
@keyframes hist-in {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.hist-stat-icon {
  display: flex;
  color: var(--text-muted);
}
.hist-stat.success .hist-stat-icon {
  color: var(--success);
}
.hist-stat.failed .hist-stat-icon {
  color: var(--error);
}
.hist-stat.cancelled .hist-stat-icon {
  color: var(--warning);
}
.hist-stat.rate .hist-stat-icon {
  color: var(--xp);
}
.hist-stat.streak .hist-stat-icon {
  color: var(--today);
}
.hist-stat-val {
  font-size: 12px;
  font-weight: 700;
  font-family: var(--font-mono);
  line-height: 1.1;
  color: var(--text-primary);
  white-space: nowrap;
}
.hist-stat-label {
  font-size: 9px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--text-muted);
  font-family: var(--font-mono);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}

/* Agenda feed */
.hist-feed-card {
  flex: 1;
  overflow: hidden;
}
.hist-feed-count {
  margin-left: auto;
  flex-shrink: 0;
  font-size: 10px;
  color: var(--text-muted);
  font-family: var(--font-mono);
  white-space: nowrap;
}
.hist-feed {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--s2);
}
.hist-day {
  flex-shrink: 0;
  border-radius: var(--r);
  transition: outline-color var(--t-fast);
}
.hist-day.selected {
  outline: 1px solid color-mix(in srgb, var(--link) 60%, transparent);
  outline-offset: -1px;
}
/* Slim sticky divider: the date row pins to the feed top while its events
   scroll underneath, keeping the agenda context visible at all times. */
.hist-day-head {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: var(--s2);
  width: 100%;
  padding: 4px 10px;
  background: var(--surface);
  border: none;
  border-bottom: 1px solid var(--border-light);
  border-radius: var(--r) var(--r) 0 0;
  cursor: pointer;
  color: var(--text-primary);
  transition: background var(--t-fast);
}
.hist-day-head:hover {
  background: color-mix(in srgb, var(--text-primary) 4%, var(--surface));
}
.hist-day-date {
  font-size: 10px;
  font-weight: 700;
  font-family: var(--font-mono);
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--text-muted);
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}
.hist-day.today .hist-day-date {
  color: var(--xp);
}
.hist-day.selected .hist-day-head {
  background: color-mix(in srgb, var(--link) 8%, var(--surface));
}
.hist-day.selected .hist-day-date {
  color: var(--link);
}
.hist-day-badges {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.hist-mini {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 10px;
  font-family: var(--font-mono);
}
.hist-mini.success {
  color: var(--success);
}
.hist-mini.failed {
  color: var(--error);
}
.hist-mini.cancelled {
  color: var(--warning);
}
.hist-day-items {
  display: flex;
  flex-direction: column;
  padding: 2px 0;
}
/* Dense event row (~26px): status lives in the colored left edge + the
   compact right-hand indicator; temporality moved to the title tooltip. */
.hist-event {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 10px;
  font-size: 12px;
  border-left: 2px solid transparent;
}
.hist-event + .hist-event {
  border-top: 1px solid color-mix(in srgb, var(--border) 40%, transparent);
}
.hist-event.completed {
  border-left-color: var(--success);
}
.hist-event.failed {
  border-left-color: var(--error);
}
.hist-event.cancelled {
  border-left-color: var(--warning);
}
.hist-ev-emoji {
  display: flex;
  flex-shrink: 0;
}
.hist-ev-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  background: none;
  border: none;
  padding: 0;
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}
.hist-ev-title:hover {
  color: var(--link);
}
.hist-ev-time {
  flex-shrink: 0;
  font-size: 10px;
  font-family: var(--font-mono);
  color: var(--text-muted);
}
.hist-ev-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  font-size: 9px;
  font-weight: 700;
  font-family: var(--font-mono);
  text-transform: uppercase;
  letter-spacing: 0.05em;
  white-space: nowrap;
}
.hist-ev-status.success {
  color: var(--success);
}
.hist-ev-status.error {
  color: var(--error);
}
.hist-ev-status.warning {
  color: var(--warning);
}
.hist-empty-hint {
  max-width: none;
  font-size: 11px;
}

@media (max-width: 900px) {
  .history-nav-col,
  .history-main-col {
    /* column-flow items must not shrink below their content height */
    flex-shrink: 0;
    overflow: visible;
  }
  .hist-map-card {
    flex: none;
  }
  .hist-feed-card {
    min-height: 320px;
  }
  .hist-feed {
    /* keep the feed a scrollable region; without a cap it expands to
       full content height (~1.6k px) inside the page-level scroller */
    max-height: 60vh;
  }
}

@media (prefers-reduced-motion: reduce) {
  .hist-stats {
    animation: none;
  }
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

.history-detail-icon {
  color: var(--text-muted);
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0.5;
}

.history-detail-msg {
  font-size: 12px;
  color: var(--text-muted);
  line-height: 1.6;
  max-width: 220px;
}
</style>
