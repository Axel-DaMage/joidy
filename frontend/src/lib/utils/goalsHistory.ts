import type { Goal } from '$lib/api';
import { localDayKey } from './date';

/**
 * Goals "Historial" tab feed model (#1669).
 *
 * Each goal contributes at most one feed entry, derived from its terminal
 * state (completed_at for COMPLETED, updated_at for FAILED/CANCELLED). The
 * feed is grouped chronologically (newest day first) so the heatmap can act
 * as a navigator that scrolls the agenda to a picked day.
 */

export type HistoryEventKind = 'COMPLETED' | 'FAILED' | 'CANCELLED';

export interface HistoryEvent {
  goal: Goal;
  kind: HistoryEventKind;
  /** Local YYYY-MM-DD day key. */
  date: string;
  /** Locale-formatted HH:MM, null when the timestamp can't be parsed. */
  time: string | null;
}

export interface HistoryDayGroup {
  date: string;
  items: HistoryEvent[];
}

export interface HistoryStats {
  completed: number;
  failed: number;
  cancelled: number;
  /** completed / (completed + failed) as a 0-100 integer, null when undecided. */
  effectiveness: number | null;
  /** Longest run of consecutive days with at least one completion. */
  bestStreak: number;
}

// ── History tab filters (#1669) ──
// Shared between the /goals page (which owns the persisted state and the
// onMount restore validation) and HistoryTab.svelte (which renders the
// filter controls) — keep a single source here.
export type HistoryStateFilter = 'ALL' | HistoryEventKind;

export const HISTORY_STATE_FILTERS: HistoryStateFilter[] = [
  'ALL',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
];

export const HISTORY_STATE_LABEL_KEYS: Record<HistoryStateFilter, string> = {
  ALL: 'goalsPage.history.stateAll',
  COMPLETED: 'goalsPage.history.stateCompleted',
  FAILED: 'goalsPage.history.stateFailed',
  CANCELLED: 'goalsPage.history.stateCancelled',
};

// 0 = all time; mirrors analyticsUi.rangeDays preset style (#1499).
export const HISTORY_RANGE_OPTIONS = [7, 30, 90, 365, 0] as const;

export const HISTORY_RANGE_LABEL_KEYS: Record<number, string> = {
  7: 'goalsPage.history.range7d',
  30: 'goalsPage.history.range30d',
  90: 'goalsPage.history.range90d',
  365: 'goalsPage.history.range365d',
  0: 'goalsPage.history.rangeAll',
};

export const HISTORY_DEFAULT_RANGE = 90;

