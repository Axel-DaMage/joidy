<script lang="ts">
  /**
   * Step 3 — Choose (#1809 + #1810): pick 1 primary + up to `limit` secondary
   * goals from the deterministic shortlist, plus unlimited light tasks.
   * When `GET /ritual/shortlist` 404s the component degrades to the top
   * active goals by priority with a sensible base limit.
   */
  import { t } from 'svelte-i18n';
  import { api, type Goal, type RitualShortlist } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { showNotification } from '$lib/stores/notifications';
  import { popIn, staggerDelay } from '$lib/utils/motion';
  import { TEMPORALITY_COLORS } from '$lib/utils/goalColors';
  import type { RitualContext } from './pipeline';
  import { Star, Plus, X, Feather } from '$lib/icons';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    ctx = $bindable<RitualContext>(),
    shortlist,
    goals,
    lightTasks = $bindable<string[]>([]),
    onGoalCreated,
  }: {
    ctx: RitualContext;
    shortlist: RitualShortlist | null;
    goals: Goal[];
    lightTasks: string[];
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onGoalCreated?: (goal: Goal) => void;
  } = $props();
  /* eslint-enable prefer-const */

  interface Candidate {
    goal: Goal;
    reasons: string[];
    score: number;
  }

  // Goals created inline during this step were not part of the shortlist
  // computed when the takeover opened. Keep them visible at the top so a
  // fresh user is never hard-locked by an empty active-goal list.
  let createdCandidates = $state<Candidate[]>([]);

  // Ranked candidates: inline-created goals first, then the server's
  // shortlist, else the top active goals by priority (the documented fallback
  // for a missing #1810 backend).
  const candidates = $derived.by((): Candidate[] => {
    const base = shortlist
      ? shortlist.candidates.flatMap((item) => {
          const goal = goals.find((g) => g.id === item.goal_id);
          return goal ? [{ goal, reasons: item.reasons, score: item.priority }] : [];
        })
      : [...goals]
          .filter((goal) => goal.state === 'ACTIVE' && !goal.is_completed)
          .sort((a, b) => b.priority - a.priority)
          .slice(0, 8)
          .map((goal) => ({ goal, reasons: [], score: goal.priority }));
    const listed = new Set(base.map((cand) => cand.goal.id));
    return [...createdCandidates.filter((cand) => !listed.has(cand.goal.id)), ...base];
  });

  function reasonLabel(reason: string): string {
    const key = `ritual.choose.reasons.${reason}`;
    const translated = $t(key);
    // svelte-i18n echoes the key back when it's missing — fall through to a
    // generic label so unknown reason codes still read sensibly.
    return translated === key ? $t('ritual.choose.reasons.other') : translated;
  }

  // Same color contract as the goals board (getGoalColor in
  // routes/goals/+page.svelte): explicit goal.color wins, else the
  // temporality palette — every candidate card is tinted by its own color.
  function goalColor(goal: Goal): string {
    if (goal.color) return goal.color;
    return TEMPORALITY_COLORS[goal.temporality] ?? 'var(--today)';
  }

  function selectPrimary(goalId: number): void {
    if (ctx.primaryGoalId === goalId) return;
    ctx.primaryGoalId = goalId;
    // A goal can't be primary AND secondary at once.
    ctx.secondaryGoalIds = ctx.secondaryGoalIds.filter((id) => id !== goalId);
  }

  function toggleSecondary(goalId: number): void {
    if (ctx.primaryGoalId === goalId) return;
    // Dead-end guard: the step can't continue without a primary, so the
    // first pick auto-promotes to primary instead of leaving the Continue
    // button silently disabled (#1878 feedback).
    if (ctx.primaryGoalId === null && !ctx.secondaryGoalIds.includes(goalId)) {
      selectPrimary(goalId);
      return;
    }
    if (ctx.secondaryGoalIds.includes(goalId)) {
      ctx.secondaryGoalIds = ctx.secondaryGoalIds.filter((id) => id !== goalId);
    } else if (ctx.secondaryGoalIds.length < ctx.secondaryLimit) {
      ctx.secondaryGoalIds = [...ctx.secondaryGoalIds, goalId];
    }
  }

  // Keep the ordering list used by degraded scheduling in sync with picks.
  $effect(() => {
    ctx.orderedGoalIds = [
      ...(ctx.primaryGoalId !== null ? [ctx.primaryGoalId] : []),
      ...ctx.secondaryGoalIds,
    ];
  });

  let lightDraft = $state('');

  function addLightTask(): void {
    const title = lightDraft.trim();
    if (!title) return;
    lightTasks = [...lightTasks, title];
    lightDraft = '';
  }

  function removeLightTask(index: number): void {
    lightTasks = lightTasks.filter((_, i) => i !== index);
  }

  let goalDraft = $state('');
  let creatingGoal = $state(false);

  async function createPrimaryGoal(): Promise<void> {
    const title = goalDraft.trim();
    if (!title || creatingGoal) return;
    creatingGoal = true;
    try {
      const goal = await api.goals.create({
        title,
        temporality: 'ONEOFF',
        context: 'ANY',
        state: 'ACTIVE',
      });
      createdCandidates = [{ goal, reasons: [], score: goal.priority }, ...createdCandidates];
      selectPrimary(goal.id);
      onGoalCreated?.(goal);
      goalDraft = '';
    } catch (e) {
      logger.error('[ritual] create primary goal failed:', e);
      showNotification($t('ritual.choose.createError'), 'error');
    } finally {
      creatingGoal = false;
    }
  }
