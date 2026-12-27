import { describe, it, expect, beforeEach } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { register, init, locale } from 'svelte-i18n';
import InsightPanel from './InsightPanel.svelte';
import type { Insight } from '$lib/utils/insights';

register('en', () =>
  Promise.resolve({
    analyticsPage: {
      insightsTitle: 'Insights',
      insightsEmpty: 'No insights',
      insights: {
        'consistency.activeDays': '{count} of {total} days',
        'consistency.bestDay': '{date}: {xp} XP',
      },
    },
  })
);

describe('InsightPanel stable keying (#2024)', () => {
  beforeEach(async () => {
    cleanup();
    await init({ fallbackLocale: 'en', initialLocale: 'en' });
    locale.set('en');
  });

  it('preserves row DOM identity when values update or key order changes', async () => {
    const initial: Insight[] = [
      {
        icon: 'calendar-check',
        key: 'consistency.activeDays',
        values: { count: 4, total: 7 },
        stat: '4/7',
      },
      {
        icon: 'trophy',
        key: 'consistency.bestDay',
        values: { date: '2026-01-01', xp: 100 },
        stat: '100 XP',
      },
    ];

    const { container, rerender } = render(InsightPanel, { items: initial });
    const firstRows = Array.from(container.querySelectorAll('li.ip-item'));
    expect(firstRows).toHaveLength(2);

    // Same keys, different value order and updated numbers — rows should update
    // in place without remounting.
    await rerender({
      items: [
        {
          icon: 'calendar-check',
          key: 'consistency.activeDays',
          values: { total: 30, count: 12 },
          stat: '12/30',
        },
        {
          icon: 'trophy',
          key: 'consistency.bestDay',
          values: { xp: 250, date: '2026-01-02' },
          stat: '250 XP',
        },
      ],
    });

    const nextRows = Array.from(container.querySelectorAll('li.ip-item'));
    expect(nextRows).toHaveLength(2);
    expect(nextRows[0]).toBe(firstRows[0]);
    expect(nextRows[1]).toBe(firstRows[1]);
    expect(nextRows[0].textContent).toContain('12/30');
    expect(nextRows[1].textContent).toContain('250 XP');
  });

  it('supports explicit id to disambiguate items sharing an i18n key', () => {
    const items: Insight[] = [
      {
        id: 'row-a',
        icon: 'trophy',
        key: 'consistency.bestDay',
        values: { date: '2026-01-01', xp: 50 },
        stat: '50 XP',
      },
      {
        id: 'row-b',
        icon: 'trophy',
        key: 'consistency.bestDay',
        values: { date: '2026-01-02', xp: 80 },
        stat: '80 XP',
      },
    ];

    const { container } = render(InsightPanel, { items });
    const rows = container.querySelectorAll('li.ip-item');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('50 XP');
    expect(rows[1].textContent).toContain('80 XP');
  });
});
