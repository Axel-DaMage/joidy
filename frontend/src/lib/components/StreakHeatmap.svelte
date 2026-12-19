<script lang="ts">
  /**
   * Streak/history heatmap — styled on the calendar component family (#1658).
   * Renders check-in history (streak days, not events) using the shared
   * calendar visual language: the MonthGrid day-cell shape (`gap: 4px`,
   * `calc(var(--r) * 0.6)` rounded cells, transparent base, 1px border for
   * today/target), MiniMonth-style nav buttons, `calendar.weekDays`/
   * `calendar.months` i18n labels and `popIn` staggered entrances.
   * Grid math is shared via `./calendar/types` (`monthCells`, `weekDayKeys`).
   * States keep their streak semantics: checked → accent-tinted cell,
   * failed → error-tinted cell, selected → solid accent fill.
   */
  import type { StreakDay } from '$lib/api';
  import { getLocale } from '$lib/stores/locale';
  import { loadPref, savePref } from '$lib/utils/persistedState';
  import { monthCells, weekDayKeys, type GridCell } from './calendar/types';
  import { popIn, staggerDelay } from '$lib/utils/motion';
  import { ChevronLeft, ChevronRight } from '$lib/icons';
    import { t } from 'svelte-i18n';

  const {
    history = [],
    color = '#c8a96e',
    startDate = null,
    targetDate = null,
    /** ISO date string currently highlighted by the parent */
    selectedDate = null,
    onSelect = () => {},
    /** allow navigating N months into the future (0 = only up to current month) */
    maxFutureMonths = 0,
    /** If true, hide the view selection tabs */
    hideTabs = false,
  }: {
    history?: StreakDay[];
    color?: string;
    startDate?: string | null;
    targetDate?: string | null;
    selectedDate?: string | null;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect?: (date: string) => void;
    maxFutureMonths?: number;
    hideTabs?: boolean;
  } = $props();

  type ViewMode = 'week' | 'month' | 'year';

  function getInitialView(): ViewMode {
    // Device-level view pref (#1673); migrates the legacy `goals.historyView`
    // raw-string key on first read.
    return loadPref<ViewMode>('goals', 'historyView', 'year', {
      legacyKey: 'goals.historyView',
      isValid: (v) => v === 'week' || v === 'month' || v === 'year',
    });
  }

  let view: ViewMode = $state(getInitialView());

  $effect(() => {
    if (view) savePref('goals', 'historyView', view);
  });

  const today = new Date();

  function localIso(date: Date) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, '0');
    const day = String(date.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
  }

  const todayIso = localIso(today);

  function parseLocalIso(s: string) {
    const [y, m, d] = s.split('-').map(Number);
    return new Date(y, m - 1, d);
  }

  const targetIso = $derived(targetDate || null);

  const dayDataMap = $derived.by(() => {
    // Plain Map/Date, NOT SvelteMap/SvelteDate (#1901): these are built and
    // mutated inside this derivation, so they need no reactivity — with the
    // reactive classes the cursor.setDate()/newMap.set() writes invalidated
    // the very derived that read them, re-rendering the grids on every tick
    // until the tab died.
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- intentional (#1901): reactive SvelteMap/SvelteDate mutated inside this derivation self-invalidate it and re-render the grids on every tick
    const newMap = new Map<string, StreakDay & { failed?: boolean }>();
    for (const item of history) {
      if (item.checked || (item as StreakDay & { failed?: boolean }).failed) newMap.set(item.date, item);
    }

    // Infer "assumed" activity for the untracked period: a streak whose
    // start_date predates its first real check-in shows that span as done.
    // The inference only covers dates BEFORE the earliest recorded day (or
    // up to today when there are no records at all), so real misses inside
    // the tracked window still show as gaps and the first check-in no longer
    // wipes the inferred past (#1503).
    if (startDate) {
      const start = parseLocalIso(startDate);
      let firstRecorded: Date | null = null;
      for (const key of newMap.keys()) {
        const d = parseLocalIso(key);
        if (!Number.isNaN(d.getTime()) && (!firstRecorded || d < firstRecorded)) {
          firstRecorded = d;
        }
      }
      const end = firstRecorded
        ? new Date(firstRecorded.getFullYear(), firstRecorded.getMonth(), firstRecorded.getDate() - 1)
        : new Date(today.getFullYear(), today.getMonth(), today.getDate());
      if (!Number.isNaN(start.getTime()) && start <= end) {
        // eslint-disable-next-line svelte/prefer-svelte-reactivity -- intentional (#1901): see newMap above
        const cursor = new Date(start);
        while (cursor <= end) {
          const iso = localIso(cursor);
          if (!newMap.has(iso)) newMap.set(iso, { date: iso, checked: true });
          cursor.setDate(cursor.getDate() + 1);
        }
      }
    }
    return newMap;
  });

  const currentMonthStart = new Date(today.getFullYear(), today.getMonth(), 1);
  const minYearMonth = new Date(today.getFullYear(), today.getMonth() - 12, 1);
  let yearCursor = $state(new Date(today.getFullYear(), today.getMonth(), 1));

  function monthKey(date: Date) {
    return date.getFullYear() * 12 + date.getMonth();
  }

  interface HeatCell {
    key: string;
    day: number;
    inMonth: boolean;
    checked: boolean;
    failed: boolean;
    isToday: boolean;
    isTarget: boolean;
    isSelected: boolean;
  }

  function toHeatCell(cell: GridCell, dataMap: Map<string, StreakDay & { failed?: boolean }>): HeatCell {
    const data = dataMap.get(cell.key);
    return {
      key: cell.key,
      day: cell.day,
      inMonth: cell.inMonth,
      checked: data ? !!data.checked : false,
      failed: data ? !!data.failed : false,
      isToday: cell.key === todayIso,
      isTarget: cell.key === targetIso,
      isSelected: cell.key === selectedDate,
    };
  }

  function shiftYearMonth(offset: number) {
    const nextCursor = new Date(yearCursor.getFullYear(), yearCursor.getMonth() + offset, 1);
    if (monthKey(nextCursor) < monthKey(minYearMonth)) return;

    const maxFuture = maxFutureMonths && !Number.isNaN(maxFutureMonths) ? maxFutureMonths : 0;
    if (monthKey(nextCursor) > monthKey(currentMonthStart) + maxFuture) return;

    yearCursor = nextCursor;
  }

  function handleYearKeyboardNav(event: KeyboardEvent) {
    if (view !== 'year') return;
    const target = event.target as HTMLElement | null;
    const tag = target?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable)
      return;
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      shiftYearMonth(-1);
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      shiftYearMonth(1);
    }
  }

  function selectDay(key: string) {
    if (!key) return;
    onSelect(key);
  }

  /**
   * Accessible text alternative for a heatmap cell (#1309, WCAG 1.4.1):
   * a localized date plus its state in words, so the status is not
   * conveyed by color alone. Reused for `aria-label` and `title`.
   */
  function cellLabel(cell: HeatCell): string {
    if (!cell.key) return '';
    const dateStr = parseLocalIso(cell.key).toLocaleDateString(getLocale(), {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
      year: 'numeric',
    });
    const states: string[] = [];
    if (cell.isToday) states.push($t('streakHeatmap.dayToday'));
    if (cell.checked) states.push($t('streakHeatmap.dayChecked'));
    else if (cell.failed) states.push($t('streakHeatmap.dayFailed'));
    if (cell.isTarget) states.push($t('streakHeatmap.dayTarget'));
    if (cell.isSelected) states.push($t('streakHeatmap.daySelected'));
    if (states.length === 0) states.push($t('streakHeatmap.dayNoRecord'));
    return `${dateStr} — ${states.join(', ')}`;
  }

  // Current week (Mon–Sun), current month and the navigable month all reuse
  // the shared calendar grid helpers so cell shape/rhythm matches MonthGrid.
  const weekCells = $derived(
    weekDayKeys(todayIso).map((key) =>
      toHeatCell({ key, day: parseLocalIso(key).getDate(), inMonth: true }, dayDataMap)
    )
  );
  const monthViewCells = $derived(
    monthCells(today.getFullYear(), today.getMonth()).map((c) => toHeatCell(c, dayDataMap))
  );
  const cursorCells = $derived(
    monthCells(yearCursor.getFullYear(), yearCursor.getMonth()).map((c) =>
      toHeatCell(c, dayDataMap)
    )
  );
  const canGoPrev = $derived(monthKey(yearCursor) > monthKey(minYearMonth));
  const canGoNext = $derived.by(() => {
    if (maxFutureMonths && !Number.isNaN(maxFutureMonths)) {
      return monthKey(yearCursor) < monthKey(currentMonthStart) + Math.max(0, maxFutureMonths);
    }
    return monthKey(yearCursor) < monthKey(currentMonthStart);
  });
