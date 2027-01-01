import { describe, expect, it } from 'vitest';
import {
  DEFAULT_LOCALE,
  LANGUAGE_OPTIONS,
  LOCALE_REGISTRY,
  mapToSupportedLocale,
  resolveLocale,
  SUPPORTED_LOCALES,
  type LocaleManifestEntry,
} from './i18n';

const registryEntries = LOCALE_REGISTRY as readonly LocaleManifestEntry[];

describe('resolveLocale — region/script variant strategy (#2568)', () => {
  const supported = ['es', 'en'] as const;

  it('maps full BCP-47 tags onto their base catalog', () => {
    expect(resolveLocale('es-CL', supported)).toBe('es');
    expect(resolveLocale('en-US', supported)).toBe('en');
    expect(resolveLocale('en-GB', supported)).toBe('en');
    expect(resolveLocale('es-419', supported)).toBe('es');
  });

  it('truncates right-to-left until a registered code matches', () => {
    // 'zh-Hant-TW' → 'zh-Hant' → 'zh': with only the base registered the
    // request collapses to it; once the variant lands it wins instead.
    expect(resolveLocale('zh-Hant-TW', ['zh'])).toBe('zh');
    expect(resolveLocale('zh-Hant-TW', ['zh', 'zh-Hant'])).toBe('zh-Hant');
    expect(resolveLocale('pt-BR', ['pt'])).toBe('pt');
    expect(resolveLocale('pt-BR', ['pt', 'pt-BR'])).toBe('pt-BR');
  });

  it('is case-insensitive and accepts underscores', () => {
    expect(resolveLocale('EN-US', supported)).toBe('en');
    expect(resolveLocale('en_us', supported)).toBe('en');
    expect(resolveLocale('Es', supported)).toBe('es');
    expect(resolveLocale(' en ', supported)).toBe('en');
  });

  it('returns null when nothing matches', () => {
    expect(resolveLocale('fr-FR', supported)).toBeNull();
    expect(resolveLocale('pt-BR', supported)).toBeNull();
    expect(resolveLocale('', supported)).toBeNull();
    expect(resolveLocale('---', supported)).toBeNull();
  });

  it('preserves the registry spelling, not the requested casing', () => {
    expect(resolveLocale('EN-gb', ['en-GB'])).toBe('en-GB');
  });
});

describe('mapToSupportedLocale', () => {
  it('maps region variants to the base catalog', () => {
    expect(mapToSupportedLocale('es-CL')).toBe('es');
    expect(mapToSupportedLocale('es-MX')).toBe('es');
    expect(mapToSupportedLocale('en-US')).toBe('en');
    expect(mapToSupportedLocale('en-GB')).toBe('en');
    expect(mapToSupportedLocale('pt-BR')).toBe('pt');
    expect(mapToSupportedLocale('fr-FR')).toBe('fr');
    expect(mapToSupportedLocale('de-AT')).toBe('de');
  });

  it('falls back to DEFAULT_LOCALE for unsupported tags', () => {
    expect(mapToSupportedLocale('ar-SA')).toBe(DEFAULT_LOCALE);
    expect(mapToSupportedLocale('sv')).toBe(DEFAULT_LOCALE);
    expect(mapToSupportedLocale('')).toBe(DEFAULT_LOCALE);
  });
});

describe('locale registry (#2568)', () => {
  it('drives SUPPORTED_LOCALES', () => {
    expect([...SUPPORTED_LOCALES]).toEqual(registryEntries.map((e) => e.code));
  });

  it('has exactly one default entry that is a supported locale', () => {
    const defaults = registryEntries.filter((e) => e.default === true);
    expect(defaults).toHaveLength(1);
    expect(DEFAULT_LOCALE).toBe(defaults[0].code);
    expect(SUPPORTED_LOCALES).toContain(DEFAULT_LOCALE);
  });

  it('declares exactly one catalog source per entry', () => {
    for (const entry of registryEntries) {
      const sources = [entry.catalog !== undefined, entry.loader !== undefined].filter(
        Boolean
      );
      expect(sources, `locale '${entry.code}' must set exactly one of catalog/loader`)
        .toHaveLength(1);
    }
  });

  it('uses BCP-47 codes without underscores', () => {
    for (const entry of registryEntries) {
      expect(entry.code).toMatch(/^[a-zA-Z]+(-[a-zA-Z0-9]+)*$/);
    }
  });

  it('drives the language picker options', () => {
    expect(LANGUAGE_OPTIONS.map((o) => o.value)).toEqual([...SUPPORTED_LOCALES]);
    for (const option of LANGUAGE_OPTIONS) {
      expect(option.label.trim()).not.toBe('');
    }
  });
});
