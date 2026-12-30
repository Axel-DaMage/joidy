/**
 * Event editor controller (#1271): owns the EventEditor modal's state and
 * all of its save paths — task create/update (with optional Google
 * publish-back), cached Google event patching, delete, duplicate and the
 * vault-note quick-capture. The page keeps only the thin prop wiring.
 */
import { get } from 'svelte/store';
import { goto } from '$app/navigation';
import { resolve } from '$app/paths';
import { t } from 'svelte-i18n';
import { api, type ApiRequestError, type CalendarEvent, type CalendarTask, type Goal } from '$lib/api';
import { logger } from '$lib/utils/logger';
import { showNotification } from '$lib/stores/notifications';
import { requestNotificationPermission } from '$lib/utils/taskReminders';
import type { CalendarData } from './calendarData.svelte';
import type { EventEditorSave, GoogleEventSave } from './EventEditor.svelte';
import { attendeeList, googleWindow, type DayItem } from './types';

export type EditorMode = 'create' | 'edit-task' | 'edit-google';

export interface EventEditorDeps {
  data: CalendarData;
  /** Default date for a fresh event: selectedDay ?? todayKey. */
  getDefaultDate: () => string;
  /** Day column on screen — prefill target for locked-goal blocks (#1812). */
  getAnchorKey: () => string;
}

