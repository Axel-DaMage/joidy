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
  {#if ctx.calendarAvailable}
    <h2 class="step-title">{$t('ritual.steps.schedule.title')}</h2>
    <div class="schedule-calendar">
      <CalendarPage />
    </div>
  {:else}
    <!-- Degraded ordering mode (#2086): the same .card dialect as the other
         steps — numbered rows with a real drag affordance, not a fallback. -->
    <div class="step-card card order-card">
      <header class="step-card-head">
        <span class="label">{$t('ritual.steps.schedule.label')}</span>
      </header>
      <h2 class="step-title">{$t('ritual.steps.schedule.title')}</h2>
      <p class="step-hint">{$t('ritual.steps.schedule.hintOrder')}</p>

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
            <span class="order-num mono">{String(i + 1).padStart(2, '0')}</span>
            <span class="order-grip" aria-hidden="true"><GripVertical size={14} /></span>
            {#if ctx.primaryGoalId === goal.id}
              <Star size={12} color="var(--xp)" fill="var(--xp)" />
            {/if}
            <span class="order-title">{goal.title}</span>
            <span class="order-actions">
              <button
                type="button"
                class="btn btn-ghost order-btn"
                disabled={i === 0}
                title={$t('ritual.steps.schedule.moveUp')}
                aria-label={$t('ritual.steps.schedule.moveUp')}
                onclick={() => move(goal.id, -1)}
              >
                <ArrowUp size={14} />
              </button>
              <button
                type="button"
                class="btn btn-ghost order-btn"
                disabled={i === orderedGoals.length - 1}
                title={$t('ritual.steps.schedule.moveDown')}
                aria-label={$t('ritual.steps.schedule.moveDown')}
                onclick={() => move(goal.id, 1)}
              >
                <ArrowDown size={14} />
              </button>
            </span>
          </li>
        {/each}
      </ol>
    </div>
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

  /* ── Degraded ordering mode (#2086) — card dialect only; the calendar
     branch above keeps its original classes untouched. */
  .step-card {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    align-items: center;
    width: min(560px, 100%);
    padding: var(--s6);
    text-align: center;
    max-height: 100%;
  }

  .step-card-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .order-list {
    list-style: none;
    margin: var(--s2) 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
    overflow-y: auto;
    width: 100%;
    text-align: left;
    min-height: 0;
  }

  .order-item {
    display: flex;
    align-items: center;
    gap: var(--s2_5);
    padding: var(--s1_5) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    transition: border-color var(--t-fast);
    cursor: grab;
  }

  .order-item:hover {
    border-color: var(--accent-border);
  }

  .order-item.dragging {
    opacity: 0.4;
    cursor: grabbing;
  }

  .order-grip {
    color: var(--text-muted);
    display: inline-flex;
    flex-shrink: 0;
  }

  /* Position chip — a real centered box: flex centering keeps the mono
     digits optically dead-center horizontally and vertically. */
  .order-num {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    line-height: 1;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: var(--bg);
    font-size: 12px;
    font-weight: 700;
    color: var(--xp);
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
    gap: var(--s0_5);
    flex-shrink: 0;
  }

  /* ≥40px touch targets (#2055). */
  .order-btn {
    min-width: 40px;
    min-height: 40px;
    padding: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  @media (max-width: 720px) {
    .step-card {
      padding: var(--s5) var(--s4);
    }
  }
</style>
