import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor } from '@testing-library/svelte';

const { apiMock } = vi.hoisted(() => ({
  apiMock: { skills: { list: vi.fn(), tree: vi.fn() } },
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import SkillsPage from './+page.svelte';
import { click, find, need } from '$lib/testing/dom';

const LEVELS = [
  ['Bloqueado', 'locked'],
  ['Aprendiz', 'apprentice'],
  ['Oficial', 'journeyman'],
  ['Experto', 'expert'],
  ['Maestro', 'master'],
] as const;

const rowLevels = () =>
  [...document.querySelectorAll<HTMLElement>('.skill-row .level-badge')].map(
    (el) => el.dataset.level
  );

describe('/skills', () => {
  beforeEach(async () => {
    cleanup();
    apiMock.skills.tree.mockResolvedValue({ nodes: [], edges: [] });
    apiMock.skills.list.mockResolvedValue(
      LEVELS.map(([, level], i) => ({
        id: i,
        tag_id: i,
        tag_name: `skill-${level}`,
        level,
        note_count: i,
        first_unlocked_at: null,
      }))
    );
    render(SkillsPage);
    await waitFor(() => expect(rowLevels()).toHaveLength(LEVELS.length));
  });

  it('shows the title, beta banner, unlocked count, empty tree and legend', () => {
    expect(need('.skills-header h3').textContent).toMatch(/árbol de habilidades/i);
    expect(find('.beta-banner')).not.toBeNull();
    expect(need('.skills-header .caption').textContent).toMatch(/4\s+habilidades/);
    expect(find('.tree-panel .loading-state')).not.toBeNull();
    const legend = [...document.querySelectorAll('.legend-item')].map((el) =>
      el.textContent?.trim()
    );
    expect(legend).toEqual(['Aprendiz', 'Oficial', 'Experto', 'Maestro']);
  });

  it.each(LEVELS)('filters by %s and resets with Todas', async (label, level) => {
    await click('.level-filter-btn', label);
    expect(need('.level-filter-btn', label).classList.contains('active')).toBe(true);
    expect(rowLevels()).toEqual([level]);

    await click('.level-filter-btn', 'Todas');
    expect(need('.level-filter-btn', 'Todas').classList.contains('active')).toBe(true);
    expect(rowLevels()).toHaveLength(LEVELS.length);
  });
});
