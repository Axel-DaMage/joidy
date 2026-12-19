<script lang="ts">
  // GoalReviewFlow — weekly goal review walk (#1817).
  //
  // Embeddable by design: the component fetches its own status + goal list
  // and reports through callbacks, so the daily-startup ritual (#1807) can
  // later mount it inside its locked UI without changes — the ritual only
  // needs to provide onFinished/onSkipped.
  //
  // Per-goal decisions apply immediately (state mutation + server-side
  // decision record), which makes the flow resumable: reopening it resumes
  // at the first undecided goal of the current cycle.
  import { onMount } from 'svelte';
  import { Pause, Archive, Check, CalendarClock, TriangleAlert, Target } from '$lib/icons';
          import { t } from 'svelte-i18n';
  import { api, type Goal, type GoalReviewStatus } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { formatRelativeDate } from '$lib/utils/date';
  import { goalPriorityLabel } from '$lib/utils/goalTriage';
  import { TEMPORALITY_COLORS } from '$lib/utils/goalColors';
  import { rise } from '$lib/utils/motion';
  import ProgressBar from './ProgressBar.svelte';
  import EmptyState from './EmptyState.svelte';
  import StreakIcon from './StreakIcon.svelte';
  import {
    applyReviewAction,
    countReviewDecisions,
    createReviewSession,
    currentReviewGoal,
    isReviewFinished,
    reviewProgress,
    type GoalReviewAction,
    type GoalReviewSession,
  } from '$lib/utils/goalReview';

  interface Props {
    /** Called when the walk finishes (or when there is nothing to review). */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onFinished?: (finalStatus: GoalReviewStatus | null) => void;
    /** Called when the user skips this week's review — never a penalty. */
    onSkipped?: () => void;
    /** Bindable review status — pre-seed it if the host already fetched it;
     *  the component writes back every refresh (decisions, settings changes)
     *  so the host always sees the freshest value. */
    status?: GoalReviewStatus | null;
    /** Optional pre-fetched goal list; fetched when omitted. */
    goals?: Goal[] | null;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    onFinished,
    onSkipped,
    status = $bindable<GoalReviewStatus | null>(null),
    goals: goalsProp = null,
  }: Props = $props();
  /* eslint-enable prefer-const */
  let session = $state<GoalReviewSession | null>(null);
  let loading = $state(true);
  let loadError = $state('');
  let busy = $state(false);
  let finishing = $state(false);
  /** Number of goals the server had already decided when the session began. */
  let serverDecided = $state(0);
  /** Live count of still-active goals — ticks down as pause/archive lands. */
  let liveActiveCount = $state(0);

  const current = $derived(session ? currentReviewGoal(session) : null);
  const finished = $derived(session !== null && isReviewFinished(session));
  const doneCount = $derived(session ? reviewProgress(session, serverDecided) : 0);
  const summary = $derived(session ? countReviewDecisions(session) : null);
  const cap = $derived(status?.ritual_active_goal_cap ?? 7);
  const overCap = $derived(liveActiveCount > cap);

  // Same color contract as the goals board / ritual StepChoose: explicit
  // goal.color wins, else the temporality palette — the reviewed goal keeps
  // its own accent through the card, icon and progress bar (#1898).
  function goalColor(goal: Goal): string {
    if (goal.color) return goal.color;
    return TEMPORALITY_COLORS[goal.temporality] ?? 'var(--accent)';
  }

  const currentColor = $derived(current ? goalColor(current) : 'var(--accent)');

  const TEMPORALITY_KEYS: Record<string, string> = {
    DAILY: 'temporalityDaily',
    WEEKLY: 'temporalityWeekly',
    MONTHLY: 'temporalityMonthly',
    ANNUAL: 'temporalityAnnual',
    ONEOFF: 'temporalityOneoff',
  };

  onMount(async () => {
    try {
      const [fetchedStatus, fetchedGoals] = await Promise.all([
        status ? Promise.resolve(status) : api.goals.reviewStatus(),
        goalsProp ? Promise.resolve(goalsProp) : api.goals.list(0, 1000),
      ]);
      status = fetchedStatus;
      serverDecided = fetchedStatus?.decided_ids.length ?? 0;
      liveActiveCount = fetchedStatus?.active_count ?? 0;
      session = createReviewSession(fetchedGoals ?? [], fetchedStatus?.decided_ids ?? []);
    } catch (e) {
      logger.error('[goal-review] load failed:', e);
      loadError = $t('goalReview.loadError');
    } finally {
      loading = false;
    }
  });

  async function decide(action: GoalReviewAction) {
    const goal = current;
    if (!goal || busy || !session) return;
    busy = true;
    try {
      if (action === 'pause') {
        await api.goals.pause(goal.id);
        liveActiveCount -= 1;
      } else if (action === 'archive') {
        await api.goals.update(goal.id, { state: 'CANCELLED' });
        liveActiveCount -= 1;
      }
      // Keep-active needs no mutation. Every decision (including keep) is
      // recorded server-side so an interrupted review resumes in place.
      const next = await api.goals.reviewDecision(goal.id);
      status = next;
      session = applyReviewAction(session, goal.id, action);
    } catch (e) {
      logger.error('[goal-review] decision failed:', e);
    } finally {
      busy = false;
    }
  }

  async function finish(skipped: boolean) {
    if (finishing) return;
    finishing = true;
    try {
      const finalStatus = await api.goals.reviewComplete(skipped);
      status = finalStatus;
      if (skipped) onSkipped?.();
      else onFinished?.(finalStatus);
    } catch (e) {
      logger.error('[goal-review] complete failed:', e);
      // Even on a failed record, leave the flow — the decision mutations
      // already landed; only the weekly stamp is missing.
      if (skipped) onSkipped?.();
      else onFinished?.(status);
    } finally {
      finishing = false;
    }
  }

  function onKeydown(e: KeyboardEvent) {
    if (loading || busy || finishing || finished || !current) return;
    const target = e.target as HTMLElement | null;
    if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      decide('keep');
    } else if (e.key === 'p' || e.key === 'P') {
      e.preventDefault();
      decide('pause');
    } else if (e.key === 'a' || e.key === 'A') {
      e.preventDefault();
      decide('archive');
    }
  }
