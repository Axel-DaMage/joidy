import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    goals: { get: vi.fn(), getContent: vi.fn(), saveContent: vi.fn() },
    tags: { list: vi.fn() },
    notes: { list: vi.fn() },
  },
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import GoalDetailPage from './+page.svelte';
import { goto } from '$app/navigation';
import { goalEditor } from '$lib/stores/goalEditor.svelte';
import { click, fill, find, need } from '$lib/testing/dom';
import { makeGoal } from '$lib/testing/fixtures';
import { completeNavigation } from '$lib/testing/kitNavigation';
import { setPage } from '$lib/testing/kitState';

const EDITOR_TIMEOUT = { timeout: 10_000 };
const titleValue = () => need<HTMLInputElement>('.title-input').value;

async function openGoal(id = '7') {
  setPage(`/goals/${id}`, { id });
  render(GoalDetailPage);
  await waitFor(() => need('.editor-shell .title-input'), EDITOR_TIMEOUT);
}

beforeEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
  localStorage.clear();
  goalEditor.zenMode = false;
  goalEditor.saved = false;
  goalEditor.hasUnsavedChanges = false;

  apiMock.goals.get.mockImplementation(async (id: number) => makeGoal(id, `Goal ${id}`));
  apiMock.goals.getContent.mockResolvedValue({ content: 'Some body text' });
  apiMock.goals.saveContent.mockResolvedValue({});
  apiMock.tags.list.mockResolvedValue([]);
  apiMock.notes.list.mockResolvedValue([]);
});

describe('/goals/[id] — loading', () => {
  // Kit 3 never delivers the initial load to afterNavigate; a direct URL load
  // used to hang on the spinner.
  it('loads the goal from a direct URL', async () => {
    await openGoal();
    expect(titleValue()).toBe('Goal 7');
    expect(find('.goal-detail-page > .loading')).toBeNull();
  });

  it('loads another goal on client-side navigation', async () => {
    await openGoal();
    completeNavigation('/goals/8', { id: '8' });
    await waitFor(() => expect(titleValue()).toBe('Goal 8'));
  });

  it('reports an invalid id instead of loading forever', async () => {
    setPage('/goals/nope', { id: 'nope' });
    render(GoalDetailPage);
    await waitFor(() => expect(find('.goal-detail-page .error')).not.toBeNull());
    expect(apiMock.goals.get).not.toHaveBeenCalled();
  });

  it('returns to the list on close', async () => {
    await openGoal();
    await click('.toolbar-btn[aria-label="Cerrar"]');
    expect(goto).toHaveBeenCalledWith('/goals');
  });
});

describe('/goals/[id] — editor', () => {
  it('renders the editing chrome without the removed save button and preview pane', async () => {
    await openGoal();
    expect(find('.toolbar-btn', 'Ajustes')).not.toBeNull();
    expect(find('.toolbar-btn[aria-label="Modo Zen"]')).not.toBeNull();
    expect(find('.toolbar .stat')).not.toBeNull();
    expect(find('.toolbar-btn.save-btn')).toBeNull();
    expect(find('#goal-pane-preview')).toBeNull();
    expect(find('.toolbar-btn.preview-toggle')).toBeNull();
  });

  it('has no properties pane — single editor column with the pomodoro action (#2522)', async () => {
    await openGoal();
    expect(find('.pane-tabs')).toBeNull();
    expect(find('.pane-properties')).toBeNull();
    expect(find('#goal-pane-properties')).toBeNull();
    expect(find('.editor-body')).not.toBeNull();
    expect(find('.toolbar-btn[aria-label="Pomodoro"]')).not.toBeNull();
  });

  it('autosaves a title edit after the debounce', async () => {
    await openGoal();
    vi.useFakeTimers();
    await fill('.title-input', 'Renamed goal');
    expect(find('.unsaved-indicator')).not.toBeNull();
    expect(apiMock.goals.saveContent).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(2000);
    await tick();
    expect(apiMock.goals.saveContent).toHaveBeenCalledWith(
      7,
      expect.objectContaining({ title: 'Renamed goal', content: 'Some body text' })
    );
    expect(find('.save-state.saved')).not.toBeNull();
  });

  it('enters zen mode and leaves it with Escape', async () => {
    await openGoal();
    await click('.toolbar-btn[aria-label="Modo Zen"]');
    expect(need('.editor-shell').classList.contains('zen-mode')).toBe(true);
    await fireEvent.keyDown(window, { key: 'Escape' });
    expect(need('.editor-shell').classList.contains('zen-mode')).toBe(false);
  });
});

describe('/goals/[id] — settings modal', () => {
  beforeEach(async () => {
    await openGoal();
    await click('.toolbar-btn', 'Ajustes');
    await waitFor(() => need('.goal-settings-backdrop'));
  });

  it('shows every section and control', () => {
    expect(need('.goal-settings-heading').textContent).toContain('Editar objetivo');
    for (const section of ['Básico', 'Apariencia', 'Avanzado']) {
      expect(find('.ng-section-heading', section), section).not.toBeNull();
    }
    for (const frequency of ['Diario', 'Semanal', 'Mensual', 'Anual']) {
      expect(find('.ng-freq-btn', frequency), frequency).not.toBeNull();
    }
    expect(find('.icon-type-btn', 'Emoji')).not.toBeNull();
    expect(find('.icon-type-btn', 'Icono')).not.toBeNull();
    expect(find('#edit-goal-measurement')).not.toBeNull();
  });

  // #2522 — every field the removed properties pane edited must be reachable
  // from the settings modal.
  it('covers every former properties-pane field', () => {
    for (const selector of [
      '#edit-goal-measurement',
      '#edit-goal-target',
      '#edit-goal-max-days',
      '#edit-goal-priority',
      '#edit-goal-note',
      '#edit-goal-tag',
    ]) {
      expect(find(selector), selector).not.toBeNull();
    }
  });

  it.each([
    ['Cancelar', '.goal-settings-footer .btn-ghost'],
    ['the X button', '.goal-settings-header button[aria-label="Cerrar"]'],
  ])('closes with %s', async (_name, selector) => {
    await click(selector);
    await waitFor(() => expect(find('.goal-settings-backdrop')).toBeNull());
  });
});