export function createEventEditor(deps: EventEditorDeps) {
  const data = deps.data;

  let open = $state(false);
  let mode = $state<EditorMode>('create');
  let task = $state<CalendarTask | null>(null);
  let googleEvent = $state<CalendarEvent | null>(null);
  let initialDate = $state<string | null>(null);
  let initialTime = $state<string | null>(null);
  // Locked-mode prefill (#1812): which chosen goal + title seed the editor.
  let initialGoalId = $state<number | null>(null);
  let initialTitle = $state<string | null>(null);
  let saving = $state(false);

  function openCreate(dayKey?: string | null): void {
    mode = 'create';
    task = null;
    googleEvent = null;
    initialDate = dayKey ?? deps.getDefaultDate();
    initialTime = null;
    initialGoalId = null;
    initialTitle = null;
    open = true;
  }

  function openItem(item: DayItem): void {
    if (item.kind === 'task') {
      mode = 'edit-task';
      task = item.task;
      googleEvent = null;
    } else {
      mode = 'edit-google';
      task = null;
      googleEvent = item.event;
    }
    open = true;
  }

  // A chosen goal dropped onto the day column opens the editor prefilled so
  // the user picks the block's time (#1812).
  function openForGoal(goal: Goal, startTime: string | null = null): void {
    mode = 'create';
    task = null;
    googleEvent = null;
    initialDate = deps.getAnchorKey();
    initialTime = startTime;
    initialGoalId = goal.id;
    initialTitle = goal.title;
    open = true;
  }

  function close(): void {
    open = false;
    task = null;
    googleEvent = null;
  }

  /** Prefer the server's `detail` (e.g. `end_time must be after
   *  start_time`) over the generic toast (#2483). */
  function taskErrorMessage(e: unknown): string {
    return (e as ApiRequestError).userMessage ?? get(t)('calendar.taskUpdateError');
  }

  async function saveTask(payload: EventEditorSave): Promise<void> {
    saving = true;
    try {
      if (mode === 'create') {
        if (payload.reminder_minutes !== null) void requestNotificationPermission();
        // Silent: the catch below toasts the server's `detail` itself —
        // otherwise req() and this toast would both fire (#2483).
        const created = await data.createTask({
          title: payload.title,
          date: payload.date,
          start_time: payload.start_time,
          end_time: payload.end_time,
          priority: payload.priority,
          goal_id: payload.goal_id,
          color: payload.color,
          recurrence: payload.recurrence,
          reminder_minutes: payload.reminder_minutes,
          description: payload.description,
          location: payload.location,
          attendees: payload.attendees,
        }, { silent: true });
        if (payload.publishToGoogle && data.status?.connected && payload.date) {
          try {
            const g = await api.google.calendarCreateEvent({
              summary: payload.title,
              ...googleWindow(payload.date, payload.start_time, payload.end_time),
              description: payload.description ?? undefined,
              location: payload.location ?? undefined,
              attendees: attendeeList(payload.attendees),
            });
            const mirrored = await api.calendarTasks.update(created.id, {
              google_event_id: g.google_id,
            });
            data.applyTask(mirrored);
            await data.refresh();
          } catch (e) {
            logger.warn('Google publish failed', e);
            showNotification(get(t)('calendar.googlePublishError'), 'error');
          }
        }
      } else if (task) {
        if (payload.reminder_minutes !== null) void requestNotificationPermission();
        const updated = await data.updateTask(task, {
          title: payload.title,
          date: payload.date,
          start_time: payload.start_time,
          end_time: payload.end_time,
          priority: payload.priority,
          goal_id: payload.goal_id,
          color: payload.color,
          recurrence: payload.recurrence,
          reminder_minutes: payload.reminder_minutes,
          description: payload.description,
          location: payload.location,
          attendees: payload.attendees,
        });
        if (updated?.google_event_id && data.status?.connected && payload.date) {
          try {
            await api.google.calendarUpdateEvent(updated.google_event_id, {
              summary: payload.title,
              ...googleWindow(payload.date, payload.start_time, payload.end_time),
              description: payload.description ?? undefined,
              location: payload.location ?? undefined,
              attendees: attendeeList(payload.attendees),
            });
            await data.refresh();
          } catch (e) {
            logger.warn('Google update failed', e);
            showNotification(get(t)('calendar.googlePublishError'), 'error');
          }
        }
      }
      close();
    } catch (e) {
      logger.error(e);
      showNotification(taskErrorMessage(e), 'error');
    } finally {
      saving = false;
    }
  }

  async function saveGoogle(event: CalendarEvent, patch: GoogleEventSave): Promise<void> {
    saving = true;
    try {
      // GoogleEventSave uses null for "clear"; the PATCH payload wants
      // undefined for "leave unset" (a null would no-op anyway server-side).
      await api.google.calendarUpdateEvent(
        event.google_id,
        {
          summary: patch.summary,
          description: patch.description ?? undefined,
          location: patch.location ?? undefined,
        },
        event.calendar_id
      );
      await data.refresh();
      close();
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.googlePublishError'), 'error');
    } finally {
      saving = false;
    }
  }

  async function deleteTask(toDelete: CalendarTask): Promise<void> {
    close();
    await data.removeTask(toDelete);
  }

  async function duplicate(toDuplicate: CalendarTask): Promise<void> {
    try {
      await data.duplicateTask(toDuplicate);
      showNotification(get(t)('calendar.editor.duplicated'), 'success');
      close();
    } catch (e) {
      logger.error(e);
      showNotification(taskErrorMessage(e), 'error');
    }
  }

  async function createNote(forTask: CalendarTask): Promise<void> {
    if (forTask.note_id) {
      close();
      await goto(resolve(`/notes?id=${forTask.note_id}`));
      return;
    }
    const tt = get(t);
    try {
      const lines = [
        `## ${forTask.title}`,
        '',
        `- ${tt('calendar.editor.date')}: ${forTask.date ?? '—'}`,
        forTask.start_time
          ? `- ${tt('calendar.startTime')}: ${forTask.start_time.slice(0, 5)}`
          : null,
        forTask.location ? `- ${tt('calendar.editor.location')}: ${forTask.location}` : null,
        '',
        forTask.description ?? '',
      ].filter((l): l is string => l !== null);
      const note = await api.notes.create({
        title: forTask.title,
        content: lines.join('\n'),
        tags: ['calendar'],
        source: 'calendar',
      });
      const updated = await api.calendarTasks.update(forTask.id, { note_id: note.id }, { silent: true });
      data.applyTask(updated);
      if (task?.id === forTask.id) task = updated;
      showNotification(tt('calendar.editor.noteCreated'), 'success');
    } catch (e) {
      logger.error(e);
      showNotification(
        (e as ApiRequestError).userMessage ?? get(t)('calendar.editor.noteError'),
        'error'
      );
    }
  }

  return {
    get open() {
      return open;
    },
    get mode() {
      return mode;
    },
    get task() {
      return task;
    },
    get googleEvent() {
      return googleEvent;
    },
    get initialDate() {
      return initialDate;
    },
    get initialTime() {
      return initialTime;
    },
    get initialGoalId() {
      return initialGoalId;
    },
    get initialTitle() {
      return initialTitle;
    },
    get saving() {
      return saving;
    },
    openCreate,
    openItem,
    openForGoal,
    close,
    saveTask,
    saveGoogle,
    deleteTask,
    duplicate,
    createNote,
  };
}

export type EventEditorController = ReturnType<typeof createEventEditor>;
