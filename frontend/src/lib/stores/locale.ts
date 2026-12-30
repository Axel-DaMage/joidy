import { get, writable } from 'svelte/store';
import { browser } from '$app/env';

/**
 * Configurable UI locale (#370).
 *
 * This store:
 *   - detects the browser language on first load,
 *   - lets the user override it (persisted to localStorage),
 *   - exposes a synchronous `getLocale()` for use in non-reactive `.ts` utils.
 *
 * Cross-device sync (#2568): the pref is also mirrored into the
 * `joidy-user-settings-v1` blob (`appearance.locale`) which persists to
 * `PUT /user-settings/ui-preferences` — `STORAGE_KEY` stays the instant
 * device cache; the blob/remote copy is the source of truth once hydrated.
 *
 * NOTE on module hygiene: `utils/userSettings.ts` transitively imports
 * `$lib/api`, and `vitest.setup.ts` pulls this module in through
 * `$lib/i18n` BEFORE a test file's `vi.mock('$lib/api')` can register —
 * statically importing userSettings here would instantiate the real api for
 * every test file (the #2568 remote-sync test class of breakage). This
 * module therefore never statically imports userSettings: inbound sync uses
 * the `joidy:user-settings-applied` window event; outbound writes go through
 * a call-time `import()` that resolves lazily inside each module graph.
 */
const STORAGE_KEY = 'joidy:locale';

// Keep in sync with `KEY` / `UserSettings.appearance.locale` /
// `USER_SETTINGS_APPLIED_EVENT` in `utils/userSettings.ts` — duplicated
// deliberately (see note above).
const USER_SETTINGS_BLOB_KEY = 'joidy-user-settings-v1';
const USER_SETTINGS_APPLIED_EVENT = 'joidy:user-settings-applied';

/** Locale pref mirrored inside the synced user-settings blob (#2568). */
function blobLocale(): string | null {
  try {
    const raw = localStorage.getItem(USER_SETTINGS_BLOB_KEY);
    if (!raw) return null;
    const value = (
      JSON.parse(raw) as { appearance?: { locale?: unknown } }
    ).appearance?.locale;
    return typeof value === 'string' && value ? value : null;
  } catch {
    return null;
  }
}

function detectLocale(): string {
  if (!browser) return 'es-CL';
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) return saved;
  } catch {
    /* localStorage unavailable (private mode) — fall through */
  }
  // Fall back to the synced blob — it survives a cleared device cache and is
  // re-seeded from the server on the next hydrate (#2568).
  const synced = blobLocale();
  if (synced) return synced;
  // Default to 'es-CL' since the UI is primarily in Spanish (#560).
  // Browser language detection is intentionally disabled until the i18n
  // migration (#572) is complete — otherwise the combobox shows "English"
  // while the UI remains in Spanish, which is confusing.
  return 'es-CL';
}

export const locale = writable<string>(detectLocale());

// Keep <html lang> in sync with the selected locale (WCAG 3.1.1, #1269).
// app.html ships a static lang="es"; this subscription updates it on load and
// whenever the user changes the locale.
if (browser) {
  locale.subscribe((value) => {
    document.documentElement.lang = value;
  });

  // Remote blob → live store (#2568): when the hydrate/reconcile merge brings
  // in a different `appearance.locale`, adopt it into the store + device
  // cache WITHOUT re-patching the blob (it already carries the value —
  // re-writing would only schedule a no-op PUT). The event detail is the
  // merged UserSettings blob — typed locally to avoid the import (see the
  // module-hygiene note above).
  window.addEventListener(USER_SETTINGS_APPLIED_EVENT, (e) => {
    const remote = (
      (e as CustomEvent<{ appearance?: { locale?: unknown } }>).detail
    )?.appearance?.locale;
    if (typeof remote === 'string' && remote && remote !== get(locale)) {
      locale.set(remote);
      try {
        localStorage.setItem(STORAGE_KEY, remote);
      } catch {
        /* ignore persistence errors */
      }
    }
  });
}

export function setLocale(value: string): void {
  locale.set(value);
  if (browser) {
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      /* ignore persistence errors */
    }
    // Mirror into the synced blob so the pref follows the account across
    // devices (#2568). The full tag (e.g. 'es-CL') is preserved — it feeds
    // Intl date/time formatting, not just the svelte-i18n catalog key. The
    // dynamic import resolves in a microtask once userSettings is in the
    // graph (it always is after boot) — fast enough for a settings write.
    void import('$lib/utils/userSettings')
      .then(({ patchUserSettings }) => {
        if (typeof patchUserSettings === 'function') {
          patchUserSettings({ appearance: { locale: value } });
        }
      })
      .catch(() => {
        /* sync is best-effort — the device cache above already holds the pref */
      });
  }
}

/** Synchronous accessor for use in non-reactive `.ts` utilities. */
export function getLocale(): string {
  let value = detectLocale();
  const unsub = locale.subscribe((v) => (value = v));
  unsub();
  return value;
}
