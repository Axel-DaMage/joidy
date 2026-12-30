import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';

// #2533 — Settings → Application : bouton « Installer Joidy » alimenté par le
// beforeinstallprompt capturé (lib/services/pwaPrompts.ts), état « installée »
// via isAppInstalled, et no-op complet hors navigateurs compatibles (Firefox
// n'a pas beforeinstallprompt).

const { deferredPrompt, isAppInstalled, showInstallBanner } = vi.hoisted(() => {
  // Mini-writable compatible avec le contrat Svelte store ($store dans le
  // template n'exige que subscribe + set).
  const mkStore = <T>(initial: T) => {
    let v = initial;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    const subs = new Set<(x: T) => void>();
    return {
      set(x: T) {
        v = x;
        subs.forEach((f) => f(x));
      },
      // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
      subscribe(fn: (x: T) => void) {
        fn(v);
        subs.add(fn);
        return { unsubscribe: () => subs.delete(fn) };
      },
    };
  };
  return {
    deferredPrompt: mkStore<unknown>(null),
    isAppInstalled: mkStore(false),
    showInstallBanner: mkStore(false),
  };
});

vi.mock('$lib/stores/pwa', () => ({ deferredPrompt, isAppInstalled, showInstallBanner }));

import SettingsApp from './SettingsApp.svelte';

function fakePrompt(outcome: 'accepted' | 'dismissed' = 'accepted') {
  return {
    prompt: vi.fn(),
    userChoice: Promise.resolve({ outcome }),
  };
}

describe('SettingsApp (#2533)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    cleanup();
    deferredPrompt.set(null);
    isAppInstalled.set(false);
    showInstallBanner.set(false);
  });

  it('ne rend rien sans prompt ni installation (no-op Firefox)', () => {
    const { container } = render(SettingsApp);
    expect(container.querySelector('.section-content')).toBeNull();
    expect(container.textContent?.trim()).toBe('');
  });

  it('affiche « Instalar Joidy » quand un prompt est capturé et déclenche prompt()', async () => {
    const ev = fakePrompt();
    const bannerSet = vi.spyOn(showInstallBanner, 'set');
    deferredPrompt.set(ev);
    const { getByText, queryByText } = render(SettingsApp);

    await fireEvent.click(getByText('Instalar Joidy'));
    expect(ev.prompt).toHaveBeenCalledOnce();

    // Choix accepté → banner d'install masquée + prompt différé consommé.
    await waitFor(() => expect(queryByText('Instalar Joidy')).toBeNull());
    expect(bannerSet).toHaveBeenCalledWith(false);
  });

  it('un refus du prompt consomme le prompt différé sans toucher la banner', async () => {
    const ev = fakePrompt('dismissed');
    const bannerSet = vi.spyOn(showInstallBanner, 'set');
    deferredPrompt.set(ev);
    const { getByText, queryByText } = render(SettingsApp);

    await fireEvent.click(getByText('Instalar Joidy'));
    expect(ev.prompt).toHaveBeenCalledOnce();
    await waitFor(() => expect(queryByText('Instalar Joidy')).toBeNull());
    expect(bannerSet).not.toHaveBeenCalled();
  });

  it('affiche l\'état « instalada » quand l\'app est installée (sans bouton)', async () => {
    isAppInstalled.set(true);
    const { getByText, queryByText } = render(SettingsApp);
    await waitFor(() =>
      expect(getByText('Joidy está instalada en este dispositivo.')).toBeTruthy()
    );
    expect(queryByText('Instalar Joidy')).toBeNull();
  });

  it('l\'état installée prime même si un prompt traîne', async () => {
    isAppInstalled.set(true);
    deferredPrompt.set(fakePrompt());
    const { queryByText, getByText } = render(SettingsApp);
    await waitFor(() =>
      expect(getByText('Joidy está instalada en este dispositivo.')).toBeTruthy()
    );
    expect(queryByText('Instalar Joidy')).toBeNull();
  });
});
