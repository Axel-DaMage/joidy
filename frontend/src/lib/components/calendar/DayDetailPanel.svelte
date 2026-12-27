<script lang="ts">
  /**
   * Day detail panel — the calendar's right rail (#1271): the pending AI
   * plan bar, the selected day's event/task list, the quick-add form and
   * the full-editor shortcut. Free-form creation stays out of locked mode
   * (#1812): only the chosen goals are placeable, via the left rail.
   */
  import type {
    CalendarEvent,
    CalendarTask,
    CalendarTaskPriority,
    CalendarTaskRecurrence,
  } from '$lib/api';
  import type { CalendarView, DayItem } from './types';
  import type { GoalEventSeed } from '$lib/components/GoalFromEventModal.svelte';
  import {
    Check,
    Lock,
    MapPin,
    NotebookPen,
    Plus,
    Repeat,
    Sparkles,
    Target,
    Trash2,
  } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { locale } from '$lib/stores/locale';
  import { parseLocalDate } from '$lib/utils/date';
  import {
    colorChipStyle,
    priorityClass,
    taskChipTitle,
    RECURRENCE_OPTIONS,
    REMINDER_OPTIONS,
    TASK_PRIORITIES,
  } from './types';

  export interface QuickAddPayload {
    title: string;
    /** `''` (all-day) or `HH:MM`. */
    time: string;
    priority: CalendarTaskPriority;
    recurrence: CalendarTaskRecurrence;
    reminder: number | null;
  }

  const {
    locked,
    view,
    selectedDay,
    items,
    planCount,
    planApplying,
    onAcceptAll,
    onDismissPlan,
    onOpenItem,
    onToggleDone,
    onCyclePriority,
    onRemoveTask,
    onRemoveGoogleEvent,
    onGoalFromEvent,
    onQuickAdd,
    onOpenFullEditor,
  }: {
    locked: boolean;
    view: CalendarView;
    selectedDay: string | null;
    items: DayItem[];
    planCount: number;
    planApplying: boolean;
    onAcceptAll: () => void;
    onDismissPlan: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpenItem: (item: DayItem) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleDone: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCyclePriority: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onRemoveTask: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onRemoveGoogleEvent: (event: CalendarEvent) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onGoalFromEvent: (seed: GoalEventSeed) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onQuickAdd: (payload: QuickAddPayload) => Promise<boolean>;
    onOpenFullEditor: () => void;
  } = $props();

  let quickAddTitle = $state('');
  let quickAddTime = $state('');
  let quickAddPriority = $state<CalendarTaskPriority>('MEDIUM');
  let quickAddRecurrence = $state<CalendarTaskRecurrence>('NONE');
  let quickAddReminder = $state<number | null>(null);
  let addingTask = $state(false);

  async function submitQuickAdd(): Promise<void> {
    const title = quickAddTitle.trim();
    if (!title) return;
    addingTask = true;
    try {
      const ok = await onQuickAdd({
        title,
        time: quickAddTime,
        priority: quickAddPriority,
        recurrence: quickAddRecurrence,
        reminder: quickAddReminder,
      });
      if (ok) {
        quickAddTitle = '';
        quickAddTime = '';
        quickAddPriority = 'MEDIUM';
        quickAddRecurrence = 'NONE';
        quickAddReminder = null;
      }
    } finally {
      addingTask = false;
    }
  }
</script>

