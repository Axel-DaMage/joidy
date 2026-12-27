import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { PersonalStreak, StreakStats } from '$lib/api';

// ── $app/state + $app/navigation mocks ───────────────────────────────────────
// The crash behind #1901 was a `$effect` that read `?streak=` from `page.url`
// and stripped it with `replaceState`: in SvelteKit 3 a shallow replaceState
// rewrites `page.state` but never `page.url`, so the effect self-retriggered
// forever. The mock below reproduces that contract — `replaceState` writes a
// FRESH `state` object while `page.url` keeps the param — so a regression back
// to a reactive reader would loop again (and blow past the call counts
// asserted here) instead of silently passing.
const stateRef = vi.hoisted(() => ({
  page: {
    url: new URL('http://localhost/streaks?streak=1'),
    state: {} as Record<string, unknown>,
  },
}));

vi.mock('$app/state', () => ({
  get page() {
    return stateRef.page;
  },
}));

const nav = vi.hoisted(() => ({
  afterNavigateCallbacks: [] as Array<(_nav: { to: { url: URL } | null }) => void>,
  replaceStateCalls: [] as Array<{ url: unknown; state: unknown }>,
}));

vi.mock('$app/navigation', () => ({
  afterNavigate: (cb: (_nav: { to: { url: URL } | null }) => void) => {
    nav.afterNavigateCallbacks.push(cb);
  },
  goto: vi.fn(),
  // Mirrors Kit 3: only `state` changes (fresh object); `page.url` is untouched.
  replaceState: (url: unknown, state: unknown) => {
    nav.replaceStateCalls.push({ url, state });
    stateRef.page.state = {};
    return Promise.resolve();
  },
}));

vi.mock('$app/paths', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$app/paths')>();
  return { ...mod, resolve: (path: string) => path };
});

// api: keep the real module shape, stub only what the streaks page calls.
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  return {
    ...mod,
    api: {
      ...mod.api,
      personalStreaks: {
        ...mod.api.personalStreaks,
        list: vi.fn(async () => streaksFixture),
        stats: vi.fn(async () => statsFixture),
      },
      userSettings: {
        ...mod.api.userSettings,
        get: vi.fn(async () => ({ value: null })),
        set: vi.fn(async () => ({})),
      },
    },
  };
});

import StreaksPage from './+page.svelte';

function makeStreak(id: number, name: string): PersonalStreak {
  return {
    id,
    name,
    emoji: '🔥',
    icon: '',
    description: '',
    color: '#c8a96e',
    theme: 'solid',
    category: 'general',
    start_date: '2024-01-01',
    target_date: null,
    offset: 0,
    frequency: 'daily',
    frequency_days: 1,
    snowball_mode: false,
    is_system: false,
    system_key: null,
    is_archived: false,
    current_streak: 3,
    longest_streak: 5,
    best_streak: 5,
    total_checkins: 10,
    freeze_count: 0,
    freeze_used: 0,
    days_remaining: null,
    completion_pct: null,
    today_checked: false,
    history: [],
    created_at: '2024-01-01T00:00:00',
  };
}

const streaksFixture: PersonalStreak[] = [makeStreak(1, 'Morning run'), makeStreak(2, 'Read')];
const statsFixture: StreakStats = {
  total_active: 2,
  total_archived: 0,
  longest_ever: 5,
  longest_name: 'Morning run',
  total_checkins: 10,
  checkin_rate: 0,
  days_tracked: 10,
};

async function settle(rounds = 10) {
  for (let i = 0; i < rounds; i++) await tick();
}

function selectedTitle(container: HTMLElement): string {
  return container.querySelector('.detail-content')?.getAttribute('aria-label') ?? '';
}

describe('/streaks — ?streak= deep-link consumption (#1901)', () => {
  beforeEach(() => {
    cleanup();
    stateRef.page.url = new URL('http://localhost/streaks?streak=1');
    stateRef.page.state = {};
    nav.afterNavigateCallbacks.length = 0;
    nav.replaceStateCalls.length = 0;
    localStorage.clear();
    sessionStorage.clear();
  });

  it('selects the deep-linked streak without a replaceState loop', async () => {
    const { container } = render(StreaksPage);
    await settle(30);

    // The onMount consumer selected streak 1 and stripped the param once —
    // with `page.url` still showing `?streak=1` (Kit 3 semantics), a reactive
    // reader would keep calling replaceState on every tick.
    expect(selectedTitle(container)).toBe('Morning run');
    expect(
      nav.replaceStateCalls.filter((c) => String(c.url) === '/streaks').length
    ).toBe(1);
  }, 30000);

  it('consumes SPA navigations via afterNavigate, once per observation', async () => {
    const { container } = render(StreaksPage);
    await settle(30);
    expect(nav.afterNavigateCallbacks.length).toBeGreaterThan(0);
    expect(selectedTitle(container)).toBe('Morning run');

    for (const cb of nav.afterNavigateCallbacks) {
      cb({ to: { url: new URL('http://localhost/streaks?streak=2') } });
    }
    await settle(30);
    expect(selectedTitle(container)).toBe('Read');

    // Repeated identical observations stay bounded — each callback strips the
    // param once, nothing fans out.
    const before = nav.replaceStateCalls.length;
    for (const cb of nav.afterNavigateCallbacks) {
      cb({ to: { url: new URL('http://localhost/streaks?streak=2') } });
    }
    await settle(10);
    expect(nav.replaceStateCalls.length).toBeLessThanOrEqual(
      before + nav.afterNavigateCallbacks.length
    );
  }, 30000);
});
