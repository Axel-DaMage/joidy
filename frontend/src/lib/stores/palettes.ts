// Palette engine (#1820): resolves which preset + theme variant should be
// active (fixed / follow-system / time-of-day / day-of-week / daily rotation)
// and applies it through the shared CSS custom properties, with animated
// transitions via lib/utils/paletteTransition.ts.
//
// Persistence lives inside the shared `joidy-user-settings-v1` blob
// (`appearance.palette`) via userSettings.ts — same mechanism as the other
// UI preferences, so it survives the session-reset purge (render cache) and
// mirrors to `PUT /user-settings/ui-preferences` when the remote read
// succeeds (#1764).
//
// Custom accents: a preset supplies surfaces + a *default* accent trio. Any
// manual edit through the accent store flips `customAccents` on and the
// user's trio then overrides every preset's accents until
// resetAccentsToPreset() is called.

import { browser } from '$app/env';
import { get, writable } from 'svelte/store';
import {
  accentColors,
  themeMode,
  derivePalette,
  refreshAccentPalette,
  setPaletteSurfaces,
  DEFAULT_ACCENT_COLORS,
  type PaletteTheme,
} from './settings';
import { loadUserSettings, patchUserSettings } from '$lib/utils/userSettings';
import {
  DEFAULT_PRESET_ID,
  PALETTE_PRESETS,
  getPalettePreset,
  isPalettePresetId,
  normalizePalettePrefs,
  paletteVariantTokens,
  resolvePalette,
  type NormalizedPalettePrefs,
  type PaletteContext,
  type PaletteResolution,
  type PaletteSlot,
  type PaletteSwitchMode,
  type TimeSlot,
  type TimeSlotId,
} from '$lib/utils/palettes';
import {
  applyPaletteTokens,
  persistPaletteSnapshot,
  registerPaletteProperties,
  supportsPaletteTransitions,
} from '$lib/utils/paletteTransition';
import { prefersReducedMotion } from '$lib/utils/motion';
import { everyWhenVisible } from '$lib/utils/timer';

// Every token the engine writes is a <color> custom property except
// --primary-rgb (r,g,b triplet) and --accent-gradient (gradient) — listed
// here so registerPaletteProperties() can opt them into interpolation.
const ANIMATABLE_TOKENS = [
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
  '--accent',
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
  '--success',
  '--warning',
  '--error',
  '--info',
  '--link',
  '--today',
  '--target',
  '--chart-1',
  '--chart-2',
  '--chart-3',
  '--chart-4',
  '--chart-5',
  '--chart-6',
];

const TICK_MS = 60_000; // re-resolve once a minute — covers slot/day boundaries

/** Normalized palette prefs — the Settings UI binds to this. */
export const palettePrefs = writable<NormalizedPalettePrefs>(normalizePalettePrefs(undefined));

/** Last applied resolution — what the UI shows as "active". */
export const paletteResolution = writable<PaletteResolution>({
  presetId: DEFAULT_PRESET_ID,
  theme: 'dark',
});

/** Live preset preview (#1891) — set while the Settings gallery previews a
 *  preset before committing. The previewed tokens own the DOM until
 *  commitPalettePreview()/cancelPalettePreview() resolve it; `null` = no
 *  preview. Never persisted. */
export const palettePreview = writable<{ presetId: string } | null>(null);

let initialized = false;
let tickTimer: (() => void) | null = null;
let colorSchemeQuery: MediaQueryList | null = null;
let cancelApply: (() => void) | null = null;
let unsubAccents: (() => void) | null = null;
let unsubTheme: (() => void) | null = null;
// Trio the engine last pushed into the accent store — lets the subscription
// below tell engine writes apart from user edits (customAccents detection).
let engineAccents: string[] | null = null;
let engineWriting = false;

function loadPrefs(): NormalizedPalettePrefs {
  return normalizePalettePrefs(loadUserSettings().appearance?.palette);
}

function persistPrefs(prefs: NormalizedPalettePrefs): void {
  patchUserSettings({ appearance: { palette: prefs } });
}

