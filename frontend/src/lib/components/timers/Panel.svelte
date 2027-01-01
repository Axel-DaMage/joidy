<script lang="ts">
  /** Boxed Time Hub panel. Owns the view's only header dialect (#2092):
   *  icon + 13px title, with quiet meta/actions on the right. */
  import type { Component, Snippet } from 'svelte';
  import { rise, staggerDelay } from '$lib/utils/motion';

  /* eslint-disable prefer-const -- destructure includes a $bindable prop; must stay let */
  let {
    icon: Icon,
    title,
    order = 0,
    fill = false,
    fixed = false,
    bodyHeight = $bindable(0),
    actions,
    children,
  }: {
    icon: Component<{ size?: number; strokeWidth?: number }>;
    title: string;
    /** Position in the entrance stagger. */
    order?: number;
    /** Take the column's remaining height; the body scrolls. */
    fill?: boolean;
    /** Pin height to --hub-bottom-h from the /timers grid; the body scrolls.
     *  Keeps the bottom panels of both columns edge-aligned. */
    fixed?: boolean;
    /** Measured height available to the content. */
    bodyHeight?: number;
    actions?: Snippet;
    children: Snippet;
  } = $props();
  /* eslint-enable prefer-const */
</script>

<section
  class={['card panel', { fill, fixed }]}
  aria-label={title}
  in:rise={{ delay: staggerDelay(order) }}
>
  <header class="panel-head">
    <Icon size={15} strokeWidth={1.8} />
    <h2>{title}</h2>
    {#if actions}<div class="head-actions">{@render actions()}</div>{/if}
  </header>
  <div class="panel-body" bind:clientHeight={bodyHeight}>{@render children()}</div>
</section>

<style>
  .panel {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    flex-shrink: 0;
    min-width: 0;
    padding: var(--s3);
  }
  .panel.fill {
    flex: 1 1 0;
    min-height: 200px;
  }
  .panel.fixed {
    flex: 0 0 var(--hub-bottom-h, auto);
    min-height: 0;
  }
  .panel-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-height: 28px;
    flex-shrink: 0;
    color: var(--text-secondary);
  }
  h2 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.01em;
    color: var(--text-primary);
  }
  .head-actions {
    display: flex;
    align-items: center;
    gap: var(--s2);
    margin-left: auto;
  }
  .head-actions :global(.btn) {
    position: relative;
    min-height: 28px;
    padding: var(--s1_5) var(--s2);
    font-size: 12px;
  }
  /* 40px tap target (#2288): transparent overlay grows the hit area
     without growing the 28px visual. */
  .head-actions :global(.btn)::before {
    content: '';
    position: absolute;
    inset: -6px -4px;
  }
  .panel-body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }
  @media (pointer: coarse), (max-width: 640px) {
    .head-actions :global(.btn),
    .panel-body :global(.btn-icon) {
      min-width: 40px;
      min-height: 40px;
    }
  }
</style>