</script>

<div class="step-choose">
  <h2 class="step-title">{$t('ritual.steps.choose.title')}</h2>
  <p class="step-hint">
    {$t('ritual.steps.choose.hint', { values: { limit: ctx.secondaryLimit } })}
    <span class="limit-source caption">
      {$t(`ritual.choose.limitSource.${shortlist?.limit_source ?? 'base'}`)}
    </span>
  </p>

  <div class="choose-list" role="listbox" aria-label={$t('ritual.steps.choose.title')} aria-multiselectable="true">
    {#each candidates as cand, i (cand.goal.id)}
      {const isPrimary = $derived(ctx.primaryGoalId === cand.goal.id)}
      {const isSecondary = $derived(ctx.secondaryGoalIds.includes(cand.goal.id))}
      {const secondaryFull =
        $derived(!isSecondary && ctx.secondaryGoalIds.length >= ctx.secondaryLimit)}
      <div
        class={['choose-item', { primary: isPrimary, secondary: isSecondary }]}
        style="--goal-color: {goalColor(cand.goal)}"
        in:popIn={{ delay: staggerDelay(i) }}
      >
        <button
          type="button"
          class="choose-primary-btn"
          role="radio"
          aria-checked={isPrimary}
          title={$t('ritual.choose.makePrimary')}
          aria-label={$t('ritual.choose.makePrimary')}
          onclick={() => selectPrimary(cand.goal.id)}
        >
          <Star size={14} fill={isPrimary ? 'currentColor' : 'none'} />
        </button>
        <span class="choose-main">
          <span class="choose-title">
            <span class="goal-dot" aria-hidden="true"></span>
            {cand.goal.title}
          </span>
          <span class="choose-sub caption">
            {#if isPrimary}<span class="choose-role role-primary">{$t('ritual.choose.primary')}</span>{/if}
            {#if isSecondary}<span class="choose-role role-secondary">{$t('ritual.choose.secondary')}</span>{/if}
            {#if cand.reasons.length > 0}
              <span class="choose-reasons">
                {cand.reasons.map(reasonLabel).join(' · ')}
              </span>
            {/if}
          </span>
        </span>
        <button
          type="button"
          class="btn btn-ghost choose-secondary-btn"
          disabled={!isSecondary && (isPrimary || secondaryFull)}
          aria-pressed={isSecondary}
          onclick={() => toggleSecondary(cand.goal.id)}
        >
          {#if isSecondary}
            <X size={12} />
            {$t('ritual.choose.removeSecondary')}
          {:else}
            <Plus size={12} />
            {$t('ritual.choose.addSecondary')}
          {/if}
        </button>
      </div>
    {:else}
      <div class="choose-empty-panel">
        <p class="caption choose-empty">{$t('ritual.choose.noGoals')}</p>
        <p class="caption choose-create-hint">{$t('ritual.choose.createFirstHint')}</p>
        <form
          class="goal-create"
          onsubmit={(e) => {
            e.preventDefault();
            void createPrimaryGoal();
          }}
        >
          <input
            class="input goal-input"
            type="text"
            bind:value={goalDraft}
            placeholder={$t('ritual.choose.createPlaceholder')}
            aria-label={$t('ritual.choose.createPlaceholder')}
            maxlength="200"
          />
          <button
            type="submit"
            class="btn btn-primary goal-create-btn"
            disabled={!goalDraft.trim() || creatingGoal}
          >
            {$t('ritual.choose.createAction')}
          </button>
        </form>
      </div>
    {/each}
  </div>

  <div class="light-block">
    <span class="checkin-label">
      <Feather size={11} />
      {$t('ritual.choose.lightTasks')}
    </span>
    <form
      class="light-add"
      onsubmit={(e) => {
        e.preventDefault();
        addLightTask();
      }}
    >
      <input
        class="input light-input"
        type="text"
        bind:value={lightDraft}
        placeholder={$t('ritual.choose.lightPlaceholder')}
        aria-label={$t('ritual.choose.lightPlaceholder')}
        maxlength="200"
      />
      <button type="submit" class="btn btn-ghost" disabled={!lightDraft.trim()} aria-label={$t('ritual.choose.addLight')}>
        <Plus size={14} />
      </button>
    </form>
    {#if lightTasks.length > 0}
      <ul class="light-list">
        {#each lightTasks as task, i (i)}
          <li class="light-item">
            <span class="light-title">{task}</span>
            <button
              type="button"
              class="btn btn-ghost triage-btn"
              aria-label={$t('common.delete')}
              onclick={() => removeLightTask(i)}
            >
              <X size={12} />
            </button>
          </li>
        {/each}
      </ul>
    {/if}
  </div>
</div>

<style>
  .step-choose {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    min-height: 0;
    text-align: center;
    width: 100%;
  }

  .step-title {
    margin: 0;
    font-size: 22px;
    font-weight: 700;
  }

  .step-hint {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    max-width: 60ch;
  }

  .limit-source {
    font-style: italic;
  }

  /* Grid fills the body's width instead of one narrow column — two cards
     per row on wide sheets, one on narrow. */
  .choose-list {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(340px, 100%), 1fr));
    gap: var(--s2);
    width: 100%;
    overflow-y: auto;
    /* Headroom so the hover lift on the first row isn't clipped by the
       scroll edge. */
    padding: 4px 2px;
    margin: -4px -2px;
  }

  /* Each candidate card inherits its own goal color (custom color or the
     temporality palette) — same treatment as GoalRow on the goals board. */
  .choose-item {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    border: 1px solid color-mix(in srgb, var(--goal-color) 38%, var(--border));
    border-left: 4px solid var(--goal-color);
    border-radius: var(--r);
    background: linear-gradient(
      90deg,
      color-mix(in srgb, var(--goal-color) 10%, transparent) 0%,
      var(--surface) 38%
    );
    text-align: left;
    transition:
      border-color var(--t-fast),
      transform var(--t-fast);
  }

  .choose-item:hover {
    transform: translateY(-1px);
    border-color: color-mix(in srgb, var(--goal-color) 62%, var(--border));
  }

  .choose-item.primary {
    border-color: var(--xp);
  }

  .choose-item.secondary {
    border-color: var(--link);
  }

  .goal-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--goal-color);
    flex-shrink: 0;
  }

  .choose-primary-btn {
    display: inline-flex;
    padding: 5px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    border-radius: var(--r);
    flex-shrink: 0;
  }

  .choose-primary-btn:hover {
    color: var(--xp);
    background: var(--hover);
  }

  .choose-item.primary .choose-primary-btn {
    color: var(--xp);
  }

  .choose-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .choose-title {
    font-size: 13px;
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* Role lives on its own caption line under the title — no inline pill
     competing with long titles for the row (was clipped under the star). */
  .choose-sub {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-height: 14px;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  .choose-role {
    font-size: 9px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    flex-shrink: 0;
  }

  .choose-role.role-primary {
    color: var(--xp);
  }

  .choose-role.role-secondary {
    color: var(--link);
  }

  .choose-reasons {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .choose-secondary-btn {
    font-size: 11px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
  }

  .choose-empty-panel {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    width: min(520px, 100%);
    text-align: left;
  }

  .choose-empty {
    margin: 0;
    font-style: italic;
  }

  .choose-create-hint {
    margin: 0;
    color: var(--text-secondary);
  }

  .goal-create {
    display: flex;
    gap: var(--s2);
  }

  .goal-input {
    flex: 1;
    font-size: 13px;
  }

  .goal-create-btn {
    flex-shrink: 0;
    white-space: nowrap;
  }

  @media (max-width: 560px) {
    .goal-create {
      flex-direction: column;
    }
  }

  .light-block {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding: var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    width: min(640px, 100%);
  }

  .checkin-label {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }

  .light-add {
    display: flex;
    gap: var(--s2);
    width: 100%;
  }

  .light-input {
    flex: 1;
    font-size: 13px;
  }

  .light-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: var(--s2);
  }

  .light-item {
    display: flex;
    align-items: center;
    gap: var(--s2);
    font-size: 12px;
    padding: 4px 6px 4px 10px;
    border: 1px solid color-mix(in srgb, var(--link) 35%, var(--border));
    border-left: 3px solid var(--link);
    border-radius: var(--r);
    background: color-mix(in srgb, var(--link) 8%, var(--bg));
  }

  .light-title {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .triage-btn {
    padding: 4px;
  }
</style>
