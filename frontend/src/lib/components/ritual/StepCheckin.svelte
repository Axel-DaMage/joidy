<script lang="ts">
  /**
   * Standalone check-in step (#2511) — the light route's first step. Routes
   * that fold the check-in into another step (focus → the strip inside
   * Choose) never reach this component; it exists for routes where the
   * check-in is its own wizard step.
   *
   * Same step-card treatment as the other flat steps; the strip itself is
   * the shared `CheckinStrip` extracted from StepChoose.
   */
  import { t } from 'svelte-i18n';
  import type { RitualContext } from './pipeline';
  import CheckinStrip from './CheckinStrip.svelte';

  let {
    ctx = $bindable<RitualContext>(),
  }: {
    ctx: RitualContext;
  } = $props();
</script>

<div class="step-card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.checkin.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.checkin.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.checkin.hint')}</p>

  <div class="checkin-host">
    <CheckinStrip bind:ctx />
  </div>
</div>

<style>
  /* Flat on the takeover stage — no inner boxed surface (#2086 round 2). */
  .step-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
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
    max-width: 60ch;
    line-height: 1.55;
  }

  /* The compact strip is built to sit at a header's edge — give it a bit
     more presence as the step's main content. */
  .checkin-host {
    margin-top: var(--s2);
  }
</style>
