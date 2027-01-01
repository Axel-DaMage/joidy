<script lang="ts">
  import { ChevronDown, ChevronUp } from '$lib/icons';
  import { clampSpinValue, stepSpinValue } from './primitives';

  interface Props {
    value: number;
    min?: number;
    max: number;
    ariaLabel: string;
    stepUpLabel: string;
    stepDownLabel: string;
    /** Show at least two digits, as on a clock face. */
    pad?: boolean;
  }

  /* eslint-disable prefer-const -- destructure includes a $bindable prop
     rebound inside this component; must stay let */
  let {
    value = $bindable(),
    min = 0,
    max,
    ariaLabel,
    stepUpLabel,
    stepDownLabel,
    pad = false,
  }: Props = $props();

  /** Clamp whatever was typed — same rules as the chevron steps. */
  function commit() {
    value = clampSpinValue(value, min, max);
    showPadded();
  }
  function step(delta: number) {
    value = stepSpinValue(value, delta, min, max);
  }

  let input: HTMLInputElement | undefined = $state();
  function showPadded() {
    if (pad && input) input.value = String(value).padStart(2, '0');
  }
  // Not while typing: rewriting the field would move the caret.
  $effect(() => {
    if (Number.isFinite(value) && document.activeElement !== input) showPadded();
  });
</script>

<div class="tsb-box">
  <input
    class="tsb-input mono"
    type="number"
    {min}
    {max}
    bind:value
    bind:this={input}
    onblur={commit}
    aria-label={ariaLabel}
  />
  <div class="tsb-steps">
    <button
      type="button"
      class="tsb-step"
      tabindex="-1"
      aria-label={stepUpLabel}
      onclick={() => step(1)}
    >
      <ChevronUp size={10} />
    </button>
    <button
      type="button"
      class="tsb-step"
      tabindex="-1"
      aria-label={stepDownLabel}
      onclick={() => step(-1)}
    >
      <ChevronDown size={10} />
    </button>
  </div>
</div>

<style>
  /* Themed spin-box, single metric (was duplicated at 40px and 72px — #2092):
     the border/elevated chrome lives on the wrapper so the chevron steppers
     sit inside the same field, and native number spinners stay hidden. */
  .tsb-box {
    display: flex;
    align-items: stretch;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    transition:
      border-color var(--t-normal),
      box-shadow var(--t-normal);
  }
  .tsb-box:focus-within {
    border-color: var(--xp-2);
    box-shadow: 0 0 0 1px var(--focus-ring);
  }
  .tsb-input {
    width: 40px;
    min-height: 32px;
    box-sizing: border-box;
    padding: var(--s2) 0 var(--s2) var(--s2);
    background: transparent;
    border: none;
    outline: none;
    color: var(--text-primary);
    font-size: 13px;
    text-align: center;
    appearance: none;
    -moz-appearance: textfield;
  }
  .tsb-input::-webkit-outer-spin-button,
  .tsb-input::-webkit-inner-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }
  .tsb-steps {
    display: flex;
    flex-direction: column;
    border-left: 1px solid var(--border);
  }
  .tsb-step {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    padding: 0;
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .tsb-step + .tsb-step {
    border-top: 1px solid var(--border);
  }
  .tsb-step:hover {
    color: var(--text-primary);
    background: var(--hover);
  }
  /* ≥40px touch target on compact layouts. */
  @media (pointer: coarse), (max-width: 640px) {
    .tsb-input {
      min-height: 40px;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .tsb-box,
    .tsb-step {
      transition: none;
    }
  }
</style>
