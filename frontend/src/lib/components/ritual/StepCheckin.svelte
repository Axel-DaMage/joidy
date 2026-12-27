<script lang="ts">
  /**
   * Step 1 — Check-in (#1809): mood via the shared MoodPicker (writes through
   * the existing /mood store) plus a lightweight energy scale. Energy has no
   * dedicated endpoint — it rides inside the step's `data` payload.
   *
   * #2086 redesign: mood + energy read as ONE "how are you" moment inside a
   * single .card — mono uppercase section micro-labels, ≥40px touch targets,
   * selection via --xp-tint + --accent-border.
   */
  import { t } from 'svelte-i18n';
  import MoodPicker from '$lib/components/MoodPicker.svelte';
  import { popIn, staggerDelay } from '$lib/utils/motion';

  let {
    energy = $bindable<number | null>(null),
  }: {
    energy: number | null;
  } = $props();

  const ENERGY_LEVELS = [1, 2, 3, 4, 5];
</script>

<div class="step-card card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.checkin.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.checkin.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.checkin.hint')}</p>

  <div class="checkin-section">
    <span class="label">{$t('ritual.steps.checkin.mood')}</span>
    <MoodPicker large />
  </div>

  <div class="checkin-divider" aria-hidden="true"></div>

  <div class="checkin-section">
    <span class="label">{$t('ritual.steps.checkin.energy')}</span>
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
  .step-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    width: min(560px, 100%);
    padding: var(--s6);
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
    max-width: 60ch;
    line-height: 1.55;
  }

  .checkin-section {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    width: 100%;
  }

  .checkin-divider {
    width: 100%;
    border-top: 1px solid var(--border-light);
  }

  /* The shared MoodPicker stays compact elsewhere — its `large` variant
     brings the ritual buttons to a ≥40px touch target (#2055). */
  .energy-scale {
    display: flex;
    justify-content: center;
    gap: var(--s2);
  }

  .energy-btn {
    width: 48px;
    height: 48px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-secondary);
    font-size: 16px;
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
    border-color: var(--accent-border);
    background: var(--xp-tint);
    color: var(--xp);
    font-weight: 700;
  }

  @media (max-width: 720px) {
    .step-card {
      padding: var(--s5) var(--s4);
    }
  }
</style>