</script>

<svelte:window onkeydown={onKeydown} />

<div class="grf" role="region" aria-label={$t('goalReview.title')}>
  {#if loading}
    <div class="grf-card grf-loading" aria-busy="true">
      <span class="grf-loading-text">{$t('goalReview.loading')}</span>
    </div>
  {:else if loadError}
    <div class="grf-card">
      <EmptyState message={loadError} />
    </div>
  {:else if session && status}
    <header class="grf-head">
      <div class="grf-head-title">
        <CalendarClock size={16} aria-hidden="true" />
        <h2>{$t('goalReview.title')}</h2>
      </div>
      <div class="grf-head-meta">
        <span
          class="grf-cap"
          class:over={overCap}
          title={$t('goalReview.capHint')}
        >
          {$t('goalReview.activeVsCap', { values: { active: liveActiveCount, cap } })}
        </span>
        {#if !finished}
          <span class="grf-progress mono">
            {$t('goalReview.progress', { values: { done: doneCount, total: session.total } })}
          </span>
        {/if}
      </div>
    </header>

    {#if !finished && session.total > 0}
      <ProgressBar
        value={doneCount}
        max={session.total}
        color="var(--accent)"
        height={4}
        label={$t('goalReview.progress', { values: { done: doneCount, total: session.total } })}
      />
    {/if}

    {#if overCap && !finished}
      <div class="grf-cap-warn" role="note">
        <TriangleAlert size={14} aria-hidden="true" />
        <span>{$t('goalReview.overCap', { values: { active: liveActiveCount, cap } })}</span>
      </div>
    {/if}

    {#if finished}
      <div class="grf-card grf-done" in:rise>
        <h3>{$t('goalReview.doneTitle')}</h3>
        {#if session.total === 0}
          <p class="grf-done-sub">{$t('goalReview.empty')}</p>
        {:else if summary}
          <p class="grf-done-sub">
            {$t('goalReview.doneSummary', {
              values: {
                kept: summary.keep,
                paused: summary.pause,
                archived: summary.archive,
              },
            })}
          </p>
        {/if}
        {#if overCap}
          <p class="grf-done-cap">{$t('goalReview.stillOverCap', { values: { active: liveActiveCount, cap } })}</p>
        {/if}
        <button class="btn btn-primary" onclick={() => finish(false)} disabled={finishing}>
          {$t('goalReview.finish')}
        </button>
      </div>
    {:else if current}
      <!-- Walk layout: the goal card owns the wide left column, the decision
           rail sits alongside it — stacked full-width buttons can never wrap
           to two lines, whatever the locale (#1898). -->
      <div class="grf-walk">
        {#key current.id}
          <div class="grf-card grf-goal" style="--goal-color: {currentColor}" in:rise>
            <div class="grf-goal-top">
              <span class="grf-goal-icon" aria-hidden="true">
                {#if current.fail_emoji}
                  <StreakIcon name={current.fail_emoji} size={18} color={currentColor} />
                {:else}
                  <Target size={17} color="var(--goal-color)" />
                {/if}
              </span>
              <span class="grf-goal-title">{current.title}</span>
              {#if current.priority > 0}
                <span class="grf-chip grf-prio">{goalPriorityLabel(current.priority)}</span>
              {/if}
              <span class="grf-chip">{$t(`goalReview.${TEMPORALITY_KEYS[current.temporality] ?? 'temporalityOneoff'}`)}</span>
            </div>
            {#if current.description}
              <p class="grf-goal-desc">{current.description}</p>
            {/if}
            <div class="grf-goal-progress">
              <ProgressBar value={current.progress_pct} color="var(--goal-color)" height={5} />
              <span class="grf-pct mono">{current.progress_pct}%</span>
            </div>
            <div class="grf-goal-meta">
              <span>{$t('goalReview.lastActivity', { values: { when: formatRelativeDate(current.updated_at) } })}</span>
              {#if current.measurement_type === 'COUNT'}
                <span class="grf-goal-count mono">{current.current_value}/{current.target_value}</span>
              {/if}
            </div>
          </div>
        {/key}

        <div class="grf-side">
          <div class="grf-actions">
            <button class="grf-btn grf-keep" onclick={() => decide('keep')} disabled={busy}>
              <Check size={15} />
              <span class="grf-btn-label">{$t('goalReview.keepActive')}</span>
              <kbd>Enter</kbd>
            </button>
            <button class="grf-btn grf-pause" onclick={() => decide('pause')} disabled={busy}>
              <Pause size={15} />
              <span class="grf-btn-label">{$t('goalReview.pause')}</span>
              <kbd>P</kbd>
            </button>
            <button class="grf-btn grf-archive" onclick={() => decide('archive')} disabled={busy}>
              <Archive size={15} />
              <span class="grf-btn-label">{$t('goalReview.archive')}</span>
              <kbd>A</kbd>
            </button>
          </div>
          <button class="grf-skip" onclick={() => finish(true)} disabled={finishing}>
            {$t('goalReview.skipWeek')}
          </button>
        </div>
      </div>
    {/if}
  {/if}
</div>

<style>
  .grf {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    max-width: 880px;
    margin: 0 auto;
    width: 100%;
  }

  .grf-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
  }
  .grf-head-title {
    display: flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-primary);
  }
  .grf-head-title h2 {
    margin: 0;
    font-size: 15px;
    font-weight: 650;
  }
  .grf-head-meta {
    display: flex;
    align-items: center;
    gap: var(--s2);
    font-size: 11px;
    color: var(--text-muted);
  }
  .grf-cap {
    font-family: var(--font-mono);
    padding: 2px 8px;
    border-radius: var(--r);
    background: var(--surface-hover);
  }
  .grf-cap.over {
    color: var(--warning, #f59e0b);
    background: color-mix(in srgb, var(--warning, #f59e0b) 14%, transparent);
  }
  .grf-progress {
    font-family: var(--font-mono);
  }

  .grf-cap-warn {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    font-size: 12px;
    color: var(--warning, #f59e0b);
    background: color-mix(in srgb, var(--warning, #f59e0b) 10%, var(--surface));
    border: 1px solid color-mix(in srgb, var(--warning, #f59e0b) 35%, var(--border));
    border-radius: var(--r);
  }

  .grf-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    gap: var(--s2);
  }
  .grf-loading {
    align-items: center;
    padding: var(--s3);
  }
  .grf-loading-text {
    font-size: 12px;
    color: var(--text-muted);
  }

  /* Two-column walk: goal card takes the free width, the decision rail keeps
     a fixed column so each action button stays single-line (#1898). */
  .grf-walk {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 248px;
    gap: var(--s3);
    align-items: start;
  }

  .grf-side {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    min-width: 0;
  }

  /* Goal card tinted by the goal's own accent — same --goal-color contract
     as GoalRow / ritual StepChoose. */
  .grf-goal {
    background: linear-gradient(
      90deg,
      color-mix(in srgb, var(--goal-color) 10%, transparent) 0%,
      color-mix(in srgb, var(--goal-color) 4%, var(--surface)) 38%,
      var(--surface) 76%
    );
    border: 1px solid color-mix(in srgb, var(--goal-color) 38%, var(--border));
    border-left: 4px solid var(--goal-color);
  }

  .grf-goal-top {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-width: 0;
  }
  .grf-goal-icon {
    flex-shrink: 0;
    width: 34px;
    height: 34px;
    background: color-mix(in srgb, var(--goal-color) 18%, transparent);
    border: 1px solid color-mix(in srgb, var(--goal-color) 30%, transparent);
    border-radius: calc(var(--r) * 2);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .grf-goal-title {
    flex: 1;
    min-width: 0;
    font-size: 15px;
    font-weight: 650;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .grf-chip {
    flex-shrink: 0;
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    padding: 2px 7px;
    border-radius: var(--r);
    background: var(--surface-hover);
  }
  .grf-prio {
    color: var(--accent);
    font-weight: 700;
  }
  .grf-goal-desc {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .grf-goal-progress {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }
  .grf-goal-progress :global(.progress-track) {
    flex: 1;
  }
  .grf-pct {
    font-size: 11px;
    font-weight: 600;
    color: var(--goal-color);
  }
  .grf-goal-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
    font-size: 11px;
    color: var(--text-muted);
  }
  .grf-goal-count {
    font-size: 10px;
  }

  .grf-actions {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
  }
  .grf-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    width: 100%;
    height: 38px;
    padding: 0 var(--s3);
    font-size: 12px;
    font-weight: 600;
    /* Actions must stay on a single line in every locale (#1898). */
    white-space: nowrap;
    border-radius: var(--r);
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text-secondary);
    cursor: pointer;
    transition:
      background var(--t-fast),
      border-color var(--t-fast),
      color var(--t-fast);
  }
  .grf-btn-label {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .grf-btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .grf-btn kbd {
    margin-left: auto;
    font-family: var(--font-mono);
    font-size: 9px;
    padding: 1px 5px;
    border-radius: calc(var(--r) * 0.75);
    border: 1px solid var(--border);
    color: var(--text-muted);
  }
  .grf-keep:hover:not(:disabled) {
    color: var(--success, #22c55e);
    border-color: color-mix(in srgb, var(--success, #22c55e) 45%, var(--border));
    background: color-mix(in srgb, var(--success, #22c55e) 8%, var(--surface));
  }
  .grf-pause:hover:not(:disabled) {
    color: var(--warning, #f59e0b);
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 45%, var(--border));
    background: color-mix(in srgb, var(--warning, #f59e0b) 8%, var(--surface));
  }
  .grf-archive:hover:not(:disabled) {
    color: var(--error, #ef4444);
    border-color: color-mix(in srgb, var(--error, #ef4444) 45%, var(--border));
    background: color-mix(in srgb, var(--error, #ef4444) 8%, var(--surface));
  }

  .grf-skip {
    align-self: center;
    background: none;
    border: none;
    font-size: 11px;
    color: var(--text-muted);
    cursor: pointer;
    text-decoration: underline;
    text-underline-offset: 3px;
  }
  .grf-skip:hover:not(:disabled) {
    color: var(--text-primary);
  }

  /* Narrow viewports: the decision rail drops under the card, still as
     stacked full-width buttons — single-line is guaranteed at any width. */
  @media (max-width: 680px) {
    .grf-walk {
      grid-template-columns: 1fr;
    }
  }

  .grf-done {
    align-items: center;
    align-self: center;
    text-align: center;
    gap: var(--s2);
    padding: var(--s4) var(--s5);
    width: min(560px, 100%);
    box-sizing: border-box;
  }
  .grf-done h3 {
    margin: 0;
    font-size: 15px;
    color: var(--text-primary);
  }
  .grf-done-sub {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
  }
  .grf-done-cap {
    margin: 0;
    font-size: 11px;
    color: var(--warning, #f59e0b);
  }
</style>
