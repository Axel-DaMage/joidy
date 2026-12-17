import { describe, it, expect, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import {
  PALETTE_PRESETS,
  DEFAULT_PRESET_ID,
  DEFAULT_TIME_SLOTS,
  TIME_SLOT_IDS,
  getPalettePreset,
  isPalettePresetId,
  paletteVariantTokens,
  normalizePalettePrefs,
  resolvePalette,
} from './palettes';
import {
  contrastRatio,
  derivePalette,
  accentColors,
  themeMode,
  MIN_CONTRAST_UI,
  MIN_CONTRAST_TEXT,
} from '$lib/stores/settings';
import {
  initPalettes,
  palettePrefs,
  palettePreview,
  paletteResolution,
  previewPalette,
  cancelPalettePreview,
  commitPalettePreview,
  selectPalettePreset,
  setPaletteSwitchMode,
  setTimeSlot,
  setWeekdaySlot,
  toggleRotatePoolPreset,
  resetAccentsToPreset,
  syncPalettesFromSettings,
} from '$lib/stores/palettes';
import { loadUserSettings } from './userSettings';

// ── Preset data ─────────────────────────────────────────────────────────────

const SURFACE_TOKENS = [
  '--bg',
  '--surface',
  '--elevated',
  '--hover',
  '--border',
  '--border-light',
  '--text-primary',
  '--text-secondary',
  '--text-muted',
  '--text-disabled',
];

describe('palette presets — data integrity (#1820)', () => {
  it('ships at least 6 selectable presets', () => {
    expect(PALETTE_PRESETS.length).toBeGreaterThanOrEqual(6);
    expect(new Set(PALETTE_PRESETS.map((p) => p.id)).size).toBe(PALETTE_PRESETS.length);
  });

  it('every variant emits the full surface token map as hex colors', () => {
    for (const preset of PALETTE_PRESETS) {
      for (const theme of ['dark', 'light'] as const) {
        const tokens = paletteVariantTokens(preset[theme]);
        for (const token of SURFACE_TOKENS) {
          expect(tokens[token], `${preset.id}/${theme} ${token}`).toMatch(/^#[0-9a-fA-F]{6}$/);
        }
      }
    }
  });

  it('isPalettePresetId accepts only shipped ids', () => {
    expect(isPalettePresetId('joidy')).toBe(true);
    expect(isPalettePresetId('nope')).toBe(false);
    expect(isPalettePresetId(42)).toBe(false);
    expect(getPalettePreset('nope').id).toBe(DEFAULT_PRESET_ID);
  });
});

describe('palette presets — contrast floors (#1820)', () => {
  // WCAG floors from lib/stores/settings.ts: 4.5:1 text-adjacent, 3:1 UI.
  for (const preset of PALETTE_PRESETS) {
    for (const theme of ['dark', 'light'] as const) {
      const v = preset[theme];
      it(`${preset.id}/${theme} passes text + accent floors`, () => {
        expect(contrastRatio(v.textPrimary, v.bg)).toBeGreaterThanOrEqual(MIN_CONTRAST_TEXT);
        expect(contrastRatio(v.textSecondary, v.bg)).toBeGreaterThanOrEqual(MIN_CONTRAST_TEXT);
        expect(contrastRatio(v.textMuted, v.bg)).toBeGreaterThanOrEqual(MIN_CONTRAST_UI);
        // The curated trios clear the UI floor *raw* — derivePalette() would
        // floor them anyway, but presets should not rely on the correction.
        for (const accent of v.accents) {
          expect(contrastRatio(accent, v.surface), accent).toBeGreaterThanOrEqual(
            MIN_CONTRAST_UI
          );
        }
        // And the derived accent layer (semantic + charts) keeps its floors
        // against the preset's own surfaces (the engine passes these to
        // derivePalette — floors are computed vs the tinted bg, not #000/#fff).
        const derived = derivePalette(v.accents, theme, {
          bg: v.bg,
          surface: v.surface,
          text: v.textPrimary,
        });
        for (const token of ['--xp', '--xp-2', '--xp-3', '--accent-contrast', '--chart-1', '--chart-4']) {
          expect(contrastRatio(derived[token], v.surface), token).toBeGreaterThanOrEqual(
            MIN_CONTRAST_UI
          );
        }
        for (const token of ['--xp-text', '--xp-2-text', '--xp-3-text']) {
          expect(contrastRatio(derived[token], v.bg), token).toBeGreaterThanOrEqual(
            MIN_CONTRAST_TEXT
          );
        }
      });
    }
  }
});

// ── Prefs normalization ─────────────────────────────────────────────────────

describe('normalizePalettePrefs (#1820)', () => {
  it('returns defaults for empty/garbage input', () => {
    for (const raw of [undefined, null, 'x', 42, { presetId: 'nope', switchMode: 'nope' }]) {
      const p = normalizePalettePrefs(raw);
      expect(p.presetId).toBe(DEFAULT_PRESET_ID);
      expect(p.switchMode).toBe('fixed');
      expect(p.customAccents).toBeUndefined();
      expect(p.rotatePool).toEqual([]);
      expect(p.weekdayMap).toEqual({});
      for (const id of TIME_SLOT_IDS) expect(p.timeSlots[id]).toEqual(DEFAULT_TIME_SLOTS[id]);
    }
  });

  it('keeps valid fields and clamps slot hours to 0–23', () => {
    const p = normalizePalettePrefs({
      presetId: 'ocean',
      switchMode: 'time',
      customAccents: true,
      timeSlots: { dawn: { hour: -3, presetId: 'forest', theme: 'dark' } },
      weekdayMap: { 2: { presetId: 'nebula', theme: 'light' }, 9: { presetId: 'ember' }, 3: { presetId: 'bad' } },
      rotatePool: ['ocean', 'bad', 'rose'],
    });
    expect(p.presetId).toBe('ocean');
    expect(p.switchMode).toBe('time');
    expect(p.customAccents).toBe(true);
    expect(p.timeSlots.dawn).toEqual({ hour: 21, presetId: 'forest', theme: 'dark' });
    expect(p.timeSlots.day).toEqual(DEFAULT_TIME_SLOTS.day); // untouched slots default
    expect(p.weekdayMap[2]).toEqual({ presetId: 'nebula', theme: 'light' });
    expect(p.weekdayMap[9]).toBeUndefined(); // out-of-range day dropped
    expect(p.weekdayMap[3]).toBeUndefined(); // unknown preset dropped
    expect(p.rotatePool).toEqual(['ocean', 'rose']);
  });
});

// ── Pure resolution ─────────────────────────────────────────────────────────

function prefs(patch: Record<string, unknown> = {}) {
  return { ...normalizePalettePrefs(undefined), ...patch } as ReturnType<
    typeof normalizePalettePrefs
  >;
}

/** Local Date on the given weekday — 2025-01-05 is a Sunday, so +weekday
 *  keeps getDay() == weekday (0=Sun … 6=Sat). */
function at(hours: number, minutes = 0, weekday = 3): Date {
  const d = new Date(2025, 0, 5 + weekday, hours, minutes);
  return d;
}

describe('resolvePalette (#1820)', () => {
  it('fixed mode returns the picked preset and the base theme', () => {
    const p = prefs({ presetId: 'ocean' });
    expect(resolvePalette(p, { now: at(10), theme: 'dark' })).toEqual({
      presetId: 'ocean',
      theme: 'dark',
    });
  });

  it('system mode follows prefers-color-scheme, falling back to base theme', () => {
    const p = prefs({ presetId: 'ember', switchMode: 'system' });
    expect(resolvePalette(p, { now: at(10), theme: 'dark', systemTheme: 'light' })).toEqual({
      presetId: 'ember',
      theme: 'light',
    });
    expect(resolvePalette(p, { now: at(10), theme: 'dark' })).toEqual({
      presetId: 'ember',
      theme: 'dark',
    });
  });

  it('time mode picks the slot whose start hour has passed', () => {
    const p = prefs({ switchMode: 'time' });
    // Defaults: dawn 06 → rose/light, day 09 → ocean/light,
    // dusk 18 → ember/dark, night 21 → nebula/dark.
    expect(resolvePalette(p, { now: at(7), theme: 'dark' })).toEqual({
      presetId: 'rose',
      theme: 'light',
    });
    expect(resolvePalette(p, { now: at(12), theme: 'dark' })).toEqual({
      presetId: 'ocean',
      theme: 'light',
    });
    expect(resolvePalette(p, { now: at(19), theme: 'light' })).toEqual({
      presetId: 'ember',
      theme: 'dark',
    });
    expect(resolvePalette(p, { now: at(23), theme: 'light' })).toEqual({
      presetId: 'nebula',
      theme: 'dark',
    });
  });

  it('time mode wraps past midnight to the night slot and honors boundary minutes', () => {
    const p = prefs({ switchMode: 'time' });
    expect(resolvePalette(p, { now: at(0, 30), theme: 'light' }).presetId).toBe('nebula');
    expect(resolvePalette(p, { now: at(5, 59), theme: 'light' }).presetId).toBe('nebula');
    expect(resolvePalette(p, { now: at(6, 0), theme: 'light' }).presetId).toBe('rose');
  });

  it('time mode honors user-edited slot hours', () => {
    const p = prefs({
      switchMode: 'time',
      timeSlots: {
        dawn: { hour: 4, presetId: 'forest', theme: 'light' },
        day: { hour: 10, presetId: 'graphite' },
        dusk: { hour: 17, presetId: 'ember', theme: 'dark' },
        night: { hour: 22, presetId: 'nebula', theme: 'dark' },
      },
    });
    expect(resolvePalette(p, { now: at(9), theme: 'dark' }).presetId).toBe('forest');
    expect(resolvePalette(p, { now: at(10), theme: 'dark' }).presetId).toBe('graphite');
    // slot without an explicit theme follows the base theme
    expect(resolvePalette(p, { now: at(10), theme: 'dark' }).theme).toBe('dark');
  });

  it('weekday mode uses the mapped day and falls back to the fixed preset', () => {
    const p = prefs({
      presetId: 'joidy',
      switchMode: 'weekday',
      weekdayMap: { 3: { presetId: 'ocean', theme: 'light' } },
    });
    expect(resolvePalette(p, { now: at(10, 0, 3), theme: 'dark' })).toEqual({
      presetId: 'ocean',
      theme: 'light',
    });
    expect(resolvePalette(p, { now: at(10, 0, 4), theme: 'dark' })).toEqual({
      presetId: 'joidy',
      theme: 'dark',
    });
  });

  it('rotate mode walks the pool one preset per local day, deterministically', () => {
    const p = prefs({ switchMode: 'rotate', rotatePool: ['ember', 'ocean', 'forest'] });
    const base = new Date(2025, 0, 8);
    const serial = (d: Date) =>
      Math.floor((d.getTime() - d.getTimezoneOffset() * 60_000) / 86_400_000);
    for (let i = 0; i < 9; i++) {
      const now = new Date(base.getTime() + i * 86_400_000);
      const expected = ['ember', 'ocean', 'forest'][serial(now) % 3];
      expect(resolvePalette(p, { now, theme: 'dark' }).presetId).toBe(expected);
    }
    // same day → same palette
    expect(
      resolvePalette(p, { now: new Date(2025, 0, 8, 9), theme: 'dark' }).presetId
    ).toBe(resolvePalette(p, { now: new Date(2025, 0, 8, 23), theme: 'dark' }).presetId);
    // empty pool rotates through every preset
    const all = prefs({ switchMode: 'rotate', rotatePool: [] });
    expect(PALETTE_PRESETS.map((x) => x.id)).toContain(
      resolvePalette(all, { now: base, theme: 'dark' }).presetId
    );
  });
});

// ── Engine (DOM) ────────────────────────────────────────────────────────────

function savedPalette() {
  return loadUserSettings().appearance?.palette;
}

describe('palette engine (#1820)', () => {
  let cleanup: (() => void) | null = null;

  function boot() {
    accentColors.init();
    themeMode.init();
    cleanup = initPalettes();
  }

  function token(name: string): string {
    return document.documentElement.style.getPropertyValue(name).trim();
  }

  // jsdom has no registered-custom-property support → animated applies go
  // through the rAF lerp; give it real time to land on target values.
  const settle = () => new Promise((r) => setTimeout(r, 300));

  afterEach(() => {
    cleanup?.();
    cleanup = null;
    localStorage.clear();
    // Surface/accent tokens left on documentElement leak into the next test.
    for (const name of SURFACE_TOKENS) document.documentElement.style.removeProperty(name);
  });

  it('init applies the default preset instantly and writes the snapshot', () => {
    boot();
    expect(get(paletteResolution)).toEqual({ presetId: 'joidy', theme: 'dark' });
    expect(token('--bg')).toBe('#000000');
    expect(token('--xp')).toBe('#c8a96e'); // default preset accents
    const snap = JSON.parse(localStorage.getItem('joidy-palette-snapshot')!);
    expect(snap.theme).toBe('dark');
    expect(snap.tokens['--bg']).toBe('#000000');
  });

  it('syncPalettesFromSettings hot-applies a reconciled remote palette blob', () => {
    boot();
    expect(get(paletteResolution).presetId).toBe('joidy');

    // Simulate the #1764 hydration merge: the authoritative remote blob lands
    // in localStorage after the engine has already booted from the cache.
    localStorage.setItem(
      'joidy-user-settings-v1',
      JSON.stringify({ appearance: { palette: { presetId: 'ocean', switchMode: 'fixed' } } })
    );
    syncPalettesFromSettings();

    expect(get(paletteResolution)).toEqual({ presetId: 'ocean', theme: 'dark' });
    expect(token('--bg')).toBe('#0a1017');
    expect(get(palettePrefs).presetId).toBe('ocean');
  });

  it('a pre-existing hand-picked accent trio is treated as custom and kept', async () => {
    localStorage.setItem('joidy-accent-colors', JSON.stringify(['#ff0000', '#00ff00', '#0000ff']));
    boot();
    // Custom trio survives preset application…
    expect(token('--xp')).toBe('#ff0000');
    expect(get(palettePrefs).customAccents).toBe(true);
    // …even across preset changes.
    selectPalettePreset('ocean');
    expect(get(palettePrefs).customAccents).toBe(true);
    // resetAccentsToPreset restores the preset trio and clears the flag.
    resetAccentsToPreset();
    expect(get(palettePrefs).customAccents).toBe(false);
    await settle();
    expect(token('--xp')).toBe('#4aa8e0');
  });

  it('manual accent edits flip customAccents on', () => {
    boot();
    expect(get(palettePrefs).customAccents).toBeFalsy();
    accentColors.setColor(0, '#123456');
    expect(get(palettePrefs).customAccents).toBe(true);
    expect(savedPalette()?.customAccents).toBe(true);
  });

  it('selectPalettePreset persists + swaps surfaces (token map lands on target)', async () => {
    boot();
    selectPalettePreset('ocean');
    expect(savedPalette()?.presetId).toBe('ocean');
    expect(get(paletteResolution).presetId).toBe('ocean');
    await settle();
    expect(token('--bg')).toBe('#0a1017');
    expect(token('--xp')).toBe('#4aa8e0');
  });

  it('dynamic modes own data-theme; a base-theme edit is overridden back', () => {
    boot();
    setPaletteSwitchMode('time');
    // 03:00 → night slot (nebula, dark) regardless of stored base theme.
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date(2025, 0, 8, 3, 0));
      themeMode.set('light');
      expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
      expect(get(paletteResolution)).toEqual({ presetId: 'nebula', theme: 'dark' });
      vi.setSystemTime(new Date(2025, 0, 8, 12, 0));
      themeMode.set('dark'); // re-resolve via the themeMode subscription
      expect(get(paletteResolution)).toEqual({ presetId: 'ocean', theme: 'light' });
      expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    } finally {
      vi.useRealTimers();
    }
  });

  it('weekday and rotate prefs round-trip through the shared settings blob', () => {
    boot();
    setPaletteSwitchMode('weekday');
    setWeekdaySlot(1, { presetId: 'graphite', theme: 'dark' });
    expect(savedPalette()?.weekdayMap?.[1]).toEqual({ presetId: 'graphite', theme: 'dark' });
    setWeekdaySlot(1, null);
    expect(savedPalette()?.weekdayMap?.[1]).toBeUndefined();
    setPaletteSwitchMode('rotate');
    toggleRotatePoolPreset('ember');
    expect(savedPalette()?.rotatePool).not.toContain('ember');
    toggleRotatePoolPreset('ember');
    expect(savedPalette()?.rotatePool).toContain('ember');
  });

  it('setTimeSlot edits hour/preset/theme and persists', () => {
    boot();
    setPaletteSwitchMode('time');
    setTimeSlot('dawn', { hour: 4, presetId: 'forest' });
    const slot = savedPalette()?.timeSlots?.dawn;
    expect(slot?.hour).toBe(4);
    expect(slot?.presetId).toBe('forest');
  });

  // Live preset preview (#1891): the Settings gallery can paint a preset on
  // the whole app before the user commits — never through persistence.
  describe('live preset preview (#1891)', () => {
    it('writes DOM tokens without touching any persistence layer', async () => {
      boot();
      const baseline = {
        settings: localStorage.getItem('joidy-user-settings-v1'),
        snapshot: localStorage.getItem('joidy-palette-snapshot'),
        accents: localStorage.getItem('joidy-accent-colors'),
      };
      previewPalette('ocean');
      expect(get(palettePreview)).toEqual({ presetId: 'ocean' });
      await settle();
      expect(token('--bg')).toBe('#0a1017');
      expect(token('--xp')).toBe('#4aa8e0'); // preset accents land via tokens only
      // The committed state is untouched: resolution + all storage keys.
      expect(get(paletteResolution)).toEqual({ presetId: 'joidy', theme: 'dark' });
      expect(localStorage.getItem('joidy-user-settings-v1')).toBe(baseline.settings);
      expect(localStorage.getItem('joidy-palette-snapshot')).toBe(baseline.snapshot);
      expect(localStorage.getItem('joidy-accent-colors')).toBe(baseline.accents);
    });

    it('cancel restores the committed palette tokens and clears preview state', async () => {
      boot();
      previewPalette('ocean');
      await settle();
      expect(token('--bg')).toBe('#0a1017');
      cancelPalettePreview();
      expect(get(palettePreview)).toBeNull();
      await settle();
      expect(token('--bg')).toBe('#000000');
      expect(token('--xp')).toBe('#c8a96e');
      expect(savedPalette()?.presetId ?? 'joidy').toBe('joidy');
    });

    it('commit persists the previewed preset through the normal select path', async () => {
      boot();
      previewPalette('ocean');
      commitPalettePreview();
      expect(get(palettePreview)).toBeNull();
      expect(savedPalette()?.presetId).toBe('ocean');
      expect(get(paletteResolution).presetId).toBe('ocean');
      await settle();
      expect(token('--bg')).toBe('#0a1017');
      expect(token('--xp')).toBe('#4aa8e0');
      // The anti-FOUC snapshot now holds the committed palette.
      const snap = JSON.parse(localStorage.getItem('joidy-palette-snapshot')!);
      expect(snap.tokens['--bg']).toBe('#0a1017');
    });

    it('re-resolution triggers cannot stomp an active preview', async () => {
      boot();
      previewPalette('ocean');
      await settle();
      // A base-theme edit would flip the fixed resolution to {joidy, light}
      // via the themeMode subscription — suppressed while previewing.
      themeMode.set('light');
      expect(get(paletteResolution)).toEqual({ presetId: 'joidy', theme: 'dark' });
      expect(token('--bg')).toBe('#0a1017'); // still ocean-dark, not joidy-light
      expect(get(palettePreview)).toEqual({ presetId: 'ocean' });
      themeMode.set('dark'); // restore
    });

    it('a committed select while previewing ends the preview', () => {
      boot();
      previewPalette('ocean');
      selectPalettePreset('forest');
      expect(get(palettePreview)).toBeNull();
      expect(savedPalette()?.presetId).toBe('forest');
    });
  });
});

