// Primary sidebar nav model (#1271 — extracted from +layout.svelte). The
// defs stay `as const` so resolve() keeps its literal-route type checking;
// buildNavItems() is called inside a $derived so labels re-render when the
// locale changes.
import { resolve } from '$app/paths';

export type NavItemStatus = 'ready' | 'dev' | 'placeholder';

export interface NavItem {
  href: string;
  label: string;
  icon: string;
  status: NavItemStatus;
  pinned?: boolean;
}

const NAV_ITEM_DEFS = [
  // #1909 — "Today" dashboard: the zero-decision entry point, listed first.
  { path: '/today', labelKey: 'nav.today', icon: 'Sunrise', status: 'ready' },
  { path: '/', labelKey: 'nav.home', icon: 'Home', status: 'ready' },
  { path: '/notes', labelKey: 'nav.notes', icon: 'BookOpen', status: 'ready' },
  { path: '/graph', labelKey: 'nav.graph', icon: 'Network', status: 'dev' },
  { path: '/skills', labelKey: 'nav.skills', icon: 'Zap', status: 'dev' },
  // #2718 — Learning Paths (bottom-up mastery DAG, epic #2713).
  { path: '/paths', labelKey: 'nav.paths', icon: 'Route', status: 'dev' },
  { path: '/ai', labelKey: 'nav.ai', icon: 'Brain', status: 'dev' },
  { path: '/streaks', labelKey: 'nav.streaks', icon: 'Flame', status: 'ready' },
  { path: '/goals', labelKey: 'nav.goals', icon: 'Target', status: 'ready' },
  { path: '/gmail', labelKey: 'nav.gmail', icon: 'Send', status: 'ready' },
  { path: '/contactos', labelKey: 'nav.contacts', icon: 'Users', status: 'dev' },
  { path: '/calendar', labelKey: 'nav.calendar', icon: 'Calendar', status: 'ready' },
  { path: '/timers', labelKey: 'nav.timers', icon: 'AlarmClock', status: 'ready' },
  // Focus Mode v2 (#1912) — sessions stats + web-filter rules.
  { path: '/focus', labelKey: 'nav.focus', icon: 'Focus', status: 'dev' },
  // Strava integration page (#44) — appended last to keep merges clean.
  { path: '/strava', labelKey: 'nav.strava', icon: 'Activity', status: 'dev' },
  // #45 — Spotify integration (backend merged via #1448).
  { path: '/spotify', labelKey: 'nav.spotify', icon: 'Music', status: 'dev' },
  // #1665 — analytics is pinned to the bottom of the rail, separated from
  // the primary nav group by a hairline divider (.nav-separator).
  { path: '/analytics', labelKey: 'nav.analytics', icon: 'ChartColumn', status: 'ready', pinned: true },
] as const;

/** Optional per-entry gate for buildNavItems() — receives the def's route
 * path (pre-resolve). Callers without dynamic entries omit it. */
export type NavItemVisibility = (_path: string) => boolean;

/**
 * Dynamic "Hoy" tab (#2520): the entry leaves the rail once the day resolved
 * and returns as soon as new work re-opens it. `dayResolved` is the
 * `todayProgress` store's fail-open flag — missing data, an unavailable
 * ritual backend or a pending ritual already resolve to `false` — so the
 * predicate needs no extra gating. Every other entry is unconditional.
 * Hiding the item never blocks the route: direct /today visits still render
 * the day-complete state.
 */
export function navItemVisible(path: string, dayResolved: boolean): boolean {
  return path !== '/today' || !dayResolved;
}

/** Resolve defs to localized nav items; pass the reactive $t formatter. */
export function buildNavItems(
  format: (_key: string) => string,
  isVisible?: NavItemVisibility
): NavItem[] {
  return NAV_ITEM_DEFS.filter((d) => !isVisible || isVisible(d.path)).map((d) => ({
    href: resolve(d.path),
    label: format(d.labelKey),
    icon: d.icon,
    status: d.status,
    ...('pinned' in d ? { pinned: d.pinned } : {}),
  }));
}
