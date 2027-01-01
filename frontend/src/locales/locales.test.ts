import { globSync, readFileSync } from 'node:fs';
import { basename, dirname } from 'node:path';
import { parse } from 'svelte/compiler';
import { describe, expect, it } from 'vitest';

type Catalog = { [key: string]: string | string[] | Catalog };

function flatten(catalog: Catalog, prefix = ''): string[] {
  return Object.entries(catalog).flatMap(([key, value]) =>
    typeof value === 'object' && !Array.isArray(value)
      ? flatten(value, `${prefix}${key}.`)
      : [`${prefix}${key}`]
  );
}

const SPANISH_CHARS = /[áéíóúñ¿¡]/i;
const ALLOWED = new Set(['Español']);

function hardcodedSpanish(file: string): string[] {
  const found: string[] = [];
  const visit = (node: unknown): void => {
    if (Array.isArray(node)) return node.forEach(visit);
    if (!node || typeof node !== 'object') return;
    const n = node as Record<string, unknown>;
    if (n.type === 'StyleSheet') return;
    // Logger output is for developers, not for the UI.
    if (n.type === 'CallExpression') {
      const callee = n.callee as { object?: { name?: string } };
      if (callee.object?.name === 'logger') return;
    }
    const text =
      n.type === 'Text'
        ? n.data
        : n.type === 'Literal'
          ? n.value
          : n.type === 'TemplateElement'
            ? (n.value as { cooked: string }).cooked
            : null;
    if (typeof text === 'string' && SPANISH_CHARS.test(text) && !ALLOWED.has(text.trim())) {
      found.push(`${file}: ${text.trim()}`);
    }
    for (const [key, value] of Object.entries(n)) {
      if (key !== 'metadata' && !/comments/i.test(key)) visit(value);
    }
  };
  visit(parse(readFileSync(file, 'utf8'), { modern: true }));
  return found;
}

describe('locale catalogs', () => {
  // Generalized from the en/es pair (#2000) to every locale dir + every
  // catalog file name (#2568): any `src/locales/<locale>/<name>.json` must
  // define the identical flattened key set across locales — same contract
  // as scripts/check_i18n.py's parity gate.
  it('every catalog file defines identical keys across locales', () => {
    const files = globSync('src/locales/*/*.json').sort();
    expect(files.length).toBeGreaterThan(0);

    const byFileName = new Map<string, string[]>();
    for (const file of files) {
      const name = basename(file);
      byFileName.set(name, [...(byFileName.get(name) ?? []), file]);
    }

    for (const [name, paths] of byFileName) {
      const perLocale = paths.map((p) => ({
        locale: basename(dirname(p)),
        keys: flatten(JSON.parse(readFileSync(p, 'utf8')) as Catalog).sort(),
      }));
      const ref = perLocale[0];
      for (const { locale, keys } of perLocale.slice(1)) {
        expect(keys, `${name}: ${locale}/ keys must match ${ref.locale}/`).toEqual(ref.keys);
      }
    }
  });

  // Parses every .svelte file with the compiler — needs headroom beyond the
  // 5s default under CI/loaded-host conditions (#2524).
  it('components do not hardcode Spanish text (#2052)', { timeout: 60_000 }, () => {
    const files = globSync('src/**/*.svelte').filter((f) => !f.includes('__stubs__'));
    expect(files.length).toBeGreaterThan(0);
    expect(files.flatMap(hardcodedSpanish)).toEqual([]);
  });
});