// ── Layout-token guardrail (#1892) ──────────────────────────────────────────

describe('palette token emission — layout invariant (#1892)', () => {
  // Preset/accent machinery may only write COLOR tokens. Spacing (--s*),
  // radii (--r*), typography, z-index, motion and other layout tokens are
  // owned by the component layer — a palette switch must never reflow the
  // UI, so any future preset emitting one is a regression.
  const COLOR_TOKEN_ALLOWLIST = new Set([
    // paletteVariantTokens()
    ...SURFACE_TOKENS,
    // derivePalette() — accent trio layer
    '--accent',
    '--primary-rgb',
    '--accent-gradient',
    '--accent-contrast',
    '--accent-contrast-text',
    '--xp',
    '--xp-2',
    '--xp-3',
    '--xp-dark',
    '--xp-text',
    '--xp-2-text',
    '--xp-3-text',
    '--xp-contrast-text',
    '--plant',
    '--plant-secondary',
    '--plant-tertiary',
    '--plant-glow',
    '--plant-2',
    '--plant-3',
    // harmonized semantic ramp
    '--success',
    '--warning',
    '--error',
    '--info',
    '--link',
    '--today',
    '--target',
    // chart series
    '--chart-1',
    '--chart-2',
    '--chart-3',
    '--chart-4',
    '--chart-5',
    '--chart-6',
  ]);

  // Spacing (--s0_5…--s8), radii (--r, --r-*), fonts, z-index, motion
  // (--t-*/--ease-*) and layout vars (e.g. --panel-w, --*-size).
  const LAYOUT_TOKEN_RE = /^--(?:s\d|r(?:-|$)|font|z-|t-|ease|panel-w|size)/;

  function collectEmittedTokens(): Set<string> {
    const emitted = new Set<string>();
    for (const preset of PALETTE_PRESETS) {
      for (const theme of ['dark', 'light'] as const) {
        const variant = preset[theme];
        for (const key of Object.keys(paletteVariantTokens(variant))) emitted.add(key);
        for (const key of Object.keys(
          derivePalette(variant.accents, theme, {
            bg: variant.bg,
            surface: variant.surface,
            text: variant.textPrimary,
          })
        )) {
          emitted.add(key);
        }
      }
    }
    return emitted;
  }

  it('paletteVariantTokens + derivePalette emit only color-token keys', () => {
    for (const token of collectEmittedTokens()) {
      expect(COLOR_TOKEN_ALLOWLIST.has(token), token).toBe(true);
    }
  });

  it('no spacing/radius/font/sizing/motion token is ever emitted', () => {
    for (const token of collectEmittedTokens()) {
      expect(token, token).not.toMatch(LAYOUT_TOKEN_RE);
    }
  });
});
