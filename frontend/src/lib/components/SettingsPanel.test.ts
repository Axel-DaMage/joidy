import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, waitFor } from '@testing-library/svelte';

// Regression (#1134 follow-up): SettingsPanel estaba en legacy-mode y
// configuredKeys era un array plano — los hijos runes (SettingsGoogle, etc.)
// llaman isConfigured() dentro de sus $derived y como la variable no crea
// señal, nunca veían las actualizaciones de loadConfig(): el botón
// «Conectar con Google» no aparecía aunque el backend reportara las creds.

const { apiMock, isTauriMock } = vi.hoisted(() => ({
  apiMock: {
    config: {
      get: vi.fn(),
      update: vi.fn(),
    },
  },
  isTauriMock: vi.fn(() => false),
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

// #1911 — la sección Escritorio solo existe dentro del shell Tauri.
vi.mock('$lib/utils/tauri', () => ({ isTauriRuntime: isTauriMock }));

vi.mock('svelte-i18n', () => ({
  t: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (fn: (v: unknown) => void) => {
      fn((k: string) => k);
      return { unsubscribe() {} };
    },
  },
}));

// Stores que gobiernan la visibilidad de secciones en el rail (#1671):
// devMode true para que la sección IA sea navegable; sin install prompt.
vi.mock('$lib/stores/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('$lib/stores/settings')>();
  return {
    ...actual,
    devMode: {
      // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
      subscribe: (fn: (v: boolean) => void) => {
        fn(true);
        return { unsubscribe() {} };
      },
    },
  };
});
vi.mock('$lib/stores/pwa', () => ({
  deferredPrompt: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (fn: (v: null) => void) => {
      fn(null);
      return { unsubscribe() {} };
    },
  },
  isAppInstalled: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (fn: (v: boolean) => void) => {
      fn(false);
      return { unsubscribe() {} };
    },
  },
}));

// Hijos pesados sin lógica bajo test → stubs nulos.
vi.mock('./DynamicIcon.svelte', () => ({ default: () => null }));
vi.mock('./SettingsAppearance.svelte', () => ({ default: () => null }));
vi.mock('./SettingsAdvanced.svelte', () => ({ default: () => null }));
vi.mock('./SettingsVault.svelte', () => ({ default: () => null }));
vi.mock('./SettingsVaultGitConditions.svelte', () => ({ default: () => null }));
vi.mock('./SettingsGithub.svelte', () => ({ default: () => null }));
vi.mock('./SettingsApp.svelte', () => ({ default: () => null }));
vi.mock('./SettingsSession.svelte', () => ({ default: () => null }));
vi.mock('./SettingsUsers.svelte', () => ({ default: () => null }));
vi.mock('./SettingsServices.svelte', () => ({ default: () => null }));
vi.mock('./SettingsDeveloper.svelte', () => ({ default: () => null }));
vi.mock('./SettingsDesktop.svelte', () => ({ default: () => null }));

// Marco de sección → stub passthrough (solo renderiza children).
vi.mock('./SettingsSection.svelte', () => ({ default: SettingsSectionStub }));

// Hijos que consumen isConfigured, reemplazados por stubs runes.
vi.mock('./SettingsIntegrations.svelte', () => ({ default: SettingsIntegrationsStub }));
vi.mock('./SettingsAI.svelte', () => ({ default: SettingsAIStub }));

import SettingsSectionStub from './__stubs__/SettingsSectionStub.svelte';
import SettingsIntegrationsStub from './__stubs__/SettingsIntegrationsStub.svelte';
import SettingsAIStub from './__stubs__/SettingsAIStub.svelte';
import SettingsPanel from './SettingsPanel.svelte';

describe('SettingsPanel — reactividad de configuredKeys', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
  });

  it('muestra «Conectar con Google» cuando la API reporta google_client_id configurado', async () => {
    apiMock.config.get.mockResolvedValue({
      configured_keys: ['google_client_id', 'google_client_secret', 'google_redirect_uri'],
      google_redirect_uri: 'http://localhost:8000/integrations/google/callback',
      github_username: 'axel-damage',
      vault_path: '/vault',
      llm_model: '',
      embedding_model: '',
      openai_base_url: '',
    });

    const { getByText, getByTestId } = render(SettingsPanel, {
      section: 'integrations',
      onClose: vi.fn(),
    });

    await waitFor(() => expect(getByTestId('google-connect')).toBeTruthy());
    expect(getByText('Conectar con Google')).toBeTruthy();
  });

  it('muestra «Configurar» cuando Google no está configurado', async () => {
    apiMock.config.get.mockResolvedValue({
      configured_keys: ['vault_path'],
      vault_path: '/vault',
      llm_model: '',
      embedding_model: '',
      openai_base_url: '',
    });

    const { getByTestId } = render(SettingsPanel, {
      section: 'integrations',
      onClose: vi.fn(),
    });

    await waitFor(() => expect(getByTestId('google-setup')).toBeTruthy());
  });

  it('marca la IA como configurada cuando openai_api_key está en configured_keys', async () => {
    apiMock.config.get.mockResolvedValue({
      configured_keys: ['openai_api_key'],
      llm_model: '',
      embedding_model: '',
      openai_base_url: '',
    });

    const { getByTestId } = render(SettingsPanel, {
      section: 'ai',
      onClose: vi.fn(),
    });

    await waitFor(() => expect(getByTestId('ai-configured')).toBeTruthy());
  });
});

