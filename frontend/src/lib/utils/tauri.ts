import { isTauri } from '@tauri-apps/api/core';

/**
 * Whether the frontend is running inside the Tauri desktop shell (#1911)
 * rather than a plain browser tab.
 *
 * `isTauri()` from `@tauri-apps/api/core` is the canonical check — it reads the
 * `isTauri` flag the Tauri 2 runtime injects into the webview. The
 * `__TAURI_INTERNALS__` / `__TAURI__` probes are kept as fallbacks for runtimes
 * that expose the IPC internals without that flag (older cores, or builds with
 * `app.withGlobalTauri` enabled).
 *
 * Safe to call during SSR and in unit tests: it never throws and returns
 * `false` outside a browser-like global.
 */
export function isTauriRuntime(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    if (isTauri()) return true;
  } catch {
    // The flag read should never throw; if a partial shim does, the
    // internals probe below is the source of truth anyway.
  }
  return '__TAURI_INTERNALS__' in window || '__TAURI__' in window;
}
