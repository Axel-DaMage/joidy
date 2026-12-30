<script lang="ts">
  /**
   * `goals_review` step (#2512) — the admin route's orientation beat: triage
   * the goal inbox (activate / dismiss / snooze), capture a new goal inline
   * (it lands in INBOX and joins this same triage list for immediate
   * classification), and glance at the active-goal landscape by temporality
   * before committing the day.
   *
   * Deferrable like Empty (#1811): untouched captures stay INBOX for a later
   * pass and the step never hard-blocks (canContinue is always true).
   * "Open editor" deep-links to `/goals/[id]` in a new tab — while the ritual
   * lock holds, that tab shows the takeover too and unlocks itself on the
   * next focus-poll refresh once the ritual completes here.
   *
   * Flat on the takeover stage, same step-card treatment as the other steps
   * (#2086 round 2): triage rows are clean boxed rows with compact
   * icon+label actions at a ≥40px touch target.
   */
  import { t } from 'svelte-i18n';
  import { resolve } from '$app/paths';
  import { api, type Goal } from '$lib/api';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import { TEMPORALITY_COLORS } from '$lib/utils/goalColors';
  import { logger } from '$lib/utils/logger';
  import { showNotification } from '$lib/stores/notifications';
  import { Goal as GoalIcon, Play, AlarmClock, CircleX, ExternalLink, Plus } from '$lib/icons';

  const {
    inboxGoals,
    activeGoals,
    onTriage,
    onGoalCreated,
  }: {
    /** INBOX-state goals still pending triage (the takeover filters out the
     *  goals already handled this pass). */
    inboxGoals: Goal[];
    /** Active goals — the read-only temporality strip's data source. */
    activeGoals: Goal[];
    /** 'snooze' performs no mutation — the capture stays INBOX. */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTriage: (goal: Goal, action: 'activate' | 'dismiss' | 'snooze') => void;
    /** Feeds the created goal into the takeover's entity cache so it shows
     *  up in the triage list immediately (#2512 AC). */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onGoalCreated?: (goal: Goal) => void;
  } = $props();

  type GoalTemporality = Goal['temporality'];
  const TEMPORALITIES: GoalTemporality[] = ['DAILY', 'WEEKLY', 'MONTHLY', 'ANNUAL', 'ONEOFF'];

  // Same color contract as StepChoose / the goals board: explicit goal.color
  // wins, else the temporality palette.
  function goalColor(goal: Goal): string {
    return goal.color || TEMPORALITY_COLORS[goal.temporality] || 'var(--today)';
  }

  // Review strip (spec item 3): read-only counts of ACTIVE goals by
  // temporality — the shape of the goal landscape at a glance.
  const activeByTemporality = $derived(
    TEMPORALITIES.map((temporality) => ({
      temporality,
      count: activeGoals.filter((g) => g.temporality === temporality).length,
    }))
  );

  let goalDraft = $state('');
  let goalTemporality = $state<GoalTemporality>('ONEOFF');
  let creating = $state(false);

  async function createGoal(): Promise<void> {
    const title = goalDraft.trim();
    if (!title || creating) return;
    creating = true;
    try {
      // Explicit INBOX: GoalCreate defaults to ACTIVE, but captures from
      // this step are untriaged — the user classifies them right here.
      const goal = await api.goals.create({
        title,
        temporality: goalTemporality,
        context: 'ANY',
        state: 'INBOX',
      });
      onGoalCreated?.(goal);
      goalDraft = '';
    } catch (e) {
      logger.error('[ritual] goal create failed:', e);
      showNotification($t('ritual.goalsReview.createError'), 'error');
    } finally {
      creating = false;
    }
  }
</script>

