// Palette presets (#1820) — curated full visual styles (surface, text, border
// and accent tokens), each with a dark and a light variant. Presets are pure
// data applied through the existing CSS custom properties — no per-component
// overrides. The resolution of which preset/theme should be active
// (resolvePalette) is a pure function so it is fully unit-testable.
//
// The user's custom accent trio always layers on top: a preset supplies the
// surfaces plus a *default* accent trio; when `customAccents` is set the
// stored trio overrides the accent part (see lib/stores/palettes.ts).

import type { PaletteTheme } from '$lib/stores/settings';

// Re-exported so palette consumers can reference the theme union without
// importing the stores module just for a type.
export type { PaletteTheme };

export interface PaletteVariant {
  /** Base surfaces — kept flat (bg = surface = elevated) per the #1482
   *  single-surface design language; elevation lives in hover/border. */
  bg: string;
  surface: string;
  elevated: string;
  hover: string;
  border: string;
  borderLight: string;
  /** Text ramp. */
  textPrimary: string;
  textSecondary: string;
  textMuted: string;
  textDisabled: string;
  /** Default accent trio for this variant — floored by derivePalette() like
   *  any user pick, but curated to already pass the ≥3:1 UI floor raw. */
  accents: string[];
}

export interface PalettePreset {
  id: string;
  dark: PaletteVariant;
  light: PaletteVariant;
}

export const DEFAULT_PRESET_ID = 'joidy';

/**
 * The shipped preset gallery. `joidy` is the classic terminal-botanical
 * monochrome + gold — identical to the static `:root`/`[data-theme='light']`
 * tokens in app.css, so default installs render byte-identical colors.
 * Every variant passes the contrast floors enforced by the Vitest suite
 * (text ≥4.5:1 vs bg, muted/accents ≥3:1 vs their surface).
 */
