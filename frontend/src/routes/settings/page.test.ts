import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import { get } from 'svelte/store';

const { apiMock } = vi.hoisted(() => ({ apiMock: { config: { get: vi.fn() } } }));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import SettingsPage from './+page.svelte';
import { goto } from '$app/navigation';
import { devMode } from '$lib/stores/settings';
import { click, find, need } from '$lib/testing/dom';
import { setPage } from '$lib/testing/kitState';

function openSettings(hash = '') {
  setPage(`/settings${hash}`);
  render(SettingsPage);
}

describe('/settings', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    devMode.enable();
    apiMock.config.get.mockResolvedValue({
      configured_keys: ['obsidian_vault_path'],
      obsidian_vault_path: '/vault',
    });
  });

  afterEach(() => vi.restoreAllMocks());

  it('lists every section and starts on Apariencia', () => {
    openSettings();
    const labels = [...document.querySelectorAll('.settings-nav-item')].map((el) =>
      el.textContent?.trim()
    );
    expect(labels).toEqual(
      expect.arrayContaining([
        'Apariencia',
        'Avanzado',
        'Vault',
        'Integraciones',
        'IA',
        'Sesión',
        'Servicios',
        'Desarrollador',
      ])
    );
    const appearance = need('#settings-appearance').textContent;
    expect(appearance).toMatch(/oscuro/i);
    expect(appearance).toMatch(/claro/i);
  });

  it('opens the Vault section from its deep link', () => {
    openSettings('#vault');
    const vault = need('#settings-vault');
    expect(vault.querySelector('input')).not.toBeNull();
    expect(vault.textContent).toContain('Carpeta de objetivos');
    expect(vault.textContent).toContain('Carpeta de habilidades');
  });

  it('switches section from the rail and syncs the URL hash', async () => {
    openSettings();
    await click('.settings-nav-item', 'Integraciones');
    const integrations = need('#settings-integrations').textContent;
    expect(integrations).toMatch(/github/i);
    expect(integrations).toMatch(/google/i);
    expect(goto).toHaveBeenLastCalledWith('/settings#integrations', {
      replace: true,
      reset: false,
    });
  });

  it('toggles dev mode, which gates the IA section', async () => {
    openSettings('#developer');
    await click('#settings-developer .toggle');
    expect(get(devMode)).toBe(false);
    await waitFor(() => expect(find('.settings-nav-item', /^\s*IA\s*$/)).toBeNull());
  });

  it.each([
    ['the back button', () => click('.settings-back')],
    ['Escape', () => fireEvent.keyDown(need('.settings-view'), { key: 'Escape' })],
  ])('leaves with %s', async (_name, leave) => {
    vi.spyOn(window.history, 'length', 'get').mockReturnValue(1);
    openSettings();
    await leave();
    expect(goto).toHaveBeenLastCalledWith('/');
  });
});
