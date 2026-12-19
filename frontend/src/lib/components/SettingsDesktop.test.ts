import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';

// #1911 — Settings → Escritorio: version display, manual update check via
// tauri-plugin-updater, download/install confirmation and relaunch. All Tauri
// APIs are mocked: jsdom never has the real IPC internals.

const { isTauriMock, invokeMock, getVersionMock, checkMock } = vi.hoisted(() => ({
  isTauriMock: vi.fn(() => true),
  invokeMock: vi.fn(),
  getVersionMock: vi.fn(),
  checkMock: vi.fn(),
}));

vi.mock('@tauri-apps/api/core', () => ({
  isTauri: isTauriMock,
  invoke: invokeMock,
}));
vi.mock('@tauri-apps/api/app', () => ({ getVersion: getVersionMock }));
vi.mock('@tauri-apps/plugin-updater', () => ({ check: checkMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import SettingsDesktop from './SettingsDesktop.svelte';

function makeUpdate(overrides: Record<string, unknown> = {}) {
  return {
    version: '9.9.9',
    currentVersion: __APP_VERSION__,
    body: 'Release notes',
    downloadAndInstall: vi.fn().mockResolvedValue(undefined),
    close: vi.fn(),
    ...overrides,
  };
}

describe('SettingsDesktop (#1911)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    isTauriMock.mockReturnValue(true);
    getVersionMock.mockResolvedValue('9.9.8');
    checkMock.mockResolvedValue(null);
    invokeMock.mockResolvedValue(undefined);
  });

  it('no renderiza nada fuera del runtime Tauri (browser graceful)', async () => {
    isTauriMock.mockReturnValue(false);
    const { container } = render(SettingsDesktop);
    // Svelte leaves an <!----> anchor for the {#if}; assert on real content.
    expect(container.querySelector('.section-content')).toBeNull();
    expect(container.textContent?.trim()).toBe('');
    expect(getVersionMock).not.toHaveBeenCalled();
  });

  it('muestra la versión de la app y el servidor conectado', async () => {
    const { getByText } = render(SettingsDesktop);
    await waitFor(() => expect(getByText('v9.9.8')).toBeTruthy());
    expect(getByText('http://localhost')).toBeTruthy();
  });

  it('cae a __APP_VERSION__ cuando getVersion() falla', async () => {
    getVersionMock.mockRejectedValue(new Error('no app plugin'));
    const { getByText } = render(SettingsDesktop);
    await waitFor(() => expect(getByText(`v${__APP_VERSION__}`)).toBeTruthy());
  });

  it('«Buscar actualizaciones» → estado actualizado cuando no hay update', async () => {
    const { getByText } = render(SettingsDesktop);
    await fireEvent.click(getByText('Buscar actualizaciones'));
    expect(checkMock).toHaveBeenCalledOnce();
    await waitFor(() => expect(getByText('Joidy está actualizado')).toBeTruthy());
  });

  it('update disponible → confirma, descarga e instala y ofrece reinicio', async () => {
    const update = makeUpdate();
    checkMock.mockResolvedValue(update);
    const { getByText } = render(SettingsDesktop);

    await fireEvent.click(getByText('Buscar actualizaciones'));
    await waitFor(() => expect(getByText('Versión 9.9.9 disponible')).toBeTruthy());
    expect(getByText('Release notes')).toBeTruthy();

    await fireEvent.click(getByText('Descargar e instalar'));
    expect(update.downloadAndInstall).toHaveBeenCalledOnce();
    await waitFor(() =>
      expect(getByText('Actualización instalada — reinicia para aplicarla')).toBeTruthy()
    );

    await fireEvent.click(getByText('Reiniciar ahora'));
    expect(invokeMock).toHaveBeenCalledWith('plugin:process|restart');
  });

  it('muestra el porcentaje de descarga reportado por downloadAndInstall', async () => {
    let resolveInstall: () => void = () => {};
    const update = makeUpdate({
      downloadAndInstall: vi.fn(
        // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
        (onEvent: (e: unknown) => void) =>
          new Promise<void>((resolve) => {
            resolveInstall = resolve;
            onEvent({ event: 'Started', data: { contentLength: 200 } });
            onEvent({ event: 'Progress', data: { chunkLength: 50 } });
          })
      ),
    });
    checkMock.mockResolvedValue(update);
    const { getByText } = render(SettingsDesktop);

    await fireEvent.click(getByText('Buscar actualizaciones'));
    await waitFor(() => getByText('Descargar e instalar'));
    await fireEvent.click(getByText('Descargar e instalar'));

    await waitFor(() => expect(getByText('Descargando… 25%')).toBeTruthy());
    resolveInstall();
    await waitFor(() =>
      expect(getByText('Actualización instalada — reinicia para aplicarla')).toBeTruthy()
    );
  });

  it('check() rechazado → estado de error con detalle', async () => {
    checkMock.mockRejectedValue(new Error('endpoint down'));
    const { getByText } = render(SettingsDesktop);
    await fireEvent.click(getByText('Buscar actualizaciones'));
    await waitFor(() =>
      expect(getByText('No se pudo comprobar si hay actualizaciones')).toBeTruthy()
    );
    expect(getByText('endpoint down')).toBeTruthy();
  });
});
