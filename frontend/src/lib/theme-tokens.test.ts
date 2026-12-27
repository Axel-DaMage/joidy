import { describe, it, expect, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { contrastRatio, derivePalette, mixHex, MIN_CONTRAST_TEXT } from '$lib/stores/settings';
import { PALETTE_PRESETS } from '$lib/utils/palettes';

const sources = import.meta.glob('/src/**/*.svelte', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>;

function rules(source: string): { selector: string; body: string }[] {
  const css = [...source.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)]
    .map((m) => m[1].replace(/\/\*[\s\S]*?\*\//g, ''))
    .join('\n');
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({
    selector: m[1].trim(),
    body: m[2],
  }));
}

const allRules = Object.entries(sources).flatMap(([file, source]) =>
  rules(source).map((rule) => ({ file, ...rule }))
);

const SEMANTIC_HEX = /#(ef4444|fbbf24|d9534f|e08c3a|238636|ff5555)\b/i;
const THEMED_BACKGROUND = /background(-color)?:\s*var\(--(accent|xp|error|success)\b/;
const LITERAL_TEXT = /(^|[\s;])color:\s*(#[0-9a-f]{3,8}|white|black)\b/i;

describe('component styles use theme tokens (#2051)', () => {
  it('finds component styles', () => {
    expect(allRules.length).toBeGreaterThan(100);
  });

  it('has no semantic hex outside var() fallbacks', () => {
    const offenders = allRules
      .filter(({ body }) => SEMANTIC_HEX.test(body.replace(/var\(--[\w-]+,\s*#[0-9a-f]+\)/gi, '')))
      .map(({ file, selector }) => `${file} ${selector}`);
    expect(offenders).toEqual([]);
  });

  it('has no literal text color on accent or semantic backgrounds', () => {
    const offenders = allRules
      .filter(({ body }) => THEMED_BACKGROUND.test(body) && LITERAL_TEXT.test(body))
      .map(({ file, selector }) => `${file} ${selector}`);
    expect(offenders).toEqual([]);
  });
});

describe('token pairs used by components meet WCAG 1.4.3 (#2051)', () => {
  const accents = ['#c8a96e', '#fff3b0', '#ffffff', '#ffd1dc', '#000000', '#0000ff', '#7a7a7a'];
  const cases = PALETTE_PRESETS.flatMap((preset) =>
    (['dark', 'light'] as const).flatMap((theme) =>
      accents.map((accent) => ({ id: preset.id, theme, accent, v: preset[theme] }))
    )
  );

  it.each(cases)('$id $theme with accent $accent', ({ theme, accent, v }) => {
    const p = derivePalette([accent], theme, { bg: v.bg, surface: v.surface, text: v.textPrimary });
    expect(contrastRatio(p['--xp-contrast-text'], p['--accent'])).toBeGreaterThanOrEqual(
      MIN_CONTRAST_TEXT
    );
    for (const token of ['--error', '--warning', '--success', '--xp-text']) {
      const onTint = mixHex(p[token], v.textPrimary, 0.4);
      for (const tint of [p[token], v.textMuted]) {
        expect(contrastRatio(onTint, mixHex(v.surface, tint, 0.15))).toBeGreaterThanOrEqual(
          MIN_CONTRAST_TEXT
        );
      }
    }
    for (const token of ['--error', '--success']) {
      expect(contrastRatio(v.surface, p[token])).toBeGreaterThanOrEqual(MIN_CONTRAST_TEXT);
    }
  });
});
