<script lang="ts">
  /**
   * Step 3 — Choose (#1809 + #1810): pick 1 primary + up to `limit` secondary
   * goals from the deterministic shortlist, plus unlimited light tasks.
   * When `GET /ritual/shortlist` 404s the component degrades to the top
   * active goals by priority with a sensible base limit.
   *
   * #2086 owner review: the retired Check-in step merged here as a compact
   * mood + energy strip anchored right of the title block (energy lives on
   * `ctx.energy` and ships in the step `data` payload when leaving — see
   * RitualTakeover.advance); the candidate list keeps the two-column card
   * grid, dense enough to fit one page at ≥1280×800 with the slim light-task
   * composer pinned at the bottom.
   */
  import { t } from 'svelte-i18n';
  import { api, type Goal, type RitualShortlist } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { showNotification } from '$lib/stores/notifications';
  import { popIn, staggerDelay } from '$lib/utils/motion';
  import { TEMPORALITY_COLORS } from '$lib/utils/goalColors';
  import type { RitualContext } from './pipeline';
  import MoodPicker from '$lib/components/MoodPicker.svelte';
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

  const ENERGY_LEVELS = [1, 2, 3, 4, 5];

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
  // temporality palette — every candidate row is tinted by its own color.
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
  <!-- Header row: title block on the left, the check-in strip as a compact
       secondary control anchored to the far right (#2086 owner review). -->
  <div class="choose-head">
    <div class="head-text">
      <h2 class="step-title">{$t('ritual.steps.choose.title')}</h2>
      <p class="step-hint">
        {$t('ritual.steps.choose.hint', { values: { limit: ctx.secondaryLimit } })}
        <span class="limit-source caption">
          {$t(`ritual.choose.limitSource.${shortlist?.limit_source ?? 'base'}`)}
        </span>
      </p>
    </div>

    <div class="checkin-strip">
      <div class="strip-group">
        <span class="label strip-label">{$t('ritual.steps.checkin.mood')}</span>
        <MoodPicker compact />
      </div>
      <div class="strip-group">
        <span class="label strip-label">{$t('ritual.steps.checkin.energy')}</span>
        <div class="strip-energy" role="group" aria-label={$t('ritual.steps.checkin.energy')}>
          {#each ENERGY_LEVELS as level (level)}
            <button
              type="button"
              class="energy-btn mono"
              class:selected={ctx.energy === level}
              aria-pressed={ctx.energy === level}
              onclick={() => (ctx.energy = level)}
            >
              {level}
            </button>
          {/each}
        </div>
      </div>
    </div>
  </div>

  <div
    class="choose-list"
    class:needs-primary={ctx.primaryGoalId === null}
    role="listbox"
    aria-label={$t('ritual.steps.choose.title')}
    aria-multiselectable="true"
  >
    {#each candidates as cand, i (cand.goal.id)}
      {@const isPrimary = ctx.primaryGoalId === cand.goal.id}
      {@const isSecondary = ctx.secondaryGoalIds.includes(cand.goal.id)}
      {@const secondaryFull =
        !isSecondary && ctx.secondaryGoalIds.length >= ctx.secondaryLimit}
      <div
        class="choose-item"
        class:primary={isPrimary}
        class:secondary={isSecondary}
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
            <span class="choose-name">{cand.goal.title}</span>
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
    <span class="light-label">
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
      <button type="submit" class="btn btn-ghost light-add-btn" disabled={!lightDraft.trim()} aria-label={$t('ritual.choose.addLight')}>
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
  /* Fill the full ritual-stage height (#2086 owner review round 4): the
     .fill-step wrapper bounds this step to the body height, so growing the
     column to match lets .choose-list absorb the leftover space and pins
     the light-task composer at the bottom instead of leaving a dead gap. */
  .step-choose {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    flex: 1;
    min-height: 0;
    text-align: center;
    width: 100%;
  }

  /* Header row (#2086 owner review round 2): title block left, the check-in
     strip as a small secondary control anchored to the far right — not a
     full-width banner. */
  .choose-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: var(--s2) var(--s4);
    width: 100%;
    text-align: left;
  }

  .head-text {
    display: flex;
    flex-direction: column;
    gap: var(--s1);
    min-width: 0;
  }

  /* Compact check-in strip: two tight rows (mood, then energy), hairline
     frame only — quiet enough to read as a secondary micro-control
     (#2086 owner review round 3: shrunk further). */
  .checkin-strip {
    display: flex;
    flex-direction: column;
    gap: var(--s0_5);
    padding: var(--s1) var(--s1_5);
    border: 1px solid var(--border-light);
    border-radius: var(--r);
    flex-shrink: 0;
  }

  .strip-group {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s1_5);
  }

  .strip-label {
    flex-shrink: 0;
  }

  .strip-energy {
    display: flex;
    gap: var(--s0_5);
  }

  /* 28px micro-targets — owner sign-off for this compact placement overrides
     the usual ≥40px floor (#2055); selection on --xp-tint + --accent-border. */
  .energy-btn {
    width: 28px;
    height: 28px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-secondary);
    font-size: 11px;
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      background var(--t-fast),
      color var(--t-fast);
  }

  .energy-btn:hover {
    background: var(--hover);
    color: var(--text-primary);
  }

  .energy-btn.selected {
    border-color: var(--accent-border);
    background: var(--xp-tint);
    color: var(--xp);
    font-weight: 700;
  }

  .step-title {
    margin: 0;
    font-size: 20px;
    font-weight: 700;
  }

  .step-hint {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
    max-width: 68ch;
  }

  .limit-source {
    font-style: italic;
  }

  /* Two-column card grid (restored pre-densify layout): priority star,
     title line, role/reasons sub-line, trailing secondary toggle. The list
     still owns the internal scroll so the step chrome stays fixed. */
  .choose-list {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(340px, 100%), 1fr));
    align-content: start;
    gap: var(--s1_5);
    width: 100%;
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    /* Headroom so the hover lift on the first row isn't clipped by the
       scroll edge. */
    padding: 4px 2px;
    margin: -4px -2px;
  }

  /* Each candidate row inherits its own goal color (custom color or the
     temporality palette) — same treatment as GoalRow on the goals board. */
  .choose-item {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s1) var(--s2);
    min-height: 44px;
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

  /* ≥40px touch target (#2055) — the star toggles primary. */
  .choose-primary-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    padding: 0;
    margin: calc(-1 * var(--s1)) 0;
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

  /* Required-pick affordance (#2086 owner review round 3): while no primary
     is selected the star radios carry a constant --info tint plus a calm
     breathing halo — continuous motion, never fully at rest, uniform across
     rows. --info (cyan) is used instead of --xp/--accent (both gold in this
     palette) so the affordance reads as a contrasting "press me" against
     the dark surface. It stops the moment a primary is chosen; the global
     prefers-reduced-motion block in app.css collapses the animation and the
     explicit gate below matches the .ritual-spinner precedent. */
  .choose-list.needs-primary .choose-primary-btn {
    color: var(--info);
    animation: star-beacon 3s ease-in-out infinite;
  }

  @keyframes star-beacon {
    0%,
    100% {
      box-shadow:
        0 0 0 1px color-mix(in srgb, var(--info) 22%, transparent),
        0 0 6px color-mix(in srgb, var(--info) 10%, transparent);
    }
    50% {
      box-shadow:
        0 0 0 1.5px color-mix(in srgb, var(--info) 48%, transparent),
        0 0 12px color-mix(in srgb, var(--info) 24%, transparent);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .choose-list.needs-primary .choose-primary-btn {
      animation: none;
    }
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
  }

  .choose-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* Role tags + suggestion reasons live on a quiet sub-line under the
     title — no inline pill competing with long titles for the row. */
  .choose-sub {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-height: 14px;
    overflow: hidden;
    white-space: nowrap;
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
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .choose-secondary-btn {
    font-size: 11px;
    min-height: 40px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
    white-space: nowrap;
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
    grid-column: 1 / -1;
    justify-self: center;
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

  /* Slim footer composer (#2086 owner review): one horizontal band —
     label + input + add button, with queued tasks trailing as chips.
     flex-shrink:0 keeps it pinned intact at the bottom edge while the
     goal list above owns the only flexible/scrollable region. */
  .light-block {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    flex-shrink: 0;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    width: 100%;
    text-align: left;
  }

  .light-label {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    flex-shrink: 0;
  }

  .light-add {
    display: flex;
    gap: var(--s1_5);
    flex: 1;
    min-width: 200px;
  }

  .light-input {
    flex: 1;
    min-width: 0;
    font-size: 13px;
    height: 36px;
  }

  .light-add-btn {
    min-width: 40px;
    min-height: 40px;
    padding: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .light-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: var(--s1_5);
  }

  .light-item {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 12px;
    padding: 2px 4px 2px 10px;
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
    min-width: 32px;
    min-height: 32px;
    padding: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
</style>
