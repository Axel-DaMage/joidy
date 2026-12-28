import type {
  CalendarDayMetrics,
  CalendarEvent,
  CalendarTask,
} from '$lib/api';
import type { CalendarStatus } from '$lib/components/calendar/calendarData.svelte';

/**
 * Stale-while-revalidate cache for the /calendar page.
 *
 * Every entry into the page used to repaint a blank "loading" state until
 * five API calls resolved — visible flicker when switching tabs quickly.
 * The last fetched slice per visible range is persisted in localStorage and
 * painted immediately on mount while refresh() revalidates in the background
 * (same pattern as gmailCache.ts, #1948).
 *
 * Entries are keyed by the fetch range (`start:end` ISO days) so month/week/
 * day views each keep their own last-known slice; the map is LRU-evicted.
 */

const CACHE_KEY = 'joidy_calendar_cache_v1';
const MAX_CACHE_ENTRIES = 6;
// Generous caps — a year-view range can hold hundreds of rows; localStorage
// still stays well under quota at these sizes.
const MAX_EVENTS = 1000;
const MAX_TASKS = 1000;
const MAX_METRICS = 500;

export interface CalendarCacheEntry {
  rangeKey: string;
  events: CalendarEvent[];
  tasks: CalendarTask[];
  status: CalendarStatus | null;
  dayMetrics: CalendarDayMetrics[];
  ts: number;
}

function readMap(): Record<string, CalendarCacheEntry> {
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object'
      ? (parsed as Record<string, CalendarCacheEntry>)
      : {};
  } catch {
    /* malformed JSON or storage unavailable — treat as empty cache */
  }
  return {};
}

function writeMap(map: Record<string, CalendarCacheEntry>): void {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(map));
  } catch {
    /* storage unavailable/full — cache is best-effort */
  }
}

export function calendarRangeKey(start: string, end: string): string {
  return `${start}:${end}`;
}

export function loadCalendarCache(rangeKey: string): CalendarCacheEntry | null {
  const entry = readMap()[rangeKey];
  if (!entry || !Array.isArray(entry.events) || !Array.isArray(entry.tasks)) {
    return null;
  }
  return entry;
}

export function saveCalendarCache(
  entry: Omit<CalendarCacheEntry, 'ts'>,
  now = Date.now()
): void {
  const map = readMap();
  map[entry.rangeKey] = {
    ...entry,
    events: entry.events.slice(0, MAX_EVENTS),
    tasks: entry.tasks.slice(0, MAX_TASKS),
    dayMetrics: entry.dayMetrics.slice(0, MAX_METRICS),
    ts: now,
  };
  const keys = Object.keys(map);
  if (keys.length > MAX_CACHE_ENTRIES) {
    keys
      .sort((a, b) => map[a].ts - map[b].ts)
      .slice(0, keys.length - MAX_CACHE_ENTRIES)
      .forEach((k) => delete map[k]);
  }
  writeMap(map);
}
