<script lang="ts">
  /**
   * Step 4 — Schedule (#1812): with a calendar integration the REAL calendar
   * view renders in locked mode (same component as /calendar, navigation
   * chrome hidden, only the chosen goals offered for placement). Without one
   * it degrades to ordering the chosen list — drag or arrow buttons reorder.
   */
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import type { Goal } from '$lib/api';
  import CalendarPage from '../../../routes/calendar/+page.svelte';
  import { ritualCalendarLock } from '$lib/stores/ritualScheduleLock';
  import type { RitualContext } from './pipeline';
  import { ArrowUp, ArrowDown, GripVertical, Star } from '$lib/icons';
        import { popIn, staggerDelay } from '$lib/utils/motion';

  const {
    ctx = $bindable<RitualContext>(),
    chosenGoals,
    templateNotes = [],
    onScheduledChange,
  }: {
    ctx: RitualContext;
    chosenGoals: Goal[];
    templateNotes?: { id: number; title: string }[];
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onScheduledChange?: (scheduledGoalIds: number[]) => void;
  } = $props();

  // The calendar is a route component and cannot receive props — the locked
  // mode contract is handed over through the ritualCalendarLock store. The
  // chosen goals are fixed by the time this step mounts (no back navigation),
  // so a mount-time set/teardown is enough.
  onMount(() => {
    ritualCalendarLock.set({
      goals: chosenGoals,
      primaryId: ctx.primaryGoalId,
      templates: templateNotes,
      templateNoteIds: {},
      onScheduledChange,
    });
    return () => ritualCalendarLock.set(null);
  });

  // ── Degraded ordering mode (zero integrations) ────────────────────────────
  const orderedGoals = $derived(
    ctx.orderedGoalIds
      .map((id) => chosenGoals.find((g) => g.id === id))
      .filter((g): g is Goal => g !== undefined)
  );

  function move(id: number, dir: -1 | 1): void {
    const order = [...ctx.orderedGoalIds];
    const i = order.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    ctx.orderedGoalIds = order;
  }

  let dragId = $state<number | null>(null);

  function onDragStart(e: DragEvent, id: number): void {
    dragId = id;
    e.dataTransfer?.setData('text/plain', String(id));
    if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
  }

  function onDragOver(e: DragEvent): void {
    if (dragId === null) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
  }

  function onDrop(e: DragEvent, targetId: number): void {
    e.preventDefault();
    if (dragId === null || dragId === targetId) return;
    const order = ctx.orderedGoalIds.filter((id) => id !== dragId);
    order.splice(order.indexOf(targetId), 0, dragId);
    ctx.orderedGoalIds = order;
    dragId = null;
  }
</script>

<div class="step-schedule">
  <h2 class="step-title">{$t('ritual.steps.schedule.title')}</h2>
  <p class="step-hint">
    {ctx.calendarAvailable
      ? $t('ritual.steps.schedule.hintCalendar')
      : $t('ritual.steps.schedule.hintOrder')}
  </p>

  {#if ctx.calendarAvailable}
    <div class="schedule-calendar">
      <CalendarPage />
    </div>
  {:else}
    <ol class="order-list" aria-label={$t('ritual.steps.schedule.orderList')}>
      {#each orderedGoals as goal, i (goal.id)}
        <li
          class="order-item"
          class:dragging={dragId === goal.id}
          draggable="true"
          ondragstart={(e) => onDragStart(e, goal.id)}
          ondragover={onDragOver}
          ondrop={(e) => onDrop(e, goal.id)}
          ondragend={() => (dragId = null)}
          in:popIn={{ delay: staggerDelay(i) }}
        >
          <span class="order-grip" aria-hidden="true"><GripVertical size={14} /></span>
          <span class="order-num mono">{i + 1}</span>
          {#if ctx.primaryGoalId === goal.id}
            <Star size={12} color="var(--xp)" fill="var(--xp)" />
          {/if}
          <span class="order-title">{goal.title}</span>
          <span class="order-actions">
            <button
              type="button"
              class="btn btn-ghost order-btn"
              disabled={i === 0}
              aria-label={$t('ritual.steps.schedule.moveUp')}
              onclick={() => move(goal.id, -1)}
            >
              <ArrowUp size={13} />
            </button>
            <button
              type="button"
              class="btn btn-ghost order-btn"
              disabled={i === orderedGoals.length - 1}
              aria-label={$t('ritual.steps.schedule.moveDown')}
              onclick={() => move(goal.id, 1)}
            >
              <ArrowDown size={13} />
            </button>
          </span>
        </li>
      {/each}
    </ol>
  {/if}
</div>

<style>
  .step-schedule {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    flex: 1;
    min-height: 0;
    text-align: center;
  }

  .step-title {
    margin: 0;
    font-size: 20px;
    font-weight: 700;
    flex-shrink: 0;
  }

  .step-hint {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    max-width: 60ch;
    flex-shrink: 0;
  }

  .schedule-calendar {
    flex: 1;
    min-height: 0;
    align-self: stretch;
    text-align: left;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  /* The embedded locked view owns its own padding — shrink its outer chrome
     so it reads as part of the step, not a nested page. */
  .schedule-calendar :global(.calendar-page) {
    padding: var(--s2) var(--s3);
  }

  .order-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    overflow-y: auto;
    width: min(560px, 100%);
    text-align: left;
  }

  .order-item {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  .order-item.dragging {
    opacity: 0.4;
  }

  .order-grip {
    color: var(--text-muted);
    cursor: grab;
    display: inline-flex;
  }

  .order-num {
    font-size: 12px;
    color: var(--text-muted);
    width: 1.4em;
    text-align: right;
    flex-shrink: 0;
  }

  .order-title {
    flex: 1;
    min-width: 0;
    font-size: 13px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .order-actions {
    display: flex;
    gap: 2px;
    flex-shrink: 0;
  }

  .order-btn {
    padding: 4px;
  }
</style>
