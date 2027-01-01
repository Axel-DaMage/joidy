<script lang="ts">
  // "Historial" tab extracted from the /goals page (#1271 slice). The filter
  // states arrive as $bindable props — the page keeps owning their
  // persistence (onMount restore, savePref/patchUserSettings effects and the
  // syncToday midnight rollover); this component owns all render/interaction.
  import {
    Calendar,
    Check,
    X,
    Ban,
    Flame,
    Percent,
    Search,
    ChartColumn,
    History as HistoryIcon,
  } from '$lib/icons';
  import type { Goal } from '$lib/api';
  import { SvelteMap } from 'svelte/reactivity';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import {
    buildHistoryEvents,
    buildHistoryTrend,
    computeHistoryStats,
    daysBeforeKey,
    daysOpen,
    groupHistoryEvents,
    groupHistoryMonths,
    HISTORY_DEFAULT_RANGE,
    HISTORY_RANGE_LABEL_KEYS,
    HISTORY_RANGE_OPTIONS,
    HISTORY_STATE_FILTERS,
    HISTORY_STATE_LABEL_KEYS,
    type HistoryCounts,
    type HistoryEvent,
    type HistoryEventKind,
    type HistoryStateFilter,
  } from '$lib/utils/goalsHistory';
  import { goalPriorityLabel } from '$lib/utils/goalTriage';
  import { parseLocalDate } from '$lib/utils/date';
  import { logger } from '$lib/utils/logger';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import { t } from 'svelte-i18n';
  import { locale } from '$lib/stores/locale';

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
    historyRangeDays: number;
    getGoalColor: (goal: Goal) => string;
    TEMPORALITY_LABELS: Record<string, string>;
    /** Opens the goal editor for a feed event's goal. */
    onOpen: (goal: Goal) => void;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { goals, todayIso, selectedHistoryDate = $bindable(), historyStateFilter = $bindable(), historyRangeDays = $bindable(), getGoalColor, TEMPORALITY_LABELS, onOpen }: Props = $props();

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
  // Each goal contributes at most one feed entry from its terminal state. The
  // heatmap acts as a navigator that scrolls the feed to the picked day.
  const historyEvents: HistoryEvent[] = $derived(buildHistoryEvents(goals));

  const historyRangeStart = $derived(
    historyRangeDays <= 0 ? null : daysBeforeKey(todayIso, historyRangeDays)
  );

  let query = $state('');
  const fold = (s: string) =>
    s
      .normalize('NFD')
      .replace(/\p{Diacritic}/gu, '')
      .toLowerCase();

  // Scoped by period + search. KPIs, trend and chip counts ignore the state
  // filter so they always describe the whole selected period.
  const scopedEvents = $derived.by(() => {
    const q = fold(query.trim());
    return historyEvents.filter(
      (e) =>
        (!historyRangeStart || e.date >= historyRangeStart) && (!q || fold(e.goal.title).includes(q))
    );
  });

  const filteredEvents = $derived(
    scopedEvents.filter((e) => historyStateFilter === 'ALL' || e.kind === historyStateFilter)
  );
  const months = $derived(groupHistoryMonths(groupHistoryEvents(filteredEvents)));
  const stats = $derived(computeHistoryStats(scopedEvents));
  const trend = $derived(buildHistoryTrend(scopedEvents, historyRangeDays, todayIso));
  const trendMax = $derived(
    Math.max(1, ...trend.buckets.map((b) => b.completed + b.failed + b.cancelled))
  );

  const stateCounts: Record<HistoryStateFilter, number> = $derived({
    ALL: scopedEvents.length,
    COMPLETED: stats.completed,
    FAILED: stats.failed,
    CANCELLED: stats.cancelled,
  });

  const filtersActive = $derived(
    historyStateFilter !== 'ALL' || query !== '' || historyRangeDays !== HISTORY_DEFAULT_RANGE
  );

  function clearFilters() {
    historyStateFilter = 'ALL';
    query = '';
    historyRangeDays = HISTORY_DEFAULT_RANGE;
  }

  // A day without outcomes has nothing to highlight; a solid fill on it would
  // read as an outcome.
  const highlightedDate = $derived(
    historyEvents.some((e) => e.date === selectedHistoryDate) ? selectedHistoryDate : null
  );

  /** Picking a day whose events are filtered out widens the filters to show it. */
  function pickDay(date: string) {
    selectedHistoryDate = date;
    if (filteredEvents.some((e) => e.date === date)) return;
    if (!historyEvents.some((e) => e.date === date)) return;
    historyStateFilter = 'ALL';
    query = '';
    if (historyRangeStart && date < historyRangeStart) historyRangeDays = 0;
  }

  let historyFeedEl = $state<HTMLElement | null>(null);

  // Heatmap → feed navigation. Honors prefers-reduced-motion (#1657).
  $effect(() => {
    const el = historyFeedEl;
    const date = selectedHistoryDate;
    if (!el || !date || months.length === 0) return;
    const group = el.querySelector(`[data-hist-date="${date}"]`);
    if (!(group instanceof HTMLElement)) return;
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    group.scrollIntoView({ block: 'nearest', behavior: reduce ? 'auto' : 'smooth' });
  });

  function formatDay(iso: string, options: Intl.DateTimeFormatOptions): string {
    return parseLocalDate(iso).toLocaleDateString($locale, options);
  }

  const bucketLabel = (start: string) =>
    formatDay(
      start,
      trend.unit === 'month' ? { month: 'short', year: '2-digit' } : { day: 'numeric', month: 'short' }
    );

  const KIND_META = {
    COMPLETED: { icon: Check, cls: 'completed', count: 'completed', label: 'goalsPage.completed' },
    FAILED: { icon: X, cls: 'failed', count: 'failed', label: 'goalsPage.failed' },
    CANCELLED: {
      icon: Ban,
      cls: 'cancelled',
      count: 'cancelled',
      label: 'goalsPage.history.cancelled',
    },
  } as const satisfies Record<
    HistoryEventKind,
    { icon: typeof Check; cls: string; count: keyof HistoryCounts; label: string }
  >;
  const KINDS = Object.values(KIND_META);

  const TREND_UNIT_KEYS = {
    day: 'goalsPage.history.trendDay',
    week: 'goalsPage.history.trendWeek',
    month: 'goalsPage.history.trendMonth',
  };

  const kpis = $derived([
    {
      cls: 'rate',
      icon: Percent,
      value: stats.effectiveness === null ? '—' : `${stats.effectiveness}%`,
      label: $t('goalsPage.history.statRate'),
    },
    {
      cls: 'completed',
      icon: Check,
      value: stats.completed,
      label: $t('goalsPage.history.statCompleted'),
    },
    { cls: 'failed', icon: X, value: stats.failed, label: $t('goalsPage.history.statFailed') },
    {
      cls: 'cancelled',
      icon: Ban,
      value: stats.cancelled,
      label: $t('goalsPage.history.statCancelled'),
    },
    {
      cls: 'streak',
      icon: Flame,
      value: $t('goalsPage.history.streakDays', { values: { count: stats.bestStreak } }),
      label: $t('goalsPage.history.statStreak'),
    },
  ]);
