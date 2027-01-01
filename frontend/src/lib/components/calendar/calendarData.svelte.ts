/**
 * Calendar page data store (#1271): owns the fetched slices (cached Google
 * events, joidy tasks, sync status, day metrics, auxiliary lists) plus every
 * mutation — task CRUD, optimistic drag-reschedule, Google write-back
 * deletes and the reminder poll. The page wires `getRange` to its
 * view-derived fetch range and `beforeRefresh` to the midnight-rollover
 * check.
 */
import { SvelteDate, SvelteSet } from 'svelte/reactivity';
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import {
  api,
  type ApiRequestError,
  type CalendarDayMetrics,
  type CalendarEvent,
  type CalendarTask,
  type Goal,
  type GoogleCalendarListItem,
  type RequestOptions,
} from '$lib/api';
import { logger } from '$lib/utils/logger';
import { showNotification } from '$lib/stores/notifications';
import {
  calendarRangeKey,
  loadCalendarCache,
  saveCalendarCache,
} from '$lib/utils/calendarCache';
import { dueTaskReminders, fireTaskNotification } from '$lib/utils/taskReminders';
import { addDays, TASK_PRIORITIES } from './types';

export interface CalendarStatus {
  connected: boolean;
  reauth_required?: boolean;
  calendars: number;
  cached_events: number;
  last_synced_at: string | null;
}

export interface CalendarDataDeps {
  /** Union of every view's visible day range — bounds all fetches. */
  getRange: () => { start: string; end: string };
  /** Runs at the top of every refresh — the midnight-rollover check (#1306). */
  beforeRefresh?: () => void;
}

const AUTO_SYNC_STALE_MS = 15 * 60 * 1000;

