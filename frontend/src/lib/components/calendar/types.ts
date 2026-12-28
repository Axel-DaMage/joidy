/**
 * Shared types + pure helpers for the planning-suite calendar (#1658).
 * Kept framework-free so stores/tests can reuse them.
 */
import type {
  CalendarDayMetrics,
  CalendarEvent,
  CalendarTask,
  CalendarTaskPriority,
  PlanSuggestion,
} from '$lib/api';
import { localDayKey } from '$lib/utils/date';

export type CalendarView = 'month' | 'week' | 'day' | 'agenda' | 'year';

export const DAY_MINUTES = 24 * 60;

export interface GridCell {
  day: number;
  inMonth: boolean;
  key: string;
}

/** One renderable row on a day: either a cached Google event or a joidy task. */
export type DayItem =
  | {
      kind: 'google';
      id: string;
      label: string;
      time: string | null;
      allDay: boolean;
      startMin: number | null;
      endMin: number | null;
      color: string | null;
      location: string | null;
      description: string | null;
      calendarId: string;
      htmlLink: string | null;
      event: CalendarEvent;
    }
  | {
      kind: 'task';
      id: string;
      label: string;
      time: string | null;
      allDay: boolean;
      startMin: number | null;
      endMin: number | null;
      color: string | null;
      location: string | null;
      description: string | null;
      task: CalendarTask;
    };

export interface CalendarPrefs {
  view: CalendarView;
  heatmap: boolean;
  showMetrics: boolean;
  hiddenCalendarIds: string[];
  trayCollapsed: boolean;
}

const PREFS_KEY = 'joidy-calendar-prefs';
const VALID_VIEWS: CalendarView[] = ['month', 'week', 'day', 'agenda', 'year'];

export function loadCalendarPrefs(): CalendarPrefs {
  const fallback: CalendarPrefs = {
    view: 'month',
    heatmap: false,
    showMetrics: true,
    hiddenCalendarIds: [],
    trayCollapsed: false,
  };
  if (typeof localStorage === 'undefined') return fallback;
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    // Migrate the legacy single-key view preference (#1235 → #1658) plus the
    // namespaced #1673 keys (`joidy.calendar.*`, JSON-encoded) written by the
    // pre-suite page so upgrading users keep their view/tray prefs.
    const jsonPref = (key: string): unknown => {
      const v = localStorage.getItem(key);
      if (v === null) return null;
      try {
        return JSON.parse(v) as unknown;
      } catch {
        return null;
      }
    };
    const namespacedView = jsonPref('joidy.calendar.view');
    const legacyView =
      (typeof namespacedView === 'string' ? namespacedView : null) ??
      localStorage.getItem('joidy-calendar-view');
    const namespacedTray = jsonPref('joidy.calendar.trayCollapsed');
    const legacyTray =
      namespacedTray === true || localStorage.getItem('joidy-calendar-tray-collapsed') === '1';
    const parsed = raw ? (JSON.parse(raw) as Partial<CalendarPrefs>) : {};
    return {
      view:
        parsed.view && VALID_VIEWS.includes(parsed.view)
          ? parsed.view
          : legacyView && VALID_VIEWS.includes(legacyView as CalendarView)
            ? (legacyView as CalendarView)
            : 'month',
      heatmap: parsed.heatmap ?? false,
      showMetrics: parsed.showMetrics ?? true,
      hiddenCalendarIds: Array.isArray(parsed.hiddenCalendarIds)
        ? parsed.hiddenCalendarIds.filter((id): id is string => typeof id === 'string')
        : [],
      trayCollapsed: parsed.trayCollapsed ?? legacyTray,
    };
  } catch {
    return fallback;
  }
}

export function saveCalendarPrefs(prefs: CalendarPrefs): void {
  if (typeof localStorage === 'undefined') return;
  localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
}

/** Bucket a cached Google event into its local-day key. */
export function eventDayKey(event: CalendarEvent): string {
  // All-day events are cached as UTC midnight (`YYYY-MM-DDT00:00:00Z`);
  // passing that through Date shifts them onto the previous day in
  // negative-offset zones. Bucket them by the raw date prefix instead.
  if (event.all_day) return event.start_at.slice(0, 10);
  return localDayKey(new Date(event.start_at));
}

/**
 * Local day keys covered by a cached Google event. Google's all-day `end` is
 * exclusive; timed events cover their end day unless they end exactly at
 * local midnight. The 5-year cap only guards against corrupt cache rows.
 */
