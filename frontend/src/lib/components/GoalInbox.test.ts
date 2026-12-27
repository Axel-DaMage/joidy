import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';

const deleteGoalMock = vi.fn();

vi.mock('$lib/utils/motion', () => ({
  backdropIn: () => ({ duration: 0 }),
  dialogIn: () => ({ duration: 0 }),
}));

vi.mock('$lib/api', () => ({
  api: {
    goals: {
      delete: (...args: unknown[]) => deleteGoalMock(...args),
      update: vi.fn(),
    },
  },
}));

import GoalInbox from './GoalInbox.svelte';
import type { Goal } from '$lib/api';

function makeInboxGoal(id: number, title: string): Goal {
  return {
    id,
    title,
    description: '',
    temporality: 'ONE_OFF',
    priority: 3,
    state: 'INBOX',
    context: 'ANY',
    is_completed: false,
    is_pinned: false,
    is_archived: false,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-01T10:00:00Z',
    tags: [],
  } as unknown as Goal;
}

describe('GoalInbox — ConfirmDialog for goal discard (#2056)', () => {
  beforeEach(() => {
    cleanup();
    deleteGoalMock.mockReset();
    deleteGoalMock.mockResolvedValue(undefined);
  });

  it('opens a modal ConfirmDialog on discard and cancels without deleting on Escape', async () => {
    const goals = [makeInboxGoal(1, 'Idea sin clasificar')];
    const { container } = render(GoalInbox, { goals });

    const discardBtn = container.querySelector('.discard-btn') as HTMLButtonElement;
    expect(discardBtn).not.toBeNull();
    discardBtn.focus();

    fireEvent.click(discardBtn);
    await tick();

    const dialog = container.querySelector('[role="dialog"][aria-modal="true"]') as HTMLElement;
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain('Idea sin clasificar');
    expect(deleteGoalMock).not.toHaveBeenCalled();

    // Pressing Escape dismisses the dialog without deleting and restores focus.
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(container.querySelector('[role="dialog"]')).toBeNull();
    });
    expect(deleteGoalMock).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(discardBtn);
  });

  it('deletes the goal only after confirming in ConfirmDialog and moves focus to the next remaining item', async () => {
    const goals = [makeInboxGoal(2, 'Descartar esto'), makeInboxGoal(3, 'Siguiente idea')];
    const { container } = render(GoalInbox, { goals });

    const firstDiscardBtn = container.querySelector('.discard-btn') as HTMLButtonElement;
    firstDiscardBtn.focus();
    fireEvent.click(firstDiscardBtn);
    await tick();

    const confirmBtn = container.querySelector('[role="dialog"] button.btn.danger') as HTMLButtonElement;
    expect(confirmBtn).not.toBeNull();
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(deleteGoalMock).toHaveBeenCalledWith(2);
      expect(container.querySelector('[role="dialog"]')).toBeNull();
      const nextTitle = container.querySelector('.inbox-card-title') as HTMLButtonElement;
      expect(nextTitle?.textContent).toBe('Siguiente idea');
      expect(document.activeElement).toBe(nextTitle);
    });
  });

  it('moves focus to the inbox container after discarding the last remaining goal', async () => {
    const goals = [makeInboxGoal(4, 'Última idea')];
    const { container } = render(GoalInbox, { goals });

    fireEvent.click(container.querySelector('.discard-btn')!);
    await tick();

    fireEvent.click(container.querySelector('[role="dialog"] button.btn.danger')!);

    await waitFor(() => {
      expect(deleteGoalMock).toHaveBeenCalledWith(4);
      expect(document.activeElement).toBe(container.querySelector('.inbox-section'));
    });
  });
});
