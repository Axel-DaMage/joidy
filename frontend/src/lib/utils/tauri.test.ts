import { describe, it, expect, vi, afterEach } from 'vitest';

// #1911 — isTauriRuntime() gates the Settings → Escritorio section and every
// Tauri IPC call. Detection order: isTauri() from @tauri-apps/api, then the
// __TAURI_INTERNALS__ / __TAURI__ globals the runtime injects into the webview.

const { isTauriMock } = vi.hoisted(() => ({
  isTauriMock: vi.fn(() => false),
}));

vi.mock('@tauri-apps/api/core', () => ({ isTauri: isTauriMock }));

import { isTauriRuntime } from './tauri';

declare global {
  var __TAURI_INTERNALS__: Record<string, unknown> | undefined;
  var __TAURI__: Record<string, unknown> | undefined;
}

afterEach(() => {
  vi.clearAllMocks();
  isTauriMock.mockReturnValue(false);
  delete window.__TAURI_INTERNALS__;
  delete window.__TAURI__;
});

describe('isTauriRuntime (#1911)', () => {
  it('returns false in a plain browser (no Tauri globals)', () => {
    expect(isTauriRuntime()).toBe(false);
    expect(isTauriMock).toHaveBeenCalled();
  });

  it('returns true when @tauri-apps/api reports the runtime flag', () => {
    isTauriMock.mockReturnValue(true);
    expect(isTauriRuntime()).toBe(true);
  });

  it('falls back to window.__TAURI_INTERNALS__ when the flag is absent', () => {
    window.__TAURI_INTERNALS__ = { invoke: vi.fn() };
    expect(isTauriRuntime()).toBe(true);
  });

  it('falls back to window.__TAURI__ (withGlobalTauri builds)', () => {
    window.__TAURI__ = {};
    expect(isTauriRuntime()).toBe(true);
  });

  it('still detects the runtime via internals if isTauri() throws', () => {
    isTauriMock.mockImplementation(() => {
      throw new Error('no internals');
    });
    window.__TAURI_INTERNALS__ = {};
    expect(isTauriRuntime()).toBe(true);
  });
});
