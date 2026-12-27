import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';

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

import ChatInterface from './ChatInterface.svelte';
import { messages, isLoading, isStreaming, chatError } from '$lib/stores/chat';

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
