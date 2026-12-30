import { init, addMessages, register, locale as svelteI18nLocale } from 'svelte-i18n';
import { get } from 'svelte/store';
import { browser } from '$app/env';
import { locale as localeStore } from '$lib/stores/locale';
import {
  LOCALE_REGISTRY,
  type LocaleCatalog,
  type LocaleManifestEntry,
} from '../locales/registry';

export { LOCALE_REGISTRY };
export type { LocaleCatalog, LocaleManifestEntry };

/** Union of every registered locale code ('es' | 'en' | …). */
export type SupportedLocale = (typeof LOCALE_REGISTRY)[number]['code'];

/** Registry-derived list of supported locale codes — the single source of
 *  truth replaces the previously hardcoded array (#2568). */
export const SUPPORTED_LOCALES: readonly SupportedLocale[] = LOCALE_REGISTRY.map(
  (entry) => entry.code
);

const manifestEntries = LOCALE_REGISTRY as readonly LocaleManifestEntry[];

/** Fallback/default locale — the registry entry flagged `default: true`
 *  (first entry as a degenerate safety net). */
export const DEFAULT_LOCALE: SupportedLocale = (
  manifestEntries.find((entry) => entry.default === true) ?? LOCALE_REGISTRY[0]
).code as SupportedLocale;

/** Options for the Settings → Appearance language picker (#370) — derived
 *  from the registry so a new locale needs no markup edits (#2568). */
export const LANGUAGE_OPTIONS: readonly { value: SupportedLocale; label: string }[] =
  LOCALE_REGISTRY.map((entry) => ({ value: entry.code, label: entry.label }));

const entryByCode = new Map<string, LocaleManifestEntry>(
  manifestEntries.map((entry) => [entry.code, entry])
);

/** Normalize a BCP-47-ish tag for matching: trim, lowercase, '_' → '-'. */
function normalizeTag(raw: string): string {
  return raw.trim().toLowerCase().replace(/_/g, '-');
}

/**
 * Resolve a full BCP-47 tag ('pt-BR', 'zh-Hant-TW', 'en_GB') to the best
 * supported locale via right-to-left subtag truncation — the Unicode
 * "lookup" matching strategy (#2568):
 *
 *   'pt-BR'     → 'pt'      (until a divergent 'pt-BR' catalog is registered)
 *   'zh-Hant-TW'→ 'zh-Hant' (variant catalogs win over the base when present)
 *   'en-GB'     → 'en'
 *
 * Matching is case-insensitive; the returned value is the registry's own
 * spelling. Returns `null` when no prefix matches — callers decide the
 * fallback (keeps the function testable against arbitrary locale sets).
 */
export function resolveLocale(
  raw: string,
  supported: readonly string[] = SUPPORTED_LOCALES
): string | null {
  const byTag = new Map(supported.map((code) => [code.toLowerCase(), code]));
  let tag = normalizeTag(raw);
  while (tag) {
    const hit = byTag.get(tag);
    if (hit) return hit;
    const cut = tag.lastIndexOf('-');
    tag = cut > 0 ? tag.slice(0, cut) : '';
  }
  return null;
}

/**
 * Map a full BCP-47 locale (e.g. "es-CL", "en-US") to one of the supported
 * svelte-i18n locale keys. Falls back to {@link DEFAULT_LOCALE} when no match.
 */
export function mapToSupportedLocale(raw: string): SupportedLocale {
  return (resolveLocale(raw) as SupportedLocale | null) ?? DEFAULT_LOCALE;
}

let initialized = false;

/**
 * Initialize svelte-i18n with the registry catalogs and sync it with the
 * existing `stores/locale` store (which handles detection + persistence).
 *
 * Eager entries are bundled via `addMessages`; lazy entries are `register`ed
 * as loaders — svelte-i18n fetches the code-split chunk the first time the
 * locale activates, so the entry bundle never grows per-locale (#2568).
 *
 * Must be called once at app start (e.g. from the root layout). Subsequent
 * calls are no-ops. Changing the locale via `setLocale()` from `stores/locale`
 * automatically propagates to svelte-i18n through the subscription set up here.
 */
export function initI18n(): void {
  if (initialized) return;
  initialized = true;

  for (const entry of manifestEntries) {
    if (entry.catalog) {
      addMessages(entry.code, entry.catalog);
    } else if (entry.loader) {
      register(entry.code, entry.loader);
    }
  }

  init({
    fallbackLocale: DEFAULT_LOCALE,
    initialLocale: mapToSupportedLocale(get(localeStore)),
  });

  // Keep svelte-i18n's locale in sync with the app locale store. The store
  // holds the full BCP-47 tag (e.g. "es-CL") for Intl date/time formatting,
  // while svelte-i18n only needs the registered catalog key ("es"). The
  // store→locale.set() propagation is also what triggers the lazy loader on
  // first switch — preloading every catalog is deliberately NOT done.
  localeStore.subscribe((fullLocale) => {
    const mapped = mapToSupportedLocale(fullLocale);
    svelteI18nLocale.set(mapped);
    if (browser) {
      // RTL readiness (#2568): the manifest already carries `dir` — flipping
      // a future RTL locale in only requires the registry entry plus the
      // CSS logical-properties audit in frontend/src/locales/README.md.
      document.documentElement.dir = entryByCode.get(mapped)?.dir ?? 'ltr';
    }
  });
}
