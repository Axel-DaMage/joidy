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
    /** Measured height available to the content. */
    bodyHeight?: number;
    actions?: Snippet;
    children: Snippet;
  } = $props();
  /* eslint-enable prefer-const */
</script>

<section
  class={['card panel', { fill }]}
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
    padding: var(--s1_5) var(--s2);
    font-size: 12px;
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