</script>

<svelte:window onkeydown={handleYearKeyboardNav} />

{#snippet dayGrid(cells: HeatCell[])}
  <div class="day-grid">
    {#each cells as cell, i (cell.key)}
      <button
        class="day-cell"
        class:out={!cell.inMonth}
        class:checked={cell.checked}
        class:failed={cell.failed}
        class:today={cell.isToday}
        class:target={cell.isTarget}
        class:selected={cell.isSelected}
        in:popIn={{ delay: staggerDelay(i, { step: 8, max: 340 }), duration: 300 }}
        onclick={() => selectDay(cell.key)}
        title={cellLabel(cell)}
        aria-label={cellLabel(cell)}
        aria-pressed={cell.isSelected}
        aria-current={cell.isToday ? 'date' : undefined}
      >
        <span class="day-num">{cell.day}</span>
      </button>
    {/each}
  </div>
{/snippet}

<div class="activity" style="--ac: {color};">
  {#if !hideTabs}
    <div class="tabs" role="tablist" aria-label={$t('streakHeatmap.viewTabs')}>
      <button
        class="tab"
        class:on={view === 'week'}
        role="tab"
        aria-selected={view === 'week'}
        onclick={() => (view = 'week')}
        >{$t('streakHeatmap.week')}</button
      >
      <button
        class="tab"
        class:on={view === 'month'}
        role="tab"
        aria-selected={view === 'month'}
        onclick={() => (view = 'month')}
        >{$t('streakHeatmap.month')}</button
      >
      <button
        class="tab"
        class:on={view === 'year'}
        role="tab"
        aria-selected={view === 'year'}
        onclick={() => (view = 'year')}
        >{$t('streakHeatmap.year')}</button
      >
    </div>
  {/if}

  <div class="view-title-row" aria-live="polite">
    {#if view === 'week'}
      <span class="title">{$t('streakHeatmap.currentWeek')}</span>
    {:else if view === 'month'}
      <span class="title">{$t(`calendar.months.${today.getMonth()}`)}</span>
    {:else}
      <button
        class="mini-nav"
        onclick={() => shiftYearMonth(-1)}
        disabled={!canGoPrev}
        aria-label={$t('streakHeatmap.prevYear')}
      >
        <ChevronLeft size={12} />
      </button>
      <span class="title"
        >{$t(`calendar.months.${yearCursor.getMonth()}`)} {yearCursor.getFullYear()}</span
      >
      <button
        class="mini-nav"
        onclick={() => shiftYearMonth(1)}
        disabled={!canGoNext}
        aria-label={$t('streakHeatmap.nextYear')}
      >
        <ChevronRight size={12} />
      </button>
    {/if}
  </div>

  <div class="view-area">
    {#if view === 'week'}
      <div class="grid-wrap">
        <div class="weekday-row">
          {#each [0, 1, 2, 3, 4, 5, 6] as i (i)}
            <span class="weekday caption">{$t(`calendar.weekDays.${i}`)}</span>
          {/each}
        </div>
        {@render dayGrid(weekCells)}
      </div>
    {:else if view === 'month'}
      <div class="grid-wrap">
        <div class="weekday-row">
          {#each [0, 1, 2, 3, 4, 5, 6] as i (i)}
            <span class="weekday caption">{$t(`calendar.weekDays.${i}`)}</span>
          {/each}
        </div>
        {@render dayGrid(monthViewCells)}
      </div>
    {:else}
      <div class="grid-wrap">
        <div class="weekday-row">
          {#each [0, 1, 2, 3, 4, 5, 6] as i (i)}
            <span class="weekday caption">{$t(`calendar.weekDays.${i}`)}</span>
          {/each}
        </div>
        {@render dayGrid(cursorCells)}
      </div>
    {/if}
  </div>
</div>

<style>
  .activity {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    width: 100%;
    flex: 1;
    min-height: 0;
  }

  /* ── View tabs ── */
  .tabs {
    display: flex;
    gap: 3px;
    background: var(--elevated);
    border-radius: var(--r);
    padding: 3px;
  }

  .tab {
    padding: var(--s1) var(--s3);
    font-size: 11px;
    font-family: var(--font-mono);
    background: none;
    border: none;
    color: var(--text-disabled);
    cursor: pointer;
    border-radius: var(--r-sm);
    transition:
      color var(--t-normal),
      background var(--t-normal);
    letter-spacing: 0.04em;
  }

  .tab:hover {
    color: var(--text-muted);
  }

  .tab.on {
    background: var(--surface);
    color: var(--ac);
  }

  .view-area {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    flex: 1;
    width: 100%;
    min-height: 0;
    max-width: 620px;
    margin: 0 auto;
  }

  /* ── Title row + month nav (MiniMonth pattern) ── */
  .view-title-row {
    min-height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s3);
    width: 100%;
    margin-bottom: var(--s2);
  }

  .title {
    font-size: 11px;
    font-weight: 600;
    text-transform: capitalize;
    color: var(--text-primary);
  }

  .mini-nav {
    background: none;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    padding: 2px;
    display: flex;
    align-items: center;
    border-radius: var(--r);
    transition:
      color var(--t-normal),
      background var(--t-normal);
  }

  .mini-nav:hover:not(:disabled) {
    color: var(--text-primary);
    background: var(--hover);
  }

  .mini-nav:disabled {
    opacity: 0.2;
    cursor: not-allowed;
    color: var(--text-disabled);
  }

  /* ── Weekday header (MonthGrid pattern) ── */
  .grid-wrap {
    width: 100%;
    max-width: 560px;
    margin: 0 auto;
  }

  .weekday-row {
    display: grid;
    grid-template-columns: repeat(7, 1fr);
    gap: 4px;
    margin-bottom: 4px;
  }

  .weekday {
    text-align: center;
    font-size: 11px;
  }

  /* ── Day grid (MonthGrid day-cell language) ── */
  .day-grid {
    display: grid;
    grid-template-columns: repeat(7, 1fr);
    gap: 4px;
    width: 100%;
  }

  .day-cell {
    position: relative;
    aspect-ratio: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid transparent;
    border-radius: calc(var(--r) * 0.6);
    background: transparent;
    color: var(--text-primary);
    cursor: pointer;
    padding: 0;
    transition:
      background var(--t-normal),
      border-color var(--t-normal),
      color var(--t-normal),
      filter var(--t-normal);
  }

  .day-cell:hover {
    background: var(--hover);
  }

  .day-cell.out {
    color: var(--text-muted);
    opacity: 0.5;
  }

  .day-num {
    font-size: 12px;
  }

  /* checked → accent density tint (YearGrid `active` / heatmap levels) */
  .day-cell.checked {
    background: color-mix(in srgb, var(--ac) 42%, transparent);
  }
  .day-cell.checked:hover {
    background: color-mix(in srgb, var(--ac) 55%, transparent);
  }
  .day-cell.checked .day-num {
    font-weight: 600;
  }

  .day-cell.failed:not(.checked) {
    background: color-mix(in srgb, var(--error) 22%, transparent);
  }
  .day-cell.failed:not(.checked):hover {
    background: color-mix(in srgb, var(--error) 32%, transparent);
  }
  .day-cell.failed:not(.checked) .day-num {
    color: var(--error);
    font-weight: 600;
  }

  .day-cell.today {
    border-color: var(--today);
    background: color-mix(in srgb, var(--today) 12%, transparent);
  }
  .day-cell.today .day-num {
    color: var(--today);
    font-weight: 700;
  }
  .day-cell.today.checked {
    background: color-mix(in srgb, var(--ac) 42%, transparent);
  }
  .day-cell.today.checked:hover {
    background: color-mix(in srgb, var(--ac) 55%, transparent);
  }

  .day-cell.target {
    border-color: var(--target);
  }
  .day-cell.target .day-num {
    color: var(--target);
    font-weight: 700;
  }

  /* selected → solid accent fill (MonthGrid `.day-cell.selected` treatment) */
  .day-cell.selected {
    background: var(--ac);
    color: var(--bg);
  }
  .day-cell.selected .day-num {
    color: var(--bg);
    font-weight: 700;
  }
  .day-cell.selected:hover {
    background: var(--ac);
    filter: brightness(1.12);
  }
  .day-cell.selected.today {
    border-color: var(--today);
  }

  /* ── Target-date marker ─────────────────────────────────────────────── */
  .day-cell.target::after {
    content: '◆';
    position: absolute;
    bottom: 3px;
    right: 4px;
    font-size: 7px;
    font-family: var(--font-mono);
    font-weight: 700;
    line-height: 1;
    color: var(--target);
    pointer-events: none;
  }

  .day-cell.selected.target::after {
    color: var(--bg);
  }

  @media (max-width: 480px) {
    .day-num {
      font-size: 11px;
    }
    .view-title-row {
      gap: var(--s3);
    }
    .tab {
      padding: var(--s1) var(--s2_5);
      font-size: 10px;
    }
  }
</style>