export const PALETTE_PRESETS: PalettePreset[] = [
  {
    id: 'joidy',
    dark: {
      bg: '#000000',
      surface: '#000000',
      elevated: '#000000',
      hover: '#0c0c0c',
      border: '#1a1a1a',
      borderLight: '#111111',
      textPrimary: '#ffffff',
      textSecondary: '#d0d0d0',
      textMuted: '#888888',
      textDisabled: '#444444',
      accents: ['#c8a96e', '#9f8660', '#7e6a4d'],
    },
    light: {
      bg: '#ffffff',
      surface: '#ffffff',
      elevated: '#ffffff',
      hover: '#f0f0f0',
      border: '#b8b8b8',
      borderLight: '#dcdcdc',
      textPrimary: '#000000',
      textSecondary: '#222222',
      textMuted: '#666666',
      textDisabled: '#999999',
      accents: ['#9a7a45', '#a07a44', '#7a5f34'],
    },
  },
  {
    id: 'ember',
    dark: {
      bg: '#14100d',
      surface: '#14100d',
      elevated: '#14100d',
      hover: '#1d1815',
      border: '#2a231e',
      borderLight: '#1f1a16',
      textPrimary: '#f5efe9',
      textSecondary: '#d8cec4',
      textMuted: '#94877d',
      textDisabled: '#564d44',
      accents: ['#e8834f', '#d9a05b', '#c9723f'],
    },
    light: {
      bg: '#faf6f1',
      surface: '#faf6f1',
      elevated: '#faf6f1',
      hover: '#f1eae2',
      border: '#d8ccc0',
      borderLight: '#e7ddd2',
      textPrimary: '#241d17',
      textSecondary: '#3d332b',
      textMuted: '#776a5e',
      textDisabled: '#a89a8c',
      accents: ['#b5501f', '#c46a2a', '#8f3f1a'],
    },
  },
  {
    id: 'ocean',
    dark: {
      bg: '#0a1017',
      surface: '#0a1017',
      elevated: '#0a1017',
      hover: '#111a24',
      border: '#1d2a39',
      borderLight: '#152030',
      textPrimary: '#eaf1f8',
      textSecondary: '#c4d2e0',
      textMuted: '#7f91a3',
      textDisabled: '#414f60',
      accents: ['#4aa8e0', '#5cc8be', '#3d7fc4'],
    },
    light: {
      bg: '#f4f8fb',
      surface: '#f4f8fb',
      elevated: '#f4f8fb',
      hover: '#e8eff5',
      border: '#c3d0dc',
      borderLight: '#d9e2ea',
      textPrimary: '#0d1a26',
      textSecondary: '#24374a',
      textMuted: '#5d7185',
      textDisabled: '#93a4b5',
      accents: ['#1473b0', '#0f8a84', '#2c5f9e'],
    },
  },
  {
    id: 'forest',
    dark: {
      bg: '#0b120d',
      surface: '#0b120d',
      elevated: '#0b120d',
      hover: '#121a14',
      border: '#1e2b21',
      borderLight: '#16201a',
      textPrimary: '#edf4ee',
      textSecondary: '#c9d6cb',
      textMuted: '#84978c',
      textDisabled: '#43544c',
      accents: ['#6fbf73', '#a3c76a', '#4f9d7a'],
    },
    light: {
      bg: '#f5faf5',
      surface: '#f5faf5',
      elevated: '#f5faf5',
      hover: '#e9f2ea',
      border: '#c2d4c5',
      borderLight: '#dae6db',
      textPrimary: '#122014',
      textSecondary: '#27382a',
      textMuted: '#5e7264',
      textDisabled: '#93a598',
      accents: ['#2e7d4f', '#5c8a2e', '#20705c'],
    },
  },
  {
    id: 'rose',
    dark: {
      bg: '#160d11',
      surface: '#160d11',
      elevated: '#160d11',
      hover: '#1f141a',
      border: '#2e2028',
      borderLight: '#241a20',
      textPrimary: '#f8eef2',
      textSecondary: '#dcc9d2',
      textMuted: '#9c8492',
      textDisabled: '#51414b',
      accents: ['#e06a92', '#d98bb0', '#b8577d'],
    },
    light: {
      bg: '#fbf5f7',
      surface: '#fbf5f7',
      elevated: '#fbf5f7',
      hover: '#f3e9ec',
      border: '#dbc5cd',
      borderLight: '#e9dade',
      textPrimary: '#221016',
      textSecondary: '#3d2730',
      textMuted: '#7a5f6c',
      textDisabled: '#ab95a0',
      accents: ['#b03060', '#a34a76', '#8f2b52'],
    },
  },
  {
    id: 'nebula',
    dark: {
      bg: '#0f0d17',
      surface: '#0f0d17',
      elevated: '#0f0d17',
      hover: '#161326',
      border: '#25203a',
      borderLight: '#1c1830',
      textPrimary: '#f0edf8',
      textSecondary: '#cdc6e0',
      textMuted: '#8c82a7',
      textDisabled: '#4a4361',
      accents: ['#9d7bea', '#c084f5', '#7f6bd8'],
    },
    light: {
      bg: '#f7f5fc',
      surface: '#f7f5fc',
      elevated: '#f7f5fc',
      hover: '#ede9f6',
      border: '#cec6e2',
      borderLight: '#ded8ec',
      textPrimary: '#19132b',
      textSecondary: '#2f2545',
      textMuted: '#675d85',
      textDisabled: '#a094b8',
      accents: ['#6d3fd1', '#9333a8', '#5346c0'],
    },
  },
  {
    id: 'graphite',
    dark: {
      bg: '#101012',
      surface: '#101012',
      elevated: '#101012',
      hover: '#17171a',
      border: '#26262b',
      borderLight: '#1d1d21',
      textPrimary: '#f2f2f4',
      textSecondary: '#cdced2',
      textMuted: '#8b8c93',
      textDisabled: '#46474d',
      accents: ['#b0b3bd', '#8f9ab0', '#7d8391'],
    },
    light: {
      bg: '#fafafb',
      surface: '#fafafb',
      elevated: '#fafafb',
      hover: '#f0f0f3',
      border: '#c8c9cf',
      borderLight: '#dcdde2',
      textPrimary: '#121215',
      textSecondary: '#26282e',
      textMuted: '#62646d',
      textDisabled: '#9c9ea8',
      accents: ['#4a4d57', '#54606f', '#3d4149'],
    },
  },
];

const PRESET_IDS = new Set(PALETTE_PRESETS.map((p) => p.id));

export function isPalettePresetId(id: unknown): id is string {
  return typeof id === 'string' && PRESET_IDS.has(id);
}

/** Preset by id — unknown/missing ids resolve to the Joidy default. */
export function getPalettePreset(id: unknown): PalettePreset {
  return PALETTE_PRESETS.find((p) => p.id === id) ?? PALETTE_PRESETS[0];
}

