import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import VirtualList from './VirtualList.svelte';

// jsdom lacks ResizeObserver.
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function makeItems(n: number) {
  return Array.from({ length: n }, (_, i) => ({ id: `n${i}`, title: `item ${i}` }));
}

describe('VirtualList', () => {
  beforeEach(() => {
    (globalThis as Record<string, unknown>).ResizeObserver = ROStub;
    // Rows measure at 10px — distinct from the itemHeight fallback (26px) so a
    // heights write is observable through the spacer's total height.
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      height: 10,
      width: 0,
      top: 0,
      left: 0,
      right: 0,
      bottom: 10,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('renders the visible window keyed by item identity', () => {
    const { container } = render(VirtualList, {
      items: makeItems(200),
      itemHeight: 26,
    });
    const rows = container.querySelectorAll('.virtual-content [data-index]');
    expect(rows.length).toBeGreaterThan(0);
    const indices = [...rows].map((r) => Number((r as HTMLElement).dataset.index));
    // Keys are item ids — window-local indices must be contiguous from 0.
    expect(Math.min(...indices)).toBe(0);
    expect(new Set(indices).size).toBe(indices.length);
  });

  it('defers measured-height writes out of the row mount window', async () => {
    const { container } = render(VirtualList, {
      items: makeItems(200),
      itemHeight: 26,
    });
    const spacer = container.querySelector('.virtual-spacer') as HTMLElement;

    // observeItem's initial heights write must not land synchronously during
    // row setup: `heights` feeds `positions` → `visibleItems`, the collection
    // of the keyed {#each}. A synchronous write lets a later commit() re-read
    // a changed collection and reconcile against stale items — the
    // `items.get(key)` undefined `.e` TypeError (sveltejs/svelte#17791).
    expect(spacer.style.height).toBe('5200px');

    // The deferred write (queueMicrotask) still lands and re-lays-out the list.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await tick();
    expect(spacer.style.height).not.toBe('5200px');
  });
});
