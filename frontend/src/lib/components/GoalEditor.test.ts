import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';

vi.mock('$lib/utils/motion', () => ({
  backdropIn: () => ({ duration: 0 }),
  dialogIn: () => ({ duration: 0 }),
}));

vi.mock('./GoalEditorContent.svelte', () => ({ default: () => null }));

// The pomodoro action delegates to the canonical focus launcher — mocked so
// the test never spins up the real pomodoro timer / zen-mode side effects.
const { startFocusModeMock, apiMock } = vi.hoisted(() => ({
  startFocusModeMock: vi.fn(),
  apiMock: { goals: { update: vi.fn() } },
}));
vi.mock('$lib/stores/focusMode', async () => {
  const { writable } = await import('svelte/store');
  return {
    startFocusMode: startFocusModeMock,
    isActive: writable(false),
  };
});
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import GoalEditor from './GoalEditor.svelte';
import { goalEditor } from '$lib/stores/goalEditor.svelte';
import type { Goal } from '$lib/api';

function makeGoal(patch: Partial<Goal> = {}): Goal {
  return {
    id: 42,
    title: 'Objetivo de prueba',
    description: '',
    temporality: 'WEEKLY',
    priority: 2,
    status: 'ACTIVE',
    context: 'ANY',
    is_completed: false,
    is_pinned: false,
    is_archived: false,
    note_id: null,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-01T10:00:00Z',
    tags: [],
    ...patch,
  } as unknown as Goal;
}

describe('GoalEditor — ConfirmDialog for goal delete (#2056)', () => {
  beforeEach(() => {
    cleanup();
    goalEditor.deleteConfirm = false;
    goalEditor.zenMode = false;
  });

  it('opens ConfirmDialog on delete click, Escape closes only the dialog without calling onCancel, and confirm calls onDelete', async () => {
    const onDelete = vi.fn();
    const onCancel = vi.fn();
    const { container } = render(GoalEditor, {
      goal: makeGoal(),
      content: 'body',
      onDelete,
      onCancel,
    });

    const deleteBtn = container.querySelector('.delete-btn') as HTMLButtonElement;
    expect(deleteBtn).not.toBeNull();
    deleteBtn.focus();

    fireEvent.click(deleteBtn);
    await tick();

    const dialog = container.querySelector('[role="dialog"][aria-modal="true"]') as HTMLElement;
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain('Objetivo de prueba');
    expect(onDelete).not.toHaveBeenCalled();

    // Escape closes ConfirmDialog without firing GoalEditor's onCancel.
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(container.querySelector('[role="dialog"]')).toBeNull();
    });
    expect(onCancel).not.toHaveBeenCalled();
    expect(onDelete).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(deleteBtn);

    // Reopen and confirm deletion.
    fireEvent.click(deleteBtn);
    await tick();
    const confirmBtn = container.querySelector('[role="dialog"] button.btn.danger') as HTMLButtonElement;
    expect(confirmBtn).not.toBeNull();
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(onDelete).toHaveBeenCalledTimes(1);
      expect(container.querySelector('[role="dialog"]')).toBeNull();
    });
  });
});

describe('GoalEditor — pomodoro toolbar action (#2522)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    goalEditor.deleteConfirm = false;
    goalEditor.zenMode = false;
    goalEditor.goal = null;
    goalEditor.title = '';
    // Persist-and-echo for the link-note flow (mirrors api.goals.update).
    apiMock.goals.update.mockImplementation(
      async (id: number, patch: Partial<Goal>) => ({ ...makeGoal({ id }), ...patch })
    );
  });

  async function openPomodoro(container: HTMLElement) {
    const btn = container.querySelector(
      '.toolbar-btn[aria-label="Pomodoro"]'
    ) as HTMLButtonElement;
    expect(btn).not.toBeNull();
    fireEvent.click(btn);
    await tick();
    return container.querySelector('.pomodoro-pop') as HTMLElement;
  }

  it('opens a duration picker with presets and a custom input', async () => {
    const { container } = render(GoalEditor, { goal: makeGoal(), content: 'body' });

    // Single-column surface: no properties pane, no mobile tab switcher.
    expect(container.querySelector('.pane-tabs')).toBeNull();
    expect(container.querySelector('.pane-properties')).toBeNull();
    expect(container.querySelector('.editor-body')).not.toBeNull();

    const pop = await openPomodoro(container);
    expect(pop).not.toBeNull();

    const chips = pop.querySelectorAll('.pomodoro-chip');
    expect([...chips].map((c) => c.textContent?.trim())).toEqual(['15', '25', '45', '60']);
    expect(pop.querySelector('.pomodoro-custom')).not.toBeNull();
    expect(pop.querySelector('.pomodoro-start')).not.toBeNull();
  });

  it('starts a focus session linked to the goal note with the chosen duration', async () => {
    const { container } = render(GoalEditor, {
      goal: makeGoal({ note_id: 7 }),
      content: 'body',
    });

    const pop = await openPomodoro(container);
    // Linked-note hint replaces the create-note offer.
    expect(pop.querySelector('.pomodoro-note-hint')).not.toBeNull();
    expect(pop.querySelector('.pomodoro-link')).toBeNull();

    const chip45 = [...pop.querySelectorAll('.pomodoro-chip')].find(
      (c) => c.textContent?.trim() === '45'
    ) as HTMLButtonElement;
    fireEvent.click(chip45);
    await tick();

    fireEvent.click(pop.querySelector('.pomodoro-start') as HTMLButtonElement);
    await tick();

    expect(startFocusModeMock).toHaveBeenCalledWith('7', 45);
    expect(container.querySelector('.pomodoro-pop')).toBeNull();
  });

  it('starts a generic session when the goal has no linked note', async () => {
    const { container } = render(GoalEditor, { goal: makeGoal(), content: 'body' });

    const pop = await openPomodoro(container);
    expect(pop.querySelector('.pomodoro-note-hint')).toBeNull();

    fireEvent.click(pop.querySelector('.pomodoro-start') as HTMLButtonElement);
    await tick();

    // Default duration = the user's configured work length (store default 25).
    expect(startFocusModeMock).toHaveBeenCalledWith(undefined, 25);
  });

  it('offers create-and-link note when the goal has none', async () => {
    const created = { id: 99, title: 'Objetivo de prueba' };
    const onCreateNote = vi.fn().mockResolvedValue(created);
    const onGoalUpdate = vi.fn();
    const goal = makeGoal();
    const { container } = render(GoalEditor, {
      goal,
      content: 'body',
      onCreateNote,
      onGoalUpdate,
    });
    goalEditor.title = goal.title;

    const pop = await openPomodoro(container);
    const linkBtn = pop.querySelector('.pomodoro-link') as HTMLButtonElement;
    expect(linkBtn).not.toBeNull();

    fireEvent.click(linkBtn);
    await waitFor(() => expect(onCreateNote).toHaveBeenCalledWith('Objetivo de prueba'));
    await waitFor(() =>
      expect(onGoalUpdate).toHaveBeenCalledWith(
        expect.objectContaining({ goal: expect.objectContaining({ note_id: 99 }) })
      )
    );

    // The start call now targets the freshly linked note.
    fireEvent.click(pop.querySelector('.pomodoro-start') as HTMLButtonElement);
    await tick();
    expect(startFocusModeMock).toHaveBeenCalledWith('99', 25);
  });
});
