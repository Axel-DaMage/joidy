import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { Writable } from 'svelte/store';
import type { ChatMessage } from '$lib/stores/chat';

const { clearChatMock, loadHistoryMock, sendMessageMock, retryLastMock } = vi.hoisted(() => ({
  clearChatMock: vi.fn(),
  loadHistoryMock: vi.fn(),
  sendMessageMock: vi.fn(),
  retryLastMock: vi.fn(),
}));

vi.mock('$lib/utils/motion', () => ({
  backdropIn: () => ({ duration: 0 }),
  dialogIn: () => ({ duration: 0 }),
}));

vi.mock('$lib/stores/chat', async () => {
  const { writable } = await import('svelte/store');
  return {
    messages: writable<ChatMessage[]>([]),
    isLoading: writable(false),
    isStreaming: writable(false),
    suggestions: writable<string[]>([]),
    chatError: writable<string | null>(null),
    clearChat: clearChatMock,
    loadHistory: loadHistoryMock,
    sendMessage: sendMessageMock,
    retryLast: retryLastMock,
  };
});

import {
  messages,
  isLoading,
  isStreaming,
  suggestions,
  chatError,
} from '$lib/stores/chat';
import ChatInterface from './ChatInterface.svelte';

describe('ChatInterface clear conversation confirmation (#2053)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    (messages as Writable<ChatMessage[]>).set([
      { role: 'user', content: 'Hola', timestamp: 1 },
      { role: 'assistant', content: 'Hola, ¿en qué te ayudo?', timestamp: 2 },
    ]);
    (isLoading as Writable<boolean>).set(false);
    (isStreaming as Writable<boolean>).set(false);
    (suggestions as Writable<string[]>).set([]);
    (chatError as Writable<string | null>).set(null);
  });

  it('gates clearing the conversation behind ConfirmDialog and respects Cancel', async () => {
    const { getByRole, getByText, queryByRole } = render(ChatInterface);

    await fireEvent.click(getByRole('button', { name: 'Limpiar conversación' }));
    await tick();

    expect(clearChatMock).not.toHaveBeenCalled();
    expect(getByRole('dialog')).toBeTruthy();
    expect(getByText('¿Limpiar conversación?')).toBeTruthy();
    expect(
      getByText(
        'Se eliminarán permanentemente todos los mensajes de esta conversación. Esta acción no se puede deshacer.'
      )
    ).toBeTruthy();

    await fireEvent.click(getByRole('button', { name: 'Cancelar' }));

    expect(clearChatMock).not.toHaveBeenCalled();
    await waitFor(() => expect(queryByRole('dialog')).toBeNull());
  });

  it('clears the conversation only after confirming in ConfirmDialog', async () => {
    const { getByRole, getAllByRole } = render(ChatInterface);

    await fireEvent.click(getByRole('button', { name: 'Limpiar conversación' }));
    await tick();

    const confirmButtons = getAllByRole('button', { name: 'Limpiar conversación' });
    await fireEvent.click(confirmButtons[confirmButtons.length - 1]);
    await tick();

    expect(clearChatMock).toHaveBeenCalledTimes(1);
  });
});
