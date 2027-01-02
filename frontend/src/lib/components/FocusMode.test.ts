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

  it('widget sessions ride a floating card instead of the takeover', async () => {
    startFocusMode(undefined, undefined, undefined, 'widget');
    await waitFor(() => expect(find('.focus-widget')).not.toBeNull());
    expect(find('.focus-overlay')).toBeNull();

    // Esc is not captured — widget sessions never gate the app around them.
    await fireEvent.keyDown(window, { key: 'Escape' });
    expect(find('.abandon-card')).toBeNull();
  });

  it('the widget expand affordance upgrades to the immersive overlay', async () => {
    startFocusMode(undefined, undefined, undefined, 'widget');
    await waitFor(() => expect(find('.focus-widget')).not.toBeNull());

    await fireEvent.click(
      document.querySelector<HTMLButtonElement>(
        'button[aria-label="Expandir a pantalla completa"]'
      )!
    );
    await waitFor(() => expect(find('.focus-overlay')).not.toBeNull());
    expect(find('.focus-widget')).toBeNull();
  });

  it('the widget exit affordance routes through the same abandon flow', async () => {
    startFocusMode(undefined, undefined, undefined, 'widget');
    await waitFor(() => expect(find('.focus-widget')).not.toBeNull());

    await fireEvent.click(
      document.querySelector<HTMLButtonElement>(
        'button[aria-label="Salir del modo enfoque"]'
      )!
    );
    await waitFor(() => expect(find('.abandon-card')).not.toBeNull());
    // The widget stays up until the abandon is confirmed.
    expect(find('.focus-widget')).not.toBeNull();
  });
});
