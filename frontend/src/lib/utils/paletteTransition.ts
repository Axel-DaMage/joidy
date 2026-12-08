// Palette application layer (#1820): writes resolved `--token` maps onto
// `documentElement`, animating the swap between palettes.
//
// Two animation paths, both driven by the motion system:
//   1. Registered custom properties (`@property`/`CSS.registerProperty`,
//       syntax `<color>`) interpolate natively — the transition declarations
//       live on `html` in app.css and use `--t-slow`/`--ease-out`.
//   2. Fallback JS interpolation (rAF + mixHex + cubicOut ≈ --ease-out,
//       duration read from the live `--t-slow` token) for engines without
//       registered-custom-property support.
// `prefers-reduced-motion` collapses both paths to an instant swap — the
// CSS path via the global `* { transition-duration: 0.01ms }` media rule,
// the JS path by skipping the loop entirely.

import { browser } from '$app/env';
import { cubicOut } from 'svelte/easing';
import { prefersReducedMotion } from './motion';

const HEX_RE = /^#[0-9a-fA-F]{6}$/;
const SNAP_KEY = 'joidy-palette-snapshot';

let propsRegistered = false;
let transitionsSupported: boolean | null = null;

/** True when the engine can interpolate registered custom properties
 *  natively (`@property` + CSS transitions on `--*` tokens). */
export function supportsPaletteTransitions(): boolean {
  if (transitionsSupported === null) {
    transitionsSupported =
      browser &&
      typeof CSS !== 'undefined' &&
      typeof CSS.registerProperty === 'function';
  }
  return transitionsSupported;
}

/**
 * Register every animatable palette token as `<color>` so the `html`
 * transition rule in app.css interpolates them on write. Idempotent;
 * registration failures (already registered, unsupported syntax) are
 * ignored — the token simply swaps discretely.
 */
export function registerPaletteProperties(tokens: string[]): void {
  if (propsRegistered || !supportsPaletteTransitions()) return;
  for (const name of tokens) {
    try {
      CSS.registerProperty({ name, syntax: '<color>', inherits: true, initialValue: '#000000' });
    } catch {
      /* already registered or unsupported — discrete swap */
    }
  }
  propsRegistered = true;
}

function hexToRgb(hex: string): [number, number, number] {
  return [
    parseInt(hex.slice(1, 3), 16),
    parseInt(hex.slice(3, 5), 16),
    parseInt(hex.slice(5, 7), 16),
  ];
}

function rgbToHex(rgb: [number, number, number]): string {
  const toHex = (n: number) =>
    Math.max(0, Math.min(255, Math.round(n)))
      .toString(16)
      .padStart(2, '0');
  return `#${toHex(rgb[0])}${toHex(rgb[1])}${toHex(rgb[2])}`;
}

function mixHex(a: string, b: string, t: number): string {
  const [r1, g1, b1] = hexToRgb(a);
  const [r2, g2, b2] = hexToRgb(b);
  return rgbToHex([r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t]);
}

/** Palette swap duration — the live `--t-slow` token, per the motion system. */
function transitionDurationMs(el: HTMLElement): number {
  const raw = getComputedStyle(el).getPropertyValue('--t-slow').trim();
  const ms = parseFloat(raw);
  return Number.isFinite(ms) && ms > 0 ? ms : 120;
}

let lerpRaf = 0;

function cancelLerp() {
  if (lerpRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(lerpRaf);
  lerpRaf = 0;
}

function writeTokens(el: HTMLElement, tokens: Record<string, string>): void {
  for (const [token, value] of Object.entries(tokens)) {
    el.style.setProperty(token, value);
  }
}

/**
 * Apply a full `--token` map. With registered-property support every write
 * is interpolated by the `html` transition rule; otherwise the JS fallback
 * lerps each hex token over `--t-slow`. Non-color tokens (--primary-rgb,
 * --accent-gradient) follow the interpolated colors each frame in the JS
 * path and swap discretely otherwise. Reduced motion / `animate: false` →
 * instant swap. Returns a cancel function for the JS fallback.
 */
export function applyPaletteTokens(
  tokens: Record<string, string>,
  { animate = true }: { animate?: boolean } = {}
): () => void {
  if (!browser) return () => {};
  const el = document.documentElement;
  cancelLerp();

  const animated =
    animate &&
    !prefersReducedMotion() &&
    !supportsPaletteTransitions() &&
    typeof requestAnimationFrame === 'function';

  if (!animated) {
    writeTokens(el, tokens);
    return () => {};
  }

  // JS interpolation fallback — source values come from the inline styles
  // previous applies left on the element (all our writes are #hex; anything
  // else — first run, rgb() — jumps straight to target).
  const pairs: { token: string; from: [number, number, number]; to: [number, number, number] }[] = [];
  for (const [token, to] of Object.entries(tokens)) {
    if (!HEX_RE.test(to)) continue;
    const from = el.style.getPropertyValue(token).trim();
    if (!HEX_RE.test(from) || from === to) continue;
    pairs.push({ token, from: hexToRgb(from), to: hexToRgb(to) });
  }
  if (!pairs.length) {
    writeTokens(el, tokens);
    return () => {};
  }

  const duration = transitionDurationMs(el);
  const start = performance.now();
  const frame = (now: number) => {
    const p = Math.min(1, (now - start) / duration);
    const t = cubicOut(p);
    const lerped: Record<string, string> = {};
    for (const { token, from, to } of pairs) {
      lerped[token] = mixHex(rgbToHex(from), rgbToHex(to), t);
    }
    // Follow tokens keep their derivations live through the swap.
    if (tokens['--primary-rgb'] && lerped['--accent']) {
      lerped['--primary-rgb'] = hexToRgb(lerped['--accent']).join(', ');
    }
    if (tokens['--accent-gradient']) {
      const g = [lerped['--xp'], lerped['--xp-2'], lerped['--xp-3']].filter(
        (c): c is string => typeof c === 'string'
      );
      if (g.length === 3) {
        lerped['--accent-gradient'] = `linear-gradient(to right, ${g.join(', ')})`;
      }
    }
    writeTokens(el, lerped);
    if (p < 1) {
      lerpRaf = requestAnimationFrame(frame);
    } else {
      lerpRaf = 0;
      writeTokens(el, tokens); // land exactly on target
    }
  };
  lerpRaf = requestAnimationFrame(frame);
  return cancelLerp;
}

/**
 * Persist the last applied resolved palette (theme + full token map) so the
 * anti-FOUC bootstrap in app.html can repaint it before first paint —
 * the snapshot is a render cache, never a source of truth.
 */
export function persistPaletteSnapshot(theme: string, tokens: Record<string, string>): void {
  if (!browser) return;
  try {
    localStorage.setItem(SNAP_KEY, JSON.stringify({ theme, tokens }));
  } catch {
    /* storage full/blocked — next load just falls back to defaults */
  }
}
