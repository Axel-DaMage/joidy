import { openUrl } from '@tauri-apps/plugin-opener';
import { isTauriRuntime } from '$lib/utils/tauri';

/**
 * Open an absolute URL in the user's default browser.
 *
 * Tauri webviews do not route `window.open(..., '_blank')` to the OS browser
 * (WebKitGTK blocks or opens an in-app window instead), so desktop builds go
 * through tauri-plugin-opener. Plain browsers keep the existing window.open
 * behavior — including the `features` string, which OAuth callers rely on for
 * `window.opener` postMessage callbacks.
 */
export async function openExternal(url: string, features = 'noopener,noreferrer'): Promise<void> {
  if (!url) return;
  if (isTauriRuntime()) {
    await openUrl(url);
    return;
  }
  window.open(url, '_blank', features);
}
