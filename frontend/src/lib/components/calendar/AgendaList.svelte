<script lang="ts">
  /**
   * Agenda/schedule view (#1658, rebuilt #2091): a chronological schedule
   * list — leading time column, full-width item rows, empty days collapsed,
   * week group separators, today auto-anchored on mount. Day containers are
   * not interactive (no nested buttons): only item rows and day headers are.
   */
  import type { CalendarDayMetrics, PlanSuggestion } from '$lib/api';
  import type { DayItem } from './types';
  import { addDays, weekDayKeys } from './types';
  import DayBadges from './DayBadges.svelte';
  import DayItemCard from './DayItemCard.svelte';
  import { Sparkles } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { locale } from '$lib/stores/locale';
  import { parseLocalDate } from '$lib/utils/date';
  import { onMount, tick } from 'svelte';

  const {
    days,
    metricsByDay,
    planByDay,
    todayKey,
    selectedDay,
    showMetrics,
    onSelectDay,
    onOpenItem,
    onAcceptSuggestion,
    taskTitle,
  }: {
    days: { date: Date; key: string; items: DayItem[] }[];
    metricsByDay: Map<string, CalendarDayMetrics>;
    planByDay: Map<string, PlanSuggestion[]>;
    todayKey: string;
    selectedDay: string | null;
    showMetrics: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelectDay: (dayKey: string) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpenItem: (item: DayItem) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onAcceptSuggestion: (s: PlanSuggestion) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    taskTitle: (taskId: number) => string;
  } = $props();

  // ── Week grouping + empty-day collapse ───────────────────────────────────
  // Days arrive sorted and consecutive; group them by their Monday key so
  // each group gets one separator header. Days with neither items nor plan
  // suggestions render nothing at all (#2091).
  interface AgendaDay {
    date: Date;
    key: string;
    items: DayItem[];
  }
  interface AgendaWeek {
    weekKey: string;
    days: AgendaDay[];
  }

  const groups = $derived.by(() => {
    const out: AgendaWeek[] = [];
    for (const day of days) {
      if (day.items.length === 0 && (planByDay.get(day.key) ?? []).length === 0) continue;
      const weekKey = weekDayKeys(day.key)[0];
      const last = out[out.length - 1];
      if (last && last.weekKey === weekKey) last.days.push(day);
      else out.push({ weekKey, days: [day] });
    }
    return out;
  });

  const todayWeekKey = $derived(weekDayKeys(todayKey)[0]);
  const nextWeekKey = $derived(addDays(todayWeekKey, 7));

  function weekRange(weekKey: string): string {
    const opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short' };
    return [weekKey, addDays(weekKey, 6)]
      .map((k) => parseLocalDate(k).toLocaleDateString($locale, opts))
      .join(' – ');
  }

  // ── Today anchor: scroll the today's section (or its week header) to the
  // top of the scroller on mount (#2091).
  let scroller: HTMLElement | undefined = $state(undefined);
  onMount(async () => {
    await tick();
    const target =
      scroller?.querySelector(`[data-day="${todayKey}"]`) ??
      scroller?.querySelector(`[data-week="${todayWeekKey}"]`);
    target?.scrollIntoView({ block: 'start' });
  });

  function openItem(dayKey: string, item: DayItem): void {
    // onSelectDay toggles: opening an item must not deselect its day.
    if (dayKey !== selectedDay) onSelectDay(dayKey);
    onOpenItem(item);
  }
</script>

<div class="agenda-view" bind:this={scroller}>
  {#if groups.length === 0}
    <span class="caption agenda-empty">{$t('calendar.noEventsRange')}</span>
  {/if}
  {#each groups as group (group.weekKey)}
    <section class="agenda-week">
      <h3 class="agenda-week-head" data-week={group.weekKey}>
        {#if group.weekKey === todayWeekKey}
          <span>{$t('calendar.thisWeek')}</span>
        {:else if group.weekKey === nextWeekKey}
          <span>{$t('calendar.nextWeek')}</span>
        {/if}
        <span class="label">{weekRange(group.weekKey)}</span>
      </h3>
      {#each group.days as day (day.key)}
        <div
          class={['agenda-day', { today: day.key === todayKey, selected: selectedDay === day.key }]}
          data-day={day.key}
        >
          <button
            class="agenda-day-head"
            onclick={() => onSelectDay(day.key)}
            aria-pressed={selectedDay === day.key}
          >
            <span class="day-num">{day.date.getDate()}</span>
            <span class="label">{day.date.toLocaleDateString($locale, { weekday: 'short' })}</span>
            {#if day.key === todayKey}
              <span class="today-tag label">{$t('calendar.today')}</span>
            {/if}
            {#if showMetrics}
              <DayBadges metrics={metricsByDay.get(day.key)} />
            {/if}
          </button>
          <div class="agenda-items">
            {#each day.items as item (item.id)}
              <DayItemCard {item} onOpen={() => openItem(day.key, item)} />
            {/each}
            {#each planByDay.get(day.key) ?? [] as sugg (sugg.task_id)}
              <button
                class="item-ghost"
                title={sugg.rationale || $t('calendar.planAcceptHint')}
                onclick={() => onAcceptSuggestion(sugg)}
              >
                <span class="agenda-time">{sugg.start_time}</span>
                <Sparkles size={11}  />
                <span class="agenda-title">{taskTitle(sugg.task_id)}</span>
              </button>
            {/each}
          </div>
        </div>
      {/each}
    </section>
  {/each}
</div>

<style>
  .agenda-view {
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding-right: var(--s1);
  }

  .agenda-empty {
    padding: var(--s2) 0;
  }

  .agenda-week-head {
    position: sticky;
    top: 0;
    z-index: 2;
    display: flex;
    align-items: baseline;
    gap: var(--s2);
    margin: 0;
    padding: var(--s1) var(--s1) var(--s2);
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    font-size: 14px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .agenda-day {
    display: grid;
    grid-template-columns: 60px minmax(0, 1fr);
    gap: var(--s2);
    padding: var(--s2) 0;
    border-bottom: 1px solid var(--border-light);
    /* keeps the today anchor clear of the sticky week header */
    scroll-margin-top: 36px;
  }

  .agenda-day-head {
    align-self: start;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    padding: var(--s2) var(--s1);
    border: 1px solid transparent;
    border-radius: var(--r);
    background: transparent;
    cursor: pointer;
  }

  .agenda-day-head:hover {
    background: var(--hover);
  }

  .agenda-day.selected .agenda-day-head {
    border-color: var(--xp);
  }

  .day-num {
    font-family: var(--font-mono);
    font-size: 20px;
    font-weight: 700;
    line-height: 1.1;
    color: var(--text-primary);
  }

  .agenda-day.today .day-num,
  .today-tag {
    color: var(--xp);
  }

  .agenda-items {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    min-width: 0;
  }

  .item-ghost {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s2_5) var(--s3);
    border: 1px dashed var(--accent);
    border-radius: var(--r);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--accent);
    font-size: 13px;
    text-align: left;
    cursor: pointer;
  }

  .agenda-time {
    font-family: var(--font-mono);
    font-size: 11px;
  }

  .agenda-title {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
