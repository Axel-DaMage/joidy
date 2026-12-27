import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';

vi.mock('$lib/utils/motion', () => ({
  backdropIn: () => ({ duration: 0 }),
  dialogIn: () => ({ duration: 0 }),
}));

vi.mock('./GoalEditorContent.svelte', () => ({ default: () => null }));
vi.mock('./GoalPropertiesPanel.svelte', () => ({ default: () => null }));
vi.mock('./NoteRecoveryBanner.svelte', () => ({ default: () => null }));

import GoalEditor from './GoalEditor.svelte';
import { goalEditor } from '$lib/stores/goalEditor.svelte';
import type { Goal } from '$lib/api';

function makeGoal(): Goal {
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
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-01T10:00:00Z',
    tags: [],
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