<aside class="day-detail">
  {#if !locked && planCount > 0}
    <div class="plan-bar">
      <span class="plan-bar-title caption">
        <Sparkles size={11} />{$t('calendar.planPending', {
          values: { count: planCount },
        })}
      </span>
      <div class="plan-bar-actions">
        <button
          class="btn btn-ghost plan-bar-btn"
          onclick={onAcceptAll}
          disabled={planApplying}>{$t('calendar.planAcceptAll')}</button
        >
        <button
          class="btn btn-ghost plan-bar-btn"
          onclick={onDismissPlan}
          disabled={planApplying}>{$t('calendar.planDismiss')}</button
        >
      </div>
    </div>
  {/if}
  {#if selectedDay}
    {#if view !== 'day'}
      <h4>
        {parseLocalDate(selectedDay).toLocaleDateString($locale, {
          weekday: 'long',
          day: 'numeric',
          month: 'long',
        })}
      </h4>
    {/if}
    {#if items.length === 0}
      <span class="caption">{$t('calendar.noEventsDay')}</span>
    {:else}
      <div class="event-list">
        {#each items as item (item.kind === 'google' ? `g-${item.id}` : `t-${item.task.id}`)}
          {#if item.kind === 'google'}
            <div
              class="event-item"
              style={colorChipStyle(item.color)}
              role="button"
              tabindex="0"
              onclick={() => onOpenItem(item)}
              onkeydown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onOpenItem(item);
                }
              }}
            >
              <span class="event-time caption"
                >{item.allDay ? $t('calendar.allDay') : item.time}</span
              >
              <span class="event-summary"
                ><Lock size={10} class="lock-icon" /> {item.label}</span
              >
              {#if item.location}
                <span class="event-location caption"><MapPin size={9} /> {item.location}</span>
              {/if}
              {#if !locked && selectedDay}
                <button
                  type="button"
                  class="event-goal-btn"
                  title={$t('goalFromEvent.action')}
                  aria-label={$t('goalFromEvent.action')}
                  onclick={(e) => {
                    e.stopPropagation();
                    onGoalFromEvent({
                      title: item.label,
                      description: item.description ?? null,
                      location: item.location ?? null,
                      color: item.color,
                      day: selectedDay!,
                      eventId: item.id,
                    });
                  }}
                >
                  <Target size={11} />
                </button>
              {/if}
              <button
                type="button"
                class="btn btn-ghost icon-btn"
                title={$t('calendar.delete')}
                aria-label={$t('calendar.delete')}
                onclick={(e) => {
                  e.stopPropagation();
                  onRemoveGoogleEvent(item.event);
                }}
              >
                <Trash2 size={12} />
              </button>
            </div>
          {:else}
            <div
              class="event-item task-item"
              class:done={item.task.done}
              style={colorChipStyle(item.task.color)}
            >
              <button
                class="done-btn"
                class:checked={item.task.done}
                onclick={() => onToggleDone(item.task)}
                aria-label={$t('calendar.toggleDone')}
              >
                <Check size={12} />
              </button>
              <span class="event-time caption">{item.time ?? '·'}</span>
              <button
                class="prio-btn {priorityClass(item.task.priority)}"
                onclick={() => onCyclePriority(item.task)}
                title={$t('calendar.priority')}
                aria-label={$t('calendar.priority')}
              >
                {item.task.priority.slice(0, 1)}
              </button>
              <span class="task-main">
                <button
                  class="event-summary event-open"
                  title={taskChipTitle(item.task)}
                  onclick={() => onOpenItem(item)}
                >
                  {#if item.task.recurrence !== 'NONE'}<Repeat size={10} class="recur-icon" />{/if}
                  {item.task.title}
                  {#if item.task.note_id}<NotebookPen size={10} class="lock-icon" />{/if}
                </button>
                {#if item.task.goal_title && item.task.goal_title !== item.task.title}
                  <span class="goal-tag" title={item.task.goal_title}
                    ><Target size={9} />{item.task.goal_title}</span
                >
                {/if}
              </span>
              <button
                class="btn btn-ghost icon-btn"
                onclick={() => onRemoveTask(item.task)}
                aria-label={$t('calendar.delete')}
              >
                <Trash2 size={12} />
              </button>
            </div>
          {/if}
        {/each}
      </div>
    {/if}

    {#if !locked}
      <form
        class="quick-add"
        onsubmit={(e) => {
          e.preventDefault();
          void submitQuickAdd();
        }}
      >
        <input
          class="input quick-input"
          type="text"
          bind:value={quickAddTitle}
          placeholder={$t('calendar.quickAddPlaceholder')}
          aria-label={$t('calendar.quickAddPlaceholder')}
          maxlength="500"
          disabled={addingTask}
        />
        <div class="quick-secondary">
          <input
            class="input quick-time"
            type="time"
            bind:value={quickAddTime}
            aria-label={$t('calendar.startTime')}
            disabled={addingTask}
          />
          <select
            class="input quick-prio"
            bind:value={quickAddPriority}
            disabled={addingTask}
            aria-label={$t('calendar.priority')}
          >
            {#each TASK_PRIORITIES as p (p)}
              <option value={p}>{p}</option>
            {/each}
          </select>
          <select
            class="input quick-prio"
            bind:value={quickAddRecurrence}
            disabled={addingTask}
            aria-label={$t('calendar.recurrence')}
            title={$t('calendar.recurrence')}
          >
            {#each RECURRENCE_OPTIONS as opt (opt.labelKey)}
              <option value={opt.value}>{$t(`calendar.${opt.labelKey}`)}</option>
            {/each}
          </select>
          <select
            class="input quick-prio"
            bind:value={quickAddReminder}
            disabled={addingTask}
            aria-label={$t('calendar.reminder')}
            title={$t('calendar.reminder')}
          >
            {#each REMINDER_OPTIONS as opt (opt.labelKey)}
              <option value={opt.minutes}>{$t(`calendar.${opt.labelKey}`)}</option>
            {/each}
          </select>
        </div>
        <button
          type="submit"
          class="btn btn-icon quick-submit"
          disabled={addingTask || !quickAddTitle.trim()}
          aria-label={$t('calendar.addTask')}
        >
          <Plus size={14} />
        </button>
      </form>
      <button class="btn btn-ghost full-editor-btn" onclick={onOpenFullEditor}>
        <Plus size={12} />
        {$t('calendar.editor.openFull')}
      </button>
    {/if}
  {:else}
    <h4>{$t('calendar.pickDay')}</h4>
    <span class="caption">{$t('calendar.pickDayHint')}</span>
  {/if}
</aside>

<style>
  .day-detail {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
    overflow-y: auto;
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s2);
  }

  .day-detail h4 {
    margin: 0;
    text-transform: capitalize;
  }

  .event-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .event-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 8px;
    border: 1px solid var(--border);
    border-radius: calc(var(--r) * 0.6);
    background: transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
    width: 100%;
    font-size: inherit;
  }

  .event-item:hover {
    background: var(--hover);
  }

  .event-item.done {
    opacity: 0.55;
  }

  .event-item.done .event-summary {
    text-decoration: line-through;
  }

  .event-goal-btn {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    padding: 3px;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    flex-shrink: 0;
  }

  .event-goal-btn:hover {
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
  }

  .event-time {
    min-width: 44px;
    font-variant-numeric: tabular-nums;
  }

  .event-summary {
    font-weight: 500;
    display: flex;
    align-items: center;
    gap: 4px;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .event-open {
    background: none;
    border: none;
    color: inherit;
    cursor: pointer;
    padding: 0;
    font-size: inherit;
    text-align: left;
    flex: 1;
  }

  .event-open:hover {
    color: var(--xp);
  }

  .event-location {
    margin-left: auto;
    text-align: right;
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }

  /* Task title owns the first line; the goal link sits under it (#1787). */
  .task-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .task-main .event-open {
    flex: none;
    width: 100%;
  }

  .goal-tag {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    flex-shrink: 1;
    min-width: 0;
    max-width: 100%;
    color: var(--link);
    font-size: 10px;
    font-weight: 400;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .icon-btn {
    padding: 3px;
  }

  .lock-icon,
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
    color: var(--xp-contrast-text, var(--bg));
  }

  .prio-btn {
    border: none;
    border-radius: 4px;
    width: 20px;
    height: 18px;
    font-size: 10px;
    font-weight: 700;
    cursor: pointer;
    background: color-mix(in srgb, var(--text-muted) 15%, transparent);
    flex-shrink: 0;
  }

  .prio-low {
    color: color-mix(in srgb, var(--text-muted) 60%, var(--text-primary));
  }
  .prio-medium {
    color: color-mix(in srgb, var(--xp-text) 60%, var(--text-primary));
  }
  .prio-high {
    color: color-mix(in srgb, var(--warning) 60%, var(--text-primary));
  }
  .prio-urgent {
    color: color-mix(in srgb, var(--error) 60%, var(--text-primary));
  }

  .quick-add {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 30px;
    gap: 6px;
    margin-top: auto;
    padding-top: var(--s2);
    border-top: 1px solid var(--border);
    flex-shrink: 0;
  }

  .quick-input {
    min-width: 0;
    padding: var(--s2) var(--s3);
    font-size: 12px;
  }

  .quick-secondary {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 4px;
  }

  .quick-time,
  .quick-prio {
    width: 100%;
    min-width: 0;
    padding: var(--s1_5) var(--s2);
    font-size: 11px;
  }

  .quick-submit {
    grid-column: 2;
    grid-row: 1;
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

  .full-editor-btn {
    font-size: 11px;
    align-self: flex-start;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }

  /* AI plan suggestions (#1237) */
  .plan-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 6px 8px;
    border: 1px dashed var(--accent);
    border-radius: calc(var(--r) * 0.6);
    background: color-mix(in srgb, var(--accent) 8%, transparent);
    flex-shrink: 0;
  }

  .plan-bar-title {
    display: flex;
    align-items: center;
    gap: 5px;
    font-weight: 600;
    color: var(--accent);
  }

  .plan-bar-actions {
    display: flex;
    gap: 4px;
  }

  .plan-bar-btn {
    font-size: 11px;
    padding: 3px 8px;
  }

  @media (max-width: 640px) {
    .event-location {
      display: none;
    }
  }
</style>
