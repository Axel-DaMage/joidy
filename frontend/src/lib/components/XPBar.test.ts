import { describe, it, expect, beforeEach } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { vi } from 'vitest';

// Use vi.hoisted so the mock stores are initialised before the hoisted
// vi.mock factory runs — same pattern as Plant.test.ts.
const mocks = vi.hoisted(() => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports -- vi.hoisted factories must be synchronous
  const { writable } = require('svelte/store') as typeof import('svelte/store');
  return {
    totalXP: writable(0),
    globalLevel: writable(1),
    xpToNextLevel: writable<number | null>(600),
    levelProgress: writable(0),
    plantStageName: writable('semilla'),
    xpEvents: writable<{ amount: number; id: string; x?: number; y?: number }[]>([]),
    celebrations: writable<{ kind: 'level' | 'milestone'; value: number; id: string }[]>([]),
  };
});

vi.mock('$lib/stores/gamification', () => ({
  ...mocks,
  MAX_LEVEL: 100,
}));

import XPBar from './XPBar.svelte';

describe('XPBar — level-first rendering (#1828)', () => {
  beforeEach(() => {
    cleanup();
    mocks.totalXP.set(0);
    mocks.globalLevel.set(1);
    mocks.xpToNextLevel.set(600);
    mocks.levelProgress.set(0);
    mocks.plantStageName.set('semilla');
    mocks.xpEvents.set([]);
    mocks.celebrations.set([]);
  });

  it('shows the level badge and the intra-level progress bar', () => {
    mocks.globalLevel.set(12);
    mocks.levelProgress.set(42);
    const { container } = render(XPBar, {});
    expect(container.querySelector('.xp-badge')?.textContent).toContain('12');
    const bar = container.querySelector('[role="progressbar"]');
    expect(bar).not.toBeNull();
    expect(bar?.getAttribute('aria-valuenow')).toBe('42');
    expect(bar?.getAttribute('aria-valuemax')).toBe('100');
  });

  it('shows the XP-to-next-level hint with the next level number', () => {
    mocks.globalLevel.set(12);
    mocks.xpToNextLevel.set(240);
    const { container } = render(XPBar, {});
    const hint = container.querySelector('.xp-to-next');
    expect(hint?.textContent).toContain('240');
    expect(hint?.textContent).toContain('13');
  });

  it('renders the max-level state only when the server caps progression', () => {
    mocks.globalLevel.set(100);
    mocks.xpToNextLevel.set(null);
    mocks.levelProgress.set(100);
    const { container } = render(XPBar, {});
    const hint = container.querySelector('.xp-to-next');
    // es default locale: "NIVEL MÁX"
    expect(hint?.textContent?.toUpperCase()).toContain('NIVEL');
  });

  it('does not show a max state while progression continues', () => {
    mocks.xpToNextLevel.set(500);
    const { container } = render(XPBar, {});
    expect(container.querySelector('.xp-max')).toBeNull();
  });

  it('shows the plant stage as secondary info', () => {
    mocks.plantStageName.set('brote');
    const { container } = render(XPBar, {});
    const plant = container.querySelector('.xp-plant');
    expect(plant?.textContent).toContain('brote');
  });

  it('renders floating +XP events', () => {
    mocks.xpEvents.set([{ amount: 15, id: 'xp-1' }]);
    const { container } = render(XPBar, {});
    const float = container.querySelector('.xp-float');
    expect(float?.textContent).toContain('+15 XP');
  });

  it('renders a level-up celebration burst', () => {
    mocks.celebrations.set([{ kind: 'level', value: 9, id: 'c-1' }]);
    const { container } = render(XPBar, {});
    const el = container.querySelector('.xp-celebrate-level');
    expect(el).not.toBeNull();
    expect(el?.textContent).toContain('9');
  });

  it('renders a milestone celebration burst', () => {
    mocks.celebrations.set([{ kind: 'milestone', value: 30, id: 'c-2' }]);
    const { container } = render(XPBar, {});
    const el = container.querySelector('.xp-celebrate-milestone');
    expect(el?.textContent).toContain('30');
  });
});
