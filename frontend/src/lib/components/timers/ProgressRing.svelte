<script lang="ts">
  import type { Snippet } from 'svelte';
  import { RING_CIRCUMFERENCE, RING_RADIUS, ringDashOffset } from './primitives';

  interface Props {
    /** Fill fraction, 0–1 (clamped internally). */
    progress: number;
    /** CSS box size in px — geometry stays on the shared 80px viewBox. */
    size?: number;
    /** Foreground stroke override (e.g. a timer's custom color). */
    color?: string | null;
    /** Success stroke for a finished timer without a custom color. */
    finished?: boolean;
    /** Center overlay content (e.g. the remaining-time readout). */
    /** Line width in viewBox units (80 = full diameter). */
    stroke?: number;
    children?: Snippet;
  }

  const {
    progress,
    size = 80,
    color = null,
    finished = false,
    stroke = 5,
    children,
  }: Props = $props();
</script>

<div class="ring-wrap" style:width="{size}px" style:height="{size}px" style:--ring-stroke={stroke}>
  <svg viewBox="0 0 80 80" class="ring" aria-hidden="true">
    <circle cx="40" cy="40" r={RING_RADIUS} class="ring-bg" />
    <circle
      cx="40"
      cy="40"
      r={RING_RADIUS}
      class={['ring-fg', { finished }]}
      style:stroke={color || null}
      stroke-dasharray={RING_CIRCUMFERENCE}
      stroke-dashoffset={ringDashOffset(progress)}
    />
  </svg>
  {#if children}{@render children()}{/if}
</div>

<style>
  .ring-wrap {
    position: relative;
    flex-shrink: 0;
  }
  .ring {
    width: 100%;
    height: 100%;
    transform: rotate(-90deg);
  }
  .ring-bg {
    fill: none;
    stroke: var(--border);
    stroke-width: var(--ring-stroke);
  }
  .ring-fg {
    fill: none;
    stroke: var(--xp);
    stroke-width: var(--ring-stroke);
    stroke-linecap: round;
    /* Smooths the shared engine's 250ms tick — kept intentionally, it is the
       tick cadence rather than an entrance/transition. */
    transition: stroke-dashoffset var(--t-normal);
  }
  .ring-fg.finished {
    stroke: var(--success);
  }
  @media (prefers-reduced-motion: reduce) {
    .ring-fg {
      transition: none;
    }
  }
</style>
