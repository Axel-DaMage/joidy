<script lang="ts">
  /**
   * Compact check-in strip — mood + energy micro-controls (#2086 owner
   * review layout). Extracted from StepChoose in #2511 so any route's first
   * applicable step can host the check-in (the light route's standalone
   * check-in step; siblings may reuse it inside `daily_note`).
   *
   * The mood pick writes straight to `/mood` through MoodPicker; the energy
   * pick lives on `ctx.energy` and ships in the step `data` payload when the
   * wizard leaves the step (see RitualTakeover.advance) so it lands in
   * `plan.checkin` (#1809).
   */
  import { t } from 'svelte-i18n';
  import type { RitualContext } from './pipeline';
  import MoodPicker from '$lib/components/MoodPicker.svelte';

  let {
    ctx = $bindable<RitualContext>(),
  }: {
    ctx: RitualContext;
  } = $props();

  const ENERGY_LEVELS = [1, 2, 3, 4, 5];
</script>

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
          class={['energy-btn mono', { selected: ctx.energy === level }]}
          aria-pressed={ctx.energy === level}
          onclick={() => (ctx.energy = level)}
        >
          {level}
        </button>
      {/each}
    </div>
  </div>
</div>

<style>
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

  /* 28px visual in this compact strip; the ::before overlay restores a
     ≥40px hit area (#2288). Selection on --xp-tint + --accent-border. */
  .energy-btn {
    width: 28px;
    height: 28px;
    position: relative;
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

  /* 40px tap target (#2288): transparent overlay, visual unchanged. */
  .energy-btn::before {
    content: '';
    position: absolute;
    inset: -6px;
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
</style>
