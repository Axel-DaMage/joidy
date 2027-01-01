import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));

import { buildNavItems, navItemVisible } from './navItems';

const label = (key: string) => key;

describe('buildNavItems', () => {
  it('returns every def in order when no predicate is given (backward compatible)', () => {
    const items = buildNavItems(label);
    expect(items[0].href).toBe('/today');
    expect(items.length).toBeGreaterThan(10);
    // The pinned analytics entry stays last with its flag intact.
    expect(items.at(-1)).toMatchObject({ href: '/analytics', pinned: true });
  });

  it('drops the entries the predicate hides and keeps the rest in order', () => {
    const items = buildNavItems(label, (path) => navItemVisible(path, true));
    expect(items.some((i) => i.href === '/today')).toBe(false);
    expect(items[0].href).toBe('/');
    expect(items.at(-1)).toMatchObject({ href: '/analytics', pinned: true });
  });
});

describe('navItemVisible (#2520)', () => {
  it('hides /today once the day resolved', () => {
    expect(navItemVisible('/today', true)).toBe(false);
  });

  it('keeps /today while the day is unresolved', () => {
    expect(navItemVisible('/today', false)).toBe(true);
  });

  it('fails open — an unavailable backend or missing snapshot never hides the tab', () => {
    // todayProgress emits dayResolved:false whenever todayData is null or the
    // ritual backend is unavailable, so `false` covers every gap case.
    expect(navItemVisible('/today', false)).toBe(true);
  });

  it('never hides non-today entries, resolved day or not', () => {
    for (const path of ['/', '/notes', '/streaks', '/goals', '/analytics']) {
      expect(navItemVisible(path, true)).toBe(true);
      expect(navItemVisible(path, false)).toBe(true);
    }
  });
});
