<script lang="ts">
  /**
   * Step 1 — Check-in (#1809): mood via the shared MoodPicker (writes through
   * the existing /mood store) plus a lightweight energy scale. Energy has no
   * dedicated endpoint — it rides inside the step's `data` payload.
   */
  import { t } from 'svelte-i18n';
  import MoodPicker from '$lib/components/MoodPicker.svelte';
  import { todayMood } from '$lib/stores/mood';
  import { popIn, staggerDelay } from '$lib/utils/motion';

  let {
    energy = $bindable<number | null>(null),
  }: {
    energy: number | null;
  } = $props();

  const ENERGY_LEVELS = [1, 2, 3, 4, 5];
</script>

<div class="step-checkin">
  <h2 class="step-title">{$t('ritual.steps.checkin.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.checkin.hint')}</p>

  <div class="checkin-block">
    <MoodPicker />
    {#if $todayMood}
      <p class="checkin-logged caption" role="status">{$t('mood.loggedToday')}</p>
    {/if}
  </div>

  <div class="checkin-block">
    <span class="checkin-label">{$t('ritual.steps.checkin.energy')}</span>
    <div class="energy-scale" role="group" aria-label={$t('ritual.steps.checkin.energy')}>
      {#each ENERGY_LEVELS as level, i (level)}
        <button
          type="button"
          class="energy-btn mono"
          class:selected={energy === level}
          aria-pressed={energy === level}
          in:popIn={{ delay: staggerDelay(i, { step: 30 }) }}
          onclick={() => (energy = level)}
        >
          {level}
        </button>
      {/each}
    </div>
  </div>
</div>

<style>
  .step-checkin {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s4);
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
    max-width: 60ch;
  }

  .checkin-block {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    padding: var(--s4);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    width: min(460px, 100%);
  }

  .checkin-logged {
    margin: 0;
  }

  .checkin-label {
    font-size: 11px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }

  .energy-scale {
    display: flex;
    justify-content: center;
    gap: var(--s2);
  }

  .energy-btn {
    width: 40px;
    height: 40px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-secondary);
    font-size: 14px;
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      background var(--t-fast),
      color var(--t-fast),
      transform var(--t-fast);
  }

  .energy-btn:hover {
    background: var(--hover);
    color: var(--text-primary);
    transform: translateY(-1px);
  }

  .energy-btn.selected {
    border-color: var(--xp);
    background: color-mix(in srgb, var(--xp) 16%, var(--bg));
    color: var(--xp);
    font-weight: 700;
  }
</style>
