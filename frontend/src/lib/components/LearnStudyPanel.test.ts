import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import type { LearnConceptDetail } from '$lib/api';

const { apiMock, openExternalMock, copyToClipboardMock } = vi.hoisted(() => ({
  apiMock: {
    vault: {
      readFile: vi.fn(async () => '# Arrays\n\n- [ ] Read intro\n'),
    },
    config: {
      get: vi.fn(),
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
  openExternalMock: vi.fn(async (_url: string, _features?: string) => {}),
  copyToClipboardMock: vi.fn(async () => true),
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});
vi.mock('$lib/utils/openExternal', () => ({ openExternal: openExternalMock }));
vi.mock('$lib/utils/clipboard', () => ({ copyToClipboard: copyToClipboardMock }));

import LearnStudyPanel from './LearnStudyPanel.svelte';
import { isActive as focusActive, sessionMode, stopFocusMode } from '$lib/stores/focusMode';
import { stopTimer, workMins } from '$lib/stores/pomodoro';
import { find, need } from '$lib/testing/dom';
import { get } from 'svelte/store';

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
    // clearAllMocks keeps implementations — pin the default vault config so
    // per-test overrides can't leak across renders.
    apiMock.config.get.mockResolvedValue({ vault_path: '/home/u/Brain' });
    workMins.set(25);
  });

  afterEach(() => {
    // Release any concept-linked session the panel minted so state can't
    // leak into the next test — presentation mode included (#2757).
    stopFocusMode({ stopTimer: true });
    stopTimer();
    focusActive.set(false);
    sessionMode.set('immersive');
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

  it('start focus rides a widget session and auto-opens the managed note (#2757)', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button', /Iniciar sesión de enfoque/));

    await waitFor(() => expect(get(focusActive)).toBe(true));
    // The study session presents as the floating card, not the takeover.
    expect(get(sessionMode)).toBe('widget');
    // The note expands on its own — the checklist lives inside it.
    await waitFor(() =>
      expect(apiMock.vault.readFile).toHaveBeenCalledWith(
        'Aprendizaje/dsa/arrays.md'
      )
    );
    await waitFor(() => expect(find('.note-render')).not.toBeNull());
  });

  it('the timer row exposes a single start affordance (#2757)', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    // Before start: the primary CTA only — no duplicate ghost play button.
    expect(document.querySelectorAll('.timer-row button')).toHaveLength(1);

    await fireEvent.click(need('button', /Iniciar sesión de enfoque/));
    await waitFor(() => expect(get(focusActive)).toBe(true));

    // While the session is live: the pause/resume ghost stays, the CTA goes.
    expect(find('button', /Iniciar sesión de enfoque/)).toBeNull();
    expect(need('button.timer-btn')).not.toBeNull();
    // …and mid-session duration edits are locked out.
    expect(
      [...document.querySelectorAll<HTMLButtonElement>('.dur-chip')].every(
        (b) => b.disabled
      )
    ).toBe(true);
  });

  it('the duration presets write the shared workMins pref (#2757)', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button.dur-chip', '45'));

    expect(get(workMins)).toBe(45);
    expect(need('button.dur-chip.selected').textContent?.trim()).toBe('45');
  });

  it('open-note deep-links into Obsidian with the vault basename (#2757)', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button[aria-label="Abrir nota"]'));

    await waitFor(() =>
      expect(openExternalMock).toHaveBeenCalledWith(
        'obsidian://open?vault=Brain&file=Aprendizaje%2Fdsa%2Farrays.md',
        ''
      )
    );
    expect(copyToClipboardMock).not.toHaveBeenCalled();
  });

  it('open-note falls back to copying the path without a vault (#2757)', async () => {
    apiMock.config.get.mockResolvedValue({ vault_path: '' });
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button[aria-label="Abrir nota"]'));

    await waitFor(() =>
      expect(copyToClipboardMock).toHaveBeenCalledWith(
        'Aprendizaje/dsa/arrays.md'
      )
    );
    expect(openExternalMock).not.toHaveBeenCalled();
  });

  it('the checklist head offers the same direct note access (#2757)', async () => {
    render(LearnStudyPanel, { detail: makeDetail() });

    await fireEvent.click(need('button[aria-label="Abrir la lista en la nota"]'));

    await waitFor(() => expect(openExternalMock).toHaveBeenCalledOnce());
    expect(openExternalMock.mock.calls[0][0]).toMatch(/^obsidian:\/\/open\?/);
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
