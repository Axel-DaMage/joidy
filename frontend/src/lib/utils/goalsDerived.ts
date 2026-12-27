// Shared derivations + persisted-pref restore for the /goals surface (#1271).
// Everything here is framework-free (no runes, no Svelte imports) so the page
// and its tab components (EditorTab/PlanningTab/HistoryTab) share the same
// derivation logic.
import type { Goal, GoalContext } from '$lib/api';
import { assignedIdsForDate, getNormalizedDate } from '$lib/stores/planningCalendar';
import { TEMPORALITY_COLORS } from '$lib/utils/goalColors';
import { localDayKey } from '$lib/utils/date';
import { loadPref } from '$lib/utils/persistedState';
import { loadUserSettings } from '$lib/utils/userSettings';
import {
  HISTORY_RANGE_OPTIONS,
  HISTORY_STATE_FILTERS,
  type HistoryStateFilter,
} from '$lib/utils/goalsHistory';

export const VALID_TABS = ['editor', 'inbox', 'planning', 'history'] as const;
export type GoalsTab = (typeof VALID_TABS)[number];

// Matches the states rendered by GoalFilters.svelte (null = "Todos")
export const VALID_EDITOR_FILTERS = [
  'PINNED',
  'ACTIVE',
  'PAUSED',
  'COMPLETED',
  'CANCELLED',
  'FAILED',
  'INBOX',
] as const;

export const VALID_POOL_FILTERS = ['recent', 'active', 'completed', 'failed'] as const;
export type GoalsPoolFilter = (typeof VALID_POOL_FILTERS)[number];

export const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

type Translate = (_id: string) => string;

/** Goal list/history wording: ONEOFF reads as open-ended, unlike the pickers. */
export function temporalityLabels(t: Translate): Record<string, string> {
  return {
    ONEOFF: t('goalsPage.temporalityOpenEnded'),
    DAILY: t('goalsPage.temporality.DAILY'),
    WEEKLY: t('goalsPage.temporality.WEEKLY'),
    MONTHLY: t('goalsPage.temporality.MONTHLY'),
    ANNUAL: t('goalsPage.temporality.ANNUAL'),
  };
}

export function stateLabels(t: Translate): Record<string, string> {
  return {
    INBOX: t('goalsPage.states.INBOX'),
    ACTIVE: t('goalsPage.states.ACTIVE'),
    PAUSED: t('goalsPage.states.PAUSED'),
    COMPLETED: t('goalsPage.states.COMPLETED'),
    FAILED: t('goalsPage.states.FAILED'),
    CANCELLED: t('goalsPage.states.CANCELLED'),
  };
}

export function formatFailConfig(config: string, t: Translate): string {
  if (config === 'STATIC') return t('goalsPage.static');
  if (config === 'ROLLOVER') return t('goalsPage.rollover');
  if (config === 'SNOWBALL') return t('goalsPage.snowball');
  return config;
}

// Untriaged inbox captures (#1200) live in their own tab — they must not
// leak into dashboards, planning lists or statistics.
export function isListGoal(g: Goal): boolean {
  return g.state !== 'INBOX' && g.state !== 'CANCELLED';
}

export function deduplicateGoals(arr: Goal[]): Goal[] {
  const seen = new Set<number>();
  return arr.filter((g) => {
    if (seen.has(g.id)) return false;
    seen.add(g.id);
    return true;
  });
}

export type GoalDateStatus = 'COMPLETED' | 'FAILED' | 'PENDING';

export function getGoalStatusOnDate(goal: Goal, dateStr: string): GoalDateStatus {
  const normDate = getNormalizedDate(dateStr, goal.temporality);

  if (goal.completed_at) {
    const compDate = getNormalizedDate(goal.completed_at.split('T')[0], goal.temporality);
    if (compDate === normDate) return 'COMPLETED';
  }

  if (goal.state === 'FAILED' && goal.updated_at) {
    const failDate = getNormalizedDate(goal.updated_at.split('T')[0], goal.temporality);
    if (failDate === normDate) return 'FAILED';
  }

  return 'PENDING';
}

