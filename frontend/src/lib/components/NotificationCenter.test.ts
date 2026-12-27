import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { Writable } from 'svelte/store';
import type { NotificationHistoryEntry } from '$lib/stores/notifications';

const { markReadMock, markAllReadMock, clearHistoryMock } = vi.hoisted(() => ({
  markReadMock: vi.fn(),
  markAllReadMock: vi.fn(),
  clearHistoryMock: vi.fn(),
}));

vi.mock('$lib/utils/motion', () => ({
  backdropIn: () => ({ duration: 0 }),
  dialogIn: () => ({ duration: 0 }),
}));

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));

vi.mock('$lib/stores/notifications', async () => {
  const { writable } = await import('svelte/store');
  return {
    notificationHistory: writable<NotificationHistoryEntry[]>([]),
    unreadNotificationCount: writable(0),
    markNotificationRead: markReadMock,
    markAllNotificationsRead: markAllReadMock,
    clearNotificationHistory: clearHistoryMock,
  };
});

import { notificationHistory, unreadNotificationCount } from '$lib/stores/notifications';
import NotificationCenter from './NotificationCenter.svelte';

describe('NotificationCenter clear history confirmation (#2053)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    (notificationHistory as Writable<NotificationHistoryEntry[]>).set([
      {
        id: 'n1',
        message: 'Nota sincronizada',
        type: 'success',
        createdAt: Date.now(),
        read: false,
      },
      {
        id: 'n2',
        message: '+10 XP',
        type: 'level',
        createdAt: Date.now(),
        read: true,
      },
    ]);
    (unreadNotificationCount as unknown as Writable<number>).set(1);
  });

  it('gates clearing notification history behind ConfirmDialog with count and respects Cancel', async () => {
    const { getByRole, getByText, queryByText } = render(NotificationCenter);

    await fireEvent.click(getByRole('button', { name: /Notificaciones/ }));
    await tick();

    await fireEvent.click(getByRole('button', { name: 'Borrar historial' }));
    await tick();

    expect(clearHistoryMock).not.toHaveBeenCalled();
    expect(getByText('¿Borrar historial de notificaciones?')).toBeTruthy();
    expect(
      getByText(
        'Se eliminarán permanentemente todas las notificaciones de tu historial (2). Esta acción no se puede deshacer.'
      )
    ).toBeTruthy();

    await fireEvent.click(getByRole('button', { name: 'Cancelar' }));

    expect(clearHistoryMock).not.toHaveBeenCalled();
    await waitFor(() => expect(queryByText('¿Borrar historial de notificaciones?')).toBeNull());
  });

  it('keeps the notification popover open when Escape closes the confirmation dialog', async () => {
    const { getByRole, getByText, queryByText } = render(NotificationCenter);

    await fireEvent.click(getByRole('button', { name: /Notificaciones/ }));
    await tick();

    await fireEvent.click(getByRole('button', { name: 'Borrar historial' }));
    await tick();
    expect(getByText('¿Borrar historial de notificaciones?')).toBeTruthy();

    await fireEvent.keyDown(window, { key: 'Escape' });

    await waitFor(() => expect(queryByText('¿Borrar historial de notificaciones?')).toBeNull());
    expect(getByRole('dialog', { name: 'Notificaciones' })).toBeTruthy();
  });

  it('portals ConfirmDialog to document.body so ancestor stacking contexts cannot obscure it', async () => {
    const { container, getByRole } = render(NotificationCenter);

    await fireEvent.click(getByRole('button', { name: /Notificaciones/ }));
    await tick();

    await fireEvent.click(getByRole('button', { name: 'Borrar historial' }));
    await tick();

    const confirmOverlay = document.body.querySelector('.modal-overlay');
    expect(confirmOverlay).toBeTruthy();
    expect(confirmOverlay?.parentElement).toBe(document.body);
    expect(container.contains(confirmOverlay)).toBe(false);
    expect(confirmOverlay?.contains(document.activeElement)).toBe(true);
  });

  it('clears notification history only after confirming in ConfirmDialog', async () => {
    const { getByRole, getAllByRole } = render(NotificationCenter);

    await fireEvent.click(getByRole('button', { name: /Notificaciones/ }));
    await tick();

    await fireEvent.click(getByRole('button', { name: 'Borrar historial' }));
    await tick();

    const confirmButtons = getAllByRole('button', { name: 'Borrar historial' });
    await fireEvent.click(confirmButtons[confirmButtons.length - 1]);
    await tick();

    expect(clearHistoryMock).toHaveBeenCalledTimes(1);
  });
});
