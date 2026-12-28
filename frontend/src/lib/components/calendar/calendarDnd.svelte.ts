/**
 * Drag & drop controller for the calendar page (#1236, #1234, #1812): task
 * chips between day cells, tasks into the unscheduled tray, and locked-mode
 * goal cards onto the day column. Owns the in-flight drag state shared by
 * every grid and the rail.
 */
import type { CalendarTask, Goal } from '$lib/api';
import type { CalendarData } from './calendarData.svelte';
import type { DropTime } from './types';

export interface CalendarDndDeps {
  data: CalendarData;
  /** Locked mode: a goal dropped on a day opens the prefilled editor. */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onLockedGoalDrop: (goal: Goal, startTime: string | null) => void;
}

export function createCalendarDnd(deps: CalendarDndDeps) {
  let task = $state<CalendarTask | null>(null);
  let targetKey = $state<string | null>(null);
  let lockedGoal = $state<Goal | null>(null);

  function chipDragStart(event: DragEvent, dragged: CalendarTask): void {
    task = dragged;
    event.dataTransfer?.setData('text/plain', String(dragged.id));
    if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
  }

  function chipDragEnd(): void {
    task = null;
    targetKey = null;
  }

  function cellDragOver(event: DragEvent, cellKey: string): void {
    if (!task && !lockedGoal) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
    targetKey = cellKey;
  }

  function cellDragLeave(cellKey: string): void {
    if (targetKey === cellKey) targetKey = null;
  }

  /** `time` comes from the timed grids; omitted (month view) keeps the task's own. */
  function cellDrop(event: DragEvent, cellKey: string, time?: DropTime): void {
    event.preventDefault();
    targetKey = null;
    if (lockedGoal) {
      // A chosen goal dropped onto the day column opens the editor prefilled
      // at the dropped hour so the user confirms the block (#1812).
      const goal = lockedGoal;
      lockedGoal = null;
      deps.onLockedGoalDrop(goal, time?.start ?? null);
      return;
    }
    const dropped = task;
    task = null;
    if (!dropped) return;
    const start = time === undefined ? dropped.start_time : time && `${time.start}:00`;
    const end = time === undefined ? dropped.end_time : time?.end ? `${time.end}:00` : null;
    if (dropped.date === cellKey && dropped.start_time === start && dropped.end_time === end) return;
    void deps.data.reschedule(dropped, { date: cellKey, start_time: start, end_time: end });
  }

  // Tray drop: moving a scheduled task back to "sin planificar" (#1234).
  function trayDrop(): void {
    const dropped = task;
    task = null;
    targetKey = null;
    if (!dropped || dropped.date === null) return;
    void deps.data.unschedule(dropped);
  }

  function lockedGoalDragStart(event: DragEvent, goal: Goal): void {
    lockedGoal = goal;
    event.dataTransfer?.setData('text/plain', `goal:${goal.id}`);
    if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
  }

  function lockedGoalDragEnd(): void {
    lockedGoal = null;
    targetKey = null;
  }

  return {
    get task() {
      return task;
    },
    get targetKey() {
      return targetKey;
    },
    get lockedGoal() {
      return lockedGoal;
    },
    chipDragStart,
    chipDragEnd,
    cellDragOver,
    cellDragLeave,
    cellDrop,
    trayDrop,
    lockedGoalDragStart,
    lockedGoalDragEnd,
  };
}

export type CalendarDnd = ReturnType<typeof createCalendarDnd>;
