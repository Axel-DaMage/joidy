<script lang="ts">
  /**
   * Left rail in normal (unlocked) mode (#1271): the Google calendar
   * visibility filters and the unscheduled tray ("sin planificar", #1234) —
   * a drop target for unscheduling tasks plus a quick-add form.
   */
  import type { CalendarTask, GoogleCalendarListItem } from '$lib/api';
  import { ChevronDown, Inbox, Check, Plus, Repeat, Trash2 } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { priorityClass, type DayItem } from './types';
  import './prio.css';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    googleCalendars,
    hiddenCalendarIds,
    showJoidyTasks = $bindable(true),
    trayCollapsed,
    unscheduledTasks,
    draggedTaskId,
    dragActive,
    onToggleCalendar,
    onToggleTray,
    onToggleDone,
    onOpenItem,
    onRemoveTask,
    onAddTask,
    onTaskDragStart,
    onTaskDragEnd,
    onDropTask,
  }: {
    googleCalendars: GoogleCalendarListItem[];
    hiddenCalendarIds: Set<string>;
    showJoidyTasks?: boolean;
    trayCollapsed: boolean;
    unscheduledTasks: CalendarTask[];
    draggedTaskId: number | null;
    /** A task chip is in-flight — the tray accepts drops. */
    dragActive: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleCalendar: (calendarId: string) => void;
    onToggleTray: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleDone: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpenItem: (item: DayItem) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onRemoveTask: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onAddTask: (title: string) => Promise<boolean>;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTaskDragStart: (event: DragEvent, task: CalendarTask) => void;
    onTaskDragEnd: () => void;
    onDropTask: () => void;
  } = $props();

  let trayAddTitle = $state('');
  let trayAdding = $state(false);
  let trayDropActive = $state(false);

  async function addUnscheduled(): Promise<void> {
    const title = trayAddTitle.trim();
    if (!title) return;
    trayAdding = true;
    try {
      if (await onAddTask(title)) trayAddTitle = '';
    } finally {
      trayAdding = false;
    }
  }

  function onTrayDragOver(event: DragEvent): void {
    if (!dragActive) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
    trayDropActive = true;
  }

  function onTrayDragLeave(): void {
    trayDropActive = false;
  }

  function onTrayDrop(event: DragEvent): void {
    event.preventDefault();
    trayDropActive = false;
    onDropTask();
  }
</script>

