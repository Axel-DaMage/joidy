import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import type { LearnConceptDetail } from '$lib/api';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    vault: {
      readFile: vi.fn(async () => '# Arrays\n\n- [ ] Read intro\n'),
    },
    focus: {
      startSession: vi.fn(async () => ({ id: 1 })),
      sendEvent: vi.fn(async () => ({})),
      finishSession: vi.fn(async () => ({})),
    },
    gamification: {
      ping: vi.fn(async () => ({
        xp_awarded: 0,
        total_xp: 0,
        current_streak: 0,
        plant_stage: 0,
        plant_stage_name: 'Seed',
        plant_stage_changed: false,
        streak_changed: false,
        milestone_reached: null,
        message: '',
      })),
    },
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

import LearnStudyPanel from './LearnStudyPanel.svelte';
import { stopFocusMode } from '$lib/stores/focusMode';
import { stopTimer } from '$lib/stores/pomodoro';
import { find, need } from '$lib/testing/dom';

function makeDetail(overrides: Partial<LearnConceptDetail> = {}): LearnConceptDetail {
  return {
    id: 42,
    slug: 'arrays',
    title: 'Arrays',
    summary: 'Contiguous memory.',
    state: 'available',
    progress_pct: 33,
    done_items: [0],
    total_items: 3,
    is_custom: false,
    path_id: 1,
    sort_order: 0,
    study_items: ['Read intro', 'Do exercises', 'Summarize'],
    prerequisite_ids: [7],
    note_path: 'Aprendizaje/dsa/arrays.md',
    mastered_at: null,
    reset_count: 0,
    ...overrides,
  };
}

describe('LearnStudyPanel', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  afterEach(() => {
    // Release any concept-linked session the panel minted so state can't
    // leak into the next test.
    stopFocusMode({ stopTimer: true });
    stopTimer();
  });

  it('an available concept shows the checklist, timer CTA and master action', async () => {
    const onToggleItem = vi.fn();
    render(LearnStudyPanel, { detail: makeDetail(), onToggleItem });

    expect(need('h4.panel-title').textContent).toBe('Arrays');
    const boxes = document.querySelectorAll<HTMLInputElement>(
      '.detail-items input[type="checkbox"]'
    );
    expect(boxes).toHaveLength(3);
    expect(boxes[0].checked).toBe(true);
    expect(boxes[1].checked).toBe(false);

    await fireEvent.click(boxes[1]);
    expect(onToggleItem).toHaveBeenCalledWith(1, true);

    expect(find('button', /Marcar como dominado/)).not.toBeNull();
    expect(find('button', /Iniciar sesión de enfoque/)).not.toBeNull();
  });

  it('a locked concept renders read-only with the unlock hint', () => {
    const onToggleItem = vi.fn();
    render(LearnStudyPanel, { detail: makeDetail({ state: 'locked' }), onToggleItem });

    const boxes = document.querySelectorAll<HTMLInputElement>(
      '.detail-items input[type="checkbox"]'
    );
    expect([...boxes].every((b) => b.disabled)).toBe(true);
    expect(find('button', /Marcar como dominado/)).toBeNull();
    expect(find('button', /Iniciar sesión de enfoque/)).toBeNull();
    expect(find('span', /Domina primero los prerrequisitos/)).not.toBeNull();
  });

  it('a mastered concept swaps master for reset and delete progress', async () => {
    const onReset = vi.fn();
    const onDeleteProgress = vi.fn();
    render(LearnStudyPanel, {
      detail: makeDetail({ state: 'mastered', mastered_at: '2026-01-02T00:00:00' }),
      onReset,
      onDeleteProgress,
    });

    expect(find('button', /Marcar como dominado/)).toBeNull();
    await fireEvent.click(need('button', /Reiniciar progreso/));
    expect(onReset).toHaveBeenCalledOnce();

    // Delete is destructive enough to gate behind the confirm dialog.
    await fireEvent.click(need('.detail-actions button', /Eliminar progreso/));
    await waitFor(() => expect(find('.modal-overlay')).not.toBeNull());
    await fireEvent.click(need('.modal-footer button', /Eliminar progreso/));
    await waitFor(() => expect(onDeleteProgress).toHaveBeenCalledOnce());
  });

  it('the note section streams the managed vault file and renders markdown', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button.note-toggle'));
    await waitFor(() =>
      expect(apiMock.vault.readFile).toHaveBeenCalledWith(
        'Aprendizaje/dsa/arrays.md'
      )
    );
    await waitFor(() => expect(find('.note-render')).not.toBeNull());
    expect(find('.note-render')!.innerHTML).toContain('Arrays');
  });

  it('shows the missing-note hint instead of a broken toggle', () => {
    render(LearnStudyPanel, { detail: makeDetail({ note_path: null }) });
    const toggle = need<HTMLButtonElement>('button.note-toggle');
    expect(toggle.disabled).toBe(true);
    expect(find('p', /la nota gestionada/i)).not.toBeNull();
  });

  it('start focus mints a session linked to this concept', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button', /Iniciar sesión de enfoque/));
    await waitFor(() =>
      expect(apiMock.focus.startSession).toHaveBeenCalledWith(
        expect.objectContaining({ concept_id: 42 })
      )
    );
    await waitFor(() =>
      expect(find('span', /vinculada a este concepto/)).not.toBeNull()
    );
  });

  it('a re-master award surfaces the XP line', () => {
    render(LearnStudyPanel, {
      detail: makeDetail({
        state: 'mastered',
        gamification: {
          xp_awarded: 40,
          total_xp: 100,
          current_streak: 1,
          plant_stage: 1,
          plant_stage_name: 'Sprout',
          plant_stage_changed: false,
          streak_changed: false,
          milestone_reached: null,
          message: 'concept mastered',
        },
      }),
    });
    expect(find('p.award', /\+40 XP/)).not.toBeNull();
  });

  it('empty checklists render the no-items hint', () => {
    render(LearnStudyPanel, {
      detail: makeDetail({ study_items: [], done_items: [], total_items: 0 }),
    });
    expect(find('p', /Aún no hay ítems de estudio/)).not.toBeNull();
  });
});
