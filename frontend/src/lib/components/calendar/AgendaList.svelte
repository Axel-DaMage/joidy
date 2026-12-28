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
  import { Lock, Repeat, Sparkles } from '$lib/icons';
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

  function priorityClass(item: DayItem): string {
    if (item.kind !== 'task') return '';
    return `prio prio-${item.task.priority.toLowerCase()}`;
  }

  const pad2 = (n: number): string => String(n).padStart(2, '0');
  const hhmm = (min: number): string => `${pad2(Math.floor(min / 60))}:${pad2(min % 60)}`;

  /** Leading time column: "HH:MM", "HH:MM–HH:MM" when an end is known, or "All day". */
  function timeLabel(item: DayItem): string {
    if (item.allDay || item.time === null) return $t('calendar.allDay');
    const end = item.endMin !== null && item.startMin !== null && item.endMin > item.startMin
      ? `–${hhmm(item.endMin)}`
      : '';
    // 24h like the end time: item.time is locale-formatted for Google events.
    return `${item.startMin !== null ? hhmm(item.startMin) : item.time}${end}`;
  }

  /** Duration caption ("45m", "1h30m") when the item has a real end. */
  function durationLabel(item: DayItem): string | null {
    if (item.startMin === null || item.endMin === null || item.endMin <= item.startMin) return null;
    const d = item.endMin - item.startMin;
    const h = Math.floor(d / 60);
    const m = d % 60;
    return h > 0 ? (m > 0 ? `${h}h${m}m` : `${h}h`) : `${m}m`;
  }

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

  /** Mono micro-label per separator: "This week" / "Next week" or a date range. */
  function weekLabel(weekKey: string): string {
    if (weekKey === todayWeekKey) return $t('calendar.thisWeek');
    if (weekKey === nextWeekKey) return $t('calendar.nextWeek');
    const opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short' };
    return `${parseLocalDate(weekKey).toLocaleDateString($locale, opts)} – ${parseLocalDate(addDays(weekKey, 6)).toLocaleDateString($locale, opts)}`;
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
    onSelectDay(dayKey);
    onOpenItem(item);
  }
</script>

<div class="agenda-view" bind:this={scroller}>
  {#if groups.length === 0}
    <span class="caption agenda-empty">{$t('calendar.noEventsRange')}</span>
  {/if}
  {#each groups as group (group.weekKey)}
    <section class="agenda-week">
      <h3 class="agenda-week-head label" data-week={group.weekKey}>{weekLabel(group.weekKey)}</h3>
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
            <span class="day-label">
              {day.date.toLocaleDateString($locale, {
                weekday: 'short',
                day: 'numeric',
                month: 'short',
              })}
            </span>
            {#if day.key === todayKey}
              <span class="today-tag label">{$t('calendar.today')}</span>
            {/if}
            {#if showMetrics}
              <DayBadges metrics={metricsByDay.get(day.key)} />
            {/if}
          </button>
          <div class="agenda-items">
            {#each day.items as item (item.id)}
              <button
                class={['agenda-item', priorityClass(item), { done: item.kind === 'task' && item.task.done }]}
                title={item.location ? `${item.label} · ${item.location}` : item.label}
                onclick={() => openItem(day.key, item)}
              >
                <span class="agenda-time">{timeLabel(item)}</span>
                {#if item.kind === 'google'}
                  <Lock size={11} class="item-icon" />
                {:else}
                  <span class="priority-dot {priorityClass(item)}"></span>
                  {#if item.task.recurrence !== 'NONE'}<Repeat size={11} class="item-icon" />{/if}
                {/if}
                <span class="agenda-title">{item.label}</span>
                {#if durationLabel(item) || item.location}
                  <span class="agenda-meta caption"
                    >{[durationLabel(item), item.location].filter(Boolean).join(' · ')}</span
                  >
                {/if}
              </button>
            {/each}
            {#each planByDay.get(day.key) ?? [] as sugg (sugg.task_id)}
              <button
                class="agenda-item item-ghost"
                title={sugg.rationale || $t('calendar.planAcceptHint')}
                onclick={(e) => {
                  e.stopPropagation();
                  onAcceptSuggestion(sugg);
                }}
              >
                <span class="agenda-time">{sugg.start_time}</span>
                <Sparkles size={11} class="item-icon" />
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
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding-right: 4px;
  }

  .agenda-empty {
    font-style: italic;
    opacity: 0.6;
    padding: var(--s2) 0;
  }

  .agenda-week + .agenda-week {
    margin-top: var(--s2);
  }

  .agenda-week-head {
    margin: 0;
    padding: var(--s1) 6px;
    font-size: 10px;
  }

  /* Hairline divider between days — flat list, no boxed rows (#2091). */
  .agenda-day + .agenda-day {
    border-top: 1px solid color-mix(in srgb, var(--border) 55%, transparent);
  }

  .agenda-day-head {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 4px 6px;
    border: none;
    border-radius: calc(var(--r) * 0.6);
    background: transparent;
    color: var(--text-primary);
    cursor: pointer;
    text-align: left;
    margin-top: 2px;
  }

  .agenda-day-head:hover {
    background: var(--hover);
  }

  .day-label {
    font-size: 13px;
    font-weight: 600;
    text-transform: capitalize;
  }

  .agenda-day.today .day-label,
  .today-tag {
    color: var(--xp);
  }

  .today-tag {
    font-size: 9px;
  }

  .agenda-day.selected .agenda-day-head {
    box-shadow: inset 0 0 0 1px var(--xp);
  }

  .agenda-items {
    display: flex;
    flex-direction: column;
    padding-bottom: 2px;
  }

  /* Schedule row: fixed leading time column + title + quiet meta (#2091). */
  .agenda-item {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 8px;
    border: none;
    border-radius: calc(var(--r) * 0.6);
    background: transparent;
    color: var(--text-primary);
    font-size: 13px;
    cursor: pointer;
    text-align: left;
    transition: background var(--t-fast) ease;
  }

  .agenda-item:hover {
    background: var(--hover);
  }

  .agenda-item.done {
    opacity: 0.55;
  }

  .agenda-item.done .agenda-title {
    text-decoration: line-through;
  }

  .agenda-time {
    width: 96px;
    flex-shrink: 0;
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .agenda-title {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .agenda-meta {
    flex-shrink: 0;
    max-width: 40%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .item-icon {
    flex-shrink: 0;
    opacity: 0.6;
  }

  .priority-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    flex-shrink: 0;
    background: currentColor;
  }

  .prio-low {
    color: var(--text-muted);
  }
  .prio-medium {
    color: var(--xp-text);
  }
  .prio-high {
    color: var(--warning);
  }
  .prio-urgent {
    color: var(--error);
  }

  .item-ghost {
    border: 1px dashed var(--accent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--accent);
    margin: 1px 8px;
    width: calc(100% - 16px);
  }
</style>
