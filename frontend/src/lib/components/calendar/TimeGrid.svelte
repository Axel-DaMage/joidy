<script lang="ts">
  /**
   * Timed day/week grid (#1658): Google-Calendar-style hour ruler with
   * positioned event blocks. `columns` holds the day keys — one for day
   * view, seven for week view. All-day / timeless items live in the top
   * strip; timed items are absolutely positioned inside each column.
   */
  import type { CalendarDayMetrics, CalendarTask, PlanSuggestion } from '$lib/api';
  import type { DayItem, DropTime } from './types';
  import { DAY_MINUTES, dropTimeAt, itemTimeRange, layoutTimedItems } from './types';
  import DayBadges from './DayBadges.svelte';
  import { Lock, Repeat, Sparkles } from '$lib/icons';
      import { t } from 'svelte-i18n';

  const HOURS = Array.from({ length: 24 }, (_, i) => i);
  const HOUR_PX = 44;

  const {
    columns,
    itemsByDay,
    metricsByDay,
    planByDay,
    todayKey,
    selectedDay,
    dropTargetKey,
    draggedTaskId,
    draggedTask,
    showMetrics,
    compact = false,
    showHeader = true,
    onSelectDay,
    onOpenItem,
    onTaskDragStart,
    onTaskDragEnd,
    onCellDragOver,
    onCellDragLeave,
    onCellDrop,
    onAcceptSuggestion,
    taskTitle,
  }: {
    columns: { key: string; label: string; sublabel?: string }[];
    itemsByDay: Map<string, DayItem[]>;
    metricsByDay: Map<string, CalendarDayMetrics>;
    planByDay: Map<string, PlanSuggestion[]>;
    todayKey: string;
    selectedDay: string | null;
    dropTargetKey: string | null;
    draggedTaskId: number | null;
    /** In-flight task; its duration sizes the drop preview. */
    draggedTask: CalendarTask | null;
    showMetrics: boolean;
    compact?: boolean;
    /** Hide the day-label header row (single-column day view repeats the
     * toolbar's range label). */
    showHeader?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelectDay: (dayKey: string) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpenItem: (item: DayItem) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTaskDragStart: (e: DragEvent, task: CalendarTask) => void;
    onTaskDragEnd: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCellDragOver: (e: DragEvent, dayKey: string) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCellDragLeave: (dayKey: string) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCellDrop: (e: DragEvent, dayKey: string, time?: DropTime) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onAcceptSuggestion: (s: PlanSuggestion) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    taskTitle: (taskId: number) => string;
  } = $props();

  function split(items: DayItem[]): { allDay: DayItem[]; timed: DayItem[] } {
    return {
      allDay: items.filter((i) => i.allDay || i.startMin === null),
      timed: items.filter((i) => !i.allDay && i.startMin !== null),
    };
  }

  // Where inside the block it was grabbed, so its top edge (not the pointer)
  // lands on the slot. Cards dragged from outside have no block: half a snap
  // step makes them take the quarter-hour the pointer is in.
  const OUTSIDE_GRAB_MIN = 7.5;
  let grabMin = OUTSIDE_GRAB_MIN;
  let preview = $state<{ start: string; end: string | null } | null>(null);

  const minutesIn = (column: HTMLElement, y: number): number => {
    const rect = column.getBoundingClientRect();
    return ((y - rect.top) / rect.height) * DAY_MINUTES;
  };

  function blockDragStart(e: DragEvent & { currentTarget: HTMLElement }, item: DayItem): void {
    if (item.kind !== 'task') return;
    const column = e.currentTarget.closest<HTMLElement>('.tg-col');
    if (column) {
      grabMin = minutesIn(column, e.clientY) - minutesIn(column, e.currentTarget.getBoundingClientRect().top);
    }
    onTaskDragStart(e, item.task);
  }

  function blockDragEnd(): void {
    grabMin = OUTSIDE_GRAB_MIN;
    onTaskDragEnd();
  }

  const slotAt = (e: DragEvent & { currentTarget: HTMLElement }) =>
    dropTimeAt(minutesIn(e.currentTarget, e.clientY) - grabMin, draggedTask);

  /** dragleave also fires when crossing child blocks; only a real exit counts. */
  function dragLeave(e: DragEvent & { currentTarget: HTMLElement }, key: string): void {
    if (e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget)) return;
    preview = null;
    onCellDragLeave(key);
  }

  const toMinutes = (time: string): number => Number(time.slice(0, 2)) * 60 + Number(time.slice(3, 5));

  function previewStyle(slot: { start: string; end: string | null }): string {
    const start = toMinutes(slot.start);
    const end = slot.end ? toMinutes(slot.end) : Math.min(start + 60, DAY_MINUTES);
    return `top:${(start / DAY_MINUTES) * 100}%;height:${((end - start) / DAY_MINUTES) * 100}%;`;
  }

  function blockStyle(item: DayItem, lane: number, lanes: number): string {
    const start = Math.max(0, Math.min(DAY_MINUTES - 15, item.startMin ?? 0));
    const end = item.endMin !== null && item.endMin > start ? item.endMin : start + 60;
    const top = (start / DAY_MINUTES) * 100;
    const height = Math.max(((Math.min(end, DAY_MINUTES) - start) / DAY_MINUTES) * 100, 1.4);
    const width = 100 / lanes;
    const color = item.color ? `border-left-color: ${item.color};` : '';
    return `top:${top}%;height:${height}%;left:calc(${lane * width}% + 2px);width:calc(${width}% - 4px);right:auto;${color}`;
  }

  function priorityClass(item: DayItem): string {
    if (item.kind !== 'task') return '';
    return `prio-${item.task.priority.toLowerCase()}`;
  }
