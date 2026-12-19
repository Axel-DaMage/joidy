<script lang="ts">
  /**
   * Step 5 — Launch (#1809): recap of the day structure. The footer's Launch
   * button completes the ritual and lands the user in Focus Mode on the
   * primary goal with the first pomodoro already running.
   */
  import { t } from 'svelte-i18n';
  import type { Goal } from '$lib/api';
  import { popIn } from '$lib/utils/motion';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import { Rocket, Target, Layers, CalendarClock, Feather } from '$lib/icons';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    primaryGoal,
    secondaryCount = 0,
    blockCount = 0,
    lightTaskIds = [],
    focusMins = $bindable(25),
  }: {
    primaryGoal: Goal | null;
    secondaryCount?: number;
    blockCount?: number;
    lightTaskIds?: number[];
    /** First pomodoro length in minutes — the user picks it here instead of
     * being locked to the global 25-min default. */
    focusMins?: number;
  } = $props();
  /* eslint-enable prefer-const */

  const FOCUS_PRESETS = [15, 25, 45, 60, 90];

  // Recap card inherits the primary goal's own color (StepChoose contract).
  const goalColor = $derived(primaryGoal?.color || 'var(--xp)');
</script>

<div class="step-launch">
  <h2 class="step-title">{$t('ritual.steps.launch.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.launch.hint')}</p>

  <div class="launch-card" style="--goal-color: {goalColor}" in:popIn>
    <div class="launch-primary">
      {#if primaryGoal?.fail_emoji}
        <StreakIcon name={primaryGoal.fail_emoji} size={26} color={goalColor} />
      {:else}
        <Target size={26} color={goalColor} />
      {/if}
      <span class="launch-goal">{primaryGoal?.title ?? '—'}</span>
      <span class="launch-role">{$t('ritual.choose.primary')}</span>
    </div>
    <ul class="launch-facts">
      <li class="fact" style="--fact-color: var(--link)">
        <Layers size={14} />
        <span class="fact-count mono">{secondaryCount}</span>
        <span class="fact-label">{$t('ritual.launch.secondary')}</span>
      </li>
      <li class="fact" style="--fact-color: var(--today)">
        <CalendarClock size={14} />
        <span class="fact-count mono">{blockCount}</span>
        <span class="fact-label">{$t('ritual.launch.blocks')}</span>
      </li>
      <li class="fact" style="--fact-color: var(--xp)">
        <Feather size={14} />
        <span class="fact-count mono">{lightTaskIds.length}</span>
        <span class="fact-label">{$t('ritual.launch.lights')}</span>
      </li>
    </ul>

    <div class="launch-duration">
      <span class="checkin-label">{$t('ritual.launch.duration')}</span>
      <div class="duration-scale" role="group" aria-label={$t('ritual.launch.duration')}>
        {#each FOCUS_PRESETS as mins, i (mins)}
          <button
            type="button"
            class="dur-btn mono"
            class:selected={focusMins === mins}
            aria-pressed={focusMins === mins}
            in:popIn={{ delay: i * 30 }}
            onclick={() => (focusMins = mins)}
          >
            {mins}
          </button>
        {/each}
        <input
          type="number"
          class="dur-input mono"
          min="5"
          max="180"
          bind:value={focusMins}
          aria-label={$t('ritual.launch.minutesShort', { values: { count: focusMins } })}
        />
      </div>
    </div>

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
    gap: var(--s4);
    padding: var(--s4);
    border: 1px solid color-mix(in srgb, var(--goal-color) 38%, var(--border));
    border-left: 4px solid var(--goal-color);
    border-radius: var(--r);
    background: linear-gradient(
      90deg,
      color-mix(in srgb, var(--goal-color) 8%, transparent) 0%,
      var(--surface) 50%
    );
    width: min(560px, 100%);
    text-align: left;
  }

  .launch-primary {
    display: flex;
    align-items: center;
    gap: var(--s3);
    font-size: 18px;
    font-weight: 700;
  }

  .launch-goal {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
    min-width: 0;
  }

  .launch-role {
    font-size: 9px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--goal-color) 45%, var(--border));
    background: color-mix(in srgb, var(--goal-color) 12%, transparent);
    color: var(--goal-color);
    flex-shrink: 0;
  }

  /* Stat tiles — same boxed-panel language as the dashboard fact cards. */
  .launch-facts {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: var(--s2);
  }

  .fact {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 3px;
    padding: var(--s3) var(--s2);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--fact-color);
    text-align: center;
  }

  .fact-count {
    font-weight: 700;
    font-size: 18px;
    color: var(--fact-color);
  }

  .fact-label {
    font-size: 10px;
    color: var(--text-secondary);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  .checkin-label {
    font-size: 11px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }

  .launch-duration {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: var(--s2);
    padding-top: var(--s3);
    border-top: 1px solid var(--border);
  }

  .duration-scale {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s2);
  }

  .dur-btn {
    min-width: 40px;
    height: 34px;
    padding: 0 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-secondary);
    font-size: 13px;
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      background var(--t-fast),
      color var(--t-fast),
      transform var(--t-fast);
  }

  .dur-btn:hover {
    background: var(--hover);
    color: var(--text-primary);
    transform: translateY(-1px);
  }

  .dur-btn.selected {
    border-color: var(--goal-color);
    background: color-mix(in srgb, var(--goal-color) 16%, var(--bg));
    color: var(--goal-color);
    font-weight: 700;
  }

  .dur-input {
    width: 52px;
    height: 34px;
    padding: 0 6px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-primary);
    font-size: 13px;
    text-align: center;
    outline: none;
    appearance: textfield;
    -moz-appearance: textfield;
  }

  .dur-input:focus-visible {
    border-color: var(--goal-color);
  }

  .dur-input::-webkit-outer-spin-button,
  .dur-input::-webkit-inner-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }

  .launch-note {
    margin: 0;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
</style>