</script>

<div class="hist-kpis" role="group" aria-label={$t('goalsPage.history.statsLabel')}>
  {#each kpis as k, i (k.cls)}
    <div class={['hist-kpi', k.cls]} in:rise={{ delay: staggerDelay(i, { step: 30 }) }}>
      <span class="hist-kpi-icon"><k.icon size={16} /></span>
      <span class="hist-kpi-val">{k.value}</span>
      <span class="label">{k.label}</span>
    </div>
  {/each}
</div>

<div class="hist-rail">
  <section class="hist-card">
    <header class="hist-card-head">
      <Calendar size={12} />
      <h3 class="label">{$t('goalsPage.history.calendar')}</h3>
    </header>
    {#if StreakHeatmap}
      <StreakHeatmap
        history={historyData}
        color="var(--success)"
        selectedDate={highlightedDate}
        onSelect={pickDay}
        hideTabs
      />
    {:else if heatmapChunkError}
      <div class="heatmap-chunk-error caption">
        <span>{$t('common.loadFailed')}</span>
        <button class="btn btn-ghost" onclick={loadStreakHeatmap}>{$t('common.retry')}</button>
      </div>
    {:else}
      <!-- Skeleton mirroring the year view (title row + weekday header +
           6×7 aspect-ratio cells): the card keeps its final height while
           the lazy chunk downloads, so the trend chart and feed don't
           jump when the heatmap mounts. -->
      <div class="hp-activity" aria-hidden="true">
        <div class="hp-title"></div>
        <div class="hp-wrap">
          <div class="hp-weekdays">
            {#each { length: 7 } as _, i (i)}<span class="hp-weekday"></span>{/each}
          </div>
          <div class="hp-grid">
            {#each { length: 42 } as _, i (i)}<span class="hp-cell"></span>{/each}
          </div>
        </div>
      </div>
    {/if}
  </section>

  <section class="hist-card hist-trend">
    <header class="hist-card-head">
      <ChartColumn size={12} />
      <h3 class="label">{$t('goalsPage.history.trend')}</h3>
      <span class="hist-head-meta caption">{$t(TREND_UNIT_KEYS[trend.unit])}</span>
    </header>
    <ul class="hist-bars">
      {#each trend.buckets as b (b.start)}
        {const label = $derived(
          $t('goalsPage.history.bucket', { values: { ...b, date: bucketLabel(b.start) } })
        )}
        <li class="hist-bar" title={label}>
          <span class="visually-hidden">{label}</span>
          {#each KINDS as k (k.cls)}
            {#if b[k.count] > 0}
              <span
                class={['hist-bar-seg', k.cls]}
                style:height="{(b[k.count] / trendMax) * 100}%"
                aria-hidden="true"
              ></span>
            {/if}
          {/each}
        </li>
      {/each}
    </ul>
    {#if trend.buckets.length > 1}
      <div class="hist-axis caption" aria-hidden="true">
        <span>{bucketLabel(trend.buckets[0].start)}</span>
        <span>{bucketLabel(trend.buckets[trend.buckets.length - 1].start)}</span>
      </div>
    {/if}
  </section>
</div>

<section class="hist-card hist-feed-card">
  <div class="hist-toolbar">
    <label class="hist-search">
      <Search size={13} />
      <input
        type="text"
        placeholder={$t('goalsPage.history.search')}
        aria-label={$t('goalsPage.history.search')}
        bind:value={query}
      />
      {#if query}
        <button
          type="button"
          onclick={() => (query = '')}
          aria-label={$t('goalsPage.history.clearSearch')}><X size={12} /></button
        >
      {/if}
    </label>

    <div class="segctl hist-seg" role="group" aria-label={$t('goalsPage.history.stateLabel')}>
      {#each HISTORY_STATE_FILTERS as s (s)}
        <button
          class={['segctl-btn', { active: historyStateFilter === s }]}
          aria-pressed={historyStateFilter === s}
          onclick={() => (historyStateFilter = s)}
        >
          {$t(HISTORY_STATE_LABEL_KEYS[s])}
          <span class="hist-seg-count">{stateCounts[s]}</span>
        </button>
      {/each}
    </div>

    <div class="segctl hist-seg" role="group" aria-label={$t('goalsPage.history.rangeLabel')}>
      {#each HISTORY_RANGE_OPTIONS as r (r)}
        <button
          class={['segctl-btn', { active: historyRangeDays === r }]}
          aria-pressed={historyRangeDays === r}
          onclick={() => (historyRangeDays = r)}
        >
          {$t(HISTORY_RANGE_LABEL_KEYS[r])}
        </button>
      {/each}
    </div>

    {#if filtersActive}
      <button class="btn btn-ghost hist-clear" onclick={clearFilters}>
        {$t('goalsPage.history.clear')}
      </button>
    {/if}
  </div>

  <div class="hist-feed" bind:this={historyFeedEl}>
    {#each months as m (m.month)}
      <section>
        <header class="hist-month">
          <h3>{formatDay(`${m.month}-01`, { month: 'long', year: 'numeric' })}</h3>
          {#each KINDS as k (k.cls)}
            {#if m[k.count] > 0}
              <span class={['hist-mini', k.cls]}>
                <k.icon size={11} />{m[k.count]}
                <span class="visually-hidden">{$t(k.label)}</span>
              </span>
            {/if}
          {/each}
        </header>
        {#each m.days as day (day.date)}
          <div
            class={[
              'hist-day',
              { selected: day.date === selectedHistoryDate, today: day.date === todayIso },
            ]}
            data-hist-date={day.date}
          >
            <time class="hist-date" datetime={day.date}>
              <span class="hist-date-num">{parseLocalDate(day.date).getDate()}</span>
              <span class="label">{formatDay(day.date, { weekday: 'short' })}</span>
            </time>
            <div class="hist-items">
              {#each day.items as ev (ev.goal.id)}
                {const kind = $derived(KIND_META[ev.kind])}
                {const open = $derived(daysOpen(ev))}
                <button
                  class="hist-event"
                  style:--goal-color={getGoalColor(ev.goal)}
                  onclick={() => onOpen(ev.goal)}
                >
                  <span class="hist-ev-icon">
                    {#if ev.goal.fail_emoji}
                      <StreakIcon name={ev.goal.fail_emoji} size={16} color={getGoalColor(ev.goal)} />
                    {/if}
                  </span>
                  <span class="hist-ev-text">
                    <span class="hist-ev-title" title={ev.goal.title}>{ev.goal.title}</span>
                    <span class="hist-ev-meta caption">
                      {goalPriorityLabel(ev.goal.priority)} · {TEMPORALITY_LABELS[
                        ev.goal.temporality
                      ] || ev.goal.temporality}{#if open !== null}&nbsp;· {$t(
                          'goalsPage.history.daysOpen',
                          { values: { count: open } }
                        )}{/if}
                    </span>
                  </span>
                  {#if ev.time}<span class="hist-ev-time">{ev.time}</span>{/if}
                  <span class={['hist-ev-status', kind.cls]}>
                    <kind.icon size={12} />{$t(kind.label)}
                  </span>
                </button>
              {/each}
            </div>
          </div>
        {/each}
      </section>
    {:else}
      <div class="hist-empty">
        <HistoryIcon size={36} strokeWidth={1} />
        <span>{$t('goalsPage.history.empty')}</span>
        <span class="caption">{$t('goalsPage.history.emptyHint')}</span>
      </div>
    {/each}
  </div>
</section>

<style>
  /* History tab: KPI strip on top, calendar + pace rail, month timeline.
     The outer .history-layout grid is rendered by the page. */
  .completed {
    --kind: var(--success);
  }
  .failed {
    --kind: var(--error);
  }
  .cancelled {
    --kind: var(--warning);
  }
  .rate {
    --kind: var(--xp);
  }
  .streak {
    --kind: var(--today);
  }

  /* ── KPI strip ── */
  .hist-kpis {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: var(--s3);
  }
  .hist-kpi {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    align-items: center;
    column-gap: var(--s3);
    padding: var(--s3) var(--s4);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }
  .hist-kpi-icon {
    grid-row: span 2;
    display: flex;
    padding: var(--s2);
    border-radius: var(--r);
    color: var(--kind);
    background: color-mix(in srgb, var(--kind) 12%, transparent);
  }
  .hist-kpi-val {
    font-family: var(--font-mono);
    font-size: 22px;
    font-weight: 700;
    line-height: 1.15;
    color: var(--text-primary);
  }
  .hist-kpi .label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* ── Rail ── */
  .hist-rail {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-height: 0;
    overflow-y: auto;
  }
  .hist-card {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    flex-shrink: 0;
    min-width: 0;
    padding: var(--s3);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }
  .hist-card-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-muted);
  }
  .hist-card-head h3 {
    margin: 0;
    font-weight: 700;
  }
  .hist-head-meta {
    margin-left: auto;
  }
  .heatmap-chunk-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding: var(--s5);
  }
  /* Chunk-loading skeleton: mirrors StreakHeatmap's year view metrics —
     .view-title-row (32px), .weekday-row (7 cols, 4px gap, 4px bottom) and
     .day-grid (7 cols, 4px gap, aspect-ratio cells) — so the calendar card
     holds its final height at any rail width and nothing below jumps. */
  .hp-activity {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    width: 100%;
  }
  .hp-title {
    min-height: 32px;
    width: 100%;
    margin-bottom: var(--s2);
  }
  .hp-wrap {
    width: 100%;
    max-width: 560px;
    margin: 0 auto;
  }
  .hp-weekdays {
    display: grid;
    grid-template-columns: repeat(7, 1fr);
    gap: 4px;
    margin-bottom: 4px;
  }
  .hp-weekday {
    /* Real .weekday is an empty-height caption span: 11px font on a
       16.5px line — match it so the skeleton is pixel-exact. */
    height: 16.5px;
  }
  .hp-grid {
    display: grid;
    grid-template-columns: repeat(7, 1fr);
    gap: 4px;
  }
  .hp-cell {
    aspect-ratio: 1;
    border: 1px solid var(--border-light);
    border-radius: calc(var(--r) * 0.6);
    background: var(--elevated);
  }
  .hist-trend {
    flex: 1 0 150px;
  }
  .hist-bars {
    flex: 1;
    min-height: 80px;
    display: flex;
    align-items: stretch;
    gap: 3px;
    margin: 0;
    padding: 0;
    list-style: none;
    border-bottom: 1px solid var(--border);
  }
  .hist-bar {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column-reverse;
    gap: 1px;
    transition: background var(--t-fast);
  }
  .hist-bar:hover {
    background: var(--hover);
  }
  .hist-bar-seg {
    background: color-mix(in srgb, var(--kind) 75%, transparent);
    border-radius: 1px;
  }
  .hist-axis {
    display: flex;
    justify-content: space-between;
  }

  /* ── Toolbar ── */
  .hist-feed-card {
    flex-shrink: 1;
    min-height: 0;
    overflow: hidden;
  }
  .hist-toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s2);
  }
  .hist-search {
    flex: 1 1 180px;
    display: flex;
    align-items: center;
    gap: var(--s2);
    height: 32px;
    padding: 0 var(--s2_5);
    color: var(--text-muted);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }
  .hist-search:focus-within {
    border-color: var(--accent-border);
  }
  .hist-search input {
    flex: 1;
    min-width: 0;
    font-size: 12px;
    color: var(--text-primary);
    background: none;
    border: none;
    outline: none;
  }
  .hist-search button {
    display: flex;
    padding: var(--s1);
    color: inherit;
    background: none;
    border: none;
    cursor: pointer;
  }
  /* Filter chip groups — shared .segctl chrome; only the count badge
     stays local. */
  .hist-seg-count {
    font-family: var(--font-mono);
    font-size: 10px;
    opacity: 0.7;
  }
  .hist-clear {
    height: 32px;
    font-size: 12px;
  }

  /* ── Timeline ── */
  .hist-feed {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }
  .hist-month {
    position: sticky;
    top: 0;
    z-index: 1;
    display: flex;
    align-items: center;
    gap: var(--s3);
    padding: var(--s2) var(--s2);
    background: var(--surface);
    border-bottom: 1px solid var(--border);
  }
  .hist-month h3 {
    margin: 0 auto 0 0;
    font-size: 14px;
    font-weight: 600;
    color: var(--text-primary);
  }
  .hist-month h3::first-letter {
    text-transform: uppercase;
  }
  .hist-mini {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--kind);
  }
  .hist-day {
    display: grid;
    grid-template-columns: 52px minmax(0, 1fr);
    gap: var(--s2);
    padding: var(--s1_5) 0;
    /* keeps scrollIntoView clear of the sticky month header */
    scroll-margin-top: 44px;
    border-bottom: 1px solid var(--border-light);
  }
  .hist-day.selected {
    background: color-mix(in srgb, var(--link) 7%, transparent);
  }
  .hist-date {
    display: flex;
    flex-direction: column;
    align-items: center;
    padding-top: var(--s1_5);
  }
  .hist-date-num {
    font-family: var(--font-mono);
    font-size: 18px;
    font-weight: 700;
    line-height: 1.1;
    color: var(--text-primary);
  }
  .hist-day.today .hist-date-num {
    color: var(--today);
  }
  .hist-items {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .hist-event {
    display: flex;
    align-items: center;
    gap: var(--s3);
    width: 100%;
    padding: var(--s1_5) var(--s2);
    text-align: left;
    background: none;
    border: none;
    border-radius: var(--r);
    cursor: pointer;
    transition: background var(--t-fast);
  }
  .hist-event:hover {
    background: var(--hover);
  }
  .hist-ev-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    width: 32px;
    height: 32px;
    font-size: 16px;
    background: color-mix(in srgb, var(--goal-color) 16%, transparent);
    border: 1px solid color-mix(in srgb, var(--goal-color) 35%, transparent);
    border-radius: var(--r);
  }
  .hist-ev-text {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .hist-ev-title,
  .hist-ev-meta {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .hist-ev-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
  }
  .hist-ev-time {
    flex-shrink: 0;
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-muted);
  }
  .hist-ev-status {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: var(--s1);
    flex-shrink: 0;
    min-width: 104px;
    padding: 3px var(--s2);
    font-size: 11px;
    color: var(--kind);
    background: color-mix(in srgb, var(--kind) 10%, transparent);
    border-radius: var(--r);
  }
  .hist-empty {
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    padding: var(--s5);
    text-align: center;
    font-size: 13px;
    color: var(--text-muted);
  }

  @media (max-width: 900px) {
    .hist-kpis {
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      flex-shrink: 0;
    }
    .hist-rail {
      flex-shrink: 0;
      overflow: visible;
    }
    .hist-feed-card {
      flex-shrink: 0;
    }
    .hist-feed {
      min-height: 320px;
      max-height: 70vh;
    }
    .hist-seg {
      max-width: 100%;
    }
    .hist-ev-time {
      display: none;
    }
    .hist-ev-status {
      min-width: 0;
    }
  }
</style>
