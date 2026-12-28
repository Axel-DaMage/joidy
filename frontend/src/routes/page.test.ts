import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor } from '@testing-library/svelte';
import { get } from 'svelte/store';

const { apiMock } = vi.hoisted(() => ({
  apiMock: { notes: { list: vi.fn() }, github: { status: vi.fn() } },
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import HomePage from './+page.svelte';
import { resetTimer, running } from '$lib/stores/pomodoro';
import { click, find, need } from '$lib/testing/dom';
import { makeNote } from '$lib/testing/fixtures';
import { setPage } from '$lib/testing/kitState';

const activeDot = () => need('button.dot.active').getAttribute('aria-label');

describe('/ dashboard', () => {
  beforeEach(async () => {
    cleanup();
    localStorage.clear();
    sessionStorage.clear();
    resetTimer();
    setPage('/');
    apiMock.notes.list.mockResolvedValue([makeNote(1, 'Primera nota')]);
    apiMock.github.status.mockResolvedValue({ connected: false, username: null });
    render(HomePage);
    await waitFor(() => expect(document.body.textContent).toContain('Primera nota'));
  });

  it('starts on the plant and lists every visualization', () => {
    expect(need('.module-label').textContent).toMatch(/planta/i);
    const dots = [...document.querySelectorAll('button.dot')].map((el) =>
      el.getAttribute('aria-label')
    );
    expect(dots).toEqual(['Planta', 'Galaxia', 'Montaña', 'Ciudad', 'Órbita']);
    expect(activeDot()).toBe('Planta');
  });

  it('switches visualization with the dots and the arrows', async () => {
    await click('button[aria-label="Galaxia"]');
    expect(activeDot()).toBe('Galaxia');
    await click('button[aria-label="Siguiente"]');
    expect(activeDot()).toBe('Montaña');
    await click('button[aria-label="Anterior"]');
    expect(activeDot()).toBe('Galaxia');
  });

  it('starts and pauses the pomodoro', async () => {
    expect(find('button[aria-label="Reiniciar"]')).not.toBeNull();
    expect(find('button[aria-label="Saltar"]')).not.toBeNull();
    await click('button', 'Iniciar');
    expect(get(running)).toBe(true);
    await click('button', 'Pausar');
    expect(get(running)).toBe(false);
    expect(find('button', 'Iniciar')).not.toBeNull();
  });

  it('falls back to recent notes when GitHub is not linked', () => {
    expect(document.body.textContent).toMatch(/notas recientes/i);
    expect(need('a[href="/notes"]', /ver todas/i)).toBeTruthy();
  });

  it('shows a ticking clock', () => {
    expect(need('button.clock').textContent).toMatch(/\d{2}:\d{2}:\d{2}/);
  });
});
