import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import type { AgentActionView } from '$lib/api';

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: {
    agentTools: {
      confirm: vi.fn(),
      reject: vi.fn(),
    },
  },
  notifyMock: { showNotification: vi.fn() },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/stores/notifications', () => notifyMock);
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import AgentActionCard from './AgentActionCard.svelte';

function makeAction(overrides: Partial<AgentActionView> = {}): AgentActionView {
  return {
    id: 7,
    tool: 'create_note',
    args_digest: 'abcdef0123456789',
    preview: {
      summary: 'Create note "Shopping list"',
      arguments: { title: 'Shopping list', body: 'milk, eggs' },
    },
    status: 'pending',
    auto_confirmed: false,
    result_summary: null,
    error: null,
    actor: 'agent',
    created_at: null,
    resolved_at: null,
    ...overrides,
  };
}

describe('AgentActionCard (#2552)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('renders the tool name, digest and preview arguments', () => {
    const { getByText } = render(AgentActionCard, { action: makeAction() });
    getByText('create_note');
    getByText('#abcdef01');
    getByText('Create note "Shopping list"');
    getByText('milk, eggs');
  });

  it('approves the action via the confirm endpoint', async () => {
    apiMock.agentTools.confirm.mockResolvedValue({
      results: [{ id: 7, status: 'executed', result: { summary: 'Note created' } }],
    });
    const { getByRole, getByText } = render(AgentActionCard, { action: makeAction() });
    await fireEvent.click(getByRole('button', { name: /aprobar|approve/i }));
    await waitFor(() => expect(apiMock.agentTools.confirm).toHaveBeenCalledWith([7]));
    await waitFor(() => getByText('Note created'));
  });

  it('rejects the action via the reject endpoint', async () => {
    apiMock.agentTools.reject.mockResolvedValue({
      action: { ...makeAction(), status: 'rejected' },
    });
    const { getByRole } = render(AgentActionCard, { action: makeAction() });
    await fireEvent.click(getByRole('button', { name: /rechazar|reject/i }));
    await waitFor(() => expect(apiMock.agentTools.reject).toHaveBeenCalledWith(7));
  });

  it('surfaces a failed confirm as an error outcome', async () => {
    apiMock.agentTools.confirm.mockResolvedValue({
      results: [{ id: 7, status: 'failed', error: 'goal not found' }],
    });
    const { getByRole, getByText } = render(AgentActionCard, { action: makeAction() });
    await fireEvent.click(getByRole('button', { name: /aprobar|approve/i }));
    await waitFor(() => getByText('goal not found'));
  });

  it('does not render buttons for resolved actions', () => {
    const { queryByRole, getByText } = render(AgentActionCard, {
      action: makeAction({ status: 'executed', result_summary: 'Done' }),
    });
    expect(queryByRole('button')).toBeNull();
    getByText('Done');
  });
});
