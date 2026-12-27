<script lang="ts">
  /**
   * Locked-mode left rail (#1812, #1271): the ritual's chosen-goal placement
   * list. Unplaced goals are draggable onto the day column (or schedulable
   * via the action buttons); placed goals show their block and a delete.
   */
  import type { CalendarTask, Goal } from '$lib/api';
  import { Star, Trash2 } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { locale } from '$lib/stores/locale';
  import { parseLocalDate } from '$lib/utils/date';

  const {
    goals,
    primaryId,
    templates,
    templateNoteIds,
    tasks,
    todayKey,
    onDragStart,
    onDragEnd,
    onOpenEditor,
    onScheduleAllDay,
    onRemoveTask,
    onTemplateChange,
  }: {
    goals: Goal[];
    primaryId: number | null;
    templates: { id: number; title: string }[];
    templateNoteIds: Record<number, number>;
    tasks: CalendarTask[];
    todayKey: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDragStart: (event: DragEvent, goal: Goal) => void;
    onDragEnd: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onOpenEditor: (goal: Goal) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onScheduleAllDay: (goal: Goal) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onRemoveTask: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTemplateChange: (goalId: number, rawValue: string) => void;
  } = $props();

  // A goal counts as placed once a block exists today or later — the ritual
  // user can schedule ahead, but past blocks don't plan anything.
  function lockedTaskForGoal(goalId: number): CalendarTask | null {
    return tasks.find((t) => t.goal_id === goalId && t.date !== null && t.date >= todayKey) ?? null;
  }
</script>

<div class="rail-section locked-goals">
  <span class="rail-title caption">{$t('ritual.schedule.placeTitle')}</span>
  {#each goals as goal (goal.id)}
    {const block = $derived(lockedTaskForGoal(goal.id))}
    <div
      class={['locked-goal', { scheduled: block !== null }]}
      draggable={block === null}
      role="button"
      tabindex="0"
      ondragstart={(e) => onDragStart(e, goal)}
      ondragend={onDragEnd}
      onkeydown={(e) => {
        if (e.key === 'Enter' && block === null) onOpenEditor(goal);
      }}
    >
      <div class="locked-goal-main">
        <span class="locked-goal-title">
          {#if goal.id === primaryId}
            <span class="locked-star"><Star size={11} fill="currentColor" /></span>
          {/if}
          {goal.title}
        </span>
        {#if block}
          <span class="locked-goal-state caption">
            {parseLocalDate(block.date ?? todayKey).toLocaleDateString($locale, {
              day: 'numeric',
              month: 'short',
            })}{block.start_time
              ? ` · ${block.start_time.slice(0, 5)}`
              : ` · ${$t('ritual.schedule.noFixedTime')}`}
          </span>
        {:else}
          <span class="locked-goal-state caption pending">
            {$t('ritual.schedule.pending')}
          </span>
        {/if}
      </div>
      {#if block}
        <button
          type="button"
          class="btn btn-ghost icon-btn"
          title={$t('calendar.delete')}
          aria-label={$t('calendar.delete')}
          onclick={() => onRemoveTask(block)}
        >
          <Trash2 size={12} />
        </button>
      {:else}
        <div class="locked-goal-actions">
          <button
            type="button"
            class="btn btn-ghost locked-action"
            onclick={() => onOpenEditor(goal)}
          >
            {$t('ritual.schedule.addBlock')}
          </button>
          <button
            type="button"
            class="btn btn-ghost locked-action"
            onclick={() => onScheduleAllDay(goal)}
          >
            {$t('ritual.schedule.noFixedTime')}
          </button>
          {#if templates.length > 0}
            <select
              class="input locked-template"
              aria-label={$t('ritual.schedule.template')}
              value={templateNoteIds[goal.id] ?? ''}
              onchange={(e) => onTemplateChange(goal.id, e.currentTarget.value)}
            >
              <option value="">{$t('ritual.schedule.noTemplate')}</option>
              {#each templates as tpl (tpl.id)}
                <option value={tpl.id}>{tpl.title}</option>
              {/each}
            </select>
          {/if}
        </div>
      {/if}
    </div>
  {/each}
  <span class="caption locked-hint">{$t('ritual.schedule.railHint')}</span>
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

  .icon-btn {
    padding: 3px;
  }

  /* ── Locked ritual mode (#1812) ───────────────────────────────────────── */
  .locked-goals {
    gap: 6px;
  }

  .locked-goal {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    cursor: grab;
  }

  .locked-goal.scheduled {
    border-color: color-mix(in srgb, var(--xp) 40%, var(--border));
    cursor: default;
  }

  .locked-goal-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .locked-goal-title {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .locked-star {
    color: var(--xp);
    flex-shrink: 0;
  }

  .locked-goal-state.pending {
    color: var(--warning, #f59e0b);
  }

  .locked-goal-actions {
    display: flex;
    flex-direction: column;
    gap: 3px;
    flex-shrink: 0;
  }

  .locked-action {
    font-size: 10px;
    padding: 3px 8px;
    white-space: nowrap;
  }

  .locked-template {
    font-size: 10px;
    padding: 2px 4px;
    max-width: 130px;
  }

  .locked-hint {
    padding: 0 4px;
    font-size: 9px;
  }
</style>