</script>

<div class={['time-grid', { compact }]}>
  {#if showHeader}
    <div class="tg-header" style="grid-template-columns: 40px repeat({columns.length}, 1fr);">
    <span class="tg-gutter"></span>
    {#each columns as col (col.key)}
      <button
        class={['tg-col-head', { today: col.key === todayKey, selected: selectedDay === col.key }]}
        onclick={() => onSelectDay(col.key)}
      >
        <span class="tg-col-label">{col.label}</span>
        {#if col.sublabel}<span class="caption tg-col-sub">{col.sublabel}</span>{/if}
        {#if showMetrics && metricsByDay.get(col.key)}
          <DayBadges metrics={metricsByDay.get(col.key)} />
        {/if}
      </button>
    {/each}
    </div>
  {/if}

  <div class="tg-allday" style="grid-template-columns: 40px repeat({columns.length}, 1fr);">
    <span class="tg-gutter caption">{$t('calendar.allDay')}</span>
    {#each columns as col (col.key)}
      {const parts = $derived(split(itemsByDay.get(col.key) ?? []))}
      <div
        class={['tg-allday-cell', { 'drop-target': dropTargetKey === col.key && !preview }]}
        role="group"
        aria-label="{$t('calendar.allDay')} {col.key}"
        ondragover={(e) => {
          preview = null;
          onCellDragOver(e, col.key);
        }}
        ondragleave={(e) => dragLeave(e, col.key)}
        ondrop={(e) => onCellDrop(e, col.key, null)}
      >
        {#each parts.allDay as item (item.id)}
          <button
            class={['tg-pill', { google: item.kind === 'google', done: item.kind === 'task' && item.task.done }]}
            title={item.label}
            draggable={item.kind === 'task'}
            ondragstart={(e) => {
              if (item.kind === 'task') onTaskDragStart(e, item.task);
            }}
            ondragend={onTaskDragEnd}
            onclick={(e) => {
              e.stopPropagation();
              onOpenItem(item);
            }}
          >
            {#if item.kind === 'google'}<Lock size={8} />{:else if item.task.recurrence !== 'NONE'}<Repeat size={8} />{/if}
            <span class="tg-pill-label">{item.label}</span>
          </button>
        {/each}
      </div>
    {/each}
  </div>

  <div class="tg-scroll">
    <div
      class="tg-body"
      style="grid-template-columns: 40px repeat({columns.length}, 1fr); height: {HOURS.length *
        HOUR_PX}px;"
    >
      <div class="tg-hours">
        {#each HOURS as h (h)}
          <span class="tg-hour caption" style="top: {h * HOUR_PX}px;"
            >{String(h).padStart(2, '0')}:00</span
          >
        {/each}
      </div>
      {#each columns as col (col.key)}
        {const parts = $derived(split(itemsByDay.get(col.key) ?? []))}
        <div
          class={['tg-col', { today: col.key === todayKey, 'drop-target': dropTargetKey === col.key }]}
          role="region"
          aria-label={col.key}
          ondragover={(e) => {
            onCellDragOver(e, col.key);
            // Prevented = the controller accepts this drag.
            if (e.defaultPrevented) preview = slotAt(e);
          }}
          ondragleave={(e) => dragLeave(e, col.key)}
          ondrop={(e) => {
            const slot = slotAt(e);
            preview = null;
            onCellDrop(e, col.key, slot);
          }}
        >
          {#each HOURS as h (h)}
            <span class="tg-line" style="top: {h * HOUR_PX}px;"></span>
          {/each}
          {#each layoutTimedItems(parts.timed) as { item, lane, lanes } (item.id)}
            <button
              class={[
                'tg-block',
                priorityClass(item),
                {
                  google: item.kind === 'google',
                  overlap: lanes > 1,
                  done: item.kind === 'task' && item.task.done,
                  dragging: item.kind === 'task' && draggedTaskId === item.task.id,
                },
              ]}
              style={blockStyle(item, lane, lanes)}
              draggable={item.kind === 'task'}
              ondragstart={(e) => blockDragStart(e, item)}
              ondragend={blockDragEnd}
              onclick={(e) => {
                e.stopPropagation();
                onOpenItem(item);
              }}
              title={item.label}
            >
              {#if item.kind === 'google'}<Lock size={8} />{:else if item.task.recurrence !== 'NONE'}<Repeat size={8} />{/if}
              <span class="tg-block-label">{item.label}</span>
              {#if item.time}<span class="tg-block-time">{itemTimeRange(item)}</span>{/if}
            </button>
          {/each}
          {#if preview && dropTargetKey === col.key}
            <div class="tg-preview" style={previewStyle(preview)} aria-hidden="true">
              {preview.start}{preview.end ? `–${preview.end}` : ''}
            </div>
          {/if}
          {#each planByDay.get(col.key) ?? [] as sugg (sugg.task_id)}
            {const start = $derived((parseInt(sugg.start_time.slice(0, 2), 10) * 60 +
              parseInt(sugg.start_time.slice(3, 5), 10)) |
              0)}
            {const end = $derived(sugg.end_time
              ? parseInt(sugg.end_time.slice(0, 2), 10) * 60 +
                parseInt(sugg.end_time.slice(3, 5), 10)
              : start + 30)}
            <button
              class="tg-block tg-ghost"
              style="top: {(start / DAY_MINUTES) * 100}%; height: {Math.max(
                ((Math.min(end, DAY_MINUTES) - start) / DAY_MINUTES) * 100,
                1.4
              )}%;"
              title={sugg.rationale || $t('calendar.planAcceptHint')}
              onclick={(e) => {
                e.stopPropagation();
                onAcceptSuggestion(sugg);
              }}
            >
              <Sparkles size={8} />
              <span class="tg-block-label">{taskTitle(sugg.task_id)}</span>
              <span class="tg-block-time">{sugg.start_time}</span>
            </button>
          {/each}
        </div>
      {/each}
    </div>
  </div>
</div>

<style>
  .time-grid {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
  }

  .tg-header {
    display: grid;
    gap: 4px;
    flex-shrink: 0;
    margin-bottom: 4px;
  }

  .tg-col-head {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 1px;
    border: 1px solid transparent;
    border-radius: calc(var(--r) * 0.6);
    background: transparent;
    color: var(--text-primary);
    cursor: pointer;
    padding: 3px 2px;
  }

  .tg-col-head:hover {
    background: var(--hover);
  }

  .tg-col-head.today {
    border-color: var(--xp);
  }

  .tg-col-head.selected {
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
  }

  .tg-col-label {
    font-size: 11px;
    font-weight: 600;
  }

  .tg-col-sub {
    font-size: 9px;
  }

  .tg-allday {
    display: grid;
    gap: 4px;
    flex-shrink: 0;
    margin-bottom: 4px;
  }

  .tg-gutter {
    font-size: 8px;
    color: var(--text-muted);
    text-align: right;
    padding-right: 4px;
  }

  .tg-allday-cell {
    display: flex;
    flex-wrap: wrap;
    gap: 2px;
    min-height: 18px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 3px;
  }

  .tg-pill {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    font-size: 9px;
    padding: 1px 6px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--elevated, rgba(255, 255, 255, 0.04));
    color: var(--text-primary);
    cursor: pointer;
    max-width: 100%;
  }

  .tg-pill.google {
    color: var(--text-muted);
  }

  .tg-pill.done {
    text-decoration: line-through;
    opacity: 0.55;
  }

  .tg-pill-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .tg-scroll {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }

  .tg-body {
    display: grid;
    position: relative;
  }

  .tg-hours {
    position: relative;
  }

  .tg-hour {
    position: absolute;
    right: 4px;
    transform: translateY(-50%);
    font-size: 8px;
  }

  .tg-col {
    position: relative;
    border-left: 1px solid var(--border);
  }

  .tg-col.today {
    background: color-mix(in srgb, var(--xp) 5%, transparent);
  }

  .tg-col.drop-target {
    background: color-mix(in srgb, var(--xp) 8%, transparent);
  }

  .tg-allday-cell.drop-target {
    background: color-mix(in srgb, var(--xp) 16%, transparent);
  }

  .tg-preview {
    position: absolute;
    left: 2px;
    right: 2px;
    z-index: 2;
    box-sizing: border-box;
    padding: 2px 6px;
    overflow: hidden;
    border: 1px dashed var(--xp);
    border-radius: var(--r);
    background: color-mix(in srgb, var(--xp) 24%, transparent);
    color: var(--text-primary);
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 700;
    pointer-events: none;
  }

  .tg-line {
    position: absolute;
    left: 0;
    right: 0;
    height: 1px;
    background: var(--border);
    opacity: 0.4;
    pointer-events: none;
  }

  .tg-block {
    position: absolute;
    left: 2px;
    right: 2px;
    display: flex;
    align-items: flex-start;
    gap: 3px;
    padding: 2px 4px;
    border: 1px solid var(--border);
    border-left: 3px solid var(--accent);
    border-radius: 3px;
    background: color-mix(in srgb, var(--accent) 18%, var(--surface));
    color: var(--text-primary);
    font-size: 9px;
    cursor: pointer;
    overflow: hidden;
    text-align: left;
    z-index: 1;
  }

  .tg-block.google {
    border-left-color: var(--text-muted);
    background: color-mix(in srgb, var(--text-muted) 14%, var(--surface));
    color: var(--text-muted);
  }

  .tg-block.done {
    opacity: 0.55;
    text-decoration: line-through;
  }

  .tg-block.dragging {
    opacity: 0.35;
  }

  .tg-block.prio-urgent {
    border-left-color: var(--error);
  }
  .tg-block.prio-high {
    border-left-color: var(--warning);
  }

  .tg-block-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
    font-weight: 600;
  }

  .tg-block-time {
    font-size: 8px;
    opacity: 0.7;
    flex-shrink: 0;
  }

  /* In overlap lanes horizontal space is scarce: the time range must give
     up space and ellipsize instead of forcing the title down to zero width. */
  .tg-block.overlap .tg-block-time {
    flex-shrink: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .tg-ghost {
    border: 1px dashed var(--accent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--accent);
  }
</style>
