import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import type { AgentMemory, AgentMemorySettings } from '$lib/api';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    ai: {
      memories: {
        list: vi.fn(),
        create: vi.fn(),
        update: vi.fn(),
        remove: vi.fn(),
        clear: vi.fn(),
        export: vi.fn(),
        settings: vi.fn(),
      },
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: {
    error: vi.fn(),
    warn: vi.fn(),
    info: vi.fn(),
    log: vi.fn(),
    debug: vi.fn(),
  },
}));

import AgentMemoryPanel from './AgentMemoryPanel.svelte';

function makeMemory(overrides: Partial<AgentMemory> = {}): AgentMemory {
  return {
    id: 1,
    kind: 'fact',
    content: 'Lives in Madrid',
    source: 'conversation',
    source_ref: 'chat_session:1',
    source_label: null,
    expires_at: null,
    expired: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...overrides,
  };
}

function makeSettings(overrides: Partial<AgentMemorySettings> = {}): AgentMemorySettings {
  return {
    enabled: true,
    extraction_enabled: true,
    categories: { fact: true, preference: true, commitment: true, person: true },
    ...overrides,
  };
}

// The vitest i18n init resolves to the 'es' catalog — assertions run against
// the rendered Spanish strings, same as AiDisclosure/DailyRecap tests.
describe('AgentMemoryPanel (#2551)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    apiMock.ai.memories.list.mockResolvedValue({
      memories: [makeMemory()],
      settings: makeSettings(),
    });
  });

  it('lists memories returned by the API', async () => {
    const { getByText } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('Lives in Madrid')).toBeTruthy());
    expect(apiMock.ai.memories.list).toHaveBeenCalledWith(undefined, false);
  });

  it('shows the empty state when no memories exist', async () => {
    apiMock.ai.memories.list.mockResolvedValue({ memories: [], settings: makeSettings() });
    const { getByText } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('Aún no hay memorias.')).toBeTruthy());
  });

  it('creates a memory via the add form', async () => {
    const created = makeMemory({ id: 2, kind: 'preference', content: 'prefers tea', source: 'manual' });
    apiMock.ai.memories.create.mockResolvedValue(created);
    const { getByPlaceholderText, getByText, container } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('Lives in Madrid')).toBeTruthy());

    const input = getByPlaceholderText('p. ej. Prefiero respuestas concisas');
    await fireEvent.input(input, { target: { value: 'prefers tea' } });
    const select = container.querySelector('.kind-select') as HTMLSelectElement;
    await fireEvent.change(select, { target: { value: 'preference' } });
    await fireEvent.submit(container.querySelector('form') as HTMLFormElement);

    await waitFor(() => expect(getByText('prefers tea')).toBeTruthy());
    expect(apiMock.ai.memories.create).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'preference', content: 'prefers tea' })
    );
  });

  it('deletes a memory via the forget button', async () => {
    apiMock.ai.memories.remove.mockResolvedValue({ status: 'deleted', id: 1 });
    const { getByTitle, queryByText, getByText } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('Lives in Madrid')).toBeTruthy());

    await fireEvent.click(getByTitle('Olvidar'));
    await waitFor(() => expect(queryByText('Lives in Madrid')).toBeNull());
    expect(apiMock.ai.memories.remove).toHaveBeenCalledWith(1);
  });

  it('clears all memories after confirmation', async () => {
    apiMock.ai.memories.clear.mockResolvedValue({ status: 'deleted', deleted: 1 });
    const { getAllByText, getByText } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('Lives in Madrid')).toBeTruthy());

    await fireEvent.click(getAllByText('Olvidar todo')[0]);
    const dialog = await waitFor(() => {
      const el = document.querySelector('[role="dialog"]');
      expect(el).toBeTruthy();
      return el as HTMLElement;
    });
    const confirmBtn = Array.from(dialog.querySelectorAll('button')).find(
      (b) => b.textContent === 'Olvidar todo'
    ) as HTMLElement;
    await fireEvent.click(confirmBtn);
    await waitFor(() => expect(apiMock.ai.memories.clear).toHaveBeenCalledWith(undefined));
  });

  it('persists a settings toggle via PUT', async () => {
    apiMock.ai.memories.settings.mockResolvedValue({
      settings: makeSettings({ enabled: false }),
    });
    const { getByLabelText, getByText } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('Lives in Madrid')).toBeTruthy());

    await fireEvent.click(getByLabelText('Memoria activada'));
    await waitFor(() =>
      expect(apiMock.ai.memories.settings).toHaveBeenCalledWith({ enabled: false })
    );
  });

  it('surfaces a load error when the API fails', async () => {
    apiMock.ai.memories.list.mockRejectedValue(new Error('500'));
    const { getByText } = render(AgentMemoryPanel);
    await waitFor(() => expect(getByText('No se pudieron cargar las memorias.')).toBeTruthy());
  });
});
