import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    diagnostics: {
      logServices: vi.fn(),
      logs: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

import DevLogViewer from './DevLogViewer.svelte';

function makeEntry(message: string, level = 'INFO') {
  return { raw: message, level, ts: null, message };
}

function makeLogsResponse(messages: string[]) {
  return {
    service: 'api',
    file: 'api.log',
    matched: messages.length,
    truncated: false,
    lines: messages.map((m) => makeEntry(m)),
  };
}

function deferred<T>() {
  let resolve!: (_value: T) => void;
  let reject!: (_reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

// The vitest i18n init resolves to the 'es' catalog — same convention as the
// AgentMemoryPanel/DailyRecap component tests.
describe('DevLogViewer (#2684)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    apiMock.diagnostics.logServices.mockResolvedValue({ services: [] });
    apiMock.diagnostics.logs.mockResolvedValue(makeLogsResponse(['first line']));
  });

  it('renders entries returned for the current service', async () => {
    const { getByText } = render(DevLogViewer);
    await waitFor(() => expect(getByText('first line')).toBeTruthy());
    expect(apiMock.diagnostics.logs).toHaveBeenCalledWith(
      'api',
      expect.objectContaining({ lines: 200 })
    );
  });

  it('discards a stale response that lands after a newer request (#2684)', async () => {
    // First load (mount, service=api) stays pending while the user switches
    // to the worker tab; the worker response resolves first.
    const stale = deferred<ReturnType<typeof makeLogsResponse>>();
    apiMock.diagnostics.logs
      .mockImplementationOnce(() => stale.promise)
      .mockResolvedValueOnce(makeLogsResponse(['worker line']));

    const { getByRole, getByText, queryByText } = render(DevLogViewer);

    await fireEvent.click(getByRole('tab', { name: 'worker' }));
    await waitFor(() => expect(getByText('worker line')).toBeTruthy());
    expect(apiMock.diagnostics.logs).toHaveBeenLastCalledWith(
      'worker',
      expect.objectContaining({ lines: 200 })
    );

    // The slower api response arrives last — it must NOT overwrite the
    // worker entries currently shown.
    stale.resolve(makeLogsResponse(['stale api line']));
    await waitFor(() => expect(queryByText('stale api line')).toBeNull());
    expect(getByText('worker line')).toBeTruthy();
  });

  it('ignores a stale error so a newer successful result stays visible', async () => {
    const stale = deferred<ReturnType<typeof makeLogsResponse>>();
    apiMock.diagnostics.logs
      .mockImplementationOnce(() => stale.promise)
      .mockResolvedValueOnce(makeLogsResponse(['worker line']));

    const { getByRole, getByText, queryByText } = render(DevLogViewer);

    await fireEvent.click(getByRole('tab', { name: 'worker' }));
    await waitFor(() => expect(getByText('worker line')).toBeTruthy());

    stale.reject(new Error('boom'));
    await waitFor(() => expect(queryByText('worker line')).toBeTruthy());
    expect(getByText('worker line')).toBeTruthy();
    expect(queryByText('No se pudieron cargar los logs.')).toBeNull();
  });
});