<div class="step-card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.goals_review.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.goals_review.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.goals_review.hint')}</p>

  {#if activeGoals.length > 0}
    <div class="gr-strip" role="group" aria-label={$t('ritual.goalsReview.activeTitle')}>
      <span class="label gr-strip-label">{$t('ritual.goalsReview.activeTitle')}</span>
      {#each activeByTemporality as row (row.temporality)}
        <span
          class={['gr-chip', { zero: row.count === 0 }]}
          style="--goal-color: {TEMPORALITY_COLORS[row.temporality]}"
        >
          {$t(`goalsPage.temporality.${row.temporality}`)}
          <b class="mono">{row.count}</b>
        </span>
      {/each}
    </div>
  {/if}

  <form
    class="gr-create"
    onsubmit={(e) => {
      e.preventDefault();
      void createGoal();
    }}
  >
    <label class="label gr-create-label" for="ritual-goal-create">
      {$t('ritual.goalsReview.createLabel')}
    </label>
    <div class="gr-create-row">
      <input
        id="ritual-goal-create"
        class="input gr-create-input"
        bind:value={goalDraft}
        placeholder={$t('ritual.goalsReview.createPlaceholder')}
        aria-label={$t('ritual.goalsReview.createPlaceholder')}
        disabled={creating}
      />
      <select
        class="input gr-create-select"
        bind:value={goalTemporality}
        aria-label={$t('ritual.goalsReview.temporalityLabel')}
        disabled={creating}
      >
        {#each TEMPORALITIES as temporality (temporality)}
          <option value={temporality}>{$t(`goalsPage.temporality.${temporality}`)}</option>
        {/each}
      </select>
      <button
        type="submit"
        class="btn gr-create-btn"
        disabled={creating || !goalDraft.trim()}
      >
        <Plus size={13} />
        {$t('ritual.goalsReview.createAction')}
      </button>
    </div>
  </form>

  <div class="triage-list" role="list" aria-label={$t('ritual.goalsReview.inboxLabel')}>
    {#each inboxGoals as goal, i (goal.id)}
      <div class="triage-item" role="listitem" in:rise={{ delay: staggerDelay(i) }}>
        <span class="triage-icon" style="color: {goalColor(goal)}">
          <GoalIcon size={14} />
        </span>
        <span class="triage-main">
          <span class="triage-title">{goal.title}</span>
          <span class="triage-meta caption">
            {$t(`goalsPage.temporality.${goal.temporality}`)}
          </span>
        </span>
        <span class="triage-actions">
          <button
            type="button"
            class="btn btn-ghost triage-btn"
            title={$t('ritual.goalsReview.activate')}
            aria-label={$t('ritual.goalsReview.activate')}
            onclick={() => onTriage(goal, 'activate')}
          >
            <Play size={13} />
            <span class="triage-btn-label" aria-hidden="true">{$t('ritual.goalsReview.activate')}</span>
          </button>
          <button
            type="button"
            class="btn btn-ghost triage-btn"
            title={$t('ritual.goalsReview.snooze')}
            aria-label={$t('ritual.goalsReview.snooze')}
            onclick={() => onTriage(goal, 'snooze')}
          >
            <AlarmClock size={13} />
            <span class="triage-btn-label" aria-hidden="true">{$t('ritual.goalsReview.snooze')}</span>
          </button>
          <button
            type="button"
            class="btn btn-ghost triage-btn danger"
            title={$t('ritual.goalsReview.dismiss')}
            aria-label={$t('ritual.goalsReview.dismiss')}
            onclick={() => onTriage(goal, 'dismiss')}
          >
            <CircleX size={13} />
            <span class="triage-btn-label" aria-hidden="true">{$t('ritual.goalsReview.dismiss')}</span>
          </button>
          <a
            class="btn btn-ghost triage-btn triage-link"
            href={resolve('/goals/[id]', { id: String(goal.id) })}
            target="_blank"
            rel="noopener noreferrer"
            title={$t('ritual.goalsReview.openEditorHint')}
            aria-label={$t('ritual.goalsReview.openEditorHint')}
          >
            <ExternalLink size={13} />
            <span class="triage-btn-label" aria-hidden="true">{$t('ritual.goalsReview.openEditor')}</span>
          </a>
        </span>
      </div>
    {:else}
      <p class="triage-empty caption">{$t('ritual.goalsReview.allTriaged')}</p>
    {/each}
  </div>
</div>

<style>
  /* Flat on the takeover stage — no inner boxed surface (#2086 round 2). */
  .step-card {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    width: min(680px, 100%);
    padding: var(--s2) 0;
    text-align: center;
    max-height: 100%;
  }

  .step-card-head {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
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
    line-height: 1.55;
    align-self: center;
  }

  /* Review strip — read-only temporality counts, pills tinted by the
     shared temporality palette (TEMPORALITY_COLORS). */
  .gr-strip {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    gap: var(--s1_5);
  }

  .gr-strip-label {
    color: var(--text-muted);
  }

  .gr-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    min-height: 28px;
    padding: 0 var(--s2);
    border: 1px solid color-mix(in srgb, var(--goal-color) 35%, var(--border));
    border-radius: var(--r-full);
    background: color-mix(in srgb, var(--goal-color) 10%, var(--surface));
    color: var(--text-secondary);
    font-size: 11px;
    white-space: nowrap;
  }

  .gr-chip b {
    color: var(--goal-color);
    font-size: 11px;
    font-weight: 700;
  }

  .gr-chip.zero {
    opacity: 0.45;
  }

  /* Inline capture composer — same bordered-surface treatment as the
     brain-dump editor in StepEmpty. */
  .gr-create {
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
    width: 100%;
    text-align: left;
  }

  .gr-create-label {
    display: block;
  }

  .gr-create-row {
    display: flex;
    align-items: stretch;
    gap: var(--s1_5);
  }

  .gr-create-input {
    flex: 1;
    min-width: 0;
  }

  .gr-create-select {
    flex-shrink: 0;
    width: auto;
  }

  .gr-create-btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    min-height: 40px;
    font-size: 12px;
    flex-shrink: 0;
  }

  /* Triage rows — mirrors StepEmpty's clean boxed rows; actions are compact
     icon+label buttons at a ≥40px touch target (#2055). */
  .triage-list {
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
    overflow-y: auto;
    width: 100%;
    text-align: left;
    min-height: 0;
  }

  .triage-item {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    transition: border-color var(--t-fast);
  }

  .triage-item:hover {
    border-color: var(--accent-border);
  }

  .triage-icon {
    display: inline-flex;
    flex-shrink: 0;
  }

  .triage-main {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
    flex: 1;
  }

  .triage-title {
    font-size: 13px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .triage-meta {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .triage-actions {
    display: flex;
    flex-wrap: wrap;
    gap: var(--s0_5);
    flex-shrink: 0;
  }

  .triage-btn {
    min-height: 40px;
    padding: var(--s1) var(--s2);
    gap: var(--s1);
    font-size: 11px;
    text-decoration: none;
  }

  .triage-btn.danger:hover {
    color: var(--error);
    border-color: color-mix(in srgb, var(--error) 45%, var(--border));
  }

  .triage-empty {
    margin: 0;
    font-style: italic;
    text-align: center;
    padding: var(--s4);
  }

  /* Narrow rows: the label text collapses to icon-only so the four actions
     stay on one line — the titles remain in aria via the button content. */
  @media (max-width: 720px) {
    .triage-btn-label {
      display: none;
    }
    .triage-btn {
      min-width: 40px;
      justify-content: center;
    }
    .gr-create-row {
      flex-wrap: wrap;
    }
    .gr-create-input {
      flex-basis: 100%;
    }
  }
</style>