export function createCalendarData(deps: CalendarDataDeps) {
  let events = $state<CalendarEvent[]>([]);
  let tasks = $state<CalendarTask[]>([]);
  let status = $state<CalendarStatus | null>(null);
  let dayMetrics = $state<CalendarDayMetrics[]>([]);
  let googleCalendars = $state<GoogleCalendarListItem[]>([]);
  let goals = $state<Goal[]>([]);
  let loading = $state(true);
  let loadError = $state(false);
  let syncing = $state(false);

  // Timestamp of the last auto-sync *attempt* — a failed pull leaves
  // `last_synced_at` untouched, so without this the 30s poll would retry
  // (and toast) every tick until Google answers.
  let lastSyncAttempt = 0;

  // Tasks already reminded this page session (#1238) — only feeds the
  // polling interval, not the template.
  const notifiedTaskIds = new SvelteSet<number>();

  async function refresh(): Promise<void> {
    try {
      deps.beforeRefresh?.();
      const fetchRange = deps.getRange();
      // The cache stores all-day events at UTC midnight, which in
      // negative-offset zones is an instant on the previous local day —
      // pad the lower bound by one day so those rows are still returned.
      const eventsStart = new SvelteDate(
        `${addDays(fetchRange.start, -1)}T00:00:00`
      ).toISOString();
      const eventsEnd = new SvelteDate(`${fetchRange.end}T23:59:59.999`).toISOString();
      const [evts, st, scheduled, unscheduled, metrics] = await Promise.all([
        api.google.calendarEvents({ start: eventsStart, end: eventsEnd }),
        api.google.calendarStatus(),
        api.calendarTasks.list({ start: fetchRange.start, end: fetchRange.end }),
        api.calendarTasks.list({ unscheduled: true }),
        api.calendarTasks.dayMetrics({
          start: fetchRange.start,
          // Backend caps day-metrics at 370 days — year view + agenda
          // spill can exceed it; clamp instead of failing the whole load.
          end: [fetchRange.end, addDays(fetchRange.start, 369)].sort()[0],
        }),
      ]);
      events = evts;
      status = st;
      tasks = [...scheduled, ...unscheduled];
      dayMetrics = metrics;
      loadError = false;
      // Persist the fresh slice so the next page entry paints instantly
      // (stale-while-revalidate, same pattern as gmailCache #1948).
      saveCalendarCache({
        rangeKey: calendarRangeKey(fetchRange.start, fetchRange.end),
        events: evts,
        tasks,
        status: st,
        dayMetrics: metrics,
      });
    } catch (e) {
      logger.error(e);
      // Surface the failure — the old log-only path rendered an empty
      // calendar indistinguishable from "no events". When stale data is
      // already on screen a toast is enough; only swap to the error state
      // when there is nothing to show (#1305).
      if (events.length === 0 && tasks.length === 0) {
        loadError = true;
      } else {
        showNotification(get(t)('calendar.loadError'), 'error');
      }
    } finally {
      loading = false;
    }
  }

  /**
   * Paint the last fetched slice for the current range before refresh()
   * revalidates — keeps re-entry flicker-free. No-op when nothing is cached.
   */
  function hydrateFromCache(): void {
    const range = deps.getRange();
    const entry = loadCalendarCache(calendarRangeKey(range.start, range.end));
    if (!entry) return;
    events = entry.events;
    tasks = entry.tasks;
    status = entry.status;
    dayMetrics = entry.dayMetrics;
    loadError = false;
    loading = false;
  }

  async function loadAuxiliary(): Promise<void> {
    // Calendars (filter list) + goals (editor linking) are side data —
    // failures must never break the calendar itself.
    try {
      if (status?.connected) googleCalendars = await api.google.calendars();
    } catch (e) {
      logger.warn('Could not load calendar list', e);
    }
    try {
      goals = await api.goals.list();
    } catch (e) {
      logger.warn('Could not load goals for linking', e);
    }
  }

  // Sync is autonomous: no manual button — the stale-check below decides.
  async function sync(): Promise<void> {
    if (syncing) return;
    syncing = true;
    try {
      await api.google.calendarSync();
      await refresh();
      await loadAuxiliary();
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.syncError'), 'error');
    } finally {
      syncing = false;
    }
  }

  async function maybeAutoSync(): Promise<void> {
    if (!status?.connected || syncing) return;
    if (Date.now() - lastSyncAttempt < AUTO_SYNC_STALE_MS) return;
    const last = status.last_synced_at ? new SvelteDate(status.last_synced_at).getTime() : 0;
    if (Date.now() - last > AUTO_SYNC_STALE_MS) {
      lastSyncAttempt = Date.now();
      await sync();
    }
  }

  // Reminder polling (#1238): every 30s, surface today's tasks whose
  // reminder window opened. In-page MVP — the toast always fires, the
  // system Notification only when the user granted permission.
  function checkTaskReminders(): void {
    for (const task of dueTaskReminders(tasks, new SvelteDate(), notifiedTaskIds)) {
      notifiedTaskIds.add(task.id);
      const when = task.start_time ? task.start_time.slice(0, 5) : '';
      const message = get(t)('calendar.taskReminder', { values: { title: task.title } });
      showNotification(message, 'info');
      fireTaskNotification(message, when);
    }
  }

  // ── Task CRUD ──────────────────────────────────────────────────────────────
  /** Replace a task in the local list after any successful mutation. */
  function applyTask(updated: CalendarTask): void {
    tasks = tasks.map((t) => (t.id === updated.id ? updated : t));
  }

  /** Prefer the server's `detail` over the generic toast — e.g. the
   * `end_time must be after start_time` 400 (#2483). */
  function taskErrorToast(e: unknown, key: string): void {
    showNotification((e as ApiRequestError).userMessage ?? get(t)(key), 'error');
  }

  /** Create + locally append. Throws — callers own the error toast. */
  async function createTask(
    payload: Parameters<typeof api.calendarTasks.create>[0],
    opts?: RequestOptions
  ): Promise<CalendarTask> {
    // Pass opts through only when given — keeps the plain create() call
    // signature (and its existing tests) untouched.
    const created = opts
      ? await api.calendarTasks.create(payload, opts)
      : await api.calendarTasks.create(payload);
    tasks = [...tasks, created];
    return created;
  }

  async function updateTask(
    task: CalendarTask,
    patch: Parameters<typeof api.calendarTasks.update>[1]
  ): Promise<CalendarTask | null> {
    try {
      const updated = await api.calendarTasks.update(task.id, patch, { silent: true });
      applyTask(updated);
      return updated;
    } catch (e) {
      logger.error(e);
      taskErrorToast(e, 'calendar.taskUpdateError');
      return null;
    }
  }

  async function toggleDone(task: CalendarTask): Promise<void> {
    try {
      const updated = await api.calendarTasks.toggleDone(task.id);
      applyTask(updated);
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.taskUpdateError'), 'error');
    }
  }

  async function removeTask(task: CalendarTask): Promise<void> {
    try {
      // The backend removes the mirrored Google event on delete.
      await api.calendarTasks.remove(task.id);
      tasks = tasks.filter((t) => t.id !== task.id);
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.taskDeleteError'), 'error');
    }
  }

  // Deleting a cached Google event mirrors removeTask: the backend deletes
  // the event in Google AND drops the local cache row, so filtering `events`
  // locally is enough — no refetch needed.
  async function removeGoogleEvent(event: CalendarEvent): Promise<void> {
    try {
      await api.google.calendarDeleteEvent(event.google_id, event.calendar_id);
      events = events.filter(
        (e) => !(e.google_id === event.google_id && e.calendar_id === event.calendar_id)
      );
      showNotification(get(t)('calendar.eventDeleted'), 'success');
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.eventDeleteError'), 'error');
    }
  }

  function cyclePriority(task: CalendarTask): void {
    const idx = TASK_PRIORITIES.indexOf(task.priority);
    const next = TASK_PRIORITIES[(idx + 1) % TASK_PRIORITIES.length];
    void updateTask(task, { priority: next });
  }

  async function reschedule(
    task: CalendarTask,
    slot: Pick<CalendarTask, 'date' | 'start_time' | 'end_time'>
  ): Promise<void> {
    const { date, start_time, end_time } = task;
    // Optimistic update
    tasks = tasks.map((t) => (t.id === task.id ? { ...t, ...slot } : t));
    try {
      const updated = await api.calendarTasks.update(task.id, slot, { silent: true });
      applyTask(updated);
      showNotification(get(t)('calendar.taskRescheduled'), 'success');
    } catch (e) {
      logger.error(e);
      tasks = tasks.map((t) => (t.id === task.id ? { ...t, date, start_time, end_time } : t));
      taskErrorToast(e, 'calendar.taskUpdateError');
      return;
    }
    // The backend re-syncs the mirrored Google event on the PATCH.
  }

  async function unschedule(task: CalendarTask): Promise<void> {
    const previousDate = task.date;
    tasks = tasks.map((t) => (t.id === task.id ? { ...t, date: null } : t));
    try {
      const updated = await api.calendarTasks.update(task.id, { date: null }, { silent: true });
      applyTask(updated);
      showNotification(get(t)('calendar.taskUnscheduled'), 'success');
    } catch (e) {
      logger.error(e);
      tasks = tasks.map((t) => (t.id === task.id ? { ...t, date: previousDate } : t));
      taskErrorToast(e, 'calendar.taskUpdateError');
    }
  }

  /** Duplicate a task + locally append. Throws — the caller toasts. */
  async function duplicateTask(task: CalendarTask): Promise<CalendarTask> {
    const clone = await api.calendarTasks.duplicate(task.id);
    tasks = [...tasks, clone];
    return clone;
  }

  return {
    get events() {
      return events;
    },
    get tasks() {
      return tasks;
    },
    get status() {
      return status;
    },
    get dayMetrics() {
      return dayMetrics;
    },
    get googleCalendars() {
      return googleCalendars;
    },
    get goals() {
      return goals;
    },
    get loading() {
      return loading;
    },
    set loading(v: boolean) {
      loading = v;
    },
    get loadError() {
      return loadError;
    },
    get syncing() {
      return syncing;
    },
    refresh,
    hydrateFromCache,
    loadAuxiliary,
    sync,
    maybeAutoSync,
    checkTaskReminders,
    applyTask,
    createTask,
    updateTask,
    toggleDone,
    removeTask,
    removeGoogleEvent,
    cyclePriority,
    reschedule,
    unschedule,
    duplicateTask,
  };
}

export type CalendarData = ReturnType<typeof createCalendarData>;
