<script lang="ts">
  /**
   * Step 0 — Close yesterday (#1809): only rendered when the previous
   * session is still open. The user decides what happens to its pending
   * items; "carry over" is the default so Enter advances.
   *
   * #2086 redesign: flat on the takeover stage (round 2 owner review dropped
   * the inner .card box) — mono uppercase eyebrow, calm title, radio-cards
   * as full-width rows with a real radio affordance on the trailing edge.
   */
  import { t } from 'svelte-i18n';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import { RotateCcw, Trash2 } from '$lib/icons';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    pendingCount = 0,
    carryOver = $bindable(true),
  }: {
    pendingCount: number;
    carryOver: boolean;
  } = $props();
  /* eslint-enable prefer-const */
</script>

<div class="step-card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.close_yesterday.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.close_yesterday.title')}</h2>
  <p class="step-hint">
    {$t('ritual.steps.close_yesterday.hint', { values: { count: pendingCount } })}
  </p>

  <div class="close-options" role="radiogroup" aria-label={$t('ritual.steps.close_yesterday.title')}>
    <label class="close-option" class:selected={carryOver} in:rise={{ duration: 260 }}>
      <input type="radio" name="ritual-carry" bind:group={carryOver} value={true} />
      <span class="close-option-icon"><RotateCcw size={16} /></span>
      <span class="close-option-text">
        <strong>{$t('ritual.steps.close_yesterday.carry')}</strong>
        <span class="caption">{$t('ritual.steps.close_yesterday.carryHint')}</span>
      </span>
      <span class="close-option-dot" aria-hidden="true"></span>
    </label>
    <label
      class="close-option"
      class:selected={!carryOver}
      in:rise={{ duration: 260, delay: staggerDelay(1, { step: 50 }) }}
    >
      <input type="radio" name="ritual-carry" bind:group={carryOver} value={false} />
      <span class="close-option-icon"><Trash2 size={16} /></span>
      <span class="close-option-text">
        <strong>{$t('ritual.steps.close_yesterday.drop')}</strong>
        <span class="caption">{$t('ritual.steps.close_yesterday.dropHint')}</span>
      </span>
      <span class="close-option-dot" aria-hidden="true"></span>
    </label>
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

  .close-options {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    width: 100%;
    margin-top: var(--s2);
  }

  /* Radio-card row — the .card treatment with the selection state the
     check-in scale uses: --xp-tint fill + --accent-border stroke. */
  .close-option {
    position: relative;
    display: flex;
    align-items: center;
    gap: var(--s3);
    min-height: 40px;
    padding: var(--s3) var(--s4);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    cursor: pointer;
    color: var(--text-secondary);
    text-align: left;
    transition:
      border-color var(--t-fast),
      background var(--t-fast),
      color var(--t-fast);
  }

  .close-option:hover {
    background: var(--hover);
    color: var(--text-primary);
  }

  .close-option.selected {
    border-color: var(--accent-border);
    background: var(--xp-tint);
    color: var(--text-primary);
  }

  .close-option input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }

  .close-option-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    flex-shrink: 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-muted);
    transition:
      border-color var(--t-fast),
      color var(--t-fast);
  }

  .close-option.selected .close-option-icon {
    border-color: var(--accent-border);
    color: var(--xp);
  }

  .close-option-text {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1;
    font-size: 13px;
  }

  /* Real radio affordance on the trailing edge — the fill is a --xp dot
     drawn by the ::after inside the ring. */
  .close-option-dot {
    position: relative;
    width: 18px;
    height: 18px;
    flex-shrink: 0;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    transition: border-color var(--t-fast);
  }

  .close-option-dot::after {
    content: '';
    position: absolute;
    inset: 4px;
    border-radius: var(--r-full);
    background: transparent;
    transition: background var(--t-fast);
  }

  .close-option.selected .close-option-dot {
    border-color: var(--xp);
  }

  .close-option.selected .close-option-dot::after {
    background: var(--xp);
  }
</style>
