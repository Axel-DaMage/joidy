import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import { readable } from 'svelte/store';

const mockListShares = vi.fn();
const mockCreateShare = vi.fn();
const mockUpdateShare = vi.fn();
const mockDeleteShare = vi.fn();
const mockShowNotification = vi.fn();

vi.mock('svelte-i18n', () => ({
  t: readable((key: string) => key),
}));

vi.mock('$lib/api', () => ({
  api: {
    notes: {
      listShares: (...args: unknown[]) => mockListShares(...args),
      createShare: (...args: unknown[]) => mockCreateShare(...args),
      updateShare: (...args: unknown[]) => mockUpdateShare(...args),
      deleteShare: (...args: unknown[]) => mockDeleteShare(...args),
    },
  },
}));

vi.mock('$lib/stores/gamification', () => ({
  showNotification: (...args: unknown[]) => mockShowNotification(...args),
}));

// NOTE: $lib/actions/focusTrap is intentionally NOT mocked — this suite
// verifies the real focus-trap contract (initial focus, Tab cycling, Escape,
// focus restore) that issue #2286 requires.

import NoteShareModal from './NoteShareModal.svelte';

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function makeTrigger(): HTMLButtonElement {
  const trigger = document.createElement('button');
  trigger.textContent = 'open share';
  document.body.appendChild(trigger);
  trigger.focus();
  return trigger;
}

async function renderOpen(onClose = vi.fn()) {
  const utils = render(NoteShareModal, {
    open: true,
    noteId: 1,
    noteTitle: 'Test note',
    onClose,
  });
  await tick();
  await waitFor(() => {
    expect(utils.container.querySelector('[role="dialog"]')).not.toBeNull();
  });
  return utils;
}

describe('NoteShareModal (#2286)', () => {
  beforeEach(() => {
    cleanup();
    document.body.innerHTML = '';
    vi.clearAllMocks();
    mockListShares.mockResolvedValue({ shares: [] });
  });

  it('renders via ModalDialog and moves initial focus inside the dialog', async () => {
    makeTrigger();
    const { container } = await renderOpen();

    const dialog = container.querySelector('[role="dialog"]') as HTMLElement;
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it('cycles Tab/Shift+Tab between first and last focusable elements', async () => {
    makeTrigger();
    const { container } = await renderOpen();

    const dialog = container.querySelector('[role="dialog"]') as HTMLElement;
    const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE));
    expect(focusable.length).toBeGreaterThan(1);
    const first = focusable[0];
    const last = focusable[focusable.length - 1];

    last.focus();
    await fireEvent.keyDown(last, { key: 'Tab' });
    expect(document.activeElement).toBe(first);

    first.focus();
    await fireEvent.keyDown(first, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(last);
  });

  it('calls onClose on Escape', async () => {
    makeTrigger();
    const onClose = vi.fn();
    await renderOpen(onClose);

    await fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('restores focus to the trigger when the modal closes', async () => {
    const trigger = makeTrigger();
    const { container, rerender } = await renderOpen();

    const dialog = container.querySelector('[role="dialog"]') as HTMLElement;
    expect(dialog.contains(document.activeElement)).toBe(true);

    await rerender({ open: false, noteId: 1, noteTitle: 'Test note', onClose: vi.fn() });
    await tick();

    expect(container.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });
});
