<script lang="ts">
  /**
   * One event/task card, shared by the day panel and the agenda: time and
   * duration first, then a wrapping title, then a one-line location and goal.
   * The title button stretches over the card so the whole surface opens the
   * item without nesting `leading`/`actions` controls inside a button.
   */
  import type { Snippet } from 'svelte';
  import type { DayItem } from './types';
  import { itemDuration, itemTimeRange, taskChipTitle } from './types';
  import { CloudOff, Lock, MapPin, NotebookPen, Repeat, Target } from '$lib/icons';
  import { t } from 'svelte-i18n';

  const {
    item,
    onOpen,
    leading,
    actions,
  }: {
    item: DayItem;
    onOpen: () => void;
    leading?: Snippet;
    actions?: Snippet;
  } = $props();

  const task = $derived(item.kind === 'task' ? item.task : null);
  const duration = $derived(itemDuration(item));
  const goalTitle = $derived(
    task?.goal_title && task.goal_title !== task.title ? task.goal_title : null
  );
</script>

<div class={['event-item', { done: task?.done }]} style:--item-color={item.color}>
  {@render leading?.()}
  <div class="event-body">
    <span class="event-meta">
      <span class="event-time">{itemTimeRange(item) ?? $t('calendar.allDay')}</span>
      {#if duration}<span>{duration}</span>{/if}
      {#if item.kind === 'google'}<Lock size={10} />{/if}
      {#if task && task.recurrence !== 'NONE'}<Repeat size={10} />{/if}
      {#if task?.note_id}<NotebookPen size={10} />{/if}
      {#if task?.google_sync_pending}
        <span class="event-pending" title={$t('calendar.syncPending')}>
          <CloudOff size={11} />
          <span class="visually-hidden">{$t('calendar.syncPending')}</span>
        </span>
      {/if}
    </span>
    <button
      type="button"
      class="event-summary"
      title={task ? taskChipTitle(task) : item.label}
      onclick={onOpen}>{item.label}</button
    >
    {#if item.location}
      <span class="event-sub" title={item.location}>
        <MapPin size={11} /><span>{item.location}</span>
      </span>
    {/if}
    {#if goalTitle}
      <span class="event-sub goal" title={goalTitle}>
        <Target size={11} /><span>{goalTitle}</span>
      </span>
    {/if}
  </div>
  {#if actions}<div class="event-actions">{@render actions()}</div>{/if}
</div>

<style>
  .event-item {
    --edge: var(--item-color, var(--text-muted));
    position: relative;
    display: flex;
    align-items: center;
    gap: var(--s2_5);
    padding: var(--s2_5) var(--s2) var(--s2_5) var(--s3);
    border: 1px solid var(--border);
    border-left: 3px solid var(--edge);
    border-radius: var(--r);
    background: color-mix(in srgb, var(--edge) 7%, transparent);
    transition: background var(--t-fast);
  }

  .event-item:hover {
    background: color-mix(in srgb, var(--edge) 14%, transparent);
  }

  .event-item.done {
    opacity: 0.55;
  }

  .event-item.done .event-summary {
    text-decoration: line-through;
  }

  .event-body {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }

  .event-meta {
    display: flex;
    align-items: center;
    gap: var(--s2);
    font-family: var(--font-mono);
    font-size: 11px;
    font-variant-numeric: tabular-nums;
    color: var(--text-muted);
  }

  .event-pending {
    /* above the title's stretched hit area, so its tooltip shows */
    position: relative;
    z-index: 1;
    display: flex;
    color: var(--warning);
  }

  .event-time {
    color: var(--text-secondary);
  }

  .event-summary {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
    padding: 0;
    border: none;
    background: none;
    color: var(--text-primary);
    font-size: 14px;
    font-weight: 600;
    line-height: 1.35;
    text-align: left;
    overflow-wrap: anywhere;
    cursor: pointer;
  }

  .event-summary::after {
    content: '';
    position: absolute;
    inset: 0;
    border-radius: var(--r);
  }

  .event-summary:focus-visible {
    outline: none;
  }

  .event-summary:focus-visible::after {
    outline: 2px solid var(--xp);
    outline-offset: 1px;
  }

  .event-sub {
    display: flex;
    align-items: center;
    gap: var(--s1);
    min-width: 0;
    font-size: 12px;
    color: var(--text-muted);
  }

  .event-sub.goal {
    color: var(--link);
  }

  .event-sub span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* Above the title's stretched hit area. */
  .event-actions {
    position: relative;
    z-index: 1;
    display: flex;
    align-items: center;
    flex-shrink: 0;
  }
</style>