// #1304 — el listener global de Ctrl+S no comprobaba `open`: el panel vivía
// montado en +layout, así que Ctrl+S en cualquier página disparaba saveConfig()
// y posteaba systemConfig con los secretos en '' (GET /config no los devuelve),
// borrando GEMINI_API_KEY, JOIDY_VAULT_PATH y la config de Telegram en .env.
// Con la ruta /settings (#1671) el componente solo existe montado en esa página,
// pero el guard sobre configLoaded sigue siendo necesario: un Ctrl+S antes de
// que resuelva GET /config no debe postear nada.
describe('SettingsPanel — guard de Ctrl+S (#1304)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    apiMock.config.update.mockResolvedValue({ status: 'ok' });
  });

  it('ignora Ctrl+S mientras la config no ha terminado de cargar', async () => {
    // config.get nunca resuelve → configLoaded queda en false.
    apiMock.config.get.mockReturnValue(new Promise(() => {}));
    render(SettingsPanel, { onClose: vi.fn() });

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }));
    // Give a hypothetical unguarded handler a tick to run.
    await new Promise((r) => setTimeout(r, 20));

    expect(apiMock.config.update).not.toHaveBeenCalled();
  });

  it('Ctrl+S sí guarda con la config cargada', async () => {
    apiMock.config.get.mockResolvedValue({
      configured_keys: ['vault_path'],
      vault_path: '/vault',
      daily_notes_folder: 'daily',
      llm_model: '',
      embedding_model: '',
      openai_base_url: '',
    });

    render(SettingsPanel, { onClose: vi.fn() });
    await waitFor(() => expect(apiMock.config.get).toHaveBeenCalled());

    // Re-dispatch until loadConfig() flips configLoaded — the guard requires
    // a finished initial load before honouring Ctrl+S.
    await waitFor(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }));
      expect(apiMock.config.update).toHaveBeenCalled();
    });
    // Los secretos vacíos no se envían (GET /config nunca los devuelve).
    const payload = apiMock.config.update.mock.calls[0][0];
    expect(payload).not.toHaveProperty('gemini_api_key');
    expect(payload).not.toHaveProperty('telegram_bot_token');
    expect(payload).not.toHaveProperty('telegram_allowed_user_id');
  });
});

// #1911 — la entrada «Escritorio» del rail es desktopOnly: no aparece en un
// navegador normal y sí dentro del webview de Tauri. El mock de i18n devuelve
// la key literal, así que el botón lleva el texto `settings.nav.desktop`.
describe('SettingsPanel — gate desktopOnly de la sección Escritorio', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    isTauriMock.mockReturnValue(false);
    apiMock.config.get.mockResolvedValue({ configured_keys: [] });
  });

  it('oculta «Escritorio» fuera del runtime Tauri', async () => {
    const { queryByText } = render(SettingsPanel, { onClose: vi.fn() });
    await waitFor(() => expect(apiMock.config.get).toHaveBeenCalled());
    expect(queryByText('settings.nav.desktop')).toBeNull();
  });

  it('muestra «Escritorio» dentro del shell Tauri', async () => {
    isTauriMock.mockReturnValue(true);
    const { getByText } = render(SettingsPanel, { onClose: vi.fn() });
    await waitFor(() => expect(getByText('settings.nav.desktop')).toBeTruthy());
  });
});

// #772 — Git Sync vive como sección propia del rail (/settings#git-sync),
// no dentro de Vault.
describe('SettingsPanel — sección Git Sync', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    apiMock.config.get.mockResolvedValue({ configured_keys: [] });
  });

  it('expone «Git Sync» como entrada propia del rail', async () => {
    const { getByText, queryByText } = render(SettingsPanel, {
      section: 'git-sync',
      onClose: vi.fn(),
    });
    await waitFor(() => expect(getByText('settings.nav.git-sync')).toBeTruthy());
    // Git Sync tiene sus propios botones de guardado; el footer global de /config no debe aparecer ni dispararse con Ctrl+S.
    expect(queryByText('common.save')).toBeNull();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }));
    await new Promise((r) => setTimeout(r, 20));
    expect(apiMock.config.update).not.toHaveBeenCalled();
  });
});
