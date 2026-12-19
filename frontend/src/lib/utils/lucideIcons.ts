// Runtime icon resolution (#1311).
//
// `DynamicIcon`/`StreakIcon` resolve icon names at runtime, so the previous
// `import * as LucideIcons` materialized the full ~1,900-icon set into the
// entry chunk (~855 kB / ~125 kB gzip — first paint AND the SW precache).
// Instead, `getLucideIcon` resolves synchronously from a curated map of every
// icon name the app can actually produce (nav items, file-tree regexes,
// achievements, command palette, GitHub badges, streak suggestions, phosphor
// fallbacks, legacy aliases and `name="..."` literals). Anything outside the
// map loads the full set lazily in a single async chunk via `loadLucideIcon`.
//
// When adding a new `DynamicIcon name="..."` or a code path that can emit a
// new icon name, add it to the curated imports below so it stays synchronous
// (uncurated names still render — just after a lazy chunk fetch).

// Strava sport icons (#44) — appended as a delimited block to keep merges clean.
// Aliased: a bare `Map` import would shadow the global Map constructor used below.

// kebab-case file name → PascalCase (e.g. "a-arrow-down" → "AArrowDown",
// "file-audio-2" → "FileAudio2"). Matches the PascalCase keys that the
// lucide-svelte namespace export uses.
import { LUCIDE_SET } from '$lib/icons/lucideSet.gen';

function kebabToPascal(kebab: string): string {
  return kebab
    .split('-')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join('');
}

// Curated synchronous set — GENERATED from the union of every lucide
// import in src/ (scripts/generate_icon_sets.py).
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- icon map mixes legacy SvelteComponent classes
const CURATED_ICONS: Record<string, any> = LUCIDE_SET;

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- see CURATED_ICONS above
const _icons = new Map<string, any>(Object.entries(CURATED_ICONS));

// ── Legacy alias map ────────────────────────────────────────────────────────
// lucide-svelte v1.0.0 renamed many icons (#783). Data-driven icon names
// (streaks, achievements, DynamicIcon name="…") may still reference the old
// PascalCase names — especially anything persisted in the DB. Map them to
// their current equivalents so existing data keeps rendering without a
// migration.
const LEGACY_ALIASES: Record<string, string> = {
  AlertTriangle: 'TriangleAlert',
  BarChart: 'ChartColumn',
  BarChart3: 'ChartNoAxesColumn',
  CheckCircle: 'CircleCheckBig',
  CheckSquare: 'SquareCheckBig',
  Edit: 'SquarePen',
  FileEdit: 'FilePen',
  Filter: 'ListFilter',
  Layout: 'LayoutDashboard',
  Loader2: 'LoaderCircle',
  PieChart: 'ChartPie',
  DownloadCloud: 'CloudDownload',
};

export function canonicalLucideName(name: string): string {
  if (!name) return name;
  return kebabToPascal(resolveName(name));
}

function resolveName(name: string): string {
  const alias = LEGACY_ALIASES[name] ?? LEGACY_ALIASES[kebabToPascal(name)];
  return alias ?? name;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- see CURATED_ICONS above
function lookup(map: Map<string, any> | Record<string, any>, name: string): any | null {
  const resolved = resolveName(name);
  const get = map instanceof Map ? (k: string) => map.get(k) : (k: string) => map[k];
  return get(resolved) ?? get(kebabToPascal(resolved)) ?? null;
}

/**
 * Resolve a lucide icon component by name, synchronously, against the curated
 * set. Accepts either PascalCase ("FileText") or kebab-case ("file-text").
 * Returns the icon's Svelte component, or `null` when the name is unknown to
 * the curated map so callers can fall back (e.g. `Circle`) or call
 * {@link loadLucideIcon} to check the full set lazily.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- see CURATED_ICONS above
export function getLucideIcon(name: string): any | null {
  if (!name) return null;
  return lookup(_icons, name);
}

// Single shared promise for the lazily-loaded full set: the first uncurated
// name (or the icon picker opening) downloads one async chunk; every later
// resolution reuses the same module instance.
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- see CURATED_ICONS above
let _fullSetPromise: Promise<Record<string, any>> | null = null;
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- see CURATED_ICONS above
function loadFullSet(): Promise<Record<string, any>> {
  // Reset the cached promise on failure — otherwise one failed chunk fetch
  // rejects every later lookup forever (#1459).
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- module namespace isn't statically mappable to the component map type
  return (_fullSetPromise ??= (import('lucide-svelte') as Promise<Record<string, any>>).catch(
    (err) => {
      _fullSetPromise = null;
      throw err;
    }
  ));
}

/**
 * Resolve any lucide icon component by name. Checks the curated set first;
 * on a miss the full `lucide-svelte` namespace is fetched as a single lazy
 * chunk (kept out of the entry bundle, #1311).
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- see CURATED_ICONS above
export async function loadLucideIcon(name: string): Promise<any | null> {
  if (!name) return null;
  const hit = getLucideIcon(name);
  if (hit) return hit;
  const ns = await loadFullSet();
  const icon = lookup(ns, name);
  // Cache the lazy hit back into the curated map. Callers resolve via
  // `getLucideIcon` on every re-render — without this, a lazily-loaded icon
  // flips back to the `Circle` fallback on the next reactive pass and the
  // loader fires again, ping-ponging the component forever (#1311).
  if (icon) {
    const resolved = resolveName(name);
    _icons.set(resolved, icon);
    _icons.set(kebabToPascal(resolved), icon);
  }
  return icon;
}

/**
 * All lucide icon names in PascalCase (e.g. "Search", "FileText"), loaded
 * lazily — only the icon picker needs the full ~1,900-entry list, so the
 * namespace is fetched as an async chunk on first use.
 */
export async function loadAllLucideIconNames(): Promise<string[]> {
  const ns = await loadFullSet();
  return Object.keys(ns)
    .filter((k) => typeof ns[k] === 'function')
    .sort();
}