/** Variant → `--token: value` map for `documentElement.style` (surfaces +
 *  text only — accent tokens come from derivePalette()). */
export function paletteVariantTokens(variant: PaletteVariant): Record<string, string> {
  return {
    '--bg': variant.bg,
    '--surface': variant.surface,
    '--elevated': variant.elevated,
    '--hover': variant.hover,
    '--border': variant.border,
    '--border-light': variant.borderLight,
    '--text-primary': variant.textPrimary,
    '--text-secondary': variant.textSecondary,
    '--text-muted': variant.textMuted,
    '--text-disabled': variant.textDisabled,
  };
}

// ── Dynamic switching ───────────────────────────────────────────────────────

export type PaletteSwitchMode = 'fixed' | 'system' | 'time' | 'weekday' | 'rotate';

export const PALETTE_SWITCH_MODES: PaletteSwitchMode[] = [
  'fixed',
  'system',
  'time',
  'weekday',
  'rotate',
];

/** A schedule cell: which preset wins, and optionally which theme variant.
 *  `theme` undefined = follow the base theme choice (settings.themeMode). */
export interface PaletteSlot {
  presetId: string;
  theme?: PaletteTheme;
}

export type TimeSlotId = 'dawn' | 'day' | 'dusk' | 'night';

export const TIME_SLOT_IDS: TimeSlotId[] = ['dawn', 'day', 'dusk', 'night'];

export interface TimeSlot extends PaletteSlot {
  /** Local start hour, 0–23. The active slot is the last one whose start
   *  has already passed (wrapping past midnight to the previous slot). */
  hour: number;
}

export const DEFAULT_TIME_SLOTS: Record<TimeSlotId, TimeSlot> = {
  dawn: { hour: 6, presetId: 'rose', theme: 'light' },
  day: { hour: 9, presetId: 'ocean', theme: 'light' },
  dusk: { hour: 18, presetId: 'ember', theme: 'dark' },
  night: { hour: 21, presetId: 'nebula', theme: 'dark' },
};

/**
 * Persisted palette preferences — stored inside the shared
 * `joidy-user-settings-v1` blob (`appearance.palette`), so they survive
 * reloads and mirror to `PUT /user-settings/ui-preferences` like every
 * other UI preference (#1764). All fields optional on the wire; the engine
 * normalizes them through `normalizePalettePrefs`.
 */
export interface PalettePrefs {
  /** Fixed selection — also the fallback for unmapped weekdays. */
  presetId?: string;
  switchMode?: PaletteSwitchMode;
  /** True once the user hand-picks accent colors; preset trios then stop
   *  overwriting them (resetAccentsToPreset() clears it). */
  customAccents?: boolean;
  timeSlots?: Partial<Record<TimeSlotId, Partial<TimeSlot>>>;
  /** getDay() index (0=Sun) → slot. Missing days fall back to presetId. */
  weekdayMap?: Partial<Record<number, PaletteSlot>>;
  /** Preset ids in the daily rotation. Empty/missing = all presets. */
  rotatePool?: string[];
}

export interface PaletteContext {
  now: Date;
  /** Base theme — the persisted `joidy-theme-mode` user choice. */
  theme: PaletteTheme;
  /** `prefers-color-scheme` result — only used by the `system` mode. */
  systemTheme?: PaletteTheme;
}

export interface PaletteResolution {
  presetId: string;
  theme: PaletteTheme;
}

export function isPaletteSwitchMode(v: unknown): v is PaletteSwitchMode {
  return typeof v === 'string' && (PALETTE_SWITCH_MODES as string[]).includes(v);
}

function clampHour(h: unknown, fallback: number): number {
  const n = typeof h === 'number' && Number.isFinite(h) ? Math.round(h) : fallback;
  return ((n % 24) + 24) % 24;
}

function normalizeSlot(raw: unknown, fallback: PaletteSlot): PaletteSlot {
  const slot = raw && typeof raw === 'object' ? (raw as Partial<PaletteSlot>) : {};
  const theme = slot.theme === 'light' || slot.theme === 'dark' ? slot.theme : fallback.theme;
  const presetId = isPalettePresetId(slot.presetId) ? slot.presetId : fallback.presetId;
  return theme === undefined ? { presetId } : { presetId, theme };
}

/** Palette prefs after normalization — every field present and valid
 *  (`customAccents` stays tri-state: undefined = never customized, the
 *  engine infers it once at first boot). */