function systemTheme(): PaletteTheme | undefined {
  if (!browser || typeof matchMedia !== 'function') return undefined;
  return matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

function buildContext(): PaletteContext {
  return { now: new Date(), theme: get(themeMode), systemTheme: systemTheme() };
}

function arraysEqual(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

/**
 * Apply a resolution: variant surfaces through the transition layer, accent
 * trio through the accent store (kept custom when the flag is on), then the
 * anti-FOUC snapshot for the next boot. `data-theme` is owned by the engine
 * while a dynamic mode is on; in `fixed` mode the resolution just echoes
 * themeMode, so this stays a no-op for theme.
 */
function applyResolution(res: PaletteResolution, animate: boolean): void {
  if (!browser) return;
  // A committed apply always ends any live preview — this single clearing
  // point covers select/mode/schedule edits, cancelPalettePreview(),
  // boot and remote ui-preferences syncs.
  palettePreview.set(null);
  const prefs = get(palettePrefs);
  const variant = getPalettePreset(res.presetId)[res.theme];
  const surfaceTokens = paletteVariantTokens(variant);
  const accents = prefs.customAccents ? get(accentColors) : [...variant.accents];

  // Theme attribute + derivation surfaces first so accent floors hold
  // against this variant's actual background, not the stock extremes.
  document.documentElement.setAttribute('data-theme', res.theme);
  const surfaces = { bg: variant.bg, surface: variant.surface, text: variant.textPrimary };
  setPaletteSurfaces(surfaces);
  engineAccents = [...accents];

  const derived = derivePalette(accents, res.theme, surfaces);
  const tokens = { ...surfaceTokens, ...derived };
  const jsLerp =
    animate &&
    !prefersReducedMotion() &&
    !supportsPaletteTransitions() &&
    typeof requestAnimationFrame === 'function';

  if (jsLerp) {
    // Lerp path owns the DOM writes (surfaces + accents move together);
    // setAll without DOM writes keeps the store + localStorage in sync
    // immediately, and applyDom:false avoids a discrete snap mid-lerp.
    engineWriting = true;
    accentColors.setAll(accents, { applyDom: false });
    engineWriting = false;
    cancelApply?.();
    cancelApply = applyPaletteTokens(tokens, { animate: true });
  } else {
    // Instant path — or the CSS-transition path, where registered custom
    // properties interpolate every write (app.css html transition rule).
    engineWriting = true;
    accentColors.setAll(accents);
    engineWriting = false;
    cancelApply?.();
    cancelApply = applyPaletteTokens(surfaceTokens, { animate });
  }
  persistPaletteSnapshot(res.theme, tokens);
  paletteResolution.set(res);
}

/** Re-resolve and apply only when the effective palette actually changed. */
function reResolve(animate: boolean): void {
  // A live preview owns the DOM — the minute tick, prefers-color-scheme and
  // themeMode triggers must not stomp it (#1891).
  if (get(palettePreview)) return;
  const prefs = get(palettePrefs);
  const res = resolvePalette(prefs, buildContext());
  const cur = get(paletteResolution);
  if (res.presetId !== cur.presetId || res.theme !== cur.theme) {
    applyResolution(res, animate);
  } else if (browser) {
    // Resolution unchanged — but a base-theme radio edit while a dynamic
    // mode is on still wrote data-theme via themeMode.set(); restore the
    // scheduled theme and re-derive accent tokens against it (#1655 path).
    if (document.documentElement.getAttribute('data-theme') !== res.theme) {
      document.documentElement.setAttribute('data-theme', res.theme);
      refreshAccentPalette();
    }
  }
}

/**
 * Persist mutated prefs and re-apply. User-initiated changes always
 * re-apply — an identical {presetId, theme} can still need work (e.g.
 * customAccents flipping the accent trio back to the preset defaults) and
 * the live-preview transition is free.
 */
function commitPrefs(prefs: NormalizedPalettePrefs): void {
  persistPrefs(prefs);
  palettePrefs.set(prefs);
  applyResolution(resolvePalette(prefs, buildContext()), true);
}

// ── Public actions (Settings UI) ────────────────────────────────────────────

export function selectPalettePreset(id: string): void {
  const p = loadPrefs();
  p.presetId = id;
  commitPrefs(p);
}

/**
 * Live-preview a preset without committing (#1891). Reuses the exact apply
 * path of applyResolution — variant surfaces + derived accent trio under the
 * committed theme — but writes tokens directly through applyPaletteTokens
 * and never persists: no `joidy-user-settings-v1` patch, no
 * `joidy-palette-snapshot`, no `accentColors.setAll` (the derived accent
 * tokens are already inside the written map, so the preview is complete).
 * Calling it again swaps the previewed preset; while active, reResolve()
 * is suppressed so scheduled switching can't stomp it.
 */
export function previewPalette(presetId: string): void {
  if (!browser || !isPalettePresetId(presetId)) return;
  const prefs = get(palettePrefs);
  const theme = get(paletteResolution).theme;
  const variant = getPalettePreset(presetId)[theme];
  const surfaceTokens = paletteVariantTokens(variant);
  const accents = prefs.customAccents ? get(accentColors) : [...variant.accents];

  document.documentElement.setAttribute('data-theme', theme);
  const surfaces = { bg: variant.bg, surface: variant.surface, text: variant.textPrimary };
  setPaletteSurfaces(surfaces);

  const tokens = { ...surfaceTokens, ...derivePalette(accents, theme, surfaces) };
  cancelApply?.();
  cancelApply = applyPaletteTokens(tokens, { animate: true });
  palettePreview.set({ presetId });
}

/** Drop the live preview and re-apply the committed resolution. */
export function cancelPalettePreview(): void {
  if (!browser || !get(palettePreview)) return;
  // applyResolution repaints the committed palette and clears the preview.
  applyResolution(get(paletteResolution), true);
}

/** Keep the previewed preset — persists through the normal select path. */
export function commitPalettePreview(): void {
  const id = get(palettePreview)?.presetId;
  if (!id) return;
  selectPalettePreset(id);
}

export function setPaletteSwitchMode(mode: PaletteSwitchMode): void {
  const p = loadPrefs();
  p.switchMode = mode;
  commitPrefs(p);
}

export function setTimeSlot(id: TimeSlotId, patch: Partial<TimeSlot>): void {
  const p = loadPrefs();
  p.timeSlots[id] = { ...p.timeSlots[id], ...patch };
  commitPrefs(p);
}

/** `slot === null` removes the override (day falls back to the fixed preset). */
export function setWeekdaySlot(day: number, slot: PaletteSlot | null): void {
  const p = loadPrefs();
  if (slot === null) delete p.weekdayMap[day];
  else p.weekdayMap[day] = slot;
  commitPrefs(p);
}

export function toggleRotatePoolPreset(id: string): void {
  const p = loadPrefs();
  const pool = p.rotatePool.length ? [...p.rotatePool] : PALETTE_PRESETS.map((x) => x.id);
  const i = pool.indexOf(id);
  if (i >= 0) pool.splice(i, 1);
  else pool.push(id);
  p.rotatePool = pool;
  commitPrefs(p);
}

/** Drop the custom-accent override and re-apply the active preset's trio. */
export function resetAccentsToPreset(): void {
  const p = loadPrefs();
  p.customAccents = false;
  commitPrefs(p);
}

function inferCustomAccents(prefs: NormalizedPalettePrefs): void {
  // First run for a user with pre-existing accent picks: their trio counts
  // as custom unless it happens to be a preset/default trio — preset accents
  // must never silently destroy hand-picked colors.
  if (prefs.customAccents !== undefined) return;
  const stored = get(accentColors);
  const variant = getPalettePreset(prefs.presetId)[resolvePalette(prefs, buildContext()).theme];
  prefs.customAccents =
    !arraysEqual(stored, DEFAULT_ACCENT_COLORS) && !arraysEqual(stored, variant.accents);
  persistPrefs(prefs);
}

/**
 * Re-read the shared settings blob after remote ui-preferences hydration and
 * apply the reconciled palette. Boot necessarily starts from the local render
 * cache; without this pass a newer cross-device palette would be merged into
 * localStorage but would not hot-apply until the next reload or manual edit.
 */
export function syncPalettesFromSettings(): void {
  if (!browser || !initialized) return;
  const prefs = loadPrefs();
  inferCustomAccents(prefs);
  palettePrefs.set(prefs);
  applyResolution(resolvePalette(prefs, buildContext()), false);
}

/**
 * Boot the engine: register interpolable tokens, apply the persisted
 * resolution instantly (the app.html snapshot already painted it), then arm
 * the re-resolution triggers — minute tick (time/rotate/weekday boundaries),
 * prefers-color-scheme changes (system mode), themeMode edits (fixed
 * variant + accent re-derivation) and accent-store edits (customAccents).
 * Returns the cleanup for the layout's onDestroy.
 */
export function initPalettes(): () => void {
  if (!browser) return () => {};
  const prefs = loadPrefs();

  inferCustomAccents(prefs);
  palettePrefs.set(prefs);

  registerPaletteProperties(ANIMATABLE_TOKENS);

  unsubAccents = accentColors.subscribe((colors) => {
    if (!initialized || engineWriting) return;
    if (engineAccents && arraysEqual(colors, engineAccents)) return;
    engineAccents = [...colors];
    const cur = get(palettePrefs);
    if (!cur.customAccents) {
      cur.customAccents = true;
      persistPrefs(cur);
      palettePrefs.set({ ...cur });
    }
  });

  unsubTheme = themeMode.subscribe(() => {
    if (initialized) reResolve(true);
  });

  if (typeof matchMedia === 'function') {
    colorSchemeQuery = matchMedia('(prefers-color-scheme: light)');
    colorSchemeQuery.addEventListener?.('change', onSchemeChange);
  }

  // Visibility-gated: no re-resolves while the tab is hidden; one catch-up
  // re-resolve fires on resume (#2532).
  tickTimer = everyWhenVisible(() => reResolve(true), TICK_MS);

  initialized = true;
  applyResolution(resolvePalette(prefs, buildContext()), false);

  return () => {
    initialized = false;
    tickTimer?.();
    tickTimer = null;
    colorSchemeQuery?.removeEventListener?.('change', onSchemeChange);
    colorSchemeQuery = null;
    unsubAccents?.();
    unsubAccents = null;
    unsubTheme?.();
    unsubTheme = null;
    cancelApply?.();
    cancelApply = null;
  };
}

function onSchemeChange(): void {
  if (initialized) reResolve(true);
}
