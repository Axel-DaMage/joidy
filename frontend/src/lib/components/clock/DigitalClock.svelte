<script lang="ts">
  import type { ClockStyleProps } from './types';
  import { clockSegments, segmentText } from './segments';

  const {
    hours,
    minutes,
    seconds,
    ampm = null,
    h = 0,
    mode = 'clock',
  }: ClockStyleProps = $props();

  const text = $derived(segmentText(clockSegments({ hours, minutes, seconds, h }, mode)));
</script>

<span class="digital-clock">
  {#if text.ghost}<span class="seg-ghost" aria-hidden="true">{text.ghost}</span>{/if}{text.body}{#if ampm}<span class="ampm">{ampm}</span>{/if}
</span>

<style>
  .digital-clock {
    font-weight: 300;
    color: var(--text-primary);
    letter-spacing: 0.04em;
    white-space: nowrap;
  }
  .seg-ghost {
    visibility: hidden;
  }
  .ampm {
    font-size: 0.45em;
    margin-left: 0.35em;
    color: var(--text-muted);
    letter-spacing: 0.05em;
  }
</style>
