<script lang="ts">
  /**
   * Step 0 — Close yesterday (#1809): only rendered when the previous
   * session is still open. The user decides what happens to its pending
   * items; "carry over" is the default so Enter advances.
   */
  import { t } from 'svelte-i18n';
  import { popIn } from '$lib/utils/motion';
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

<div class="step-close">
  <h2 class="step-title">{$t('ritual.steps.close_yesterday.title')}</h2>
  <p class="step-hint">
    {$t('ritual.steps.close_yesterday.hint', { values: { count: pendingCount } })}
  </p>

  <div class="close-options" role="radiogroup" aria-label={$t('ritual.steps.close_yesterday.title')}>
    <label class={['close-option', { selected: carryOver }]} in:popIn>
      <input type="radio" name="ritual-carry" bind:group={carryOver} value={true} />
      <RotateCcw size={15} />
      <span class="close-option-text">
        <strong>{$t('ritual.steps.close_yesterday.carry')}</strong>
        <span class="caption">{$t('ritual.steps.close_yesterday.carryHint')}</span>
      </span>
    </label>
    <label class={['close-option', { selected: !carryOver }]} in:popIn={{ delay: 60 }}>
      <input type="radio" name="ritual-carry" bind:group={carryOver} value={false} />
      <Trash2 size={15} />
      <span class="close-option-text">
        <strong>{$t('ritual.steps.close_yesterday.drop')}</strong>
        <span class="caption">{$t('ritual.steps.close_yesterday.dropHint')}</span>
      </span>
    </label>
  </div>
</div>

<style>
  .step-close {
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

  .close-options {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    width: min(520px, 100%);
  }

  .close-option {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    padding: var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    cursor: pointer;
    color: var(--text-secondary);
    text-align: center;
    transition:
      border-color var(--t-fast),
      background var(--t-fast);
  }

  .close-option:hover {
    background: var(--hover);
  }

  .close-option.selected {
    border-color: var(--xp);
    color: var(--text-primary);
  }

  .close-option input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }

  .close-option-text {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    font-size: 13px;
  }
</style>
