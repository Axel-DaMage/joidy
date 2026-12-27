import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    focus: {
      startSession: vi.fn(async () => ({ id: 1 })),
      sendEvent: vi.fn(async () => ({})),
      finishSession: vi.fn(async () => ({})),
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

import FocusMode from './FocusMode.svelte';
import { startFocusMode, stopFocusMode } from '$lib/stores/focusMode';
import { click, find } from '$lib/testing/dom';

describe('FocusMode overlay', () => {
  beforeEach(() => {
    cleanup();
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener() {},
      removeEventListener() {},
    }));
    render(FocusMode);
  });

  afterEach(() => {
    stopFocusMode();
    vi.unstubAllGlobals();
  });

  it('only exits through the explicit abandon confirmation', async () => {
    expect(find('.focus-overlay')).toBeNull();
    startFocusMode();
    await waitFor(() => expect(find('.focus-overlay')).not.toBeNull());

    await fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(find('.abandon-card')).not.toBeNull());
    expect(find('.focus-overlay')).not.toBeNull();

    await click('.abandon-card button', /abandonar sesión/i);
    await waitFor(() => expect(find('.focus-overlay')).toBeNull());
  });
});
