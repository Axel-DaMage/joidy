import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import { get } from 'svelte/store';
import type { Goal } from '$lib/api';

const apiMocks = vi.hoisted(() => ({
  goalsList: vi.fn<() => Promise<Goal[]>>(),
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return {
    ...mod,
    api: mockApi(mod.api, {
      goals: { list: apiMocks.goalsList },
      tags: { list: async () => [] },
      notes: { list: async () => [] },
      planning: { getAssignments: async () => ({ date: '2026-01-01', goal_ids: [] }) },
    }),
  };
});

import GoalsPage from './+page.svelte';
import { goto } from '$app/navigation';
import { appHeaderTabs } from '$lib/stores/appHeader';
import { click, fill, find, need } from '$lib/testing/dom';
import { makeGoal } from '$lib/testing/fixtures';
import { setPage } from '$lib/testing/kitState';

async function settle(rounds = 8) {
  for (let i = 0; i < rounds; i++) await tick();
}

describe('/goals cold-load loading state (#2054)', () => {
  beforeEach(() => {
    cleanup();
    setPage('/goals');
    localStorage.clear();
    sessionStorage.clear();
    vi.clearAllMocks();
  });

  it('shows role="status" skeleton and never flashes EmptyState while initial fetch is pending', async () => {
    let resolveGoals!: (_goals: Goal[]) => void;
    apiMocks.goalsList.mockImplementation(
      () =>
        new Promise<Goal[]>((resolve) => {
          resolveGoals = resolve;
        })
    );

    const { container } = render(GoalsPage);
    await settle();

    // While fetch is in flight on a cold load: skeleton is shown, EmptyState is NOT.
    const status = container.querySelector('.goal-list [role="status"]');
    expect(status).not.toBeNull();
    expect(status?.getAttribute('aria-busy')).toBeNull();
    expect(container.querySelector('.goal-list')?.getAttribute('aria-busy')).toBe('true');
    expect(status?.querySelectorAll('.m-skeleton').length).toBeGreaterThan(0);
    expect(container.querySelector('.goal-list .empty-state')).toBeNull();

    // Once fetch resolves with existing goals, rows render without ever showing EmptyState.
    resolveGoals([makeGoal(1, 'Ship #2054')]);
    await settle();

    expect(container.querySelector('.goal-list [role="status"]')).toBeNull();
    expect(container.querySelector('.goal-list')?.getAttribute('aria-busy')).toBe('false');
    expect(container.querySelector('.goal-list .empty-state')).toBeNull();
    expect(container.querySelectorAll('.goal-list .goal-item').length).toBe(1);
  });

  it('renders EmptyState with create CTA once cold fetch resolves with zero goals', async () => {
    let resolveGoals!: (_goals: Goal[]) => void;
    apiMocks.goalsList.mockImplementation(
      () =>
        new Promise<Goal[]>((resolve) => {
          resolveGoals = resolve;
        })
    );

    const { container } = render(GoalsPage);
    await settle();

    expect(container.querySelector('.goal-list [role="status"]')).not.toBeNull();
    expect(container.querySelector('.goal-list .empty-state')).toBeNull();

    resolveGoals([]);
    await settle();

    expect(container.querySelector('.goal-list [role="status"]')).toBeNull();
    expect(container.querySelector('.goal-list .empty-state')).not.toBeNull();
  });
});

describe('/goals — tabs', () => {
  beforeEach(() => {
    cleanup();
    localStorage.clear();
    sessionStorage.clear();
    vi.clearAllMocks();
    setPage('/goals');
    apiMocks.goalsList.mockResolvedValue([makeGoal(1, 'Ship it')]);
  });

  it('publishes its tabs to the app header and clears them on unmount', async () => {
    const { unmount } = render(GoalsPage);
    await settle();
    const header = get(appHeaderTabs);
    // Analytics has lived on its own route since #1499.
    // The inbox tab is hidden while there is nothing to triage (#2089).
    expect(header?.tabs.map((tab) => tab.id)).toEqual(['editor', 'planning', 'history']);
    expect(header?.activeId).toBe('editor');
    unmount();
    expect(get(appHeaderTabs)).toBeNull();
  });

  it('switches content when a header tab is selected', async () => {
    apiMocks.goalsList.mockResolvedValue([
      makeGoal(1, 'Ship it'),
      makeGoal(2, 'Triage me', { state: 'INBOX' }),
    ]);
    render(GoalsPage);
    await settle();
    expect(get(appHeaderTabs)?.tabs.map((tab) => tab.id)).toContain('inbox');
    expect(find('.editor-tab')).not.toBeNull();

    for (const id of ['inbox', 'planning', 'history']) {
      get(appHeaderTabs)?.onSelect(id);
      await settle();
      expect(get(appHeaderTabs)?.activeId).toBe(id);
      expect(find('.editor-tab')).toBeNull();
    }
    expect(find('.history-layout')).not.toBeNull();

    get(appHeaderTabs)?.onSelect('editor');
    await settle();
    expect(find('.editor-tab')).not.toBeNull();
    expect(find('.history-layout')).toBeNull();
  });

  it('ignores a ?tab param that is not a valid tab', async () => {
    setPage('/goals?tab=analytics');
    render(GoalsPage);
    await settle();
    expect(goto).not.toHaveBeenCalledWith('/analytics', expect.anything());
    expect(get(appHeaderTabs)?.activeId).toBe('editor');
  });
});

describe('/goals — editor list', () => {
  const titles = () =>
    [...document.querySelectorAll('.grow-main')].map((el) => el.textContent ?? '');
  const expectOnly = (...expected: string[]) =>
    waitFor(() => {
      expect(titles()).toHaveLength(expected.length);
      for (const title of expected) expect(titles().some((t) => t.includes(title))).toBe(true);
    });

  beforeEach(async () => {
    cleanup();
    localStorage.clear();
    sessionStorage.clear();
    vi.clearAllMocks();
    setPage('/goals');
    apiMocks.goalsList.mockResolvedValue([
      makeGoal(1, 'Read daily'),
      makeGoal(2, 'Run marathon', { state: 'FAILED' }),
      makeGoal(3, 'Ship release', { state: 'COMPLETED', is_completed: true }),
    ]);
    render(GoalsPage);
    await waitFor(() => expect(find('.grow-main')).not.toBeNull());
  });

  it('offers every state filter', () => {
    for (const label of [
      'Todos',
      'Fijados',
      'Activos',
      'Completados',
      'Archivados',
      'Fallidos',
    ]) {
      expect(find('button.gf-chip', label), label).not.toBeNull();
    }
  });

  it('filters by state and resets with Todos', async () => {
    await click('button.gf-chip', 'Fallidos');
    expect(need('button.gf-chip', 'Fallidos').classList.contains('active')).toBe(true);
    await expectOnly('Run marathon');

    await click('button.gf-chip', 'Completados');
    await expectOnly('Ship release');

    await click('button.gf-chip', 'Todos');
    expect(need('button.gf-chip', 'Todos').classList.contains('active')).toBe(true);
    await expectOnly('Read daily', 'Run marathon', 'Ship release');
  });

  it('filters by search text', async () => {
    await fill('input[placeholder="Buscar objetivos..."]', 'marathon');
    await expectOnly('Run marathon');
  });

  it('pins a goal and lists it under Fijados', async () => {
    const row = need('.grow', 'Read daily');
    row.querySelector<HTMLButtonElement>('button[aria-label="Fijar"]')?.click();
    await waitFor(() =>
      expect(
        need('.grow', 'Read daily').querySelector('button[aria-label="Desfijar"]')
      ).not.toBeNull()
    );
    await click('button.gf-chip', 'Fijados');
    await expectOnly('Read daily');
  });

  it('opens the goal detail route on click', async () => {
    await click('.grow-main', 'Run marathon');
    expect(goto).toHaveBeenCalledWith('/goals/2');
  });

  it('shows row actions', () => {
    const row = need('.grow', 'Read daily');
    expect(row.querySelector('.grow-actions button[aria-label="Eliminar objetivo"]')).not.toBeNull();
  });

  it('opens the new-goal panel with its sections and cancels it', async () => {
    await click('button', 'Nuevo Objetivo');
    expect(need('.new-goal-heading').textContent).toBe('Nuevo Objetivo');
    for (const column of [/B[áa]sico/, /Apariencia/, /Avanzado/]) {
      expect(find('.ng-col-title', column), String(column)).not.toBeNull();
    }
    for (const frequency of ['Diario', 'Semanal', 'Mensual', 'Anual']) {
      expect(find('.new-goal-panel .ng-freq-btn', frequency), frequency).not.toBeNull();
    }
    expect(find('#new-goal-title')).not.toBeNull();

    await click('.new-goal-footer .btn-ghost', 'Cancelar');
    await waitFor(() => expect(find('.new-goal-backdrop')).toBeNull());
  });
});