export function eventTime(iso: string): string | null {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

/** Day key `days` days before the local day `iso` (YYYY-MM-DD). */
export function daysBeforeKey(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  return localDayKey(new Date(y, m - 1, d - days + 1));
}

/** Day key of the day after `iso` (YYYY-MM-DD). */
export function nextDayKey(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  return localDayKey(new Date(y, m - 1, d + 1));
}

/** Flatten terminal-goal states into a newest-first chronological feed. */
export function buildHistoryEvents(goals: Goal[]): HistoryEvent[] {
  const events: HistoryEvent[] = [];
  for (const g of goals) {
    if ((g.state === 'COMPLETED' || g.is_completed) && g.completed_at) {
      events.push({
        goal: g,
        kind: 'COMPLETED',
        date: g.completed_at.split('T')[0],
        time: eventTime(g.completed_at),
      });
    } else if (g.state === 'FAILED' && g.updated_at) {
      events.push({
        goal: g,
        kind: 'FAILED',
        date: g.updated_at.split('T')[0],
        time: eventTime(g.updated_at),
      });
    } else if (g.state === 'CANCELLED' && g.updated_at) {
      events.push({
        goal: g,
        kind: 'CANCELLED',
        date: g.updated_at.split('T')[0],
        time: eventTime(g.updated_at),
      });
    }
  }
  // Order by the raw ISO source timestamp — `date`/`time` are display-only:
  // the locale-formatted time (e.g. "08:00 PM") does not sort chronologically.
  const sourceTs = (e: HistoryEvent): string =>
    (e.kind === 'COMPLETED' ? e.goal.completed_at : e.goal.updated_at) ?? '';
  events.sort(
    (a, b) => sourceTs(b).localeCompare(sourceTs(a)) || b.goal.id - a.goal.id
  );
  return events;
}

/**
 * Group a sorted feed into per-day agenda sections. Input must be sorted
 * newest-first so same-day events are adjacent.
 */
export function groupHistoryEvents(events: HistoryEvent[]): HistoryDayGroup[] {
  const groups: HistoryDayGroup[] = [];
  for (const e of events) {
    const last = groups[groups.length - 1];
    if (last && last.date === e.date) last.items.push(e);
    else groups.push({ date: e.date, items: [e] });
  }
  return groups;
}

/**
 * Per-period KPIs for the summary strip. `events` must be sorted
 * newest-first (see {@link buildHistoryEvents}).
 */
export function computeHistoryStats(events: HistoryEvent[]): HistoryStats {
  let completed = 0;
  let failed = 0;
  let cancelled = 0;
  // Distinct completion days in desc order — skip repeats of the previous day.
  const doneDaysDesc: string[] = [];
  let lastDone: string | null = null;
  for (const e of events) {
    if (e.kind === 'COMPLETED') {
      completed++;
      if (e.date !== lastDone) {
        doneDaysDesc.push(e.date);
        lastDone = e.date;
      }
    } else if (e.kind === 'FAILED') {
      failed++;
    } else {
      cancelled++;
    }
  }
  const decided = completed + failed;
  const effectiveness = decided > 0 ? Math.round((completed / decided) * 100) : null;
  // Desc order: a run continues while day+1 == previous day.
  let best = 0;
  let cur = 0;
  let prev: string | null = null;
  for (const day of doneDaysDesc) {
    cur = prev !== null && nextDayKey(day) === prev ? cur + 1 : 1;
    if (cur > best) best = cur;
    prev = day;
  }
  return { completed, failed, cancelled, effectiveness, bestStreak: best };
}

export interface HistoryCounts {
  completed: number;
  failed: number;
  cancelled: number;
}

export interface HistoryMonthGroup extends HistoryCounts {
  /** YYYY-MM */
  month: string;
  days: HistoryDayGroup[];
}

const COUNT_KEY: Record<HistoryEventKind, keyof HistoryCounts> = {
  COMPLETED: 'completed',
  FAILED: 'failed',
  CANCELLED: 'cancelled',
};

/** Group newest-first day groups into months with per-outcome totals. */
export function groupHistoryMonths(days: HistoryDayGroup[]): HistoryMonthGroup[] {
  const months: HistoryMonthGroup[] = [];
  for (const day of days) {
    const month = day.date.slice(0, 7);
    let last = months[months.length - 1];
    if (last?.month !== month) {
      last = { month, days: [], completed: 0, failed: 0, cancelled: 0 };
      months.push(last);
    }
    last.days.push(day);
    for (const e of day.items) last[COUNT_KEY[e.kind]]++;
  }
  return months;
}

export type HistoryTrendUnit = 'day' | 'week' | 'month';

export interface HistoryTrendBucket extends HistoryCounts {
  /** Day key of the bucket's first day. */
  start: string;
}

/**
 * Outcome counts over the period, oldest first and including empty buckets.
 * Bucket size follows the range: days up to 30, weeks up to 90, else months.
 * `rangeDays` 0 (all time) starts at the oldest event.
 */
export function buildHistoryTrend(
  events: HistoryEvent[],
  rangeDays: number,
  todayKey: string
): { unit: HistoryTrendUnit; buckets: HistoryTrendBucket[] } {
  const unit: HistoryTrendUnit =
    rangeDays > 0 && rangeDays <= 30 ? 'day' : rangeDays > 0 && rangeDays <= 90 ? 'week' : 'month';
  const first =
    rangeDays > 0 ? daysBeforeKey(todayKey, rangeDays) : (events[events.length - 1]?.date ?? todayKey);

  const starts: string[] = [];
  const [y, m, d] = first.split('-').map(Number);
  for (let i = 0; ; i++) {
    const start = localDayKey(
      unit === 'month' ? new Date(y, m - 1 + i, 1) : new Date(y, m - 1, d + i * (unit === 'week' ? 7 : 1))
    );
    if (start > todayKey) break;
    starts.push(start);
  }

  const buckets = starts.map((start) => ({ start, completed: 0, failed: 0, cancelled: 0 }));
  for (const e of events) {
    const bucket = buckets.findLast((b) => b.start <= e.date);
    if (bucket) bucket[COUNT_KEY[e.kind]]++;
  }
  return { unit, buckets };
}

/** Whole local days between a goal's creation and its outcome. */
export function daysOpen(event: HistoryEvent): number | null {
  const created = new Date(event.goal.created_at);
  const [y, m, d] = event.date.split('-').map(Number);
  if (Number.isNaN(created.getTime())) return null;
  const from = Date.UTC(created.getFullYear(), created.getMonth(), created.getDate());
  return Math.max(0, Math.round((Date.UTC(y, m - 1, d) - from) / 86_400_000));
}
