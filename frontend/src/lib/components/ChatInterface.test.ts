import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { Writable } from 'svelte/store';
import type { ChatMessage } from '$lib/stores/chat';

const { clearChatMock, loadHistoryMock, sendMessageMock, retryLastMock, abortChatStreamMock } =
  vi.hoisted(() => ({
    clearChatMock: vi.fn(),
    loadHistoryMock: vi.fn(),
    sendMessageMock: vi.fn(),
    retryLastMock: vi.fn(),
    abortChatStreamMock: vi.fn(),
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
    agentMode: writable(true),
    clearChat: clearChatMock,
    loadHistory: loadHistoryMock,
    sendMessage: sendMessageMock,
    retryLast: retryLastMock,
    abortChatStream: abortChatStreamMock,
  };
});

vi.mock('$lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('$lib/api')>();
  return {
    ...actual,
    api: {
      ...actual.api,
      ai: {
        ...actual.api.ai,
        chatHistory: vi.fn().mockResolvedValue({ session_id: null, messages: [] }),
        chatStream: vi.fn(),
        clearChatHistory: vi.fn().mockResolvedValue(undefined),
      },
    },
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

describe('ChatInterface — a11y live-region scoping (#2056)', () => {
  beforeEach(() => {
    cleanup();
    messages.set([]);
    isLoading.set(false);
    isStreaming.set(false);
    chatError.set(null);
  });

  it('does not attach role="log" or aria-live to .chat-messages and announces only when streaming finishes', async () => {
    const { container } = render(ChatInterface);
    const logContainer = container.querySelector('.chat-messages') as HTMLElement;
    expect(logContainer).not.toBeNull();
    expect(logContainer.getAttribute('role')).toBe('region');
    expect(logContainer.getAttribute('aria-live')).toBeNull();
    expect(logContainer.getAttribute('aria-busy')).toBe('false');

    const statusRegion = container.querySelector(
      '.visually-hidden[role="status"][aria-live="polite"]'
    ) as HTMLElement;
    expect(statusRegion).not.toBeNull();
    expect(statusRegion.textContent?.trim()).toBe('');

    // Start a streamed assistant turn — external status region announces
    // thinking outside the aria-busy .chat-messages container.
    messages.set([{ role: 'user', content: 'Hola', timestamp: 1 }]);
    isLoading.set(true);
    isStreaming.set(false);
    await tick();
    expect(logContainer.getAttribute('aria-busy')).toBe('true');
    expect(logContainer.querySelector('[role="status"]')).toBeNull();
    const thinkingText = statusRegion.textContent?.trim() ?? '';
    expect(thinkingText).not.toBe('');

    // Stream tokens — status region does not re-announce while tokens mutate.
    isStreaming.set(true);
    messages.set([
      { role: 'user', content: 'Hola', timestamp: 1 },
      { role: 'assistant', content: 'Parte 1', timestamp: 2 },
    ]);
    await tick();
    expect(statusRegion.textContent?.trim()).toBe(thinkingText);

    messages.set([
      { role: 'user', content: 'Hola', timestamp: 1 },
      { role: 'assistant', content: 'Parte 1 y parte 2', timestamp: 2 },
    ]);
    await tick();
    expect(statusRegion.textContent?.trim()).toBe(thinkingText);

    // Finish streaming — announces response ready once at the message boundary.
    isStreaming.set(false);
    isLoading.set(false);
    await tick();
    expect(logContainer.getAttribute('aria-busy')).toBe('false');
    const readyText = statusRegion.textContent?.trim() ?? '';
    expect(readyText).not.toBe('');
    expect(readyText).not.toBe(thinkingText);
  });

  it('announces send errors with role="alert" and does not announce response-ready on error', async () => {
    const { container } = render(ChatInterface);
    messages.set([{ role: 'user', content: 'Hola', timestamp: 1 }]);
    isLoading.set(true);
    await tick();

    chatError.set('Hola');
    isLoading.set(false);
    await tick();

    const errorAlert = container.querySelector('.msg.assistant[role="alert"]');
    expect(errorAlert).not.toBeNull();

    const statusRegion = container.querySelector(
      '.visually-hidden[role="status"][aria-live="polite"]'
    ) as HTMLElement;
    expect(statusRegion.textContent?.trim()).toBe('');
  });
});

describe('ChatInterface — stream cancellation on unmount (#2149)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    messages.set([]);
  });

  it('aborts the in-flight stream when the component unmounts', () => {
    const { unmount } = render(ChatInterface);
    unmount();
    expect(abortChatStreamMock).toHaveBeenCalled();
  });
});
