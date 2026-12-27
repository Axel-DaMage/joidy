import { writable } from 'svelte/store';

// ── Widget IDs ─────────────────────────────────────────────────────────────────
export type WidgetId =
  | 'plant-carousel'
  | 'stats-xp'
  | 'time-widget'
  | 'weather-widget'
  | 'pomodoro'
  | 'quick-capture'
  | 'mood-tracker'
  | 'recent-notes'
  | 'github-issues'
  | 'spotify-now-playing';

export interface WidgetMeta {
  id:    WidgetId;
  /** i18n key of the widget label. */
  labelKey: string;
  panel: 'left' | 'right'; // default panel
}

export const WIDGET_REGISTRY: Record<WidgetId, WidgetMeta> = {
  'plant-carousel':    { id: 'plant-carousel',    labelKey: 'widgets.registry.visualModule',          panel: 'left'  },
  'stats-xp':          { id: 'stats-xp',          labelKey: 'widgets.registry.statsXp',      panel: 'left'  },
  'time-widget':       { id: 'time-widget',       labelKey: 'widgets.registry.clock',                  panel: 'left'  },
  'weather-widget': { id: 'weather-widget', labelKey: 'widgets.registry.weather',         panel: 'left'  },
  'pomodoro':       { id: 'pomodoro',        labelKey: 'widgets.registry.pomodoro',     panel: 'left'  },
  'quick-capture':  { id: 'quick-capture',   labelKey: 'widgets.registry.quickCapture', panel: 'left' },
  'mood-tracker':   { id: 'mood-tracker',    labelKey: 'widgets.registry.mood',         panel: 'left'  },
  'recent-notes':   { id: 'recent-notes',    labelKey: 'widgets.registry.notes',        panel: 'right' },
  'github-issues':  { id: 'github-issues',   labelKey: 'widgets.registry.github',       panel: 'right' },
  'spotify-now-playing': { id: 'spotify-now-playing', labelKey: 'widgets.registry.spotify', panel: 'right' },
};

// ── Layout: two ordered columns (static, no reordering) ───────────────────────
export interface DashboardLayout {
  left:  WidgetId[];
  right: WidgetId[];
}

const DEFAULT: DashboardLayout = {
  // 'mood-tracker' is the compact one-tap check-in restored by #1510.
  left:  ['plant-carousel', 'stats-xp', 'mood-tracker', 'time-widget', 'pomodoro'],
  right: ['github-issues', 'spotify-now-playing'],
};

export const dashboardLayout = writable<DashboardLayout>(DEFAULT);
