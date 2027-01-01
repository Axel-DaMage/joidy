import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC_DIR = resolve(import.meta.dirname, '../..');

function readSrc(relPath: string): string {
  return readFileSync(resolve(SRC_DIR, relPath), 'utf8');
}

function extractMediaBlock(css: string, query: string): string {
  const start = css.indexOf(query);
  if (start === -1) return '';
  const openBrace = css.indexOf('{', start);
  if (openBrace === -1) return '';
  let depth = 0;
  for (let i = openBrace; i < css.length; i++) {
    if (css[i] === '{') depth++;
    else if (css[i] === '}') {
      depth--;
      if (depth === 0) return css.slice(openBrace + 1, i);
    }
  }
  return '';
}

function readPxProp(block: string, selector: string, prop: string): number | null {
  const escapedSelector = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const ruleRe = new RegExp(`${escapedSelector}\\s*\\{([^}]*)\\}`, 'm');
  const ruleMatch = block.match(ruleRe);
  if (!ruleMatch) return null;
  const propRe = new RegExp(`(?:^|;)\\s*${prop}\\s*:\\s*(\\d+(?:\\.\\d+)?)px`, 'm');
  const propMatch = ruleMatch[1].match(propRe);
  return propMatch ? Number(propMatch[1]) : null;
}

describe('a11y tap targets (#2055)', () => {
  const appCss = readSrc('app.css');
  const githubWidget = readSrc('lib/components/GithubWidget.svelte');
  const moodPicker = readSrc('lib/components/MoodPicker.svelte');

  it('keeps desktop fine-pointer .nav-item density at 36px inside 48px rail', () => {
    expect(readPxProp(appCss, ':root', '--sidebar-w')).toBe(48);
    expect(readPxProp(appCss, '.nav-item', 'width')).toBe(36);
    expect(readPxProp(appCss, '.nav-item', 'height')).toBe(36);
  });

  it('enlarges .nav-item to >=44px on mobile (<=768px) and coarse pointers', () => {
    const mobileBlock = extractMediaBlock(appCss, '@media (max-width: 768px)');
    expect(readPxProp(mobileBlock, '.nav-item', 'width')).toBeGreaterThanOrEqual(44);
    expect(readPxProp(mobileBlock, '.nav-item', 'height')).toBeGreaterThanOrEqual(44);

    const coarseBlock = extractMediaBlock(appCss, '@media (pointer: coarse)');
    const coarseNavW = readPxProp(coarseBlock, '.nav-item', 'width');
    const coarseNavH = readPxProp(coarseBlock, '.nav-item', 'height');
    const coarseRailW = readPxProp(coarseBlock, ':root', '--sidebar-w');
    expect(coarseNavW).toBeGreaterThanOrEqual(44);
    expect(coarseNavH).toBeGreaterThanOrEqual(44);
    expect(coarseRailW).toBeGreaterThanOrEqual((coarseNavW ?? 44) + 8);

    const landscapeBlock = extractMediaBlock(
      appCss,
      '@media (max-height: 500px) and (orientation: landscape)'
    );
    expect(landscapeBlock).not.toContain('overflow-y: auto');
    expect(appCss).toContain('@media (pointer: coarse) and (min-width: 769px)');
  });

  it('enlarges .btn-icon to >=36px desktop and >=44px on coarse pointers', () => {
    expect(readPxProp(appCss, '.btn-icon', 'width')).toBeGreaterThanOrEqual(36);
    expect(readPxProp(appCss, '.btn-icon', 'height')).toBeGreaterThanOrEqual(36);

    const coarseBlock = extractMediaBlock(appCss, '@media (pointer: coarse)');
    expect(readPxProp(coarseBlock, '.btn-icon', 'width')).toBeGreaterThanOrEqual(44);
    expect(readPxProp(coarseBlock, '.btn-icon', 'height')).toBeGreaterThanOrEqual(44);
  });

  it('keeps GithubWidget .gh-icon-btn >=28px visual with a ::before overlay, >=44px on coarse pointers', () => {
    expect(readPxProp(githubWidget, '.gh-icon-btn', 'width')).toBeGreaterThanOrEqual(28);
    expect(readPxProp(githubWidget, '.gh-icon-btn', 'height')).toBeGreaterThanOrEqual(28);

    // The >=40px hit area survives as a transparent ::before overlay (#2288).
    const overlay = githubWidget.match(/\.gh-icon-btn::before\s*\{([^}]*)\}/);
    expect(overlay).not.toBeNull();
    expect(overlay?.[1]).toMatch(/inset:\s*-\d+px/);

    const coarseBlock = extractMediaBlock(githubWidget, '@media (pointer: coarse)');
    expect(readPxProp(coarseBlock, '.gh-icon-btn', 'width')).toBeGreaterThanOrEqual(44);
    expect(readPxProp(coarseBlock, '.gh-icon-btn', 'height')).toBeGreaterThanOrEqual(44);
  });

  it('enlarges MoodPicker .mood-btn to >=36px desktop and >=44px on coarse pointers', () => {
    expect(readPxProp(moodPicker, '.mood-btn', 'width')).toBeGreaterThanOrEqual(36);
    expect(readPxProp(moodPicker, '.mood-btn', 'height')).toBeGreaterThanOrEqual(36);

    const coarseBlock = extractMediaBlock(moodPicker, '@media (pointer: coarse)');
    expect(readPxProp(coarseBlock, '.mood-btn', 'width')).toBeGreaterThanOrEqual(44);
    expect(readPxProp(coarseBlock, '.mood-btn', 'height')).toBeGreaterThanOrEqual(44);
  });
});
