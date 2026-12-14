<script lang="ts">
  /**
   * Step 5 — Launch (#1809): recap of the day structure. The footer's Launch
   * button completes the ritual and lands the user in Focus Mode on the
   * primary goal with the first pomodoro already running.
   */
  import { t } from 'svelte-i18n';
  import type { Goal } from '$lib/api';
  import { popIn } from '$lib/utils/motion';
  import { Rocket, Star } from '$lib/icons';

  const {
    primaryGoal,
    secondaryCount = 0,
    blockCount = 0,
    lightTaskIds = [],
  }: {
    primaryGoal: Goal | null;
    secondaryCount?: number;
    blockCount?: number;
    lightTaskIds?: number[];
  } = $props();

  // Recap card inherits the primary goal's own color (StepChoose contract).
  const goalColor = $derived(primaryGoal?.color || 'var(--xp)');
</script>

<div class="step-launch">
  <h2 class="step-title">{$t('ritual.steps.launch.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.launch.hint')}</p>

  <div class="launch-card" style="--goal-color: {goalColor}" in:popIn>
    <div class="launch-primary">
      <Star size={16} color="var(--goal-color)" fill="var(--goal-color)" />
      <span class="launch-goal">{primaryGoal?.title ?? '—'}</span>
      <span class="launch-badge">{$t('ritual.choose.primary')}</span>
    </div>
    <ul class="launch-facts">
      <li>{$t('ritual.launch.secondary', { values: { count: secondaryCount } })}</li>
      <li>{$t('ritual.launch.blocks', { values: { count: blockCount } })}</li>
      <li>{$t('ritual.launch.lights', { values: { count: lightTaskIds.length } })}</li>
    </ul>
    <p class="launch-note caption">
      <Rocket size={11} />
      {$t('ritual.launch.focusNote')}
    </p>
  </div>
</div>

<style>
  .step-launch {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    align-items: center;
    justify-content: center;
    flex: 1;
    text-align: center;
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
    max-width: 52ch;
  }

  .launch-card {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    padding: var(--s4);
    border: 1px solid color-mix(in srgb, var(--goal-color) 38%, var(--border));
    border-top: 3px solid var(--goal-color);
    border-radius: var(--r);
    background: linear-gradient(
      180deg,
      color-mix(in srgb, var(--goal-color) 8%, transparent) 0%,
      var(--surface) 40%
    );
    min-width: min(380px, 100%);
  }

  .launch-primary {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    font-size: 16px;
    font-weight: 700;
  }

  .launch-goal {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 32ch;
  }

  .launch-badge {
    font-size: 9px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    padding: 1px 6px;
    border-radius: 999px;
    background: color-mix(in srgb, var(--xp) 18%, transparent);
    color: var(--xp);
  }

  .launch-facts {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 12px;
    color: var(--text-secondary);
  }

  .launch-note {
    margin: 0;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    justify-content: center;
  }
</style>