export function eventDayKeys(event: CalendarEvent): string[] {
  const startKey = eventDayKey(event);
  if (!event.end_at) return [startKey];
  const end = new Date(event.end_at);
  if (Number.isNaN(end.getTime())) return [startKey];

  let endExclusiveKey: string;
  if (event.all_day) {
    endExclusiveKey = event.end_at.slice(0, 10);
  } else {
    const endKey = localDayKey(end);
    const endInclusiveKey = isExactLocalMidnight(end) ? addDays(endKey, -1) : endKey;
    endExclusiveKey = addDays(endInclusiveKey, 1);
  }
  if (endExclusiveKey <= startKey) return [startKey];

  const keys: string[] = [];
  for (let key = startKey; key < endExclusiveKey && keys.length < 5 * 366; key = addDays(key, 1)) {
    keys.push(key);
  }
  return keys.length > 0 ? keys : [startKey];
}

export function minutesOf(d: Date): number {
  return d.getHours() * 60 + d.getMinutes();
}

function isExactLocalMidnight(d: Date): boolean {
  return d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0 && d.getMilliseconds() === 0;
}

/** End minute of a timed event's segment on one covered day. */
function segmentEndMinute(end: Date | null, isLastDay: boolean): number | null {
  if (!end) return null;
  if (!isLastDay || isExactLocalMidnight(end)) return DAY_MINUTES;
  // ``minutesOf`` truncates seconds; a 00:00:30 continuation still occupies
  // the first minute rather than either zero minutes or the whole day.
  return Math.max(1, minutesOf(end));
}

/** `HH:MM[:SS]` → minutes since midnight. */
export function hhmmToMinutes(hhmm: string | null | undefined): number | null {
  if (!hhmm) return null;
  const [h, m] = hhmm.split(':').map(Number);
  if (Number.isNaN(h) || Number.isNaN(m)) return null;
  return h * 60 + m;
}

/**
 * Merge Google events + joidy tasks into per-day item lists, sorted by start
 * time. A task mirrored to Google (google_event_id) renders as the editable
 * task chip only — its cached read-only copy is filtered out so it does not
 * appear twice.
 */
export function buildItemsByDay(
  events: CalendarEvent[],
  tasks: CalendarTask[],
  opts: {
    hiddenCalendarIds?: Set<string>;
    calendarColors?: Map<string, string>;
    dtFormatter: Intl.DateTimeFormat;
    query?: string;
  }
): Map<string, DayItem[]> {
  const { hiddenCalendarIds, calendarColors, dtFormatter } = opts;
  const query = (opts.query ?? '').trim().toLowerCase();
  const mirrored = new Set(
    tasks.map((t) => t.google_event_id).filter((id): id is string => id !== null)
  );

  const matches = (text: string | null | undefined): boolean =>
    query === '' || (text ?? '').toLowerCase().includes(query);

  const byDay = new Map<string, DayItem[]>();
  for (const ev of events) {
    if (mirrored.has(ev.google_id)) continue;
    if (hiddenCalendarIds?.has(ev.calendar_id)) continue;
    if (query && !matches(ev.summary) && !matches(ev.location) && !matches(ev.description))
      continue;
    const start = new Date(ev.start_at);
    const end = ev.end_at ? new Date(ev.end_at) : null;
    const keys = eventDayKeys(ev);
    const firstKey = keys[0];
    const lastKey = keys[keys.length - 1];
    for (const key of keys) {
      const item: DayItem = {
        kind: 'google',
        id: ev.google_id,
        label: ev.summary || '—',
        time: ev.all_day ? null : dtFormatter.format(start),
        allDay: ev.all_day,
        startMin: ev.all_day ? null : key === firstKey ? minutesOf(start) : 0,
        endMin: ev.all_day ? null : segmentEndMinute(end, key === lastKey),
        color: calendarColors?.get(ev.calendar_id) ?? null,
        location: ev.location,
        description: ev.description,
        calendarId: ev.calendar_id,
        htmlLink: ev.html_link,
        event: ev,
      };
      const list = byDay.get(key) ?? [];
      list.push(item);
      byDay.set(key, list);
    }
  }
  for (const task of tasks) {
    if (task.date === null) continue;
    if (
      query &&
      !matches(task.title) &&
      !matches(task.location) &&
      !matches(task.description)
    )
      continue;
    const item: DayItem = {
      kind: 'task',
      id: `t-${task.id}`,
      label: task.title,
      time: task.start_time ? task.start_time.slice(0, 5) : null,
      allDay: task.start_time === null,
      startMin: hhmmToMinutes(task.start_time),
      endMin: hhmmToMinutes(task.end_time),
      color: task.color,
      location: task.location,
      description: task.description,
      task,
    };
    const list = byDay.get(task.date) ?? [];
    list.push(item);
    byDay.set(task.date, list);
  }
  for (const list of byDay.values()) {
    list.sort((a, b) => {
      if (a.allDay !== b.allDay) return a.allDay ? -1 : 1;
      return (a.startMin ?? 9999) - (b.startMin ?? 9999);
    });
  }
  return byDay;
}

