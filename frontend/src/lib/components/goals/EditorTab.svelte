<script lang="ts">
  // "Editor" tab extracted from the /goals page (#1271 slice). The page owns
  // the data (goals/tags/notes lists, persisted filter/search prefs and the
  // pin set) — this component owns the toolbar, KPI rail, goal mutations and
  // the weekly-review banner. `goals` is $bindable because the mutations
  // rewrite the array (same contract as GoalInbox).
  import { resolve } from '$app/paths';
  import { Plus, CalendarClock } from '$lib/icons';
  import { api, type Goal, type GoalContext, type GoalReviewStatus, type Note, type Tag as TagType } from '$lib/api';
  import GoalFilters from '$lib/components/GoalFilters.svelte';
  import GoalList from '$lib/components/GoalList.svelte';
  import GoalStatsRail from '$lib/components/GoalStatsRail.svelte';
  import GoalUpcoming from '$lib/components/GoalUpcoming.svelte';
  import { applyGamificationResult, showXPGain } from '$lib/stores/gamification';
  import { planningAssignments } from '$lib/stores/planningCalendar';
  import {
    buildEditorRailStats,
    buildUpcomingWeek,
    formatFailConfig,
    getGoalColor,
    stateLabels,
    temporalityLabels,
  } from '$lib/utils/goalsDerived';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  interface Props {
    goals: Goal[];
    tags: TagType[];
    notes: Note[];
    /** True while the initial cold-load goals fetch is in flight (#2054). */
    loading?: boolean;
    /** Persisted by the page (userSettings `goalsUi.editorSearch`, debounced). */
    query?: string;
    /** Persisted by the page (`goals.editorFilter` pref, #1673). */
    filter?: string | null;
    /** Persisted by the page (`goals.editorContextFilter` pref, #1673). */
    contextFilter?: GoalContext | null;
    /** Weekly review status (#1817) — fetched once by the page; the skip
     *  action replaces it with the completed-cycle response. */
    reviewStatus: GoalReviewStatus | null;
    /** Persisted by the page in `goalsUi.pinnedGoalIds`. */
    pinnedGoals: Set<number>;
    /** Last goal opened in the editor — highlight across sessions (#1673). */
    selectedId: number | null;
    todayIso: string;
    onTogglePin: (goalId: number) => void;
    /** Opens the goal editor (/goals/[id]). */
    onOpen: (goal: Goal) => void;
    /** "Nuevo Objetivo" entry point — the page owns the panel. */
    onNew: () => void;
    /** Two-step delete lives in the page's confirm dialog. */
    onDelete: (goal: Goal) => void;
    /** Jump to the planning tab with a specific day selected. */
    onJumpToPlanning: (iso: string) => void;
  }

  let {
    goals = $bindable(),
    tags,
    notes,
    loading = false,
    query = $bindable(''),
    filter = $bindable<string | null>(null),
    contextFilter = $bindable<GoalContext | null>(null),
    reviewStatus = $bindable(),
    pinnedGoals,
    selectedId,
    todayIso,
    onTogglePin,
    onOpen,
    onNew,
    onDelete,
    onJumpToPlanning,
  }: Props = $props();

  let reviewSkipBusy = $state(false);

  async function completeGoal(id: number) {
    const result = await api.goals.complete(id);
    goals = goals.map((g) => (g.id === id ? result.goal : g));
    applyGamificationResult(result.gamification);
    showXPGain(result.gamification.xp_awarded);
  }

  async function failGoal(id: number) {
    const target = goals.find((g) => g.id === id);
    if (target && target.state === 'FAILED') {
      return updateGoalState(id, 'ACTIVE');
    }
    try {
      const result = await api.goals.fail(id);
      goals = goals.map((g) => (g.id === id ? result : g));
    } catch (e) {
      logger.error('Error al marcar como fallido:', e);
    }
  }

  async function updateGoalState(id: number, state: 'ACTIVE' | 'PAUSED' | 'CANCELLED') {
    try {
      const result = await api.goals.update(id, { state });
      goals = goals.map((g) => (g.id === id ? result : g));
    } catch (e) {
      logger.error('Error al actualizar estado:', e);
    }
  }

  // Weekly review entry point (#1817): the banner asks at most once per week;
  // skipping marks the cycle done with no penalty.
  async function skipWeeklyReview() {
    if (reviewSkipBusy) return;
    reviewSkipBusy = true;
    try {
      reviewStatus = await api.goals.reviewComplete(true);
    } catch (e) {
      logger.error('[goals] review skip failed:', e);
    } finally {
      reviewSkipBusy = false;
    }
  }

  // KPI rail stats + 7-day agenda — derived in $lib/utils/goalsDerived from
  // the already-loaded goals list and the shared planning assignments map
  // (today + next 6 days are prefetched by the page on mount).
  const editorRailStats = $derived.by(() =>
    buildEditorRailStats(goals, $planningAssignments, todayIso)
  );
  const upcomingWeek = $derived.by(() =>
    buildUpcomingWeek(goals, $planningAssignments, todayIso)
  );
