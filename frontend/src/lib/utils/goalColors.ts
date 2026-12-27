/**
 * Shared goal color presets used across goals/+page.svelte and goals/[id]/+page.svelte.
 * Extracted to eliminate duplication and hardcoded hex values in routes (#256).
 */
export interface GoalColorPreset {
  /** i18n key of the color name. */
  nameKey: string;
  hex: string;
}

export const GOAL_COLOR_PRESETS: GoalColorPreset[] = [
  { nameKey: 'colorNames.red',      hex: '#ef4444' },
  { nameKey: 'colorNames.coral',     hex: '#f97316' },
  { nameKey: 'colorNames.amber',     hex: '#f59e0b' },
  { nameKey: 'colorNames.lime',      hex: '#84cc16' },
  { nameKey: 'colorNames.emerald', hex: '#10b981' },
  { nameKey: 'colorNames.cyan',      hex: '#06b6d4' },
  { nameKey: 'colorNames.blue',      hex: '#3b82f6' },
  { nameKey: 'colorNames.violet',   hex: '#8b5cf6' },
  { nameKey: 'colorNames.pink',      hex: '#ec4899' },
  { nameKey: 'colorNames.slate',     hex: '#64748b' },
];

export const GOALS_SPECIFIC_COLOR_PRESETS = GOAL_COLOR_PRESETS.slice(0, 8);

export const DEFAULT_GOAL_COLOR = '#c8a96e';

/** Temporality color mapping — used by goal cards and editors. */
export const TEMPORALITY_COLORS: Record<string, string> = {
  'DAILY':   '#c8a96e',
  'WEEKLY':  '#22d3d3',
  'MONTHLY': '#a78bfa',
  'ANNUAL':  '#f59e0b',
  'ONEOFF':  '#ec4899',
};