export interface TimedItemLayout {
  item: DayItem;
  lane: number;
  lanes: number;
}

/**
 * Assign overlapping timed items to side-by-side lanes. Items in one
 * transitively overlapping cluster share the cluster's lane count, matching
 * the stable columns used by calendar applications.
 */
export function layoutTimedItems(items: DayItem[]): TimedItemLayout[] {
  const entries = items
    .map((item) => {
      const start = item.startMin ?? 0;
      const end = item.endMin !== null && item.endMin > start ? item.endMin : start + 60;
      return { item, start, end, lane: 0, lanes: 1 };
    })
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const laidOut: TimedItemLayout[] = [];
  let cluster: typeof entries = [];
  let clusterEnd = -1;

  const flush = () => {
    if (cluster.length === 0) return;
    const laneEnds: number[] = [];
    for (const entry of cluster) {
      let lane = laneEnds.findIndex((end) => end <= entry.start);
      if (lane === -1) lane = laneEnds.length;
      laneEnds[lane] = entry.end;
      entry.lane = lane;
    }
    for (const entry of cluster) {
      laidOut.push({ item: entry.item, lane: entry.lane, lanes: laneEnds.length });
    }
    cluster = [];
    clusterEnd = -1;
  };

  for (const entry of entries) {
    if (cluster.length > 0 && entry.start >= clusterEnd) flush();
    cluster.push(entry);
    clusterEnd = Math.max(clusterEnd, entry.end);
  }
  flush();
  return laidOut;
}

/** Index a day-metrics array into a {dayKey: metrics} map. */
export function metricsByDay(metrics: CalendarDayMetrics[]): Map<string, CalendarDayMetrics> {
  return new Map(metrics.map((m) => [m.date, m]));
}

/**
 * Productivity density score for the heatmap overlay (#1658): a weighted mix
 * of focus minutes, XP and notes, roughly normalized so a "solid" day lands
 * near 1.0 (≈2h focus or ~150 XP of activity).
 */
export function densityScore(m: CalendarDayMetrics | undefined): number {
  if (!m) return 0;
  const raw = m.focus_minutes / 120 + m.xp / 150 + m.notes / 8 + m.goals_completed / 3;
  return Math.min(1, raw / 2);
}

/** Monday-first 6×7 grid covering `year`/`month` (0-based month). */
export function monthCells(year: number, month: number): GridCell[] {
  const first = new Date(year, month, 1);
  const offset = (first.getDay() + 6) % 7; // Monday = 0
  const start = new Date(year, month, 1 - offset);
  const cells: GridCell[] = [];
  for (let i = 0; i < 42; i++) {
    const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    cells.push({ day: d.getDate(), inMonth: d.getMonth() === month, key: localDayKey(d) });
  }
  return cells;
}

/** Cells of the mini-month navigator: leading/trailing days are blanks. */
export function miniMonthCells(year: number, month: number): (GridCell | null)[] {
  const first = new Date(year, month, 1);
  const offset = (first.getDay() + 6) % 7;
  const dim = new Date(year, month + 1, 0).getDate();
  const cells: (GridCell | null)[] = Array.from({ length: offset }, () => null);
  for (let d = 1; d <= dim; d++) {
    cells.push({ day: d, inMonth: true, key: localDayKey(new Date(year, month, d)) });
  }
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

/** 7 Monday-first day keys for the week containing `anchorKey` (YYYY-MM-DD). */
export function weekDayKeys(anchorKey: string): string[] {
  const anchor = new Date(`${anchorKey}T12:00:00`);
  const monday = new Date(
    anchor.getFullYear(),
    anchor.getMonth(),
    anchor.getDate() - ((anchor.getDay() + 6) % 7)
  );
  return Array.from({ length: 7 }, (_, i) =>
    localDayKey(new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i))
  );
}

export function addDays(dayKey: string, days: number): string {
  // Anchor at local noon so adding days across a DST transition stays stable.
  const d = new Date(`${dayKey}T12:00:00`);
  d.setDate(d.getDate() + days);
  return localDayKey(d);
}

export function planSuggestionsByDay(
  suggestions: PlanSuggestion[]
): Map<string, PlanSuggestion[]> {
  const map = new Map<string, PlanSuggestion[]>();
  for (const s of suggestions) {
    const list = map.get(s.date) ?? [];
    list.push(s);
    map.set(s.date, list);
  }
  return map;
}

/** Mood score → a compact emoji badge for day cells. */
export function moodGlyph(score: number | null | undefined): string {
  if (!score) return '';
  return ['', '😞', '😕', '😐', '🙂', '😄'][Math.max(1, Math.min(5, score))];
}

