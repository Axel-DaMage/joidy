<script lang="ts">
  /**
   * Day detail panel — the calendar's right rail (#1271): the pending AI
   * plan bar, the selected day's event/task list and the create
   * button, which always goes through the full editor. Free-form creation stays out of locked mode
   * (#1812): only the chosen goals are placeable, via the left rail.
   */
  import type { CalendarEvent, CalendarTask } from '$lib/api';
  import type { CalendarView, DayItem } from './types';
  import type { GoalEventSeed } from '$lib/components/GoalFromEventModal.svelte';
  import DayItemCard from './DayItemCard.svelte';
  import { Check, Plus, Sparkles, Target, Trash2 } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { locale } from '$lib/stores/locale';
  import { parseLocalDate } from '$lib/utils/date';
  import { priorityClass } from './types';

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
    onCreate,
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
    /** Opens the full event/task editor on the selected day. */
    onCreate: () => void;
  } = $props();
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
            <DayItemCard {item} onOpen={() => onOpenItem(item)}>
              {#snippet actions()}
                {#if !locked && selectedDay}
                  <button
                    type="button"
                    class="item-btn"
                    title={$t('goalFromEvent.action')}
                    aria-label={$t('goalFromEvent.action')}
                    onclick={() =>
                      onGoalFromEvent({
                        title: item.label,
                        description: item.description ?? null,
                        location: item.location ?? null,
                        color: item.color,
                        day: selectedDay,
                        eventId: item.id,
                      })}
                  >
                    <Target size={14} />
                  </button>
                {/if}
                <button
                  type="button"
                  class="item-btn danger"
                  title={$t('calendar.delete')}
                  aria-label={$t('calendar.delete')}
                  onclick={() => onRemoveGoogleEvent(item.event)}
                >
                  <Trash2 size={14} />
                </button>
              {/snippet}
            </DayItemCard>
          {:else}
            <DayItemCard {item} onOpen={() => onOpenItem(item)}>
              {#snippet leading()}
                <button
                  type="button"
                  class={['done-btn', { checked: item.task.done }]}
                  onclick={() => onToggleDone(item.task)}
                  aria-label={$t('calendar.toggleDone')}
                  aria-pressed={item.task.done}
                >
                  <Check size={13} />
                </button>
              {/snippet}
              {#snippet actions()}
                <button
                  type="button"
                  class="item-btn {priorityClass(item.task.priority)}"
                  onclick={() => onCyclePriority(item.task)}
                  title="{$t('calendar.priority')}: {item.task.priority}"
                  aria-label="{$t('calendar.priority')}: {item.task.priority}"
                >
                  {item.task.priority.slice(0, 1)}
                </button>
                <button
                  type="button"
                  class="item-btn danger"
                  onclick={() => onRemoveTask(item.task)}
                  title={$t('calendar.delete')}
                  aria-label={$t('calendar.delete')}
                >
                  <Trash2 size={14} />
                </button>
              {/snippet}
            </DayItemCard>
          {/if}
        {/each}
      </div>
    {/if}

    {#if !locked}
      <button type="button" class="btn btn-primary create-btn" onclick={onCreate}>
        <Plus size={15} />
        {$t('calendar.newItem')}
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
    gap: var(--s2);
  }

  .done-btn {
    /* above the card title's stretched hit area */
    position: relative;
    z-index: 1;
    margin-top: 2px;
    background: transparent;
    border: 1px solid var(--text-muted);
    border-radius: var(--r);
    padding: 0;
    width: 22px;
    height: 22px;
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

  .item-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    padding: 0;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 700;
    cursor: pointer;
  }

  .item-btn:hover {
    color: var(--text-primary);
    background: var(--hover);
  }

  .item-btn.danger:hover {
    color: var(--error);
  }

  .item-btn.prio-low {
    color: color-mix(in srgb, var(--text-muted) 60%, var(--text-primary));
  }
  .item-btn.prio-medium {
    color: color-mix(in srgb, var(--xp-text) 60%, var(--text-primary));
  }
  .item-btn.prio-high {
    color: color-mix(in srgb, var(--warning) 60%, var(--text-primary));
  }
  .item-btn.prio-urgent {
    color: color-mix(in srgb, var(--error) 60%, var(--text-primary));
  }

  .create-btn {
    margin-top: auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    min-height: 40px;
    flex-shrink: 0;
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

</style>