export function isAssignedOnDate(
  goals: Goal[],
  assignments: Record<string, number[]>,
  goalId: number,
  date: string
): boolean {
  const goal = goals.find((g) => g.id === goalId);
  if (!goal) return false;
  const normDate = getNormalizedDate(date, goal.temporality);
  return Boolean(assignments[normDate] && assignments[normDate].includes(goalId));
}

export function getGoalColor(goal: Goal): string {
  // Semantic states win over custom colors so terminal readouts never mix
  // palettes: completed = green, failed/abandoned = red (#1506).
  if (goal.state === 'COMPLETED' || goal.is_completed) {
    return 'var(--target)';
  }
  if (goal.state === 'FAILED' || goal.state === 'CANCELLED') {
    return 'var(--error)';
  }
  if (goal.color) {
    return goal.color;
  }
  const colorMap: Record<string, string> = {
    DAILY: 'var(--today)',
    WEEKLY: TEMPORALITY_COLORS['WEEKLY'],
    MONTHLY: 'var(--link)',
    ANNUAL: TEMPORALITY_COLORS['ANNUAL'],
    ONEOFF: TEMPORALITY_COLORS['ONEOFF'],
    ACTIVE: 'var(--today)',
    PAUSED: 'var(--error)',
  };

  if (goal.state === 'ACTIVE' || goal.state === 'PAUSED') {
    return colorMap[goal.state] || 'var(--border)';
  }
  if (goal.temporality) {
    return colorMap[goal.temporality];
  }
  return 'var(--border)';
}

// KPI rail stats for the editor tab — derived from the already-loaded goals
// list; "today" reuses the planning assignments map (today + next 6 days
// are prefetched on mount).
export interface EditorRailStats {
  active: number;
  completed: number;
  paused: number;
  todayTotal: number;
  todayDone: number;
  total: number;
}

export function buildEditorRailStats(
  goals: Goal[],
  assignments: Record<string, number[]>,
  todayIso: string
): EditorRailStats {
  const managed = goals.filter(isListGoal);
  const todayAssigned = managed.filter((g) =>
    isAssignedOnDate(goals, assignments, g.id, todayIso)
  );
  return {
    active: managed.filter((g) => g.state === 'ACTIVE').length,
    completed: managed.filter((g) => g.state === 'COMPLETED' || g.is_completed).length,
    paused: managed.filter((g) => g.state === 'PAUSED').length,
    todayTotal: todayAssigned.length,
    todayDone: todayAssigned.filter(
      (g) => getGoalStatusOnDate(g, todayIso) === 'COMPLETED'
    ).length,
    total: managed.length,
  };
}

// 7-day agenda for the editor rail column — reuses the same normalized
// assignment keys the planning calendar prefetches.
export interface UpcomingDayEntry {
  goal: Goal;
  status: GoalDateStatus;
}
export interface UpcomingDay {
  iso: string;
  entries: UpcomingDayEntry[];
}

export function buildUpcomingWeek(
  goals: Goal[],
  assignments: Record<string, number[]>,
  todayIso: string
): UpcomingDay[] {
  const managed = goals.filter(isListGoal);
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(todayIso + 'T12:00:00');
    d.setDate(d.getDate() + i);
    const iso = localDayKey(d);
    const entries = assignedIdsForDate(assignments, iso)
      .map((id) => managed.find((g) => g.id === id))
      .filter((g): g is Goal => Boolean(g))
      .map((goal) => ({ goal, status: getGoalStatusOnDate(goal, iso) }));
    return { iso, entries };
  });
}

// ── Persisted-view-pref restore (#1673) ──
// All view prefs live under the `joidy.goals.*` namespace (device-level,
// survives logout); the legacy `goals.*` keys are migrated on first read.
// Split in two so the page keeps its original try/catch isolation: the
// device-level prefs block and the userSettings blob block were separate
// `try` scopes in the monolith page.

