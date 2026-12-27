<script lang="ts">
  /**
   * Step 5 — Launch (#1809): recap of the day structure. The footer's Launch
   * button completes the ritual and lands the user in Focus Mode on the
   * primary goal with the first pomodoro already running.
   *
   * #2086 redesign: the recap keeps the primary-goal-color ceremony but is
   * composed like ChartCard content — a hero line, aligned label/value fact
   * rows, and tag-chip-consistent duration selectors (≥40px targets).
   */
  import { t } from 'svelte-i18n';
  import type { Goal } from '$lib/api';
  import { rise, popIn, staggerDelay } from '$lib/utils/motion';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import { Rocket, Target, Layers, CalendarClock, Feather } from '$lib/icons';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    primaryGoal,
    secondaryCount = 0,
    blockCount = 0,
    lightTaskIds = [],
    focusMins = $bindable(25),
    primaryNoteTitle = null,
    primaryTemplateTitle = null,
  }: {
    primaryGoal: Goal | null;
    secondaryCount?: number;
    blockCount?: number;
    lightTaskIds?: number[];
    /** First pomodoro length in minutes — the user picks it here instead of
     * being locked to the global 25-min default. */
    focusMins?: number;
    /** Title of the primary goal's linked note (goal.note_id → notes list)
     * — surfaced in the recap so the day's context is visible (#2086). */
    primaryNoteTitle?: string | null;
    /** Routine template picked for the primary goal while scheduling. */
    primaryTemplateTitle?: string | null;
  } = $props();
  /* eslint-enable prefer-const */

  const FOCUS_PRESETS = [15, 25, 45, 60, 90];

  // Recap card inherits the primary goal's own color (StepChoose contract).
  const goalColor = $derived(primaryGoal?.color || 'var(--xp)');
</script>

