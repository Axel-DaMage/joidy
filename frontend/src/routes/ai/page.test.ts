import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    ai: {
      usage: vi.fn(),
      chatHistory: vi.fn(),
      chatStream: vi.fn(),
      agentChat: vi.fn(),
      clearChatHistory: vi.fn(),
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

import AiPage from './+page.svelte';
import { agentMode, messages } from '$lib/stores/chat';
import { goto } from '$app/navigation';
import { click, fill, find, need } from '$lib/testing/dom';

const sendButton = () => need<HTMLButtonElement>('.send-btn');

describe('/ai', () => {
  beforeEach(async () => {
    cleanup();
    vi.clearAllMocks();
    localStorage.clear();
    messages.set([]);
    apiMock.ai.usage.mockResolvedValue({
      ai_enabled: true,
      estimated_cost_usd: 0.1234,
      ai_status: 'degraded',
    });
    apiMock.ai.chatHistory.mockResolvedValue({ session_id: null, messages: [] });
    apiMock.ai.chatStream.mockResolvedValue(undefined);
    apiMock.ai.clearChatHistory.mockResolvedValue(undefined);
    render(AiPage);
    await waitFor(() => need('.chat textarea'), { timeout: 10_000 });
  });

  it('shows the title, banner, reachability pill and chat', async () => {
    expect(need('.ai-header h2').textContent).toMatch(/inteligencia artificial/i);
    expect(find('.beta-banner')).not.toBeNull();
    await waitFor(() =>
      expect(need('.ai-status .status-pill').textContent?.trim()).toBe('IA degradada')
    );
    expect(need('.chat').textContent).toMatch(/asistente joidy/i);
    expect(find('.chat-messages')).not.toBeNull();
    expect(find('.chat-input')).not.toBeNull();
  });

  it('offers the four suggestions plus mobile setup while the chat is empty and sends the clicked one', async () => {
    const chips = [...document.querySelectorAll('.suggestion-chip')].map((el) =>
      el.textContent?.trim()
    );
    expect(chips).toEqual([
      '¿Qué debería aprender esta semana?',
      'Ayúdame a definir una nueva meta',
      '¿Cómo organizo mejor mis notas?',
      'Dame un resumen de mi progreso',
      // #2742: mobile-setup chip seeds the guided pairing flow.
      'Configurar app móvil',
    ]);
    await click('.suggestion-chip', 'Ayúdame');
    await waitFor(() =>
      expect(need('.chat-messages').textContent).toContain('Ayúdame a definir una nueva meta')
    );
    expect(apiMock.ai.chatStream).toHaveBeenCalledTimes(1);
  });

  it('sends the mobile-setup chip through the agent when it is usable', async () => {
    apiMock.ai.agentChat.mockResolvedValue({
      status: 'success',
      response: 'Vamos a emparejar tu móvil.',
      session_id: 's1',
      tool_calls: [],
    });
    await click('.suggestion-chip', 'Configurar app móvil');
    await waitFor(() => expect(apiMock.ai.agentChat).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(need('.chat-messages').textContent).toContain('Vamos a emparejar tu móvil.')
    );
  });

  it('deep-links the mobile-setup chip to Settings when the agent cannot run', async () => {
    agentMode.set(false);
    try {
      await click('.suggestion-chip', 'Configurar app móvil');
      await waitFor(() => expect(goto).toHaveBeenCalledWith('/settings#mobile'));
      expect(apiMock.ai.agentChat).not.toHaveBeenCalled();
      expect(apiMock.ai.chatStream).not.toHaveBeenCalled();
    } finally {
      agentMode.set(true);
    }
  });

  it('enables sending only when there is text', async () => {
    expect(sendButton().disabled).toBe(true);
    await fill('.chat textarea', 'Hola');
    expect(sendButton().disabled).toBe(false);
    await fill('.chat textarea', '');
    expect(sendButton().disabled).toBe(true);
  });

  it('sends with Enter, clears the input and offers to clear the chat', async () => {
    expect(find('.clear-btn')).toBeNull();
    await fill('.chat textarea', 'Mensaje de prueba');
    await fireEvent.keyDown(need('.chat textarea'), { key: 'Enter' });
    await waitFor(() =>
      expect(need('.chat-messages').textContent).toContain('Mensaje de prueba')
    );
    expect(need<HTMLTextAreaElement>('.chat textarea').value).toBe('');
    expect(find('.clear-btn')).not.toBeNull();
  });

  it('reports the API key status and cost in the collapsed dev panel', async () => {
    const panel = need<HTMLDetailsElement>(
      'details.dev-section',
      /modo dev/i
    );
    expect(panel.open).toBe(false);
    expect(
      need('.dev-section summary', /modo dev/i).textContent
    ).toMatch(/modo dev/i);
    await waitFor(() => expect(panel.textContent).toMatch(/API Key configurada/i));
    expect(panel.textContent).toMatch(/Costo estimado/i);
    expect(panel.textContent).toContain('$0.1234 USD');
  });
});
