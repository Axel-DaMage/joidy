/**
 * Locale registry — single source of truth for supported UI locales (#2568).
 *
 * Adding a locale:
 *   1. Drop `frontend/src/locales/<code>/common.json` next to `es/` and `en/`
 *      with the same flattened key set (parity is CI-gated by
 *      `scripts/check_i18n.py` and `scripts/check_docs.py`).
 *   2. Add one entry to {@link LOCALE_REGISTRY} below.
 *
 *   Nothing else: `SUPPORTED_LOCALES`, `DEFAULT_LOCALE`, `LANGUAGE_OPTIONS`
 *   and the Settings → Appearance picker all derive from this list.
 *
 * Catalog loading — exactly one of `catalog` / `loader` per entry:
 *   - `catalog` (static import) bundles the catalog into the entry chunk —
 *     reserved for boot-critical locales so first paint never flashes raw
 *     keys. Keep this list minimal: every eager locale grows the bundle.
 *   - `loader` (dynamic `import()`) code-splits the catalog into its own
 *     chunk; svelte-i18n's `register()` fetches it the first time the locale
 *     activates and caches it afterwards. The default for new locales —
 *     the entry bundle must not grow per-locale.
 *
 * Region/script variants: catalogs register under their base BCP-47 subtag
 * (`pt`, `zh`, `en`) until a variant pair actually diverges (`pt-BR` vs
 * `pt-PT`, `zh-Hans` vs `zh-Hant`, `en-US` vs `en-GB`). `resolveLocale()` in
 * `$lib/i18n` truncates the requested tag right-to-left until it hits a
 * registered code, so `pt-BR` → `pt` today and → `pt-BR` the day that
 * variant lands — no call-site changes. See ./README.md.
 */
import esCommon from './es/common.json';
import enCommon from './en/common.json';

/** Decoded `common.json` message tree consumed by svelte-i18n. */
export type LocaleCatalog = typeof esCommon;

export interface LocaleManifestEntry {
  /** BCP-47 tag the catalog registers under — base subtag by convention;
   *  region/script variants only where divergence justifies a catalog. */
  readonly code: string;
  /** Language endonym shown in the Settings → Appearance picker. */
  readonly label: string;
  /** Text direction. 'rtl' is reserved — enabling an RTL locale also
   *  requires the CSS logical-properties audit in ./README.md (#2568). */
  readonly dir?: 'ltr' | 'rtl';
  /** Marks the fallback/default locale. Exactly one entry must set it. */
  readonly default?: boolean;
  /** Eager catalog bundled into the entry chunk (boot locales only). */
  readonly catalog?: LocaleCatalog;
  /** Lazy catalog loader — code-split, fetched on first activation. */
  readonly loader?: () => Promise<LocaleCatalog | { default: LocaleCatalog }>;
}

export const LOCALE_REGISTRY = [
  { code: 'es', label: 'Español', default: true, catalog: esCommon },
  { code: 'en', label: 'English', catalog: enCommon },
  // New locales go here — lazy by default:
  { code: 'pt', label: 'Português (Brasil)', loader: () => import('./pt/common.json') },
  { code: 'fr', label: 'Français', loader: () => import('./fr/common.json') },
  { code: 'de', label: 'Deutsch', loader: () => import('./de/common.json') },
  { code: 'it', label: 'Italiano', loader: () => import('./it/common.json') },
  { code: 'nl', label: 'Nederlands', loader: () => import('./nl/common.json') },
  { code: 'ja', label: '日本語', loader: () => import('./ja/common.json') },
  { code: 'zh', label: '简体中文', loader: () => import('./zh/common.json') },
  { code: 'ko', label: '한국어', loader: () => import('./ko/common.json') },
  { code: 'pl', label: 'Polski', loader: () => import('./pl/common.json') },
  { code: 'ru', label: 'Русский', loader: () => import('./ru/common.json') },
] as const satisfies readonly LocaleManifestEntry[];
