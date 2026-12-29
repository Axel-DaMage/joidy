<script lang="ts">
  /**
   * Year view (#1658): 12 mini-months; day cells carry a productivity dot.
   * Clicking a day selects it and jumps into month view (via onJumpToMonth).
   * #2091: fixed-px day cells (no viewport-scaled aspect-ratio), flat
   * mini-months inside the boxed calendar-card, weekday letter headers and a
   * per-month event count.
   */
  import type { CalendarDayMetrics } from '$lib/api';
  import { miniMonthCells, densityScore, type DayItem } from './types';
  import { t } from 'svelte-i18n';

  const {
    year,
    todayKey,
    selectedDay,
    metricsByDay,
    itemsByDay,
    onSelectDay,
    onJumpToMonth,
  }: {
    year: number;
    todayKey: string;
    selectedDay: string | null;
    metricsByDay: Map<string, CalendarDayMetrics>;
    itemsByDay: Map<string, DayItem[]>;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelectDay: (dayKey: string) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onJumpToMonth: (month: number, dayKey?: string) => void;
  } = $props();

  const MONTHS = Array.from({ length: 12 }, (_, i) => i);
  const WEEKDAYS = Array.from({ length: 7 }, (_, i) => i);

  /** Events + tasks scheduled in `month` (0-based) of the visible year. */
  function monthItemCount(month: number): number {
    const prefix = `${year}-${String(month + 1).padStart(2, '0')}-`;
    let count = 0;
    for (const [key, items] of itemsByDay) {
      if (key.startsWith(prefix)) count += items.length;
    }
    return count;
  }
</script>

<div class="year-grid">
  {#each MONTHS as m (m)}
    <div class="year-month">
      <div class="year-month-head">
        <button class="year-month-title" onclick={() => onJumpToMonth(m)}>
          {$t(`calendar.months.${m}`)}
        </button>
        {#if monthItemCount(m) > 0}
          <span class="year-month-count label"
            >{$t('calendar.yearEvents', { values: { count: monthItemCount(m) } })}</span
          >
        {/if}
      </div>
      <div class="ym-weekdays" aria-hidden="true">
        {#each WEEKDAYS as i (i)}
          <span class="ym-wd label">{$t(`calendar.weekDaysMin.${i}`)}</span>
        {/each}
      </div>
      <div class="year-mini-grid">
        {#each miniMonthCells(year, m) as cell, i (i)}
          {#if cell === null}
            <span class="ym-blank"></span>
          {:else}
            {const density = $derived(densityScore(metricsByDay.get(cell.key)))}
            <button
              class={['ym-day', { today: cell.key === todayKey, selected: cell.key === selectedDay, active: density > 0 }]}
              style={density > 0
                ? `background: color-mix(in srgb, var(--accent) ${Math.round(density * 55 + 8)}%, transparent);`
                : ''}
              title={cell.key}
              onclick={() => onSelectDay(cell.key)}
            >
              {cell.day}
            </button>
          {/if}
        {/each}
      </div>
    </div>
  {/each}
</div>

<style>
  /* Auto-fit keeps mini-months from over-stretching on wide screens (#2091). */
  .year-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(176px, 1fr));
    gap: var(--s4) var(--s3);
    align-content: space-between;
    overflow-y: auto;
    flex: 1;
    min-height: 0;
    padding: 2px;
  }

  /* Flat mini-months: the .calendar-card parent already carries the boxed
     frame — no second border/radius inside it (#2091). */
  .year-month {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
  }

  .year-month-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 6px;
  }

  .year-month-title {
    background: none;
    border: none;
    color: var(--text-primary);
    font-size: 13px;
    font-weight: 600;
    text-transform: capitalize;
    cursor: pointer;
    padding: 2px 4px;
    text-align: left;
    border-radius: var(--r);
  }

  .year-month-title:hover {
    background: var(--hover);
    color: var(--xp);
  }

  .year-month-count {
    font-size: 10px;
    flex-shrink: 0;
  }

  /* Fixed-px 7-col grids centered in the month column: cell size no longer
     scales with viewport width (#2091). */
  .ym-weekdays,
  .year-mini-grid {
    display: grid;
    grid-template-columns: repeat(7, 25px);
    justify-content: center;
    gap: 0;
  }

  .ym-wd {
    text-align: center;
    font-size: 10px;
    line-height: 1.6;
  }

  .ym-day {
    width: 25px;
    height: 25px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-size: 11px;
    cursor: pointer;
    border-radius: 50%;
    padding: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .ym-day.active {
    color: var(--text-primary);
  }

  .ym-day:hover {
    background: var(--hover);
    color: var(--text-primary);
  }

  .ym-day.today {
    color: var(--xp);
    font-weight: 700;
    box-shadow: inset 0 0 0 1px var(--xp);
  }

  .ym-day.selected {
    background: var(--xp) !important;
    color: var(--xp-contrast-text, var(--bg));
    font-weight: 700;
  }
</style>
