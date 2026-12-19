<script lang="ts">
  /**
   * Shared progress bar component (#255).
   * Replaces duplicated progress-track/progress-fill markup across XPBar,
   * GoalRow, goals/+page, OnboardingTour, etc.
   */
  interface Props {
    value?: number;
    max?: number;
    color?: string;
    height?: number;
    variant?: 'default' | 'success';
    /** Accessible name announced by screen readers (#1309). */
    label?: string;
  }

  const {
    value = 0,
    max = 100,
    color = '',
    height = 6,
    variant = 'default',
    label = '',
  }: Props = $props();

  const pct = $derived(max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0);
</script>

<div
  class="progress-track"
  style="height: {height}px; border-radius: {Math.max(1, height / 2)}px;"
  role="progressbar"
  aria-valuemin={0}
  aria-valuemax={max}
  aria-valuenow={Math.round(value * 100) / 100}
  aria-valuetext="{Math.round(pct)}%"
  aria-label={label || undefined}
>
  <div
    class="progress-fill"
    class:success={variant === 'success'}
    style="width: {pct}%; {color ? `background: ${color};` : ''}"
  ></div>
</div>

<style>
  .progress-track {
    background: color-mix(in srgb, var(--text-primary) 10%, transparent);
    overflow: hidden;
    position: relative;
  }

  .progress-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--xp) 0%, var(--xp-2) 52%, var(--xp-3) 100%);
    transition: width 0.6s cubic-bezier(0.4, 0, 0.2, 1);
  }

  .progress-fill.success {
    background: var(--success);
  }
</style>