// ── Task option lists  ──────────────
export const TASK_PRIORITIES: CalendarTaskPriority[] = ['LOW', 'MEDIUM', 'HIGH', 'URGENT'];
export function priorityClass(priority: CalendarTaskPriority): string {
  return `prio prio-${priority.toLowerCase()}`;
}

// Google/joidy color accent for chips and pills: a translucent wash of the
// real calendar color plus a solid left bar — reads on light and dark
// surfaces without hardcoding a palette.
export function colorChipStyle(color: string | null | undefined): string {
  if (!color) return '';
  return `background:${color}26;box-shadow:inset 2px 0 0 ${color};`;
}

// Tooltip for task chips: surfaces the linked goal so the
// goals → planning → calendar chain is visible (#goal-planning-calendar).
export function taskChipTitle(task: CalendarTask): string {
  return task.goal_title ? `${task.title} · ${task.goal_title}` : task.title;
}

const hhmm = (min: number): string => `${pad2(Math.floor(min / 60))}:${pad2(min % 60)}`;

/** "HH:MM" or "HH:MM–HH:MM" in 24h; null for all-day items. */
export function itemTimeRange(item: DayItem): string | null {
  if (item.allDay || item.time === null) return null;
  // item.time is locale-formatted for Google events; minutes keep both ends alike.
  if (item.startMin === null) return item.time;
  const end = item.endMin !== null && item.endMin > item.startMin ? `–${hhmm(item.endMin)}` : '';
  return `${hhmm(item.startMin)}${end}`;
}

const SNAP_MINUTES = 15;

/** Where a drop lands in the day; null clears the time (all-day strip). */
export type DropTime = { start: string; end: string | null } | null;

/**
 * Snap a raw drop position (minutes from midnight) to a 15-minute slot,
 * keeping the task's duration and the whole block inside the day.
 */
export function dropTimeAt(
  rawMin: number,
  task: Pick<CalendarTask, 'start_time' | 'end_time'> | null
): { start: string; end: string | null } {
  const from = hhmmToMinutes(task?.start_time ?? null);
  const to = hhmmToMinutes(task?.end_time ?? null);
  const duration = from !== null && to !== null && to > from ? to - from : null;
  const latest = DAY_MINUTES - Math.max(duration ?? 0, SNAP_MINUTES);
  const snapped = Math.round(rawMin / SNAP_MINUTES) * SNAP_MINUTES;
  const start = Math.max(0, Math.min(snapped, latest));
  return {
    start: hhmm(start),
    // A time column has no 24:00.
    end: duration === null ? null : hhmm(Math.min(start + duration, DAY_MINUTES - 1)),
  };
}

/** "45m" / "1h30m" when the item has a real end. */
export function itemDuration(item: DayItem): string | null {
  if (item.allDay || item.startMin === null || item.endMin === null || item.endMin <= item.startMin)
    return null;
  const d = item.endMin - item.startMin;
  const h = Math.floor(d / 60);
  const m = d % 60;
  return `${h ? `${h}h` : ''}${m ? `${m}m` : ''}`;
}

// ── Google write-back helpers ───────────────────────────────────────────────
// The browser's IANA zone, sent with `dateTime` payloads so Google anchors
// naive local times to the right zone (Google EventDateTime.timeZone).
export const localTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;

const pad2 = (n: number): string => String(n).padStart(2, '0');

// `hhmm` on `day` plus one real hour, returned as `YYYY-MM-DDTHH:mm:ss`.
export function addHour(day: string, hhmm: string): string {
  const start = new Date(`${day}T${hhmm.slice(0, 5)}:00`);
  const end = new Date(start.getTime() + 3600e3);
  return `${localDayKey(end)}T${pad2(end.getHours())}:${pad2(end.getMinutes())}:00`;
}

// Build the Google EventDateTime pair for a task's window. All-day tasks
// publish `{date}`; Google's end.date is EXCLUSIVE, so it must be the day
// after — same-day start+end is a zero-length event Google rejects.
export function googleWindow(
  day: string,
  startTime: string | null,
  endTime: string | null
): {
  start: { dateTime?: string; date?: string; timeZone?: string };
  end: { dateTime?: string; date?: string; timeZone?: string };
} {
  if (!startTime) {
    return { start: { date: day }, end: { date: addDays(day, 1) } };
  }
  const hhmm = startTime.slice(0, 5);
  const end = endTime ? `${day}T${endTime.slice(0, 5)}:00` : addHour(day, hhmm);
  return {
    start: { dateTime: `${day}T${hhmm}:00`, timeZone: localTimeZone },
    end: { dateTime: end, timeZone: localTimeZone },
  };
}

export function attendeeList(attendees: string | null | undefined): string[] | undefined {
  const list = (attendees ?? '')
    .split(',')
    .map((a) => a.trim())
    .filter(Boolean);
  return list.length > 0 ? list : undefined;
}
