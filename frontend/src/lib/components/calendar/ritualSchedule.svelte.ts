/**
 * Locked ritual scheduling (#1812, #1271): only the goals chosen in the
 * Startup's Choose step are placeable. A goal is satisfied once a normal
 * calendar task with its goal_id exists today or later — timed block or
 * explicit all-day "no fixed time". Emits the scheduled-goal id set to the
 * takeover's `onScheduledChange` so Continue unblocks.
 */
import { SvelteDate, SvelteSet } from 'svelte/reactivity';
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import type { Goal } from '$lib/api';
import { localDayKey } from '$lib/utils/date';
import { logger } from '$lib/utils/logger';
import { showNotification } from '$lib/stores/notifications';
import type { RitualCalendarLock } from '$lib/stores/ritualScheduleLock';
import type { CalendarData } from './calendarData.svelte';

export interface RitualScheduleDeps {
  data: CalendarData;
  getLock: () => RitualCalendarLock | null;
  /** Day column currently on screen — where new blocks land. */
  getAnchorKey: () => string;
}

export function createRitualSchedule(deps: RitualScheduleDeps) {
  const lockedGoalIdSet = $derived(
    new SvelteSet((deps.getLock()?.goals ?? []).map((g) => g.id))
  );

  // A goal counts as placed once a block exists today or later — the ritual
  // user can schedule ahead, but past blocks don't plan anything.
  const scheduledLockedIds = $derived(
    deps.data.tasks
      .filter(
        (t) =>
          t.goal_id !== null &&
          t.date !== null &&
          t.date >= localDayKey(new SvelteDate()) &&
          lockedGoalIdSet.has(t.goal_id)
      )
      .map((t) => t.goal_id as number)
  );

  let lastScheduledEmit = '';
  $effect(() => {
    const lock = deps.getLock();
    if (!lock?.onScheduledChange) return;
    const ids = [...scheduledLockedIds].sort((a, b) => a - b);
    const key = ids.join(',');
    if (key === lastScheduledEmit) return;
    lastScheduledEmit = key;
    lock.onScheduledChange(ids);
  });

  // Mark "no fixed time": a real all-day task dated on the visible day.
  async function scheduleAllDay(goal: Goal): Promise<void> {
    try {
      await deps.data.createTask({
        title: goal.title,
        // Blocks land on the day column currently on screen — today by
        // default, any day the user navigated to.
        date: deps.getAnchorKey(),
        goal_id: goal.id,
      });
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.taskAddError'), 'error');
    }
  }

  return {
    get scheduledLockedIds() {
      return scheduledLockedIds;
    },
    scheduleAllDay,
  };
}

export type RitualSchedule = ReturnType<typeof createRitualSchedule>;
