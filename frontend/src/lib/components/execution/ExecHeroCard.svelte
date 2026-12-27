<script lang="ts">
  import type { Goal } from '$lib/api';
  import { running as pomRunning, secondsLeft, toggleTimer } from '$lib/stores/pomodoro';
  import { isActive as focusActive, startFocusMode, stopFocusMode } from '$lib/stores/focusMode';
  import { goalPriorityLabel } from '$lib/utils/goalTriage';
  import type { ExecutionItem } from '$lib/utils/executionQueue';
  import { Check, Crosshair, Pause, Timer } from '$lib/icons';
  import { t } from 'svelte-i18n';

  /**
   * «Siguiente» hero card (#1201) — dense 2-row command strip for the item
   * currently at the head of the execution queue: kind/priority/context
   * chips + complete/pause/pomodoro/focus actions on top, title + goal
   * progress/meta below.
   */

  const {
    item,
    busy,
    onComplete,
    onPause,
  }: {
    item: ExecutionItem;
    busy: boolean;
    onComplete: (_item: ExecutionItem) => void;
    onPause: (_item: ExecutionItem) => void;
  } = $props();

  const pomTime = $derived(
    `${String(Math.floor($secondsLeft / 60)).padStart(2, '0')}:${String($secondsLeft % 60).padStart(
      2,
      '0'
    )}`
  );

  function contextLabel(ctx: Goal['context']): string {
    if (ctx === 'MORNING') return $t('goalsPage.contextMorning');
    if (ctx === 'NIGHT') return $t('goalsPage.contextNight');
    return $t('goalsPage.contextAny');
  }

  function prioLabel(it: ExecutionItem): string {
    if (it.kind === 'goal') return goalPriorityLabel(it.goal.priority);
    return $t(`executionPage.prio.${it.task.priority.toLowerCase()}`);
  }

  function prioClass(it: ExecutionItem): string {
    if (it.kind === 'goal') return 'prio prio-goal';
    return `prio prio-${it.task.priority.toLowerCase()}`;
  }

  function toggleFocus(): void {
    if ($focusActive) {
      stopFocusMode();
    } else {
      // Link the focus session to the hero goal's note so the overlay can
      // show its title (startFocusMode accepts a note id, #focusSession).
      const nid = item.kind === 'goal' ? item.goal.note_id : null;
      startFocusMode(nid != null ? String(nid) : undefined);
    }
  }
</script>

<section class="hero card" aria-label={$t('executionPage.next')}>
  <div class="hero-top">
    <span class="hero-label">{$t('executionPage.next')}</span>
    <span class="kind-chip">
      {item.kind === 'goal' ? $t('executionPage.kindGoal') : $t('executionPage.kindTask')}
    </span>
    <span class={prioClass(item)}>{prioLabel(item)}</span>
    {#if item.kind === 'goal' && item.goal.context !== 'ANY'}
      <span class="ctx-chip">{contextLabel(item.goal.context)}</span>
    {/if}
    {#if item.startTime}
      <span class="time-chip mono">{item.startTime}</span>
    {/if}

    <div class="hero-actions">
      <button
        class="btn btn-primary hero-cta"
        disabled={busy}
        onclick={() => onComplete(item)}
      >
        <Check size={14} />
        {$t('executionPage.complete')}
      </button>
      {#if item.kind === 'goal'}
        <button
          class="btn hero-pause"
          disabled={busy}
          onclick={() => onPause(item)}
          title={$t('executionPage.pause')}
          aria-label={$t('executionPage.pause')}
        >
          <Pause size={13} />
        </button>
      {/if}
      <button
        class="btn btn-ghost hero-tool"
        class:active={$pomRunning}
        onclick={toggleTimer}
        title={$pomRunning
          ? $t('executionPage.pausePomodoro')
          : $t('executionPage.startPomodoro')}
      >
        <Timer size={13} />
        <span class="mono">{$pomRunning ? pomTime : ''}</span>
      </button>
      <button
        class="btn btn-ghost hero-tool"
        class:active={$focusActive}
        onclick={toggleFocus}
        title={$focusActive
          ? $t('executionPage.stopFocus')
          : $t('executionPage.startFocus')}
        aria-label={$focusActive
          ? $t('executionPage.stopFocus')
          : $t('executionPage.startFocus')}
      >
        <Crosshair size={13} />
      </button>
    </div>
  </div>

  <div class="hero-bottom">
    <h2 class="hero-title">{item.title}</h2>
    <div class="hero-meta">
      {#if item.kind === 'goal' && item.goal.measurement_type === 'COUNT' && item.goal.target_value > 1}
        <span class="hero-progress caption mono">
          {item.goal.current_value}/{item.goal.target_value} ·
          {Math.round(item.goal.progress_pct)}%
        </span>
      {/if}
      {#if item.kind === 'goal'}
        <span class="meta-chip">
          {$t(`analyticsPage.goals.temporalities.${item.goal.temporality}`)}
        </span>
        <span class="meta-chip">
          {$t(`executionPage.measurement.${item.goal.measurement_type}`)}
        </span>
      {/if}
    </div>
  </div>
</section>

<style>
  .hero {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3) var(--s4);
    border-color: color-mix(in srgb, var(--xp) 35%, var(--border));
    background:
      linear-gradient(135deg, color-mix(in srgb, var(--xp) 7%, transparent) 0%, transparent 45%),
      var(--surface);
  }

  .hero-top {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s2);
  }

  .hero-label {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.18em;
    color: var(--xp);
    text-transform: uppercase;
  }

  .kind-chip,
  .ctx-chip {
    font-size: 10px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }

  .prio {
    font-size: 10px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid currentColor;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    white-space: nowrap;
  }
  .prio-goal {
    color: var(--xp-text);
  }
  .prio-urgent {
    color: var(--error);
  }
  .prio-high {
    color: var(--warning);
  }
  .prio-medium {
    color: var(--xp-text);
  }
  .prio-low {
    color: var(--text-muted);
  }

  .time-chip {
    font-size: 11px;
    color: var(--text-muted);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 2px 8px;
    white-space: nowrap;
  }

  .hero-bottom {
    display: flex;
    align-items: center;
    gap: var(--s3);
    min-width: 0;
  }

  .hero-title {
    margin: 0;
    flex: 1;
    min-width: 0;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.3;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .hero-meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: var(--s1);
    flex-shrink: 0;
  }

  .meta-chip {
    font-size: 10px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  .hero-progress {
    font-size: 12px;
  }

  .caption {
    font-size: 12px;
    color: var(--text-muted);
  }

  .hero-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s1_5);
    margin-left: auto;
  }

  .hero-cta {
    font-size: 12px;
    padding: var(--s1_5) var(--s3);
    font-weight: 600;
  }

  .hero-pause {
    width: 30px;
    height: 30px;
    padding: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    color: var(--text-muted);
  }
  .hero-pause:hover {
    color: var(--text-primary);
  }

  .hero-tool {
    padding: var(--s1_5) var(--s2_5);
    font-size: 11px;
    gap: var(--s1);
  }

  .btn.active {
    color: var(--xp);
    border-color: var(--xp);
  }

  @media (max-width: 640px) {
    .hero-title {
      font-size: 15px;
      white-space: normal;
    }
    .hero-bottom {
      flex-wrap: wrap;
    }
    .hero-meta {
      justify-content: flex-start;
    }
    .hero-actions {
      margin-left: 0;
      width: 100%;
    }
  }
</style>
