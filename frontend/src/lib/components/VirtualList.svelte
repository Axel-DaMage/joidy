<script lang="ts" generics="T">
  import { onMount, tick } from 'svelte';

  interface Props {
    items?: T[];
    /** This now acts as a default/fallback height */
    itemHeight?: number;
    buffer?: number;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    getKey?: (item: T, index: number) => number | string;
    scrollTop?: number;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onScrollChange?: (scrollTop: number) => void;
    /** Fired when the user scrolls within `bottomThreshold` pixels of the end. */
    onNearBottom?: () => void;
    bottomThreshold?: number;
    /** Optional semantics for the outer container (e.g. role="tree" for the
        virtualized notes tree, #1269). Left undefined by default. */
    role?: string | undefined;
    ariaLabel?: string | undefined;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    items = [],
    itemHeight = 32,
    buffer = 5,
    getKey = (item: T, i: number) => (item as { id?: number | string }).id ?? i,
    scrollTop = $bindable(0),
    onScrollChange = () => {},
    onNearBottom = () => {},
    bottomThreshold = 300,
    role = undefined,
    ariaLabel = undefined,
  }: Props = $props();
  /* eslint-enable prefer-const */

  let containerEl: HTMLElement;
  let containerHeight = $state(400);

  // Track dynamic heights
  let heights: number[] = $state([]);

  $effect(() => {
    if (heights.length !== items.length) {
      heights.length = items.length;
    }
  });

  // Calculate cumulative positions based on measured heights or fallback
  const positions: number[] = $derived.by(() => {
    let currentY = 0;
    return items.map((_, i) => {
      const p = currentY;
      currentY += heights[i] || itemHeight;
      return p;
    });
  });

  // Calculate total height
  const totalHeight = $derived(
    positions.length > 0
      ? positions[positions.length - 1] + (heights[heights.length - 1] || itemHeight)
      : 0
  );

  // Binary search for start index (since positions is sorted)
  function findIndex(scrollTop: number) {
    if (positions.length === 0) return 0;
    // If the query point is beyond the last item (scrolled to the bottom),
    // return the last index instead of falling through to 0 — otherwise
    // endIndex collapses below startIndex and the list renders nothing
    // (the user sees a black/empty gap at the bottom of the list).
    const lastIdx = positions.length - 1;
    if (positions[lastIdx] + (heights[lastIdx] || itemHeight) <= scrollTop) {
      return lastIdx;
    }
    let low = 0;
    let high = lastIdx;
    while (low <= high) {
      const mid = Math.floor((low + high) / 2);
      const pos = positions[mid];
      const h = heights[mid] || itemHeight;
      if (pos <= scrollTop && pos + h > scrollTop) {
        return mid;
      }
      if (pos < scrollTop) {
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    return 0;
  }

  const startIndex = $derived(Math.max(0, findIndex(scrollTop) - buffer));
  const endIndex = $derived(Math.min(items.length, findIndex(scrollTop + containerHeight) + buffer + 1));

  const visibleItems = $derived(items.slice(startIndex, endIndex));
  const offsetY = $derived(positions[startIndex] || 0);

  function onScroll(e: Event) {
    const target = e.target as HTMLElement;
    scrollTop = target.scrollTop;
    onScrollChange(scrollTop);
    // Infinite scroll: fire onNearBottom when close to the bottom.
    if (totalHeight - scrollTop - containerHeight < bottomThreshold) {
      onNearBottom();
    }
  }

  // Sync the container's scroll position when scrollTop is changed
  // externally (e.g. scroll restoration via bind:scrollTop).
  $effect(() => {
    if (containerEl && scrollTop !== containerEl.scrollTop) {
      containerEl.scrollTop = scrollTop;
    }
  });

  let ro: ResizeObserver;

  onMount(() => {
    let destroyed = false;
    tick().then(() => {
      if (destroyed || !containerEl) return;
      containerHeight = containerEl.clientHeight;
      ro = new ResizeObserver((entries) => {
        let changed = false;
        for (const entry of entries) {
          if (entry.target === containerEl) {
            containerHeight = containerEl.clientHeight;
          } else {
            const indexStr = (entry.target as HTMLElement).dataset.index;
            if (indexStr !== undefined) {
              const idx = parseInt(indexStr, 10);
              const height =
                entry.borderBoxSize?.[0]?.blockSize ?? entry.target.getBoundingClientRect().height;
              if (heights[idx] !== height) {
                heights[idx] = height;
                changed = true;
              }
            }
          }
        }
        if (changed) {
          heights = [...heights]; // trigger reactivity
        }
      });
      ro.observe(containerEl);
    });
    return () => {
      destroyed = true;
      if (ro) ro.disconnect();
    };
  });

  // Action to observe individual item nodes
  function observeItem(node: HTMLElement, index: number) {
    node.dataset.index = index.toString();
    if (ro) ro.observe(node);

    // Initial sync. Deferred to a microtask: `heights` feeds `positions` →
    // `visibleItems`, the collection of the keyed {#each} below. Mutating it
    // synchronously during row setup lets a later commit() re-read a changed
    // collection and reconcile against stale items — the `items.get(key)`
    // `undefined.e` TypeError upstream (sveltejs/svelte#17791). Keeping every
    // `heights` write out of the each block's synchronous window removes the
    // vector entirely.
    const h = node.getBoundingClientRect().height;
    queueMicrotask(() => {
      if (!node.isConnected) return;
      // Re-read the index — update() may have shifted it before the task ran.
      const idx = parseInt(node.dataset.index ?? '', 10);
      if (Number.isNaN(idx)) return;
      if (heights[idx] !== h) {
        heights[idx] = h;
        heights = [...heights];
      }
    });

    return {
      update(newIndex: number) {
        node.dataset.index = newIndex.toString();
      },
      destroy() {
        if (ro) ro.unobserve(node);
      },
    };
  }
</script>

<div
  class="virtual-container"
  bind:this={containerEl}
  onscroll={onScroll}
  {role}
  aria-label={ariaLabel}
>
  <!-- The spacer/content/item wrappers are purely structural; marking them
       presentational keeps ARIA ownership (tree → treeitem) intact (#1269). -->
  <div class="virtual-spacer" style="height: {totalHeight}px;" role="presentation">
    <div class="virtual-content" style="transform: translateY({offsetY}px);" role="presentation">
      <!-- Key expression must not read `startIndex`: get_key is re-evaluated
           in both the items loop and reconcile(); if the derived re-computed
           between the two, the same item would key differently and
           items.get(key) misses (the 'e' TypeError). The window-local `i` is
           deterministic — and unused anyway, since getKey resolves id/path. -->
      {#each visibleItems as item, i (getKey(item, i))}
        <div use:observeItem={startIndex + i} role="presentation">
          <!-- Keep <slot> (not {@render children}) while callers still use
               `let:item`/`let:index` — a Snippet prop loses slot typing for
               legacy `let:` usage. Remove when callers pass {#snippet} (#1271). -->
          <!-- svelte-ignore slot_element_deprecated -->
          <slot {item} index={startIndex + i} />
        </div>
      {/each}
    </div>
  </div>
</div>

<style>
  .virtual-container {
    overflow-y: auto;
    overflow-x: hidden;
    height: 100%;
    will-change: scroll-position;
  }
  .virtual-spacer {
    position: relative;
    width: 100%;
  }
  .virtual-content {
    position: absolute;
    left: 0;
    top: 0;
    right: 0;
  }
</style>