<div class="step-card" style="--goal-color: {goalColor}">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.launch.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.launch.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.launch.hint')}</p>

  <div class="launch-recap" in:rise={{ duration: 260 }}>
    <div class="launch-primary">
      {#if primaryGoal?.fail_emoji}
        <StreakIcon name={primaryGoal.fail_emoji} size={26} color={goalColor} />
      {:else}
        <Target size={26} color={goalColor} />
      {/if}
      <span class="launch-goal">{primaryGoal?.title ?? '—'}</span>
      <span class="launch-role">{$t('ritual.choose.primary')}</span>
    </div>

    <!-- Day detail (#2086 owner review): the selected goal's description,
         its linked note ("la nota") and the routine template picked while
         scheduling — a quiet block under the hero. -->
    {#if primaryGoal?.description || primaryNoteTitle || primaryTemplateTitle}
      <div class="launch-notes">
        {#if primaryGoal?.description}
          <p class="launch-desc">{primaryGoal.description}</p>
        {/if}
        {#if primaryNoteTitle}
          <span class="launch-note-line">
            <span class="note-label">{$t('ritual.launch.note')}</span>
            <span class="note-value">{primaryNoteTitle}</span>
          </span>
        {/if}
        {#if primaryTemplateTitle}
          <span class="launch-note-line">
            <span class="note-label">{$t('ritual.schedule.template')}</span>
            <span class="note-value">{primaryTemplateTitle}</span>
          </span>
        {/if}
      </div>
    {/if}

    <ul class="launch-facts">
      <li class="fact">
        <span class="fact-label">
          <Layers size={13} />
          {$t('ritual.launch.secondary')}
        </span>
        <span class="fact-value mono">{secondaryCount}</span>
      </li>
      <li class="fact">
        <span class="fact-label">
          <CalendarClock size={13} />
          {$t('ritual.launch.blocks')}
        </span>
        <span class="fact-value mono">{blockCount}</span>
      </li>
      <li class="fact">
        <span class="fact-label">
          <Feather size={13} />
          {$t('ritual.launch.lights')}
        </span>
        <span class="fact-value mono">{lightTaskIds.length}</span>
      </li>
    </ul>

    <div class="launch-duration">
      <span class="label">{$t('ritual.launch.duration')}</span>
      <div class="duration-scale" role="group" aria-label={$t('ritual.launch.duration')}>
        {#each FOCUS_PRESETS as mins, i (mins)}
          <button
            type="button"
            class="dur-btn mono"
            class:selected={focusMins === mins}
            aria-pressed={focusMins === mins}
            in:popIn={{ delay: staggerDelay(i, { step: 30 }) }}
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
  /* Flat on the takeover stage — no inner boxed surface (#2086 round 2);
     the goal-colored .launch-recap below is the content surface. */
  .step-card {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    align-items: center;
    width: min(560px, 100%);
    padding: var(--s2) 0;
    text-align: center;
  }

  .step-card-head {
    display: flex;
    align-items: center;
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
    max-width: 52ch;
    line-height: 1.55;
  }

  /* The ceremony surface: the primary goal's own color tints the left
     edge and header band — same language as the goal-colored accents
     elsewhere, not an ad-hoc palette. */
  .launch-recap {
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    width: 100%;
    margin-top: var(--s2);
    padding: var(--s4);
    border: 1px solid color-mix(in srgb, var(--goal-color) 38%, var(--border));
    border-left: 3px solid var(--goal-color);
    border-radius: var(--r);
    background: linear-gradient(
      90deg,
      color-mix(in srgb, var(--goal-color) 8%, transparent) 0%,
      var(--surface) 55%
    );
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
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.07em;
    padding: 2px 8px;
    border-radius: var(--r-full);
    border: 1px solid color-mix(in srgb, var(--goal-color) 45%, var(--border));
    background: color-mix(in srgb, var(--goal-color) 12%, transparent);
    color: var(--goal-color);
    flex-shrink: 0;
  }

  /* Quiet detail block under the hero — description + note/template picks. */
  .launch-notes {
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
  }

  .launch-desc {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    line-height: 1.5;
    overflow: hidden;
    display: -webkit-box;
    line-clamp: 3;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
  }

  .launch-note-line {
    display: flex;
    align-items: baseline;
    gap: var(--s2);
    font-size: 12px;
    min-width: 0;
  }

  .note-label {
    font-size: 9px;
    font-weight: 700;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--text-muted);
    flex-shrink: 0;
  }

  .note-value {
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* Fact list — aligned label/value rows in the ChartCard dialect. */
  .launch-facts {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
  }

  .fact {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    padding: var(--s2) 0;
    border-top: 1px solid var(--border-light);
  }

  .fact-label {
    display: inline-flex;
    align-items: center;
    gap: var(--s2);
    font-size: 12px;
    color: var(--text-secondary);
  }

  .fact-value {
    font-size: 14px;
    font-weight: 700;
    color: var(--text-primary);
  }

  /* Duration presets — tag-chip dialect scaled up to a ≥40px target;
     selection stays on the goal-color tint. */
  .launch-duration {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding-top: var(--s3);
    border-top: 1px solid var(--border);
    text-align: center;
  }

  .duration-scale {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    gap: var(--s2);
    width: 100%;
  }

  .dur-btn {
    min-width: 44px;
    height: 40px;
    padding: 0 var(--s3);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12px;
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      background var(--t-fast),
      color var(--t-fast);
  }

  .dur-btn:hover {
    background: var(--hover);
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .dur-btn.selected {
    border-color: color-mix(in srgb, var(--goal-color) 45%, var(--border));
    background: color-mix(in srgb, var(--goal-color) 14%, var(--surface));
    color: var(--goal-color);
    font-weight: 700;
  }

  .dur-input {
    width: 56px;
    height: 40px;
    padding: 0 var(--s1_5);
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--text-primary);
    font-size: 12px;
    text-align: center;
    outline: none;
    appearance: textfield;
    -moz-appearance: textfield;
    transition: border-color var(--t-fast);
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
    gap: var(--s1);
  }
</style>
