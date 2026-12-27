import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import { get } from 'svelte/store';
import type { AnalyticsOverview } from '$lib/api';

const { apiMock } = vi.hoisted(() => ({
  apiMock: { analytics: { overview: vi.fn(), github: vi.fn() } },
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import AnalyticsPage from './+page.svelte';
import { appHeaderTabs } from '$lib/stores/appHeader';
import { find } from '$lib/testing/dom';

const overview = (days: number): AnalyticsOverview => ({
  days,
  daily_activity: [],
  xp_by_type: [],
  seasonality: { cells: [], max: 0 },
  mood_activity: { points: [], pearson_r: null, sample_size: 0 },
  goals: { by_state: {}, by_temporality: [], funnel: [] },
  streaks: {
    current_streak: 0,
    longest_streak: 0,
    active_streaks: 0,
    total_checkins: 0,
    checkin_rate_30d: 0,
  },
  github: { available: false, weekly: [] },
  summary: {
    total_xp: 0,
    window_xp: 0,
    active_days: 0,
    avg_daily_xp: 0,
    best_day: null,
    prev_total_xp: 0,
    prev_active_days: 0,
  },
});

const rangeControl = () => {
  const control = get(appHeaderTabs)?.trailing?.find((c) => c.type === 'segmented');
  if (control?.type !== 'segmented') throw new Error('range selector was not published');
  return control;
};

describe('/analytics', () => {
  beforeEach(async () => {
    cleanup();
    vi.clearAllMocks();
    localStorage.clear();
    apiMock.analytics.overview.mockImplementation(async (days: number) => overview(days));
    apiMock.analytics.github.mockResolvedValue({ available: false, weekly: [], summary: null });
    render(AnalyticsPage);
    await waitFor(() => expect(find('[role="tabpanel"]')).not.toBeNull());
  });

  it('publishes one header tab per slide and renders each of them', async () => {
    const ids = get(appHeaderTabs)?.tabs.map((tab) => tab.id) ?? [];
    expect(ids).toEqual(['consistency', 'trend', 'seasonality', 'mood', 'goals', 'github']);
    for (const id of ids) {
      get(appHeaderTabs)?.onSelect(id);
      await waitFor(() => expect(get(appHeaderTabs)?.activeId).toBe(id));
      expect(find('[role="tabpanel"]')).not.toBeNull();
    }
  });

  it('moves between slides with the arrow keys, wrapping around', async () => {
    await fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    await waitFor(() => expect(get(appHeaderTabs)?.activeId).toBe('trend'));
    await fireEvent.keyDown(document.body, { key: 'ArrowLeft' });
    await fireEvent.keyDown(document.body, { key: 'ArrowLeft' });
    await waitFor(() => expect(get(appHeaderTabs)?.activeId).toBe('github'));
  });

  it('re-windows the dashboard from the range selector', async () => {
    expect(rangeControl().activeId).toBe('180');
    rangeControl().onSelect('90');
    await waitFor(() => expect(rangeControl().activeId).toBe('90'));
    expect(apiMock.analytics.overview).toHaveBeenLastCalledWith(90);
  });
});