export interface GoalsViewPrefs {
  savedTab: string | null;
  historyDate: string | null;
  poolFilter: GoalsPoolFilter;
  poolOpen: boolean;
  editorGoalId: number | null;
}

export function restoreGoalsViewPrefs(): GoalsViewPrefs {
  return {
    savedTab: loadPref<string | null>('goals', 'tab', null, {
      legacyKey: 'goals.currentTab',
    }),
    historyDate: loadPref<string | null>('goals', 'historyDate', null, {
      legacyKey: 'goals.selectedHistoryDate',
      isValid: (v) => typeof v === 'string' && ISO_DAY.test(v),
    }),
    poolFilter: loadPref<GoalsPoolFilter>('goals', 'poolFilter', 'recent', {
      isValid: (v) => (VALID_POOL_FILTERS as readonly string[]).includes(v as string),
    }),
    poolOpen: loadPref<boolean>('goals', 'poolOpen', true, {
      isValid: (v) => typeof v === 'boolean',
    }),
    editorGoalId: loadPref<number | null>('goals', 'editorGoalId', null, {
      isValid: (v) => v === null || typeof v === 'number',
    }),
  };
}

export interface GoalsUserSettingsPrefs {
  pinnedGoalIds: number[] | null;
  editorFilter: string | null;
  /** undefined = no persisted search; keep the current value. */
  editorSearch: string | undefined;
  editorContextFilter: GoalContext | null;
  historyState: HistoryStateFilter | null;
  historyGoalId: number | null;
  historyRangeDays: number | null;
}

export function restoreGoalsUserSettings(): GoalsUserSettingsPrefs {
  const saved = loadUserSettings().goalsUi;

  const pinnedGoalIds =
    saved?.pinnedGoalIds && Array.isArray(saved.pinnedGoalIds) ? saved.pinnedGoalIds : null;

  // Editor filters are device-level view prefs (#1673) — the legacy
  // goalsUi blob value is the fallback while the pref is unmigrated.
  const legacyFilter =
    saved &&
    (saved.editorFilter === null ||
      (typeof saved.editorFilter === 'string' &&
        (VALID_EDITOR_FILTERS as readonly string[]).includes(saved.editorFilter)))
      ? saved.editorFilter
      : undefined;
  const editorFilter = loadPref<string | null>(
    'goals',
    'editorFilter',
    legacyFilter ?? null,
    {
      isValid: (v) =>
        v === null ||
        (typeof v === 'string' && (VALID_EDITOR_FILTERS as readonly string[]).includes(v)),
    }
  );

  const editorSearch = typeof saved?.editorSearch === 'string' ? saved.editorSearch : undefined;

  const legacyContext =
    saved &&
    (saved.editorContextFilter === null ||
      saved.editorContextFilter === 'ANY' ||
      saved.editorContextFilter === 'MORNING' ||
      saved.editorContextFilter === 'NIGHT')
      ? saved.editorContextFilter
      : undefined;
  const editorContextFilter = loadPref<GoalContext | null>(
    'goals',
    'editorContextFilter',
    (legacyContext ?? null) as GoalContext | null,
    {
      isValid: (v) => v === null || v === 'ANY' || v === 'MORNING' || v === 'NIGHT',
    }
  );

  // History tab filters (#1669).
  const savedHistState = saved?.historyState;
  const historyState =
    savedHistState && (HISTORY_STATE_FILTERS as readonly string[]).includes(savedHistState)
      ? (savedHistState as HistoryStateFilter)
      : null;
  const historyGoalId = typeof saved?.historyGoalId === 'number' ? saved.historyGoalId : null;
  const historyRangeDays =
    typeof saved?.historyRangeDays === 'number' &&
    (HISTORY_RANGE_OPTIONS as readonly number[]).includes(saved.historyRangeDays)
      ? saved.historyRangeDays
      : null;

  return {
    pinnedGoalIds,
    editorFilter,
    editorSearch,
    editorContextFilter,
    historyState,
    historyGoalId,
    historyRangeDays,
  };
}
