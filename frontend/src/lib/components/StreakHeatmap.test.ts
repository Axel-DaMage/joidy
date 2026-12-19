import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';

// `cellLabel` calls `getLocale()` for every rendered cell (title + aria-label),
// so its call count is a proxy for how many times the day grids re-render.
vi.mock('$lib/stores/locale', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/stores/locale')>();
  return { ...mod, getLocale: vi.fn(() => 'en') };
});

import { getLocale } from '$lib/stores/locale';
import StreakHeatmap from './StreakHeatmap.svelte';
import type { StreakDay } from '$lib/api';

const localeCalls = () => vi.mocked(getLocale).mock.calls.length;

// Flushes pending microtasks; a self-invalidating derived keeps scheduling
// new renders on every pass, so repeated ticks must NOT keep re-rendering.
async function settle(rounds = 15) {
  for (let i = 0; i < rounds; i++) await tick();
}

describe('StreakHeatmap — dayDataMap must not self-invalidate (#1901)', () => {
  beforeEach(() => {
    cleanup();
    vi.mocked(getLocale).mockClear();
  });

  it('stops re-rendering after the initial pass with history + startDate', async () => {
    const history: StreakDay[] = [{ date: '2024-06-10', checked: true }];
    render(StreakHeatmap, {
      props: { history, startDate: '2024-06-01', color: '#c8a96e' },
    });
    await settle();
    const before = localeCalls();
    await settle(10);
    // Without the fix, `dayDataMap` mutates reactive state (SvelteMap.set,
    // SvelteDate.setDate) it also reads — the derived invalidates itself every
    // pass and the grids re-render on every tick: call counts keep growing.
    expect(localeCalls()).toBe(before);
  });
});