export interface NormalizedPalettePrefs {
  presetId: string;
  switchMode: PaletteSwitchMode;
  customAccents?: boolean;
  timeSlots: Record<TimeSlotId, TimeSlot>;
  weekdayMap: Partial<Record<number, PaletteSlot>>;
  rotatePool: string[];
}

/** Read persisted prefs and fill every field with a valid default. */
export function normalizePalettePrefs(raw: unknown): NormalizedPalettePrefs {
  const p: PalettePrefs = raw && typeof raw === 'object' ? (raw as PalettePrefs) : {};
  const timeSlots = {} as Record<TimeSlotId, TimeSlot>;
  for (const id of TIME_SLOT_IDS) {
    const rawSlot = p.timeSlots?.[id] ?? {};
    const slot = normalizeSlot(rawSlot, DEFAULT_TIME_SLOTS[id]);
    timeSlots[id] = { ...slot, hour: clampHour(rawSlot.hour, DEFAULT_TIME_SLOTS[id].hour) };
  }
  const weekdayMap: Partial<Record<number, PaletteSlot>> = {};
  if (p.weekdayMap && typeof p.weekdayMap === 'object') {
    for (const [k, v] of Object.entries(p.weekdayMap)) {
      const day = Number(k);
      if (!Number.isInteger(day) || day < 0 || day > 6 || !v || typeof v !== 'object') continue;
      const slot = v as Partial<PaletteSlot>;
      if (!isPalettePresetId(slot.presetId)) continue;
      weekdayMap[day] =
        slot.theme === 'light' || slot.theme === 'dark'
          ? { presetId: slot.presetId, theme: slot.theme }
          : { presetId: slot.presetId };
    }
  }
  const pool = Array.isArray(p.rotatePool) ? p.rotatePool.filter(isPalettePresetId) : [];
  return {
    presetId: isPalettePresetId(p.presetId) ? p.presetId : DEFAULT_PRESET_ID,
    switchMode: isPaletteSwitchMode(p.switchMode) ? p.switchMode : 'fixed',
    customAccents: typeof p.customAccents === 'boolean' ? p.customAccents : undefined,
    timeSlots,
    weekdayMap,
    rotatePool: pool,
  };
}

/**
 * Pure resolution of the active preset + theme variant. Deterministic and
 * side-effect free: fixed keeps the picked preset, system follows
 * `prefers-color-scheme`, time picks the current time-of-day slot, weekday
 * uses the per-day map (falling back to the fixed preset), and rotate walks
 * the pool one preset per local day.
 */
export function resolvePalette(
  prefs: NormalizedPalettePrefs,
  ctx: PaletteContext
): PaletteResolution {
  switch (prefs.switchMode) {
    case 'system':
      return { presetId: prefs.presetId, theme: ctx.systemTheme ?? ctx.theme };

    case 'time': {
      const minutes = ctx.now.getHours() * 60 + ctx.now.getMinutes();
      const ordered = TIME_SLOT_IDS.map((id) => ({
        id,
        hour: prefs.timeSlots[id].hour,
      })).sort((a, b) => a.hour - b.hour || TIME_SLOT_IDS.indexOf(a.id) - TIME_SLOT_IDS.indexOf(b.id));
      // Last slot whose start already passed; before the earliest slot the
      // active one is the latest slot from the previous day (wrap-around).
      let active = ordered[ordered.length - 1];
      for (const s of ordered) {
        if (s.hour * 60 <= minutes) active = s;
      }
      const slot = prefs.timeSlots[active.id];
      return { presetId: slot.presetId, theme: slot.theme ?? ctx.theme };
    }

    case 'weekday': {
      const slot = prefs.weekdayMap[ctx.now.getDay()];
      return {
        presetId: slot?.presetId ?? prefs.presetId,
        theme: slot?.theme ?? ctx.theme,
      };
    }

    case 'rotate': {
      const pool = prefs.rotatePool.length ? prefs.rotatePool : PALETTE_PRESETS.map((p) => p.id);
      // Local-day serial so the palette flips at local midnight, not UTC.
      const daySerial = Math.floor(
        (ctx.now.getTime() - ctx.now.getTimezoneOffset() * 60_000) / 86_400_000
      );
      return { presetId: pool[daySerial % pool.length], theme: ctx.theme };
    }

    case 'fixed':
    default:
      return { presetId: prefs.presetId, theme: ctx.theme };
  }
}