{#if googleCalendars.length > 0}
  <div class="rail-section">
    <span class="rail-title caption">{$t('calendar.myCalendars')}</span>
    <label class="cal-filter">
      <input
        type="checkbox"
        checked={showJoidyTasks}
        onchange={() => (showJoidyTasks = !showJoidyTasks)}
      />
      <span class="cal-dot" style="background: var(--accent);"></span>
      <span class="cal-name">{$t('calendar.joidyTasks')}</span>
    </label>
    {#each googleCalendars as cal (cal.id)}
      <label class="cal-filter">
        <input
          type="checkbox"
          checked={!hiddenCalendarIds.has(cal.id)}
          onchange={() => onToggleCalendar(cal.id)}
        />
        <span
          class="cal-dot"
          style="background: {cal.backgroundColor ?? 'var(--text-muted)'};"
        ></span>
        <span class="cal-name">{cal.summary ?? cal.id}</span>
      </label>
    {/each}
  </div>
{/if}

<div
  class="unscheduled-tray"
  class:collapsed={trayCollapsed}
  class:drop-target={trayDropActive}
  role="region"
  aria-label={$t('calendar.unscheduled')}
  ondragover={onTrayDragOver}
  ondragleave={onTrayDragLeave}
  ondrop={onTrayDrop}
>
  <div class="tray-header">
    <button
      class="btn btn-ghost tray-toggle"
      onclick={onToggleTray}
      aria-expanded={!trayCollapsed}
      aria-label={$t('calendar.unscheduled')}
    >
      <ChevronDown size={14} class={trayCollapsed ? 'tray-chevron' : 'tray-chevron open'} />
      <Inbox size={13} />
      <span>{$t('calendar.unscheduled')}</span>
      <span class="tray-count caption">{unscheduledTasks.length}</span>
    </button>
  </div>
  {#if !trayCollapsed}
    {#if unscheduledTasks.length === 0}
      <span class="caption tray-empty">{$t('calendar.unscheduledEmpty')}</span>
    {:else}
      <div class="tray-items">
        {#each unscheduledTasks as task (task.id)}
          <div
            class="tray-task"
            class:done={task.done}
            class:dragging={draggedTaskId === task.id}
            role="button"
            tabindex="-1"
            draggable="true"
            ondragstart={(e) => onTaskDragStart(e, task)}
            ondragend={onTaskDragEnd}
          >
            <button
              class="done-btn"
              class:checked={task.done}
              onclick={() => onToggleDone(task)}
              aria-label={$t('calendar.toggleDone')}
            >
              <Check size={12} />
            </button>
            <button
              class="tray-task-open"
              onclick={() =>
                onOpenItem({
                  kind: 'task',
                  id: `t-${task.id}`,
                  label: task.title,
                  time: null,
                  allDay: true,
                  startMin: null,
                  endMin: null,
                  color: task.color,
                  location: task.location,
                  description: task.description,
                  task,
                })}
            >
              <span class="priority-dot {priorityClass(task.priority)}"></span>
              {#if task.recurrence !== 'NONE'}<Repeat size={10} class="recur-icon" />{/if}
              <span class="tray-task-title">{task.title}</span>
            </button>
            <button
              class="btn btn-ghost icon-btn"
              onclick={() => onRemoveTask(task)}
              aria-label={$t('calendar.delete')}
            >
              <Trash2 size={12} />
            </button>
          </div>
        {/each}
      </div>
    {/if}
    <form
      class="tray-add"
      onsubmit={(e) => {
        e.preventDefault();
        void addUnscheduled();
      }}
    >
      <input
        class="input tray-add-input"
        type="text"
        bind:value={trayAddTitle}
        placeholder={$t('calendar.unscheduledAddPlaceholder')}
        aria-label={$t('calendar.unscheduledAddPlaceholder')}
        maxlength="500"
        disabled={trayAdding}
      />
      <button
        type="submit"
        class="btn btn-icon quick-submit"
        disabled={trayAdding || !trayAddTitle.trim()}
        aria-label={$t('calendar.addTask')}
      >
        <Plus size={14} />
      </button>
    </form>
  {/if}
</div>

<style>
  .rail-section {
    display: flex;
    flex-direction: column;
    gap: 4px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s2);
  }

  .rail-title {
    font-weight: 600;
    padding: 0 4px 2px;
  }

  .cal-filter {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 10px;
    cursor: pointer;
    padding: 2px 4px;
    border-radius: 4px;
  }

  .cal-filter:hover {
    background: var(--hover);
  }

  .cal-filter input {
    margin: 0;
    accent-color: var(--accent);
  }

  .cal-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
  }

  .cal-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* Unscheduled tray ("sin planificar", #1234) */
  .unscheduled-tray {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s2);
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
    transition: border-color var(--t-fast) ease;
  }

  .unscheduled-tray.drop-target {
    border-color: var(--xp);
    background: color-mix(in srgb, var(--xp) 12%, transparent);
  }

  .tray-header {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .tray-toggle {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
  }

  .tray-chevron {
    transition: transform var(--t-fast) ease;
  }

  .tray-chevron.open {
    transform: rotate(180deg);
  }

  .tray-count {
    background: var(--elevated, rgba(255, 255, 255, 0.06));
    border: 1px solid var(--border);
    border-radius: 99px;
    padding: 0 6px;
    font-size: 10px;
  }

  .tray-add {
    display: flex;
    gap: 4px;
  }

  .tray-add-input {
    flex: 1;
    min-width: 0;
    padding: var(--s1) var(--s2);
    font-size: 11px;
  }

  .tray-empty {
    font-style: italic;
    opacity: 0.6;
    padding: 0 4px;
  }

  .tray-items {
    display: flex;
    flex-direction: column;
    gap: 4px;
    overflow-y: auto;
    min-height: 0;
    max-height: 220px;
  }

  .tray-task {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 3px 6px;
    border: 1px solid var(--border);
    border-radius: calc(var(--r) * 0.6);
    background: var(--elevated, rgba(255, 255, 255, 0.02));
    font-size: 11px;
    cursor: grab;
  }

  .tray-task.done {
    opacity: 0.55;
  }

  .tray-task.done .tray-task-title {
    text-decoration: line-through;
  }

  .tray-task.dragging {
    opacity: 0.35;
  }

  .tray-task-open {
    display: flex;
    align-items: center;
    gap: 5px;
    flex: 1;
    min-width: 0;
    background: none;
    border: none;
    color: inherit;
    cursor: pointer;
    padding: 0;
    font-size: inherit;
    text-align: left;
  }

  .tray-task-title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .tray-task .icon-btn {
    margin-left: auto;
  }

  .icon-btn {
    padding: 3px;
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
    color: var(--accent);
  }
  .prio-high {
    color: var(--prio-high);
  }
  .prio-urgent {
    color: var(--prio-urgent);
  }

  .recur-icon {
    flex-shrink: 0;
    opacity: 0.6;
  }

  .done-btn {
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    width: 18px;
    height: 18px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    color: transparent;
    flex-shrink: 0;
  }

  .done-btn:hover {
    border-color: var(--accent);
  }

  .done-btn.checked {
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
  }

  .quick-submit {
    width: 30px;
    height: 30px;
    padding: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--text-muted);
  }

  .quick-submit:not(:disabled):hover {
    color: var(--text-primary);
    border-color: var(--border);
    background: var(--elevated);
  }

  .quick-submit:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }

  @media (prefers-reduced-motion: reduce) {
    .tray-chevron {
      transition: none;
    }
  }
</style>