</script>

{#if reviewStatus?.due}
  <!-- Weekly review prompt (#1817): offered at most once per week.
       Standalone for now — the daily-startup ritual (#1807) will embed
       the same GoalReviewFlow component in its locked UI. -->
  <div class="review-banner" role="note">
    <CalendarClock size={16} aria-hidden="true" />
    <div class="review-banner-text">
      <span class="review-banner-title">{$t('goalReview.bannerTitle')}</span>
      <span class="review-banner-sub">
        {$t('goalReview.bannerSub', { values: { active: reviewStatus.active_count } })}
      </span>
    </div>
    <a class="btn btn-primary review-banner-cta" href={resolve('/goals/review')}>
      {$t('goalReview.bannerCta')}
    </a>
    <button class="btn btn-ghost" onclick={skipWeeklyReview} disabled={reviewSkipBusy}>
      {$t('goalReview.bannerSkip')}
    </button>
  </div>
{/if}
<div class="editor-toolbar">
  <GoalFilters
    bind:query
    bind:filter
    bind:contextFilter
  />
  <button class="btn btn-primary new-goal-cta-inline" onclick={onNew}>
    <Plus size={16} />
    {$t('goalsPage.newGoal')}
  </button>
</div>
<div class="editor-body">
  <div class="editor-rail-col">
    <GoalStatsRail
      active={editorRailStats.active}
      completed={editorRailStats.completed}
      paused={editorRailStats.paused}
      todayTotal={editorRailStats.todayTotal}
      todayDone={editorRailStats.todayDone}
      total={editorRailStats.total}
    />
    <GoalUpcoming
      days={upcomingWeek}
      {todayIso}
      {getGoalColor}
      onSelectDay={onJumpToPlanning}
    />
  </div>
  <GoalList
    {goals}
    {loading}
    {query}
    {filter}
    {contextFilter}
    pinned={pinnedGoals}
    {selectedId}
    {tags}
    {notes}
    {getGoalColor}
    TEMPORALITY_LABELS={temporalityLabels($t)}
    STATE_LABELS={stateLabels($t)}
    formatFailConfig={(config) => formatFailConfig(config, $t)}
    onTogglePin={onTogglePin}
    onClick={onOpen}
    onComplete={completeGoal}
    onFail={failGoal}
    onDelete={onDelete}
    onArchive={(id) => {
      const target = goals.find((g) => g.id === id);
      if (target) {
        updateGoalState(id, target.state === 'CANCELLED' ? 'ACTIVE' : 'CANCELLED');
      }
    }}
    onNew={onNew}
  />
</div>

<style>
  /* Editor tab — slim toolbar + KPI rail + dense goal rows (metrics-view
     layout). The tab keeps its framed container; the body splits into a
     fixed rail and a scrolling list. */
  /* Weekly review prompt (#1817) — boxed interior panel above the toolbar. */
  .review-banner {
    display: flex;
    align-items: center;
    gap: var(--s3);
    margin: 10px 0 0;
    padding: var(--s2) var(--s3);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--accent);
    flex-shrink: 0;
    flex-wrap: wrap;
  }
  .review-banner-text {
    flex: 1;
    min-width: 160px;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .review-banner-title {
    font-size: 12px;
    font-weight: 650;
    color: var(--text-primary);
  }
  .review-banner-sub {
    font-size: 11px;
    color: var(--text-muted);
  }
  .review-banner-cta {
    height: 30px;
    padding: 0 12px;
    font-size: 12px;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
  }

  .editor-toolbar {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 52px;
    box-sizing: border-box;
    padding: 10px 0;
    border-bottom: 1px solid var(--border-light);
    background: color-mix(in srgb, var(--surface) 72%, transparent);
    flex-shrink: 0;
    flex-wrap: wrap;
  }
  .new-goal-cta-inline {
    height: 36px;
    padding: 0 14px;
    white-space: nowrap;
  }
  .editor-toolbar .new-goal-cta-inline {
    margin-left: auto;
    flex-shrink: 0;
    height: 32px;
    box-sizing: border-box;
    padding-block: 0;
  }
  .editor-body {
    flex: 1;
    min-height: 0;
    display: grid;
    /* First track mirrors .gf-search (min(240px, 24vw)) so the rail's right
       edge lands on the same vertical line as the search field above. */
    grid-template-columns: min(240px, 24vw) minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr);
    gap: var(--s3);
    padding: var(--s2) 0 var(--s3);
    align-items: stretch;
  }
  .editor-rail-col {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-height: 0;
    overflow: hidden;
  }
  @media (max-width: 900px) {
    .editor-body {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: none;
    }
  }
  @media (max-width: 768px) {
    .editor-toolbar {
      flex-direction: column;
      align-items: stretch;
      gap: var(--s2);
    }
    .new-goal-cta-inline {
      width: 100%;
      justify-content: center;
    }
  }
</style>
