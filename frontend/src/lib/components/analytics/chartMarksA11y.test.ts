import { describe, it, expect, beforeEach } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { locale } from '$lib/stores/locale';
import { localDayKey } from '$lib/utils/date';
import WeekdayBars from './WeekdayBars.svelte';
import SeasonMatrix from './SeasonMatrix.svelte';
import ConsistencyHeatmap from './ConsistencyHeatmap.svelte';
import GithubActivity from './GithubActivity.svelte';

// #2289: every chart mark conveying data must be keyboard-reachable and expose
// its value to assistive tech (role=button + tabindex + aria-label), with the
// hover tooltip also driven by focus.

const day = (date: string, xp: number) => ({
  date,
  xp,
  events: Math.max(1, Math.round(xp / 20)),
  goals_completed: 0,
  pomodoros: 0,
  notes: 0,
});

beforeEach(() => {
  cleanup();
  locale.set('en');
});

describe('WeekdayBars marks', () => {
  it('exposes each bar as a labelled, focusable mark with a focus tooltip', async () => {
    const { container } = render(WeekdayBars, {
      activity: [day('2025-01-06', 120), day('2025-01-07', 80)],
    });

    const cols = container.querySelectorAll('.wd-col[role="button"]');
    expect(cols).toHaveLength(7);
    expect(cols[0].getAttribute('tabindex')).toBe('0');
    expect(cols[0].getAttribute('aria-label')).toMatch(/Mon.*120/);

    // Focus opens the same tooltip hover users get.
    await fireEvent.focus(cols[0]);
    expect(container.querySelector('.chart-tooltip')).toBeTruthy();

    // Enter toggles the tooltip off for the focused mark.
    await fireEvent.keyDown(cols[0], { key: 'Enter' });
    expect(container.querySelector('.chart-tooltip')).toBeNull();
  });
});

describe('SeasonMatrix marks', () => {
  it('uses a roving tabindex and arrow-key navigation across cells', async () => {
    const { container } = render(SeasonMatrix, {
      seasonality: { cells: [{ weekday: 0, hour: 10, count: 5, xp: 50 }], max: 50 },
    });

    const cells = container.querySelectorAll('.sm-cell[role="button"]');
    expect(cells).toHaveLength(168);

    // Exactly one cell is in the Tab order — the data peak.
    const peak = container.querySelector('.sm-cell.peak');
    expect(peak).not.toBeNull();
    expect(peak!.getAttribute('tabindex')).toBe('0');
    expect(peak!.getAttribute('data-d')).toBe('0');
    expect(peak!.getAttribute('data-h')).toBe('10');
    expect(peak!.getAttribute('aria-label')).toMatch(/Mon.*10.*50/);

    await fireEvent.focus(peak!);
    expect(container.querySelector('.chart-tooltip')).toBeTruthy();

    await fireEvent.keyDown(peak!, { key: 'ArrowRight' });
    const next = container.querySelector('.sm-cell[data-d="0"][data-h="11"]');
    expect(document.activeElement).toBe(next);
    expect(next!.getAttribute('tabindex')).toBe('0');
  });
});

describe('ConsistencyHeatmap marks', () => {
  it('keeps a single tab stop and moves focus by week/day with arrows', async () => {
    const { container } = render(ConsistencyHeatmap, {
      activity: [day(localDayKey(new Date()), 100)],
      days: 30,
    });

    const cells = container.querySelectorAll('.hm-cell[role="button"]');
    expect(cells.length).toBeGreaterThan(28);

    const tabbable = [...cells].filter((c) => c.getAttribute('tabindex') === '0');
    expect(tabbable).toHaveLength(1);
    expect(tabbable[0].getAttribute('aria-label')).toMatch(/\w/);

    // Delegated focusin drives the tooltip.
    await fireEvent.focusIn(tabbable[0]);
    expect(container.querySelector('.chart-tooltip')).toBeTruthy();

    // ArrowLeft moves one week back.
    const expected = new Date();
    expected.setDate(expected.getDate() - 7);
    await fireEvent.keyDown(tabbable[0], { key: 'ArrowLeft' });
    const active = document.activeElement as HTMLElement;
    expect(active.dataset.k).toBe(localDayKey(expected));
  });
});

describe('GithubActivity marks', () => {
  const weekly = Array.from({ length: 12 }, (_, i) => ({
    week_start: localDayKey(new Date(2025, 0, 6 + i * 7)),
    pushes: 3 + i,
    pull_requests: i,
    issues: 1,
    comments: 0,
  }));

  it('exposes each stacked segment as a labelled mark with one tab stop', () => {
    const { container } = render(GithubActivity, {
      github: { available: true, weekly },
    });

    const segs = container.querySelectorAll('.gh-seg[role="button"]');
    expect(segs).toHaveLength(48);
    const tabbable = [...segs].filter((s) => s.getAttribute('tabindex') === '0');
    expect(tabbable).toHaveLength(1);
    expect(segs[0].getAttribute('aria-label')).toMatch(/Commits.*3/);
  });

  it('keeps ghost segments out of the tab order and hidden from AT', () => {
    const { container } = render(GithubActivity, {
      github: { available: false, weekly: [] },
    });
    const segs = container.querySelectorAll('.gh-seg');
    expect(segs.length).toBeGreaterThan(0);
    for (const seg of segs) {
      expect(seg.getAttribute('tabindex')).toBe('-1');
      expect(seg.getAttribute('aria-hidden')).toBe('true');
    }
  });
});
